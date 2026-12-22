#!/usr/bin/env python
"""Build an auditable MS1-MS2 linkage checkpoint overview and review queue."""

from __future__ import annotations

import argparse
import csv
import heapq
import json
import math
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


PASS_STATUS = "linked_ms2"
REVIEW_STATUSES = {"ambiguous_ms2_link", "weak_ms2_link"}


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
    fields = list(rows[0]) if rows else ["review_priority", "feature_id", "mgf_link_status", "review_reason"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def risk_score(row: dict[str, str]) -> tuple[int, float]:
    status = first(row, ["mgf_link_status"])
    status_score = {"ambiguous_ms2_link": 4, "weak_ms2_link": 3, "no_ms2_link": 2, PASS_STATUS: 0}.get(status, 2)
    flags = first(row, ["mgf_link_flags"])
    flag_score = sum(
        token in flags
        for token in (
            "same_ms2_scan_linked_to_multiple_features",
            "off_peak",
            "outside_peak",
            "too_few_fragments",
            "replicate_ms2_conflict",
            "isolation_window",
        )
    )
    area = number(first(row, ["area", "height"]))
    return status_score * 10 + flag_score, area


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--link-audit", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-points", type=int, default=25000)
    parser.add_argument("--review-rows", type=int, default=500)
    args = parser.parse_args()

    rows = read_csv(args.link_audit)
    if not rows:
        raise SystemExit("blocked_missing_feature_ms2_link_rows")
    args.out_dir.mkdir(parents=True, exist_ok=True)

    status_counts = Counter(first(row, ["mgf_link_status"]) or "unknown" for row in rows)
    position_counts = Counter(first(row, ["ms2_position_in_peak"]) or "not_linked" for row in rows)
    linked = [row for row in rows if first(row, ["mgf_link_status"]) != "no_ms2_link"]
    review = [row for row in rows if first(row, ["mgf_link_status"]) in REVIEW_STATUSES]
    strict = [row for row in rows if first(row, ["mgf_link_status"]) == PASS_STATUS]

    rt_max = max((number(first(row, ["feature_rt_apex_min", "rt_apex_min", "rt_min"])) for row in rows), default=1.0)
    rt_max = max(1.0, rt_max)
    max_abs_ppm = max((abs(number(first(row, ["delta_mz_ppm", "linked_mgf_mz_error_ppm"]))) for row in linked), default=1.0)
    max_abs_ppm = max(1.0, min(max_abs_ppm, 50.0))
    points = heapq.nlargest(max(1, args.max_points), rows, key=lambda row: number(first(row, ["area", "height"])))

    width, height = 1900, 1080
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image, "RGBA")
    title_font = font(31, True)
    label_font = font(19, True)
    small_font = font(15)
    draw.text((56, 30), "MS1-MS2 linkage checkpoint", fill="#17212b", font=title_font)
    draw.text(
        (58, 78),
        f"features={len(rows):,}   strict links={len(strict):,}   review={len(review):,}   no MS2={status_counts.get('no_ms2_link', 0):,}",
        fill="#475467",
        font=small_font,
    )

    left, right = 90, width - 60
    top1, bottom1 = 150, 480
    top2, bottom2 = 595, height - 85
    plot_width = right - left
    colors = {
        PASS_STATUS: (6, 118, 71, 155),
        "weak_ms2_link": (181, 113, 8, 155),
        "ambiguous_ms2_link": (220, 90, 20, 165),
        "no_ms2_link": (180, 35, 24, 105),
    }

    draw.rectangle((left, top1, right, bottom1), fill="#f8fafc", outline="#d0d5dd", width=2)
    for row in points:
        rt = number(first(row, ["feature_rt_apex_min", "rt_apex_min", "rt_min"]))
        delta_rt = number(first(row, ["delta_rt_to_apex_min", "linked_mgf_rt_delta_min"]), math.nan)
        if not math.isfinite(delta_rt):
            continue
        delta_rt = max(-0.5, min(0.5, delta_rt))
        x = left + int(rt / rt_max * plot_width)
        y = bottom1 - int((delta_rt + 0.5) * (bottom1 - top1))
        color = colors.get(first(row, ["mgf_link_status"]), (71, 84, 103, 110))
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
    zero_y = bottom1 - int(0.5 * (bottom1 - top1))
    draw.line((left, zero_y, right, zero_y), fill="#98a2b3", width=1)
    draw.text((left, top1 - 31), "MS2 timing relative to chromatographic peak apex", fill="#344054", font=label_font)
    draw.text((left, bottom1 + 10), "Retention time (min); vertical axis is delta RT to apex (-0.5 to +0.5 min)", fill="#667085", font=small_font)

    draw.rectangle((left, top2, right, bottom2), fill="#f8fafc", outline="#d0d5dd", width=2)
    for row in points:
        if first(row, ["mgf_link_status"]) == "no_ms2_link":
            continue
        rt = number(first(row, ["feature_rt_apex_min", "rt_apex_min", "rt_min"]))
        ppm = max(-max_abs_ppm, min(max_abs_ppm, number(first(row, ["delta_mz_ppm", "linked_mgf_mz_error_ppm"]))))
        x = left + int(rt / rt_max * plot_width)
        y = bottom2 - int((ppm + max_abs_ppm) / (2 * max_abs_ppm) * (bottom2 - top2))
        color = colors.get(first(row, ["mgf_link_status"]), (71, 84, 103, 110))
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
    draw.text((left, top2 - 31), "Precursor mass error for linked MS2 scans", fill="#344054", font=label_font)
    draw.text((left, bottom2 + 10), f"Retention time (min); vertical axis is mass error (+/-{max_abs_ppm:.1f} ppm)", fill="#667085", font=small_font)

    legend_x = 720
    for index, label in enumerate((PASS_STATUS, "weak_ms2_link", "ambiguous_ms2_link", "no_ms2_link")):
        x = legend_x + index * 285
        y = 105
        draw.rectangle((x, y, x + 16, y + 16), fill=colors[label])
        draw.text((x + 23, y - 2), label, fill="#475467", font=small_font)

    overview = args.out_dir / "ms1_ms2_linkage_overview.png"
    image.save(overview, quality=94)

    ranked = sorted(rows, key=risk_score, reverse=True)[: max(1, args.review_rows)]
    queue: list[dict[str, str]] = []
    for row in ranked:
        status = first(row, ["mgf_link_status"]) or "unknown"
        flags = first(row, ["mgf_link_flags"])
        priority = "P1" if status in REVIEW_STATUSES else "P2" if status == "no_ms2_link" else "P3"
        queue.append(
            {
                "review_priority": priority,
                "feature_id": first(row, ["feature_id_audit", "feature_id"]),
                "feature_rt_apex_min": first(row, ["feature_rt_apex_min", "rt_apex_min", "rt_min"]),
                "feature_rt_start_min": first(row, ["feature_rt_start_min", "rt_start_min"]),
                "feature_rt_end_min": first(row, ["feature_rt_end_min", "rt_end_min"]),
                "feature_mz": first(row, ["feature_mz", "mz"]),
                "mgf_link_status": status,
                "ms2_scan_id": first(row, ["ms2_scan_id", "linked_mgf_scan"]),
                "ms2_rt_min": first(row, ["ms2_rt_min", "linked_mgf_rt_min"]),
                "delta_rt_to_apex_min": first(row, ["delta_rt_to_apex_min", "linked_mgf_rt_delta_min"]),
                "delta_mz_ppm": first(row, ["delta_mz_ppm", "linked_mgf_mz_error_ppm"]),
                "ms2_position_in_peak": first(row, ["ms2_position_in_peak"]),
                "linked_fragment_count": first(row, ["linked_mgf_fragment_count"]),
                "mgf_link_flags": flags,
                "review_reason": flags or ("no usable same-feature MS2" if status == "no_ms2_link" else "accepted strict link spot-check"),
            }
        )
    queue_path = args.out_dir / "ms1_ms2_linkage_review_queue.csv"
    write_csv(queue_path, queue)
    summary = {
        "status": "complete_ms1_ms2_linkage_checkpoint",
        "feature_rows": len(rows),
        "strict_link_rows": len(strict),
        "review_link_rows": len(review),
        "no_ms2_link_rows": status_counts.get("no_ms2_link", 0),
        "link_status_counts": dict(status_counts),
        "ms2_position_counts": dict(position_counts),
        "overview_png": str(overview),
        "review_queue_csv": str(queue_path),
        "review_queue_rows": len(queue),
        "hard_rule": "Approval accepts the deterministic linkage audit; it does not identify a compound or repair ambiguous links.",
    }
    summary_path = args.out_dir / "ms1_ms2_linkage_checkpoint_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
