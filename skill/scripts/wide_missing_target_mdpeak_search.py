from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path


def read_csv(path: Path, delimiter: str = ",") -> list[dict[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=delimiter))


def to_float(value: str | None, default: float | None = None) -> float | None:
    if value in (None, "", "null", "None", "NA", "N/A"):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def infer_polarity(path: Path) -> str:
    name = path.stem.upper()
    if "_POS_" in name:
        return "POS"
    if "_NEG_" in name:
        return "NEG"
    return ""


def collect_mdpeaks(items: list[str]) -> list[Path]:
    out: list[Path] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            out.extend(sorted(x for x in p.glob("*.mdpeak") if x.stat().st_size > 0))
        elif p.is_file() and p.suffix.lower() == ".mdpeak" and p.stat().st_size > 0:
            out.append(p)
    return out


def split_mz_list(text: str | None) -> list[float]:
    values = []
    for token in re.split(r"[;,\s]+", text or ""):
        token = token.strip()
        if not token:
            continue
        if ":" in token:
            token = token.split(":", 1)[0]
        value = to_float(token)
        if value is not None:
            values.append(value)
    return values


def split_fragment_pairs(text: str | None) -> list[tuple[float, float]]:
    pairs = []
    for token in re.split(r"[;,\s]+", text or ""):
        token = token.strip()
        if not token:
            continue
        if ":" in token:
            mz_text, intensity_text = token.split(":", 1)
            mz = to_float(mz_text)
            intensity = to_float(intensity_text, 0.0)
            if mz is not None:
                pairs.append((mz, intensity or 0.0))
        else:
            mz = to_float(token)
            if mz is not None:
                pairs.append((mz, 0.0))
    return pairs


def match_fragments(observed: list[tuple[float, float]], diagnostics: list[float], tol: float) -> str:
    hits = []
    for diag in diagnostics:
        best = None
        for mz, intensity in observed:
            delta = abs(mz - diag)
            if delta <= tol and (best is None or delta < best[0]):
                best = (delta, mz, intensity)
        if best:
            hits.append(f"{diag:g}->{best[1]:.4f}:{best[2]:.0f}")
    return "; ".join(hits)


def top_ms2(text: str | None, limit: int = 12) -> str:
    pairs = split_fragment_pairs(text)
    pairs.sort(key=lambda item: item[1], reverse=True)
    return "; ".join(f"{mz:.4f}:{intensity:.0f}" for mz, intensity in pairs[:limit])


