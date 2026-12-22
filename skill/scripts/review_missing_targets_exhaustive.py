from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def to_float(value: str | None, default: float | None = 0.0) -> float | None:
    if value in (None, "", "NA", "N/A"):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def parse_diag(text: str) -> list[float]:
    vals = []
    for token in re.split(r"[;\s,]+", text or ""):
        mz = to_float(token, None)
        if mz is not None:
            vals.append(mz)
    return vals


def parse_fragments(text: str) -> list[float]:
    out = []
    for token in re.split(r"[;\s]+", text or ""):
        if ":" in token:
            token = token.split(":", 1)[0]
        mz = to_float(token, None)
        if mz is not None:
            out.append(mz)
    return out


def has_diag(fragments: list[float], diagnostics: list[float], tol: float) -> tuple[bool, str]:
    hits = []
    for diag in diagnostics:
        for frag in fragments:
            if abs(frag - diag) <= tol:
                hits.append(f"{diag:g}->{frag:.4f}")
                break
    return bool(hits), "; ".join(hits)


def main() -> None:
    parser = argparse.ArgumentParser(description="Exhaustively review targets that were not found in strict paper comparison.")
    parser.add_argument("--missing-targets", required=True, help="CSV with still_not_found targets or full paper gap table")
    parser.add_argument("--discovery-summary", required=True, help="fruit_discovery_summary.csv")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--ppm", type=float, default=20.0)
    parser.add_argument("--fragment-tol", type=float, default=0.05)
    parser.add_argument("--top-candidates", type=int, default=8)
    args = parser.parse_args()

    targets = [r for r in read_csv(Path(args.missing_targets)) if r.get("objective_call", "still_not_found") == "still_not_found"]
    features = read_csv(Path(args.discovery_summary))
    rows: list[dict[str, str]] = []

    for target in targets:
        tmz = to_float(target.get("target_precursor_mz") or target.get("precursor_mz") or target.get("expected_mz"), None)
        diagnostics = parse_diag(target.get("target_diagnostic_fragments") or target.get("diagnostic_fragments", ""))
        if tmz is None:
            rows.append({
                "target_id": target.get("target_id", ""),
                "compound": target.get("paper_compound") or target.get("compound", ""),
                "review_call": "target_mz_missing",
                "reason": "target precursor m/z not available",
            })
            continue
        candidates = []
        for feat in features:
            if target.get("polarity") and feat.get("polarity") and target.get("polarity") != feat.get("polarity"):
                continue
            fmz = to_float(feat.get("precursor_mz"), None)
            if fmz is None:
                continue
            err = ppm_error(fmz, tmz)
            if abs(err) <= args.ppm:
                frags = parse_fragments(feat.get("top_ms2_fragments", ""))
                diag_ok, diag_hits = has_diag(frags, diagnostics, args.fragment_tol)
                candidates.append((diag_ok, abs(err), to_float(feat.get("cluster_max_area") or feat.get("area"), 0.0) or 0.0, err, feat, diag_hits, bool(frags)))
        candidates.sort(key=lambda item: (not item[0], item[1], -item[2]))

        if not candidates:
            rows.append({
                "target_id": target.get("target_id", ""),
                "compound": target.get("paper_compound") or target.get("compound", ""),
                "polarity": target.get("polarity", ""),
                "target_mz": f"{tmz:.6f}",
                "diagnostic_fragments": ";".join(f"{x:g}" for x in diagnostics),
                "review_call": "no_ms1_peak_within_ppm",
                "reason": f"No discovery feature within {args.ppm:g} ppm in the processed peak table.",
                "candidate_count": "0",
            })
            continue

        best = candidates[0]
        diag_ok, abs_ppm, area, err, feat, diag_hits, has_ms2 = best
        if diag_ok:
            call = "candidate_with_diagnostic_ms2"
            reason = "A possible feature has target m/z and diagnostic MS2; manual RT/isomer review required."
        elif has_ms2:
            call = "ms1_peak_but_ms2_not_diagnostic"
            reason = "A feature exists near target m/z, but MS2 lacks required diagnostic fragments."
        else:
            call = "ms1_peak_no_ms2"
            reason = "A feature exists near target m/z, but no usable MS2 fragments were exported."

        rows.append({
            "target_id": target.get("target_id", ""),
            "compound": target.get("paper_compound") or target.get("compound", ""),
            "polarity": target.get("polarity", ""),
            "target_mz": f"{tmz:.6f}",
            "diagnostic_fragments": ";".join(f"{x:g}" for x in diagnostics),
            "review_call": call,
            "reason": reason,
            "candidate_count": str(len(candidates)),
            "best_source_file": feat.get("source_file", ""),
            "best_peak_id": feat.get("peak_id", ""),
            "best_rt_min": feat.get("rt_min", ""),
            "best_mz": feat.get("precursor_mz", ""),
            "best_ppm_error": f"{err:.2f}",
            "best_area": str(int(area)) if area else "",
            "diagnostic_hits": diag_hits,
            "best_top_ms2_fragments": feat.get("top_ms2_fragments", ""),
        })

    fields = [
        "target_id", "compound", "polarity", "target_mz", "diagnostic_fragments", "review_call",
        "reason", "candidate_count", "best_source_file", "best_peak_id", "best_rt_min", "best_mz",
        "best_ppm_error", "best_area", "diagnostic_hits", "best_top_ms2_fragments",
    ]
    out_dir = Path(args.out_dir)
    write_csv(out_dir / "missing_target_exhaustive_review.csv", rows, fields)
    with (out_dir / "missing_target_exhaustive_review.md").open("w", encoding="utf-8") as f:
        f.write("# Missing Target Exhaustive Review\n\n")
        for call in sorted(set(r.get("review_call", "") for r in rows)):
            f.write(f"- {call}: {sum(1 for r in rows if r.get('review_call') == call)}\n")
        f.write("\n")
        for row in rows:
            f.write(f"- {row.get('target_id')} {row.get('compound')}: {row.get('review_call')} - {row.get('reason')}\n")
    print(f"Wrote {out_dir / 'missing_target_exhaustive_review.csv'} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
