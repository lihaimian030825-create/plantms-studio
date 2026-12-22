#!/usr/bin/env python
"""Annotate duplicate peak candidates while protecting possible isomers.

This script never deletes rows. It adds duplicate/isomer review columns that can
be used later to build a compact manuscript table while preserving feature-level
evidence in the audit workbook.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path


FRAG_SPLIT = re.compile(r"[;,]\s*")
MZ_INTENSITY = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)")
ISOMER_RISK = re.compile(
    r"isomer|caffeoylquinic|chlorogenic|coumaroylquinic|feruloylquinic|quinic acid|"
    r"quercetin|kaempferol|isorhamnetin|myricetin|rutin|rutinoside|hexoside|"
    r"glucoside|galactoside|arabinoside|xyloside|anthocyanin|cyanidin|delphinidin|"
    r"malvidin|peonidin|pelargonidin|petunidin|ellagitannin|gallotannin|acylated",
    re.I,
)


FIELD_ALIASES = {
    "feature_id": ["feature_id", "Feature ID", "peak_id", "Peak ID", "id", "ID", "scan_id", "spectrum_id"],
    "name": [
        "tentative_name",
        "Tentative identification",
        "annotation",
        "Annotation",
        "compound_name",
        "name",
        "library_compound",
    ],
    "mz": ["precursor_mz", "Precursor m/z", "m/z", "Average Mz", "Mz", "precursor", "PrecursorMz"],
    "rt": ["rt_min", "RT (min)", "RT", "Average Rt(min)", "retention_time", "retention_time_min"],
    "polarity": ["polarity", "Polarity", "ion_mode", "Ion mode"],
    "adduct": ["adduct_or_ion", "Adduct", "adduct", "Ion species", "ion_type"],
    "fragments": ["top_ms2_fragments", "MS2 fragments", "fragments", "fragment_peaks", "ms2_peaks"],
    "quality": ["quality_grade", "mgf_quality_grade", "evidence_level", "Evidence level", "score"],
    "blank": ["blank_signal", "blank_flag", "background_flag"],
    "peak_shape": ["peak_shape", "eic_peak_shape"],
    "qc_rt": ["qc_rt_stability", "rt_stability"],
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def pick(row: dict[str, str], key: str) -> str:
    for field in FIELD_ALIASES[key]:
        if field in row and str(row.get(field, "")).strip():
            return str(row.get(field, "")).strip()
    return ""


def to_float(value: str | None, default: float | None = None) -> float | None:
    try:
        if value is None or str(value).strip() == "":
            return default
        return float(str(value).strip())
    except Exception:
        return default


def ppm_error(a: float | None, b: float | None) -> float | None:
    if not a or not b:
        return None
    return abs(a - b) / ((a + b) / 2.0) * 1_000_000.0


def normalize_name(name: str) -> str:
    name = name.strip().lower()
    name = re.sub(r"\s+", " ", name)
    name = re.sub(r"\bputative\b|\btentative\b|\bunknown\b", "", name)
    return name.strip(" ;,")


def parse_fragments(text: str) -> dict[float, float]:
    peaks: dict[float, float] = {}
    if not text:
        return peaks
    for item in FRAG_SPLIT.split(text):
        match = MZ_INTENSITY.search(item)
        if not match:
            continue
        mz = round(float(match.group(1)), 2)
        inten = float(match.group(2))
        if inten > peaks.get(mz, 0.0):
            peaks[mz] = inten
    return peaks


def cosine_similarity(a_text: str, b_text: str, bin_size: float = 0.05) -> float | None:
    a = parse_fragments(a_text)
    b = parse_fragments(b_text)
    if not a or not b:
        return None
    a_bins = {round(mz / bin_size) * bin_size: inten for mz, inten in a.items()}
    b_bins = {round(mz / bin_size) * bin_size: inten for mz, inten in b.items()}
    keys = set(a_bins) | set(b_bins)
    dot = sum(a_bins.get(k, 0.0) * b_bins.get(k, 0.0) for k in keys)
    norm_a = math.sqrt(sum(v * v for v in a_bins.values()))
    norm_b = math.sqrt(sum(v * v for v in b_bins.values()))
    if norm_a == 0 or norm_b == 0:
        return None
    return dot / (norm_a * norm_b)


def quality_rank(row: dict[str, str]) -> tuple[int, float]:
    quality = pick(row, "quality").lower()
    rank = 0
    if "confirmed" in quality or "strong" in quality or quality.startswith("a_"):
        rank += 4
    elif "tentative" in quality or quality.startswith("b_"):
        rank += 3
    elif "review" in quality or quality.startswith("c_"):
        rank += 1
    if pick(row, "peak_shape").lower() == "pass":
        rank += 2
    if pick(row, "blank").lower() in {"no", "false", "0", "none"}:
        rank += 1
    fragments = parse_fragments(pick(row, "fragments"))
    return rank, float(len(fragments))


def choose_canonical(indexes: list[int], rows: list[dict[str, str]]) -> int:
    return max(indexes, key=lambda i: quality_rank(rows[i]))


def ensure_feature_id(row: dict[str, str], idx: int) -> str:
    return pick(row, "feature_id") or f"F{idx + 1:05d}"


def annotate(
    rows: list[dict[str, str]],
    rt_same: float,
    rt_isomer: float,
    ppm: float,
    ms2_same: float,
) -> tuple[list[dict[str, str]], dict[str, object]]:
    out = [dict(r) for r in rows]
    for idx, row in enumerate(out):
        fid = ensure_feature_id(row, idx)
        row.setdefault("feature_id", fid)
        row["canonical_feature_id"] = fid
        row["compound_group_id"] = f"CG{idx + 1:05d}"
        row["isomer_group_id"] = ""
        row["duplicate_status"] = "unique"
        row["merge_reason"] = "no repeated name or close duplicate detected"
        row["rt_delta_min"] = ""
        row["mz_error_ppm"] = ""
        row["ms2_similarity"] = ""
        row["reporting_decision"] = "report_canonical_only"

    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx, row in enumerate(out):
        name = normalize_name(pick(row, "name"))
        polarity = pick(row, "polarity").upper()
        if name:
            groups[(name, polarity)].append(idx)

    compound_counter = 1
    isomer_counter = 1
    for (name, _polarity), indexes in groups.items():
        if len(indexes) < 2:
            continue

        canonical = choose_canonical(indexes, out)
        canonical_id = ensure_feature_id(out[canonical], canonical)
        compound_id = f"CGD{compound_counter:05d}"
        compound_counter += 1

        rts = [to_float(pick(out[i], "rt")) for i in indexes]
        mzs = [to_float(pick(out[i], "mz")) for i in indexes]
        valid_rts = [x for x in rts if x is not None]
        rt_span = max(valid_rts) - min(valid_rts) if len(valid_rts) >= 2 else None
        isomer_risky_name = bool(ISOMER_RISK.search(name))

        if rt_span is not None and rt_span >= rt_isomer:
            isomer_id = f"IG{isomer_counter:05d}"
            isomer_counter += 1
            for i in indexes:
                out[i]["compound_group_id"] = f"CG{compound_counter:05d}"
                compound_counter += 1
                out[i]["isomer_group_id"] = isomer_id
                out[i]["duplicate_status"] = "possible_isomer_keep_separate"
                out[i]["merge_reason"] = f"same tentative name but RT span {rt_span:.3f} min supports separate chromatographic peaks"
                out[i]["rt_delta_min"] = f"{rt_span:.4f}"
                out[i]["reporting_decision"] = "report_separate_isomers"
            continue

        for i in indexes:
            row = out[i]
            row["compound_group_id"] = compound_id
            rt_delta = None
            mz_delta = None
            ms2 = None
            rt_i = to_float(pick(row, "rt"))
            rt_c = to_float(pick(out[canonical], "rt"))
            mz_i = to_float(pick(row, "mz"))
            mz_c = to_float(pick(out[canonical], "mz"))
            if rt_i is not None and rt_c is not None:
                rt_delta = abs(rt_i - rt_c)
                row["rt_delta_min"] = f"{rt_delta:.4f}"
            mz_delta = ppm_error(mz_i, mz_c)
            if mz_delta is not None:
                row["mz_error_ppm"] = f"{mz_delta:.3f}"
            ms2 = cosine_similarity(pick(row, "fragments"), pick(out[canonical], "fragments"))
            if ms2 is not None:
                row["ms2_similarity"] = f"{ms2:.3f}"

            same_rt = rt_delta is not None and rt_delta <= rt_same
            same_mz = mz_delta is None or mz_delta <= ppm
            same_ms2 = ms2 is None or ms2 >= ms2_same

            if i == canonical:
                row["canonical_feature_id"] = canonical_id
                row["duplicate_status"] = "unique" if len(indexes) == 1 else "same_peak_duplicate"
                row["merge_reason"] = "canonical representative for repeated same-name feature group"
                row["reporting_decision"] = "report_canonical_only"
            elif same_rt and same_mz and same_ms2 and not isomer_risky_name:
                row["canonical_feature_id"] = canonical_id
                row["duplicate_status"] = "same_peak_duplicate"
                row["merge_reason"] = "same tentative name, near-identical RT/mz, and compatible MS2"
                row["reporting_decision"] = "internal_only"
            elif same_rt and same_mz and same_ms2 and isomer_risky_name:
                row["canonical_feature_id"] = canonical_id
                row["duplicate_status"] = "possible_duplicate_needs_review"
                row["merge_reason"] = "same-name group is isomer-prone; near-identical RT suggests duplicate but manual review required"
                row["reporting_decision"] = "supplementary_review"
            else:
                row["duplicate_status"] = "possible_duplicate_needs_review"
                row["merge_reason"] = "repeated name but RT/mz/MS2 evidence is insufficient for safe merge"
                row["reporting_decision"] = "supplementary_review"

    summary = {
        "rows": len(out),
        "duplicate_status_counts": Counter(row["duplicate_status"] for row in out),
        "reporting_decision_counts": Counter(row["reporting_decision"] for row in out),
        "parameters": {
            "rt_same_min": rt_same,
            "rt_isomer_min": rt_isomer,
            "ppm": ppm,
            "ms2_same": ms2_same,
        },
    }
    summary["duplicate_status_counts"] = dict(summary["duplicate_status_counts"])
    summary["reporting_decision_counts"] = dict(summary["reporting_decision_counts"])
    return out, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Candidate or feature CSV.")
    parser.add_argument("--out", required=True, type=Path, help="Annotated CSV output.")
    parser.add_argument("--review-out", type=Path, help="Duplicate review CSV, default: <out stem>_review.csv")
    parser.add_argument("--summary", type=Path, help="JSON summary, default: <out stem>_summary.json")
    parser.add_argument("--rt-same-min", type=float, default=0.03, help="RT tolerance for same-peak duplicate.")
    parser.add_argument("--rt-isomer-min", type=float, default=0.10, help="RT separation treated as possible isomer.")
    parser.add_argument("--ppm", type=float, default=10.0, help="Precursor ppm tolerance.")
    parser.add_argument("--ms2-same", type=float, default=0.85, help="MS2 cosine threshold when fragments are available.")
    args = parser.parse_args()

    rows = read_csv(args.input)
    if not rows:
        raise SystemExit(f"No rows read from {args.input}")

    annotated, summary = annotate(rows, args.rt_same_min, args.rt_isomer_min, args.ppm, args.ms2_same)
    original_fields = list(rows[0].keys())
    added_fields = [
        "feature_id",
        "canonical_feature_id",
        "compound_group_id",
        "isomer_group_id",
        "duplicate_status",
        "merge_reason",
        "rt_delta_min",
        "mz_error_ppm",
        "ms2_similarity",
        "reporting_decision",
    ]
    fieldnames = original_fields + [f for f in added_fields if f not in original_fields]
    write_csv(args.out, annotated, fieldnames)

    review_out = args.review_out or args.out.with_name(args.out.stem + "_review.csv")
    review_fields = [
        "feature_id",
        "canonical_feature_id",
        "compound_group_id",
        "isomer_group_id",
        "tentative_name",
        "precursor_mz",
        "rt_min",
        "polarity",
        "adduct_or_ion",
        "rt_delta_min",
        "mz_error_ppm",
        "ms2_similarity",
        "peak_shape",
        "blank_signal",
        "qc_rt_stability",
        "duplicate_status",
        "merge_reason",
        "reporting_decision",
        "reviewer_notes",
    ]
    review_rows = []
    for idx, row in enumerate(annotated):
        if row["duplicate_status"] == "unique":
            continue
        review_rows.append(
            {
                "feature_id": ensure_feature_id(row, idx),
                "canonical_feature_id": row.get("canonical_feature_id", ""),
                "compound_group_id": row.get("compound_group_id", ""),
                "isomer_group_id": row.get("isomer_group_id", ""),
                "tentative_name": pick(row, "name"),
                "precursor_mz": pick(row, "mz"),
                "rt_min": pick(row, "rt"),
                "polarity": pick(row, "polarity"),
                "adduct_or_ion": pick(row, "adduct"),
                "rt_delta_min": row.get("rt_delta_min", ""),
                "mz_error_ppm": row.get("mz_error_ppm", ""),
                "ms2_similarity": row.get("ms2_similarity", ""),
                "peak_shape": pick(row, "peak_shape"),
                "blank_signal": pick(row, "blank"),
                "qc_rt_stability": pick(row, "qc_rt"),
                "duplicate_status": row.get("duplicate_status", ""),
                "merge_reason": row.get("merge_reason", ""),
                "reporting_decision": row.get("reporting_decision", ""),
                "reviewer_notes": "",
            }
        )
    write_csv(review_out, review_rows, review_fields)

    summary_out = args.summary or args.out.with_name(args.out.stem + "_summary.json")
    summary_out.parent.mkdir(parents=True, exist_ok=True)
    summary_out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
