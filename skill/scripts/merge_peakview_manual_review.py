from __future__ import annotations

import argparse
import csv
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def norm(value: str | None) -> str:
    return " ".join((value or "").strip().lower().split())


def review_key(row: dict[str, str]) -> str:
    return row.get("feature_id") or row.get("Feature ID") or row.get("peak_id") or ""


def candidate_key(row: dict[str, str]) -> str:
    return row.get("Feature ID") or row.get("feature_id") or row.get("peak_id") or ""


def apply_decision(row: dict[str, str], review: dict[str, str]) -> tuple[str, str]:
    current = (
        row.get("latest_skill_bucket")
        or row.get("final_bucket")
        or row.get("Evidence status")
        or ""
    )
    decision = norm(review.get("manual_decision"))
    shape = norm(review.get("eic_peak_shape"))
    coelution = norm(review.get("coelution"))
    off_apex = norm(review.get("ms2_near_apex")) in {"no", "false", "0"}
    aligned_bad = norm(review.get("ms1_ms2_aligned")) in {"no", "false", "0"}
    blank_visible = norm(review.get("blank_peak_visible")) in {"yes", "true", "1"}
    standard_ok = norm(review.get("standard_rt_match")) == "yes" and norm(review.get("standard_ms2_match")) == "yes"

    notes = []
    bucket = current

    if standard_ok:
        notes.append("PeakView standard RT and MS2 match reported; eligible for confirmed only if same-method standards are documented.")
        if decision == "promote":
            bucket = "confirmed_candidate_requires_standard_record"
    elif decision == "promote":
        notes.append("PeakView promote accepted only as tentative support; no Level 1 without standards.")
        if bucket in {"supplementary_high_priority_review", "supplementary_low_priority_review"}:
            bucket = "manuscript_main_tentative"

    if decision == "demote":
        bucket = "supplementary_high_priority_review"
        notes.append("PeakView manual decision demote.")
    elif decision == "do_not_report":
        bucket = "do_not_report_without_more_evidence"
        notes.append("PeakView manual decision do_not_report.")

    if shape == "fail" or coelution == "yes" or off_apex or aligned_bad:
        if bucket in {"manuscript_main_tentative", "manuscript_main_tentative_limited"}:
            bucket = "supplementary_high_priority_review"
        notes.append("PeakView indicates poor EIC, coelution, off-apex MS2, or MS1/MS2 misalignment.")

    if blank_visible:
        if bucket in {"manuscript_main_tentative", "manuscript_main_tentative_limited"}:
            bucket = "supplementary_high_priority_review"
        notes.append("PeakView blank signal visible; blank/QC filtering needed before main-table reporting.")

    if not notes and decision == "keep":
        notes.append("PeakView manual decision keep.")

    return bucket, "; ".join(notes)


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge PeakView/SCIEX OS manual review into qualitative evidence tables.")
    parser.add_argument("--candidates", required=True, help="Latest candidate CSV")
    parser.add_argument("--peakview-review", required=True, help="Filled peakview_manual_review_template.csv")
    parser.add_argument("--out", required=True, help="Merged output CSV")
    args = parser.parse_args()

    candidates = read_csv(Path(args.candidates))
    reviews = {review_key(row): row for row in read_csv(Path(args.peakview_review)) if review_key(row)}

    review_fields = [
        "peakview_rt_min",
        "peakview_precursor_mz",
        "eic_peak_shape",
        "baseline_ok",
        "coelution",
        "shoulder_or_split",
        "saturation",
        "blank_peak_visible",
        "ms1_ms2_aligned",
        "ms2_near_apex",
        "standard_rt_match",
        "standard_ms2_match",
        "manual_decision",
        "screenshot_path",
        "peakview_export_file",
        "reviewer",
        "review_date",
        "notes",
    ]

    merged = []
    for row in candidates:
        out = dict(row)
        key = candidate_key(row)
        review = reviews.get(key)
        if review:
            for field in review_fields:
                out[f"peakview_{field}" if not field.startswith("peakview_") else field] = review.get(field, "")
            bucket, note = apply_decision(out, review)
            out["pre_peakview_bucket"] = (
                out.get("latest_skill_bucket")
                or out.get("final_bucket")
                or out.get("Evidence status")
                or ""
            )
            out["latest_skill_bucket"] = bucket
            out["peakview_adjusted_bucket"] = bucket
            out["peakview_review_status"] = "reviewed"
            out["peakview_review_note"] = note
        else:
            out["peakview_adjusted_bucket"] = (
                out.get("latest_skill_bucket")
                or out.get("final_bucket")
                or out.get("Evidence status")
                or ""
            )
            out["peakview_review_status"] = "not_reviewed"
            out["peakview_review_note"] = "No PeakView manual review supplied."
        merged.append(out)

    fieldnames = list(candidates[0].keys()) if candidates else []
    extras = [
        "pre_peakview_bucket",
        "latest_skill_bucket",
        "peakview_adjusted_bucket",
        "peakview_review_status",
        "peakview_review_note",
    ]
    extras += [f"peakview_{field}" if not field.startswith("peakview_") else field for field in review_fields]
    fieldnames += [field for field in extras if field not in fieldnames]
    write_csv(Path(args.out), merged, fieldnames)
    print(f"Wrote {args.out} ({len(merged)} rows, reviewed={sum(1 for row in merged if row.get('peakview_review_status') == 'reviewed')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
