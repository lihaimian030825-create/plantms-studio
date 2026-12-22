from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from annotation_name_utils import family_key, normalize_name


def value(cell: object) -> str:
    if cell is None:
        return ""
    text = str(cell).strip()
    return "" if text in {"None", "nan"} else text


def to_float(text: object) -> float | None:
    try:
        if text in (None, "", "-", "NA"):
            return None
        return float(str(text).split()[0])
    except Exception:
        return None


def ppm(observed: object, expected: object) -> float | None:
    obs = to_float(observed)
    exp = to_float(expected)
    if obs is None or exp is None or exp == 0:
        return None
    return (obs - exp) / exp * 1_000_000.0


def stage_from_text(text: str) -> str:
    match = re.search(r"([A-Za-z]*)(\d+)", text)
    if match:
        prefix = match.group(1).upper() or "S"
        return f"{prefix}{match.group(2)}"
    return ""


def polarity_from_text(text: str) -> str:
    upper = text.upper()
    if "POS" in upper or "POSITIVE" in upper:
        return "POS"
    if "NEG" in upper or "NEGATIVE" in upper:
        return "NEG"
    return ""


def detect_header_row(rows: list[tuple[object, ...]]) -> int:
    for idx, row in enumerate(rows[:15]):
        joined = " ".join(value(cell).lower() for cell in row[:20])
        if ("ms2" in joined or "保留时间" in joined or "rt" in joined) and ("鉴定" in joined or "identification" in joined):
            return idx
    return 0


def find_col(headers: list[str], patterns: Iterable[str], default: int | None = None) -> int | None:
    for pattern in patterns:
        regex = re.compile(pattern, re.I)
        for idx, header in enumerate(headers):
            if regex.search(header):
                return idx
    return default


def extract_xlsx_rows(path: Path) -> list[dict[str, str]]:
    try:
        from openpyxl import load_workbook
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("openpyxl is required for .xlsx reference extraction")

    workbook = load_workbook(path, data_only=True, read_only=True)
    out: list[dict[str, str]] = []
    for sheet in workbook.worksheets:
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            continue
        header_idx = detect_header_row(rows)
        headers = [value(cell) for cell in rows[header_idx]]
        peak_col = find_col(headers, [r"^峰$", r"peak"], 0)
        rt_col = find_col(headers, [r"保留时间", r"rt"])
        area_col = find_col(headers, [r"峰面积", r"area"])
        formula_col = find_col(headers, [r"化学式", r"formula"])
        expected_col = find_col(headers, [r"期望值", r"expected", r"exact"])
        observed_col = find_col(headers, [r"实际值", r"observed", r"ms actual", r"ms\s*\("])
        ms2_col = find_col(headers, [r"ms2", r"ms²"])
        error_col = find_col(headers, [r"误差", r"error"])
        # Prefer the first English identification column; old workbooks often have English then Chinese.
        name_col = find_col(headers, [r"结构鉴定", r"identification", r"annotation"])
        if name_col is None:
            continue
        for row in rows[header_idx + 1 :]:
            name = value(row[name_col] if name_col < len(row) else "")
            peak = value(row[peak_col] if peak_col is not None and peak_col < len(row) else "")
            if not name or name.lower() in {"structural characterization", "结构鉴定"}:
                continue
            if re.search(r"[\u4e00-\u9fff]", name) and name_col > 0:
                english = value(row[name_col - 1] if name_col - 1 < len(row) else "")
                if english and not re.search(r"[\u4e00-\u9fff]", english):
                    name = english
            if not peak and not to_float(row[rt_col] if rt_col is not None and rt_col < len(row) else ""):
                continue
            source = path.name
            out.append(
                {
                    "reference_file": source,
                    "reference_sheet": sheet.title,
                    "stage": stage_from_text(source),
                    "polarity": polarity_from_text(source),
                    "reference_peak": peak,
                    "reference_rt": value(row[rt_col] if rt_col is not None and rt_col < len(row) else ""),
                    "reference_area": value(row[area_col] if area_col is not None and area_col < len(row) else ""),
                    "reference_formula": value(row[formula_col] if formula_col is not None and formula_col < len(row) else ""),
                    "reference_expected_mz": value(row[expected_col] if expected_col is not None and expected_col < len(row) else ""),
                    "reference_observed_mz": value(row[observed_col] if observed_col is not None and observed_col < len(row) else ""),
                    "reference_ms2": value(row[ms2_col] if ms2_col is not None and ms2_col < len(row) else ""),
                    "reference_error_ppm": value(row[error_col] if error_col is not None and error_col < len(row) else ""),
                    "reference_name": name,
                    "reference_name_norm": normalize_name(name),
                    "reference_family_key": family_key(name),
                }
            )
    return out


