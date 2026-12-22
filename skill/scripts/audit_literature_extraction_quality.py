from __future__ import annotations

"""Audit literature-MS records without confusing gate validity with accuracy.

The audit has four deliberately separate layers:

1. deterministic row validity;
2. value agreement with the cited source table row;
3. reproducibility against the current deterministic XML extractor;
4. exact precision/recall against an optional independent gold-standard CSV.
"""

import argparse
import csv
import hashlib
import json
import math
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from harvest_open_literature_ms_evidence import (
    article_metadata,
    clean_text,
    evidence_key,
    extract_table_rows,
    local_name,
    normalize_doi,
    parse_numbers,
    parse_product_ions,
    table_grid,
    valid_doi,
)


DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.I)
FOOTNOTE_SUFFIX_RE = re.compile(r"(?:\s+|[,;])(?:[a-z](?:\s*[,;]\s*[a-z])*)$", re.I)
LEADING_ROW_LABEL_RE = re.compile(r"^\s*\d+[a-z]?\s*[.)-]\s*", re.I)
QUALITY_FIELDS = [
    "source_id",
    "doi",
    "pmcid",
    "table_id",
    "table_row_index",
    "compound_name",
    "precursor_mz",
    "diagnostic_ms2",
    "automatic_gate_status",
    "automatic_gate_failures",
    "formula_consistency_status",
    "source_replay_status",
    "source_xml_sha256_match",
    "source_doi_match",
    "source_table_found",
    "source_row_found",
    "source_name_match",
    "source_precursor_match",
    "source_ms2_all_match",
    "source_four_field_match",
    "source_row_text",
]


def read_csv(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return [{str(key): str(value or "") for key, value in row.items()} for row in csv.DictReader(handle)]


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def normalized_name(value: str) -> str:
    text = clean_text(value).lower()
    text = LEADING_ROW_LABEL_RE.sub("", text)
    text = FOOTNOTE_SUFFIX_RE.sub("", text)
    return re.sub(r"[^a-z0-9]+", "", text)


def numeric_precursor(row: dict[str, str]) -> float | None:
    values = parse_numbers(row.get("precursor_mz", ""))
    return values[0] if values else None


def numeric_fragments(row: dict[str, str]) -> list[float]:
    return parse_product_ions(row.get("diagnostic_ms2", "") or row.get("fragments", ""))


def raw_numeric_values(value: str) -> list[float]:
    """Keep close theoretical/observed values distinct during source replay."""
    output: list[float] = []
    for token in re.findall(r"(?<![A-Za-z])\d{2,4}(?:\.\d+)?", str(value or "")):
        try:
            parsed = float(token)
        except ValueError:
            continue
        if math.isfinite(parsed) and 20.0 < parsed < 2500.0:
            output.append(parsed)
    return output


def automatic_row_audit(row: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    failures: list[str] = []
    doi = normalize_doi(row.get("doi", "") or row.get("source_doi", ""))
    name = clean_text(row.get("compound_name", "") or row.get("conservative_name", ""))
    precursor = numeric_precursor(row)
    fragments = numeric_fragments(row)
    lower_fragments = [value for value in fragments if precursor is not None and value < precursor - 0.5]
    if not valid_doi(doi) or not DOI_RE.match(doi):
        failures.append("invalid_or_missing_doi")
    if not normalized_name(name):
        failures.append("invalid_or_missing_compound_name")
    if precursor is None or not math.isfinite(precursor) or precursor <= 0:
        failures.append("invalid_or_missing_precursor")
    if not lower_fragments:
        failures.append("missing_lower_mass_ms2_product_ion")
    if not clean_text(row.get("table_id", "")):
        failures.append("missing_table_id")
    if not clean_text(row.get("table_row_index", "")):
        failures.append("missing_table_row_index")
    if row.get("source_type", "") == "open_full_text_table":
        if not clean_text(row.get("pmcid", "")):
            failures.append("missing_pmcid")
        if not clean_text(row.get("fulltext_url", "")):
            failures.append("missing_fulltext_url")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", clean_text(row.get("xml_sha256", ""))):
            failures.append("missing_or_invalid_xml_sha256")
    formula_status = clean_text(row.get("formula_precursor_validation", "")) or "not_available"
    if formula_status.startswith("fail"):
        failures.append("formula_precursor_conflict")
    audited = {field: row.get(field, "") for field in QUALITY_FIELDS}
    audited.update(
        {
            "doi": doi,
            "compound_name": name,
            "automatic_gate_status": "pass" if not failures else "fail",
            "automatic_gate_failures": ";".join(failures),
            "formula_consistency_status": formula_status,
            "source_replay_status": "not_run",
            "source_xml_sha256_match": "not_run",
            "source_doi_match": "not_run",
            "source_table_found": "not_run",
            "source_row_found": "not_run",
            "source_name_match": "not_run",
            "source_precursor_match": "not_run",
            "source_ms2_all_match": "not_run",
            "source_four_field_match": "not_run",
            "source_row_text": "",
        }
    )
    return audited, failures


def fetch_xml(
    url: str,
    cache_path: Path,
    *,
    timeout_sec: int,
    retries: int = 2,
) -> tuple[bytes, str]:
    if cache_path.is_file():
        payload = cache_path.read_bytes()
        try:
            ET.fromstring(payload)
        except ET.ParseError:
            cache_path.unlink(missing_ok=True)
        else:
            return payload, "cache"
    request = urllib.request.Request(url, headers={"User-Agent": "PlantMS-Studio/0.15 literature-quality-audit"})
    last_error = ""
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout_sec) as response:
                payload = response.read()
            ET.fromstring(payload)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(payload)
            return payload, "network"
        except (OSError, urllib.error.URLError, ET.ParseError) as exc:
            last_error = f"{type(exc).__name__}:{exc}"
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"source_xml_fetch_failed:{last_error}")


