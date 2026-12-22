#!/usr/bin/env python
"""Harvest DOI-traceable precursor and MS2 table rows from open Europe PMC full text."""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any


DEFAULT_QUERIES = [
    '(TITLE_ABS:"LC-MS/MS" OR TITLE_ABS:"UHPLC-MS/MS" OR TITLE_ABS:"UPLC-MS/MS") '
    'AND (TITLE_ABS:flavonoid OR TITLE_ABS:phenolic OR TITLE_ABS:anthocyanin OR TITLE_ABS:polyphenol) '
    'AND OPEN_ACCESS:Y AND HAS_FT:Y',
    '(TITLE_ABS:"QTOF-MS" OR TITLE_ABS:"Q-TOF-MS" OR TITLE_ABS:"Orbitrap") '
    'AND (TITLE_ABS:plant OR TITLE_ABS:fruit OR TITLE_ABS:berry OR TITLE_ABS:peel OR TITLE_ABS:leaf) '
    'AND OPEN_ACCESS:Y AND HAS_FT:Y',
    '(TITLE_ABS:"HPLC-ESI-MS" OR TITLE_ABS:"HPLC-DAD-ESI-MS" OR TITLE_ABS:"LC-HRMS") '
    'AND (TITLE_ABS:metabolite OR TITLE_ABS:phytochemical OR TITLE_ABS:phenolic) '
    'AND OPEN_ACCESS:Y AND HAS_FT:Y',
    '(TITLE_ABS:proanthocyanidin OR TITLE_ABS:procyanidin OR TITLE_ABS:ellagitannin) '
    'AND (TITLE_ABS:"mass spectrometry" OR TITLE_ABS:"MS/MS") AND OPEN_ACCESS:Y AND HAS_FT:Y',
]

NAME_HEADER = re.compile(r"(?i)compound|metabolite|identification|annotation|analyte|constituent|polyphenol")
PRECURSOR_HEADER = re.compile(
    r"(?i)precursor|parent ion|molecular ion|pseudo.?molecular|deprotonated|protonated|observed m/z|exact m/z|^m/z$"
)
FRAGMENT_HEADER = re.compile(
    r"(?i)ms\s*/\s*ms|ms2|ms\^2|fragment|product ion|production\s*\(?\s*m\s*/\s*z|daughter ion|^\s*q3\s*$"
)
ENERGY_VOLTAGE_HEADER = re.compile(
    r"(?i)collision\s+energy|fragment(?:or|ation)?\s*(?:/|\s)+(?:v(?:oltage)?|energy)|"
    r"fragment(?:ation)?\s+score|\b(?:ce|dp|ep|cxp)\b|\b(?:energy|voltage)\b|"
    r"(?:^|[^a-z])e?v(?:[^a-z]|$)"
)
POLARITY_HEADER = re.compile(r"(?i)ion(?:i[sz]ation)?\W*mode|polarity|esi\W*mode")
ADDUCT_HEADER = re.compile(r"(?i)adduct|ion type|ionic formula|ion formula|molecular species|^\s*ion\s*$")
RT_HEADER = re.compile(r"(?i)retention time|\brt\b")
FORMULA_HEADER = re.compile(r"(?i)formula|elemental composition")
COMMERCIAL_LICENSES = {"cc by", "cc-by", "cc by 4.0", "cc0", "public domain"}
DOI_PATTERN = re.compile(r"^10\.\d{4,9}/\S+$", re.I)
HARVEST_SCHEMA_VERSION = 4
QUARANTINED_SOURCE_DOIS = {"10.3390/molecules30040970"}
EVIDENCE_REQUIRED_FIELDS = [
    "source_id", "source_type", "article_title", "doi", "source_doi", "reference_url", "journal", "year",
    "pmcid", "fulltext_url", "license", "license_url", "commercial_use_allowed", "compound_name",
    "conservative_name", "formula", "formula_precursor_validation", "formula_validation_adduct", "ion_mode",
    "polarity", "polarity_inference_source", "adduct", "reported_adduct", "adduct_parse_status",
    "adduct_charge_correction_status", "precursor_mz", "precursor_cell_raw",
    "precursor_original_decimal_places", "precursor_precision_status", "precursor_column_header",
    "diagnostic_ms2", "fragments", "fragment_column_header", "table_id",
    "table_row_index", "source_location", "continuation_row_count", "continuation_merge_status",
    "xml_sha256", "extraction_status",
]
REJECTION_FIELDS = [
    "doi", "pmcid", "table_id", "table_row_index", "compound_name", "precursor_mz", "formula", "adduct", "reported_adduct",
    "formula_validation_adduct", "adduct_parse_status", "precursor_cell_raw", "precursor_original_decimal_places",
    "precursor_precision_status", "precursor_column_header", "fragment_column_header",
    "polarity_inference_source", "reason", "formula_expected_precursor_mz", "formula_precursor_error_da",
    "table_caption",
]
REJECTION_VALUE_MAX_CHARS = 2_000
MONOISOTOPIC_MASS = {
    "C": 12.0,
    "H": 1.00782503223,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "P": 30.97376199842,
    "S": 31.9720711744,
    "F": 18.99840316273,
    "Cl": 34.968852682,
    "Br": 78.9183376,
    "Na": 22.9897692820,
    "K": 38.9637064864,
}
ADDUCT_MASS_SHIFT = {
    "[M-H]-": -1.007276466621,
    "[M-2H]2-": -2.014552933242,
    "[M+HCOO]-": 44.998201,
    "[M+H]+": 1.007276466621,
    "[M+Na]+": 22.989218,
    "[M+K]+": 38.963158,
    "[M+NH4]+": 18.033823,
    "[M]+": -0.00054858,
}
ADDUCT_ABS_CHARGE = {
    "[M-2H]2-": 2,
}


def opener() -> urllib.request.OpenerDirector:
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    return urllib.request.build_opener(*handlers)


def fetch_json(op: urllib.request.OpenerDirector, url: str, timeout: int = 45) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": "PlantMS-Studio/0.14 literature evidence harvester"})
    with op.open(request, timeout=timeout) as handle:
        return json.load(handle)


def fetch_bytes(op: urllib.request.OpenerDirector, url: str, timeout: int = 60) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "PlantMS-Studio/0.14 literature evidence harvester"})
    with op.open(request, timeout=timeout) as handle:
        return handle.read()


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(str(value or ""))).strip()


def node_text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return clean_text(" ".join(part for part in node.itertext() if part))


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def normalize_doi(value: str) -> str:
    text = clean_text(value).lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,; ")


def valid_doi(value: str) -> bool:
    return bool(DOI_PATTERN.fullmatch(normalize_doi(value)))


def normalize_license(value: str) -> str:
    return clean_text(value).lower().replace("creative commons attribution", "cc by")


def commercial_license(value: str) -> bool:
    text = normalize_license(value)
    if re.search(r"\bnon[\s-]?commercial\b|\bnc\b", text):
        return False
    if "no derivatives" in text or "no-derivatives" in text or re.search(r"\bnd\b", text):
        return False
    return any(token in text for token in COMMERCIAL_LICENSES)


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write_text(path, buffer.getvalue(), encoding="utf-8-sig")