def extract_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        rows = list(csv.DictReader(handle))
    out = []
    for row in rows:
        name = first(row, "Tentative identification", "annotation", "reference_name", "name", "Structural characterization")
        if not name:
            continue
        source = path.name
        out.append(
            {
                "reference_file": source,
                "reference_sheet": "",
                "stage": stage_from_text(first(row, "Sample group", "sample_group", "stage", "Source file", "source_file", default=source)),
                "polarity": polarity_from_text(first(row, "Polarity", "polarity", "Source file", "source_file", default=source)),
                "reference_peak": first(row, "Peak", "peak", "peak_id"),
                "reference_rt": first(row, "RT (min)", "rt_min", "reference_rt"),
                "reference_area": first(row, "Area", "area", "reference_area"),
                "reference_formula": first(row, "Chemical formula", "formula", "reference_formula"),
                "reference_expected_mz": first(row, "Exact mass (m/z)", "matched_target_mz", "reference_expected_mz"),
                "reference_observed_mz": first(row, "MS (m/z)", "MS (m/z) [M-H]-", "precursor_mz", "reference_observed_mz"),
                "reference_ms2": first(row, "MS2 (m/z)", "top_ms2_fragments", "reference_ms2"),
                "reference_error_ppm": first(row, "Error (ppm)", "mass_error_ppm", "reference_error_ppm"),
                "reference_name": name,
                "reference_name_norm": normalize_name(name),
                "reference_family_key": family_key(name),
            }
        )
    return out


def first(row: dict[str, str], *names: str, default: str = "") -> str:
    for name in names:
        val = row.get(name)
        if val not in (None, ""):
            return str(val)
    return default