def table_grids(root: ET.Element) -> dict[str, list[list[str]]]:
    output: dict[str, list[list[str]]] = {}
    table_number = 0
    for table_wrap in root.iter():
        if local_name(table_wrap.tag) != "table-wrap":
            continue
        table_number += 1
        table = next((node for node in table_wrap.iter() if local_name(node.tag) == "table"), None)
        if table is None:
            continue
        label = next(
            (clean_text(" ".join(node.itertext())) for node in table_wrap if local_name(node.tag) == "label"),
            "",
        )
        table_id = table_wrap.attrib.get("id", "") or label or f"table_{table_number}"
        output[table_id] = table_grid(table)
    return output


def row_indexes(value: str) -> list[int]:
    return [int(part) for part in re.findall(r"\d+", value)]


def source_row_text(grid: list[list[str]], indexes: Iterable[int]) -> str:
    rows: list[str] = []
    for row_index in indexes:
        if 1 <= row_index <= len(grid):
            rows.append(" | ".join(clean_text(value) for value in grid[row_index - 1]))
    return clean_text(" || ".join(rows))


def decimals_tolerance(row: dict[str, str]) -> float:
    try:
        decimals = int(row.get("precursor_original_decimal_places", ""))
    except ValueError:
        decimals = 3
    return max(5e-7, 0.5 * (10 ** -max(0, min(decimals, 8))))


def mass_present(target: float, candidates: list[float], tolerance: float) -> bool:
    return any(abs(target - value) <= tolerance for value in candidates)


def replay_row(
    row: dict[str, str],
    audited: dict[str, str],
    *,
    grids: dict[str, list[list[str]]],
    current_xml_sha256: str,
    source_doi: str,
) -> None:
    table_id = clean_text(row.get("table_id", ""))
    grid = grids.get(table_id)
    audited["source_replay_status"] = "complete"
    audited["source_xml_sha256_match"] = str(
        clean_text(row.get("xml_sha256", "")).lower() == current_xml_sha256.lower()
    ).lower()
    audited["source_doi_match"] = str(
        normalize_doi(row.get("doi", "") or row.get("source_doi", "")) == normalize_doi(source_doi)
    ).lower()
    audited["source_table_found"] = str(grid is not None).lower()
    if grid is None:
        audited["source_row_found"] = "false"
        return
    indexes = row_indexes(row.get("table_row_index", ""))
    row_found = bool(indexes) and all(1 <= value <= len(grid) for value in indexes)
    audited["source_row_found"] = str(row_found).lower()
    if not row_found:
        return
    raw_text = source_row_text(grid, indexes)
    audited["source_row_text"] = raw_text[:4000]
    raw_name = normalized_name(raw_text)
    expected_name = normalized_name(row.get("compound_name", "") or row.get("conservative_name", ""))
    name_match = bool(expected_name) and expected_name in raw_name
    raw_masses = raw_numeric_values(raw_text)
    precursor = numeric_precursor(row)
    precursor_match = precursor is not None and mass_present(precursor, raw_masses, decimals_tolerance(row))
    fragments = numeric_fragments(row)
    fragment_tolerance = max(0.0005, decimals_tolerance(row))
    ms2_match = bool(fragments) and all(mass_present(value, raw_masses, fragment_tolerance) for value in fragments)
    doi_match = audited["source_doi_match"] == "true"
    audited["source_name_match"] = str(name_match).lower()
    audited["source_precursor_match"] = str(precursor_match).lower()
    audited["source_ms2_all_match"] = str(ms2_match).lower()
    audited["source_four_field_match"] = str(doi_match and name_match and precursor_match and ms2_match).lower()