def main() -> None:
    parser = argparse.ArgumentParser(description="Wide mdpeak search for missing paper targets.")
    parser.add_argument("--missing-targets", required=True)
    parser.add_argument("--mdpeak", nargs="+", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--ppm-levels", default="20,50,100")
    parser.add_argument("--fragment-tol", type=float, default=0.05)
    parser.add_argument("--top-n", type=int, default=10)
    args = parser.parse_args()

    ppm_levels = [float(x.strip()) for x in args.ppm_levels.split(",") if x.strip()]
    max_ppm = max(ppm_levels)
    targets = [
        r for r in read_csv(Path(args.missing_targets))
        if r.get("objective_call", "still_not_found") == "still_not_found"
    ]
    mdpeaks = collect_mdpeaks(args.mdpeak)
    peak_rows: list[tuple[Path, str, dict[str, str]]] = []
    for mdpeak in mdpeaks:
        polarity = infer_polarity(mdpeak)
        for row in read_csv(mdpeak, delimiter="\t"):
            peak_rows.append((mdpeak, polarity, row))

    evidence: list[dict[str, str]] = []
    summary: list[dict[str, str]] = []
    for target in targets:
        target_id = target.get("target_id", "")
        compound = target.get("paper_compound") or target.get("compound", "")
        polarity = target.get("polarity", "")
        target_mz = to_float(target.get("target_precursor_mz") or target.get("precursor_mz") or target.get("expected_mz"))
        diagnostics = split_mz_list(target.get("target_diagnostic_fragments") or target.get("diagnostic_fragments"))
        if target_mz is None:
            continue
        candidates = []
        for mdpeak, peak_polarity, peak in peak_rows:
            if polarity and peak_polarity and polarity != peak_polarity:
                continue
            mz = to_float(peak.get("Precursor m/z"))
            if mz is None:
                continue
            ppm = ppm_error(mz, target_mz)
            if abs(ppm) > max_ppm:
                continue
            ms2 = peak.get("MSMS spectrum", "")
            observed = split_fragment_pairs(ms2)
            frag_hits = match_fragments(observed, diagnostics, args.fragment_tol)
            area = to_float(peak.get("Area"), 0.0) or 0.0
            height = to_float(peak.get("Height"), 0.0) or 0.0
            candidates.append(
                {
                    "target_id": target_id,
                    "compound": compound,
                    "polarity": polarity,
                    "target_mz": f"{target_mz:.6f}",
                    "diagnostic_fragments": ";".join(f"{x:g}" for x in diagnostics),
                    "source_file": mdpeak.name,
                    "peak_id": peak.get("Peak ID", ""),
                    "rt_min": peak.get("RT (min)", ""),
                    "observed_mz": peak.get("Precursor m/z", ""),
                    "ppm_error": f"{ppm:.2f}",
                    "abs_ppm_error": f"{abs(ppm):.2f}",
                    "area": peak.get("Area", ""),
                    "height": peak.get("Height", ""),
                    "sn": peak.get("S/N", ""),
                    "adduct": peak.get("Adduct", ""),
                    "has_ms2": "yes" if observed else "no",
                    "diagnostic_hits": frag_hits,
                    "diagnostic_hit_count": str(len([x for x in frag_hits.split("; ") if x])),
                    "top_ms2": top_ms2(ms2),
                }
            )
        candidates.sort(
            key=lambda r: (
                int(r["diagnostic_hit_count"]),
                1 if r["has_ms2"] == "yes" else 0,
                -float(r["abs_ppm_error"]),
                to_float(r.get("area"), 0.0) or 0.0,
            ),
            reverse=True,
        )
        evidence.extend(candidates[: args.top_n])
        best_by_level = {}
        for level in ppm_levels:
            within = [c for c in candidates if float(c["abs_ppm_error"]) <= level]
            if within:
                best_by_level[int(level)] = within[0]
        if not candidates:
            call = "no_peak_within_max_ppm"
            reason = f"No mdpeak row within {max_ppm:g} ppm."
        else:
            best = candidates[0]
            if best["diagnostic_hit_count"] != "0":
                call = "possible_rescue_diagnostic_ms2"
                reason = "A wide-search candidate has diagnostic MS2 fragments; manual RT/isomer review required."
            elif best["has_ms2"] == "yes":
                call = "wide_ms1_with_nondiagnostic_ms2"
                reason = "A wide-search candidate exists but MS2 does not support the target."
            else:
                call = "wide_ms1_only"
                reason = "A wide-search candidate exists but no MS2 was exported."
        row = {
            "target_id": target_id,
            "compound": compound,
            "polarity": polarity,
            "target_mz": f"{target_mz:.6f}",
            "diagnostic_fragments": ";".join(f"{x:g}" for x in diagnostics),
            "review_call": call,
            "reason": reason,
            "candidate_count_within_max_ppm": str(len(candidates)),
        }
        for level in ppm_levels:
            best = best_by_level.get(int(level))
            prefix = f"best_{int(level)}ppm"
            row[f"{prefix}_source_file"] = best.get("source_file", "") if best else ""
            row[f"{prefix}_rt_min"] = best.get("rt_min", "") if best else ""
            row[f"{prefix}_observed_mz"] = best.get("observed_mz", "") if best else ""
            row[f"{prefix}_ppm_error"] = best.get("ppm_error", "") if best else ""
            row[f"{prefix}_has_ms2"] = best.get("has_ms2", "") if best else ""
            row[f"{prefix}_diagnostic_hits"] = best.get("diagnostic_hits", "") if best else ""
        summary.append(row)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence_fields = [
        "target_id", "compound", "polarity", "target_mz", "diagnostic_fragments", "source_file", "peak_id",
        "rt_min", "observed_mz", "ppm_error", "abs_ppm_error", "area", "height", "sn", "adduct",
        "has_ms2", "diagnostic_hit_count", "diagnostic_hits", "top_ms2",
    ]
    summary_fields = list(summary[0].keys()) if summary else ["target_id", "review_call"]
    with (out_dir / "wide_missing_target_mdpeak_evidence.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=evidence_fields)
        writer.writeheader()
        writer.writerows(evidence)
    with (out_dir / "wide_missing_target_mdpeak_summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=summary_fields)
        writer.writeheader()
        writer.writerows(summary)
    with (out_dir / "wide_missing_target_mdpeak_report.md").open("w", encoding="utf-8") as f:
        f.write("# Wide Missing Target mdpeak Search\n\n")
        f.write(f"- mdpeak files searched: {len(mdpeaks)}\n")
        f.write(f"- peak rows searched: {len(peak_rows)}\n")
        f.write(f"- missing targets searched: {len(targets)}\n")
        for call in sorted(set(r["review_call"] for r in summary)):
            f.write(f"- {call}: {sum(1 for r in summary if r['review_call'] == call)}\n")
        f.write("\n")
        for row in summary:
            f.write(f"- {row['target_id']} {row['compound']}: {row['review_call']} - {row['reason']}\n")
    print(f"Wrote {out_dir / 'wide_missing_target_mdpeak_summary.csv'} ({len(summary)} targets)")


if __name__ == "__main__":
    main()
