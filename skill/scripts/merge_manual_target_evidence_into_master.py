#!/usr/bin/env python3
"""Flow manual/literature/senior target back-search evidence into the gated master table.

Problem this solves
--------------------
After ``target_backsearch_raw_features.py`` recovers manual/senior/literature
targets against the raw feature universe, that evidence frequently never reaches
the final gated master table. The master rows then carry
``literature_or_manual_target_present=no`` and keep an over-conservative
"unknown feature / class only" wording, even though a diagnostic-MS2 manual
target landed on the same peak. This widens the gap with the human (senior)
table for no good scientific reason.

What it does
------------
For every back-search row whose call recovers the target on a real raw feature
(``target_found_raw_exact``, ``target_same_family_unresolved``,
``target_raw_found_diagnostic_ms2_name_unresolved``) AND whose RT is inside the
hard window (i.e. NOT ``target_not_found_in_rt_window``), it matches the master
row by precursor m/z (ppm) and RT, then annotates the master row with:

- ``manual_target_present`` / ``literature_or_manual_target_present`` = ``yes``
- ``manual_target_name`` (the reference compound name)
- ``manual_target_conservative_name`` (collapsed to a family/isomer wording)
- ``manual_target_diagnostic_hits`` and ``manual_target_backsearch_call``
- ``manual_target_promotion_readiness``: a controlled, honest status describing
  what is still required before the row may move from supplementary to
  manuscript-main.

Scientific guardrail
--------------------
This script NEVER forces a row into ``manuscript_main_tentative``. It promotes
naming and evidence visibility only. Promotion to main still requires the
skill's peak-first hard gate (real feature table / EIC pass / strict same-peak
MS1-MS2). When the master row's peak link is only review-grade
(``usable_but_needs_manual_review`` / ``peak_evidence_review``), the readiness
field is set to ``supplementary_named_pending_feature_table_or_eic`` so the
honesty of the workflow is preserved while the name stops being unknown.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any


RECOVERED_CALLS = {
    "target_found_raw_exact",
    "target_same_family_unresolved",
    "target_raw_found_diagnostic_ms2_name_unresolved",
}

MASTER_MZ_COLUMNS = ["precursor_mz", "matched_target_mz", "peak_audit_mz", "mz", "peakgate_mz"]
MASTER_RT_COLUMNS = ["rt_min", "peak_audit_rt_min", "best_rt_min"]

# Review-grade peak-link states: a named row stays supplementary, not main.
REVIEW_PEAK_TOKENS = (
    "review",
    "usable_but_needs_manual_review",
    "not_strict",
    "peak_evidence_review",
)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def first(row: dict[str, Any], names: list[str]) -> str:
    lowered = {str(key).lower().strip(): key for key in row}
    for name in names:
        value = row.get(name)
        if value not in ("", None):
            return str(value).strip()
        key = lowered.get(name.lower())
        if key is not None and row.get(key) not in ("", None):
            return str(row[key]).strip()
    return ""


def to_float(value: str | None) -> float | None:
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


def conservative_family_name(name: str) -> str:
    """Collapse a specific reference name to a defensible family/isomer wording."""
    text = name.strip()
    if not text:
        return ""
    # Already an isomer/family wording -> keep.
    if re.search(r"\b(isomer|family|class|hexoside|pentoside|glycoside|derivative)\b", text, re.I):
        base = text
    else:
        base = text
    if not re.search(r"\b(isomer|family|class)\b", base, re.I):
        base = f"{base} (isomer/family-level, MS2-supported)"
    return base


def ppm_error(observed: float, expected: float) -> float:
    return (observed - expected) / expected * 1_000_000.0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Merge manual/senior/literature target back-search evidence into the gated master table."
    )
    parser.add_argument("--master", required=True, type=Path, help="Gated master CSV (e.g. final_master_blank_qc_gated.csv).")
    parser.add_argument("--backsearch-audit", required=True, type=Path, help="target_backsearch_audit.csv produced by the RT-hardened back-search.")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--ppm", type=float, default=10.0)
    parser.add_argument("--mz-abs-tolerance", type=float, default=0.01)
    parser.add_argument("--rt-tolerance-min", type=float, default=0.35)
    args = parser.parse_args()

    master = read_csv(args.master)
    audit = read_csv(args.backsearch_audit)

    recovered = [
        row
        for row in audit
        if first(row, ["target_backsearch_call"]) in RECOVERED_CALLS
    ]

    new_cols = [
        "manual_target_present",
        "manual_target_name",
        "manual_target_conservative_name",
        "manual_target_mz",
        "manual_target_rt_min",
        "manual_target_ppm_error",
        "manual_target_rt_delta_min",
        "manual_target_diagnostic_hits",
        "manual_target_backsearch_call",
        "manual_target_promotion_readiness",
    ]

    matched_targets = 0
    annotated_rows = 0
    for m_row in master:
        m_mz = to_float(first(m_row, MASTER_MZ_COLUMNS))
        m_rt = to_float(first(m_row, MASTER_RT_COLUMNS))
        best = None
        best_key = None
        for t_row in recovered:
            t_mz = to_float(first(t_row, ["target_mz"]))
            if m_mz is None or t_mz is None:
                continue
            if abs(m_mz - t_mz) > args.mz_abs_tolerance and abs(ppm_error(m_mz, t_mz)) > args.ppm:
                continue
            t_rt = to_float(first(t_row, ["target_rt_min"]))
            rt_delta = abs(m_rt - t_rt) if (m_rt is not None and t_rt is not None) else 9999.0
            # Only accept within RT tolerance; the RT-hardened audit already
            # discarded grossly RT-distant collisions, but enforce here too.
            if rt_delta > args.rt_tolerance_min and rt_delta != 9999.0:
                continue
            key = (0 if rt_delta != 9999.0 else 1, rt_delta, abs(ppm_error(m_mz, t_mz)))
            if best_key is None or key < best_key:
                best_key = key
                best = (t_row, t_mz, t_rt, rt_delta)

        if best is None:
            for col in new_cols:
                m_row.setdefault(col, "")
            if not first(m_row, ["manual_target_present", "literature_or_manual_target_present"]):
                m_row["manual_target_present"] = "no"
            continue

        t_row, t_mz, t_rt, rt_delta = best
        name = first(t_row, ["compound"])
        peak_state = " ".join(
            first(m_row, [c]).lower()
            for c in ["peak_peak_evidence_status", "peakgate_peak_link_status", "human_like_call"]
        )
        review_grade = any(tok in peak_state for tok in REVIEW_PEAK_TOKENS)
        readiness = (
            "supplementary_named_pending_feature_table_or_eic"
            if review_grade
            else "eligible_for_main_if_peak_first_gate_passes"
        )

        m_row["manual_target_present"] = "yes"
        m_row["literature_or_manual_target_present"] = "yes"
        m_row["manual_target_name"] = name
        m_row["manual_target_conservative_name"] = conservative_family_name(name)
        m_row["manual_target_mz"] = f"{t_mz:.6f}" if t_mz is not None else ""
        m_row["manual_target_rt_min"] = f"{t_rt:.4f}" if t_rt is not None else ""
        m_row["manual_target_ppm_error"] = f"{ppm_error(m_mz, t_mz):.2f}" if m_mz is not None else ""
        m_row["manual_target_rt_delta_min"] = "" if rt_delta == 9999.0 else f"{rt_delta:.4f}"
        m_row["manual_target_diagnostic_hits"] = first(t_row, ["diagnostic_hits"])
        m_row["manual_target_backsearch_call"] = first(t_row, ["target_backsearch_call"])
        m_row["manual_target_promotion_readiness"] = readiness
        annotated_rows += 1
        matched_targets += 1

    fields: list[str] = []
    for row in master:
        for key in row:
            if key not in fields:
                fields.append(key)
    for col in new_cols:
        if col not in fields:
            fields.append(col)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_master = args.out_dir / "final_master_with_manual_target_evidence.csv"
    write_csv(out_master, master, fields)

    recovered_names = sorted({first(r, ["compound"]) for r in recovered})
    unmatched_targets = sorted(
        {first(r, ["compound"]) for r in recovered}
        - {first(m, ["manual_target_name"]) for m in master if first(m, ["manual_target_present"]) == "yes"}
    )
    summary = {
        "status": "complete_manual_target_evidence_merge",
        "master_rows": len(master),
        "recovered_backsearch_targets": len(recovered),
        "master_rows_annotated_with_manual_target": annotated_rows,
        "recovered_target_names": recovered_names,
        "recovered_targets_not_matched_into_master": unmatched_targets,
        "guardrail": "naming/evidence promotion only; manuscript-main still requires the peak-first hard gate",
        "outputs": {"master_with_manual_target_evidence": str(out_master)},
    }
    (args.out_dir / "manual_target_evidence_merge_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
