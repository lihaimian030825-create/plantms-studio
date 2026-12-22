from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path


def parse_target_dir_name(name: str) -> tuple[str, str, str]:
    parts = name.split("_")
    if len(parts) >= 3:
        return parts[0], parts[1], parts[2]
    return name, "", ""


def to_float(value: str | None, default: float = 0.0) -> float:
    try:
        return float(value or default)
    except ValueError:
        return default


def parse_sic_file(path: Path) -> tuple[float, float, float, int]:
    points: list[tuple[float, float]] = []
    with path.open(encoding="utf-8", errors="ignore") as f:
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 8:
                rt = to_float(parts[5])
                intensity = to_float(parts[-1])
                points.append((rt, intensity))
    if not points:
        return 0.0, 0.0, 0.0, 0
    max_rt, max_i = max(points, key=lambda x: x[1])
    area = 0.0
    # Collapse duplicated RT rows by summing intensities first.
    by_rt: dict[float, float] = {}
    for rt, intensity in points:
        by_rt[rt] = by_rt.get(rt, 0.0) + intensity
    collapsed = sorted(by_rt.items())
    for (rt1, i1), (rt2, i2) in zip(collapsed, collapsed[1:]):
        if rt2 > rt1:
            area += (i1 + i2) * 0.5 * (rt2 - rt1)
    max_rt, max_i = max(collapsed, key=lambda x: x[1])
    return max_i, max_rt, area, len(collapsed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize existing msaccess SIC outputs.")
    parser.add_argument("--sic-root", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    rows = []
    for target_dir in sorted(Path(args.sic_root).iterdir()):
        if not target_dir.is_dir():
            continue
        target_id, polarity, target_mz = parse_target_dir_name(target_dir.name)
        for path in sorted(target_dir.glob("*.sic.*")):
            max_i, max_rt, area, points = parse_sic_file(path)
            raw_name = re.sub(r"\.sic\..*$", "", path.name)
            rows.append(
                {
                    "target_id": target_id,
                    "polarity": polarity,
                    "target_mz": target_mz,
                    "raw_file": raw_name,
                    "sic_file": str(path),
                    "sic_points": str(points),
                    "sic_max_intensity": f"{max_i:.2f}",
                    "sic_max_rt_min": f"{max_rt:.4f}",
                    "sic_trapezoid_area": f"{area:.2f}",
                }
            )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fields = [
        "target_id", "polarity", "target_mz", "raw_file", "sic_points",
        "sic_max_intensity", "sic_max_rt_min", "sic_trapezoid_area", "sic_file",
    ]
    with (out_dir / "raw_sic_existing_all.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = []
    for target_id in sorted(set(r["target_id"] for r in rows)):
        hits = [r for r in rows if r["target_id"] == target_id]
        if not hits:
            continue
        best = max(hits, key=lambda r: to_float(r["sic_max_intensity"]))
        summary.append(best)
    with (out_dir / "raw_sic_existing_summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(summary)
    with (out_dir / "raw_sic_existing_report.md").open("w", encoding="utf-8") as f:
        f.write("# Existing Raw SIC Summary\n\n")
        f.write(f"- SIC files parsed: {len(rows)}\n")
        for row in summary:
            f.write(f"- {row['target_id']} {row['target_mz']}: max {row['sic_max_intensity']} at {row['sic_max_rt_min']} min in {row['raw_file']}\n")
    print(f"Wrote {out_dir / 'raw_sic_existing_summary.csv'} ({len(summary)} targets)")


if __name__ == "__main__":
    main()
