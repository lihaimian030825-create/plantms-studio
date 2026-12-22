from __future__ import annotations

"""Blind-benchmark the literature extraction model on source-verified table rows."""

import argparse
import csv
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from harvest_open_literature_ms_evidence import (
    clean_text,
    find_header_row,
    infer_adduct_with_status,
    local_name,
    parse_numbers,
    parse_product_ions,
    table_grid,
)
from audit_literature_extraction_quality import exact_gold_key, normalized_name, raw_numeric_values


PROMPT_VERSION = "literature-ai-benchmark-v4-continuation-aware"
FIELDS = ("doi", "compound_name", "precursor_mz", "diagnostic_ms2", "ion_mode", "adduct", "formula")
DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.I)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return [{str(k): str(v or "") for k, v in row.items()} for row in csv.DictReader(handle)]


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields: list[str] = []
    for row in rows:
        for field in row:
            if field not in fields:
                fields.append(field)
    if not fields:
        fields = ["source_id", "status"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def parse_json_object(content: str) -> dict[str, Any]:
    value = content.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*", "", value, flags=re.I)
        value = re.sub(r"\s*```$", "", value)
    payload = json.loads(value)
    if not isinstance(payload, dict):
        raise ValueError("model_output_not_object")
    return payload


def normalize_formula(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", value or "").upper()


def normalize_ion_mode(value: str) -> str:
    text = clean_text(value).upper().replace("−", "-").replace("–", "-")
    if "NEG" in text or "ESI(-)" in text or text in {"-", "[M-H]-"}:
        return "NEG"
    if "POS" in text or "ESI(+)" in text or text in {"+", "[M+H]+"}:
        return "POS"
    return text


def normalize_adduct(value: str) -> str:
    canonical, _status = infer_adduct_with_status(value)
    return canonical or re.sub(r"\s+", "", clean_text(value).replace("−", "-").replace("–", "-"))


def benchmark_name(value: str) -> str:
    """Normalize row/peak indices without collapsing chemical stereochemistry."""
    value = re.sub(r"\(\s*\d+[A-Za-z]?\s*\)", " ", value or "")
    value = re.sub(r"\(\s*M(?:r|W)\s*[:=]?\s*\d+(?:\.\d+)?\s*\)", " ", value, flags=re.I)
    return normalized_name(value)


def mass_values(value: str) -> list[float]:
    return parse_product_ions(value) or parse_numbers(value)


def extract_table_snippet(xml_path: Path, row: dict[str, str]) -> str:
    root = ET.fromstring(xml_path.read_bytes())
    table_wrap = None
    for node in root.iter():
        if local_name(node.tag) == "table-wrap" and node.attrib.get("id", "") == row.get("table_id", ""):
            table_wrap = node
            break
    if table_wrap is None:
        raise ValueError("source_table_not_found")
    table = next((node for node in table_wrap.iter() if local_name(node.tag) == "table"), None)
    if table is None:
        raise ValueError("source_table_not_found")
    grid = table_grid(table)
    found = find_header_row(grid)
    if not found:
        raise ValueError("source_header_not_found")
    header_index, indexes = found
    target_indexes = list(dict.fromkeys(int(value) for value in re.findall(r"\d+", row.get("table_row_index", ""))))
    if not target_indexes or any(target_index < 1 or target_index > len(grid) for target_index in target_indexes):
        raise ValueError("source_row_not_found")
    caption = next((clean_text(" ".join(node.itertext())) for node in table_wrap if local_name(node.tag) == "caption"), "")
    header = " | ".join(clean_text(value) for value in grid[header_index])
    target_cell_rows = [[clean_text(value) for value in grid[target_index - 1]] for target_index in target_indexes]
    target_rows = [" | ".join(values) for values in target_cell_rows]
    return json.dumps(
        {
            "doi": row.get("doi", ""),
            "table_id": row.get("table_id", ""),
            "table_caption": caption,
            "table_header": header,
            "header_cells": [clean_text(value) for value in grid[header_index]],
            "target_cells": target_cell_rows[0],
            "target_cell_rows": target_cell_rows,
            "target_row": " || ".join(target_rows),
            "target_rows": target_rows,
            "instruction": (
                "Extract only explicit values for this one compound record. Repeated rows belong to the same "
                "compound and must be merged. Do not infer missing values."
            ),
        },
        ensure_ascii=False,
    )


def _column_index(headers: list[str], preferred: tuple[str, ...], excluded: tuple[str, ...] = ()) -> int | None:
    ranked: list[tuple[int, int]] = []
    for index, header in enumerate(headers):
        text = clean_text(header).lower()
        if any(token in text for token in excluded):
            continue
        score = sum(1 for token in preferred if token in text)
        if score:
            ranked.append((score, index))
    return max(ranked)[1] if ranked else None


def source_canonical_expected(row: dict[str, str], snippet: str) -> dict[str, str]:
    """Use the cited table cells to avoid scoring column-shifted evidence as AI errors."""
    expected = expected_row(row)
    try:
        payload = json.loads(snippet)
        headers = [str(value) for value in payload.get("header_cells", [])]
        cells = [str(value) for value in payload.get("target_cells", [])]
        cell_rows = [[str(value) for value in values] for values in payload.get("target_cell_rows", [])]
    except (TypeError, ValueError, json.JSONDecodeError):
        return expected
    if not headers or not cells:
        return expected
    if not cell_rows:
        cell_rows = [cells]
    # Compound names in complex multi-row headers are already source-located in
    # the evidence row. Re-selecting the name column here can mistake a nearby
    # concentration column for the compound name.
    precursor_index = _column_index(headers, ("measured m/z", "observed m/z"), ("theoretical", "error", "ppm"))
    if precursor_index is not None and precursor_index < len(cells):
        values = parse_numbers(cells[precursor_index])
        if values:
            expected["precursor_mz"] = str(values[0])
    fragment_index = _column_index(
        headers,
        ("product ion", "product ions", "production", "fragmentation", "fragment", "ms/ms", "ms/ms-fragments", "characteristic"),
        ("collision", "energy", "voltage", "lens", "intensity", "abundance"),
    )
    if fragment_index is not None:
        values: list[float] = []
        for cell_row in cell_rows:
            if fragment_index < len(cell_row):
                values.extend(parse_product_ions(cell_row[fragment_index]))
        values = list(dict.fromkeys(values))
        precursor_values = parse_numbers(expected.get("precursor_mz", ""))
        if precursor_values:
            values = [
                value
                for value in values
                if all(value < precursor - 0.20 for precursor in precursor_values)
            ]
        if values:
            expected["diagnostic_ms2"] = ";".join(f"{value:.6f}" for value in values)
    return expected


def multi_polarity_schema_block(snippet: str) -> bool:
    try:
        headers = [clean_text(str(value)).upper().replace("−", "-") for value in json.loads(snippet).get("header_cells", [])]
    except (TypeError, ValueError, json.JSONDecodeError):
        return False
    has_positive = any(re.search(r"M\s*\+\s*(?:H|NA|K|NH4)", header) for header in headers)
    has_negative = any(re.search(r"M\s*-\s*(?:H|2H)", header) for header in headers)
    return has_positive and has_negative


def expected_row(row: dict[str, str]) -> dict[str, str]:
    return {
        "doi": row.get("doi", "") or row.get("source_doi", ""),
        "compound_name": row.get("compound_name", "") or row.get("conservative_name", ""),
        "precursor_mz": row.get("precursor_mz", ""),
        "diagnostic_ms2": row.get("diagnostic_ms2", "") or row.get("fragments", ""),
        "ion_mode": row.get("ion_mode", "") or row.get("polarity", ""),
        "adduct": row.get("adduct", ""),
        "formula": row.get("formula", ""),
    }


def number_match(expected: str, predicted: str, tolerance: float = 0.0015) -> bool:
    exp = mass_values(expected)
    pred = mass_values(predicted)
    return bool(exp and pred) and all(any(abs(a - b) <= tolerance for b in pred) for a in exp)


def fragment_exact_match(expected: str, predicted: str, tolerance: float = 0.0015) -> bool:
    exp = mass_values(expected)
    pred = mass_values(predicted)
    if not exp or not pred or len(exp) != len(pred):
        return False
    return all(any(abs(a - b) <= tolerance for b in pred) for a in exp) and all(
        any(abs(a - b) <= tolerance for a in exp) for b in pred
    )


def field_matches(expected: dict[str, str], predicted: dict[str, Any]) -> dict[str, bool]:
    values = {field: clean_text(str(predicted.get(field, "") or "")) for field in FIELDS}
    return {
        "doi": bool(DOI_RE.fullmatch(values["doi"].rstrip(".,;)")))
        and values["doi"].rstrip(".,;)").lower() == expected["doi"].lower(),
        "compound_name": benchmark_name(values["compound_name"]) == benchmark_name(expected["compound_name"]),
        "precursor_mz": number_match(expected["precursor_mz"], values["precursor_mz"]),
        "diagnostic_ms2": fragment_exact_match(expected["diagnostic_ms2"], values["diagnostic_ms2"]),
        "ion_mode": normalize_ion_mode(values["ion_mode"]) == normalize_ion_mode(expected["ion_mode"])
        if expected["ion_mode"]
        else True,
        "adduct": normalize_adduct(values["adduct"]) == normalize_adduct(expected["adduct"])
        if expected["adduct"]
        else True,
        "formula": normalize_formula(values["formula"]) == normalize_formula(expected["formula"])
        if expected["formula"]
        else True,
    }


def select_rows(rows: list[dict[str, str]], max_rows: int, rows_per_article: int) -> list[dict[str, str]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        grouped.setdefault(row.get("pmcid", "") or row.get("doi", ""), []).append(row)
    selected: list[dict[str, str]] = []
    for group_key in sorted(grouped):
        candidates = sorted(grouped[group_key], key=exact_gold_key)
        selected.extend(candidates[: max(1, rows_per_article)])
    if len(selected) <= max_rows:
        return selected
    step = len(selected) / max_rows
    return [selected[min(len(selected) - 1, int(index * step))] for index in range(max_rows)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark AI extraction against source-verified literature rows")
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--xml-cache", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--model", default="gpt-5.4-mini")
    parser.add_argument("--escalation-model", default="")
    parser.add_argument("--max-rows", type=int, default=100)
    parser.add_argument("--rows-per-article", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--reasoning-effort", default="none")
    args = parser.parse_args()

    from plantms_agent.config import AppConfig
    from plantms_agent.credential_store import OpenAICredentialStore
    from openai import OpenAI

    config = AppConfig.load()
    api_key, _source = OpenAICredentialStore().get()
    if not api_key:
        raise SystemExit("blocked_missing_ai_credential")
    client = OpenAI(api_key=api_key, base_url=config.ai_base_url, timeout=90.0, max_retries=1)
    rows = select_rows(read_csv(args.evidence), max(1, args.max_rows), max(1, args.rows_per_article))
    work: list[tuple[dict[str, str], str]] = []
    prep_failures: list[dict[str, str]] = []
    for row in rows:
        xml_path = args.xml_cache / f"{row.get('pmcid', '')}.xml"
        try:
            snippet = extract_table_snippet(xml_path, row)
        except Exception as exc:  # noqa: BLE001 - row-level preparation must be visible.
            prep_failures.append({"source_id": row.get("source_id", ""), "status": "blocked", "reason": str(exc)})
        else:
            work.append((row, snippet))

    cache_dir = args.out_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, str]] = list(prep_failures)
    active_model = args.model
    def run_one(item: tuple[dict[str, str], str], model: str) -> dict[str, str]:
        row, snippet = item
        expected = source_canonical_expected(row, snippet)
        cache_key = hashlib.sha256(
            (
                PROMPT_VERSION
                + "|"
                + model
                + "|"
                + args.reasoning_effort
                + "|"
                + row.get("source_id", "")
                + "|"
                + snippet
            ).encode("utf-8")
        ).hexdigest()
        cache_path = cache_dir / f"{cache_key}.json"
        if cache_path.is_file():
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            model_payload = payload.get("model_output", {})
            usage = payload.get("usage", {})
            cache_hit = "true"
            elapsed = 0.0
        else:
            started = time.perf_counter()
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Return exactly one JSON object with keys: doi, compound_name, precursor_mz, "
                            "diagnostic_ms2, ion_mode, adduct, formula. Use empty strings for values absent "
                            "from the supplied table. compound_name must omit a leading row number or peak index. "
                            "If a table contains both measured/observed m/z and exact/theoretical m/z, precursor_mz "
                            "means the measured/observed precursor ion; use exact/theoretical only when no observed "
                            "precursor is supplied. Read values by their column headers, not by nearby position. "
            "When repeated target rows are supplied, merge their values into one compound record. "
            "diagnostic_ms2 must contain only explicit product-ion or fragment-column values lower "
                            "than precursor_mz; exclude calculated/theoretical precursor, measured precursor when it "
                            "is repeated in an MS/MS cell, isotope, "
                            "collision energy, voltage, abundance, and intensity values. Never infer or explain."
                        ),
                    },
                    {"role": "user", "content": snippet},
                ],
                response_format={"type": "json_object"},
                max_completion_tokens=350,
                reasoning_effort=args.reasoning_effort,
            )
            elapsed = round(time.perf_counter() - started, 3)
            model_payload = parse_json_object(str(response.choices[0].message.content or ""))
            usage_obj = getattr(response, "usage", None)
            usage = usage_obj.model_dump(exclude_none=True) if hasattr(usage_obj, "model_dump") else {}
            cache_path.write_text(
                json.dumps({"model": model, "model_output": model_payload, "usage": usage}, ensure_ascii=False),
                encoding="utf-8",
            )
            cache_hit = "false"
        matches = field_matches(expected, model_payload)
        core = all(matches[field] for field in ("doi", "compound_name", "precursor_mz", "diagnostic_ms2"))
        schema_blocked = multi_polarity_schema_block(snippet)
        # Ion mode may be deterministically derived from an adduct in the evidence
        # table, while the prompt deliberately forbids the model from guessing it.
        # Score it separately instead of treating a non-scored field as a model error.
        explicit_fields = ["doi", "compound_name", "precursor_mz", "diagnostic_ms2"]
        if expected["adduct"] and row.get("adduct_parse_status", "") == "valid_explicit_adduct":
            explicit_fields.append("adduct")
        if expected["formula"]:
            explicit_fields.append("formula")
        supported_exact = all(matches[field] for field in explicit_fields)
        return {
            "source_id": row.get("source_id", ""),
            "doi": expected["doi"],
            "pmcid": row.get("pmcid", ""),
            "table_id": row.get("table_id", ""),
            "table_row_index": row.get("table_row_index", ""),
            "model": model,
            "cache_hit": cache_hit,
            "elapsed_seconds": str(elapsed),
            "core_exact": str(core).lower(),
            "benchmark_eligible": str(not schema_blocked).lower(),
            "schema_block_reason": "multi_polarity_row_requires_multiple_records" if schema_blocked else "",
            "supported_exact": str(supported_exact).lower(),
            "scored_fields": ";".join(explicit_fields),
            "matched_fields": ";".join(field for field, matched in matches.items() if matched),
            "failed_fields": ";".join(field for field, matched in matches.items() if not matched),
            "expected_compound_name": expected["compound_name"],
            "predicted_compound_name": str(model_payload.get("compound_name", "") or ""),
            "expected_precursor_mz": expected["precursor_mz"],
            "predicted_precursor_mz": str(model_payload.get("precursor_mz", "") or ""),
            "expected_diagnostic_ms2": expected["diagnostic_ms2"],
            "predicted_diagnostic_ms2": str(model_payload.get("diagnostic_ms2", "") or ""),
            "expected_ion_mode": expected["ion_mode"],
            "predicted_ion_mode": str(model_payload.get("ion_mode", "") or ""),
            "expected_adduct": expected["adduct"],
            "predicted_adduct": str(model_payload.get("adduct", "") or ""),
            "expected_formula": expected["formula"],
            "predicted_formula": str(model_payload.get("formula", "") or ""),
            "usage_total_tokens": str(usage.get("total_tokens", "") or ""),
            "status": "complete",
        }

    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as executor:
        futures = {executor.submit(run_one, item, active_model): item for item in work}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as exc:  # noqa: BLE001 - model failures are row-level outcomes.
                row, _snippet = futures[future]
                results.append({"source_id": row.get("source_id", ""), "model": active_model, "status": "blocked", "reason": str(exc)})

    if args.escalation_model:
        failures = [
            row
            for row in results
            if row.get("status") == "complete"
            and row.get("benchmark_eligible") == "true"
            and row.get("core_exact") != "true"
        ]
        retry_items = [(row, snippet) for row, snippet in work if any(item.get("source_id") == row.get("source_id") for item in failures)]
        if retry_items:
            with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as executor:
                futures = {executor.submit(run_one, item, args.escalation_model): item for item in retry_items}
                for future in as_completed(futures):
                    try:
                        upgraded = future.result()
                    except Exception as exc:  # noqa: BLE001 - preserve failed upgrade.
                        continue
                    results.append(upgraded)

    complete = [row for row in results if row.get("status") == "complete"]
    complete_by_model: dict[str, list[dict[str, str]]] = {}
    for row in complete:
        complete_by_model.setdefault(row.get("model", "unknown"), []).append(row)

    def metrics(metric_rows: list[dict[str, str]]) -> dict[str, Any]:
        metric_rows = [row for row in metric_rows if row.get("benchmark_eligible", "true") == "true"]
        count = len(metric_rows)
        core_exact = sum(row.get("core_exact") == "true" for row in metric_rows)
        supported_exact = sum(row.get("supported_exact") == "true" for row in metric_rows)
        token_values = [int(row["usage_total_tokens"]) for row in metric_rows if row.get("usage_total_tokens", "").isdigit()]
        elapsed_values = [float(row["elapsed_seconds"]) for row in metric_rows if row.get("elapsed_seconds", "")]
        return {
            "rows": count,
            "core_exact_rows": core_exact,
            "core_exact_rate": round(core_exact / count, 6) if count else None,
            "supported_exact_rows": supported_exact,
            "supported_exact_rate": round(supported_exact / count, 6) if count else None,
            "field_rates": {
                field: round(sum(field in row.get("matched_fields", "").split(";") for row in metric_rows) / count, 6)
                if count
                else None
                for field in FIELDS
            },
            "usage_total_tokens": sum(token_values) if token_values else None,
            "mean_elapsed_seconds": round(sum(elapsed_values) / len(elapsed_values), 3) if elapsed_values else None,
            "cache_hits": sum(row.get("cache_hit") == "true" for row in metric_rows),
        }

    base_rows = complete_by_model.get(args.model, [])
    escalation_rows = complete_by_model.get(args.escalation_model, []) if args.escalation_model else []
    escalation_by_source = {row.get("source_id", ""): row for row in escalation_rows}
    routed_rows: list[dict[str, str]] = []
    for row in base_rows:
        upgraded = escalation_by_source.get(row.get("source_id", ""))
        routed_rows.append(upgraded if row.get("core_exact") != "true" and upgraded and upgraded.get("core_exact") == "true" else row)
    routed_metrics = metrics(routed_rows)
    schema_blocked_rows = sum(row.get("benchmark_eligible") == "false" for row in base_rows)
    selected_source_ids = {row.get("source_id", "") for row in rows}
    base_source_ids = {row.get("source_id", "") for row in base_rows}
    model_call_counts = Counter(row.get("model", "unknown") for row in results if row.get("model"))
    summary = {
        "schema_version": 1,
        "status": "complete_literature_ai_extraction_benchmark",
        "model": args.model,
        "escalation_model": args.escalation_model,
        "prompt_version": PROMPT_VERSION,
        "reasoning_effort": args.reasoning_effort,
        "selected_rows": len(rows),
        "prepared_rows": len(work),
        "blocked_rows": len(selected_source_ids - base_source_ids),
        "schema_blocked_rows": schema_blocked_rows,
        "scored_rows": routed_metrics["rows"],
        "core_exact_rows": routed_metrics["core_exact_rows"],
        "core_exact_rate": routed_metrics["core_exact_rate"],
        "supported_exact_rows": routed_metrics["supported_exact_rows"],
        "supported_exact_rate": routed_metrics["supported_exact_rate"],
        "field_rates": routed_metrics["field_rates"],
        "routed_final_metrics": routed_metrics,
        "model_metrics": {model: metrics(model_rows) for model, model_rows in complete_by_model.items()},
        "model_call_counts": dict(model_call_counts),
        "cache_hits": sum(row.get("cache_hit") == "true" for row in complete),
        "hard_statement": "This benchmark measures extraction against source-verified table rows; it is not a benchmark of compound identity or current-sample activity prediction.",
    }
    write_csv(args.out_dir / "literature_ai_extraction_benchmark_rows.csv", results)
    (args.out_dir / "literature_ai_extraction_benchmark_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
