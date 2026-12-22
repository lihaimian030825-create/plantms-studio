#!/usr/bin/env python
"""Build the pre-gate identity-evidence checkpoint overview and review queue."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


CONFIDENCE_ORDER = (
    "high_tentative_annotation",
    "medium_review_annotation",
    "low_family_or_review_candidate",
    "insufficient_identity_evidence",
)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def first(row: dict[str, str], names: list[str]) -> str:
    for name in names:
        value = str(row.get(name) or "").strip()
        if value:
            return value
    return ""


def number(value: str | None, default: float = 0.0) -> float:
    try:
        return float(str(value).strip()) if value not in (None, "") else default
    except ValueError:
        return default


def font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for path in [
        Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
    ]:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0]) if rows else ["review_priority", "feature_id", "candidate_name", "review_reason"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity-evidence", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--review-rows", type=int, default=500)
    args = parser.parse_args()
    rows = read_csv(args.identity_evidence)
    if not rows:
        raise SystemExit("blocked_missing_identity_evidence_rows")
    args.out_dir.mkdir(parents=True, exist_ok=True)

    confidence_counts = Counter(first(row, ["identity_evidence_confidence"]) or "missing" for row in rows)
    reference_counts = Counter(first(row, ["substance_reference_status"]) or "missing" for row in rows)
    same_peak_counts = Counter(first(row, ["same_peak_status"]) or "missing" for row in rows)
    named_rows = [row for row in rows if "unknown" not in first(row, ["assigned_conservative_name"]).lower()]
    exact_supported = reference_counts.get("exact_entity_reference_supported", 0)

    width, height = 1900, 1080
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image, "RGBA")
    title_font = font(31, True)
    section_font = font(20, True)
    label_font = font(17, True)
    small_font = font(15)
    draw.text((56, 30), "Identity evidence checkpoint before scientific gates", fill="#17212b", font=title_font)
    draw.text(
        (58, 78),
        f"candidate rows={len(rows):,}   named/family rows={len(named_rows):,}   exact entity reference supported={exact_supported:,}   Level 1=0",
        fill="#475467",
        font=small_font,
    )

    chart_left, chart_right = 100, 920
    chart_top, chart_bottom = 185, 530
    draw.text((chart_left, 135), "Identity evidence confidence (pre-gate)", fill="#344054", font=section_font)
    palette = ["#0f766e", "#c47a08", "#d05a1c", "#b42318"]
    max_count = max([confidence_counts.get(key, 0) for key in CONFIDENCE_ORDER] + [1])
    for index, key in enumerate(CONFIDENCE_ORDER):
        y = chart_top + index * 78
        count = confidence_counts.get(key, 0)
        bar_width = int((chart_right - chart_left - 260) * count / max_count)
        draw.text((chart_left, y), key, fill="#344054", font=small_font)
        draw.rectangle((chart_left + 255, y - 2, chart_left + 255 + max(2, bar_width), y + 24), fill=palette[index])
        draw.text((chart_left + 270 + bar_width, y), f"{count:,}", fill="#475467", font=small_font)

    ref_left, ref_right = 1040, width - 80
    draw.text((ref_left, 135), "Reference closure state", fill="#344054", font=section_font)
    ref_items = sorted(reference_counts.items(), key=lambda item: (-item[1], item[0]))[:6]
    ref_max = max([count for _key, count in ref_items] + [1])
    reference_labels = {
        "family_or_unknown_reference_missing": "family/unknown - reference missing",
        "family_or_isomer_reference_supported": "family/isomer - reference supported",
        "family_or_isomer_reference_discovery_only": "family/isomer - literature discovery only",
        "exact_name_reference_missing_demoted": "exact name missing reference - demoted",
        "exact_entity_reference_supported": "exact entity reference supported",
    }
    for index, (key, count) in enumerate(ref_items):
        y = chart_top + index * 52
        bar_width = int((ref_right - ref_left - 260) * count / ref_max)
        draw.text((ref_left, y), reference_labels.get(key, key)[:38], fill="#344054", font=small_font)
        draw.rectangle((ref_left + 265, y - 2, ref_left + 265 + max(2, bar_width), y + 22), fill="#475467")
        draw.text((ref_left + 280 + bar_width, y), f"{count:,}", fill="#475467", font=small_font)

    table_top = 625
    draw.text((80, table_top - 50), "Highest scored candidates requiring evidence-aware review", fill="#344054", font=section_font)
    headers = ["feature", "RT", "m/z", "candidate", "score", "confidence", "same-peak", "reference"]
    xs = [80, 250, 355, 500, 940, 1045, 1330, 1570]
    for x, header in zip(xs, headers):
        draw.text((x, table_top), header, fill="#344054", font=label_font)
    draw.line((75, table_top + 28, width - 70, table_top + 28), fill="#d0d5dd", width=2)
    ranked = sorted(rows, key=lambda row: number(first(row, ["identity_evidence_score"])), reverse=True)
    for index, row in enumerate(ranked[:10]):
        y = table_top + 45 + index * 36
        values = [
            first(row, ["feature_id"])[:18],
            first(row, ["rt_min"])[:9],
            first(row, ["precursor_mz"])[:11],
            first(row, ["assigned_conservative_name", "refined_compound_name"])[:47],
            first(row, ["identity_evidence_score"])[:6],
            first(row, ["identity_evidence_confidence"])[:30],
            first(row, ["same_peak_status"])[:26],
            first(row, ["substance_reference_status"])[:30],
        ]
        for x, value in zip(xs, values):
            draw.text((x, y), value or "-", fill="#475467", font=small_font)

    overview = args.out_dir / "identity_evidence_overview.png"
    image.save(overview, quality=94)

    priority_order = {
        "high_tentative_annotation": 0,
        "medium_review_annotation": 1,
        "low_family_or_review_candidate": 2,
        "insufficient_identity_evidence": 3,
    }
    review_source = sorted(
        rows,
        key=lambda row: (
            priority_order.get(first(row, ["identity_evidence_confidence"]), 4),
            -number(first(row, ["identity_evidence_score"])),
        ),
    )[: max(1, args.review_rows)]
    queue: list[dict[str, str]] = []
    for row in review_source:
        confidence = first(row, ["identity_evidence_confidence"]) or "missing"
        blockers = first(row, ["identity_blockers", "blockers"])
        same_peak = first(row, ["same_peak_status"])
        priority = "P1" if confidence in {"high_tentative_annotation", "medium_review_annotation"} else "P2"
        reason_parts = [part for part in [blockers, "same_peak=" + same_peak if same_peak else ""] if part and part != "-"]
        queue.append(
            {
                "review_priority": priority,
                "feature_id": first(row, ["feature_id"]),
                "rt_min": first(row, ["rt_min"]),
                "precursor_mz": first(row, ["precursor_mz"]),
                "candidate_name": first(row, ["assigned_conservative_name", "refined_compound_name"]),
                "assigned_name_level": first(row, ["assigned_name_level"]),
                "identity_evidence_score": first(row, ["identity_evidence_score"]),
                "identity_evidence_confidence": confidence,
                "same_peak_status": same_peak,
                "library_name": first(row, ["substance_library_name", "library_candidate_name"]),
                "library_cosine": first(row, ["substance_library_cosine", "library_candidate_cosine"]),
                "pubchem_cid": first(row, ["substance_pubchem_cid", "pubchem_cid"]),
                "literature_doi": first(row, ["substance_literature_doi"]),
                "substance_reference_status": first(row, ["substance_reference_status"]),
                "identity_blockers": blockers,
                "review_reason": ";".join(reason_parts) or "high-ranked candidate spot-check",
            }
        )
    queue_path = args.out_dir / "identity_evidence_review_queue.csv"
    write_csv(queue_path, queue)
    summary = {
        "status": "complete_identity_evidence_checkpoint",
        "candidate_rows": len(rows),
        "named_or_family_rows": len(named_rows),
        "confirmed_level1_rows": 0,
        "identity_evidence_confidence_counts": dict(confidence_counts),
        "substance_reference_status_counts": dict(reference_counts),
        "same_peak_status_counts": dict(same_peak_counts),
        "overview_png": str(overview),
        "review_queue_csv": str(queue_path),
        "review_queue_rows": len(queue),
        "hard_rule": "This checkpoint reviews candidate evidence before scientific gates. Approval never confirms identity or overrides failed raw-evidence gates.",
    }
    summary_path = args.out_dir / "identity_evidence_checkpoint_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
