#!/usr/bin/env python
"""Render a bounded feature-detection review overview from a feature table."""

from __future__ import annotations

import argparse
import csv
import heapq
import json
import math
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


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
    candidates = [
        Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
    ]
    for path in candidates:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(rows[0]) if rows else [
        "review_priority", "feature_id", "rt_start_min", "rt_apex_min", "rt_end_min", "mz", "area", "peak_shape"
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a large feature-detection checkpoint image and review queue.")
    parser.add_argument("--feature-table", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--max-scatter-points", type=int, default=20000)
    parser.add_argument("--max-intervals", type=int, default=120)
    parser.add_argument("--review-rows", type=int, default=500)
    args = parser.parse_args()

    rows = read_csv(args.feature_table)
    if not rows:
        raise SystemExit("blocked_missing_feature_rows")
    args.out_dir.mkdir(parents=True, exist_ok=True)

    prepared: list[tuple[float, dict[str, str]]] = []
    status_counts: Counter[str] = Counter()
    detection_pass_counts: Counter[str] = Counter()
    rt_max = 0.0
    mz_min = float("inf")
    mz_max = 0.0
    for row in rows:
        rt = number(first(row, ["rt_apex_min", "rt_min", "feature_rt_apex_min", "feature_rt"]))
        mz = number(first(row, ["mz", "precursor_mz", "feature_mz"]))
        area = max(0.0, number(first(row, ["area", "height", "peak_area", "peak_height"])))
        prepared.append((area, row))
        status_counts[first(row, ["peak_shape"]).lower() or "unknown"] += 1
        detection_pass_counts[first(row, ["feature_detection_pass"]) or "unknown"] += 1
        rt_max = max(rt_max, rt)
        if mz > 0:
            mz_min = min(mz_min, mz)
            mz_max = max(mz_max, mz)
    if not math.isfinite(mz_min):
        mz_min = 0.0
    rt_max = max(rt_max, 1.0)
    mz_max = max(mz_max, mz_min + 1.0)

    scatter = heapq.nlargest(max(1, args.max_scatter_points), prepared, key=lambda item: item[0])
    intervals = heapq.nlargest(max(1, args.max_intervals), prepared, key=lambda item: item[0])
    review_source = heapq.nlargest(max(1, args.review_rows), prepared, key=lambda item: item[0])

    width, height = 1900, 1080
    image = Image.new("RGBA", (width, height), "white")
    draw = ImageDraw.Draw(image, "RGBA")
    title_font = font(31, bold=True)
    label_font = font(19, bold=True)
    small_font = font(15)
    draw.text((56, 32), "Feature detection checkpoint", fill="#17212b", font=title_font)
    summary_text = (
        f"features={len(rows):,}   pass={status_counts.get('pass', 0):,}   "
        f"review={status_counts.get('review', 0):,}   fail={status_counts.get('fail', 0):,}   "
        f"RT=0-{rt_max:.2f} min"
    )
    draw.text((58, 78), summary_text, fill="#475467", font=small_font)

    left, right = 90, width - 60
    trace_top, trace_bottom = 145, 450
    scatter_top, scatter_bottom = 560, height - 85
    plot_width = right - left

    bins = [0.0] * plot_width
    for area, row in prepared:
        rt = number(first(row, ["rt_apex_min", "rt_min", "feature_rt_apex_min", "feature_rt"]))
        x = min(plot_width - 1, max(0, int(rt / rt_max * (plot_width - 1))))
        bins[x] = max(bins[x], math.log1p(area))
    trace_peak = max(bins) or 1.0
    draw.rectangle((left, trace_top, right, trace_bottom), fill="#f8fafc", outline="#d0d5dd", width=2)
    for _area, row in intervals:
        start = number(first(row, ["rt_start_min", "feature_rt_start_min", "rt_min"]))
        end = number(first(row, ["rt_end_min", "feature_rt_end_min", "rt_min"]))
        x1 = left + int(max(0.0, min(rt_max, start)) / rt_max * plot_width)
        x2 = left + int(max(0.0, min(rt_max, end)) / rt_max * plot_width)
        draw.rectangle(
            (x1, trace_top + 4, max(x1 + 1, x2), trace_top + 17),
            fill=(15, 118, 110, 95),
            outline=(15, 95, 88, 150),
        )
    points: list[tuple[int, int]] = []
    for index, value in enumerate(bins):
        x = left + index
        y = trace_bottom - int(value / trace_peak * (trace_bottom - trace_top - 18))
        points.append((x, y))
    if len(points) > 1:
        draw.line(points, fill="#0f766e", width=2)
    for tick in range(0, 7):
        tick_rt = rt_max * tick / 6
        x = left + int(plot_width * tick / 6)
        draw.line((x, trace_bottom - 5, x, trace_bottom + 5), fill="#98a2b3", width=1)
        draw.text((x - 18, trace_bottom + 9), f"{tick_rt:.1f}", fill="#667085", font=small_font)
    draw.text((left, trace_top - 31), "Peak-intensity envelope with top feature intervals", fill="#344054", font=label_font)
    draw.text((left + plot_width // 2 - 70, trace_bottom + 34), "Retention time (min)", fill="#667085", font=small_font)

    draw.rectangle((left, scatter_top, right, scatter_bottom), fill="#f8fafc", outline="#d0d5dd", width=2)
    colors = {"pass": (6, 118, 71, 145), "review": (181, 113, 8, 145), "fail": (180, 35, 24, 115)}
    for area, row in reversed(scatter):
        rt = number(first(row, ["rt_apex_min", "rt_min", "feature_rt_apex_min", "feature_rt"]))
        mz = number(first(row, ["mz", "precursor_mz", "feature_mz"]))
        x = left + int(rt / rt_max * plot_width)
        y = scatter_bottom - int((mz - mz_min) / (mz_max - mz_min) * (scatter_bottom - scatter_top))
        radius = max(1, min(5, int(math.log10(max(area, 1.0)))))
        color = colors.get(first(row, ["peak_shape"]).lower(), (71, 84, 103, 100))
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    draw.text((left, scatter_top - 31), "RT-m/z feature map (largest features shown)", fill="#344054", font=label_font)
    draw.text((left, scatter_bottom + 10), f"m/z range {mz_min:.1f}-{mz_max:.1f}", fill="#667085", font=small_font)
    legend_x = right - 350
    for index, (label, color) in enumerate(
        (("pass", colors["pass"]), ("review", colors["review"]), ("fail", colors["fail"]))
    ):
        y = 102 + index * 24
        draw.rectangle((legend_x, y, legend_x + 16, y + 16), fill=color)
        draw.text((legend_x + 23, y - 2), label, fill="#475467", font=small_font)

    overview_path = args.out_dir / "feature_detection_overview.png"
    image.convert("RGB").save(overview_path, quality=94)

    review_rows: list[dict[str, str]] = []
    for area, row in review_source:
        shape = first(row, ["peak_shape"]).lower() or "unknown"
        flags = first(row, ["peak_shape_flags"])
        priority = "P1" if shape in {"review", "fail"} else "P2"
        reason = flags or ("large accepted feature; verify boundaries" if shape == "pass" else "peak shape unavailable")
        review_rows.append(
            {
                "review_priority": priority,
                "feature_id": first(row, ["feature_id", "feature_id_audit"]),
                "rt_start_min": first(row, ["rt_start_min", "feature_rt_start_min"]),
                "rt_apex_min": first(row, ["rt_apex_min", "rt_min", "feature_rt_apex_min"]),
                "rt_end_min": first(row, ["rt_end_min", "feature_rt_end_min"]),
                "mz": first(row, ["mz", "precursor_mz", "feature_mz"]),
                "area": f"{area:.6g}",
                "peak_shape": shape,
                "peak_shape_flags": flags,
                "feature_detection_pass": first(row, ["feature_detection_pass"]),
                "review_reason": reason,
            }
        )
    queue_path = args.out_dir / "feature_detection_review_queue.csv"
    write_csv(queue_path, review_rows)
    summary = {
        "status": "complete_feature_detection_checkpoint",
        "feature_rows": len(rows),
        "peak_shape_status_counts": dict(status_counts),
        "feature_detection_pass_counts": dict(detection_pass_counts),
        "rt_range_min": [0.0, rt_max],
        "mz_range": [mz_min, mz_max],
        "overview_png": str(overview_path),
        "review_queue_csv": str(queue_path),
        "review_queue_rows": len(review_rows),
        "hard_rule": "Checkpoint approval accepts the feature table for downstream linkage; it never confirms compound identities.",
    }
    (args.out_dir / "feature_detection_checkpoint_summary.json").write_text(
        json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
