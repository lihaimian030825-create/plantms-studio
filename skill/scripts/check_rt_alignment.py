from __future__ import annotations

import argparse
import csv
import statistics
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
    parser = argparse.ArgumentParser(description="Check RT alignment against standard/official RT anchors.")
    parser.add_argument("--observed", required=True, help="CSV with compound/candidate_name and representative_rt_min")
    parser.add_argument("--rt-library", help="CSV with compound, polarity, rt_min")
    parser.add_argument("--standard-runs", help="CSV with compound, polarity, standard_rt_min")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--warn-min", type=float, default=0.2)
    parser.add_argument("--fail-min", type=float, default=0.5)
    args = parser.parse_args()

    observed = read_csv(Path(args.observed))
    anchors = []
    if args.rt_library:
        for row in read_csv(Path(args.rt_library)):
            anchors.append({
                "compound": row.get("compound", ""),
                "polarity": row.get("polarity", ""),
                "reference_rt_min": row.get("rt_min", ""),
                "source": "rt_library",
            })
    if args.standard_runs:
        for row in read_csv(Path(args.standard_runs)):
            anchors.append({
                "compound": row.get("compound", ""),
                "polarity": row.get("polarity", ""),
                "reference_rt_min": row.get("standard_rt_min", ""),
                "source": "standard_run",
            })

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, str]] = []
    if not anchors:
        with (out_dir / "rt_alignment_report.md").open("w", encoding="utf-8") as f:
            f.write("# RT Alignment Report\n\n")
            f.write("No RT library or authentic standard RT anchors were supplied. RT cannot be used as strong cross-batch evidence.\n")
        with (out_dir / "rt_alignment_checks.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=["status", "reason"])
            writer.writeheader()
            writer.writerow({"status": "not_calibrated", "reason": "No RT anchors supplied"})
        print(f"Wrote {out_dir / 'rt_alignment_report.md'}")
        return

    observed_index = {}
    for row in observed:
        name = row.get("candidate_name") or row.get("compound") or row.get("paper_compound", "")
        key = (norm(name), row.get("polarity", ""))
        observed_index.setdefault(key, []).append(row)

    deltas = []
    for anchor in anchors:
        ref = to_float(anchor.get("reference_rt_min"))
        if ref is None:
            continue
        matches = observed_index.get((norm(anchor.get("compound", "")), anchor.get("polarity", ""))) or observed_index.get((norm(anchor.get("compound", "")), ""))
        if not matches:
            rows.append({**anchor, "observed_rt_min": "", "delta_min": "", "status": "anchor_not_observed", "note": "No matching observed candidate"})
            continue
        best = min(matches, key=lambda r: abs((to_float(r.get("representative_rt_min") or r.get("targeted_rt")) or 9999) - ref))
        obs = to_float(best.get("representative_rt_min") or best.get("targeted_rt"))
        if obs is None:
            continue
        delta = obs - ref
        deltas.append(delta)
        adelta = abs(delta)
        status = "pass"
        if adelta > args.fail_min:
            status = "fail"
        elif adelta > args.warn_min:
            status = "warn"
        rows.append({**anchor, "observed_rt_min": f"{obs:.3f}", "delta_min": f"{delta:.3f}", "status": status, "note": ""})

    fields = ["compound", "polarity", "reference_rt_min", "observed_rt_min", "delta_min", "status", "source", "note"]
    with (out_dir / "rt_alignment_checks.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with (out_dir / "rt_alignment_report.md").open("w", encoding="utf-8") as f:
        f.write("# RT Alignment Report\n\n")
        f.write(f"- RT anchors supplied: {len(anchors)}\n")
        f.write(f"- Anchors matched: {len(deltas)}\n")
        if deltas:
            f.write(f"- Median RT shift: {statistics.median(deltas):.3f} min\n")
            f.write(f"- Median absolute RT error: {statistics.median(abs(x) for x in deltas):.3f} min\n")
        f.write(f"- Fail rows: {sum(1 for r in rows if r.get('status') == 'fail')}\n")
        f.write(f"- Warn rows: {sum(1 for r in rows if r.get('status') == 'warn')}\n")
    print(f"Wrote {out_dir / 'rt_alignment_checks.csv'} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
