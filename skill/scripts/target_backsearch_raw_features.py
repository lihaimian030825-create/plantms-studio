#!/usr/bin/env python
"""Search manual/literature targets back against the raw feature universe.

This script is intentionally target-first. It is used when a user supplies a
senior-student table, screenshot-derived table, paper target list, or literature
target CSV. The output is an audit layer, not a final identification table.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

try:
    from annotation_name_utils import family_key, normalize_name
except Exception:  # pragma: no cover
    def normalize_name(value: str) -> str:
        return " ".join(re.sub(r"[^a-zA-Z0-9]+", " ", value.lower()).split())

    def family_key(value: str) -> str:
        text = normalize_name(value)
        text = re.sub(r"\b(3|4|5|7|o|c|alpha|beta)\b", " ", text)
        text = re.sub(r"\b(hexoside|glucoside|rutinoside|neohesperidoside|pentoside|isomer)\b", " glycoside ", text)
        return " ".join(text.split())


TARGET_MZ_COLUMNS = [
    "target_mz",
    "target_precursor_mz",
    "precursor_mz",
    "expected_mz",
    "reference_observed_mz",
    "reference_expected_mz",
    "MS (m/z)",
    "MS (m/z) [M-H]-",
    "MS (m/z) [M]+",
    "MS (m/z) [M+H]+",
    "Exact mass (m/z)",
]
TARGET_RT_COLUMNS = ["target_rt", "target_rt_min", "rt_min", "reference_rt", "RT (min)", "retention_time"]
TARGET_NAME_COLUMNS = [
    "compound",
    "paper_compound",
    "reference_name",
    "compound_or_family",
    "possible_exact_name",
    "Tentative identification",
    "annotation",
    "name",
]
TARGET_DIAG_COLUMNS = ["diagnostic_fragments", "target_diagnostic_fragments", "diagnostic_ms2", "reference_ms2", "MS2 (m/z)"]

FEATURE_MZ_COLUMNS = [
    "precursor_mz",
    "mz",
    "m/z",
    "MS (m/z)",
    "MS (m/z) [M-H]-",
    "MS (m/z) [M]+",
    "MS (m/z) [M+H]+",
    "Observed precursor m/z",
    "matched_target_mz",
]
FEATURE_RT_COLUMNS = ["rt_min", "rt", "RT (min)", "retention_time", "scan_start_time"]
FEATURE_ID_COLUMNS = ["feature_id", "Feature ID", "peak_id", "Peak", "id", "spectrum_id"]
FEATURE_NAME_COLUMNS = [
    "conservative_identification",
    "Tentative identification",
    "tentative_identification",
    "annotation",
    "candidate_name",
    "name",
    "library_compound",
    "refined_tentative_identification",
]
FEATURE_MS2_COLUMNS = ["top_ms2_fragments", "MS2 (m/z)", "matched_fragments", "fragments", "peaks"]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], columns: list[str]) -> str:
    for column in columns:
        value = row.get(column)
        if value not in (None, ""):
            return str(value).strip()
    lower = {key.lower().strip(): key for key in row}
    for column in columns:
        key = lower.get(column.lower())
        if key and row.get(key) not in (None, ""):
            return str(row[key]).strip()
    return ""


def to_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() in {"NA", "N/A", "NONE", "NAN", "-"}:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def split_mz_list(text: str) -> list[float]:
    values: list[float] = []
    for token in re.split(r"[;,\s|/]+", text or ""):
        if ":" in token:
            token = token.split(":", 1)[0]
        value = to_float(token)
        if value is not None:
            values.append(value)
    return values


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def mz_match(observed: float, expected: float, ppm: float, abs_tol: float) -> bool:
    return abs(observed - expected) <= abs_tol or abs(ppm_error(observed, expected)) <= ppm


def polarity_match(target: dict[str, str], feature: dict[str, str]) -> bool:
    target_pol = first(target, ["polarity", "ion_mode", "Polarity"]).upper()
    feature_pol = first(feature, ["polarity", "ion_mode", "Polarity", "source_file"]).upper()
    if not target_pol or "POS|NEG" in target_pol or target_pol == "VARIABLE":
        return True
    if "POS" in target_pol:
        return not feature_pol or "POS" in feature_pol
    if "NEG" in target_pol:
        return not feature_pol or "NEG" in feature_pol
    return True


def diagnostic_hits(fragments: list[float], targets: list[float], tol: float) -> list[str]:
    hits: list[str] = []
    for target in targets:
        for fragment in fragments:
            if abs(fragment - target) <= tol:
                hits.append(f"{target:g}->{fragment:.4f}")
                break
    return hits


def feature_id(row: dict[str, str], idx: int) -> str:
    return first(row, FEATURE_ID_COLUMNS) or f"F{idx + 1:05d}"


def feature_name(row: dict[str, str]) -> str:
    return first(row, FEATURE_NAME_COLUMNS)


def target_name(row: dict[str, str], idx: int) -> str:
    return first(row, TARGET_NAME_COLUMNS) or f"target_{idx + 1}"


def classify(
    *,
    target: dict[str, str],
    feature: dict[str, str] | None,
    target_name_text: str,
    feature_name_text: str,
    target_mz: float | None,
    feature_mz: float | None,
    target_rt: float | None,
    feature_rt: float | None,
    rt_tolerance: float,
    rt_hard_window: float,
    diag_targets: list[float],
    diag_hit_list: list[str],
    feature_fragments: list[float],
) -> tuple[str, str]:
    if target_mz is None:
        return "target_mz_missing", "The target row has no searchable precursor m/z."
    if feature is None:
        return "target_not_found", "No raw feature was found within the precursor m/z tolerance."

    rt_delta = abs(feature_rt - target_rt) if feature_rt is not None and target_rt is not None else None
    rt_ok = rt_delta is None or rt_delta <= rt_tolerance
    same_name = normalize_name(target_name_text) and normalize_name(target_name_text) == normalize_name(feature_name_text)
    same_family = family_key(target_name_text) and family_key(target_name_text) == family_key(feature_name_text)
    has_diag_requirement = bool(diag_targets)
    has_diag = bool(diag_hit_list)
    has_ms2 = bool(feature_fragments)

    # RT hard-window guard: a same-m/z feature whose RT is grossly outside the
    # target RT (tens of minutes) is almost always a same-m/z collision in a
    # crowded MGF universe, not a real retention-time shift. It must not be
    # promoted as the representative feature for this target.
    if rt_delta is not None and rt_delta > rt_hard_window:
        return (
            "target_not_found_in_rt_window",
            "The only m/z match is far outside the target RT (beyond the RT hard window); "
            "treated as a same-m/z collision in the MGF universe, not a real RT shift. "
            "Needs a feature table or targeted EIC to confirm.",
        )

    if not rt_ok:
        if same_name or same_family or has_diag:
            return "target_found_rt_shift_review", "A possible m/z/MS2 or name match exists, but RT is outside tolerance yet within the hard window; check RT units, method, isomer, or wrong peak assignment."
        return "target_same_mz_rt_shift_name_conflict", "A raw feature has the target m/z but RT and name evidence do not agree."
    if same_name and (has_diag or not has_diag_requirement):
        return "target_found_raw_exact", "Raw feature matches target m/z, RT when available, and exact/synonym name or required MS2."
    if same_family and (has_diag or not has_diag_requirement):
        return "target_same_family_unresolved", "Raw feature supports the compound family, but exact isomer/name remains unresolved."
    if has_diag:
        return "target_raw_found_diagnostic_ms2_name_unresolved", "Raw feature has target m/z and diagnostic MS2, but the current annotation name differs or is missing."
    if has_ms2 and has_diag_requirement:
        return "target_ms1_ms2_without_diagnostic", "Raw feature has m/z and MS2, but required diagnostic fragments were not found."
    if has_ms2:
        return "target_same_mz_name_conflict", "Raw feature has the target m/z, but the current name/family does not match the supplied target."
    return "target_ms1_only_no_diagnostic_ms2", "A raw m/z feature exists, but no usable MS2 fragments were available for this target."


def main() -> int:
    parser = argparse.ArgumentParser(description="Back-search manual/literature targets against raw feature candidates.")
    parser.add_argument("--targets", required=True, type=Path, help="CSV target list from manual table, screenshot, or literature.")
    parser.add_argument("--features", required=True, type=Path, help="Raw feature universe CSV, MGF discovery summary, or all-candidate table.")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--mz-abs-tolerance", type=float, default=0.01)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.35)
    parser.add_argument(
        "--rt-hard-window-min",
        type=float,
        default=2.0,
        help="Max RT deviation (min) still allowed to count a same-m/z feature as the target representative; "
        "beyond this the call becomes target_not_found_in_rt_window. Raise only when RT is genuinely uncalibrated.",
    )
    parser.add_argument("--fragment-tolerance", type=float, default=0.05)
    parser.add_argument("--top-candidates", type=int, default=8)
    args = parser.parse_args()

    targets = read_csv(args.targets)
    features = read_csv(args.features)
    evidence_rows: list[dict[str, str]] = []
    audit_rows: list[dict[str, str]] = []

    for t_idx, target in enumerate(targets):
        t_name = target_name(target, t_idx)
        t_mz = to_float(first(target, TARGET_MZ_COLUMNS))
        t_rt = to_float(first(target, TARGET_RT_COLUMNS))
        diag_targets = split_mz_list(first(target, TARGET_DIAG_COLUMNS))

        matches: list[tuple[int, float, float, int, dict[str, str], list[str], list[float]]] = []
        for f_idx, feature in enumerate(features):
            if not polarity_match(target, feature):
                continue
            f_mz = to_float(first(feature, FEATURE_MZ_COLUMNS))
            if t_mz is None or f_mz is None or not mz_match(f_mz, t_mz, args.ppm, args.mz_abs_tolerance):
                continue
            f_rt = to_float(first(feature, FEATURE_RT_COLUMNS))
            rt_delta = abs(f_rt - t_rt) if f_rt is not None and t_rt is not None else 9999.0
            frags = split_mz_list(first(feature, FEATURE_MS2_COLUMNS))
            hits = diagnostic_hits(frags, diag_targets, args.fragment_tolerance)
            name_score = 0
            f_name = feature_name(feature)
            if normalize_name(t_name) and normalize_name(t_name) == normalize_name(f_name):
                name_score = 2
            elif family_key(t_name) and family_key(t_name) == family_key(f_name):
                name_score = 1
            mass_error = abs(ppm_error(f_mz, t_mz))
            matches.append((len(hits), mass_error, rt_delta, name_score, feature, hits, frags))

        # RT-aware ranking: prefer features inside the RT tolerance, then inside
        # the hard window, before any grossly RT-distant same-m/z collision.
        # rt_delta == 9999.0 means unknown RT; treat as neutral (hard-window tier).
        def rt_tier(rt_delta: float) -> int:
            if rt_delta == 9999.0:
                return 1
            if rt_delta <= args.rt_tolerance_min:
                return 0
            if rt_delta <= args.rt_hard_window_min:
                return 1
            return 2

        matches.sort(key=lambda item: (rt_tier(item[2]), -item[0], item[1], item[2], -item[3]))
        best = matches[0] if matches else None
        best_feature = best[4] if best else None
        best_hits = best[5] if best else []
        best_fragments = best[6] if best else []
        f_mz = to_float(first(best_feature, FEATURE_MZ_COLUMNS)) if best_feature else None
        f_rt = to_float(first(best_feature, FEATURE_RT_COLUMNS)) if best_feature else None
        f_name = feature_name(best_feature) if best_feature else ""
        call, reason = classify(
            target=target,
            feature=best_feature,
            target_name_text=t_name,
            feature_name_text=f_name,
            target_mz=t_mz,
            feature_mz=f_mz,
            target_rt=t_rt,
            feature_rt=f_rt,
            rt_tolerance=args.rt_tolerance_min,
            rt_hard_window=args.rt_hard_window_min,
            diag_targets=diag_targets,
            diag_hit_list=best_hits,
            feature_fragments=best_fragments,
        )
        row = {
            "target_id": first(target, ["target_id", "source_id", "id"]) or f"T{t_idx + 1:04d}",
            "compound": t_name,
            "target_mz": f"{t_mz:.6f}" if t_mz is not None else "",
            "target_rt_min": f"{t_rt:.4f}" if t_rt is not None else "",
            "target_diagnostic_fragments": ";".join(f"{x:g}" for x in diag_targets),
            "best_feature_id": feature_id(best_feature, 0) if best_feature else "",
            "best_feature_name": f_name,
            "best_mz": f"{f_mz:.6f}" if f_mz is not None else "",
            "ppm_error": f"{ppm_error(f_mz, t_mz):.2f}" if f_mz is not None and t_mz is not None else "",
            "best_rt_min": f"{f_rt:.4f}" if f_rt is not None else "",
            "rt_delta_min": f"{abs(f_rt - t_rt):.4f}" if f_rt is not None and t_rt is not None else "",
            "candidate_count_within_mz": str(len(matches)),
            "diagnostic_hits": ";".join(best_hits),
            "best_top_ms2_fragments": first(best_feature or {}, FEATURE_MS2_COLUMNS),
            "target_backsearch_call": call,
            "reason": reason,
            "required_next": "PeakView/EIC/manual review" if "review" in call or "conflict" in call else "",
        }
        audit_rows.append(row)

        for rank, item in enumerate(matches[: args.top_candidates], start=1):
            hit_count, mass_error, rt_delta, name_score, feature, hits, frags = item
            fmz = to_float(first(feature, FEATURE_MZ_COLUMNS))
            frt = to_float(first(feature, FEATURE_RT_COLUMNS))
            evidence_rows.append(
                {
                    "target_id": row["target_id"],
                    "compound": t_name,
                    "rank": str(rank),
                    "feature_id": feature_id(feature, rank - 1),
                    "feature_name": feature_name(feature),
                    "feature_mz": f"{fmz:.6f}" if fmz is not None else "",
                    "ppm_error_abs": f"{mass_error:.2f}",
                    "feature_rt_min": f"{frt:.4f}" if frt is not None else "",
                    "rt_delta_min": "" if rt_delta == 9999.0 else f"{rt_delta:.4f}",
                    "diagnostic_hit_count": str(hit_count),
                    "diagnostic_hits": ";".join(hits),
                    "name_score": str(name_score),
                    "top_ms2_fragments": ";".join(f"{x:g}" for x in frags[:30]),
                }
            )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    fields = list(audit_rows[0].keys()) if audit_rows else ["note"]
    with (args.out_dir / "target_backsearch_audit.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(audit_rows)
    evidence_fields = list(evidence_rows[0].keys()) if evidence_rows else ["note"]
    with (args.out_dir / "target_backsearch_candidate_evidence.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=evidence_fields)
        writer.writeheader()
        writer.writerows(evidence_rows or [{"note": "no candidate evidence"}])

    counts = Counter(row["target_backsearch_call"] for row in audit_rows)
    summary = {
        "targets": len(targets),
        "features": len(features),
        "call_counts": dict(counts),
        "parameters": {
            "ppm": args.ppm,
            "mz_abs_tolerance": args.mz_abs_tolerance,
            "rt_tolerance_min": args.rt_tolerance_min,
            "rt_hard_window_min": args.rt_hard_window_min,
            "fragment_tolerance": args.fragment_tolerance,
        },
    }
    (args.out_dir / "target_backsearch_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    report = ["# Target Backsearch Audit\n\n"]
    report.append(f"- targets: {len(targets)}\n")
    report.append(f"- raw feature rows searched: {len(features)}\n")
    for key, value in counts.most_common():
        report.append(f"- {key}: {value}\n")
    report.append("\nRules: this audit is a recovery/search layer. A raw-found target still needs the usual evidence gates before manuscript use.\n")
    (args.out_dir / "target_backsearch_report.md").write_text("".join(report), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