def atomic_write_text(path: Path, value: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(value, encoding=encoding, newline="")
        for attempt in range(6):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        if temporary.exists():
            temporary.unlink()


def article_license(root: ET.Element, fallback: str) -> tuple[str, str]:
    license_text = ""
    license_url = ""
    for node in root.iter():
        if local_name(node.tag) != "license":
            continue
        license_text = node_text(node)
        for child in node.iter():
            for key, value in child.attrib.items():
                if key.lower().endswith("href") and value:
                    license_url = value
                    break
            if license_url:
                break
        if license_text:
            break
    return license_text or fallback, license_url


def article_metadata(root: ET.Element, fallback: dict[str, str]) -> dict[str, str]:
    out = dict(fallback)
    id_types = {
        node.attrib.get("pub-id-type", "").lower(): node_text(node)
        for node in root.iter()
        if local_name(node.tag) == "article-id"
    }
    if id_types.get("doi"):
        out["doi"] = normalize_doi(id_types["doi"])
    if id_types.get("pmcid"):
        out["pmcid"] = id_types["pmcid"]
    for node in root.iter():
        name = local_name(node.tag)
        if name == "article-title" and not out.get("title"):
            out["title"] = node_text(node)
        elif name == "journal-title" and not out.get("journal"):
            out["journal"] = node_text(node)
    return out


def int_attr(node: ET.Element, name: str) -> int:
    try:
        return max(1, int(node.attrib.get(name, "1")))
    except ValueError:
        return 1


def table_grid(table: ET.Element) -> list[list[str]]:
    rows = [node for node in table.iter() if local_name(node.tag) == "tr"]
    grid: list[list[str]] = []
    pending: dict[tuple[int, int], str] = {}
    for row_index, row in enumerate(rows):
        current: list[str] = []
        column = 0
        cells = [child for child in list(row) if local_name(child.tag) in {"td", "th"}]
        for cell in cells:
            while (row_index, column) in pending:
                current.append(pending[(row_index, column)])
                column += 1
            value = node_text(cell)
            rowspan = int_attr(cell, "rowspan")
            colspan = int_attr(cell, "colspan")
            for offset in range(colspan):
                current.append(value)
                for future_row in range(row_index + 1, row_index + rowspan):
                    pending[(future_row, column + offset)] = value
            column += colspan
        while (row_index, column) in pending:
            current.append(pending[(row_index, column)])
            column += 1
        grid.append(current)
    width = max((len(row) for row in grid), default=0)
    return [row + [""] * (width - len(row)) for row in grid]


def name_header_priority(value: str) -> int:
    text = clean_text(value)
    if re.search(r"(?i)compound\s+(?:class|category|family|type)|\bcategory\b|\bplant\b|\bspecies\b|\bsample\b", text):
        return -1
    if re.search(r"(?i)compound\s+(?:name|identity)|chemical\s+name", text):
        return 700
    if re.search(r"(?i)(?:tentative|putative|provisional)\s+(?:identification|annotation)", text):
        return 680
    if re.search(r"(?i)identified\s+(?:compound|metabolite)|(?:identification|annotation)", text):
        return 650
    if re.search(r"(?i)analyte|constituent|polyphenolic\s+compound", text):
        return 550
    if re.fullmatch(r"(?i)\s*(?:compound|metabolite|polyphenol)s?\s*", text):
        return 300
    return 200 if NAME_HEADER.search(text) else -1


def select_name_index(headers: list[str], data_rows: list[list[str]]) -> int | None:
    candidates = [(name_header_priority(header), index) for index, header in enumerate(headers)]
    candidates = [item for item in candidates if item[0] >= 0]
    if not candidates:
        return None
    highest_priority = max(item[0] for item in candidates)
    top_indexes = [index for priority, index in candidates if priority == highest_priority]
    if len(top_indexes) == 1:
        return top_indexes[0]

    def content_score(index: int) -> tuple[float, int, float]:
        values = [clean_text(row[index]) for row in data_rows[:100] if index < len(row) and valid_name(row[index])]
        if not values:
            return (0.0, 0, 0.0)
        normalized = [value.lower() for value in values]
        unique_count = len(set(normalized))
        dominant_count = max(Counter(normalized).values())
        return (unique_count / len(values), unique_count, 1.0 - dominant_count / len(values))

    scored = [(content_score(index), -index, index) for index in top_indexes]
    return max(scored)[2]


def precursor_header_priority(value: str) -> int:
    text = clean_text(value).replace("−", "-").replace("–", "-").replace("＋", "+")
    if re.search(r"(?i)theoretical|calculated|predicted|mass\s*error|error\s*\(?\s*ppm|\bdelta\b|\bppm\b", text):
        return -1
    compact = re.sub(r"\s+", "", text).upper()
    if compact == "Q1":
        return 520
    if re.search(r"\[?M\+H\]?[+]?(?![A-Z0-9])", compact):
        return 600
    if re.search(r"\[?M-H\]?[-]?(?![A-Z0-9])", compact):
        return 590
    if re.search(r"\[?M\+(?:NA|K|NH4)\]?[+]?(?![A-Z0-9])", compact):
        return 580
    if re.search(r"(?i)precursor|parent ion|observed m/z", text):
        return 500
    if re.search(r"(?i)molecular ion|pseudo.?molecular|deprotonated|protonated", text):
        return 450
    if re.search(r"(?i)exact m/z", text):
        return 400
    if re.fullmatch(r"(?i)\s*m\s*/\s*z\s*", text):
        return 100
    return -1


def header_indexes(headers: list[str]) -> dict[str, int]:
    indexes: dict[str, int] = {}
    precursor_candidates: list[tuple[int, int]] = []
    name_candidates: list[tuple[int, int]] = []
    for index, header in enumerate(headers):
        text = clean_text(header)
        name_priority = name_header_priority(text)
        if name_priority >= 0:
            name_candidates.append((name_priority, index))
        invalid_fragment_voltage = bool(ENERGY_VOLTAGE_HEADER.search(text))
        if "fragment" not in indexes and FRAGMENT_HEADER.search(text) and not invalid_fragment_voltage:
            indexes["fragment"] = index
        precursor_priority = precursor_header_priority(text)
        if precursor_priority >= 0:
            precursor_candidates.append((precursor_priority, index))
        if "polarity" not in indexes and POLARITY_HEADER.search(text):
            indexes["polarity"] = index
        if "adduct" not in indexes and ADDUCT_HEADER.search(text):
            indexes["adduct"] = index
        if "rt" not in indexes and RT_HEADER.search(text):
            indexes["rt"] = index
        if "formula" not in indexes and FORMULA_HEADER.search(text) and not ADDUCT_HEADER.search(text):
            indexes["formula"] = index
    if precursor_candidates:
        highest_priority = max(item[0] for item in precursor_candidates)
        top_candidates = [item for item in precursor_candidates if item[0] == highest_priority]
        selected_index = top_candidates[0][1]
        if len(top_candidates) == 1 and selected_index != indexes.get("fragment"):
            indexes["precursor"] = selected_index
    if name_candidates:
        highest_name_priority = max(item[0] for item in name_candidates)
        indexes["name"] = next(index for priority, index in name_candidates if priority == highest_name_priority)
    return indexes


def find_header_row(grid: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    best: tuple[int, dict[str, int]] | None = None
    best_score = -1
    for row_index, row in enumerate(grid[:6]):
        indexes = header_indexes(row)
        selected_name_index = select_name_index(row, grid[row_index + 1 :])
        if selected_name_index is None:
            indexes.pop("name", None)
        else:
            indexes["name"] = selected_name_index
        score = sum(key in indexes for key in ("name", "precursor", "fragment"))
        if score > best_score:
            best = (row_index, indexes)
            best_score = score
    if not best or not all(key in best[1] for key in ("name", "precursor", "fragment")):
        return None
    return best


def parse_numbers(value: str) -> list[float]:
    values = []
    for token in re.findall(r"(?<![A-Za-z])\d{2,4}(?:\.\d+)?", str(value or "")):
        try:
            parsed = float(token)
        except ValueError:
            continue
        if math.isfinite(parsed) and 20.0 < parsed < 2500.0:
            values.append(parsed)
    deduped: list[float] = []
    for value in values:
        if not any(abs(value - old) <= 0.005 for old in deduped):
            deduped.append(value)
    return deduped


def parse_product_ions(value: str) -> list[float]:
    text = clean_text(value).replace("−", "-").replace("–", "-")
    text = re.sub(
        r"(?i)\b(?:neutral\s+loss|loss(?:\s+of)?|NL)\s*[:=]?\s*[-+]?\d{1,4}(?:\.\d+)?(?:\s*Da)?",
        " ",
        text,
    )
    text = re.sub(r"\[[^\]]*(?:\bM\b|loss|NL|%|abund|intens)[^\]]*\]", " ", text, flags=re.I)

    def strip_parenthetical(match: re.Match[str]) -> str:
        inner = clean_text(match.group(1))
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?\s*%?", inner):
            return " "
        if re.search(r"(?i)%|relative|abund|intens|neutral\s+loss|\bNL\b|\bM\s*[-+]", inner):
            return " "
        return match.group(0)

    text = re.sub(r"\(([^()]*)\)", strip_parenthetical, text)
    text = re.sub(r"(?<![\d.])\d+(?:\.\d+)?\s*%", " ", text)
    return parse_numbers(text)


def normalize_ion_text(value: str) -> str:
    return clean_text(value).replace("−", "-").replace("–", "-").replace("—", "-").replace("＋", "+")


def infer_adduct_with_status(*values: str) -> tuple[str, str]:
    text = normalize_ion_text(" ".join(values))
    candidates: set[str] = set()
    invalid = False
    unsupported = False
    bracket_pattern = re.compile(r"\[\s*(M[^\]]{0,24})\s*\]\s*(\d*)\s*([+-])", re.I)
    bracket_map = {
        ("M-H", "1", "-"): "[M-H]-",
        ("M-2H", "2", "-"): "[M-2H]2-",
        ("M+HCOO", "1", "-"): "[M+HCOO]-",
        ("M+FA-H", "1", "-"): "[M+HCOO]-",
        ("M+H", "1", "+"): "[M+H]+",
        ("M+NA", "1", "+"): "[M+Na]+",
        ("M+K", "1", "+"): "[M+K]+",
        ("M+NH4", "1", "+"): "[M+NH4]+",
        ("M", "1", "+"): "[M]+",
    }
    for match in bracket_pattern.finditer(text):
        body = re.sub(r"\s+", "", match.group(1)).upper()
        charge = match.group(2) or "1"
        sign = match.group(3)
        candidate = bracket_map.get((body, charge, sign))
        if candidate:
            candidates.add(candidate)
        elif body in {"M-H", "M-2H", "M+HCOO", "M+FA-H", "M+H", "M+NA", "M+K", "M+NH4", "M"}:
            invalid = True
        else:
            unsupported = True

    unbracketed = bracket_pattern.sub(" ", text)
    for pattern, canonical, allowed_terminal in (
        (r"(?i)\bM\s*-\s*2H\s*\)?\s*2?\s*([+-])?", "[M-2H]2-", {"", "-"}),
        (r"(?i)\bM\s*\+\s*(?:HCOO|FA\s*-\s*H)\s*\)?\s*([+-])?", "[M+HCOO]-", {"", "-"}),
        (r"(?i)\bM\s*-\s*H\s*\)?\s*([+-])?", "[M-H]-", {"", "-"}),
        (r"(?i)\bM\s*\+\s*H\s*\)?\s*([+-])?", "[M+H]+", {"", "+"}),
        (r"(?i)\bM\s*\+\s*Na\s*\)?\s*([+-])?", "[M+Na]+", {"", "+"}),
        (r"(?i)\bM\s*\+\s*K\s*\)?\s*([+-])?", "[M+K]+", {"", "+"}),
        (r"(?i)\bM\s*\+\s*NH4\s*\)?\s*([+-])?", "[M+NH4]+", {"", "+"}),
    ):
        for match in re.finditer(pattern, unbracketed):
            terminal = match.group(1) or ""
            if terminal in allowed_terminal:
                candidates.add(canonical)
            else:
                invalid = True

    if invalid:
        return "", "invalid_chemical_adduct"
    if unsupported:
        return "", "unsupported_adduct_not_emitted"
    if len(candidates) > 1:
        return "", "ambiguous_mixed_adducts"
    if candidates:
        return next(iter(candidates)), "valid_explicit_adduct"
    return "", "not_available_adduct_unresolved"


def normalized_adduct(value: str) -> str:
    return infer_adduct_with_status(value)[0]


def infer_slash_position_adduct(precursor_header: str, precursor_cell: str) -> tuple[str, str] | None:
    normalized_header = normalize_ion_text(precursor_header)
    header_tokens = re.findall(r"\[\s*M[^\]]{0,24}\s*\]\s*[+-]", normalized_header, flags=re.I)
    if len(header_tokens) != 2 or "/" not in normalized_header:
        return None
    header_adducts = [infer_adduct_with_status(token)[0] for token in header_tokens]
    if set(header_adducts) != {"[M-H]-", "[M+H]+"}:
        return None
    cell_parts = [clean_text(part) for part in re.split(r"/", normalize_ion_text(precursor_cell))]
    if len(cell_parts) != 2:
        return "", "ambiguous_mixed_adducts"
    numeric_sides = [bool(parse_numbers(part)) for part in cell_parts]
    if numeric_sides.count(True) != 1:
        return "", "ambiguous_mixed_adducts"
    selected = numeric_sides.index(True)
    return header_adducts[selected], "valid_row_position_mixed_header_adduct"


def formula_mass(value: str) -> float | None:
    compact = re.sub(r"\s+", "", clean_text(value))
    if not compact or any(token in compact for token in ("·", ".", "(", ")", "+", "-")):
        return None
    tokens = re.findall(r"([A-Z][a-z]?)(\d*)", compact)
    if not tokens or "".join(element + count for element, count in tokens) != compact:
        return None
    total = 0.0
    for element, count_text in tokens:
        if element not in MONOISOTOPIC_MASS:
            return None
        total += MONOISOTOPIC_MASS[element] * int(count_text or "1")
    return total


def precursor_decimal_places(cell: str) -> int:
    match = re.search(r"\d{2,4}(?:\.(\d+))?", cell)
    return len(match.group(1) or "") if match else 0


def precursor_precision_status(cell: str) -> str:
    decimals = precursor_decimal_places(cell)
    if decimals >= 3:
        return "high_precision"
    if decimals == 2:
        return "medium_precision_review"
    return "low_precision_screening_only"


def precursor_precision_tolerance(cell: str, expected_mz: float) -> float:
    decimals = precursor_decimal_places(cell)
    if decimals <= 1:
        return 0.65
    if decimals == 2:
        return 0.06
    if decimals == 3:
        return 0.025
    return max(0.01, expected_mz * 30.0 / 1_000_000.0)


def validate_formula_precursor(
    formula: str,
    adduct: str,
    observed_mz: float,
    precursor_cell: str,
) -> dict[str, str]:
    neutral_mass = formula_mass(formula)
    if neutral_mass is None:
        return {"status": "not_available_formula_unparsed"}
    if adduct not in ADDUCT_MASS_SHIFT:
        return {"status": "not_available_adduct_unresolved"}
    expected_mz = (neutral_mass + ADDUCT_MASS_SHIFT[adduct]) / ADDUCT_ABS_CHARGE.get(adduct, 1)
    error_da = observed_mz - expected_mz
    error_ppm = error_da / expected_mz * 1_000_000.0
    tolerance_da = precursor_precision_tolerance(precursor_cell, expected_mz)
    if abs(error_da) > tolerance_da:
        status = "fail_formula_precursor_conflict"
    elif precursor_precision_status(precursor_cell) == "high_precision":
        status = "pass"
    elif precursor_precision_status(precursor_cell) == "medium_precision_review":
        status = "review_formula_precursor_consistent_medium_precision"
    else:
        status = "screening_only_formula_precursor_consistent_low_precision"
    return {
        "status": status,
        "expected_mz": f"{expected_mz:.6f}",
        "error_da": f"{error_da:.6f}",
        "error_ppm": f"{error_ppm:.2f}",
        "tolerance_da": f"{tolerance_da:.6f}",
    }


def infer_unique_formula_precursor_adduct(
    formula: str,
    polarity: str,
    observed_mz: float,
    precursor_cell: str,
) -> str:
    neutral_mass = formula_mass(formula)
    if neutral_mass is None:
        return ""
    normalized_polarity = clean_text(polarity).upper()
    if normalized_polarity == "NEG":
        candidates = ["[M-H]-", "[M-2H]2-", "[M+HCOO]-"]
    elif normalized_polarity == "POS":
        candidates = ["[M+H]+", "[M+Na]+", "[M+K]+", "[M+NH4]+", "[M]+"]
    else:
        candidates = list(ADDUCT_MASS_SHIFT)
    matches = []
    for candidate in candidates:
        expected_mz = (neutral_mass + ADDUCT_MASS_SHIFT[candidate]) / ADDUCT_ABS_CHARGE.get(candidate, 1)
        if abs(observed_mz - expected_mz) <= precursor_precision_tolerance(precursor_cell, expected_mz):
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else ""


def recover_formula_consistent_charge_adduct(
    formula: str,
    polarity: str,
    observed_mz: float,
    precursor_cell: str,
    reported_adduct: str,
) -> str:
    if reported_adduct != "[M-H]-" or clean_text(polarity).upper() != "NEG":
        return ""
    candidate = infer_unique_formula_precursor_adduct(formula, polarity, observed_mz, precursor_cell)
    return candidate if candidate == "[M-2H]2-" else ""


def infer_adduct(*values: str) -> str:
    return infer_adduct_with_status(*values)[0]


def polarity_signals(*values: str) -> set[str]:
    formula_signals: set[str] = set()
    for value in values:
        normalized = normalize_ion_text(value).strip()
        if re.fullmatch(r"(?:[A-Z][a-z]?\s*\d*\s*)+[+-]", normalized):
            formula_signals.add("NEG" if normalized.endswith("-") else "POS")
    text = normalize_ion_text(" ".join(values)).lower()
    signals: set[str] = set(formula_signals)
    if re.search(r"\besi\s*\(?\s*(?:\+\s*/\s*-|-\s*/\s*\+|±)\s*\)?", text):
        signals.update({"NEG", "POS"})
    if re.search(r"\bnegative\b|\bneg\b|\bneg(?:ative)?\s+mode\b|\besi\s*\(?\s*-\s*\)?", text):
        signals.add("NEG")
    if re.search(r"\bpositive\b|\bpos\b|\bpos(?:itive)?\s+mode\b|\besi\s*\(?\s*\+\s*\)?", text):
        signals.add("POS")
    if re.search(r"\[\s*m[^\]]*\]\s*-", text) or re.search(r"\bm\s*-\s*h(?:\s*-)?", text):
        signals.add("NEG")
    if re.search(r"\[\s*m[^\]]*\]\s*\+", text) or re.search(r"\bm\s*\+\s*(?:h|na|k|nh4)(?:\s*\+)?", text):
        signals.add("POS")
    if re.search(r"\bm\s*-\s*h\s*\)?\s*\+", text):
        signals.add("POS")
    if re.search(r"\bm\s*\+\s*h\s*\)?\s*-", text):
        signals.add("NEG")
    stripped = text.strip("()[]{}:;,. ")
    if stripped in {"-", "neg", "negative"}:
        signals.add("NEG")
    elif stripped in {"+", "pos", "positive"}:
        signals.add("POS")
    return signals


def infer_polarity(adduct: str, *values: str) -> str:
    signals = polarity_signals(*values)
    if adduct.endswith("-"):
        signals.add("NEG")
    elif adduct.endswith("+"):
        signals.add("POS")
    return next(iter(signals)) if len(signals) == 1 else ""


def infer_polarity_with_source(
    adduct: str,
    row_values: list[str],
    precursor_header: str,
    table_values: list[str],
) -> tuple[str, str]:
    if adduct.endswith("-"):
        return "NEG", "valid_adduct"
    if adduct.endswith("+"):
        return "POS", "valid_adduct"
    row_signals = polarity_signals(*row_values)
    if len(row_signals) == 1:
        return next(iter(row_signals)), "row_ionic_formula_or_polarity"
    if len(row_signals) > 1:
        return "", "ambiguous_row_polarity"
    precursor_signals = polarity_signals(precursor_header)
    if len(precursor_signals) == 1:
        return next(iter(precursor_signals)), "precursor_column_header"
    if len(precursor_signals) > 1:
        return "", "ambiguous_precursor_column_header"
    table_signals = polarity_signals(*table_values)
    if len(table_signals) == 1:
        return next(iter(table_signals)), "table_caption_or_header"
    if len(table_signals) > 1:
        return "", "ambiguous_table_caption_or_header"
    return "", "not_available_polarity_unresolved"


def valid_name(value: str) -> bool:
    text = clean_text(value)
    if len(text) < 3 or len(text) > 180 or not re.search(r"[A-Za-z]", text):
        return False
    lowered = text.lower()
    return not any(token in lowered for token in ("unknown", "unidentified", "not identified"))


def polarity_default_adduct(polarity: str) -> str:
    if clean_text(polarity).upper() == "NEG":
        return "[M-H]-"
    if clean_text(polarity).upper() == "POS":
        return "[M+H]+"
    return ""


def evidence_fields(rows: list[dict[str, str]]) -> list[str]:
    fields = list(EVIDENCE_REQUIRED_FIELDS)
    for row in rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    return fields


def quarantine_article_rows(root: ET.Element, article: dict[str, str]) -> list[dict[str, str]]:
    rejected: list[dict[str, str]] = []
    table_number = 0
    for table_wrap in root.iter():
        if local_name(table_wrap.tag) != "table-wrap":
            continue
        table_number += 1
        table = next((node for node in table_wrap.iter() if local_name(node.tag) == "table"), None)
        if table is None:
            continue
        label = next((node_text(node) for node in table_wrap if local_name(node.tag) == "label"), "")
        caption = bounded_rejection_text(
            next((node_text(node) for node in table_wrap if local_name(node.tag) == "caption"), "")
        )
        table_id = table_wrap.attrib.get("id", "") or label or f"table_{table_number}"
        grid = table_grid(table)
        header = find_header_row(grid)
        if not header:
            rejected.append({
                "doi": article.get("doi", ""),
                "pmcid": article.get("pmcid", ""),
                "table_id": table_id,
                "reason": "article_quarantined_confirmed_source_table_misalignment",
                "table_caption": caption,
            })
            continue
        header_row, indexes = header
        for row_index, row in enumerate(grid[header_row + 1 :], start=header_row + 2):
            if not any(clean_text(value) for value in row):
                continue
            rejected.append({
                "doi": article.get("doi", ""),
                "pmcid": article.get("pmcid", ""),
                "table_id": table_id,
                "table_row_index": str(row_index),
                "compound_name": clean_text(row[indexes["name"]]) if "name" in indexes else "",
                "precursor_mz": clean_text(row[indexes["precursor"]]) if "precursor" in indexes else "",
                "reason": "article_quarantined_confirmed_source_table_misalignment",
                "table_caption": caption,
            })
    return rejected


def merge_continuation_evidence_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    for row in rows:
        key = (
            normalize_doi(row.get("doi", "")),
            clean_text(row.get("table_id", "")),
            clean_text(row.get("compound_name", "")).lower(),
            clean_text(row.get("precursor_mz", "")),
            clean_text(row.get("polarity", "")),
            clean_text(row.get("adduct", "")),
            clean_text(row.get("rt_or_elution_order", "")),
        )
        if merged and merged[-1].get("_continuation_key") == key:
            target = merged[-1]
            fragments = parse_numbers(
                ";".join([target.get("diagnostic_ms2", ""), row.get("diagnostic_ms2", "")])
            )
            target["diagnostic_ms2"] = ";".join(f"{mass:.6f}" for mass in fragments)
            target["fragments"] = target["diagnostic_ms2"]
            row_indexes = [part for part in target.get("table_row_index", "").split(";") if part]
            row_indexes.extend(part for part in row.get("table_row_index", "").split(";") if part)
            row_indexes = list(dict.fromkeys(row_indexes))
            joined_indexes = ";".join(row_indexes)
            target["table_row_index"] = joined_indexes
            target["source_location"] = f"{target.get('table_id', '')}:rows_{joined_indexes}"
            target["source_id"] = (
                f"{target.get('_base_source_id', target.get('source_id', ''))}_rows_{joined_indexes.replace(';', '_')}"
            )
            target["continuation_row_count"] = str(len(row_indexes))
            target["continuation_merge_status"] = "merged_rowspan_continuation_ms2"
            continue
        copied = dict(row)
        copied["_continuation_key"] = key
        copied["_base_source_id"] = copied.get("source_id", "")
        copied["continuation_row_count"] = "1"
        copied["continuation_merge_status"] = "single_table_row"
        merged.append(copied)
    for row in merged:
        row.pop("_continuation_key", None)
        row.pop("_base_source_id", None)
    return merged


def extract_table_rows(root: ET.Element, article: dict[str, str], xml_hash: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    evidence: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    doi = normalize_doi(article.get("doi", ""))
    if not valid_doi(doi):
        return [], [{
            "doi": doi,
            "pmcid": article.get("pmcid", ""),
            "reason": "article_missing_or_invalid_doi",
        }]
    if doi in QUARANTINED_SOURCE_DOIS:
        return [], quarantine_article_rows(root, article)
    table_number = 0
    for table_wrap in root.iter():
        if local_name(table_wrap.tag) != "table-wrap":
            continue
        table_number += 1
        table = next((node for node in table_wrap.iter() if local_name(node.tag) == "table"), None)
        if table is None:
            continue
        label = next((node_text(node) for node in table_wrap if local_name(node.tag) == "label"), "")
        caption = bounded_rejection_text(
            next((node_text(node) for node in table_wrap if local_name(node.tag) == "caption"), "")
        )
        grid = table_grid(table)
        header = find_header_row(grid)
        table_id = table_wrap.attrib.get("id", "") or label or f"table_{table_number}"
        if not header:
            rejected.append({
                "doi": article.get("doi", ""), "pmcid": article.get("pmcid", ""), "table_id": table_id,
                "reason": "table_missing_name_precursor_or_ms2_header", "table_caption": caption,
            })
            continue
        header_row, indexes = header
        headers = grid[header_row]
        precursor_column_header = clean_text(headers[indexes["precursor"]])
        fragment_column_header = clean_text(headers[indexes["fragment"]])
        for row_index, row in enumerate(grid[header_row + 1 :], start=header_row + 2):
            name = clean_text(row[indexes["name"]])
            precursor_cell = clean_text(row[indexes["precursor"]])
            fragment_cell = clean_text(row[indexes["fragment"]])
            if precursor_column_header.upper() == "Q1" and fragment_column_header.upper() == "Q3":
                name = re.sub(r"\s+[12]\s*$", "", name).strip()
            precursors = parse_numbers(precursor_cell)
            fragments = parse_product_ions(fragment_cell)
            invalid_reason = ""
            if not valid_name(name):
                invalid_reason = "row_missing_or_invalid_name"
            elif not precursors:
                invalid_reason = "row_missing_numeric_precursor"
            elif not fragments:
                invalid_reason = "row_missing_numeric_ms2"
            if invalid_reason:
                rejected.append({
                    "doi": doi,
                    "pmcid": article.get("pmcid", ""),
                    "table_id": table_id,
                    "table_row_index": str(row_index),
                    "compound_name": name,
                    "precursor_mz": precursor_cell,
                    "precursor_column_header": precursor_column_header,
                    "fragment_column_header": fragment_column_header,
                    "reason": invalid_reason,
                    "table_caption": caption,
                })
                continue
            precursor = precursors[0]
            precursor_decimals = precursor_decimal_places(precursor_cell)
            precision_status = precursor_precision_status(precursor_cell)
            usable_fragments = [mass for mass in fragments if mass < precursor - 0.5]
            if not usable_fragments:
                rejected.append({
                    "doi": doi,
                    "pmcid": article.get("pmcid", ""),
                    "table_id": table_id,
                    "table_row_index": str(row_index),
                    "compound_name": name,
                    "precursor_mz": f"{precursor:.6f}",
                    "precursor_cell_raw": precursor_cell,
                    "precursor_original_decimal_places": str(precursor_decimals),
                    "precursor_precision_status": precision_status,
                    "precursor_column_header": precursor_column_header,
                    "fragment_column_header": fragment_column_header,
                    "reason": "row_missing_lower_mass_ms2_product_ion",
                    "table_caption": caption,
                })
                continue
            adduct_cell = clean_text(row[indexes["adduct"]]) if "adduct" in indexes else ""
            polarity_cell = clean_text(row[indexes["polarity"]]) if "polarity" in indexes else ""
            rt_value = clean_text(row[indexes["rt"]]) if "rt" in indexes else ""
            formula = clean_text(row[indexes["formula"]]) if "formula" in indexes else ""
            slash_adduct = infer_slash_position_adduct(precursor_column_header, precursor_cell)
            if slash_adduct is not None:
                adduct, adduct_parse_status = slash_adduct
            else:
                adduct, adduct_parse_status = infer_adduct_with_status(
                    precursor_cell, adduct_cell, polarity_cell, precursor_column_header
                )
            polarity, polarity_inference_source = infer_polarity_with_source(
                adduct,
                [polarity_cell, adduct_cell, precursor_cell, formula],
                precursor_column_header,
                [caption, " ".join(headers)],
            )
            if not adduct and adduct_parse_status == "not_available_adduct_unresolved":
                inferred_adduct = infer_unique_formula_precursor_adduct(formula, polarity, precursor, precursor_cell)
                if inferred_adduct:
                    adduct = inferred_adduct
                    adduct_parse_status = "inferred_unique_formula_precursor_adduct"
                    polarity = "NEG" if adduct.endswith("-") else "POS"
                    polarity_inference_source = "inferred_unique_formula_precursor_adduct"
            formula_validation_adduct = adduct or polarity_default_adduct(polarity)
            formula_check = validate_formula_precursor(formula, formula_validation_adduct, precursor, precursor_cell)
            reported_adduct = adduct
            charge_correction_status = "not_needed"
            if formula_check["status"] == "fail_formula_precursor_conflict":
                recovered_adduct = recover_formula_consistent_charge_adduct(
                    formula, polarity, precursor, precursor_cell, reported_adduct
                )
                if recovered_adduct:
                    adduct = recovered_adduct
                    formula_validation_adduct = recovered_adduct
                    formula_check = validate_formula_precursor(
                        formula, formula_validation_adduct, precursor, precursor_cell
                    )
                    adduct_parse_status = "inferred_formula_consistent_double_charge_from_generic_header"
                    charge_correction_status = "reported_single_charge_preserved_and_double_charge_inferred"
            if formula_check["status"] == "fail_formula_precursor_conflict":
                rejected.append({
                    "doi": article.get("doi", ""),
                    "pmcid": article.get("pmcid", ""),
                    "table_id": table_id,
                    "table_row_index": str(row_index),
                    "compound_name": name,
                    "precursor_mz": f"{precursor:.6f}",
                    "precursor_cell_raw": precursor_cell,
                    "formula": formula,
                    "adduct": adduct,
                    "reported_adduct": reported_adduct,
                    "adduct_parse_status": adduct_parse_status,
                    "precursor_original_decimal_places": str(precursor_decimals),
                    "precursor_precision_status": precision_status,
                    "formula_validation_adduct": formula_validation_adduct,
                    "polarity_inference_source": polarity_inference_source,
                    "precursor_column_header": precursor_column_header,
                    "fragment_column_header": fragment_column_header,
                    "reason": "row_formula_precursor_conflict",
                    "formula_expected_precursor_mz": formula_check.get("expected_mz", ""),
                    "formula_precursor_error_da": formula_check.get("error_da", ""),
                    "table_caption": caption,
                })
                continue
            source_id = f"PMC_{article.get('pmcid', '').replace('PMC', '')}_{table_id}_{row_index}"
            evidence.append({
                "source_id": source_id,
                "source_type": "open_full_text_table",
                "article_title": article.get("title", ""),
                "doi": doi,
                "source_doi": doi,
                "reference_url": f"https://doi.org/{doi}" if doi else "",
                "journal": article.get("journal", ""),
                "year": article.get("year", ""),
                "pmcid": article.get("pmcid", ""),
                "fulltext_url": article.get("fulltext_url", ""),
                "license": article.get("license", ""),
                "license_url": article.get("license_url", ""),
                "commercial_use_allowed": "true" if commercial_license(article.get("license", "")) else "false",
                "compound_name": name,
                "conservative_name": name,
                "compound_or_family": name,
                "formula": formula,
                "formula_precursor_validation": formula_check["status"],
                "formula_validation_adduct": formula_validation_adduct,
                "formula_expected_precursor_mz": formula_check.get("expected_mz", ""),
                "formula_precursor_error_da": formula_check.get("error_da", ""),
                "formula_precursor_error_ppm": formula_check.get("error_ppm", ""),
                "ion_mode": polarity,
                "polarity": polarity,
                "polarity_inference_source": polarity_inference_source,
                "adduct": adduct,
                "reported_adduct": reported_adduct,
                "adduct_parse_status": adduct_parse_status,
                "adduct_charge_correction_status": charge_correction_status,
                "precursor_mz": f"{precursor:.6f}",
                "precursor_cell_raw": precursor_cell,
                "precursor_original_decimal_places": str(precursor_decimals),
                "precursor_precision_status": precision_status,
                "precursor_column_header": precursor_column_header,
                "diagnostic_ms2": ";".join(f"{mass:.6f}" for mass in usable_fragments),
                "fragments": ";".join(f"{mass:.6f}" for mass in usable_fragments),
                "fragment_column_header": fragment_column_header,
                "rt_or_elution_order": rt_value,
                "evidence_basis": "open_full_text_table_precursor_and_ms2",
                "evidence_use": "feature_linked_literature_support_not_confirmation",
                "allowed_use_in_final": "tentative_only",
                "table_id": table_id,
                "table_label": label,
                "table_caption": caption,
                "table_row_index": str(row_index),
                "source_location": f"{table_id}:row_{row_index}",
                "xml_sha256": xml_hash,
                "extraction_status": "usable_precursor_and_ms2_extracted",
                "identity_use": "literature_support_not_exact_confirmation",
                "notes": "Exact isomer naming remains blocked without standards or same-method anchors.",
            })
    return merge_continuation_evidence_rows(evidence), rejected


def search_europe_pmc(
    op: urllib.request.OpenerDirector,
    queries: list[str],
    max_articles: int,
    page_size: int,
    sleep_sec: float,
    exclude_pmcids: set[str] | None = None,
    exclude_dois: set[str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    articles: dict[str, dict[str, str]] = {}
    errors: list[dict[str, str]] = []
    excluded = {value.upper() for value in (exclude_pmcids or set())}
    excluded_doi_values = {normalize_doi(value) for value in (exclude_dois or set()) if valid_doi(value)}
    per_query_target = max(1, math.ceil(max_articles / max(1, len(queries))))
    for query in queries:
        cursor = "*"
        query_added = 0
        while len(articles) < max_articles and query_added < per_query_target:
            params = {
                "query": query,
                "format": "json",
                "resultType": "core",
                "pageSize": str(min(1000, max(25, page_size))),
                "cursorMark": cursor,
            }
            url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(params)
            try:
                payload = fetch_json(op, url)
            except Exception as exc:  # noqa: BLE001 - persisted in the audit.
                errors.append({"query": query, "error": type(exc).__name__})
                break
            results = list(payload.get("resultList", {}).get("result", []))
            if not results:
                break
            for item in results:
                pmcid = clean_text(item.get("pmcid", ""))
                doi = normalize_doi(item.get("doi", ""))
                if not pmcid or not valid_doi(doi) or pmcid.upper() in excluded or doi in excluded_doi_values:
                    continue
                key = doi or pmcid.lower()
                if key not in articles:
                    articles[key] = {
                        "doi": doi,
                        "pmcid": pmcid,
                        "title": clean_text(item.get("title", "")),
                        "journal": clean_text(item.get("journalTitle", "")),
                        "year": clean_text(item.get("pubYear", "")),
                        "license": clean_text(item.get("license", "")),
                        "query": query,
                    }
                    query_added += 1
                if len(articles) >= max_articles:
                    break
            next_cursor = clean_text(payload.get("nextCursorMark", ""))
            if not next_cursor or next_cursor == cursor or len(articles) >= max_articles:
                break
            cursor = next_cursor
            time.sleep(max(0.0, sleep_sec))
    return list(articles.values()), errors


def read_target_dois(paths: list[Path]) -> dict[str, str]:
    targets: dict[str, str] = {}
    for path in paths:
        if not path.exists():
            continue
        if path.suffix.lower() == ".csv":
            with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                for row in csv.DictReader(handle):
                    doi = normalize_doi(row.get("doi", "") or row.get("source_doi", ""))
                    if valid_doi(doi):
                        targets.setdefault(doi, clean_text(row.get("primary_category", "")))
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in re.findall(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", text, flags=re.I):
            doi = normalize_doi(match)
            if valid_doi(doi):
                targets.setdefault(doi, "")
    return targets


def resolve_europe_pmc_dois(
    op: urllib.request.OpenerDirector,
    targets: dict[str, str],
    page_size: int,
    sleep_sec: float,
    exclude_pmcids: set[str] | None = None,
    exclude_dois: set[str] | None = None,
    batch_size: int = 50,
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    excluded_pmcids = {value.upper() for value in (exclude_pmcids or set())}
    excluded_dois = {normalize_doi(value) for value in (exclude_dois or set())}
    articles: dict[str, dict[str, str]] = {}
    errors: list[dict[str, str]] = []
    requested = [doi for doi in sorted(targets) if doi not in excluded_dois]
    for offset in range(0, len(requested), max(1, batch_size)):
        batch = requested[offset : offset + max(1, batch_size)]
        query = "(" + " OR ".join(f'DOI:\"{doi}\"' for doi in batch) + ") AND HAS_FT:Y"
        params = {
            "query": query,
            "format": "json",
            "resultType": "core",
            "pageSize": str(min(1000, max(len(batch) * 2, page_size, 25))),
        }
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode(params)
        try:
            payload = fetch_json(op, url)
        except Exception as exc:  # noqa: BLE001 - persisted in the resolution audit.
            errors.append({"batch_offset": str(offset), "error": type(exc).__name__})
            continue
        for item in payload.get("resultList", {}).get("result", []):
            doi = normalize_doi(item.get("doi", ""))
            pmcid = clean_text(item.get("pmcid", ""))
            if doi not in targets or not pmcid or pmcid.upper() in excluded_pmcids:
                continue
            articles[doi] = {
                "doi": doi,
                "pmcid": pmcid,
                "title": clean_text(item.get("title", "")),
                "journal": clean_text(item.get("journalTitle", "")),
                "year": clean_text(item.get("pubYear", "")),
                "license": clean_text(item.get("license", "")),
                "query": "targeted_doi_resolution",
                "primary_category": targets.get(doi, ""),
            }
        time.sleep(max(0.0, sleep_sec))
    resolution = []
    for doi in sorted(targets):
        if doi in excluded_dois:
            status = "complete_open_fulltext_previously_harvested"
        elif doi in articles:
            status = "complete_open_fulltext_resolved"
        else:
            status = "blocked_no_europe_pmc_fulltext"
        resolution.append({
            "doi": doi,
            "primary_category": targets.get(doi, ""),
            "pmcid": articles.get(doi, {}).get("pmcid", ""),
            "status": status,
        })
    return list(articles.values()), errors, resolution


def normalize_existing_rows_with_rejections(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    output: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    for row in rows:
        precursor_cell = clean_text(row.get("precursor_cell_raw", "") or row.get("precursor_mz", ""))
        fragment_cell = clean_text(row.get("diagnostic_ms2", "") or row.get("fragments", ""))
        name = clean_text(row.get("conservative_name", "") or row.get("compound_name", ""))
        doi = normalize_doi(row.get("source_doi", "") or row.get("doi", ""))
        precursors = parse_numbers(precursor_cell)
        fragments = parse_product_ions(fragment_cell)
        reason = ""
        if not valid_doi(doi):
            reason = "existing_row_missing_or_invalid_doi"
        elif doi in QUARANTINED_SOURCE_DOIS:
            reason = "existing_row_quarantined_confirmed_source_table_misalignment"
        elif not valid_name(name):
            reason = "existing_row_missing_or_invalid_name"
        elif not precursors:
            reason = "existing_row_missing_numeric_precursor"
        elif not fragments:
            reason = "existing_row_missing_numeric_ms2"
        precursor = precursors[0] if precursors else 0.0
        precursor_decimals = precursor_decimal_places(precursor_cell)
        precision_status = precursor_precision_status(precursor_cell)
        usable_fragments = [mass for mass in fragments if mass < precursor - 0.5]
        if not reason and not usable_fragments:
            reason = "existing_row_missing_lower_mass_ms2_product_ion"
        if reason:
            rejected.append({
                "doi": doi,
                "pmcid": row.get("pmcid", ""),
                "table_id": row.get("table_id", ""),
                "table_row_index": row.get("table_row_index", ""),
                "compound_name": name,
                "precursor_mz": precursor_cell,
                "reason": reason,
            })
            continue
        adduct, adduct_parse_status = infer_adduct_with_status(row.get("adduct", ""))
        polarity_text = clean_text(row.get("ion_mode", "") or row.get("polarity", ""))
        polarity = infer_polarity(adduct, polarity_text)
        polarity_inference_source = clean_text(row.get("polarity_inference_source", "")) or (
            "existing_curated_polarity_or_adduct" if polarity else "not_available_polarity_unresolved"
        )
        formula = clean_text(row.get("formula", ""))
        if not adduct and adduct_parse_status == "not_available_adduct_unresolved":
            inferred_adduct = infer_unique_formula_precursor_adduct(formula, polarity, precursor, precursor_cell)
            if inferred_adduct:
                adduct = inferred_adduct
                adduct_parse_status = "inferred_unique_formula_precursor_adduct"
                polarity = "NEG" if adduct.endswith("-") else "POS"
                polarity_inference_source = "inferred_unique_formula_precursor_adduct"
        formula_validation_adduct = adduct or polarity_default_adduct(polarity)
        formula_check = validate_formula_precursor(formula, formula_validation_adduct, precursor, precursor_cell)
        reported_adduct = adduct
        charge_correction_status = "not_needed"
        if formula_check["status"] == "fail_formula_precursor_conflict":
            recovered_adduct = recover_formula_consistent_charge_adduct(
                formula, polarity, precursor, precursor_cell, reported_adduct
            )
            if recovered_adduct:
                adduct = recovered_adduct
                formula_validation_adduct = recovered_adduct
                formula_check = validate_formula_precursor(
                    formula, formula_validation_adduct, precursor, precursor_cell
                )
                adduct_parse_status = "inferred_formula_consistent_double_charge_from_generic_header"
                charge_correction_status = "reported_single_charge_preserved_and_double_charge_inferred"
        if formula_check["status"] == "fail_formula_precursor_conflict":
            rejected.append({
                "doi": doi,
                "pmcid": row.get("pmcid", ""),
                "table_id": row.get("table_id", ""),
                "table_row_index": row.get("table_row_index", ""),
                "compound_name": name,
                "precursor_mz": f"{precursor:.6f}",
                "formula": formula,
                "adduct": adduct,
                "reported_adduct": reported_adduct,
                "adduct_parse_status": adduct_parse_status,
                "precursor_original_decimal_places": str(precursor_decimals),
                "precursor_precision_status": precision_status,
                "formula_validation_adduct": formula_validation_adduct,
                "polarity_inference_source": polarity_inference_source,
                "precursor_column_header": row.get("precursor_column_header", ""),
                "fragment_column_header": row.get("fragment_column_header", ""),
                "reason": "existing_row_formula_precursor_conflict",
                "formula_expected_precursor_mz": formula_check.get("expected_mz", ""),
                "formula_precursor_error_da": formula_check.get("error_da", ""),
            })
            continue
        updated = dict(row)
        updated.update({
            "source_type": row.get("source_type", "") or "existing_curated_literature_target",
            "doi": doi,
            "source_doi": doi,
            "reference_url": row.get("reference_url", "") or f"https://doi.org/{doi}",
            "compound_name": name,
            "conservative_name": name,
            "precursor_mz": f"{precursor:.6f}",
            "precursor_cell_raw": precursor_cell,
            "precursor_original_decimal_places": str(precursor_decimals),
            "precursor_precision_status": precision_status,
            "diagnostic_ms2": ";".join(f"{mass:.6f}" for mass in usable_fragments),
            "fragments": ";".join(f"{mass:.6f}" for mass in usable_fragments),
            "formula_precursor_validation": formula_check["status"],
            "formula_validation_adduct": formula_validation_adduct,
            "adduct": adduct,
            "reported_adduct": reported_adduct,
            "adduct_parse_status": adduct_parse_status,
            "adduct_charge_correction_status": charge_correction_status,
            "ion_mode": polarity,
            "polarity": polarity,
            "polarity_inference_source": polarity_inference_source,
            "precursor_column_header": row.get("precursor_column_header", "") or "existing_curated_precursor_mz",
            "fragment_column_header": row.get("fragment_column_header", "") or "existing_curated_diagnostic_ms2",
            "evidence_basis": row.get("evidence_basis", "existing_curated_precursor_and_ms2"),
            "evidence_use": "feature_linked_literature_support_not_confirmation",
            "allowed_use_in_final": "tentative_only",
            "extraction_status": "usable_precursor_and_ms2_existing_curated",
            "identity_use": "literature_support_not_exact_confirmation",
        })
        output.append(updated)
    return output, rejected


def normalize_existing_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return normalize_existing_rows_with_rejections(rows)[0]


def evidence_key(row: dict[str, str]) -> str:
    return "|".join([
        normalize_doi(row.get("source_doi", "") or row.get("doi", "")),
        clean_text(row.get("compound_name", "") or row.get("conservative_name", "")).lower(),
        clean_text(row.get("ion_mode", "") or row.get("polarity", "")).upper(),
        clean_text(row.get("precursor_mz", "")),
        clean_text(row.get("diagnostic_ms2", "") or row.get("fragments", "")),
    ])


def combine_evidence_rows(
    existing: list[dict[str, str]],
    extracted: list[dict[str, str]],
    commercial_only: bool,
) -> tuple[list[dict[str, str]], Counter[str]]:
    combined: dict[str, dict[str, str]] = {}
    counts: Counter[str] = Counter()
    for origin, rows in (("existing", existing), ("open", extracted)):
        for row in rows:
            if commercial_only and clean_text(row.get("commercial_use_allowed", "")).lower() != "true":
                counts["commercial_rows_excluded_total"] += 1
                counts[f"commercial_{origin}_rows_excluded"] += 1
                continue
            key = evidence_key(row)
            if key in combined:
                counts["duplicate_evidence_rows_excluded"] += 1
                continue
            combined[key] = row
            counts[f"{origin}_rows_included"] += 1
    return list(combined.values()), counts


def bounded_rejection_text(value: Any, max_chars: int = REJECTION_VALUE_MAX_CHARS) -> str:
    raw = str(value or "")
    if len(raw) <= max_chars:
        return clean_text(raw)

    digest = hashlib.sha256()
    for start in range(0, len(raw), 65_536):
        digest.update(raw[start:start + 65_536].encode("utf-8", errors="replace"))
    edge_chars = max(1, (max_chars - 160) // 2)
    bounded = (
        f"{raw[:edge_chars]} [TRUNCATED_REJECTION_VALUE chars={len(raw)} "
        f"sha256={digest.hexdigest()}] {raw[-edge_chars:]}"
    )
    return clean_text(bounded)


def deduplicate_rejection_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    output: list[dict[str, str]] = []
    seen: set[tuple[str, ...]] = set()
    for row in rows:
        compact = {field: bounded_rejection_text(value) for field, value in row.items()}
        key = tuple(compact.get(field, "") for field in REJECTION_FIELDS)
        if key in seen:
            continue
        seen.add(key)
        output.append(compact)
    return output


def deduplicate_audit_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        key = json.dumps(row, sort_keys=True, ensure_ascii=True)
        if key in seen:
            continue
        seen.add(key)
        output.append(row)
    return output


def write_harvest_csv_artifacts(
    out_dir: Path,
    article_audit: list[dict[str, str]],
    existing: list[dict[str, str]],
    extracted: list[dict[str, str]],
    rejected: list[dict[str, str]],
    commercial_only: bool,
) -> tuple[list[dict[str, str]], Counter[str]]:
    combined_rows, combine_counts = combine_evidence_rows(existing, extracted, commercial_only)
    write_csv(out_dir / "literature_ms_evidence.csv", combined_rows, evidence_fields(combined_rows))
    write_csv(
        out_dir / "open_fulltext_article_audit.csv",
        article_audit,
        [
            "pmcid", "doi", "title", "journal", "year", "search_query", "license",
            "commercial_use_allowed", "fulltext_url", "xml_sha256", "usable_ms_rows", "article_status",
        ],
    )
    write_csv(
        out_dir / "literature_ms_table_rejections.csv",
        deduplicate_rejection_rows(rejected),
        REJECTION_FIELDS,
    )
    return combined_rows, combine_counts


def cumulative_harvest_counts(
    extracted: list[dict[str, str]],
    combine_counts: Counter[str],
    prior_manifest: dict[str, Any] | None = None,
    prior_loaded_open_rows: int = 0,
) -> dict[str, int]:
    prior = prior_manifest or {}
    new_rows = extracted[prior_loaded_open_rows:]
    new_merge_groups = sum(int(row.get("continuation_row_count", "1") or "1") > 1 for row in new_rows)
    new_collapsed_rows = sum(
        max(0, int(row.get("continuation_row_count", "1") or "1") - 1) for row in new_rows
    )
    prior_open_before = int(prior.get("open_fulltext_ms_rows_before_commercial_filter", 0) or 0)
    prior_merge_groups = int(prior.get("rowspan_continuation_groups_merged", 0) or 0)
    prior_collapsed_rows = int(prior.get("rowspan_continuation_rows_collapsed", 0) or 0)
    prior_open_excluded = int(prior.get("commercial_open_rows_excluded", 0) or 0)
    prior_duplicates = int(prior.get("duplicate_evidence_rows_excluded", 0) or 0)
    if prior:
        open_before = prior_open_before + len(new_rows)
        merge_groups = prior_merge_groups + new_merge_groups
        collapsed_rows = prior_collapsed_rows + new_collapsed_rows
        open_excluded = prior_open_excluded + combine_counts.get("commercial_open_rows_excluded", 0)
        duplicate_rows = prior_duplicates + combine_counts.get("duplicate_evidence_rows_excluded", 0)
    else:
        open_before = len(extracted)
        merge_groups = new_merge_groups
        collapsed_rows = new_collapsed_rows
        open_excluded = combine_counts.get("commercial_open_rows_excluded", 0)
        duplicate_rows = combine_counts.get("duplicate_evidence_rows_excluded", 0)
    existing_excluded = combine_counts.get("commercial_existing_rows_excluded", 0)
    return {
        "open_fulltext_ms_rows_before_commercial_filter": open_before,
        "rowspan_continuation_groups_merged": merge_groups,
        "rowspan_continuation_rows_collapsed": collapsed_rows,
        "commercial_open_rows_excluded": open_excluded,
        "commercial_existing_rows_excluded": existing_excluded,
        "commercial_rows_excluded_total": open_excluded + existing_excluded,
        "duplicate_evidence_rows_excluded": duplicate_rows,
    }


def write_checkpoint_manifest(
    out_dir: Path,
    requested_total: int,
    article_audit: list[dict[str, str]],
    existing: list[dict[str, str]],
    extracted: list[dict[str, str]],
    rejected: list[dict[str, str]],
    commercial_only: bool,
    prior_manifest: dict[str, Any] | None = None,
    prior_loaded_open_rows: int = 0,
) -> None:
    combined_rows, combine_counts = write_harvest_csv_artifacts(
        out_dir, article_audit, existing, extracted, rejected, commercial_only
    )
    cumulative_counts = cumulative_harvest_counts(
        extracted, combine_counts, prior_manifest, prior_loaded_open_rows
    )
    manifest = {
        "schema_version": HARVEST_SCHEMA_VERSION,
        "status": "checkpoint_open_literature_ms_harvest",
        "requested_fulltext_articles": requested_total,
        "fulltext_articles_fetched": len(article_audit),
        "combined_ms_evidence_rows": len(combined_rows),
        "commercial_only": commercial_only,
        **dict(combine_counts),
        **cumulative_counts,
    }
    atomic_write_text(
        out_dir / "literature_ms_harvest_manifest.json",
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
    )


def load_prior_harvest(
    prior_dir: Path | None,
    commercial_only: bool | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]], dict[str, Any]]:
    if prior_dir is None:
        return [], [], [], {}
    manifest_path = prior_dir / "literature_ms_harvest_manifest.json"
    required_paths = [
        prior_dir / "open_fulltext_article_audit.csv",
        prior_dir / "literature_ms_evidence.csv",
        prior_dir / "literature_ms_table_rejections.csv",
    ]
    if not manifest_path.exists() or any(not path.exists() for path in required_paths):
        raise ValueError("existing harvest directory is missing its manifest or required CSV artifacts")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if manifest.get("schema_version") != HARVEST_SCHEMA_VERSION:
        raise ValueError(
            f"existing harvest schema {manifest.get('schema_version')!r} is not safe to resume; "
            f"expected {HARVEST_SCHEMA_VERSION}"
        )
    if manifest.get("status") not in {
        "checkpoint_open_literature_ms_harvest",
        "complete_open_literature_ms_harvest",
        "usable_partial_below_requested_fulltext_count",
    }:
        raise ValueError(f"existing harvest manifest has an unsupported status: {manifest.get('status')!r}")
    if commercial_only is not None and bool(manifest.get("commercial_only")) != commercial_only:
        raise ValueError(
            "existing harvest commercial_only mode does not match the requested run; "
            "resume with the same mode or start a new output directory"
        )

    raw_article_rows = read_csv(required_paths[0])
    prior_rejected = read_csv(required_paths[2])
    article_rows: list[dict[str, str]] = []
    seen_pmcids: set[str] = set()
    seen_dois: set[str] = set()
    for row in raw_article_rows:
        pmcid = clean_text(row.get("pmcid", "")).upper()
        doi = normalize_doi(row.get("doi", ""))
        if not pmcid or not valid_doi(doi) or pmcid in seen_pmcids or doi in seen_dois:
            prior_rejected.append({
                "doi": doi,
                "pmcid": pmcid,
                "reason": "resume_prior_article_invalid_or_duplicate",
            })
            continue
        updated = dict(row)
        updated["pmcid"] = pmcid
        updated["doi"] = doi
        article_rows.append(updated)
        seen_pmcids.add(pmcid)
        seen_dois.add(doi)

    raw_open_rows = [
        row for row in read_csv(required_paths[1]) if row.get("source_type") == "open_full_text_table"
    ]
    open_rows: list[dict[str, str]] = []
    row_rejections: list[dict[str, str]] = []
    for raw_row in raw_open_rows:
        accepted, rejected_rows = normalize_existing_rows_with_rejections([raw_row])
        if accepted:
            # Schema-matched resume rows have already passed extraction gates. Revalidate them,
            # but preserve their original evidence semantics and audit statuses byte-for-byte.
            open_rows.append(dict(raw_row))
        else:
            row_rejections.extend(rejected_rows)
    for row in row_rejections:
        row["reason"] = f"resume_prior_{row.get('reason', 'evidence_row_rejected')}"
    prior_rejected.extend(row_rejections)
    linked_open_rows: list[dict[str, str]] = []
    for row in open_rows:
        pmcid = clean_text(row.get("pmcid", "")).upper()
        doi = normalize_doi(row.get("doi", ""))
        if pmcid in seen_pmcids and doi in seen_dois:
            linked_open_rows.append(row)
            continue
        prior_rejected.append({
            "doi": doi,
            "pmcid": pmcid,
            "table_id": row.get("table_id", ""),
            "table_row_index": row.get("table_row_index", ""),
            "compound_name": row.get("compound_name", ""),
            "precursor_mz": row.get("precursor_mz", ""),
            "reason": "resume_prior_evidence_missing_matching_article_audit",
        })
    return article_rows, linked_open_rows, prior_rejected, manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-articles", type=int, default=250)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--sleep-sec", type=float, default=0.08)
    parser.add_argument("--existing-evidence", type=Path)
    parser.add_argument(
        "--existing-harvest-dir",
        type=Path,
        help="Resume from a prior clean harvest directory and extend the cumulative full-text audit.",
    )
    parser.add_argument("--commercial-only", action="store_true")
    parser.add_argument(
        "--doi-list",
        action="append",
        default=[],
        type=Path,
        help="Resolve and harvest only DOI values from CSV/JSON/text files.",
    )
    parser.add_argument(
        "--query",
        action="append",
        nargs="+",
        default=[],
        help="Override the default Europe PMC queries; repeatable.",
    )
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    prior_dir = args.existing_harvest_dir
    try:
        prior_article_rows, prior_open_evidence, prior_rejected, prior_manifest = load_prior_harvest(
            prior_dir, args.commercial_only
        )
    except (ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    prior_articles_by_pmcid = {
        clean_text(row.get("pmcid", "")).upper(): row
        for row in prior_article_rows
        if clean_text(row.get("pmcid", ""))
    }
    prior_dois = {normalize_doi(row.get("doi", "")) for row in prior_article_rows if valid_doi(row.get("doi", ""))}
    existing, existing_rejections = normalize_existing_rows_with_rejections(read_csv(args.existing_evidence))
    target_dois = read_target_dois(args.doi_list)
    requested_total = len(target_dois) if target_dois else max(1, args.max_articles)
    new_articles_needed = max(0, requested_total - len(prior_articles_by_pmcid))
    op = opener()
    search_target = new_articles_needed + max(25, math.ceil(new_articles_needed * 0.20))
    queries = [" ".join(parts) for parts in args.query] if args.query else DEFAULT_QUERIES
    targeted_resolution: list[dict[str, str]] = []
    if new_articles_needed and target_dois:
        articles, search_errors, targeted_resolution = resolve_europe_pmc_dois(
            op,
            target_dois,
            args.page_size,
            args.sleep_sec,
            exclude_pmcids=set(prior_articles_by_pmcid),
            exclude_dois=prior_dois,
        )
    elif new_articles_needed:
        articles, search_errors = search_europe_pmc(
            op,
            queries,
            max(1, search_target),
            args.page_size,
            args.sleep_sec,
            exclude_pmcids=set(prior_articles_by_pmcid),
            exclude_dois=prior_dois,
        )
    else:
        articles, search_errors = [], []
    article_audit: list[dict[str, str]] = list(prior_articles_by_pmcid.values())
    extracted: list[dict[str, str]] = list(prior_open_evidence)
    rejected: list[dict[str, str]] = list(prior_rejected) + existing_rejections
    fetch_errors: list[dict[str, str]] = []
    for index, article in enumerate(articles, start=1):
        if len(article_audit) >= requested_total:
            break
        pmcid = article["pmcid"]
        fulltext_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
        article["fulltext_url"] = fulltext_url
        try:
            xml_bytes = fetch_bytes(op, fulltext_url)
            root = ET.fromstring(xml_bytes)
        except Exception as exc:  # noqa: BLE001 - persisted in the audit.
            fetch_errors.append({"pmcid": pmcid, "doi": article.get("doi", ""), "error": type(exc).__name__})
            continue
        xml_hash = hashlib.sha256(xml_bytes).hexdigest()
        license_text, license_url = article_license(root, article.get("license", ""))
        article["license"] = license_text
        article["license_url"] = license_url
        article = article_metadata(root, article)
        article_doi = normalize_doi(article.get("doi", ""))
        if article_doi in prior_dois:
            rejected.append({
                "doi": article_doi,
                "pmcid": pmcid,
                "reason": "article_duplicate_doi_after_fulltext_metadata",
            })
            continue
        rows, table_rejections = extract_table_rows(root, article, xml_hash)
        extracted.extend(rows)
        rejected.extend(table_rejections)
        article_audit.append({
            "pmcid": pmcid,
            "doi": article.get("doi", ""),
            "title": article.get("title", ""),
            "journal": article.get("journal", ""),
            "year": article.get("year", ""),
            "search_query": article.get("query", ""),
            "license": license_text,
            "commercial_use_allowed": "true" if commercial_license(license_text) else "false",
            "fulltext_url": fulltext_url,
            "xml_sha256": xml_hash,
            "usable_ms_rows": str(len(rows)),
            "article_status": "usable_ms_evidence_found" if rows else "no_usable_precursor_ms2_table_rows",
        })
        prior_dois.add(article_doi)
        write_checkpoint_manifest(
            args.out_dir,
            requested_total,
            article_audit,
            existing,
            extracted,
            rejected,
            args.commercial_only,
            prior_manifest,
            len(prior_open_evidence),
        )
        print(json.dumps({"article": index, "pmcid": pmcid, "usable_ms_rows": len(rows)}, ensure_ascii=True), flush=True)
        time.sleep(max(0.0, args.sleep_sec))

    combined_rows, combine_counts = write_harvest_csv_artifacts(
        args.out_dir,
        article_audit,
        existing,
        extracted,
        rejected,
        args.commercial_only,
    )
    status_counts = Counter(row.get("article_status", "") for row in article_audit)
    open_rows = [row for row in combined_rows if row.get("source_type") == "open_full_text_table"]
    existing_rows_in_output = [row for row in combined_rows if row.get("source_type") != "open_full_text_table"]
    cumulative_counts = cumulative_harvest_counts(
        extracted, combine_counts, prior_manifest, len(prior_open_evidence)
    )
    cumulative_search_errors = deduplicate_audit_rows(
        list(prior_manifest.get("search_errors", [])) + search_errors
    )
    cumulative_fetch_errors = deduplicate_audit_rows(
        list(prior_manifest.get("fetch_errors", [])) + fetch_errors
    )
    manifest = {
        "schema_version": HARVEST_SCHEMA_VERSION,
        "status": (
            "complete_open_literature_ms_harvest"
            if len(article_audit) >= requested_total
            else "usable_partial_below_requested_fulltext_count"
        ),
        "requested_fulltext_articles": requested_total,
        "prior_fulltext_articles": len(prior_articles_by_pmcid),
        "new_fulltext_articles_fetched": len(article_audit) - len(prior_articles_by_pmcid),
        "search_result_articles": len(articles),
        "fulltext_articles_fetched": len(article_audit),
        "articles_with_usable_ms_rows": status_counts.get("usable_ms_evidence_found", 0),
        "articles_without_usable_ms_rows": status_counts.get("no_usable_precursor_ms2_table_rows", 0),
        "open_fulltext_ms_rows_before_commercial_filter": cumulative_counts[
            "open_fulltext_ms_rows_before_commercial_filter"
        ],
        "rowspan_continuation_groups_merged": cumulative_counts["rowspan_continuation_groups_merged"],
        "rowspan_continuation_rows_collapsed": cumulative_counts["rowspan_continuation_rows_collapsed"],
        "open_fulltext_ms_rows": len(open_rows),
        "existing_curated_ms_rows": len(existing),
        "existing_curated_rows_in_output": len(existing_rows_in_output),
        "existing_rows_rejected_by_numeric_or_identity_gate": len(existing_rejections),
        "combined_ms_evidence_rows": len(combined_rows),
        "commercial_compatible_open_rows": sum(row.get("commercial_use_allowed") == "true" for row in open_rows),
        "commercial_compatible_existing_rows": sum(
            row.get("commercial_use_allowed") == "true" for row in existing_rows_in_output
        ),
        "commercial_rows_excluded_total": cumulative_counts["commercial_rows_excluded_total"],
        "commercial_open_rows_excluded": cumulative_counts["commercial_open_rows_excluded"],
        "commercial_existing_rows_excluded": cumulative_counts["commercial_existing_rows_excluded"],
        "duplicate_evidence_rows_excluded": cumulative_counts["duplicate_evidence_rows_excluded"],
        "search_errors": cumulative_search_errors,
        "fetch_errors": cumulative_fetch_errors,
        "commercial_only": args.commercial_only,
        "targeted_doi_mode": bool(target_dois),
        "targeted_dois_requested": len(target_dois),
        "targeted_dois_open_fulltext_resolved": sum(
            row.get("status") in {
                "complete_open_fulltext_resolved",
                "complete_open_fulltext_previously_harvested",
            }
            for row in targeted_resolution
        ),
        "targeted_dois_without_europe_pmc_fulltext": sum(
            row.get("status") == "blocked_no_europe_pmc_fulltext" for row in targeted_resolution
        ),
        "resumed_from_checkpoint": bool(prior_manifest),
        "outputs": {
            "evidence": str(args.out_dir / "literature_ms_evidence.csv"),
            "article_audit": str(args.out_dir / "open_fulltext_article_audit.csv"),
            "table_rejections": str(args.out_dir / "literature_ms_table_rejections.csv"),
        },
        "hard_statement": (
            "Only rows with a DOI, compound name, precursor m/z, and at least one lower-mass MS2 fragment enter "
            "the matching library. Method-only papers and tables without explicit MS2 are rejected. When "
            "commercial_only is enabled, every output row must explicitly declare commercial_use_allowed=true."
        ),
    }
    atomic_write_text(
        args.out_dir / "literature_ms_harvest_manifest.json",
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
    )
    if targeted_resolution:
        write_csv(
            args.out_dir / "targeted_open_fulltext_resolution.csv",
            targeted_resolution,
            ["doi", "primary_category", "pmcid", "status"],
        )
    print(json.dumps(manifest, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
