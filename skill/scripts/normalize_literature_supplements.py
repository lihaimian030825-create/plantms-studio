#!/usr/bin/env python
"""Normalize DOI-linked literature supplements into scanner-ready private inputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from build_private_literature_ms_library import ensure_private_output_path


TABLE_SUFFIXES = {".doc", ".docx", ".xls", ".xlsx", ".csv", ".tsv", ".html", ".htm", ".xml"}
TEXT_SUFFIXES = {".pdf", ".txt", ".md"}
NON_TABULAR_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff"}
SUPPORTED_SUFFIXES = TABLE_SUFFIXES | TEXT_SUFFIXES | NON_TABULAR_IMAGE_SUFFIXES


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_stem(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned[:180] or "supplement"


def metadata_head(row: dict[str, Any]) -> str:
    fields = {
        "citation_doi": row.get("doi", ""),
        "citation_title": row.get("paper_title", row.get("title", "")),
        "citation_journal_title": row.get("journal", ""),
        "citation_publication_date": row.get("year", ""),
        "citation_public_url": row.get("article_url", row.get("source_url", "")),
        "supplementary_source_url": row.get("source_url", ""),
    }
    return "".join(
        f'<meta name="{name}" content="{html.escape(str(value or ''), quote=True)}">'
        for name, value in fields.items()
    )


def tables_to_html(tables: list[tuple[str, list[list[str]]]], row: dict[str, Any]) -> str:
    parts = ["<!doctype html><html><head>", metadata_head(row), "</head><body>"]
    for caption, grid in tables:
        parts.append(f"<table><caption>{html.escape(caption)}</caption>")
        for source_row in grid:
            parts.append("<tr>")
            for value in source_row:
                parts.append(f"<td>{html.escape(str(value or ''))}</td>")
            parts.append("</tr>")
        parts.append("</table>")
    parts.append("</body></html>")
    return "".join(parts)


def read_docx_tables(path: Path) -> list[tuple[str, list[list[str]]]]:
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("blocked_python_docx_missing") from exc
    try:
        document = Document(str(path))
        tables: list[tuple[str, list[list[str]]]] = []
        for index, table in enumerate(document.tables, start=1):
            grid = [[cell.text.strip() for cell in source_row.cells] for source_row in table.rows]
            if any(any(value for value in source_row) for source_row in grid):
                tables.append((f"Supplementary table {index}", grid))
        return tables
    except (IndexError, ValueError):
        return read_docx_tables_from_xml(path)


def read_docx_tables_from_xml(path: Path) -> list[tuple[str, list[list[str]]]]:
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    tables: list[tuple[str, list[list[str]]]] = []
    for index, table in enumerate(root.findall(".//w:tbl", namespace), start=1):
        grid: list[list[str]] = []
        for row in table.findall("./w:tr", namespace):
            values: list[str] = []
            for cell in row.findall("./w:tc", namespace):
                parts = [node.text or "" for node in cell.findall(".//w:t", namespace)]
                values.append(" ".join(part.strip() for part in parts if part.strip()))
            if any(values):
                grid.append(values)
        if grid:
            tables.append((f"Supplementary table {index}", grid))
    return tables


def normalize_xml(path: Path, row: dict[str, Any], out_path: Path) -> None:
    source = path.read_text(encoding="utf-8", errors="replace")
    root = ET.fromstring(source)
    article = ET.Element("article")
    front = ET.SubElement(article, "front")
    meta = ET.SubElement(front, "article-meta")
    ET.SubElement(meta, "article-id", {"pub-id-type": "doi"}).text = str(row.get("doi", ""))
    title_group = ET.SubElement(meta, "title-group")
    ET.SubElement(title_group, "article-title").text = str(row.get("paper_title", row.get("title", "")))
    body = ET.SubElement(article, "body")
    body.append(root)
    out_path.write_text(ET.tostring(article, encoding="unicode"), encoding="utf-8")


def read_xlsx_tables(path: Path) -> list[tuple[str, list[list[str]]]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("blocked_openpyxl_missing") from exc
    workbook = load_workbook(path, read_only=True, data_only=True)
    tables: list[tuple[str, list[list[str]]]] = []
    try:
        for sheet in workbook.worksheets:
            grid: list[list[str]] = []
            for values in sheet.iter_rows(values_only=True):
                source_row = ["" if value is None else str(value) for value in values]
                while source_row and not source_row[-1]:
                    source_row.pop()
                if source_row and any(source_row):
                    grid.append(source_row)
            if grid:
                tables.append((f"Supplementary sheet: {sheet.title}", grid))
    finally:
        workbook.close()
    return tables


def read_delimited_tables(path: Path) -> list[tuple[str, list[list[str]]]]:
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        grid = [[str(value) for value in source_row] for source_row in csv.reader(handle, delimiter=delimiter)]
    return [(f"Supplementary table: {path.name}", grid)] if grid else []


def convert_word_doc(path: Path, out_path: Path) -> None:
    if os.name != "nt":
        raise RuntimeError("blocked_word_com_requires_windows")
    try:
        import win32com.client
    except ImportError as exc:
        raise RuntimeError("blocked_pywin32_missing") from exc
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    document = None
    try:
        document = word.Documents.Open(str(path.resolve()), ReadOnly=True, AddToRecentFiles=False)
        document.SaveAs2(str(out_path.resolve()), FileFormat=16)
    finally:
        if document is not None:
            document.Close(False)
        word.Quit()


def convert_excel_xls(path: Path, out_path: Path) -> None:
    if os.name != "nt":
        raise RuntimeError("blocked_excel_com_requires_windows")
    try:
        import win32com.client
    except ImportError as exc:
        raise RuntimeError("blocked_pywin32_missing") from exc
    excel = win32com.client.DispatchEx("Excel.Application")
    excel.Visible = False
    excel.DisplayAlerts = False
    workbook = None
    try:
        workbook = excel.Workbooks.Open(str(path.resolve()), ReadOnly=True)
        workbook.SaveAs(str(out_path.resolve()), FileFormat=51)
    finally:
        if workbook is not None:
            workbook.Close(False)
        excel.Quit()


def extract_pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("blocked_pypdf_missing") from exc
    reader = PdfReader(str(path))
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def normalize_one(row: dict[str, Any], out_dir: Path, index: int) -> dict[str, Any]:
    source = Path(str(row.get("local_path", ""))).resolve()
    result = {
        "index": index,
        "doi": str(row.get("doi", "")),
        "paper_title": str(row.get("paper_title", row.get("title", ""))),
        "source_url": str(row.get("source_url", "")),
        "source_file": str(source),
        "source_sha256": "",
        "normalized_file": "",
        "normalized_type": "",
        "tables_found": 0,
        "status": "",
        "reason": "",
        "distribution_scope": "user_private_local_only",
        "bundled_distribution_allowed": False,
    }
    if not source.is_file():
        result.update(status="blocked_missing_supplement_file", reason="local_path_not_found")
        return result
    suffix = source.suffix.lower()
    result["source_sha256"] = file_sha256(source)
    if suffix not in SUPPORTED_SUFFIXES:
        result.update(status="blocked_unsupported_supplement_type", reason=suffix or "no_suffix")
        return result

    if suffix in NON_TABULAR_IMAGE_SUFFIXES:
        result.update(status="not_used_non_tabular_image", reason="image_ocr_not_admitted_without_manual_verification")
        return result

    prefix = safe_stem(f"{row.get('doi', '')}__{index:04d}__{source.stem}")
    try:
        if suffix in {".doc", ".docx", ".xls", ".xlsx", ".csv", ".tsv"}:
            working = source
            temporary_working: Path | None = None
            try:
                if suffix in {".doc", ".xls"}:
                    legacy_dir = out_dir / ".legacy_conversion"
                    legacy_dir.mkdir(parents=True, exist_ok=True)
                    converted_suffix = ".docx" if suffix == ".doc" else ".xlsx"
                    temporary_working = legacy_dir / f"{prefix}{converted_suffix}"
                    working = temporary_working
                    if suffix == ".doc":
                        convert_word_doc(source, working)
                    else:
                        convert_excel_xls(source, working)
                if working.suffix.lower() == ".docx":
                    tables = read_docx_tables(working)
                elif working.suffix.lower() == ".xlsx":
                    tables = read_xlsx_tables(working)
                else:
                    tables = read_delimited_tables(working)
            finally:
                if temporary_working is not None:
                    temporary_working.unlink(missing_ok=True)
            normalized = out_dir / f"{prefix}.html"
            normalized.write_text(tables_to_html(tables, row), encoding="utf-8")
            result.update(
                normalized_file=str(normalized),
                normalized_type="structured_html",
                tables_found=len(tables),
                status="complete_structured_supplement" if tables else "usable_partial_no_tables_found",
            )
        elif suffix in {".html", ".htm"}:
            source_text = source.read_text(encoding="utf-8", errors="replace")
            normalized = out_dir / f"{prefix}.html"
            normalized.write_text(
                "<!doctype html><html><head>" + metadata_head(row) + "</head><body>" + source_text + "</body></html>",
                encoding="utf-8",
            )
            result.update(normalized_file=str(normalized), normalized_type="structured_html", status="complete_structured_supplement")
        elif suffix == ".xml":
            normalized = out_dir / f"{prefix}.xml"
            normalize_xml(source, row, normalized)
            result.update(normalized_file=str(normalized), normalized_type="structured_xml", status="complete_structured_supplement")
        else:
            text = extract_pdf_text(source) if suffix == ".pdf" else source.read_text(encoding="utf-8", errors="replace")
            normalized = out_dir / f"{prefix}.txt"
            header = (
                f"DOI: {row.get('doi', '')}\nPaper title: {row.get('paper_title', row.get('title', ''))}\n"
                f"Journal: {row.get('journal', '')}\nYear: {row.get('year', '')}\n"
                f"Supplement URL: {row.get('source_url', '')}\n\n"
            )
            normalized.write_text(header + text, encoding="utf-8")
            result.update(normalized_file=str(normalized), normalized_type="ai_text_candidate", status="complete_text_supplement")
    except Exception as exc:
        result.update(status="blocked_supplement_normalization_failed", reason=f"{type(exc).__name__}:{exc}"[:300])
    return result


def load_manifest(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(payload, dict):
        payload = payload.get("files", payload.get("attachments", []))
    if not isinstance(payload, list) or not all(isinstance(row, dict) for row in payload):
        raise SystemExit("blocked_invalid_supplement_manifest")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    ensure_private_output_path(args.out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows = load_manifest(args.manifest)
    normalized = [normalize_one(row, args.out_dir, index) for index, row in enumerate(rows, 1)]
    outputs = [row["normalized_file"] for row in normalized if row.get("normalized_file")]
    summary = {
        "schema_version": 1,
        "status": "complete_supplement_normalization" if all(row["status"].startswith(("complete", "usable_partial")) for row in normalized) else "usable_partial_supplement_blocks_present",
        "input_files": len(rows),
        "normalized_files": len(outputs),
        "structured_files": sum(row.get("normalized_type") == "structured_html" for row in normalized),
        "ai_text_files": sum(row.get("normalized_type") == "ai_text_candidate" for row in normalized),
        "blocked_files": sum(row.get("status", "").startswith("blocked") for row in normalized),
        "tables_found": sum(int(row.get("tables_found", 0)) for row in normalized),
        "distribution_scope": "user_private_local_only",
        "bundled_distribution_allowed": False,
        "files": normalized,
        "outputs": outputs,
    }
    manifest_path = args.out_dir / "supplement_normalization_manifest.json"
    manifest_path.write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

