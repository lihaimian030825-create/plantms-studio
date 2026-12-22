from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Protocol
from xml.etree import ElementTree

from .config import AppConfig
from .credential_store import OpenAICredentialStore
from .evidence_store import EvidenceStore
from .fulltext_repository import LocalFulltextRepository, SUPPORTED_PRIMARY
from .literature_tri_route import (
    ACTIVITY_FIELDS,
    CONTENT_FIELDS,
    TRI_ROUTE_EXTRACTION_INSTRUCTIONS,
    TRI_ROUTE_PROMPT_VERSION,
    TriRoutePayload,
    merge_payloads,
    normalize_ai_payload,
    normalize_ai_route_payload,
    payload_from_cache,
    route_extraction_instructions,
    standardized_table_payload,
    validate_payload,
    write_csv as write_route_csv,
)


STRUCTURED_SUFFIXES = {".html", ".htm", ".xml", ".csv", ".tsv"}
AI_TEXT_SUFFIXES = {".pdf", ".txt", ".md"}
SUPPLEMENT_ONLY_SUFFIXES = {".xlsx", ".docx"}
SUPPORTED_SUFFIXES = STRUCTURED_SUFFIXES | AI_TEXT_SUFFIXES | SUPPLEMENT_ONLY_SUFFIXES
IMPORT_HISTORY_DIRNAME = "import_history"
IMPORT_RUNS_FILENAME = "literature_import_runs.csv"
IMPORT_FILES_FILENAME = "literature_import_files.csv"
PUBLIC_RELEASE_REGISTRY_FILENAME = "public_library_release_registry.csv"
MUTABLE_LIBRARY_FILENAMES = (
    IMPORT_RUNS_FILENAME,
    IMPORT_FILES_FILENAME,
    PUBLIC_RELEASE_REGISTRY_FILENAME,
    "literature_sidecar_manifest.json",
    "literature_ms_scan_manifest.json",
    "private_literature_ms_evidence.csv",
    "private_literature_ms_rejections.csv",
    "private_literature_ms_library_manifest.json",
)
DOI_PATTERN = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", re.I)
MASS_PATTERN = re.compile(r"(?<!\d)(\d{2,4}(?:\.\d{1,6})?)(?!\d)")
MS_SIGNALS = (
    "ms/ms",
    "ms2",
    "ms²",
    "product ion",
    "fragment ion",
    "fragmentation",
    "precursor ion",
    "parent ion",
    "m/z",
)
ACTIVITY_SIGNALS = (
    "activity", "assay", "inhibition", "inhibitory", "ic50", "ec50", "ki", "kd", "mic", "mbc",
    "dpph", "abts", "orac", "frap", "cytotoxic", "cell viability", "enzyme", "antioxidant",
)
CONTENT_SIGNALS = (
    "content", "concentration", "quantification", "quantified", "peak area", "relative abundance",
    "mg/g", "ug/g", "microg/g", "fraction", "extract", "sample",
)
TRI_ROUTE_SIGNALS = MS_SIGNALS + ACTIVITY_SIGNALS + CONTENT_SIGNALS


class LiteratureScannerError(RuntimeError):
    pass


class LiteratureExtractor(Protocol):
    def probe(self) -> str: ...

    def extract(self, snippet: "SourceSnippet") -> list[dict[str, str]]: ...


class TriRouteLiteratureExtractor(LiteratureExtractor, Protocol):
    def extract_routes(self, snippet: "SourceSnippet") -> TriRoutePayload: ...


@dataclass(frozen=True)
class SourceSnippet:
    source_file: Path
    source_sha256: str
    location: str
    text: str
    document_doi: str


@dataclass(frozen=True)
class LiteratureScanSettings:
    inputs: tuple[Path, ...]
    out_dir: Path
    ai_enabled: bool = True
    model: str = ""
    max_workers: int = 4
    max_snippets_per_file: int = 12


@dataclass(frozen=True)
class LiteratureScanResult:
    status: str
    manifest_path: Path
    input_files: int
    tables_scanned: int
    structured_files: int
    ai_files: int
    snippets_sent: int
    cache_hits: int
    ai_candidate_rows: int
    accepted_rows_this_run: int
    rejected_rows_this_run: int
    total_private_evidence_rows: int
    distinct_dois: int
    model: str
    model_status: str
    import_run_id: str
    run_manifest_path: Path
    file_rows: tuple[dict[str, str], ...]
    quality_status: str = "not_run"
    quality_summary_path: Path | None = None
    tri_route_manifest_path: Path | None = None
    ms_rows_this_run: int = 0
    activity_rows_this_run: int = 0
    content_rows_this_run: int = 0
    evidence_import_run_id: str = ""


ProgressCallback = Callable[[str, dict[str, Any]], None]


EXTRACTION_INSTRUCTIONS = """You extract explicit LC-MS/MS literature table data.
Return one JSON object with exactly one key, rows. rows is an array of objects with exactly these string keys:
doi, paper_title, journal, year, compound_name, precursor_mz, diagnostic_ms2, ion_mode, adduct, formula,
rt_min, table_id, table_row_index, source_location, confirmation_method.
Rules:
- Extract only values explicitly present in the supplied text. Never infer a compound, mass, DOI, polarity, or formula.
- precursor_mz is one precursor value. diagnostic_ms2 contains semicolon-separated product-ion m/z values.
- Collision energy, cone voltage, wavelength, intensity, scan number, and precursor isotope are not MS2 product ions.
- Keep unresolved isomer or family wording exactly as reported.
- If DOI, compound name, precursor, or lower-mass MS2 product ions are not explicit, return an empty rows array.
- Do not add commentary or markdown.
"""