def load_reference(paths: list[Path]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in paths:
        if path.suffix.lower() == ".xlsx":
            rows.extend(extract_xlsx_rows(path))
        elif path.suffix.lower() in {".csv", ".tsv"}:
            rows.extend(extract_csv_rows(path))
    return rows


def load_candidate_table(path: Path, bucket: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        for row in csv.DictReader(handle):
            name = first(row, "Tentative identification", "annotation", "refined_tentative_identification")
            sample = first(row, "Sample group", "sample_group", "Observed sample groups", "Source file", "source_file")
            rows.append(
                {
                    **row,
                    "comparison_bucket": bucket,
                    "stage": stage_from_text(sample),
                    "polarity": polarity_from_text(first(row, "Polarity", "polarity", "Source file", "source_file", default=sample)),
                    "candidate_name_norm": normalize_name(name),
                    "candidate_family_key": family_key(name),
                }
            )
    return rows


def index(rows: list[dict[str, str]], field: str) -> dict[tuple[str, str, str], list[dict[str, str]]]:
    out: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        out[(row.get("stage", ""), row.get("polarity", ""), row.get(field, ""))].append(row)
    return out


def closest_mass(reference: dict[str, str], candidates: list[dict[str, str]], tol_ppm: float) -> dict[str, str] | None:
    best: tuple[dict[str, str], float] | None = None
    for row in candidates:
        if reference.get("stage") and row.get("stage") and reference["stage"] != row["stage"]:
            continue
        if reference.get("polarity") and row.get("polarity") and reference["polarity"] != row["polarity"]:
            continue
        err = ppm(first(row, "MS (m/z)", "MS (m/z) [M-H]-", "MS (m/z) [M]+", "precursor_mz"), reference.get("reference_observed_mz"))
        if err is None:
            continue
        if abs(err) <= tol_ppm and (best is None or abs(err) < abs(best[1])):
            best = (row, err)
    if best is None:
        return None
    row = dict(best[0])
    row["_mz_delta_ppm_vs_reference"] = f"{best[1]:.2f}"
    return row


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else ["note"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows or [{"note": "no rows"}])


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare current LC-MS/MS candidates with a reference/manual identification table.")
    parser.add_argument("--reference", nargs="+", required=True, type=Path, help="Reference .xlsx/.csv files or glob-expanded paths.")
    parser.add_argument("--main-table", required=True, type=Path)
    parser.add_argument("--supplementary-table", type=Path)
    parser.add_argument("--all-table", type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--mz-ppm", type=float, default=15.0)
    args = parser.parse_args()

    reference_rows = load_reference(args.reference)
    main_rows = load_candidate_table(args.main_table, "main")
    supplementary_rows = load_candidate_table(args.supplementary_table, "supplementary") if args.supplementary_table else []
    all_rows = load_candidate_table(args.all_table, "all") if args.all_table else main_rows + supplementary_rows

    stores = [
        ("main_exact_or_synonym", index(main_rows, "candidate_name_norm"), "reference_name_norm"),
        ("main_family_unresolved", index(main_rows, "candidate_family_key"), "reference_family_key"),
        ("supp_exact_or_synonym", index(supplementary_rows, "candidate_name_norm"), "reference_name_norm"),
        ("supp_family_unresolved", index(supplementary_rows, "candidate_family_key"), "reference_family_key"),
        ("all_exact_or_synonym_not_main", index(all_rows, "candidate_name_norm"), "reference_name_norm"),
        ("all_family_unresolved_not_main", index(all_rows, "candidate_family_key"), "reference_family_key"),
    ]

    comparison = []
    for ref in reference_rows:
        status = "not_found"
        match: dict[str, str] | None = None
        for label, store, ref_key in stores:
            hits = store.get((ref.get("stage", ""), ref.get("polarity", ""), ref.get(ref_key, "")), [])
            if hits:
                status = label
                match = hits[0]
                break
        if match is None:
            mass_match = closest_mass(ref, main_rows, args.mz_ppm)
            if mass_match:
                status = "same_mz_main_different_name"
                match = mass_match
            else:
                mass_match = closest_mass(ref, all_rows, args.mz_ppm)
                if mass_match:
                    status = "same_mz_all_different_name"
                    match = mass_match
        match = match or {}
        comparison.append(
            {
                **ref,
                "comparison_status": status,
                "candidate_bucket": match.get("comparison_bucket", ""),
                "candidate_name": first(match, "Tentative identification", "annotation", "refined_tentative_identification"),
                "candidate_feature_id": first(match, "Feature ID", "feature_id", "peak_id"),
                "candidate_peak": first(match, "Peak", "peak"),
                "candidate_rt": first(match, "RT (min)", "rt_min"),
                "candidate_mz": first(match, "MS (m/z)", "MS (m/z) [M-H]-", "MS (m/z) [M]+", "precursor_mz"),
                "candidate_formula": first(match, "Chemical formula", "formula"),
                "candidate_ms2": first(match, "MS2 (m/z)", "top_ms2_fragments"),
                "candidate_evidence_status": first(match, "Latest skill evidence status", "Evidence status", "latest_skill_bucket"),
                "mz_delta_ppm_vs_reference": match.get("_mz_delta_ppm_vs_reference", ""),
            }
        )

    unique_ref = {row["reference_name_norm"]: row for row in reference_rows}
    main_names = defaultdict(list)
    main_families = defaultdict(list)
    all_names = defaultdict(list)
    all_families = defaultdict(list)
    for row in main_rows:
        main_names[row["candidate_name_norm"]].append(row)
        main_families[row["candidate_family_key"]].append(row)
    for row in all_rows:
        all_names[row["candidate_name_norm"]].append(row)
        all_families[row["candidate_family_key"]].append(row)

    unique_rows = []
    for norm_name, ref in sorted(unique_ref.items(), key=lambda item: item[1]["reference_name"].lower()):
        fam = ref["reference_family_key"]
        if norm_name in main_names:
            status = "main_exact_or_synonym"
        elif fam in main_families:
            status = "main_family_unresolved"
        elif norm_name in all_names:
            status = "all_exact_or_synonym_not_main"
        elif fam in all_families:
            status = "all_family_unresolved_not_main"
        else:
            status = "not_found"
        unique_rows.append(
            {
                "reference_name": ref["reference_name"],
                "reference_name_norm": norm_name,
                "reference_family_key": fam,
                "unique_status": status,
                "candidate_main_count_exact": len(main_names.get(norm_name, [])),
                "candidate_all_count_exact": len(all_names.get(norm_name, [])),
                "candidate_main_count_family": len(main_families.get(fam, [])),
                "candidate_all_count_family": len(all_families.get(fam, [])),
            }
        )

    ref_names = set(unique_ref)
    ref_families = {row["reference_family_key"] for row in reference_rows}
    candidate_only = []
    for norm_name, rows in sorted(main_names.items()):
        fam = rows[0]["candidate_family_key"]
        if norm_name not in ref_names:
            candidate_only.append(
                {
                    "candidate_name": first(rows[0], "Tentative identification", "annotation", "refined_tentative_identification"),
                    "candidate_name_norm": norm_name,
                    "candidate_family_key": fam,
                    "main_rows": len(rows),
                    "status": "candidate_only_exact_but_family_in_reference" if fam in ref_families else "candidate_only_exact_and_family",
                }
            )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "reference_extracted_rows.csv", reference_rows)
    write_csv(args.out_dir / "stage_row_comparison.csv", comparison)
    write_csv(args.out_dir / "unique_name_comparison.csv", unique_rows)
    write_csv(args.out_dir / "candidate_main_unique_not_in_reference.csv", candidate_only)

    row_counts = Counter(row["comparison_status"] for row in comparison)
    unique_counts = Counter(row["unique_status"] for row in unique_rows)
    summary = {
        "reference_stage_rows": len(reference_rows),
        "reference_unique_names": len(unique_ref),
        "candidate_main_rows": len(main_rows),
        "candidate_all_rows": len(all_rows),
        "candidate_main_unique_names": len(main_names),
        "row_status_counts": dict(row_counts),
        "unique_status_counts": dict(unique_counts),
        "reference_unique_matched_main_exact_or_family": sum(v for k, v in unique_counts.items() if k.startswith("main_")),
        "reference_unique_matched_any_exact_or_family": sum(v for k, v in unique_counts.items() if k != "not_found"),
        "reference_unique_not_found": unique_counts.get("not_found", 0),
        "candidate_main_unique_not_in_reference_exact": len(candidate_only),
        "candidate_main_unique_new_family": sum(1 for row in candidate_only if row["status"] == "candidate_only_exact_and_family"),
    }
    (args.out_dir / "comparison_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# Reference comparison summary\n\n"]
    for key, val in summary.items():
        if not isinstance(val, dict):
            md.append(f"- {key}: {val}\n")
    md.append("\n## Unique-name status counts\n")
    for key, val in unique_counts.most_common():
        md.append(f"- {key}: {val}\n")
    md.append("\n## Reference unique names not found\n")
    for row in unique_rows:
        if row["unique_status"] == "not_found":
            md.append(f"- {row['reference_name']}\n")
    md.append("\n## Family/unresolved matches needing review\n")
    for row in unique_rows:
        if "family" in row["unique_status"]:
            md.append(f"- {row['reference_name']} -> {row['unique_status']}\n")
    (args.out_dir / "comparison_summary.md").write_text("".join(md), encoding="utf-8")

    try:
        import pandas as pd
    except Exception:  # pragma: no cover
        pd = None
    if pd is not None:
        with pd.ExcelWriter(args.out_dir / "comparison_workbook.xlsx", engine="openpyxl") as writer:
            pd.DataFrame([summary]).to_excel(writer, index=False, sheet_name="summary")
            pd.DataFrame(unique_rows).to_excel(writer, index=False, sheet_name="unique_name_compare")
            pd.DataFrame(comparison).to_excel(writer, index=False, sheet_name="stage_row_compare")
            pd.DataFrame(candidate_only).to_excel(writer, index=False, sheet_name="candidate_only_main")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
