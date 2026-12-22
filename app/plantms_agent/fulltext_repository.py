from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .evidence_store import normalize_doi, stable_uuid


DOI_PATTERN = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", re.I)
SUPPLEMENT_SIGNAL = re.compile(r"supplementary|supporting information|appendix|Table\s+S\d+|Fig(?:ure)?\s+S\d+", re.I)
METHOD_SIGNAL = re.compile(r"materials?\s+and\s+methods?|experimental|methodology", re.I)
RESULT_SIGNAL = re.compile(r"results?(?:\s+and\s+discussion)?|findings", re.I)
MS_SIGNAL = re.compile(r"LC[- ]?MS|UHPLC[- ]?MS|UPLC[- ]?MS|MS/MS|tandem mass|precursor ion|product ion", re.I)
ACTIVITY_SIGNAL = re.compile(r"DPPH|ABTS|FRAP|IC\s*50|MIC|enzyme inhibition|antioxidant|antimicrobial|cytotoxic", re.I)
SUPPORTED_PRIMARY = {".pdf", ".html", ".htm", ".xml"}
SUPPORTED_SUPPLEMENTS = {".pdf", ".html", ".htm", ".xml", ".csv", ".tsv", ".xlsx", ".docx", ".txt"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class FulltextPackageResult:
    package_id: str
    paper_id: str
    package_dir: Path
    status: str
    adapter: str
    completeness_report: Path
    metadata_path: Path

    def to_dict(self) -> dict[str, str]:
        return {
            "package_id": self.package_id,
            "paper_id": self.paper_id,
            "package_dir": str(self.package_dir),
            "status": self.status,
            "adapter": self.adapter,
            "completeness_report": str(self.completeness_report),
            "metadata_path": str(self.metadata_path),
        }


class LocalFulltextRepository:
    """Private, immutable local packages for licensed primary and supplementary files."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def ingest(
        self,
        primary: Path,
        *,
        supplements: list[Path] | None = None,
        doi: str = "",
        journal: str = "",
        source_url: str = "",
        access_scope: str = "institutional_private_local_only",
    ) -> FulltextPackageResult:
        primary = Path(primary).resolve()
        supplements = [Path(path).resolve() for path in (supplements or [])]
        if not primary.is_file() or primary.suffix.lower() not in SUPPORTED_PRIMARY:
            raise ValueError("unsupported or missing primary fulltext")
        for path in supplements:
            if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUPPLEMENTS:
                raise ValueError(f"unsupported or missing supplement: {path}")
        primary_audit = audit_document(primary)
        detected_doi = normalize_doi(doi or primary_audit.get("detected_doi", ""))
        paper_key = detected_doi or sha256(primary)
        paper_id = stable_uuid("paper", paper_key)
        source_hashes = {str(primary): sha256(primary), **{str(path): sha256(path) for path in supplements}}
        package_id = stable_uuid("fulltext_package", paper_id, *sorted(source_hashes.values()))
        package_dir = self.root / paper_id / package_id
        if package_dir.is_dir():
            report = json.loads((package_dir / "completeness_report.json").read_text(encoding="utf-8"))
            return FulltextPackageResult(
                package_id, paper_id, package_dir, str(report["status"]), str(report["adapter"]),
                package_dir / "completeness_report.json", package_dir / "metadata.json",
            )
        adapter = select_adapter(journal, detected_doi, source_url)
        report = build_completeness_report(primary_audit, supplements, detected_doi, adapter)
        metadata = {
            "schema_version": 1,
            "package_id": package_id,
            "paper_id": paper_id,
            "doi": detected_doi,
            "journal": journal,
            "source_url": source_url,
            "access_scope": access_scope,
            "redistribution_allowed": False,
            "adapter": adapter,
            "created_at_utc": _utc_now(),
            "primary": {"file_name": primary.name, "sha256": source_hashes[str(primary)]},
            "supplements": [{"file_name": path.name, "sha256": source_hashes[str(path)]} for path in supplements],
        }
        package_dir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".plantms-fulltext-", dir=package_dir.parent) as temp_name:
            temp = Path(temp_name)
            shutil.copy2(primary, temp / f"article{primary.suffix.lower()}")
            supplement_dir = temp / "supplementary"
            supplement_dir.mkdir()
            for index, path in enumerate(supplements, 1):
                shutil.copy2(path, supplement_dir / f"supplement_{index:03d}{path.suffix.lower()}")
            # Only owned copies are compressed. The selected user files are
            # never modified, and storage support cannot block an import.
            storage = {"policy":"owned_text_lossless_compression_v1", "saved_bytes":0, "processed":0, "skipped":[]}
            if os.name == "nt":
                from .application.windows_storage import compress_verified
                for owned in temp.rglob("*"):
                    if owned.is_file() and owned.suffix.lower() in {".html",".htm",".xml",".csv",".tsv",".txt"}:
                        value = owned.stat()
                        if value.st_size < 65536:
                            continue
                        try:
                            outcome = compress_verified(owned,(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns))
                            storage["saved_bytes"] += outcome["saved_bytes"]
                            storage["processed"] += 1
                        except OSError as exc:
                            storage["skipped"].append({"file":str(owned.relative_to(temp)),"reason":str(exc)})
            metadata["storage"] = storage
            (temp / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (temp / "completeness_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (temp / "file_manifest.json").write_text(
                json.dumps({"schema_version": 1, "files": source_hashes}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            Path(temp).replace(package_dir)
        return FulltextPackageResult(
            package_id, paper_id, package_dir, report["status"], adapter,
            package_dir / "completeness_report.json", package_dir / "metadata.json",
        )


def select_adapter(journal: str, doi: str, source_url: str) -> str:
    text = " ".join((journal, doi, source_url)).casefold()
    if "food chemistry" in text or "sciencedirect.com" in text or doi.startswith("10.1016/"):
        return "elsevier_sciencedirect_local_fulltext_v1"
    if "europepmc" in text or doi.startswith("10.1038/"):
        return "jats_xml_or_local_fulltext_v1"
    return "generic_local_fulltext_v1"


def audit_document(path: Path) -> dict[str, Any]:
    suffix = path.suffix.lower()
    text = ""
    page_count = 0
    parsed_pages = 0
    image_only_pages = 0
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        page_count = len(reader.pages)
        chunks: list[str] = []
        for page in reader.pages:
            page_text = page.extract_text() or ""
            chunks.append(page_text)
            if page_text.strip():
                parsed_pages += 1
            else:
                image_only_pages += 1
        text = "\n".join(chunks)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
        page_count = 1
        parsed_pages = int(bool(text.strip()))
    match = DOI_PATTERN.search(text)
    detected_doi = normalize_doi(match.group(0)) if match else ""
    return {
        "file_name": path.name,
        "sha256": sha256(path),
        "page_count": page_count,
        "parsed_pages": parsed_pages,
        "image_only_pages": image_only_pages,
        "text_chars": len(text),
        "detected_doi": detected_doi,
        "methods_present": bool(METHOD_SIGNAL.search(text)),
        "results_present": bool(RESULT_SIGNAL.search(text)),
        "supplement_reference_present": bool(SUPPLEMENT_SIGNAL.search(text)),
        "ms_signal_present": bool(MS_SIGNAL.search(text)),
        "activity_signal_present": bool(ACTIVITY_SIGNAL.search(text)),
    }


def build_completeness_report(
    primary_audit: dict[str, Any], supplements: list[Path], doi: str, adapter: str
) -> dict[str, Any]:
    reasons: list[str] = []
    if not doi:
        reasons.append("missing_doi")
    if primary_audit["parsed_pages"] < primary_audit["page_count"]:
        reasons.append("unparsed_or_image_only_pages")
    if not primary_audit["methods_present"]:
        reasons.append("methods_section_not_detected")
    if not primary_audit["results_present"]:
        reasons.append("results_section_not_detected")
    if primary_audit["supplement_reference_present"] and not supplements:
        reasons.append("supplement_referenced_but_not_supplied")
    if not primary_audit["ms_signal_present"] and not primary_audit["activity_signal_present"]:
        reasons.append("no_ms_or_activity_signal")
    blocking = {
        "missing_doi", "unparsed_or_image_only_pages", "supplement_referenced_but_not_supplied",
        "no_ms_or_activity_signal",
    }
    status = "ready_for_extraction" if not (set(reasons) & blocking) else "blocked_incomplete_fulltext"
    return {
        "schema_version": 1,
        "status": status,
        "adapter": adapter,
        "doi": doi,
        "primary": primary_audit,
        "supplement_count": len(supplements),
        "supplement_files": [path.name for path in supplements],
        "reasons": reasons,
        "hard_rule": "A referenced supplement or image-only page must be resolved before the paper is marked fully screened.",
    }