class MiniLiteratureExtractor:
    def __init__(
        self,
        config: AppConfig,
        *,
        model: str | None = None,
        client: Any | None = None,
        credential_store: OpenAICredentialStore | None = None,
    ) -> None:
        self.config = config
        self.model = (model or config.ai_model).strip()
        self.credential_store = credential_store or OpenAICredentialStore()
        self._client = client
        self._stats_lock = threading.Lock()
        self._call_stats: list[dict[str, Any]] = []

    def _create_client(self) -> Any:
        if self._client is not None:
            return self._client
        api_key, _source = self.credential_store.get()
        if not api_key:
            raise LiteratureScannerError("blocked_missing_ai_credential")
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise LiteratureScannerError("blocked_openai_sdk_missing") from exc
        self._client = OpenAI(
            api_key=api_key,
            base_url=self.config.ai_base_url,
            timeout=90.0,
            max_retries=1,
        )
        return self._client

    def _chat_json(
        self,
        messages: list[dict[str, str]],
        max_tokens: int,
        *,
        model: str | None = None,
        purpose: str = "extraction",
    ) -> dict[str, Any]:
        client = self._create_client()
        active_model = model or self.model
        started = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=active_model,
                messages=messages,
                response_format={"type": "json_object"},
                max_completion_tokens=max_tokens,
            )
        except Exception as exc:
            self._record_call(active_model, purpose, started, None, type(exc).__name__)
            message = str(exc)
            if "No available channel" in message or "model_not_found" in message:
                raise LiteratureScannerError("blocked_ai_model_channel_unavailable") from exc
            raise LiteratureScannerError(f"blocked_ai_request_failed:{type(exc).__name__}") from exc
        self._record_call(active_model, purpose, started, getattr(response, "usage", None), "")
        content = str(response.choices[0].message.content or "").strip()
        return parse_json_object(content)

    def _record_call(
        self,
        model: str,
        purpose: str,
        started: float,
        usage: Any | None,
        error: str,
    ) -> None:
        row = {
            "model": model,
            "purpose": purpose,
            "duration_seconds": round(time.perf_counter() - started, 3),
            "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
            "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
            "status": "blocked" if error else "complete",
            "error": error,
        }
        with self._stats_lock:
            self._call_stats.append(row)

    def usage_summary(self) -> dict[str, Any]:
        with self._stats_lock:
            rows = [dict(row) for row in self._call_stats]
        by_model: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = by_model.setdefault(
                str(row["model"]),
                {"calls": 0, "blocked_calls": 0, "duration_seconds": 0.0,
                 "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            )
            item["calls"] += 1
            item["blocked_calls"] += int(row["status"] == "blocked")
            item["duration_seconds"] = round(item["duration_seconds"] + float(row["duration_seconds"]), 3)
            for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                item[field] += int(row[field])
        return {"by_model": by_model, "calls": rows}

    def probe(self) -> str:
        payload = self._chat_json(
            [
                {"role": "system", "content": 'Return exactly this JSON object: {"status":"OK"}.'},
                {"role": "user", "content": "PlantMS literature extraction capability probe. No study data."},
            ],
            64,
            purpose="probe",
        )
        if payload != {"status": "OK"}:
            raise LiteratureScannerError("blocked_ai_structured_output_probe_failed")
        return "verified_chat_json"

    def extract(self, snippet: SourceSnippet) -> list[dict[str, str]]:
        return list(self.extract_routes(snippet).ms_rows)

    def extract_routes(self, snippet: SourceSnippet) -> TriRoutePayload:
        context = {
            "source_location": snippet.location,
            "document_doi": snippet.document_doi,
            "table_text": snippet.text,
        }
        payload = self._chat_json(
            [
                {"role": "system", "content": TRI_ROUTE_EXTRACTION_INSTRUCTIONS},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
            5200,
            purpose="combined_routes",
        )
        try:
            return normalize_ai_payload(
                payload,
                source_file=snippet.source_file,
                source_sha256=snippet.source_sha256,
                source_location=snippet.location,
                document_doi=snippet.document_doi,
                model=self.model,
            )
        except ValueError as exc:
            raise LiteratureScannerError(f"blocked_ai_output_schema_invalid:{exc}") from exc


class RouteSeparatedLiteratureExtractor(MiniLiteratureExtractor):
    """Run the three scientific evidence routes with independently assigned models."""

    def __init__(
        self,
        config: AppConfig,
        *,
        ms_model: str,
        compound_model: str,
        mixture_model: str,
        credential_store: OpenAICredentialStore | None = None,
        client: Any | None = None,
    ) -> None:
        models = {
            "ms": str(ms_model or "").strip(),
            "compound": str(compound_model or "").strip(),
            "mixture": str(mixture_model or "").strip(),
        }
        if not all(models.values()):
            raise ValueError("all three route models are required")
        super().__init__(config, model=models["ms"], credential_store=credential_store, client=client)
        self.route_models = models
        self.cache_identity = "|".join(f"{route}:{model}" for route, model in models.items())

    def probe(self) -> str:
        verified: list[str] = []
        for model in dict.fromkeys(self.route_models.values()):
            payload = self._chat_json(
                [
                    {"role": "system", "content": 'Return exactly this JSON object: {"status":"OK"}.'},
                    {"role": "user", "content": "PlantMS route-model capability probe. No study data."},
                ],
                64,
                model=model,
                purpose="probe",
            )
            if payload != {"status": "OK"}:
                raise LiteratureScannerError(f"blocked_route_model_probe_failed:{model}")
            verified.append(model)
        return "verified_route_models:" + ",".join(verified)

    @staticmethod
    def _route_user_message(snippet: SourceSnippet) -> dict[str, str]:
        context = {
            "source_location": snippet.location,
            "document_doi": snippet.document_doi,
            "table_text": snippet.text,
        }
        return {"role": "user", "content": json.dumps(context, ensure_ascii=False)}

    def extract_ms_route(self, snippet: SourceSnippet) -> TriRoutePayload:
        ms_payload = self._chat_json(
            [
                {"role": "system", "content": route_extraction_instructions("ms")},
                self._route_user_message(snippet),
            ],
            3600,
            model=self.route_models["ms"],
            purpose="ms",
        )
        return normalize_ai_route_payload(
            ms_payload, route="ms", source_file=snippet.source_file, source_sha256=snippet.source_sha256,
            source_location=snippet.location, document_doi=snippet.document_doi,
            model=self.route_models["ms"],
        )

    def extract_compound_activity_route(self, snippet: SourceSnippet) -> TriRoutePayload:
        compound_prompt = route_extraction_instructions("activity") + (
            "\nAdditional hard rule: extract only rows where the tested activity_object is one named pure compound. "
            "Return no extract, sample, fraction, or material activity rows."
        )
        compound_payload = self._chat_json(
            [{"role": "system", "content": compound_prompt}, self._route_user_message(snippet)],
            3600,
            model=self.route_models["compound"],
            purpose="compound_activity",
        )
        compound = normalize_ai_route_payload(
            compound_payload, route="activity", source_file=snippet.source_file,
            source_sha256=snippet.source_sha256, source_location=snippet.location,
            document_doi=snippet.document_doi, model=self.route_models["compound"],
        )
        return TriRoutePayload(activity_rows=tuple(
            row for row in compound.activity_rows
            if str(row.get("activity_object", "")).strip().casefold() == "compound"
        ))

    def extract_mixture_route(self, snippet: SourceSnippet) -> TriRoutePayload:
        mixture_prompt = f"""You extract mixture composition and mixture activity from one scientific source fragment.
Return one JSON object with exactly two array keys: compound_or_mixture_activity, mixture_composition.
Each compound_or_mixture_activity object has exactly these string keys: {', '.join(ACTIVITY_FIELDS)}.
Each mixture_composition object has exactly these string keys: {', '.join(CONTENT_FIELDS)}.
Rules:
- Activity rows must describe a tested sample, fraction, extract, or material; never a pure compound.
- Composition rows require the explicit analyte plus peak area, relative abundance, or content value.
- Preserve exact sample_label and fraction_label so composition and activity can be paired.
- Extract only explicit source values; never infer causality, identity, units, or missing relations.
- Preserve source table/row/column/page location and use empty strings for unreported fields.
- Do not add commentary or markdown.
        """
        mixture_payload = self._chat_json(
            [{"role": "system", "content": mixture_prompt}, self._route_user_message(snippet)],
            5200,
            model=self.route_models["mixture"],
            purpose="mixture_activity_and_composition",
        )
        if set(mixture_payload) != {"compound_or_mixture_activity", "mixture_composition"}:
            raise LiteratureScannerError("blocked_mixture_model_output_schema_invalid")
        mixture_activity = normalize_ai_route_payload(
            {"compound_or_mixture_activity": mixture_payload["compound_or_mixture_activity"]},
            route="activity", source_file=snippet.source_file, source_sha256=snippet.source_sha256,
            source_location=snippet.location, document_doi=snippet.document_doi,
            model=self.route_models["mixture"],
        )
        mixture_content = normalize_ai_route_payload(
            {"mixture_composition": mixture_payload["mixture_composition"]},
            route="content", source_file=snippet.source_file, source_sha256=snippet.source_sha256,
            source_location=snippet.location, document_doi=snippet.document_doi,
            model=self.route_models["mixture"],
        )
        mixture_activity_rows = tuple(
            row for row in mixture_activity.activity_rows
            if str(row.get("activity_object", "")).strip().casefold() in {"sample", "fraction", "extract", "material"}
        )
        return TriRoutePayload(activity_rows=mixture_activity_rows, content_rows=mixture_content.content_rows)

    def extract_routes(self, snippet: SourceSnippet) -> TriRoutePayload:
        ms = self.extract_ms_route(snippet)
        compound = self.extract_compound_activity_route(snippet)
        mixture = self.extract_mixture_route(snippet)
        return TriRoutePayload(
            ms_rows=ms.ms_rows,
            activity_rows=compound.activity_rows + mixture.activity_rows,
            content_rows=mixture.content_rows,
        )


def parse_json_object(text: str) -> dict[str, Any]:
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*", "", value, flags=re.I)
        value = re.sub(r"\s*```$", "", value)
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise LiteratureScannerError("blocked_ai_output_not_json") from exc
    if not isinstance(payload, dict):
        raise LiteratureScannerError("blocked_ai_output_schema_invalid")
    return payload


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _element_text(element: ElementTree.Element | None) -> str:
    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())


def _local_tag(element: ElementTree.Element) -> str:
    return str(element.tag).rsplit("}", 1)[-1].casefold()


def _first_xml_text(root: ElementTree.Element, tag: str, *, attribute: tuple[str, str] | None = None) -> str:
    for element in root.iter():
        if _local_tag(element) != tag.casefold():
            continue
        if attribute is not None and element.attrib.get(attribute[0]) != attribute[1]:
            continue
        value = _element_text(element)
        if value:
            return value
    return ""


def _extract_xml_pages(path: Path) -> list[tuple[str, str]]:
    try:
        root = ElementTree.parse(path).getroot()
    except ElementTree.ParseError as exc:
        raise LiteratureScannerError("blocked_xml_parse_failed") from exc

    doi = _first_xml_text(root, "article-id", attribute=("pub-id-type", "doi"))
    title = _first_xml_text(root, "article-title")
    journal = _first_xml_text(root, "journal-title")
    year = _first_xml_text(root, "year")
    metadata_lines = [
        f"DOI: {doi}" if doi else "",
        f"Article title: {title}" if title else "",
        f"Journal: {journal}" if journal else "",
        f"Year: {year}" if year else "",
    ]
    metadata = "\n".join(line for line in metadata_lines if line)
    pages: list[tuple[str, str]] = []

    table_number = 0
    for table_wrap in (element for element in root.iter() if _local_tag(element) == "table-wrap"):
        table_number += 1
        label = next((_element_text(child) for child in table_wrap if _local_tag(child) == "label"), "")
        table_id = label or table_wrap.attrib.get("id", "") or f"table_{table_number}"
        caption = next((_element_text(child) for child in table_wrap if _local_tag(child) == "caption"), "")
        lines = [metadata, f"Table ID: {table_id}", f"Caption: {caption}" if caption else ""]
        row_number = 0
        for row in (element for element in table_wrap.iter() if _local_tag(element) == "tr"):
            cells = [_element_text(cell) for cell in row if _local_tag(cell) in {"th", "td"}]
            if not any(cells):
                continue
            row_number += 1
            lines.append(f"[row {row_number}]\t" + "\t".join(cells))
        footnotes = [
            _element_text(element) for element in table_wrap.iter()
            if _local_tag(element) in {"table-wrap-foot", "fn"} and _element_text(element)
        ]
        if footnotes:
            lines.append("Footnotes: " + " | ".join(dict.fromkeys(footnotes)))
        text = "\n".join(line for line in lines if line)
        if text.strip():
            pages.append((f"table:{table_id}", text))

    for section_number, section in enumerate(
        (element for element in root.iter() if _local_tag(element) in {"abstract", "sec"}), 1
    ):
        section_title = next((_element_text(child) for child in section if _local_tag(child) == "title"), "")
        paragraphs = [_element_text(child) for child in section if _local_tag(child) == "p" and _element_text(child)]
        if not paragraphs:
            continue
        section_id = section.attrib.get("id", "") or str(section_number)
        # Keep metadata out of section text so title words such as LC-MS/MS do not
        # make every unrelated section look like an extraction candidate.
        text = "\n".join([f"Section: {section_title or section_id}", *paragraphs])
        pages.append((f"section:{section_id}:{section_title}".rstrip(":"), text))

    if not pages:
        raw_text = _element_text(root)
        if raw_text:
            pages.append(("xml_document", "\n".join(value for value in (metadata, raw_text) if value)))
    return pages


class _HTMLTableTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.document_parts: list[str] = []
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell_parts: list[str] | None = None
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag in {"script", "style"}:
            self._ignored_depth += 1
        elif tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"th", "td"} and self._row is not None:
            self._cell_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in {"script", "style"} and self._ignored_depth:
            self._ignored_depth -= 1
        elif tag in {"th", "td"} and self._cell_parts is not None and self._row is not None:
            self._row.append(" ".join(" ".join(self._cell_parts).split()))
            self._cell_parts = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            if any(self._row):
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            if self._table:
                self.tables.append(self._table)
            self._table = None

    def handle_data(self, data: str) -> None:
        if self._ignored_depth:
            return
        value = data.strip()
        if not value:
            return
        self.document_parts.append(value)
        if self._cell_parts is not None:
            self._cell_parts.append(value)


def _extract_html_pages(path: Path) -> list[tuple[str, str]]:
    parser = _HTMLTableTextParser()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    document_text = " ".join(parser.document_parts)
    doi_match = DOI_PATTERN.search(document_text)
    metadata = f"DOI: {doi_match.group(0).rstrip('.,;)')}" if doi_match else ""
    pages: list[tuple[str, str]] = []
    for table_number, rows in enumerate(parser.tables, 1):
        lines = [metadata, f"Table ID: table_{table_number}"]
        lines.extend(f"[row {index}]\t" + "\t".join(row) for index, row in enumerate(rows, 1))
        pages.append((f"table:table_{table_number}", "\n".join(line for line in lines if line)))
    if document_text:
        pages.append(("html_document", "\n".join(value for value in (metadata, document_text) if value)))
    return pages


def extract_text_pages(path: Path) -> list[tuple[str, str]]:
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return [("text", path.read_text(encoding="utf-8", errors="replace"))]
    if suffix == ".xml":
        return _extract_xml_pages(path)
    if suffix in {".html", ".htm"}:
        return _extract_html_pages(path)
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise LiteratureScannerError("blocked_pdf_reader_missing") from exc
        try:
            reader = PdfReader(str(path))
            return [(f"page_{index}", page.extract_text() or "") for index, page in enumerate(reader.pages, 1)]
        except Exception as exc:
            raise LiteratureScannerError(f"blocked_pdf_text_extraction_failed:{type(exc).__name__}") from exc
    if suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise LiteratureScannerError("blocked_openpyxl_missing") from exc
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
            pages: list[tuple[str, str]] = []
            for sheet in workbook.worksheets:
                lines = ["\t".join(str(value or "").strip() for value in row) for row in sheet.iter_rows(values_only=True)]
                text = "\n".join(line for line in lines if line.strip())
                if text:
                    pages.append((f"sheet:{sheet.title}", text))
            workbook.close()
            return pages
        except Exception as exc:
            raise LiteratureScannerError(f"blocked_xlsx_table_extraction_failed:{type(exc).__name__}") from exc
    if suffix == ".docx":
        try:
            from docx import Document
        except ImportError as exc:
            raise LiteratureScannerError("blocked_python_docx_missing") from exc
        try:
            document = Document(str(path))
            pages = []
            for index, table in enumerate(document.tables, 1):
                text = "\n".join("\t".join(cell.text.strip() for cell in row.cells) for row in table.rows)
                if text.strip():
                    pages.append((f"table:{index}", text))
            paragraph_text = "\n".join(paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip())
            if paragraph_text:
                pages.insert(0, ("document_text", paragraph_text))
            return pages
        except Exception as exc:
            raise LiteratureScannerError(f"blocked_docx_table_extraction_failed:{type(exc).__name__}") from exc
    raise LiteratureScannerError(f"blocked_unsupported_ai_input:{suffix or 'no_suffix'}")


def select_candidate_snippets(
    path: Path,
    *,
    max_snippets: int = 12,
    max_chars: int = 7000,
) -> list[SourceSnippet]:
    pages = extract_text_pages(path)
    full_text = "\n".join(text for _location, text in pages)
    doi_match = DOI_PATTERN.search(full_text)
    document_doi = doi_match.group(0).rstrip(".,;)") if doi_match else ""
    digest = file_sha256(path)
    snippets: list[SourceSnippet] = []
    for location, page_text in pages:
        compact = "\n".join(line.strip() for line in page_text.splitlines() if line.strip())
        lowered = compact.lower()
        if not compact or not any(signal in lowered for signal in TRI_ROUTE_SIGNALS):
            continue
        ms_candidate = any(signal in lowered for signal in MS_SIGNALS)
        activity_or_content = any(signal in lowered for signal in ACTIVITY_SIGNALS + CONTENT_SIGNALS) and (
            len(MASS_PATTERN.findall(compact)) >= 2
            or any(token in lowered for token in ("ic50", "ec50", "ki", "kd", "mic", "mbc", "%", "mg/g", "ug/g", "peak area"))
        )
        if not ms_candidate and not activity_or_content:
            continue
        if (ms_candidate and len(MASS_PATTERN.findall(compact)) < 3) and not activity_or_content:
            continue
        start = 0
        while start < len(compact) and len(snippets) < max_snippets:
            chunk = compact[start : start + max_chars]
            lowered_chunk = chunk.lower()
            chunk_ms = any(signal in lowered_chunk for signal in MS_SIGNALS) and len(MASS_PATTERN.findall(chunk)) >= 3
            chunk_activity = any(signal in lowered_chunk for signal in ACTIVITY_SIGNALS + CONTENT_SIGNALS) and (
                len(MASS_PATTERN.findall(chunk)) >= 2
                or any(token in lowered_chunk for token in ("ic50", "ec50", "ki", "kd", "mic", "mbc", "%", "mg/g", "ug/g", "peak area"))
            )
            if chunk_ms or chunk_activity:
                snippets.append(
                    SourceSnippet(
                        source_file=path,
                        source_sha256=digest,
                        location=location if start == 0 else f"{location}:chunk_{start // max_chars + 1}",
                        text=chunk,
                        document_doi=document_doi,
                    )
                )
            if len(compact) <= max_chars:
                break
            start += max_chars - 500
        if len(snippets) >= max_snippets:
            break
    return snippets


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields: list[str] = []
    for row in rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    if not fields:
        fields = ["source_file", "status", "reason"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _new_import_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"lit_{stamp}_{uuid.uuid4().hex[:8]}"


def _source_hashes(paths: tuple[Path, ...]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in paths:
        try:
            hashes[str(path)] = file_sha256(path)
        except OSError:
            hashes[str(path)] = ""
    return hashes


def _assert_output_targets_writable(out_dir: Path) -> None:
    probe_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".plantms-write-probe-", dir=out_dir, delete=False) as handle:
            probe_path = Path(handle.name)
    except OSError as exc:
        raise LiteratureScannerError(f"blocked_output_directory_not_writable:{out_dir.name}:{exc}") from exc
    finally:
        if probe_path is not None:
            probe_path.unlink(missing_ok=True)

    targets = [out_dir / name for name in MUTABLE_LIBRARY_FILENAMES]
    targets.extend(
        (
            out_dir / "ai_staging" / "ai_extracted_candidate_rows.csv",
            out_dir / "ai_staging" / "ai_extraction_failures.csv",
        )
    )
    for path in targets:
        if not path.exists():
            continue
        try:
            with path.open("r+b"):
                pass
        except OSError as exc:
            raise LiteratureScannerError(f"blocked_output_file_locked:{path.name}") from exc


def _record_import_manifest(
    out_dir: Path,
    manifest: dict[str, Any],
    source_hashes: dict[str, str],
    evidence_rows: list[dict[str, str]],
) -> Path:
    run_id = str(manifest.get("import_run_id", "") or "").strip()
    if not run_id:
        raise LiteratureScannerError("blocked_import_history_missing_run_id")
    history_dir = out_dir / IMPORT_HISTORY_DIRNAME
    history_dir.mkdir(parents=True, exist_ok=True)
    run_manifest_path = history_dir / f"{run_id}.json"
    run_manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )

    runs_path = out_dir / IMPORT_RUNS_FILENAME
    run_rows = _read_csv(runs_path)
    if not any(row.get("import_run_id") == run_id for row in run_rows):
        run_rows.append(
            {
                "import_run_id": run_id,
                "started_at_utc": str(manifest.get("started_at_utc", "")),
                "completed_at_utc": str(manifest.get("completed_at_utc", "")),
                "duration_seconds": str(manifest.get("duration_seconds", "")),
                "status": str(manifest.get("status", "")),
                "input_files": str(manifest.get("input_files", 0)),
                "tables_scanned": str(manifest.get("tables_scanned", 0)),
                "structured_files": str(manifest.get("structured_files", 0)),
                "ai_files": str(manifest.get("ai_files", 0)),
                "ai_model": str(manifest.get("ai_model", "")),
                "ai_model_status": str(manifest.get("ai_model_status", "")),
                "snippets_sent": str(manifest.get("snippets_sent", 0)),
                "cache_hits": str(manifest.get("cache_hits", 0)),
                "accepted_rows_this_run": str(manifest.get("accepted_rows_this_run", 0)),
                "rejected_rows_this_run": str(manifest.get("rejected_rows_this_run", 0)),
                "total_private_evidence_rows": str(manifest.get("total_private_evidence_rows", 0)),
                "distinct_dois": str(manifest.get("distinct_dois", 0)),
                "distribution_scope": "user_private_local_only",
                "public_release_status": "held_private_pending_license_review",
                "run_manifest": str(run_manifest_path),
            }
        )
        _write_csv(runs_path, run_rows)

    files_path = out_dir / IMPORT_FILES_FILENAME
    file_history = _read_csv(files_path)
    existing_file_keys = {
        (row.get("import_run_id", ""), row.get("source_file", "")) for row in file_history
    }
    evidence_by_source: dict[str, list[dict[str, str]]] = {}
    for evidence in evidence_rows:
        source_file = str(evidence.get("source_file", "") or "")
        if source_file:
            evidence_by_source.setdefault(source_file, []).append(evidence)
    for file_row in manifest.get("files", []):
        if not isinstance(file_row, dict):
            continue
        source_file = str(file_row.get("source_file", "") or file_row.get("file", "") or "")
        key = (run_id, source_file)
        if key in existing_file_keys:
            continue
        source_evidence = evidence_by_source.get(source_file, [])
        file_history.append(
            {
                "import_run_id": run_id,
                "completed_at_utc": str(manifest.get("completed_at_utc", "")),
                "source_file": source_file,
                "source_sha256": source_hashes.get(source_file, ""),
                "file_format": Path(source_file).suffix.lower().lstrip(".") if source_file else "",
                "route": str(file_row.get("route", "")),
                "status": str(file_row.get("status", "")),
                "accepted_rows": str(file_row.get("accepted_rows", 0)),
                "rejected_rows": str(file_row.get("rejected_rows", 0)),
                "reason": str(file_row.get("reason", "")),
                "doi_count_in_private_library": str(
                    len({row.get("doi", "") for row in source_evidence if row.get("doi", "")})
                ),
                "ai_model": str(manifest.get("ai_model", "")),
                "ai_model_status": str(manifest.get("ai_model_status", "")),
                "distribution_scope": "user_private_local_only",
                "license_review_status": "pending_explicit_license_review",
                "public_release_eligible": "false",
                "public_release_status": "held_private_not_public",
            }
        )
    _write_csv(files_path, file_history)

    registry_path = out_dir / PUBLIC_RELEASE_REGISTRY_FILENAME
    registry_rows = _read_csv(registry_path)
    registry_by_key = {
        row.get("source_key", ""): row for row in registry_rows if row.get("source_key", "")
    }
    for file_row in manifest.get("files", []):
        if not isinstance(file_row, dict):
            continue
        source_file = str(file_row.get("source_file", "") or file_row.get("file", "") or "")
        source_hash = source_hashes.get(source_file, "")
        source_key = source_hash or f"path:{source_file.lower()}"
        current = registry_by_key.get(source_key)
        if current is None:
            current = {
                "source_key": source_key,
                "source_sha256": source_hash,
                "source_file": source_file,
                "first_import_run_id": run_id,
                "first_imported_at_utc": str(manifest.get("completed_at_utc", "")),
                "latest_import_run_id": run_id,
                "latest_imported_at_utc": str(manifest.get("completed_at_utc", "")),
                "latest_accepted_rows": str(file_row.get("accepted_rows", 0)),
                "latest_rejected_rows": str(file_row.get("rejected_rows", 0)),
                "distribution_scope": "user_private_local_only",
                "declared_license": "",
                "license_review_status": "pending_explicit_license_review",
                "public_release_eligible": "false",
                "public_release_status": "held_private_not_public",
                "reviewed_by": "",
                "reviewed_at_utc": "",
                "public_release_resource": "",
            }
            registry_rows.append(current)
            registry_by_key[source_key] = current
        else:
            current.update(
                {
                    "source_file": source_file,
                    "latest_import_run_id": run_id,
                    "latest_imported_at_utc": str(manifest.get("completed_at_utc", "")),
                    "latest_accepted_rows": str(file_row.get("accepted_rows", 0)),
                    "latest_rejected_rows": str(file_row.get("rejected_rows", 0)),
                }
            )
    _write_csv(registry_path, registry_rows)
    return run_manifest_path


def _bootstrap_existing_import_history(out_dir: Path) -> None:
    runs_path = out_dir / IMPORT_RUNS_FILENAME
    run_rows = _read_csv(runs_path)
    manifest_path = out_dir / "literature_sidecar_manifest.json"
    manifest = _read_json(manifest_path)
    evidence_rows = _read_csv(out_dir / "private_literature_ms_evidence.csv")
    if not run_rows and manifest and manifest.get("files"):
        completed = datetime.fromtimestamp(manifest_path.stat().st_mtime, tz=timezone.utc).isoformat(
            timespec="milliseconds"
        )
        legacy_run_id = str(manifest.get("import_run_id", "") or f"legacy_{manifest_path.stat().st_mtime_ns}")
        legacy_manifest = dict(manifest)
        legacy_manifest.update(
            {
                "schema_version": max(2, int(manifest.get("schema_version", 1) or 1)),
                "import_run_id": legacy_run_id,
                "started_at_utc": str(manifest.get("started_at_utc", "") or completed),
                "completed_at_utc": str(manifest.get("completed_at_utc", "") or completed),
                "duration_seconds": str(manifest.get("duration_seconds", "") or "unknown_legacy_run"),
                "history_migration_status": "migrated_from_pre_history_sidecar_manifest",
                "public_release_status": "held_private_pending_license_review",
            }
        )
        source_paths = tuple(
            Path(str(row.get("source_file", "") or row.get("file", ""))).resolve()
            for row in legacy_manifest.get("files", [])
            if isinstance(row, dict) and (row.get("source_file") or row.get("file"))
        )
        _record_import_manifest(
            out_dir,
            legacy_manifest,
            _source_hashes(source_paths),
            evidence_rows,
        )
        run_rows = _read_csv(runs_path)

    known_run_ids = {row.get("import_run_id", "") for row in run_rows}
    history_dir = out_dir / IMPORT_HISTORY_DIRNAME
    for pending_path in sorted(history_dir.glob("*.json")) if history_dir.exists() else []:
        pending = _read_json(pending_path)
        pending_run_id = str(pending.get("import_run_id", "") or "")
        if not pending_run_id or pending_run_id in known_run_ids or not pending.get("files"):
            continue
        source_paths = tuple(
            Path(str(row.get("source_file", "") or row.get("file", ""))).resolve()
            for row in pending.get("files", [])
            if isinstance(row, dict) and (row.get("source_file") or row.get("file"))
        )
        _record_import_manifest(
            out_dir,
            pending,
            _source_hashes(source_paths),
            evidence_rows,
        )
        known_run_ids.add(pending_run_id)


def _run_script(config: AppConfig, script_name: str, args: list[str]) -> None:
    command = [str(config.python_exe), str(config.scripts_dir / script_name), *args]
    result = subprocess.run(
        command,
        cwd=str(config.skill_dir.parent),
        capture_output=True,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        reason = detail[-1] if detail else f"exit_{result.returncode}"
        raise LiteratureScannerError(f"blocked_script_failed:{script_name}:{reason[:240]}")


def _extract_route_payload(extractor: LiteratureExtractor, snippet: SourceSnippet) -> TriRoutePayload:
    route_method = getattr(extractor, "extract_routes", None)
    if callable(route_method):
        payload = route_method(snippet)
        if not isinstance(payload, TriRoutePayload):
            raise LiteratureScannerError("blocked_tri_route_extractor_return_type")
        return payload
    rows = extractor.extract(snippet)
    return TriRoutePayload(ms_rows=tuple(rows))


def _extractor_identity(extractor: LiteratureExtractor, fallback_model: str) -> tuple[str, dict[str, str]]:
    identity = str(getattr(extractor, "cache_identity", "") or fallback_model).strip()
    route_models = getattr(extractor, "route_models", None)
    if isinstance(route_models, dict):
        normalized = {str(route): str(model) for route, model in route_models.items() if str(model).strip()}
    else:
        normalized = {"combined": fallback_model}
    return identity, normalized


def _extractor_usage(extractor: LiteratureExtractor | None) -> dict[str, Any]:
    usage_method = getattr(extractor, "usage_summary", None)
    if not callable(usage_method):
        return {"by_model": {}, "calls": []}
    value = usage_method()
    return value if isinstance(value, dict) else {"by_model": {}, "calls": []}


def run_literature_scan(
    settings: LiteratureScanSettings,
    config: AppConfig,
    *,
    extractor: LiteratureExtractor | None = None,
    progress: ProgressCallback | None = None,
) -> LiteratureScanResult:
    if not settings.model.strip():
        settings = replace(settings, model=config.ai_model)
    scan_started = time.perf_counter()
    started_at_utc = _utc_now()
    import_run_id = _new_import_run_id()
    inputs = tuple(Path(path).resolve() for path in settings.inputs)
    if not inputs:
        raise LiteratureScannerError("blocked_missing_literature_inputs")
    for path in inputs:
        if not path.is_file():
            raise LiteratureScannerError(f"blocked_missing_literature_input:{path}")
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise LiteratureScannerError(f"blocked_unsupported_literature_input:{path.suffix.lower()}")

    requested_out_dir = settings.out_dir.resolve()
    published_library_present = (requested_out_dir / "library_manifest.json").exists()
    out_dir = (requested_out_dir / "staging" / import_run_id
               if published_library_present else requested_out_dir)
    if published_library_present and progress:
        progress("published_library_staging", {
            "message": "已发布库保持不变；新提取结果保存到待审核区，不自动用于样品鉴定。",
            "active_library": str(requested_out_dir), "staging_dir": str(out_dir),
        })
    out_dir.mkdir(parents=True, exist_ok=True)
    _assert_output_targets_writable(out_dir)
    _bootstrap_existing_import_history(out_dir)
    source_hashes = _source_hashes(inputs)
    staging_dir = out_dir / "ai_staging"
    staging_dir.mkdir(parents=True, exist_ok=True)
    file_rows: list[dict[str, str]] = []
    fulltext_repository = LocalFulltextRepository(config.knowledge_base_dir / "fulltext_repository")
    fulltext_reports: dict[str, dict[str, str]] = {}
    blocked_fulltexts: set[Path] = set()
    primary_fulltexts = [
        path for path in inputs
        if path.suffix.lower() in SUPPORTED_PRIMARY
        and not re.search(r"supp|support|appendix|mmc\d+|table[_ -]?s\d+", path.stem, re.I)
    ]
    supplement_candidates = [path for path in inputs if path not in primary_fulltexts]
    if progress and primary_fulltexts:
        progress("fulltext_audit_started", {"files": len(primary_fulltexts)})
    for primary in primary_fulltexts:
        if len(primary_fulltexts) == 1:
            supplements = [path for path in supplement_candidates if path.suffix.lower() != ".txt" and path != primary]
        else:
            key = re.sub(r"[^a-z0-9]", "", primary.stem.casefold())[:24]
            supplements = [
                path for path in supplement_candidates
                if key and key[:12] in re.sub(r"[^a-z0-9]", "", path.stem.casefold())
            ]
        try:
            package = fulltext_repository.ingest(primary, supplements=supplements)
            report = _read_json(package.completeness_report)
        except Exception as exc:
            report = {"status": "blocked_incomplete_fulltext", "reasons": [f"fulltext_audit_failed:{type(exc).__name__}"]}
            package = None
        reasons = ";".join(str(value) for value in report.get("reasons", []))
        fulltext_reports[str(primary)] = {
            "completeness_status": str(report.get("status", "blocked_incomplete_fulltext")),
            "completeness_report": str(package.completeness_report) if package else "",
            "fulltext_adapter": str(report.get("adapter", "")),
            "supplement_count": str(report.get("supplement_count", len(supplements))),
            "completeness_reasons": reasons,
        }
        if report.get("status") != "ready_for_extraction":
            blocked_fulltexts.add(primary)
            file_rows.append({
                "source_file": str(primary), "route": "fulltext_completeness_audit", "status": "blocked",
                "accepted_rows": "0", "rejected_rows": "0", "reason": reasons or "blocked_incomplete_fulltext",
                **fulltext_reports[str(primary)],
            })
    processable_inputs = [path for path in inputs if path not in blocked_fulltexts]
    structured = [path for path in processable_inputs if path.suffix.lower() in STRUCTURED_SUFFIXES]
    ai_files = [
        path for path in processable_inputs
        if path.suffix.lower() in AI_TEXT_SUFFIXES | SUPPLEMENT_ONLY_SUFFIXES | {".xml", ".html", ".htm"}
    ]
    model_status = "not_used_no_ai_inputs"
    model_identity = settings.model
    route_models: dict[str, str] = {"combined": settings.model}
    active_extractor: LiteratureExtractor | None = None
    snippets_sent = 0
    cache_hits = 0
    ai_candidate_rows: list[dict[str, str]] = []
    ai_activity_rows: list[dict[str, str]] = []
    ai_content_rows: list[dict[str, str]] = []
    route_payloads: list[TriRoutePayload] = []
    ai_failures: list[dict[str, str]] = []
    structured_manifest: dict[str, Any] = {}
    private_manifest: dict[str, Any] = {}

    if structured:
        if progress:
            progress("structured_started", {"files": len(structured)})
        _run_script(
            config,
            "scan_local_literature_ms_tables.py",
            ["--inputs", *[str(path) for path in structured], "--out-dir", str(out_dir)],
        )
        structured_manifest = _read_json(out_dir / "literature_ms_scan_manifest.json")
        by_file = {str(row.get("file", "")): row for row in structured_manifest.get("files", [])}
        for path in structured:
            row = by_file.get(str(path), {})
            file_rows.append(
                {
                    "source_file": str(path),
                    "route": "deterministic_structured_table",
                    "status": "complete",
                    "accepted_rows": str(row.get("accepted_rows", 0)),
                    "rejected_rows": str(row.get("rejected_rows", 0)),
                    "reason": "",
                }
            )
        if progress:
            progress("structured_finished", structured_manifest)
        for path in structured:
            if path.suffix.lower() not in {".csv", ".tsv"}:
                continue
            delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
            try:
                with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                    rows = list(csv.DictReader(handle, delimiter=delimiter))
                route_payloads.append(standardized_table_payload(path, rows))
            except (OSError, csv.Error) as exc:
                ai_failures.append({
                    "source_file": str(path), "status": "blocked", "reason": f"structured_route_failed:{type(exc).__name__}",
                })

    if ai_files and settings.ai_enabled:
        active_extractor = extractor or MiniLiteratureExtractor(config, model=settings.model)
        model_identity, route_models = _extractor_identity(active_extractor, settings.model)
        try:
            model_status = active_extractor.probe()
        except Exception as exc:
            model_status = str(exc)
            for path in ai_files:
                file_rows.append(
                    {
                        "source_file": str(path),
                        "route": "ai_table_extraction",
                        "status": "blocked",
                        "accepted_rows": "0",
                        "rejected_rows": "0",
                        "reason": model_status,
                    }
                )
                ai_failures.append({"source_file": str(path), "status": "blocked", "reason": model_status})
            if progress:
                progress("ai_blocked", {"reason": model_status, "files": len(ai_files)})
        else:
            work: list[SourceSnippet] = []
            for path in ai_files:
                try:
                    snippets = select_candidate_snippets(path, max_snippets=settings.max_snippets_per_file)
                except Exception as exc:
                    reason = str(exc)
                    ai_failures.append({"source_file": str(path), "status": "blocked", "reason": reason})
                    file_rows.append(
                        {
                            "source_file": str(path),
                            "route": "ai_table_extraction",
                            "status": "blocked",
                            "accepted_rows": "0",
                            "rejected_rows": "0",
                            "reason": reason,
                        }
                    )
                    continue
                if not snippets:
                    reason = "no_candidate_ms_table_text"
                    ai_failures.append({"source_file": str(path), "status": "not_admitted", "reason": reason})
                    file_rows.append(
                        {
                            "source_file": str(path),
                            "route": "ai_table_extraction",
                            "status": "not_admitted",
                            "accepted_rows": "0",
                            "rejected_rows": "0",
                            "reason": reason,
                        }
                    )
                    continue
                work.extend(snippets)

            if work and progress:
                progress("ai_started", {"snippets": len(work), "model": model_identity, "route_models": route_models})
            counts_by_file: dict[str, int] = {}
            cache_dir = staging_dir / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            pending_work: list[SourceSnippet] = []
            for snippet in work:
                cache_key = hashlib.sha256(
                    (
                        TRI_ROUTE_PROMPT_VERSION
                        + "|"
                        + model_identity
                        + "|"
                        + snippet.source_sha256
                        + "|"
                        + snippet.location
                        + "|"
                        + snippet.text
                    ).encode("utf-8")
                ).hexdigest()
                cache_path = cache_dir / f"{cache_key}.json"
                cached = _read_json(cache_path)
                cached_payload = payload_from_cache(cached.get("routes", {})) if cached.get("model") == model_identity else None
                if cached_payload is not None:
                    route_payloads.append(cached_payload)
                    ai_candidate_rows.extend(cached_payload.ms_rows)
                    ai_activity_rows.extend(cached_payload.activity_rows)
                    ai_content_rows.extend(cached_payload.content_rows)
                    counts_by_file[str(snippet.source_file)] = (
                        counts_by_file.get(str(snippet.source_file), 0) + cached_payload.total_rows
                    )
                    cache_hits += 1
                else:
                    pending_work.append(snippet)
            with ThreadPoolExecutor(max_workers=max(1, min(settings.max_workers, 12))) as executor:
                futures = {executor.submit(_extract_route_payload, active_extractor, snippet): snippet for snippet in pending_work}
                for future in as_completed(futures):
                    snippet = futures[future]
                    snippets_sent += 1
                    try:
                        rows = future.result()
                    except Exception as exc:
                        reason = str(exc)
                        ai_failures.append(
                            {
                                "source_file": str(snippet.source_file),
                                "source_location": snippet.location,
                                "status": "blocked",
                                "reason": reason,
                            }
                        )
                    else:
                        route_payloads.append(rows)
                        ai_candidate_rows.extend(rows.ms_rows)
                        ai_activity_rows.extend(rows.activity_rows)
                        ai_content_rows.extend(rows.content_rows)
                        key = str(snippet.source_file)
                        counts_by_file[key] = counts_by_file.get(key, 0) + rows.total_rows
                        cache_key = hashlib.sha256(
                            (
                                TRI_ROUTE_PROMPT_VERSION
                                + "|"
                                + model_identity
                                + "|"
                                + snippet.source_sha256
                                + "|"
                                + snippet.location
                                + "|"
                                + snippet.text
                            ).encode("utf-8")
                        ).hexdigest()
                        (cache_dir / f"{cache_key}.json").write_text(
                            json.dumps({"model": model_identity, "routes": rows.to_cache()}, ensure_ascii=True, indent=2)
                            + "\n",
                            encoding="utf-8",
                        )
                    if progress:
                        progress(
                            "ai_progress",
                            {
                                "completed": snippets_sent + cache_hits,
                                "total": len(work),
                                "candidate_rows": len(ai_candidate_rows) + len(ai_activity_rows) + len(ai_content_rows),
                                "cache_hits": cache_hits,
                            },
                        )
            existing_ai_paths = {row["source_file"] for row in file_rows}
            for path in ai_files:
                if str(path) in existing_ai_paths:
                    continue
                file_rows.append(
                    {
                        "source_file": str(path),
                        "route": "ai_table_extraction",
                        "status": "extracted_pending_admission",
                        "accepted_rows": str(counts_by_file.get(str(path), 0)),
                        "rejected_rows": "0",
                        "reason": "",
                    }
                )
    elif ai_files:
        model_status = "not_used_ai_disabled"
        for path in ai_files:
            file_rows.append(
                {
                    "source_file": str(path),
                    "route": "ai_table_extraction",
                    "status": "not_used",
                    "accepted_rows": "0",
                    "rejected_rows": "0",
                    "reason": model_status,
                }
            )

    candidate_path = staging_dir / "ai_extracted_candidate_rows.csv"
    activity_candidate_path = staging_dir / "ai_extracted_activity_rows.csv"
    content_candidate_path = staging_dir / "ai_extracted_content_rows.csv"
    failures_path = staging_dir / "ai_extraction_failures.csv"
    _write_csv(candidate_path, ai_candidate_rows)
    _write_csv(activity_candidate_path, ai_activity_rows)
    _write_csv(content_candidate_path, ai_content_rows)
    _write_csv(failures_path, ai_failures)
    if ai_candidate_rows:
        _run_script(
            config,
            "build_private_literature_ms_library.py",
            ["--inputs", str(candidate_path), "--out-dir", str(out_dir)],
        )
        private_manifest = _read_json(out_dir / "private_literature_ms_library_manifest.json")

    accepted_this_run = int(structured_manifest.get("accepted_rows_this_run", 0) or 0) + int(
        private_manifest.get("accepted_rows_this_run", 0) or 0
    )
    rejected_this_run = int(structured_manifest.get("rejected_rows_this_run", 0) or 0) + int(
        private_manifest.get("rejected_rows_this_run", 0) or 0
    )
    evidence_rows = _read_csv(out_dir / "private_literature_ms_evidence.csv")
    quality_dir = out_dir / "quality_audit"
    quality_summary_path = quality_dir / "literature_extraction_quality_summary.json"
    quality_status = "not_run_no_evidence"
    if evidence_rows:
        if progress:
            progress("quality_started", {"rows": len(evidence_rows)})
        quality_args = [
            "--evidence",
            str(out_dir / "private_literature_ms_evidence.csv"),
            "--out-dir",
            str(quality_dir),
            "--no-source-replay",
        ]
        rejection_path = out_dir / "private_literature_ms_rejections.csv"
        if rejection_path.is_file():
            quality_args.extend(["--rejections", str(rejection_path)])
        try:
            _run_script(config, "audit_literature_extraction_quality.py", quality_args)
        except LiteratureScannerError as exc:
            quality_status = str(exc)
        else:
            quality_summary = _read_json(quality_summary_path)
            quality_status = str(quality_summary.get("status") or "blocked_quality_summary_missing_status")
        if progress:
            progress("quality_finished", {"status": quality_status, "summary": str(quality_summary_path)})
    accepted_by_file: dict[str, int] = {}
    for row in evidence_rows:
        source_file = str(row.get("source_file", "") or "")
        if source_file:
            accepted_by_file[source_file] = accepted_by_file.get(source_file, 0) + 1
    for row in file_rows:
        row.update(fulltext_reports.get(row.get("source_file", ""), {}))
        if row.get("route") != "ai_table_extraction" or row.get("status") != "extracted_pending_admission":
            continue
        accepted = accepted_by_file.get(row.get("source_file", ""), 0)
        row["accepted_rows"] = str(accepted)
        row["status"] = "complete_admission" if accepted else "not_admitted"
        if not accepted:
            row["reason"] = "candidate_rows_rejected_by_deterministic_gate"

    merged_routes = merge_payloads(route_payloads)
    validated_routes, tri_route_rejections = validate_payload(merged_routes)
    current_input_paths = {str(path.resolve()).casefold() for path in inputs}
    ms_rows_this_run: list[dict[str, str]] = []
    for row in evidence_rows:
        source_file = str(row.get("source_file", "") or "").strip()
        if not source_file:
            continue
        try:
            source_key = str(Path(source_file).resolve()).casefold()
        except OSError:
            source_key = source_file.casefold()
        if source_key in current_input_paths:
            ms_rows_this_run.append(row)
    tri_route_dir = out_dir / "tri_route"
    tri_run_dir = tri_route_dir / "runs" / import_run_id
    tri_ms_path = tri_run_dir / "ms_evidence.csv"
    tri_activity_path = tri_run_dir / "compound_and_mixture_activity.csv"
    tri_content_path = tri_run_dir / "mixture_composition.csv"
    tri_rejection_path = tri_run_dir / "rejections.csv"
    write_route_csv(tri_ms_path, ms_rows_this_run)
    write_route_csv(tri_activity_path, validated_routes.activity_rows)
    write_route_csv(tri_content_path, validated_routes.content_rows)
    write_route_csv(tri_rejection_path, tri_route_rejections)
    # Stable top-level copies are the latest-run convenience view; history manifests
    # always point to the immutable run directory above.
    write_route_csv(tri_route_dir / "ms_evidence.csv", ms_rows_this_run)
    write_route_csv(tri_route_dir / "compound_and_mixture_activity.csv", validated_routes.activity_rows)
    write_route_csv(tri_route_dir / "mixture_composition.csv", validated_routes.content_rows)
    write_route_csv(tri_route_dir / "rejections.csv", tri_route_rejections)
    evidence_import_run_id = ""
    evidence_import_status = "not_run_no_validated_route_rows"
    evidence_import_error = ""
    if ms_rows_this_run or validated_routes.activity_rows or validated_routes.content_rows:
        try:
            evidence_store = EvidenceStore(config.knowledge_base_dir / "plantms_evidence.sqlite")
            imported = evidence_store.import_csv_evidence(
                ms_path=tri_ms_path,
                activity_path=tri_activity_path,
                content_path=tri_content_path,
                source_label="literature_tri_route_v1",
            )
            evidence_import_run_id = imported.import_run_id
            evidence_import_status = imported.status
        except Exception as exc:
            evidence_import_status = "blocked_evidence_store_import"
            evidence_import_error = f"{type(exc).__name__}:{exc}"[:500]
            ai_failures.append({"source_file": "", "status": "blocked", "reason": evidence_import_error})

    pure_activity_rows = [
        row for row in validated_routes.activity_rows
        if str(row.get("activity_object", "")).strip().casefold() == "compound"
    ]
    mixture_activity_rows = [
        row for row in validated_routes.activity_rows
        if str(row.get("activity_object", "")).strip().casefold() in {"sample", "fraction", "extract", "material"}
    ]
    activity_mixture_keys = {
        (
            str(row.get("doi", "")).strip().casefold(),
            str(row.get("sample_label", "")).strip().casefold(),
            str(row.get("fraction_label", "")).strip().casefold(),
        )
        for row in mixture_activity_rows
        if row.get("sample_label") or row.get("fraction_label")
    }
    content_mixture_keys = {
        (
            str(row.get("doi", "")).strip().casefold(),
            str(row.get("sample_label", "")).strip().casefold(),
            str(row.get("fraction_label", "")).strip().casefold(),
        )
        for row in validated_routes.content_rows
        if row.get("sample_label") or row.get("fraction_label")
    }
    paired_mixture_count = len(activity_mixture_keys & content_mixture_keys)
    tri_route_status = (
        "complete_tri_route_evidence_import"
        if evidence_import_status in {"complete", "complete_idempotent"}
        else evidence_import_status
    )
    tri_route_manifest = {
        "schema_version": 1,
        "prompt_version": TRI_ROUTE_PROMPT_VERSION,
        "import_run_id": import_run_id,
        "created_at_utc": _utc_now(),
        "status": tri_route_status,
        "model": model_identity,
        "route_models": route_models,
        "model_usage": _extractor_usage(active_extractor),
        "source_files": len(inputs),
        "candidate_counts": {
            "ms": len(merged_routes.ms_rows),
            "activity": len(merged_routes.activity_rows),
            "content": len(merged_routes.content_rows),
        },
        "validated_counts": {
            "ms": len(ms_rows_this_run),
            "activity": len(validated_routes.activity_rows),
            "pure_compound_activity": len(pure_activity_rows),
            "mixture_activity": len(mixture_activity_rows),
            "content": len(validated_routes.content_rows),
            "paired_mixtures": paired_mixture_count,
        },
        "rejected_count": len(tri_route_rejections),
        "evidence_import_run_id": evidence_import_run_id,
        "evidence_import_status": evidence_import_status,
        "evidence_import_error": evidence_import_error,
        "training_export_allowed": False,
        "training_export_rule": "only manually admitted EvidenceStore rows may enter ModelPackage",
        "outputs": {
            "ms": str(tri_ms_path), "activity": str(tri_activity_path), "content": str(tri_content_path),
            "rejections": str(tri_rejection_path),
        },
    }
    tri_route_manifest_path = tri_route_dir / "tri_route_manifest.json"
    tri_history_path = tri_route_dir / "history" / f"{import_run_id}.json"
    tri_route_manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tri_history_path.parent.mkdir(parents=True, exist_ok=True)
    tri_route_text = json.dumps(tri_route_manifest, ensure_ascii=False, indent=2) + "\n"
    tri_route_manifest_path.write_text(tri_route_text, encoding="utf-8")
    tri_history_path.write_text(tri_route_text, encoding="utf-8")
    distinct_dois = len({row.get("doi", "") for row in evidence_rows if row.get("doi", "")})
    tables_scanned = int(structured_manifest.get("tables_scanned", 0) or 0)
    blocked_ai = bool(ai_files and settings.ai_enabled and not model_status.startswith("verified"))
    ai_runtime_errors = bool(
        model_status.startswith("verified")
        and any(row.get("status") == "blocked" for row in ai_failures)
    )
    status = "complete_literature_sidecar_scan"
    if blocked_ai and structured:
        status = "usable_partial_ai_blocked_structured_complete"
    elif blocked_ai:
        status = "blocked_ai_model_unavailable"
    elif ai_runtime_errors and structured:
        status = "usable_partial_ai_errors_structured_complete"
    elif ai_runtime_errors:
        status = "usable_partial_ai_extraction_errors"
    if evidence_rows and not quality_status.startswith("complete"):
        status = "usable_partial_quality_audit_blocked"
    if blocked_fulltexts:
        status = "usable_partial_fulltext_blocked" if structured or ai_files else "blocked_incomplete_fulltext"
    if evidence_import_status == "blocked_evidence_store_import":
        status = "usable_partial_evidence_store_import_blocked"

    completed_at_utc = _utc_now()
    duration_seconds = round(time.perf_counter() - scan_started, 3)
    run_manifest_path = out_dir / IMPORT_HISTORY_DIRNAME / f"{import_run_id}.json"

    manifest = {
        "schema_version": 3,
        "import_run_id": import_run_id,
        "requested_output_dir": str(requested_out_dir),
        "actual_output_dir": str(out_dir),
        "publication_status": "staging_not_published",
        "active_library_preserved": published_library_present,
        "started_at_utc": started_at_utc,
        "completed_at_utc": completed_at_utc,
        "duration_seconds": duration_seconds,
        "status": status,
        "input_files": len(inputs),
        "tables_scanned": tables_scanned,
        "structured_files": len(structured),
        "ai_files": len(ai_files),
        "ai_enabled": settings.ai_enabled,
        "ai_model": model_identity,
        "route_models": route_models,
        "model_usage": _extractor_usage(active_extractor),
        "ai_model_status": model_status,
        "snippets_sent": snippets_sent,
        "cache_hits": cache_hits,
        "ai_candidate_rows": len(ai_candidate_rows) + len(ai_activity_rows) + len(ai_content_rows),
        "tri_route": {
            "status": tri_route_status,
            "ms_rows": len(ms_rows_this_run),
            "activity_rows": len(validated_routes.activity_rows),
            "content_rows": len(validated_routes.content_rows),
            "rejected_rows": len(tri_route_rejections),
            "evidence_import_run_id": evidence_import_run_id,
        },
        "accepted_rows_this_run": accepted_this_run,
        "rejected_rows_this_run": rejected_this_run,
        "total_private_evidence_rows": len(evidence_rows),
        "distinct_dois": distinct_dois,
        "quality_audit_status": quality_status,
        "fulltext_audit": {
            "audited": len(primary_fulltexts), "ready": len(primary_fulltexts) - len(blocked_fulltexts),
            "blocked": len(blocked_fulltexts), "repository": str(fulltext_repository.root),
        },
        "distribution_scope": "user_private_local_only",
        "bundled_distribution_allowed": False,
        "public_release_eligible": False,
        "public_release_status": "held_private_pending_license_review",
        "files": file_rows,
        "outputs": {
            "private_evidence": str(out_dir / "private_literature_ms_evidence.csv"),
            "private_rejections": str(out_dir / "private_literature_ms_rejections.csv"),
            "ai_candidates": str(candidate_path),
            "ai_activity_candidates": str(activity_candidate_path),
            "ai_content_candidates": str(content_candidate_path),
            "ai_failures": str(failures_path),
            "tri_route_manifest": str(tri_route_manifest_path),
            "import_runs": str(out_dir / IMPORT_RUNS_FILENAME),
            "import_files": str(out_dir / IMPORT_FILES_FILENAME),
            "public_release_registry": str(out_dir / PUBLIC_RELEASE_REGISTRY_FILENAME),
            "run_manifest": str(run_manifest_path),
            "quality_summary": str(quality_summary_path),
        },
        "hard_statement": (
            "The configured literature model extracts candidate table fields only. Deterministic admission remains mandatory, "
            "and literature evidence never confirms the current sample identity."
        ),
    }
    manifest_path = out_dir / "literature_sidecar_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    run_manifest_path = _record_import_manifest(out_dir, manifest, source_hashes, evidence_rows)
    if progress:
        progress("finished", manifest)
    return LiteratureScanResult(
        status=status,
        manifest_path=manifest_path,
        input_files=len(inputs),
        tables_scanned=tables_scanned,
        structured_files=len(structured),
        ai_files=len(ai_files),
        snippets_sent=snippets_sent,
        cache_hits=cache_hits,
        ai_candidate_rows=len(ai_candidate_rows),
        accepted_rows_this_run=accepted_this_run,
        rejected_rows_this_run=rejected_this_run,
        total_private_evidence_rows=len(evidence_rows),
        distinct_dois=distinct_dois,
        model=model_identity,
        model_status=model_status,
        import_run_id=import_run_id,
        run_manifest_path=run_manifest_path,
        file_rows=tuple(file_rows),
        quality_status=quality_status,
        quality_summary_path=quality_summary_path if quality_summary_path.is_file() else None,
        tri_route_manifest_path=tri_route_manifest_path,
        ms_rows_this_run=len(ms_rows_this_run),
        activity_rows_this_run=len(validated_routes.activity_rows),
        content_rows_this_run=len(validated_routes.content_rows),
        evidence_import_run_id=evidence_import_run_id,
    )
