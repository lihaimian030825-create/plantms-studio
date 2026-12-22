#!/usr/bin/env python
"""Run MetFrag CL candidate ranking for selected LC-MS/MS feature rows.

The script keeps MetFrag input/output in an ASCII-only temporary folder because
some MetFrag/Java builds fail on non-ASCII Windows paths.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse
from pathlib import Path


COMMON_FORMULAS = {
    "quercetin rutinoside": "C27H30O16",
    "quercetin 3 rutinoside": "C27H30O16",
    "quercetin": "C15H10O7",
    "epigallocatechin gallate": "C22H18O11",
    "egcg": "C22H18O11",
    "catechin": "C15H14O6",
    "epicatechin": "C15H14O6",
    "rutin": "C27H30O16",
    "quercetin-3-rutinoside": "C27H30O16",
    "citric acid": "C6H8O7",
    "quinic acid": "C7H12O6",
    "chlorogenic acid": "C16H18O9",
    "caffeic acid": "C9H8O4",
    "gallic acid": "C7H6O5",
    "ellagic acid": "C14H6O8",
}


ELEMENT_MASSES = {
    "C": 12.0,
    "H": 1.00782503223,
    "N": 14.00307400443,
    "O": 15.99491461957,
    "P": 30.97376199842,
    "S": 31.9720711744,
    "Cl": 34.968852682,
}
PROTON_MASS = 1.007276466621


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def load_target_formulas(path: Path | None) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    if path and path.exists():
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
            for row in csv.DictReader(f):
                name = row.get("compound") or row.get("candidate_name") or row.get("name") or ""
                formula = row.get("formula") or row.get("MolecularFormula") or ""
                if name and formula:
                    entries.append((norm(name), formula.strip()))
                    for part in re.split(r"[/();,]", name):
                        if part.strip():
                            entries.append((norm(part), formula.strip()))
    for name, formula in COMMON_FORMULAS.items():
        entries.append((norm(name), formula))
    return sorted(set(entries), key=lambda x: len(x[0]), reverse=True)


def formula_mass(formula: str) -> float | None:
    total = 0.0
    pos = 0
    for m in re.finditer(r"([A-Z][a-z]?)(\d*)", formula or ""):
        if m.start() != pos:
            return None
        elem, count_s = m.groups()
        if elem not in ELEMENT_MASSES:
            return None
        total += ELEMENT_MASSES[elem] * int(count_s or "1")
        pos = m.end()
    return total if pos == len(formula or "") else None


def precursor_error_ppm(formula: str, row: dict[str, str]) -> float | None:
    mz_s = row.get("precursor_mz") or row.get("representative_mz") or row.get("input_mz") or ""
    try:
        observed = float(mz_s)
    except ValueError:
        return None
    neutral = formula_mass(formula)
    if neutral is None:
        return None
    pol = (row.get("polarity") or row.get("ion_mode") or "").upper()
    if pol.startswith("POS"):
        candidates = [neutral + PROTON_MASS, neutral]
    else:
        candidates = [neutral - PROTON_MASS]
    return min(abs((observed - expected) / expected * 1_000_000.0) for expected in candidates)


def formula_for(row: dict[str, str], formulas: list[tuple[str, str]]) -> tuple[str, str, str]:
    for key in ("formula", "MolecularFormula", "molecular_formula"):
        if row.get(key):
            formula = row[key].strip()
            err = precursor_error_ppm(formula, row)
            return formula, "input_formula", "" if err is None else f"{err:.2f}"
    hay = norm(" ".join(row.get(k, "") for k in ("candidate_name", "annotation", "evidence", "compound")))
    matches: list[tuple[float, int, str, str]] = []
    for name, formula in formulas:
        if name and (name in hay or hay in name):
            err = precursor_error_ppm(formula, row)
            if err is None:
                matches.append((999999.0, -len(name), formula, name))
            else:
                matches.append((err, -len(name), formula, name))
    if matches:
        err, _, formula, source_name = sorted(matches)[0]
        return formula, f"name_match:{source_name}", "" if err >= 999999.0 else f"{err:.2f}"
    return "", "", ""


def parse_peak_list(row: dict[str, str], max_peaks: int = 30) -> list[tuple[float, float]]:
    text = row.get("top_ms2_fragments") or row.get("matched_fragments") or row.get("fragments") or ""
    peaks: list[tuple[float, float]] = []
    for piece in re.split(r"[;\n]+", text):
        piece = piece.strip()
        if not piece:
            continue
        if ":" in piece:
            mz_s, inten_s = piece.split(":", 1)
        else:
            mz_s, inten_s = piece, "100"
        try:
            mz = float(mz_s.strip())
            inten = float(re.sub(r"[^0-9.eE+-]", "", inten_s) or "100")
        except ValueError:
            continue
        if mz > 0 and inten > 0:
            peaks.append((mz, inten))
    peaks = sorted(peaks, key=lambda x: x[1], reverse=True)[:max_peaks]
    return sorted(peaks)


def polarity_settings(row: dict[str, str]) -> tuple[str, str]:
    pol = (row.get("polarity") or row.get("ion_mode") or "").upper()
    if pol.startswith("POS"):
        return "True", "1"
    return "False", "-1"


def safe_name(text: str, fallback: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", text or "").strip("_")
    return s[:80] or fallback


def write_params(
    work: Path,
    sample_name: str,
    formula: str,
    row: dict[str, str],
    score_profile: str,
    candidate_limit: int,
) -> None:
    is_pos, ion_mode = polarity_settings(row)
    db = "ExtendedPubChem" if score_profile == "extended_pubchem" else "PubChem"
    scores = "FragmenterScore"
    weights = "1.0"
    if score_profile == "extended_pubchem":
        scores = "FragmenterScore,PubChemNumberPatents,PubChemNumberPubMedReferences"
        weights = "1.0,0.1,0.8"
    params = {
        "PeakListPath": (work / "peaks.txt").as_posix(),
        "MetFragDatabaseType": db,
        "NeutralPrecursorMolecularFormula": formula,
        "FragmentPeakMatchAbsoluteMassDeviation": "0.005",
        "FragmentPeakMatchRelativeMassDeviation": "15",
        "PrecursorIonMode": ion_mode,
        "IsPositiveIonMode": is_pos,
        "MetFragScoreTypes": scores,
        "MetFragScoreWeights": weights,
        "MetFragCandidateWriter": "CSV",
        "SampleName": sample_name,
        "ResultsPath": work.as_posix(),
        "MaximumTreeDepth": "3",
        "MetFragPreProcessingCandidateFilter": "UnconnectedCompoundFilter,IsotopeFilter",
        "MetFragPostProcessingCandidateFilter": "InChIKeyFilter",
        "NumberThreads": "2",
        "UseSmiles": "true",
    }
    if candidate_limit > 0:
        params["CandidateLimitWeb"] = str(candidate_limit)
    (work / "params.txt").write_text(
        "\n".join(f"{k} = {v}" for k, v in params.items()) + "\n",
        encoding="ascii",
    )


def run_metfrag(
    args: argparse.Namespace,
    run_dir: Path,
    sample: str,
    formula: str,
    row: dict[str, str],
    score_profile: str,
) -> tuple[dict[str, str], Path]:
    write_params(run_dir, sample, formula, row, score_profile, args.candidate_limit)
    log_path = run_dir / "metfrag_run.log"
    cmd = [str(args.java_exe), *proxy_java_args(args.proxy_url), "-jar", str(args.metfrag_jar), str(run_dir / "params.txt")]
    summary: dict[str, str] = {"score_profile_used": score_profile}
    try:
        proc = subprocess.run(cmd, cwd=Path.cwd(), text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=args.timeout_sec)
        log_path.write_text(proc.stdout, encoding="utf-8", errors="replace")
        summary["metfrag_returncode"] = str(proc.returncode)
    except subprocess.TimeoutExpired as e:
        log_path.write_text((e.stdout or "") + "\nTIMEOUT\n", encoding="utf-8", errors="replace")
        summary["metfrag_status"] = "timeout"
        return summary, log_path
    result_csv = run_dir / f"{sample}.csv"
    summary.update(read_top_result(result_csv, row.get("expected_pubchem_cid", "")))
    return summary, log_path


def read_top_result(csv_path: Path, expected_cid: str = "") -> dict[str, str]:
    if not csv_path.exists():
        return {"metfrag_status": "no_result_csv"}
    with csv_path.open(newline="", encoding="utf-8", errors="replace") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {"metfrag_status": "empty_result_csv"}
    top = rows[0]
    out = {
        "metfrag_status": "ok",
        "candidate_count": str(len(rows)),
        "top_identifier": top.get("Identifier", ""),
        "top_score": top.get("Score", ""),
        "top_formula": top.get("MolecularFormula", ""),
        "top_inchikey": top.get("InChIKey1", "") or top.get("InChIKey", ""),
        "top_no_explained_peaks": top.get("NoExplPeaks", ""),
        "top_explained_peaks": top.get("ExplPeaks", ""),
    }
    if expected_cid:
        for i, row in enumerate(rows, 1):
            if row.get("Identifier") == expected_cid:
                out["expected_cid_rank"] = str(i)
                out["expected_cid_score"] = row.get("Score", "")
                break
    return out


def proxy_java_args(proxy_url: str) -> list[str]:
    if not proxy_url:
        proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    if not proxy_url:
        return []
    parsed = urlparse(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
    if not parsed.hostname or not parsed.port:
        return []
    host, port = parsed.hostname, str(parsed.port)
    return [
        f"-Dhttp.proxyHost={host}",
        f"-Dhttp.proxyPort={port}",
        f"-Dhttps.proxyHost={host}",
        f"-Dhttps.proxyPort={port}",
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-table", required=True, type=Path)
    ap.add_argument("--target-library", type=Path)
    ap.add_argument("--metfrag-jar", default="tools/metfrag/MetFragCommandLine-2.6.11.jar", type=Path)
    ap.add_argument("--java-exe", default="tools/mzmine/runtime/bin/java.exe", type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--max-rows", type=int, default=10)
    ap.add_argument("--name-contains", default="")
    ap.add_argument("--score-profile", choices=["fragmenter", "extended_pubchem"], default="extended_pubchem")
    ap.add_argument("--candidate-limit", type=int, default=1000)
    ap.add_argument("--max-neutral-mass", type=float, default=550.0)
    ap.add_argument("--proxy-url", default="")
    ap.add_argument("--no-fallback-fragmenter", action="store_true")
    ap.add_argument("--timeout-sec", type=int, default=180)
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    formulas = load_target_formulas(args.target_library)
    with args.input_table.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        rows = list(csv.DictReader(f))

    summaries: list[dict[str, str]] = []
    selected = []
    name_filter = norm(args.name_contains)
    for row in rows:
        label = row.get("candidate_name") or row.get("annotation") or row.get("compound") or row.get("peak_id") or "feature"
        if name_filter and name_filter not in norm(label):
            continue
        selected.append((label, row))
        if len(selected) >= args.max_rows:
            break

    temp_root = Path(tempfile.gettempdir()) / "codex_metfrag_batch"
    temp_root.mkdir(parents=True, exist_ok=True)
    for idx, (label, row) in enumerate(selected, 1):
        sample = safe_name(f"{idx:03d}_{label}", f"feature_{idx:03d}")
        formula, formula_source, formula_ppm = formula_for(row, formulas)
        peaks = parse_peak_list(row)
        summary = {
            "input_label": label,
            "input_formula": formula,
            "input_formula_source": formula_source,
            "input_formula_precursor_error_ppm": formula_ppm,
            "input_polarity": row.get("polarity", ""),
            "input_rt_min": row.get("rt_min") or row.get("representative_rt_min", ""),
            "input_mz": row.get("precursor_mz") or row.get("representative_mz", ""),
            "input_peak_count": str(len(peaks)),
        }
        run_dir = temp_root / sample
        if run_dir.exists():
            shutil.rmtree(run_dir)
        run_dir.mkdir(parents=True)
        if not formula:
            summary["metfrag_status"] = "skipped_no_formula"
            summaries.append(summary)
            continue
        neutral_mass = formula_mass(formula)
        summary["input_neutral_mass"] = "" if neutral_mass is None else f"{neutral_mass:.6f}"
        if args.max_neutral_mass > 0 and neutral_mass is not None and neutral_mass > args.max_neutral_mass:
            summary["metfrag_status"] = "skipped_large_molecule_use_neutral_loss_or_library"
            summaries.append(summary)
            continue
        if len(peaks) < 3:
            summary["metfrag_status"] = "skipped_too_few_ms2_peaks"
            summaries.append(summary)
            continue
        with (run_dir / "peaks.txt").open("w", encoding="ascii") as f:
            for mz, inten in peaks:
                f.write(f"{mz:.6f} {inten:.6f}\n")
        run_summary, _ = run_metfrag(args, run_dir, sample, formula, row, args.score_profile)
        summary.update(run_summary)
        if (
            args.score_profile == "extended_pubchem"
            and not args.no_fallback_fragmenter
            and summary.get("metfrag_status") != "ok"
        ):
            fallback_dir = temp_root / f"{sample}_fragmenter_fallback"
            if fallback_dir.exists():
                shutil.rmtree(fallback_dir)
            shutil.copytree(run_dir, fallback_dir, ignore=shutil.ignore_patterns("*.csv", "metfrag_run.log", "params.txt"))
            fallback_summary, _ = run_metfrag(args, fallback_dir, sample, formula, row, "fragmenter")
            if fallback_summary.get("metfrag_status") == "ok":
                summary.update(fallback_summary)
                summary["metfrag_status"] = "ok_fallback_fragmenter"
                run_dir = fallback_dir
        dest = args.out_dir / sample
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(run_dir, dest)
        summary["result_dir"] = str(dest)
        summaries.append(summary)

    fieldnames = sorted({k for row in summaries for k in row})
    with (args.out_dir / "metfrag_candidate_ranking_summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(summaries)
    print(f"Wrote {args.out_dir / 'metfrag_candidate_ranking_summary.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
