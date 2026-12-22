#!/usr/bin/env python
"""Extract source-located activity and compound-content evidence from article XML."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

from harvest_open_literature_ms_evidence import clean_text, local_name, normalize_doi, table_grid


ACTIVITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("dpph", re.compile(r"\bDPPH\b", re.I)),
    ("abts", re.compile(r"\bABTS\b", re.I)),
    ("frap", re.compile(r"\bFRAP\b|ferric reducing", re.I)),
    ("orac", re.compile(r"\bORAC\b", re.I)),
    ("dmpd", re.compile(r"\bDMPD\b", re.I)),
    ("cuprac", re.compile(r"\bCUPRAC\b", re.I)),
    ("electrochemical_index", re.compile(r"^\s*EI(?:\s*\(|\s*$)", re.I)),
    ("antioxidant_index_50", re.compile(r"\bAI\s*50\b", re.I)),
    ("reducing_power", re.compile(r"\bRPA\b|reducing\s+power", re.I)),
    ("hydroxyl_radical_scavenging", re.compile(r"(?:[·•]\s*)?OH[-‐‑–— ]?RSA|hydroxyl\s+radical", re.I)),
    ("ferrous_ion_chelation", re.compile(r"\bFICA\b|ferrous\s+ion\s+chelat", re.I)),
    ("total_antioxidant_capacity", re.compile(r"\bTAC\b(?=[^\n]{0,50}(?:TE|trolox))|total\s+antioxidant\s+capacity", re.I)),
    ("phosphomolybdenum", re.compile(r"phosphomolybdenum", re.I)),
    ("pbd", re.compile(r"\bPBD\b", re.I)),
    ("beta_carotene_bleaching", re.compile(r"beta[- ]?carotene\s+bleach|β[-‐ ]?carotene\s+bleach", re.I)),
    ("lipid_peroxidation_inhibition", re.compile(r"(?:anti[- ]?)?lipid\s+peroxidation", re.I)),
    ("iron_chelation", re.compile(r"iron\s+chelat", re.I)),
    ("copper_chelation", re.compile(r"copper\s+chelat", re.I)),
    ("metal_chelation", re.compile(r"(?:metal\s+)?chelat", re.I)),
    ("alpha_glucosidase_inhibition", re.compile(r"(?:alpha|α)[-‐‑–— ]?glucosidase", re.I)),
    ("alpha_amylase_inhibition", re.compile(r"(?:alpha|α)[-‐‑–— ]?amylase", re.I)),
    ("alpha_glucosidase_inhibition", re.compile(r"glucosidase", re.I)),
    ("alpha_amylase_inhibition", re.compile(r"amylase", re.I)),
    ("acetylcholinesterase_inhibition", re.compile(r"acetylcholinesterase|\bAChE\b", re.I)),
    ("butyrylcholinesterase_inhibition", re.compile(r"butyrylcholinesterase|\bBChE\b", re.I)),
    ("tyrosinase_inhibition", re.compile(r"tyrosina(?:s|e)", re.I)),
    ("carbonic_anhydrase_inhibition", re.compile(r"carbonic anhydrase|\bCA\s+inhibitory", re.I)),
    ("carbonic_anhydrase_inhibition", re.compile(r"\bhCA(?:\s|-)*[I1V]*\b", re.I)),
    ("antibacterial_mic", re.compile(r"\bMIC\b|minimum inhibitory concentration", re.I)),
    ("antibacterial_mbc", re.compile(r"\bMBC\b|minimum bactericidal concentration", re.I)),
    ("inhibition_zone", re.compile(r"inhibition zone|zone of inhibition", re.I)),
    ("cytotoxicity", re.compile(r"cytotoxic|\bMTT\b|cell viability", re.I)),
    ("anti_inflammatory", re.compile(r"anti[- ]?inflamm|nitric oxide|\bNO inhibition\b", re.I)),
    ("ic50", re.compile(r"\bIC\s*50\b|IC₅₀", re.I)),
    ("ec50", re.compile(r"\bEC\s*50\b|EC₅₀", re.I)),
    ("inhibition", re.compile(r"inhibition|inhibitory activity|scavenging activity", re.I)),
    ("antioxidant_activity", re.compile(r"antioxidant|radical scavenging|reducing power", re.I)),
    ("antimicrobial_activity", re.compile(r"antimicrobial|antibacterial|antifungal", re.I)),
)

CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("total_phenolic_content", re.compile(r"total phenolic|\bTPC\b", re.I)),
    ("total_flavonoid_content", re.compile(r"total flavonoid|\bTFC\b", re.I)),
    ("total_anthocyanin_content", re.compile(r"total anthocyanin|monomeric anthocyanin", re.I)),
    ("total_condensed_tannin_content", re.compile(r"total condensed tannin|\bTCT\b", re.I)),
    ("total_tannin_content", re.compile(r"total tannin|\bTTC\b", re.I)),
    ("compound_content", re.compile(
        r"content|concentration|amount|quantity|quantification|yield|"
        r"determination\s+of\s+(?:\d+\s+)?(?:individual\s+)?(?:phenolic\s+)?compounds?",
        re.I,
    )),
)

IDENTITY_HEADER_RE = re.compile(
    r"compound|analyte|sample|extract|fraction|treatment|cultivar|variety|plant part|material|group|name|inhibitor|ligand|peak\s*(?:number|no\.?)",
    re.I,
)
UNIT_RE = re.compile(
    r"(?:mg|[µμ]g|ug|ng|g|mmol|[µμ]mol|umol|nmol|mL|[µμ]L|uL)"
    r"(?:\s+[A-Za-z0-9α-ωΑ-Ω-]+){0,4}"
    r"\s*/\s*(?:\d+(?:\.\d+)?\s*)?(?:g|kg|mL|L)(?:\s+(?:extract|DW|FW))?|"
    r"(?:mg|[µμ]g|ug|ng|mmol|[µμ]mol|umol|nmol)(?:\s+[A-Za-z0-9α-ωΑ-Ω+.-]+){0,4}"
    r"\s+(?:g|kg|mL|L)\s*[−-]\s*1(?:\s*d\.?w\.?)?|"
    r"[µμ]mol\s+TE\s*/\s*g|%|(?<![A-Za-z])(?:mm|[µμ]M|uM|mM)(?![A-Za-z])",
    re.I,
)
VALUE_RE = re.compile(r"^\s*(?P<relation><=|>=|<|>|≤|≥)?\s*(?P<value>-?\d+(?:\.\s*\d+)?)")
ERROR_RE = re.compile(r"(?:±|\+/-)\s*(-?\d+(?:\.\s*\d+)?)")
MEASUREMENT_CELL_RE = re.compile(
    r"^\s*(?:<=|>=|<|>|≤|≥)?\s*-?\d+(?:\.\s*\d+)?"
    r"(?:\s*(?:±|\+/-)\s*-?\d+(?:\.\d+)?)?"
    r"\s*(?:[a-z]{1,5}|ns|\*{1,5})?\s*$",
    re.I,
)
ACTIVITY_TITLE_RE = re.compile(
    r"activity|antioxid|antimicrobial|antibacterial|antifungal|anti-inflammatory|cytotoxic|inhibitory|"
    r"inhibition|bioactiv|DPPH|ABTS|FRAP|ORAC|IC50|MIC",
    re.I,
)
STATISTIC_HEADER_RE = re.compile(
    r"^(?:r\s*(?:2|\^2)|r²|p(?:\s*-?value)?|q\s*2|rmse|mae|sd|se|sem|cv(?:\s*%)?|"
    r"confidence\s+interval|ci|(?:antioxidant\s+)?composite\s+index|composite\s+score|index)$",
    re.I,
)
NON_EXPERIMENTAL_ACTIVITY_RE = re.compile(
    r"binding(?:\s+free)?\s+energy|docking|molecular\s+dynamics|in\s+silico|predicted\s+activity|"
    r"interaction\s+profiles?|interactions?\s+of\s+(?:the\s+)?ligands?|"
    r"response\s+surface|orthogonal\s+experiment|range\s+analysis|predicted\s+and\s+experimental|"
    r"optimization\s+(?:experiment|model|result)|"
    r"inhibition\s+constant.*(?:calculated|predicted)|correlation|regression|principal\s+component|"
    r"\bPCA\b|loading\s+plot|heatmap",
    re.I,
)
CONTROL_RE = re.compile(
    r"control|standard|trolox|ascorbic\s+acid|gallic\s+acid|quercetin|acarbose|fluconazole|"
    r"ampicillin|chloramphenicol|cipro-?floxacin|erythromycin|gentamicin|doxorubicin|"
    r"galantamine|tacrine|acetazolamide|caspofungin|\bEDTA\b|\bETDA\b|^AA$|^Amp$|^Flu$|"
    r"\bBHA\b|\bBHT\b|tocopherol|oxacillin|colistin",
    re.I,
)
FRACTION_RE = re.compile(r"fraction|subfraction|fractionated", re.I)
EXTRACT_RE = re.compile(
    r"extract|decoction|infusion|essential\s+oil|crude|macerat|hydrolysate|lysate",
    re.I,
)
MATERIAL_RE = re.compile(
    r"leaf|leaves|seed|fruit|peel|root|stem|bark|flower|pollen|juice|oil|tea|wine|honey|"
    r"flour|powder|pulp|pomace|pit|pits|cherry|cultivar|variety|sample|diet|food|kombucha|propolis",
    re.I,
)
CONCENTRATION_RE = re.compile(
    r"(?:at|concentration(?:\s+of)?|dose(?:\s+of)?)\s*[:=]?\s*"
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>(?:mg|[µμ]g|ug|ng|g)\s*/\s*(?:mL|L|kg|g)|"
    r"mM|[µμ]M|uM)",
    re.I,
)
TIME_RE = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>h|hr|hrs|hours?|min|minutes?|s|sec|seconds?)\b",
    re.I,
)
REPLICATE_RE = re.compile(
    r"\bn\s*=\s*(?P<count>\d+)\b|(?P<count_words>\d+)\s+(?:independent\s+)?replicates?",
    re.I,
)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return [{str(key): str(value or "") for key, value in row.items()} for row in csv.DictReader(handle)]


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields: list[str] = []
    for row in rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    if not fields:
        fields = ["status"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def fetch_xml(url: str, cache_path: Path, timeout: int = 60) -> bytes:
    if cache_path.is_file():
        payload = cache_path.read_bytes()
        ET.fromstring(payload)
        return payload
    request = urllib.request.Request(url, headers={"User-Agent": "PlantMS-Studio/0.15 activity-extraction"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read()
    ET.fromstring(payload)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(payload)
    return payload


def node_text(node: ET.Element) -> str:
    return clean_text(" ".join(node.itertext()))


def article_metadata(root: ET.Element, fallback: dict[str, str]) -> dict[str, str]:
    doi = ""
    title = ""
    journal = ""
    year = ""
    for node in root.iter():
        name = local_name(node.tag)
        if name == "article-id" and node.attrib.get("pub-id-type", "").lower() == "doi" and not doi:
            doi = normalize_doi(node_text(node))
        elif name == "article-title" and not title:
            title = node_text(node)
        elif name == "journal-title" and not journal:
            journal = node_text(node)
        elif name == "year" and not year:
            year = node_text(node)
    return {
        "doi": doi or normalize_doi(fallback.get("doi", "")),
        "title": title or fallback.get("title", ""),
        "journal": journal or fallback.get("journal", ""),
        "year": year or fallback.get("year", ""),
        "pmcid": fallback.get("pmcid", ""),
        "fulltext_url": fallback.get("fulltext_url", ""),
        "license": fallback.get("license", ""),
        "commercial_use_allowed": fallback.get("commercial_use_allowed", ""),
    }


def section_titles(root: ET.Element) -> list[str]:
    values: list[str] = []
    for node in root.iter():
        if local_name(node.tag) == "title":
            value = node_text(node)
            if value:
                values.append(value)
    return values


def completeness_row(root: ET.Element, meta: dict[str, str], xml_hash: str) -> dict[str, str]:
    titles = section_titles(root)
    joined_titles = " | ".join(titles)
    full_text = node_text(root)
    tables = sum(local_name(node.tag) == "table-wrap" for node in root.iter())
    figures = sum(local_name(node.tag) == "fig" for node in root.iter())
    supplements = sum(local_name(node.tag) in {"supplementary-material", "media"} for node in root.iter())
    image_tables = 0
    for wrapper in root.iter():
        if local_name(wrapper.tag) != "table-wrap":
            continue
        has_table = any(local_name(node.tag) == "table" for node in wrapper.iter())
        has_graphic = any(local_name(node.tag) in {"graphic", "inline-graphic"} for node in wrapper.iter())
        image_tables += int(has_graphic and not has_table)
    has_methods = bool(re.search(r"methods?|materials? and methods?|experimental", joined_titles, re.I))
    has_results = bool(re.search(r"results?|findings", joined_titles, re.I))
    activity_signal = bool(ACTIVITY_TITLE_RE.search(full_text))
    content_signal = bool(has_content_table_signal(full_text) or re.search(
        r"total phenolic|total flavonoid|total anthocyanin|total condensed tannin|quantification of|quantitative determination|"
        r"compound content|concentration of (?:phenolic|flavonoid|anthocyanin)|(?:mg|µg|ug)\s*/\s*g",
        full_text,
        re.I,
    ))
    if image_tables:
        status = "partial_blocked_image_table"
    elif supplements and tables and has_methods and has_results:
        status = "main_text_screenable_supplement_unverified"
    elif tables and has_methods and has_results:
        status = "complete_fulltext_screenable"
    else:
        status = "partial_fulltext_structure"
    return {
        "paper_id": stable_id("paper", meta["doi"] or meta["pmcid"]),
        "doi": meta["doi"],
        "pmcid": meta["pmcid"],
        "title": meta["title"],
        "journal": meta["journal"],
        "year": meta["year"],
        "fulltext_url": meta["fulltext_url"],
        "xml_sha256": xml_hash,
        "xml_present": "true",
        "methods_section_present": str(has_methods).lower(),
        "results_section_present": str(has_results).lower(),
        "table_count": str(tables),
        "figure_count": str(figures),
        "supplement_reference_count": str(supplements),
        "supplement_acquisition_status": "not_acquired" if supplements else "not_applicable_no_supplement_reference",
        "image_table_count": str(image_tables),
        "activity_signal_present": str(activity_signal).lower(),
        "content_signal_present": str(content_signal).lower(),
        "completeness_status": status,
        "distribution_scope": "public_source_record_license_bound",
        "commercial_use_allowed": meta["commercial_use_allowed"],
    }


def endpoint_name(value: str) -> str:
    for name, pattern in ACTIVITY_PATTERNS:
        if pattern.search(value):
            return name
    return ""


def content_metric(value: str) -> str:
    if re.search(r"\bTAC\b", value, re.I) and re.search(r"C\s*3\s*G|cyanidin|anthocyanin", value, re.I):
        return "total_anthocyanin_content"
    for name, pattern in CONTENT_PATTERNS:
        if pattern.search(value):
            return name
    return ""


def has_content_table_signal(value: str) -> bool:
    return bool(re.search(
        r"total\s+(?:phenolic|flavonoid|anthocyanin|condensed\s+tannin|tannin)|"
        r"\b(?:TPC|TFC|TAC|TCT|TTC)\b|quantification|quantitative\s+determination|"
        r"compound\s+content|concentration\s+of\s+(?:phenolic|flavonoid|anthocyanin)|"
        r"\bcontent\s*\([^)]*(?:mg|[µμ]g|ug|ng|mmol|[µμ]mol|umol)",
        value,
        re.I,
    ))


def parse_value(value: str) -> tuple[str, str, str]:
    match = VALUE_RE.search(clean_text(value))
    if not match:
        return "", "", ""
    parsed = float(match.group("value").replace(" ", ""))
    if not math.isfinite(parsed):
        return "", "", ""
    relation = (match.group("relation") or "=").replace("≤", "<=").replace("≥", ">=")
    error = ERROR_RE.search(value)
    return f"{parsed:g}", relation, f"{float(error.group(1).replace(' ', '')):g}" if error else ""


def is_measurement_cell(value: str) -> bool:
    text = clean_text(value)
    if MEASUREMENT_CELL_RE.fullmatch(text):
        return True
    if "/" in text:
        parts = [clean_text(part) for part in text.split("/", 1)]
        return all(part.lower() in {"nd", "na"} or bool(MEASUREMENT_CELL_RE.fullmatch(part)) for part in parts)
    return False


def activity_cell_variants(endpoint_raw: str, raw_value: str) -> list[tuple[str, str]]:
    if re.search(r"\bMIC\b", endpoint_raw, re.I) and re.search(r"\bMBC\b", endpoint_raw, re.I) and "/" in raw_value:
        mic_value, mbc_value = (clean_text(part) for part in raw_value.split("/", 1))
        unit = extract_unit(endpoint_raw)
        suffix = f" ({unit})" if unit else ""
        return [(f"MIC{suffix}", mic_value), (f"MBC{suffix}", mbc_value)]
    return [(endpoint_raw, raw_value)]


def extract_unit(*values: str) -> str:
    for value in values:
        match = UNIT_RE.search(clean_text(value).replace("μ", "µ"))
        if match:
            return clean_text(match.group(0))
    return ""


def extract_units(value: str) -> list[str]:
    text = clean_text(value).replace("μ", "µ")
    return [clean_text(match.group(0)) for match in UNIT_RE.finditer(text)]


def extract_replicate_count(*values: str) -> str:
    for value in values:
        match = REPLICATE_RE.search(clean_text(value))
        if match:
            return match.group("count") or match.group("count_words") or ""
    return ""


def extract_concentration(*values: str) -> str:
    for value in values:
        match = CONCENTRATION_RE.search(clean_text(value).replace("μ", "µ"))
        if match:
            return f"{match.group('value')} {match.group('unit')}"
    return ""


def extract_reaction_time(*values: str) -> str:
    for value in values:
        text = clean_text(value)
        for match in TIME_RE.finditer(text):
            prefix = text[max(0, match.start() - 30) : match.start()].lower()
            if re.search(r"incubat|reaction|exposure|treat|assay|mtt|culture", prefix) or match.group("unit").lower().startswith("h"):
                return f"{match.group('value')} {match.group('unit')}"
    return ""


def activity_unit(endpoint_raw: str, caption: str, table_text: str = "") -> str:
    direct_units = extract_units(endpoint_raw)
    if re.search(r"\b(?:IC\s*50|EC\s*50|MIC|MBC)\b", endpoint_raw, re.I):
        concentration_unit = next((unit for unit in direct_units if unit != "%"), "")
        if concentration_unit:
            return concentration_unit
    if direct_units:
        return direct_units[0]
    if re.search(r"%\s*(?:inhibition|scavenging)|(?:inhibition|scavenging)[^.;]{0,40}%", caption, re.I):
        return "%"
    endpoint = endpoint_name(endpoint_raw) or endpoint_name(caption)
    if not endpoint:
        return ""
    for value in (caption, table_text):
        text = clean_text(value).replace("μ", "µ")
        for match in UNIT_RE.finditer(text):
            prefix = text[max(0, match.start() - 55) : match.start()]
            if re.search(r"\b(?:IC\s*50|EC\s*50|MIC|MBC|inhibition\s+zone|expressed\s+as)\b", prefix, re.I):
                if re.search(r"\bat\s+\d+(?:\.\d+)?\s*$", prefix, re.I):
                    continue
                return clean_text(match.group(0))
    return ""


def classify_activity_object(
    identifier_header: str, identifier: str, caption: str, scope_hints: dict[str, str] | None = None,
) -> str:
    identifier_text = clean_text(identifier)
    header_text = clean_text(identifier_header)
    if CONTROL_RE.search(identifier_text):
        return "compound"
    if re.search(r"\b(?:hydro\w*\s+)?extracts?\s+of\b|\btested\s+extracts?\b", caption, re.I):
        return "extract"
    hinted = (scope_hints or {}).get(identifier_text.lower(), "")
    if hinted:
        return hinted
    if "+" in identifier_text and len(identifier_text) <= 80:
        return "combination"
    if FRACTION_RE.search(identifier_text) or re.fullmatch(r"[A-Z]{1,8}F", identifier_text):
        return "fraction"
    if EXTRACT_RE.search(identifier_text):
        return "extract"
    if MATERIAL_RE.search(identifier_text):
        return "material"
    if re.search(r"compound|analyte|pure|isolated|standard|inhibitor|ligand", header_text, re.I):
        return "compound"
    if FRACTION_RE.search(header_text):
        return "fraction"
    if EXTRACT_RE.search(header_text):
        return "extract"
    if "subfraction" in caption.lower() and re.fullmatch(r"[A-Za-z]{2,8}F", identifier_text):
        return "fraction"
    if "crude extract" in caption.lower() and re.fullmatch(r"[A-Za-z]{2,8}E", identifier_text):
        return "extract"
    caption_text = caption.lower()
    if re.search(r"\bfractions?\b", caption_text) and not re.search(r"extracts?\s*/\s*fractions?|extracts?\s+and\s+fractions?", caption_text):
        return "fraction"
    if re.search(r"\bextracts?\b", caption_text) and not re.search(r"extracts?\s*/\s*fractions?|extracts?\s+and\s+fractions?", caption_text):
        return "extract"
    if re.search(r"fruit|leaf|leaves|flower|pollen|food|tea|juice|berry|kombucha|propolis", caption_text):
        return "material"
    return "unknown"


def abbreviation_scope_hints(article_text: str) -> dict[str, str]:
    hints: dict[str, str] = {}
    scope_patterns = (
        ("fraction", re.compile(r"\b(?:fraction|subfraction)\b", re.I)),
        ("extract", re.compile(r"\b(?:extract|decoction|infusion|hydrolysate)\b", re.I)),
        ("material", re.compile(r"\b(?:leaf|leaves|fruit|peel|root|seed|flower|pollen|juice|tea|pit|pits|cherry)\b", re.I)),
    )
    clauses = re.split(r"(?<=[.;])\s+", clean_text(article_text))
    for clause in clauses:
        if len(clause) > 800:
            clause = clause[:800]
        for scope, phrase_pattern in scope_patterns:
            if not phrase_pattern.search(clause):
                continue
            for match in re.finditer(r"\(([A-Z][A-Za-z0-9-]{1,15})\)", clause):
                hints.setdefault(match.group(1).lower(), scope)
            for match in re.finditer(r"\b([A-Z][A-Za-z0-9-]{1,15})\s*,", clause):
                hints.setdefault(match.group(1).lower(), scope)
            for match in re.finditer(
                r"\b([A-Z][A-Za-z0-9-]{1,15})\s+(?:stands\s+for|represents)\b",
                clause,
                re.I,
            ):
                hints.setdefault(match.group(1).lower(), scope)
    return hints


def table_context(wrapper: ET.Element, table_index: int) -> tuple[str, str, str, list[list[str]]] | None:
    table = next((node for node in wrapper.iter() if local_name(node.tag) == "table"), None)
    if table is None:
        return None
    table_id = wrapper.attrib.get("id", "") or f"table_{table_index}"
    caption = next((node_text(node) for node in wrapper if local_name(node.tag) == "caption"), "")
    return table_id, caption, node_text(wrapper), table_grid(table)


def data_start_index(grid: list[list[str]], caption: str = "") -> int | None:
    has_table_signal = bool(endpoint_name(caption) or content_metric(caption))
    for index, row in enumerate(grid[:12]):
        numeric_cells = sum(is_measurement_cell(cell) for cell in row)
        if numeric_cells and (index > 0 or has_table_signal):
            return index
    return None


def header_paths(grid: list[list[str]], data_start: int) -> tuple[list[str], list[str]]:
    width = max((len(row) for row in grid), default=0)
    paths: list[str] = []
    leaves: list[str] = []
    for column in range(width):
        parts: list[str] = []
        for row in grid[:data_start]:
            value = clean_text(row[column]) if column < len(row) else ""
            if value and (not parts or value != parts[-1]):
                parts.append(value)
        paths.append(" | ".join(parts))
        leaves.append(parts[-1] if parts else "")
    return paths, leaves


def identifier_indexes(headers: list[str], leaves: list[str], grid: list[list[str]], data_start: int) -> list[int]:
    explicit = [index for index, header in enumerate(headers) if IDENTITY_HEADER_RE.search(header)]
    if explicit:
        first_measurement = min(
            (index for index, header in enumerate(headers) if endpoint_name(header) or content_metric(header) or extract_unit(header)),
            default=len(headers),
        )
        leading = [index for index in explicit if index < first_measurement]
        if leading:
            return leading
    inferred: list[int] = []
    for column in range(len(headers)):
        values = [clean_text(row[column]) for row in grid[data_start : data_start + 20] if column < len(row)]
        populated = [value for value in values if value]
        if populated and sum(bool(parse_value(value)[0]) for value in populated) / len(populated) < 0.25:
            inferred.append(column)
        else:
            break
    return inferred or [0]


def row_identity(row: list[str], indexes: list[int]) -> tuple[str, str]:
    values = [clean_text(row[index]) for index in indexes if index < len(row) and clean_text(row[index])]
    if not values:
        return "", ""
    return values[-1], " | ".join(values[:-1])


def assay_target_from_header(path: str, leaf: str) -> str:
    parts = [clean_text(value) for value in path.split("|") if clean_text(value)]
    candidates: list[str] = []
    for part in parts:
        if endpoint_name(part) or extract_unit(part) or IDENTITY_HEADER_RE.fullmatch(part):
            continue
        if STATISTIC_HEADER_RE.fullmatch(part):
            continue
        candidates.append(part)
    if candidates:
        return candidates[-1]
    if leaf and not endpoint_name(leaf) and not STATISTIC_HEADER_RE.fullmatch(leaf):
        return leaf
    return ""


def looks_like_biological_target(value: str) -> bool:
    text = clean_text(value)
    return bool(re.search(
        r"\b(?:MRSA|MSSA|VRE)\b|(?:^|\s)[A-Z]\.\s?[a-z]{3,}|"
        r"Staphylococcus|Streptococcus|Escherichia|Candida|Klebsiella|Pseudomonas|"
        r"Bacillus|Enterococcus|Salmonella|Aspergillus|MCF\s*-?7|HT\s*-?29|SW\s*-?480|MRC\s*-?5",
        text,
        re.I,
    ))


def subject_from_column_header(path: str, leaf: str) -> tuple[str, str]:
    parts = [clean_text(value) for value in path.split("|") if clean_text(value)]
    kept: list[str] = []
    for part in parts:
        if endpoint_name(part) or STATISTIC_HEADER_RE.fullmatch(part):
            continue
        stripped = clean_text(UNIT_RE.sub("", part.replace("μ", "µ"))).strip(" ()[],-")
        if stripped:
            kept.append(stripped)
    if not kept and leaf:
        kept = [leaf]
    subject = " | ".join(kept[-2:]) if kept else ""
    context = " | ".join(kept[:-1]) if len(kept) > 1 else ""
    return subject, context


def assay_context(endpoint: str, caption: str, table_text: str) -> str:
    text = " ".join((caption, table_text[:4000]))
    if NON_EXPERIMENTAL_ACTIVITY_RE.search(text):
        return "computational_or_statistical"
    if endpoint in {"antibacterial_mic", "antibacterial_mbc", "inhibition_zone", "antimicrobial_activity"}:
        return "microbial_assay"
    if endpoint == "cytotoxicity" or re.search(r"cell\s+line|fibroblast|MTT", text, re.I):
        return "cell_based_assay"
    if re.search(r"\brats?\b|\bmice\b|\bmouse\b|in\s+vivo|animal", text, re.I):
        return "in_vivo_assay"
    return "in_vitro_assay"


def base_evidence(
    meta: dict[str, str], table_id: str, row_index: int, caption: str, *, column_index: int = -1,
    source_cell: str = "", source_header: str = "", source_row: str = "", table_text: str = "",
) -> dict[str, str]:
    return {
        "paper_id": stable_id("paper", meta["doi"] or meta["pmcid"]),
        "doi": meta["doi"],
        "pmcid": meta["pmcid"],
        "paper_title": meta["title"],
        "journal": meta["journal"],
        "year": meta["year"],
        "table_id": table_id,
        "table_row_index": str(row_index),
        "table_column_index": str(column_index + 1) if column_index >= 0 else "",
        "source_location": f"{table_id}:row_{row_index}:column_{column_index + 1}" if column_index >= 0 else f"{table_id}:row_{row_index}",
        "table_caption": caption[:2000],
        "source_cell_raw": clean_text(source_cell),
        "source_header_path": clean_text(source_header),
        "source_row_raw": clean_text(source_row)[:4000],
        "source_table_sha256": hashlib.sha256(table_text.encode("utf-8")).hexdigest() if table_text else "",
        "source_replay_status": "pass_exact_cell_and_header" if source_cell and source_header else "pending",
        "extraction_method": "deterministic_structured_table",
        "extraction_model": "",
        "review_status": "source_replay_passed" if source_cell and source_header else "source_replay_pending",
        "distribution_scope": "public_source_record_license_bound",
        "commercial_use_allowed": meta["commercial_use_allowed"],
        "split_group": meta["doi"] or meta["pmcid"],
        "feature_vector_version": "activity-content-v2",
    }


def activity_record(
    meta: dict[str, str], table_id: str, row_index: int, caption: str, identifier_header: str,
    identifier: str, endpoint_raw: str, raw_value: str, assay_target: str = "", *,
    subject_context: str = "", column_index: int = -1, source_row: str = "", table_text: str = "",
    positive_controls: tuple[str, ...] = (), scope_hints: dict[str, str] | None = None,
    source_cell_raw: str = "",
) -> dict[str, str] | None:
    endpoint = endpoint_name(endpoint_raw) or endpoint_name(caption)
    value, relation, error = parse_value(raw_value)
    if not endpoint or not value:
        return None
    activity_object = classify_activity_object(
        identifier_header, identifier, " ".join((caption, meta.get("title", ""))), scope_hints
    )
    sample_id = stable_id("sample", meta["doi"], identifier) if identifier else ""
    fraction_id = stable_id("fraction", meta["doi"], identifier) if activity_object == "fraction" else ""
    compound_id = stable_id("compound", identifier) if activity_object == "compound" else ""
    assay_id = stable_id(
        "assay", meta["doi"], table_id, str(row_index), str(column_index), endpoint_raw, identifier, assay_target
    )
    context = assay_context(endpoint, caption, table_text)
    is_reference_control = bool(CONTROL_RE.search(identifier))
    unit = activity_unit(endpoint_raw, caption, table_text)
    row = base_evidence(
        meta, table_id, row_index, caption, column_index=column_index, source_cell=source_cell_raw or raw_value,
        source_header=endpoint_raw, source_row=source_row, table_text=table_text,
    )
    if source_cell_raw and clean_text(source_cell_raw) != clean_text(raw_value):
        row["source_replay_status"] = "pass_pair_component"
        row["review_status"] = "source_replay_passed"
    row.update({
        "assay_id": assay_id,
        "sample_id": sample_id,
        "fraction_id": fraction_id,
        "compound_id": compound_id,
        "feature_id": "",
        "spectrum_id": "",
        "activity_object": activity_object,
        "activity_subject": identifier,
        "activity_subject_context": subject_context,
        "is_reference_control": str(is_reference_control).lower(),
        "assay_context": context,
        "endpoint": endpoint,
        "endpoint_raw": endpoint_raw,
        "activity_value_raw": clean_text(raw_value),
        "activity_value": value,
        "activity_relation": relation,
        "activity_unit_raw": unit,
        "activity_unit_normalized": "",
        "unit_conversion_formula": "",
        "unit_conversion_status": "pending_method_context",
        "error_value": error,
        "replicate_count": extract_replicate_count(caption, table_text),
        "sample_concentration": extract_concentration(caption, table_text),
        "reaction_time": extract_reaction_time(caption, table_text),
        "assay_target": assay_target,
        "positive_control": " | ".join(value for value in positive_controls if value != identifier),
        "linkage_level": "direct_compound_assay" if activity_object == "compound" else (
            "fraction_level_assay" if activity_object == "fraction" else (
                "extract_level_assay" if activity_object == "extract" else (
                    "material_level_assay" if activity_object == "material" else (
                        "combination_level_assay" if activity_object == "combination" else "unresolved_activity_object"
                    )
                )
            )
        ),
        "model_eligible": "false",
        "model_block_reason": (
            "non_experimental_or_statistical_table" if context == "computational_or_statistical" else
            "reference_control_not_training_target" if is_reference_control else
            "missing_activity_unit" if not unit else
            "unresolved_activity_object" if activity_object == "unknown" else
            "method_and_sample_normalization_pending"
        ),
        "label_raw": value,
        "label_normalized": "",
    })
    return row


def extract_activity_rows(
    meta: dict[str, str], table_id: str, caption: str, grid: list[list[str]], table_text: str = "",
    scope_hints: dict[str, str] | None = None,
    _allow_secondary: bool = True,
    _row_offset: int = 0,
) -> list[dict[str, str]]:
    if NON_EXPERIMENTAL_ACTIVITY_RE.search(" ".join((caption, table_text[:4000]))):
        return []
    data_start = data_start_index(grid, caption)
    if data_start is None:
        return []
    headers, leaves = header_paths(grid, data_start)
    identities = identifier_indexes(headers, leaves, grid, data_start)
    caption_endpoint = endpoint_name(caption)
    identifier_header = " | ".join(headers[index] for index in identities if index < len(headers))
    row_endpoint_count = sum(bool(endpoint_name(row_identity(row, identities)[0])) for row in grid[data_start:])
    row_endpoint_present = row_endpoint_count > 0
    sample_axis_headers = sum(bool(
        MATERIAL_RE.search(headers[column]) or EXTRACT_RE.search(headers[column])
        or FRACTION_RE.search(headers[column]) or CONTROL_RE.search(headers[column])
    ) for column in range(len(headers)) if column not in identities)
    transposed_assay = row_endpoint_present and (
        bool(re.search(r"\b(?:assay|activity|endpoint|test)\b", identifier_header, re.I))
        or sample_axis_headers >= max(1, (len(headers) - len(identities)) // 2)
        or (not clean_text(identifier_header) and row_endpoint_count >= 2)
        or (row_endpoint_count >= 2 and not any(endpoint_name(header) for header in headers))
    )
    if transposed_assay:
        subject_columns = [
            column for column in range(len(headers))
            if column not in identities and not STATISTIC_HEADER_RE.fullmatch(leaves[column] or "")
        ]
        column_subjects = [subject_from_column_header(headers[column], leaves[column])[0] for column in subject_columns]
        controls = tuple(dict.fromkeys(subject for subject in column_subjects if subject and CONTROL_RE.search(subject)))
        output: list[dict[str, str]] = []
        for physical_index, row in enumerate(grid[data_start:], start=data_start + 1 + _row_offset):
            raw_endpoint, endpoint_context = row_identity(row, identities)
            if not endpoint_name(raw_endpoint):
                continue
            for column in subject_columns:
                if column >= len(row):
                    continue
                subject, subject_context = subject_from_column_header(headers[column], leaves[column])
                if not subject:
                    continue
                combined_header = " | ".join(value for value in (raw_endpoint, headers[column]) if value)
                for variant_header, variant_value in activity_cell_variants(combined_header, row[column]):
                    record = activity_record(
                        meta, table_id, physical_index, caption, headers[column], subject, variant_header,
                        variant_value, subject_context=subject_context or endpoint_context, column_index=column,
                        source_row=" | ".join(row), table_text=table_text, positive_controls=controls,
                        scope_hints=scope_hints, source_cell_raw=row[column],
                    )
                    if record:
                        output.append(record)
        return output

    measurement_columns = [
        column for column in range(len(headers))
        if column not in identities and not STATISTIC_HEADER_RE.fullmatch(leaves[column] or "")
    ]
    row_labels = [row_identity(row, identities)[0] for row in grid[data_start:] if row_identity(row, identities)[0]]
    biological_target_rows = bool(row_labels) and sum(looks_like_biological_target(value) for value in row_labels) >= max(1, len(row_labels) // 2)
    sample_header_columns = sum(bool(
        EXTRACT_RE.search(headers[column]) or FRACTION_RE.search(headers[column]) or CONTROL_RE.search(headers[column])
    ) for column in measurement_columns)
    if caption_endpoint and biological_target_rows and sample_header_columns >= max(1, len(measurement_columns) // 2):
        output: list[dict[str, str]] = []
        column_subjects = [subject_from_column_header(headers[column], leaves[column])[0] for column in measurement_columns]
        controls = tuple(dict.fromkeys(subject for subject in column_subjects if subject and CONTROL_RE.search(subject)))
        for physical_index, row in enumerate(grid[data_start:], start=data_start + 1 + _row_offset):
            target, _target_context = row_identity(row, identities)
            if not looks_like_biological_target(target):
                continue
            for column in measurement_columns:
                if column >= len(row):
                    continue
                subject, subject_context = subject_from_column_header(headers[column], leaves[column])
                if not subject:
                    continue
                for variant_header, variant_value in activity_cell_variants(headers[column] or caption, row[column]):
                    record = activity_record(
                        meta, table_id, physical_index, caption, headers[column], subject,
                        variant_header, variant_value, assay_target=target,
                        subject_context=subject_context, column_index=column, source_row=" | ".join(row),
                        table_text=table_text, positive_controls=controls, scope_hints=scope_hints,
                        source_cell_raw=row[column],
                    )
                    if record:
                        output.append(record)
        return output

    empty_identity_rows = [
        row for row in grid[data_start:]
        if not row_identity(row, identities)[0] and any(is_measurement_cell(cell) for cell in row)
    ]
    column_subject_assay = bool(empty_identity_rows) and any(CONTROL_RE.search(leaves[column]) for column in measurement_columns)
    if column_subject_assay:
        controls = tuple(dict.fromkeys(leaves[column] for column in measurement_columns if CONTROL_RE.search(leaves[column])))
        output: list[dict[str, str]] = []
        for physical_index, row in enumerate(grid[data_start:], start=data_start + 1 + _row_offset):
            if row_identity(row, identities)[0]:
                continue
            for column in measurement_columns:
                if column >= len(row) or not leaves[column]:
                    continue
                for variant_header, variant_value in activity_cell_variants(headers[column] or caption, row[column]):
                    record = activity_record(
                        meta, table_id, physical_index, caption, headers[column], leaves[column],
                        variant_header, variant_value, column_index=column,
                        source_row=" | ".join(row), table_text=table_text, positive_controls=controls,
                        scope_hints=scope_hints, source_cell_raw=row[column],
                    )
                    if record:
                        output.append(record)
        return output
    explicit_endpoint_columns: list[tuple[int, str, str]] = []
    for column, header in enumerate(headers):
        if column in identities or STATISTIC_HEADER_RE.fullmatch(leaves[column] or ""):
            continue
        endpoint = endpoint_name(header)
        if endpoint:
            explicit_endpoint_columns.append((column, endpoint, header))
    endpoint_columns = explicit_endpoint_columns
    if not endpoint_columns and caption_endpoint:
        for column, header in enumerate(headers):
            if column in identities or STATISTIC_HEADER_RE.fullmatch(leaves[column] or ""):
                continue
            if content_metric(header):
                continue
            endpoint_columns.append((column, caption_endpoint, caption))
    subjects = [row_identity(row, identities)[0] for row in grid[data_start:]]
    controls = tuple(dict.fromkeys(subject for subject in subjects if subject and CONTROL_RE.search(subject)))
    output: list[dict[str, str]] = []
    fraction_axis = bool(re.search(r"\bfour\s+fractions?\b|\bfraction\s+types?\b", caption, re.I))
    for physical_index, row in enumerate(grid[data_start:], start=data_start + 1 + _row_offset):
        identifier, subject_context = row_identity(row, identities)
        if not identifier:
            continue
        for column, _endpoint, endpoint_raw in endpoint_columns:
            if column >= len(row):
                continue
            target = assay_target_from_header(headers[column], leaves[column])
            record_identifier = identifier
            record_header = identifier_header
            if fraction_axis and target and not looks_like_biological_target(target):
                record_identifier = f"{identifier} | {target}"
                record_header = "Fraction sample"
                subject_context = identifier
                target = ""
            for variant_header, variant_value in activity_cell_variants(endpoint_raw, row[column]):
                record = activity_record(
                    meta, table_id, physical_index, caption, record_header, record_identifier, variant_header, variant_value,
                    assay_target=target,
                    subject_context=subject_context, column_index=column, source_row=" | ".join(row),
                    table_text=table_text, positive_controls=controls, scope_hints=scope_hints,
                    source_cell_raw=row[column],
                )
                if record:
                    output.append(record)
    if _allow_secondary:
        for candidate in range(data_start + 1, len(grid) - 2):
            row_text = " | ".join(grid[candidate])
            if not endpoint_name(row_text) or any(is_measurement_cell(cell) for cell in grid[candidate]):
                continue
            secondary = extract_activity_rows(
                meta, table_id, caption, grid[candidate:], table_text, scope_hints,
                _allow_secondary=False, _row_offset=_row_offset + candidate,
            )
            if secondary:
                existing_ids = {row["assay_id"] for row in output}
                output.extend(row for row in secondary if row["assay_id"] not in existing_ids)
                break
    return output


def content_record(
    meta: dict[str, str], table_id: str, row_index: int, caption: str, identifier_header: str,
    analyte: str, sample_label: str, metric_raw: str, raw_value: str, *, sample_context: str = "",
    column_index: int = -1, source_row: str = "", table_text: str = "",
) -> dict[str, str] | None:
    metric = content_metric(" ".join((metric_raw, caption)))
    value, relation, error = parse_value(raw_value)
    unit = extract_unit(metric_raw, raw_value, caption)
    if not metric or not value or not unit:
        return None
    aggregate = metric != "compound_content" or bool(re.search(
        r"total phenolic|total flavonoid|total anthocyanin|sum of compounds|total compounds|extraction yield",
        " ".join((analyte, metric_raw)),
        re.I,
    ))
    content_id = stable_id("content", meta["doi"], table_id, str(row_index), analyte, sample_label, metric_raw)
    row = base_evidence(
        meta, table_id, row_index, caption, column_index=column_index, source_cell=raw_value,
        source_header=metric_raw, source_row=source_row, table_text=table_text,
    )
    row.update({
        "content_id": content_id,
        "sample_id": stable_id("sample", meta["doi"], sample_label or analyte),
        "fraction_id": stable_id("fraction", meta["doi"], sample_label) if "fraction" in sample_label.lower() else "",
        "compound_id": "" if aggregate else stable_id("compound", analyte),
        "feature_id": "",
        "spectrum_id": "",
        "analyte_name": analyte,
        "sample_label": sample_label,
        "sample_context": sample_context,
        "content_metric": "aggregate_content" if aggregate else "compound_content",
        "content_metric_raw": metric_raw,
        "content_value_raw": clean_text(raw_value),
        "content_value": value,
        "content_relation": relation,
        "content_unit_raw": unit,
        "content_unit_normalized": "",
        "content_basis": "dry_weight" if re.search(r"\bDW\b|dry\s+weight", unit, re.I) else (
            "fresh_weight" if re.search(r"\bFW\b|fresh\s+weight", unit, re.I) else "unspecified"
        ),
        "unit_conversion_formula": "",
        "unit_conversion_status": "pending_basis_context",
        "error_value": error,
        "replicate_count": extract_replicate_count(caption, table_text),
        "quantification_method": next((name for name in ("HPLC-DAD", "LC-MS/MS", "UHPLC-MS", "HPLC", "LC-MS") if name.lower() in " ".join((caption, table_text)).lower()), ""),
        "standard_or_calibration": next((name for name in ("GAE", "QE", "CE", "TE", "RE") if re.search(rf"\b{name}\b", unit, re.I)), ""),
        "model_eligible": "false",
        "model_block_reason": "unit_basis_and_method_normalization_pending",
        "label_raw": value,
        "label_normalized": "",
    })
    return row


def extract_content_rows(
    meta: dict[str, str], table_id: str, caption: str, grid: list[list[str]], table_text: str = "",
) -> list[dict[str, str]]:
    if NON_EXPERIMENTAL_ACTIVITY_RE.search(" ".join((caption, table_text[:4000]))):
        return []
    data_start = data_start_index(grid, caption)
    if data_start is None:
        return []
    headers, leaves = header_paths(grid, data_start)
    identities = identifier_indexes(headers, leaves, grid, data_start)
    transposed_metric_rows = [
        (physical_index, row, row_identity(row, identities)[0])
        for physical_index, row in enumerate(grid[data_start:], start=data_start + 1)
        if content_metric(row_identity(row, identities)[0]) and extract_unit(row_identity(row, identities)[0])
    ]
    if transposed_metric_rows:
        output: list[dict[str, str]] = []
        for physical_index, row, metric_raw in transposed_metric_rows:
            for column, header in enumerate(headers):
                if column in identities or column >= len(row) or STATISTIC_HEADER_RE.fullmatch(leaves[column] or ""):
                    continue
                sample_label, sample_context = subject_from_column_header(header, leaves[column])
                if not sample_label:
                    continue
                record = content_record(
                    meta, table_id, physical_index, caption, header, "", sample_label, metric_raw, row[column],
                    sample_context=sample_context, column_index=column, source_row=" | ".join(row),
                    table_text=table_text,
                )
                if record:
                    output.append(record)
        if output:
            return output
    explicit_content_caption = bool(re.search(
        r"quantification|quantitative determination|determination\s+of\s+(?:\d+\s+)?(?:individual\s+)?(?:phenolic\s+)?compounds?|"
        r"compound content|phenolic content|flavonoid content|"
        r"anthocyanin content|concentration of (?:phenolic|flavonoid|anthocyanin)",
        caption,
        re.I,
    ))
    activity_context = bool(ACTIVITY_TITLE_RE.search(" ".join((caption, " | ".join(headers))))) and not bool(content_metric(caption))
    content_columns: list[int] = []
    for index, header in enumerate(headers):
        if index in identities or STATISTIC_HEADER_RE.fullmatch(leaves[index] or ""):
            continue
        if endpoint_name(header):
            continue
        explicit_header_metric = content_metric(header)
        unit = extract_unit(header)
        shared_unit = extract_unit(caption) if explicit_content_caption else ""
        if (explicit_header_metric and (unit or shared_unit)) or (explicit_content_caption and shared_unit and not activity_context):
            content_columns.append(index)
    output: list[dict[str, str]] = []
    identifier_header = " | ".join(headers[index] for index in identities if index < len(headers))
    aggregate_table = bool(re.search(r"total phenolic|total flavonoid|total anthocyanin|\bTPC\b|\bTFC\b|\bTAC\b|\bTCT\b", " ".join((caption, *headers)), re.I))
    row_labels = [row_identity(row, identities)[0] for row in grid[data_start:]]
    sample_code_rows = sum(bool(re.fullmatch(r"(?:sample|batch|S)\s*[-_]?\s*\d+", label, re.I)) for label in row_labels)
    sample_by_compound_matrix = bool(
        not aggregate_table
        and explicit_content_caption
        and extract_unit(caption)
        and len(content_columns) >= 2
        and row_labels
        and sample_code_rows >= max(1, len(row_labels) * 3 // 4)
        and all((leaves[column] or headers[column]) for column in content_columns)
    )
    for physical_index, row in enumerate(grid[data_start:], start=data_start + 1):
        row_label, row_context = row_identity(row, identities)
        if not row_label:
            continue
        for column in content_columns:
            if column >= len(row):
                continue
            metric_raw = headers[column] or caption
            if sample_by_compound_matrix:
                analyte = leaves[column] or headers[column]
                sample_label = row_label
            else:
                analyte = "" if aggregate_table else row_label
                sample_label = row_label if aggregate_table else (row_context or leaves[column])
            record = content_record(
                meta, table_id, physical_index, caption, identifier_header, analyte, sample_label, metric_raw, row[column],
                sample_context=row_context, column_index=column, source_row=" | ".join(row), table_text=table_text,
            )
            if record:
                output.append(record)
    return output


def article_tables(root: ET.Element) -> list[tuple[str, str, str, list[list[str]]]]:
    output: list[tuple[str, str, str, list[list[str]]]] = []
    for index, wrapper in enumerate((node for node in root.iter() if local_name(node.tag) == "table-wrap"), start=1):
        context = table_context(wrapper, index)
        if context:
            output.append(context)
    return output


def source_replay_rows(
    activity_rows: list[dict[str, str]], content_rows: list[dict[str, str]],
) -> list[dict[str, str]]:
    output: list[dict[str, str]] = []
    for evidence_type, rows, id_field, value_field in (
        ("activity", activity_rows, "assay_id", "activity_value_raw"),
        ("content", content_rows, "content_id", "content_value_raw"),
    ):
        for row in rows:
            evidence_value = clean_text(row.get(value_field, ""))
            source_cell = clean_text(row.get("source_cell_raw", ""))
            value_match = evidence_value == source_cell or evidence_value in [clean_text(part) for part in source_cell.split("/")]
            source_complete = bool(
                row.get("doi") and row.get("table_id") and row.get("table_row_index")
                and row.get("table_column_index") and row.get("source_header_path")
                and row.get("source_table_sha256")
            )
            passed = value_match and source_complete
            output.append({
                "evidence_type": evidence_type,
                "evidence_id": row.get(id_field, ""),
                "doi": row.get("doi", ""),
                "table_id": row.get("table_id", ""),
                "table_row_index": row.get("table_row_index", ""),
                "table_column_index": row.get("table_column_index", ""),
                "value_exact_match": str(value_match).lower(),
                "source_coordinates_complete": str(source_complete).lower(),
                "replay_status": "pass" if passed else "blocked",
                "block_reason": "" if passed else "source_cell_or_coordinate_mismatch",
            })
    return output


def review_row(meta: dict[str, str], table_id: str, caption: str, grid: list[list[str]], reason: str) -> dict[str, str]:
    table_text = "\n".join(" | ".join(row) for row in grid[:80])[:12000]
    deterministic_exclusion = reason == "excluded_non_experimental_or_statistical_activity_table"
    complex_table = len(grid) > 80 or max((len(row) for row in grid), default=0) > 20
    task_type = "" if deterministic_exclusion else ("complex_table_review" if complex_table else "bulk_field_extraction")
    primary_model = "" if deterministic_exclusion else ("gpt-5.6-terra" if complex_table else "gpt-5.4-mini")
    fallback_model = "" if deterministic_exclusion else ("gpt-5.6-sol" if complex_table else "gpt-5.6-terra")
    return {
        "paper_id": stable_id("paper", meta["doi"] or meta["pmcid"]),
        "doi": meta["doi"],
        "pmcid": meta["pmcid"],
        "table_id": table_id,
        "source_location": table_id,
        "reason": reason,
        "table_caption": caption[:2000],
        "table_text": table_text,
        "task_type": task_type,
        "primary_model": primary_model,
        "fallback_model": fallback_model,
        "recommended_model": primary_model,
        "escalation_model": fallback_model,
        "automatic_fallback": str(bool(task_type == "bulk_field_extraction")).lower(),
        "ai_may_admit_evidence": "false",
        "review_status": "closed_deterministic_exclusion" if deterministic_exclusion else "pending_ai_or_human_review",
    }


def evidence_links(activity_rows: list[dict[str, str]], content_rows: list[dict[str, str]]) -> list[dict[str, str]]:
    output: list[dict[str, str]] = []
    for row in activity_rows:
        output.append({
            "paper_id": row["paper_id"],
            "sample_id": row["sample_id"],
            "fraction_id": row["fraction_id"],
            "compound_id": row["compound_id"],
            "feature_id": row["feature_id"],
            "spectrum_id": row["spectrum_id"],
            "assay_id": row["assay_id"],
            "content_id": "",
            "link_type": row["linkage_level"],
            "causal_claim_allowed": "true" if row["linkage_level"] == "direct_compound_assay" else "false",
            "model_eligible": row["model_eligible"],
        })
    for row in content_rows:
        output.append({
            "paper_id": row["paper_id"],
            "sample_id": row["sample_id"],
            "fraction_id": row["fraction_id"],
            "compound_id": row["compound_id"],
            "feature_id": row["feature_id"],
            "spectrum_id": row["spectrum_id"],
            "assay_id": "",
            "content_id": row["content_id"],
            "link_type": row["content_metric"],
            "causal_claim_allowed": "false",
            "model_eligible": row["model_eligible"],
        })
    return output


def select_articles(rows: list[dict[str, str]], limit: int, selection: str) -> list[dict[str, str]]:
    valid = [row for row in rows if row.get("fulltext_url") and row.get("pmcid")]
    if selection == "activity_enriched":
        valid.sort(key=lambda row: (not bool(ACTIVITY_TITLE_RE.search(row.get("title", ""))), row.get("doi", "")))
    return valid[:limit]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--article-audit", required=True, type=Path)
    parser.add_argument("--xml-cache", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-articles", type=int, default=100)
    parser.add_argument("--selection", choices=("activity_enriched", "first"), default="activity_enriched")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--sleep-sec", type=float, default=0.02)
    args = parser.parse_args()

    selected = select_articles(read_csv(args.article_audit), max(1, args.max_articles), args.selection)
    completeness: list[dict[str, str]] = []
    activities: list[dict[str, str]] = []
    contents: list[dict[str, str]] = []
    reviews: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    for index, source in enumerate(selected, start=1):
        pmcid = source.get("pmcid", "")
        try:
            payload = fetch_xml(source.get("fulltext_url", ""), args.xml_cache / f"{pmcid}.xml", args.timeout)
            root = ET.fromstring(payload)
            meta = article_metadata(root, source)
            article_text = node_text(root)
            scope_hints = abbreviation_scope_hints(article_text)
            completeness.append(completeness_row(root, meta, hashlib.sha256(payload).hexdigest()))
            for table_id, caption, table_text, grid in article_tables(root):
                context_text = " ".join((caption, table_text[:5000]))
                has_activity_signal = bool(ACTIVITY_TITLE_RE.search(context_text))
                has_content_signal = bool(has_content_table_signal(context_text) or re.search(
                    r"total phenolic|total flavonoid|total anthocyanin|total condensed tannin|quantification|quantitative determination|"
                    r"compound content|concentration of (?:phenolic|flavonoid|anthocyanin)|(?:mg|µg|ug)\s*/\s*g",
                    context_text,
                    re.I,
                ))
                activity_rows = extract_activity_rows(
                    meta, table_id, caption, grid, table_text, scope_hints
                ) if has_activity_signal else []
                content_rows = extract_content_rows(meta, table_id, caption, grid, table_text) if has_content_signal else []
                activities.extend(activity_rows)
                contents.extend(content_rows)
                if has_activity_signal and not activity_rows:
                    reason = (
                        "excluded_non_experimental_or_statistical_activity_table"
                        if NON_EXPERIMENTAL_ACTIVITY_RE.search(context_text)
                        else "activity_signal_without_admitted_structured_row"
                    )
                    reviews.append(review_row(meta, table_id, caption, grid, reason))
                if has_content_signal and not content_rows:
                    reviews.append(review_row(meta, table_id, caption, grid, "content_signal_without_admitted_structured_row"))
        except Exception as exc:  # noqa: BLE001 - every paper must receive a bounded state.
            failures.append({
                "pmcid": pmcid,
                "doi": source.get("doi", ""),
                "status": "blocked_fulltext_processing",
                "reason": f"{type(exc).__name__}:{exc}"[:1000],
            })
        if index < len(selected) and args.sleep_sec > 0:
            time.sleep(args.sleep_sec)

    links = evidence_links(activities, contents)
    replay = source_replay_rows(activities, contents)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "article_completeness.csv", completeness)
    write_csv(args.out_dir / "activity_evidence.csv", activities)
    write_csv(args.out_dir / "compound_content_evidence.csv", contents)
    write_csv(args.out_dir / "evidence_links.csv", links)
    write_csv(args.out_dir / "source_replay_audit.csv", replay)
    write_csv(args.out_dir / "ai_review_queue.csv", reviews)
    write_csv(args.out_dir / "article_failures.csv", failures)
    summary = {
        "schema_version": 2,
        "status": "complete_activity_content_extraction_experiment",
        "selection": args.selection,
        "requested_articles": len(selected),
        "processed_articles": len(completeness),
        "blocked_articles": len(failures),
        "activity_signal_articles": sum(row.get("activity_signal_present") == "true" for row in completeness),
        "content_signal_articles": sum(row.get("content_signal_present") == "true" for row in completeness),
        "activity_rows": len(activities),
        "content_rows": len(contents),
        "direct_compound_assays": sum(row.get("linkage_level") == "direct_compound_assay" for row in activities),
        "fraction_level_assays": sum(row.get("linkage_level") == "fraction_level_assay" for row in activities),
        "extract_level_assays": sum(row.get("linkage_level") == "extract_level_assay" for row in activities),
        "material_level_assays": sum(row.get("linkage_level") == "material_level_assay" for row in activities),
        "reference_control_assays": sum(row.get("is_reference_control") == "true" for row in activities),
        "unknown_scope_assays": sum(row.get("activity_object") == "unknown" for row in activities),
        "activity_rows_with_explicit_unit": sum(bool(row.get("activity_unit_raw")) for row in activities),
        "activity_rows_with_assay_target": sum(bool(row.get("assay_target")) for row in activities),
        "activity_rows_with_replicate_count": sum(bool(row.get("replicate_count")) for row in activities),
        "content_rows_with_replicate_count": sum(bool(row.get("replicate_count")) for row in contents),
        "source_replay_pass_rows": sum(row.get("replay_status") == "pass" for row in replay),
        "source_replay_blocked_rows": sum(row.get("replay_status") != "pass" for row in replay),
        "ai_review_queue_rows": len(reviews),
        "completeness_status_counts": dict(Counter(row.get("completeness_status", "") for row in completeness)),
        "endpoint_counts": dict(Counter(row.get("endpoint", "") for row in activities).most_common()),
        "content_metric_counts": dict(Counter(row.get("content_metric", "") for row in contents).most_common()),
        "model_ready_activity_rows": sum(row.get("model_eligible") == "true" for row in activities),
        "model_ready_content_rows": sum(row.get("model_eligible") == "true" for row in contents),
        "hard_statement": (
            "Extract-, fraction-, and material-level activity is not assigned to individual compounds. Source replay "
            "proves table-cell provenance, not semantic accuracy. Model-ready status remains false until a manually "
            "verified holdout confirms object, target, unit, and method mapping and paper-level leakage controls are frozen."
        ),
    }
    (args.out_dir / "activity_content_extraction_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
