from __future__ import annotations

import argparse
import csv
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def to_float(value: str | None) -> float | None:
    try:
        return float(value or "")
    except ValueError:
        return None


def norm(text: str) -> str:
    return " ".join((text or "").lower().replace("-", " ").replace("_", " ").split())


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit whether old peak areas can be reproduced from current outputs.")
    parser.add_argument("--current", required=True, help="Current qualitative/feature CSV")
    parser.add_argument("--reference-old", help="Old/reference CSV with compound and peak area")
    parser.add_argument("--integration-metadata", help="CSV or text file describing software, smoothing, baseline, RT windows")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--max-median-error-pct", type=float, default=10.0)
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    current = read_csv(Path(args.current))
    old = read_csv(Path(args.reference_old)) if args.reference_old else []
    metadata_ok = bool(args.integration_metadata and Path(args.integration_metadata).exists() and Path(args.integration_metadata).stat().st_size > 0)

    rows = []
    if old:
        current_index = {}
        for row in current:
            name = row.get("candidate_name") or row.get("compound") or row.get("annotation") or ""
            area = to_float(row.get("max_area") or row.get("area") or row.get("cluster_max_area"))
            if name and area is not None:
                current_index.setdefault(norm(name), area)
        for row in old:
            name = row.get("compound") or row.get("candidate_name") or row.get("name") or ""
            old_area = to_float(row.get("peak_area") or row.get("area") or row.get("old_area"))
            cur_area = current_index.get(norm(name))
            if old_area is None or cur_area is None or old_area == 0:
                status = "not_comparable"
                error_pct = ""
            else:
                error = (cur_area - old_area) / old_area * 100.0
                error_pct = f"{error:.2f}"
                status = "pass" if abs(error) <= args.max_median_error_pct else "area_differs"
            rows.append({
                "compound": name,
                "old_area": "" if old_area is None else f"{old_area:.0f}",
                "current_area": "" if cur_area is None else f"{cur_area:.0f}",
                "area_error_pct": error_pct,
                "status": status,
            })

    comparable = [abs(to_float(r.get("area_error_pct")) or 0.0) for r in rows if r.get("area_error_pct")]
    median_error = sorted(comparable)[len(comparable) // 2] if comparable else None
    if not old:
        status = "blocked_no_reference_old_area_table"
    elif not metadata_ok:
        status = "blocked_no_integration_metadata"
    elif median_error is None:
        status = "blocked_no_comparable_rows"
    elif median_error <= args.max_median_error_pct:
        status = "reproducible_with_current_settings"
    else:
        status = "not_reproducible_with_current_settings"

    fields = ["compound", "old_area", "current_area", "area_error_pct", "status"]
    with (out_dir / "peak_area_reproducibility.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with (out_dir / "peak_area_reproducibility_report.md").open("w", encoding="utf-8") as f:
        f.write("# Peak Area Reproducibility Audit\n\n")
        f.write(f"- Status: {status}\n")
        f.write(f"- Current rows: {len(current)}\n")
        f.write(f"- Old/reference rows: {len(old)}\n")
        f.write(f"- Integration metadata supplied: {'yes' if metadata_ok else 'no'}\n")
        if median_error is not None:
            f.write(f"- Median absolute area error: {median_error:.2f}%\n")
        f.write("\nDo not promise zero-error reproduction unless the old integration software/settings and comparable reference peak areas are available and this audit passes.\n")
    print(f"Wrote {out_dir / 'peak_area_reproducibility_report.md'}")
    print(status)


if __name__ == "__main__":
    main()
