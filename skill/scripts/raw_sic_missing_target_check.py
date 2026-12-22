from __future__ import annotations

import argparse
import csv
import re
import subprocess
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def to_float(value: str | None, default: float | None = None) -> float | None:
    try:
        return float(value or "")
    except ValueError:
        return default


def infer_polarity(path: Path) -> str:
    name = path.name.upper()
    if "_POS_" in name:
        return "POS"
    if "_NEG_" in name:
        return "NEG"
    return ""


def collect_raws(raw_dir: Path) -> list[Path]:
    return sorted(p for p in raw_dir.glob("*.wiff") if "_H2O" not in p.name.upper())


def parse_sic(path: Path) -> tuple[float, float, float, int]:
    if not path.exists():
        return 0.0, 0.0, 0.0, 0
    rows = []
    with path.open(encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = re.split(r"\t| +", line.strip())
            nums = [to_float(x) for x in parts if to_float(x) is not None]
            if len(nums) >= 2:
                rows.append((nums[0], nums[-1]))
    if not rows:
        return 0.0, 0.0, 0.0, 0
    max_rt, max_i = max(rows, key=lambda item: item[1])
    area = 0.0
    for (rt1, i1), (rt2, i2) in zip(rows, rows[1:]):
        if rt2 > rt1:
            area += (i1 + i2) * 0.5 * (rt2 - rt1)
    return max_i, max_rt, area, len(rows)


def find_sic_file(out_dir: Path, raw: Path, mz: float) -> Path | None:
    candidates = sorted(out_dir.glob(f"{raw.name}.sic*.txt")) + sorted(out_dir.glob(f"{raw.name}.sic*.tsv"))
    if not candidates:
        return None
    # The command writes one file per invocation in a fresh output directory.
    return max(candidates, key=lambda p: p.stat().st_mtime)


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract raw SIC traces for missing targets from WIFF files.")
    parser.add_argument("--missing-targets", required=True)
    parser.add_argument("--raw-dir", required=True)
    parser.add_argument("--msaccess", default="tools/msaccess.exe")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--ppm", type=float, default=20.0)
    parser.add_argument("--max-raws-per-polarity", type=int, default=0, help="0 means all")
    args = parser.parse_args()

    targets = [r for r in read_csv(Path(args.missing_targets)) if r.get("objective_call", "still_not_found") == "still_not_found"]
    raws_by_pol: dict[str, list[Path]] = {"POS": [], "NEG": []}
    for raw in collect_raws(Path(args.raw_dir)):
        pol = infer_polarity(raw)
        if pol in raws_by_pol:
            raws_by_pol[pol].append(raw)
    if args.max_raws_per_polarity > 0:
        for pol in list(raws_by_pol):
            raws_by_pol[pol] = raws_by_pol[pol][: args.max_raws_per_polarity]

    out_dir = Path(args.out_dir)
    traces_dir = out_dir / "sic_traces"
    traces_dir.mkdir(parents=True, exist_ok=True)
    msaccess = Path(args.msaccess)
    rows: list[dict[str, str]] = []
    for target in targets:
        target_mz = to_float(target.get("target_precursor_mz"))
        pol = target.get("polarity", "")
        if target_mz is None:
            continue
        target_out = traces_dir / f"{target.get('target_id', 'target')}_{pol}_{target_mz:.6f}".replace(":", "_")
        target_out.mkdir(parents=True, exist_ok=True)
        for raw in raws_by_pol.get(pol, []):
            cmd = [
                str(msaccess),
                str(raw),
                "-o",
                str(target_out),
                "--filter",
                "msLevel 1",
                "-x",
                f"sic mzCenter={target_mz:.6f} radius={args.ppm:g} radiusUnits=ppm delimiter=tab",
            ]
            result = subprocess.run(cmd, text=True, capture_output=True, timeout=120)
            sic_file = find_sic_file(target_out, raw, target_mz)
            max_i, max_rt, area, points = parse_sic(sic_file) if sic_file else (0.0, 0.0, 0.0, 0)
            rows.append(
                {
                    "target_id": target.get("target_id", ""),
                    "compound": target.get("paper_compound") or target.get("compound", ""),
                    "polarity": pol,
                    "target_mz": f"{target_mz:.6f}",
                    "raw_file": raw.name,
                    "sic_status": "ok" if result.returncode == 0 and sic_file else f"failed_exit_{result.returncode}",
                    "sic_points": str(points),
                    "sic_max_intensity": f"{max_i:.2f}",
                    "sic_max_rt_min": f"{max_rt:.4f}",
                    "sic_trapezoid_area": f"{area:.2f}",
                    "sic_file": str(sic_file or ""),
                    "stderr_tail": (result.stderr or "")[-200:],
                }
            )
    fields = [
        "target_id", "compound", "polarity", "target_mz", "raw_file", "sic_status", "sic_points",
        "sic_max_intensity", "sic_max_rt_min", "sic_trapezoid_area", "sic_file", "stderr_tail",
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "raw_sic_missing_target_all.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = []
    for target in targets:
        tid = target.get("target_id", "")
        hits = [r for r in rows if r["target_id"] == tid and r["sic_status"] == "ok"]
        if not hits:
            continue
        best = max(hits, key=lambda r: to_float(r["sic_max_intensity"], 0.0) or 0.0)
        summary.append({**{k: target.get(k, "") for k in ["target_id", "paper_compound", "polarity", "target_precursor_mz"]}, **best})
    with (out_dir / "raw_sic_missing_target_summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
        fieldnames = fields + ["paper_compound", "target_precursor_mz"]
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(fieldnames)))
        writer.writeheader()
        writer.writerows(summary)
    with (out_dir / "raw_sic_missing_target_report.md").open("w", encoding="utf-8") as f:
        f.write("# Raw SIC Missing Target Check\n\n")
        f.write(f"- Targets: {len(targets)}\n")
        f.write(f"- Raw WIFF files used: POS={len(raws_by_pol['POS'])}, NEG={len(raws_by_pol['NEG'])}\n")
        f.write(f"- SIC ppm radius: {args.ppm:g}\n")
        for row in summary:
            f.write(f"- {row['target_id']} {row['compound']}: max {row['sic_max_intensity']} at {row['sic_max_rt_min']} min in {row['raw_file']}\n")
    print(f"Wrote {out_dir / 'raw_sic_missing_target_summary.csv'} ({len(summary)} targets)")


if __name__ == "__main__":
    main()