def exact_gold_key(row: dict[str, str]) -> tuple[str, str, str, str, str, str]:
    precursor = numeric_precursor(row)
    fragments = sorted(numeric_fragments(row))
    return (
        normalize_doi(row.get("doi", "") or row.get("source_doi", "")),
        clean_text(row.get("table_id", "")).lower(),
        ";".join(str(value) for value in row_indexes(row.get("table_row_index", ""))),
        normalized_name(row.get("compound_name", "") or row.get("conservative_name", "")),
        f"{precursor:.6f}" if precursor is not None else "",
        ";".join(f"{value:.6f}" for value in fragments),
    )


def ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit literature-MS extraction validity and source agreement")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--rejections", type=Path)
    parser.add_argument("--article-audit", type=Path)
    parser.add_argument("--gold-standard", type=Path)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--no-source-replay", action="store_true")
    parser.add_argument("--max-articles", type=int, default=0)
    parser.add_argument("--timeout-sec", type=int, default=60)
    parser.add_argument("--sleep-sec", type=float, default=0.05)
    args = parser.parse_args()

    evidence_path = args.evidence.resolve()
    out_dir = args.out_dir.resolve()
    cache_dir = (args.cache_dir or (out_dir / "source_xml_cache")).resolve()
    rows = read_csv(evidence_path)
    if not rows:
        raise SystemExit("blocked_missing_or_empty_literature_evidence")

    audited_rows: list[dict[str, str]] = []
    automatic_failure_counts: Counter[str] = Counter()
    for row in rows:
        audited, failures = automatic_row_audit(row)
        audited_rows.append(audited)
        automatic_failure_counts.update(failures)

    source_rows = [row for row in rows if row.get("source_type", "") == "open_full_text_table"]
    grouped: dict[str, list[tuple[dict[str, str], dict[str, str]]]] = defaultdict(list)
    for row, audited in zip(rows, audited_rows, strict=True):
        if row.get("source_type", "") == "open_full_text_table":
            grouped[row.get("pmcid", "") or row.get("fulltext_url", "")].append((row, audited))

    source_article_rows: list[dict[str, str]] = []
    replay_extracted_rows: list[dict[str, str]] = []
    selected_groups = list(grouped.items())
    if args.max_articles > 0:
        selected_groups = selected_groups[: args.max_articles]
    if not args.no_source_replay:
        for article_index, (group_key, pairs) in enumerate(selected_groups, start=1):
            first = pairs[0][0]
            url = clean_text(first.get("fulltext_url", ""))
            pmcid = clean_text(first.get("pmcid", "")) or hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
            article_audit = {
                "pmcid": pmcid,
                "doi": normalize_doi(first.get("doi", "") or first.get("source_doi", "")),
                "fulltext_url": url,
                "expected_rows": str(len(pairs)),
                "status": "blocked_missing_fulltext_url" if not url else "pending",
                "fetch_source": "",
                "xml_sha256": "",
                "xml_sha256_matches_all_rows": "",
                "replayed_extractor_rows": "0",
                "error": "",
            }
            if not url:
                for _row, audited in pairs:
                    audited["source_replay_status"] = "blocked_missing_fulltext_url"
                source_article_rows.append(article_audit)
                continue
            try:
                payload, fetch_source = fetch_xml(
                    url,
                    cache_dir / f"{pmcid}.xml",
                    timeout_sec=max(5, args.timeout_sec),
                )
                xml_hash = sha256_bytes(payload)
                root = ET.fromstring(payload)
                metadata = article_metadata(root, first)
                grids = table_grids(root)
                for row, audited in pairs:
                    replay_row(
                        row,
                        audited,
                        grids=grids,
                        current_xml_sha256=xml_hash,
                        source_doi=metadata.get("doi", ""),
                    )
                extracted, _rejected = extract_table_rows(root, metadata, xml_hash)
                replay_extracted_rows.extend(extracted)
                article_audit.update(
                    {
                        "status": "complete",
                        "fetch_source": fetch_source,
                        "xml_sha256": xml_hash,
                        "xml_sha256_matches_all_rows": str(
                            all(clean_text(row.get("xml_sha256", "")).lower() == xml_hash for row, _ in pairs)
                        ).lower(),
                        "replayed_extractor_rows": str(len(extracted)),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - every article must land a bounded state.
                reason = f"{type(exc).__name__}:{exc}"
                article_audit.update({"status": "blocked_source_replay", "error": reason[:1000]})
                for _row, audited in pairs:
                    audited["source_replay_status"] = "blocked_source_replay"
            source_article_rows.append(article_audit)
            if article_index < len(selected_groups) and args.sleep_sec > 0:
                time.sleep(args.sleep_sec)

    automatic_pass = sum(row["automatic_gate_status"] == "pass" for row in audited_rows)
    replay_complete = [row for row in audited_rows if row["source_replay_status"] == "complete"]
    four_field_match = sum(row["source_four_field_match"] == "true" for row in replay_complete)
    current_replay_by_key = {evidence_key(row): row for row in source_rows}
    fresh_replay_by_key = {evidence_key(row): row for row in replay_extracted_rows}
    current_replay_keys = set(current_replay_by_key)
    fresh_replay_keys = set(fresh_replay_by_key)
    common_replay_keys = current_replay_keys & fresh_replay_keys
    replay_difference_rows: list[dict[str, str]] = []
    for status, keys, source in (
        ("current_only", sorted(current_replay_keys - fresh_replay_keys), current_replay_by_key),
        ("fresh_only", sorted(fresh_replay_keys - current_replay_keys), fresh_replay_by_key),
    ):
        for key in keys:
            row = source[key]
            replay_difference_rows.append(
                {
                    "status": status,
                    "evidence_key": key,
                    "doi": normalize_doi(row.get("doi", "") or row.get("source_doi", "")),
                    "pmcid": row.get("pmcid", ""),
                    "table_id": row.get("table_id", ""),
                    "table_row_index": row.get("table_row_index", ""),
                    "compound_name": row.get("compound_name", "") or row.get("conservative_name", ""),
                    "ion_mode": row.get("ion_mode", "") or row.get("polarity", ""),
                    "precursor_mz": row.get("precursor_mz", ""),
                    "diagnostic_ms2": row.get("diagnostic_ms2", "") or row.get("fragments", ""),
                    "xml_sha256": row.get("xml_sha256", ""),
                }
            )
    replay_difference_pairs: dict[tuple[str, str, str], dict[str, dict[str, str]]] = defaultdict(dict)
    for row in replay_difference_rows:
        replay_difference_pairs[(row["doi"], row["table_id"], row["table_row_index"])][row["status"]] = row
    changed_field_counts: Counter[str] = Counter()
    for pair in replay_difference_pairs.values():
        current = pair.get("current_only", {})
        fresh = pair.get("fresh_only", {})
        for field in ("compound_name", "ion_mode", "precursor_mz", "diagnostic_ms2", "xml_sha256"):
            if current.get(field, "") != fresh.get(field, ""):
                changed_field_counts[field] += 1

    duplicate_source_ids = sum(count - 1 for count in Counter(row.get("source_id", "") for row in rows if row.get("source_id", "")).values() if count > 1)
    duplicate_exact_rows = sum(count - 1 for count in Counter(exact_gold_key(row) for row in rows).values() if count > 1)
    locator_payloads: dict[tuple[str, str, str], set[tuple[str, str, str]]] = defaultdict(set)
    for row in rows:
        locator = (
            normalize_doi(row.get("doi", "") or row.get("source_doi", "")),
            clean_text(row.get("table_id", "")).lower(),
            clean_text(row.get("table_row_index", "")),
        )
        locator_payloads[locator].add(
            (
                normalized_name(row.get("compound_name", "") or row.get("conservative_name", "")),
                clean_text(row.get("precursor_mz", "")),
                clean_text(row.get("diagnostic_ms2", "") or row.get("fragments", "")),
            )
        )
    conflicting_locators = sum(len(values) > 1 for values in locator_payloads.values())

    gold_rows = read_csv(args.gold_standard.resolve()) if args.gold_standard else []
    if gold_rows:
        predicted = {exact_gold_key(row) for row in rows}
        expected = {exact_gold_key(row) for row in gold_rows}
        true_positive = len(predicted & expected)
        precision = ratio(true_positive, len(predicted))
        recall = ratio(true_positive, len(expected))
        f1 = (
            round(2 * precision * recall / (precision + recall), 6)
            if precision is not None and recall is not None and precision + recall
            else None
        )
        gold_payload: dict[str, Any] = {
            "status": "complete_independent_gold_standard_evaluation",
            "predicted_unique_rows": len(predicted),
            "gold_unique_rows": len(expected),
            "true_positive_rows": true_positive,
            "exact_precision": precision,
            "exact_recall": recall,
            "exact_f1": f1,
        }
    else:
        gold_payload = {
            "status": "blocked_missing_independent_gold_standard",
            "exact_precision": None,
            "exact_recall": None,
            "exact_f1": None,
        }

    rejections = read_csv(args.rejections.resolve()) if args.rejections else []
    rejection_reasons = Counter(row.get("reason", "unknown") or "unknown" for row in rejections)
    article_audit_input = read_csv(args.article_audit.resolve()) if args.article_audit else []
    summary = {
        "schema_version": 1,
        "status": "complete_literature_extraction_quality_audit",
        "evidence_path": str(evidence_path),
        "total_evidence_rows": len(rows),
        "distinct_dois": len({normalize_doi(row.get("doi", "") or row.get("source_doi", "")) for row in rows}),
        "automatic_gate_pass_rows": automatic_pass,
        "automatic_gate_fail_rows": len(rows) - automatic_pass,
        "automatic_gate_pass_rate": ratio(automatic_pass, len(rows)),
        "automatic_failure_counts": dict(automatic_failure_counts.most_common()),
        "duplicate_source_id_rows": duplicate_source_ids,
        "duplicate_exact_rows": duplicate_exact_rows,
        "conflicting_source_locators": conflicting_locators,
        "source_replay": {
            "requested": not args.no_source_replay,
            "eligible_open_rows": len(source_rows),
            "selected_articles": len(selected_groups) if not args.no_source_replay else 0,
            "complete_rows": len(replay_complete),
            "four_field_match_rows": four_field_match,
            "four_field_match_rate": ratio(four_field_match, len(replay_complete)),
            "article_complete": sum(row.get("status") == "complete" for row in source_article_rows),
            "article_blocked": sum(row.get("status") != "complete" for row in source_article_rows),
        },
        "deterministic_replay_regression": {
            "current_unique_rows": len(current_replay_keys),
            "fresh_unique_rows": len(fresh_replay_keys),
            "common_unique_rows": len(common_replay_keys),
            "current_only_rows": len(current_replay_keys - fresh_replay_keys),
            "fresh_only_rows": len(fresh_replay_keys - current_replay_keys),
            "changed_field_counts": dict(changed_field_counts),
            "current_row_agreement": ratio(len(common_replay_keys), len(current_replay_keys)),
            "fresh_row_agreement": ratio(len(common_replay_keys), len(fresh_replay_keys)),
            "interpretation": "Regression reproducibility only; this is not independent extraction accuracy.",
        },
        "independent_gold_standard": gold_payload,
        "rejection_rows": len(rejections),
        "rejection_reason_counts": dict(rejection_reasons.most_common()),
        "article_audit_rows": len(article_audit_input),
        "hard_statement": (
            "Automatic gate pass rate measures structural validity. Source four-field agreement measures whether "
            "stored DOI/name/MS1/MS2 values are present at the cited source location. Only the independent gold-standard "
            "section may be called extraction precision or recall."
        ),
    }

    write_csv(out_dir / "literature_extraction_quality_rows.csv", audited_rows, QUALITY_FIELDS)
    write_csv(
        out_dir / "literature_source_replay_articles.csv",
        source_article_rows,
        [
            "pmcid",
            "doi",
            "fulltext_url",
            "expected_rows",
            "status",
            "fetch_source",
            "xml_sha256",
            "xml_sha256_matches_all_rows",
            "replayed_extractor_rows",
            "error",
        ],
    )
    write_csv(
        out_dir / "literature_extractor_replay_differences.csv",
        replay_difference_rows,
        [
            "status",
            "evidence_key",
            "doi",
            "pmcid",
            "table_id",
            "table_row_index",
            "compound_name",
            "ion_mode",
            "precursor_mz",
            "diagnostic_ms2",
            "xml_sha256",
        ],
    )
    refreshed_replay_rows = list(fresh_replay_by_key.values())
    refreshed_fields: list[str] = []
    for row in rows + refreshed_replay_rows:
        for field in row:
            if field not in refreshed_fields:
                refreshed_fields.append(field)
    if refreshed_replay_rows:
        write_csv(out_dir / "literature_replayed_evidence.csv", refreshed_replay_rows, refreshed_fields)
    write_json(out_dir / "literature_extraction_quality_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
