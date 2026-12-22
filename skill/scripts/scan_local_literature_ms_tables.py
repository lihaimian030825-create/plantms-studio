#!/usr/bin/env python
"""Batch-scan local full-text HTML/XML and structured tables into a private MS evidence library."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from build_private_literature_ms_library import (
    ensure_private_output_path,
    merge_unique,
    private_row,
    read_csv,
    write_csv,
)
from harvest_open_literature_ms_evidence import (
    clean_text,
    deduplicate_rejection_rows,
    extract_table_rows,
    local_name,
    normalize_existing_rows_with_rejections,
    normalize_doi,
    node_text,
)


class HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.metadata: dict[str, str] = {}
        self.tables: list[tuple[str, list[list[str]]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell_parts: list[str] | None = None
        self._caption_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {key.lower(): str(value or "") for key, value in attrs}
        lowered = tag.lower()
        if lowered == "meta":
            key = (attrs_map.get("name") or attrs_map.get("property") or "").lower()
            value = attrs_map.get("content", "").strip()
            if key and value and key not in self.metadata:
                self.metadata[key] = value
        elif lowered == "table" and self._table is None:
            self._table = []
        elif lowered == "caption" and self._table is not None:
            self._caption_parts = []
        elif lowered == "tr" and self._table is not None:
            self._row = []
        elif lowered in {"th", "td"} and self._row is not None:
            self._cell_parts = []

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)
        if self._caption_parts is not None:
            self._caption_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"th", "td"} and self._cell_parts is not None and self._row is not None:
            self._row.append(clean_text(" ".join(self._cell_parts)))
            self._cell_parts = None
        elif lowered == "tr" and self._row is not None and self._table is not None:
            if any(cell for cell in self._row):
                self._table.append(self._row)
            self._row = None
        elif lowered == "table" and self._table is not None:
            caption = clean_text(" ".join(self._caption_parts or []))
            if self._table:
                self.tables.append((caption, self._table))
            self._table = None
            self._caption_parts = None


def html_root(parser: HtmlTableParser) -> ET.Element:
    root = ET.Element("article")
    for index, (caption_text, grid) in enumerate(parser.tables, start=1):
        wrapper = ET.SubElement(root, "table-wrap", {"id": f"local_table_{index}"})
        ET.SubElement(wrapper, "label").text = f"Table {index}"
        caption = ET.SubElement(wrapper, "caption")
        ET.SubElement(caption, "p").text = caption_text
        table = ET.SubElement(wrapper, "table")
        for source_row in grid:
            tr = ET.SubElement(table, "tr")
            for value in source_row:
                ET.SubElement(tr, "td").text = value
    return root


def first_xml_text(root: ET.Element, names: set[str], attr: tuple[str, str] | None = None) -> str:
    for node in root.iter():
        if local_name(node.tag) not in names:
            continue
        if attr and node.attrib.get(attr[0], "").lower() != attr[1].lower():
            continue
        value = clean_text(node_text(node))
        if value:
            return value
    return ""


def doi_from_text(value: str) -> str:
    match = re.search(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", value, flags=re.I)
    return normalize_doi(match.group(0)) if match else ""


def article_from_html(path: Path, parser: HtmlTableParser, full_text: str) -> dict[str, str]:
    meta = parser.metadata
    doi = normalize_doi(meta.get("citation_doi", "")) or doi_from_text(full_text)
    date = meta.get("citation_publication_date", "") or meta.get("citation_date", "")
    year_match = re.search(r"(?:19|20)\d{2}", date)
    return {
        "doi": doi,
        "pmcid": "LOCAL_" + hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:10],
        "title": meta.get("citation_title", "") or meta.get("dc.title", "") or path.stem,
        "journal": meta.get("citation_journal_title", "") or meta.get("prism.publicationname", ""),
        "year": year_match.group(0) if year_match else "",
        "fulltext_url": meta.get("citation_public_url", "") or str(path),
        "license": "institutional_subscription_access_not_redistributable",
    }


def article_from_xml(path: Path, root: ET.Element, full_text: str) -> dict[str, str]:
    doi = first_xml_text(root, {"article-id"}, ("pub-id-type", "doi")) or doi_from_text(full_text)
    year = first_xml_text(root, {"year"})
    return {
        "doi": normalize_doi(doi),
        "pmcid": "LOCAL_" + hashlib.sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:10],
        "title": first_xml_text(root, {"article-title"}) or path.stem,
        "journal": first_xml_text(root, {"journal-title"}),
        "year": year,
        "fulltext_url": str(path),
        "license": "institutional_subscription_access_not_redistributable",
    }


def read_delimited(path: Path) -> list[dict[str, str]]:
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle, delimiter=delimiter))


def scan_file(path: Path) -> tuple[list[dict[str, str]], list[dict[str, str]], int]:
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        accepted, rejected = normalize_existing_rows_with_rejections(
            [private_row(row) for row in read_delimited(path)]
        )
        return [private_row({**row, "source_file": str(path)}) for row in accepted], [
            {**row, "source_file": str(path)} for row in rejected
        ], 1

    full_text = path.read_text(encoding="utf-8", errors="replace")
    if suffix in {".html", ".htm"}:
        parser = HtmlTableParser()
        parser.feed(full_text)
        root = html_root(parser)
        article = article_from_html(path, parser, full_text)
        table_count = len(parser.tables)
    elif suffix == ".xml":
        root = ET.fromstring(full_text)
        article = article_from_xml(path, root, full_text)
        table_count = sum(1 for node in root.iter() if local_name(node.tag) == "table-wrap")
    else:
        return [], [{"source_file": str(path), "reason": "unsupported_file_type"}], 0

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    accepted, rejected = extract_table_rows(root, article, digest)
    return [private_row({**row, "source_file": str(path)}) for row in accepted], [
        {**row, "source_file": str(path)} for row in rejected
    ], table_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", nargs="*", type=Path, default=[])
    parser.add_argument("--input-dirs", nargs="*", type=Path, default=[])
    parser.add_argument("--article-manifests", nargs="*", type=Path, default=[])
    parser.add_argument("--normalization-manifests", nargs="*", type=Path, default=[])
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    supported = {".html", ".htm", ".xml", ".csv", ".tsv"}
    inputs = list(args.inputs)
    for directory in args.input_dirs:
        if not directory.is_dir():
            raise SystemExit(f"blocked_missing_literature_scan_input_dir:{directory}")
        inputs.extend(path for path in sorted(directory.rglob("*")) if path.is_file() and path.suffix.lower() in supported)
    for manifest_path in args.article_manifests:
        if not manifest_path.is_file():
            raise SystemExit(f"blocked_missing_literature_article_manifest:{manifest_path}")
        payload = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, list):
            raise SystemExit(f"blocked_invalid_literature_article_manifest:{manifest_path}")
        for row in payload:
            path = Path(str(row.get("structured_html", ""))) if isinstance(row, dict) else Path()
            if path.suffix.lower() in supported:
                inputs.append(path)
    for manifest_path in args.normalization_manifests:
        if not manifest_path.is_file():
            raise SystemExit(f"blocked_missing_literature_normalization_manifest:{manifest_path}")
        payload = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        manifest_inputs = payload.get("outputs", [])
        if not isinstance(manifest_inputs, list):
            raise SystemExit(f"blocked_invalid_literature_normalization_manifest:{manifest_path}")
        for raw_path in manifest_inputs:
            path = Path(str(raw_path))
            if path.suffix.lower() in supported:
                inputs.append(path)
    inputs = list(dict.fromkeys(path.resolve() for path in inputs))
    if not inputs:
        raise SystemExit("blocked_missing_literature_scan_inputs")

    ensure_private_output_path(args.out_dir)
    for path in inputs:
        if not path.is_file():
            raise SystemExit(f"blocked_missing_literature_scan_input:{path}")

    evidence_path = args.out_dir / "private_literature_ms_evidence.csv"
    rejection_path = args.out_dir / "private_literature_ms_rejections.csv"
    existing = read_csv(evidence_path)
    existing_rejections = read_csv(rejection_path)
    accepted_this_run: list[dict[str, str]] = []
    rejected_this_run: list[dict[str, str]] = []
    scanned_tables = 0
    per_file: list[dict[str, object]] = []
    for path in inputs:
        accepted, rejected, table_count = scan_file(path)
        accepted_this_run.extend(accepted)
        rejected_this_run.extend(rejected)
        scanned_tables += table_count
        per_file.append(
            {
                "file": str(path),
                "tables_scanned": table_count,
                "accepted_rows": len(accepted),
                "rejected_rows": len(rejected),
            }
        )

    combined = merge_unique(existing + accepted_this_run)
    combined_rejections = deduplicate_rejection_rows(existing_rejections + rejected_this_run)
    write_csv(evidence_path, combined)
    write_csv(rejection_path, combined_rejections)
    manifest = {
        "schema_version": 1,
        "status": "complete_local_literature_ms_scan" if accepted_this_run else "usable_partial_no_admitted_ms_rows",
        "input_files": len(inputs),
        "tables_scanned": scanned_tables,
        "accepted_rows_this_run": len(accepted_this_run),
        "rejected_rows_this_run": len(rejected_this_run),
        "total_private_evidence_rows": len(combined),
        "total_rejection_rows": len(combined_rejections),
        "distinct_dois": len({row.get("doi", "") for row in combined if row.get("doi", "")}),
        "distribution_scope": "user_private_local_only",
        "bundled_distribution_allowed": False,
        "files": per_file,
        "outputs": {"evidence": str(evidence_path), "rejections": str(rejection_path)},
        "hard_statement": (
            "Only DOI-traceable rows with a compound name, precursor, and lower-mass MS2 product ion are "
            "admitted. Local licensed evidence remains private and never enters the installer."
        ),
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out_dir / "literature_ms_scan_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
