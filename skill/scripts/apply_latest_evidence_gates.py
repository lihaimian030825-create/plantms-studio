#!/usr/bin/env python
"""Apply current qualitative evidence gates to candidate audit rows."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill
except Exception:  # pragma: no cover
    openpyxl = None


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path or not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def to_float(value: str | None, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except Exception:
        return default


def index_mgf(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out = {}
    for row in rows:
        peak = row.get("peak_id") or row.get("Feature ID") or ""
        if peak:
            out[peak] = row
    return out


def index_feature_rows(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out = {}
    for row in rows:
        for key in ("Feature ID", "feature_id", "Sample Feature ID", "peak_id", "Peak"):
            value = row.get(key)
            if value:
                out[value] = row
    return out


def load_sirius_status(path: Path | None) -> tuple[str, str]:
    if not path or not path.exists():
        return "not_run", "SIRIUS preflight not supplied."
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return "not_usable", f"Could not read SIRIUS preflight: {exc}"
    return ("usable" if data.get("usable") else "not_usable", data.get("reason", ""))


def decide(row: dict[str, str]) -> tuple[str, str]:
    audit_tier = row.get("Audit tier", "")
    original_action = row.get("Final action", "")
    mgf_quality = row.get("mgf_quality", "")
    best_cos = to_float(row.get("Best public library cosine"), 0.0)
    shared = to_float(row.get("Best public library shared bins"), 0.0)
    pubchem_status = row.get("PubChem MS status", "")
    audit_score = to_float(row.get("Audit score"), 0.0)
    adduct_gate = row.get("adduct_gate", "")
    identity_status = row.get("identity_consistency_status", "")
    limitations = []

    if adduct_gate in {"conflict_opposite_polarity_adduct", "conflict_no_plausible_adduct"}:
        limitations.append(row.get("adduct_gate_note") or "Precursor/adduct/polarity conflict")
        if audit_score >= 55:
            return "supplementary_high_priority_review", "; ".join(limitations + ["blocked from main table"])
        return "do_not_report_without_more_evidence", "; ".join(limitations)
    if adduct_gate == "review_precursor_adduct_borderline":
        limitations.append(row.get("adduct_gate_note") or "Borderline precursor/adduct match")
    if identity_status in {"ms1_ms2_conflict_demote", "review_name_formula_level_conflict"}:
        limitations.append(row.get("identity_problems") or f"identity_consistency_status={identity_status}")
        return "supplementary_high_priority_review", "; ".join(limitations + ["blocked from main table by MS1/MS2 identity audit"])
    if identity_status in {"review_insufficient_rule_or_borderline"}:
        limitations.append(row.get("identity_problems") or f"identity_consistency_status={identity_status}")

    strong_extra = (
        best_cos >= 0.70
        and shared >= 3
        and "has_mass_spectrometry" in pubchem_status
    )

    if "do_not_report" in audit_tier:
        limitations.append("Previous audit tier is do-not-report before more evidence")
        return "do_not_report_without_more_evidence", "; ".join(limitations)

    if mgf_quality == "D_do_not_report_from_mgf_alone":
        limitations.append("MGF quality D; cannot report from MGF alone")
        if not strong_extra:
            return "do_not_report_without_more_evidence", "; ".join(limitations)
    elif mgf_quality == "C_review_only":
        limitations.append("MGF quality C; requires external support/manual EIC review")

    if row.get("sirius_status") != "usable":
        limitations.append("SIRIUS/CSI/CANOPUS not used in this rerun")
    if row.get("q1_literature_status") != "accepted":
        limitations.append("Q1 literature support not added")

    if audit_tier == "main_candidate_after_audit" and audit_score >= 75:
        if mgf_quality in {"A_high_mgf_confidence", "B_usable_with_support"} or strong_extra:
            return "manuscript_main_tentative", "; ".join(limitations + ["main table allowed as tentative, not Level 1"])
        return "supplementary_high_priority_review", "; ".join(limitations)

    if "do_not_report" in original_action or "暂不报告" in original_action:
        return "do_not_report_without_more_evidence", "; ".join(limitations)

    if audit_score >= 55:
        return "supplementary_high_priority_review", "; ".join(limitations)
    return "supplementary_low_priority_review", "; ".join(limitations)


def write_xlsx(path: Path, sheets: dict[str, list[dict[str, str]]], fieldnames: list[str]) -> None:
    if openpyxl is None:
        return
    wb = openpyxl.Workbook()
    default = wb.active
    wb.remove(default)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name[:31])
        ws.append(fieldnames)
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
        for row in rows:
            ws.append([row.get(field, "") for field in fieldnames])
        ws.freeze_panes = "A2"
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col[:100])
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 2, 10), 45)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply latest LC-MS/MS evidence gates.")
    parser.add_argument("--audit-all", required=True)
    parser.add_argument("--mgf-scored", required=True)
    parser.add_argument("--sirius-preflight")
    parser.add_argument("--q1-literature-accepted")
    parser.add_argument("--adduct-audit")
    parser.add_argument("--identity-audit")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--prefix", default="latest")
    args = parser.parse_args()

    audit_rows = read_csv(Path(args.audit_all))
    mgf_rows = index_mgf(read_csv(Path(args.mgf_scored)))
    adduct_rows = index_feature_rows(read_csv(Path(args.adduct_audit))) if args.adduct_audit else {}
    identity_rows = index_feature_rows(read_csv(Path(args.identity_audit))) if args.identity_audit else {}
    q1_rows = read_csv(Path(args.q1_literature_accepted)) if args.q1_literature_accepted else []
    q1_names = {" ".join((row.get("compound_or_family", "") or "").lower().split()) for row in q1_rows}
    sirius_status, sirius_reason = load_sirius_status(Path(args.sirius_preflight) if args.sirius_preflight else None)

    rows = []
    for row in audit_rows:
        out = dict(row)
        feature_id = row.get("Feature ID", "")
        mgf = mgf_rows.get(feature_id, {})
        for field in ["mgf_quality", "mgf_quality_points", "fragment_count", "rt_width_min", "mgf_quality_flags"]:
            out[field] = mgf.get(field, "")
        adduct = adduct_rows.get(feature_id, {})
        for field in [
            "adduct_audit_formula",
            "adduct_audit_polarity",
            "best_adduct_any_polarity",
            "best_adduct_any_theoretical_mz",
            "best_adduct_any_ppm",
            "best_adduct_same_polarity",
            "best_adduct_same_polarity_theoretical_mz",
            "best_adduct_same_polarity_ppm",
            "adduct_gate",
            "adduct_gate_note",
        ]:
            out[field] = adduct.get(field, "")
        identity = identity_rows.get(feature_id, {})
        for field in [
            "expected_diagnostic_fragments",
            "expected_diagnostic_basis",
            "observed_diagnostic_hits",
            "identity_consistency_status",
            "identity_supports",
            "identity_problems",
        ]:
            out[field] = identity.get(field, "")
        name_key = " ".join((row.get("Tentative identification", "") or "").lower().split())
        out["sirius_status"] = sirius_status
        out["sirius_note"] = sirius_reason
        out["q1_literature_status"] = "accepted" if name_key in q1_names else "not_added"
        final_bucket, latest_note = decide(out)
        out["latest_skill_bucket"] = final_bucket
        out["latest_skill_note"] = latest_note
        rows.append(out)

    base_fields = list(audit_rows[0].keys()) if audit_rows else []
    extras = [
        "mgf_quality",
        "mgf_quality_points",
        "fragment_count",
        "rt_width_min",
        "mgf_quality_flags",
        "sirius_status",
        "sirius_note",
        "q1_literature_status",
        "adduct_audit_formula",
        "adduct_audit_polarity",
        "best_adduct_any_polarity",
        "best_adduct_any_theoretical_mz",
        "best_adduct_any_ppm",
        "best_adduct_same_polarity",
        "best_adduct_same_polarity_theoretical_mz",
        "best_adduct_same_polarity_ppm",
        "adduct_gate",
        "adduct_gate_note",
        "expected_diagnostic_fragments",
        "expected_diagnostic_basis",
        "observed_diagnostic_hits",
        "identity_consistency_status",
        "identity_supports",
        "identity_problems",
        "latest_skill_bucket",
        "latest_skill_note",
    ]
    fieldnames = base_fields + [field for field in extras if field not in base_fields]
    out_dir = Path(args.out_dir)
    write_csv(out_dir / f"{args.prefix}_all_candidates_latest_gates.csv", rows, fieldnames)

    groups = {
        "main": [row for row in rows if row["latest_skill_bucket"] == "manuscript_main_tentative"],
        "supp_high": [row for row in rows if row["latest_skill_bucket"] == "supplementary_high_priority_review"],
        "supp_low": [row for row in rows if row["latest_skill_bucket"] == "supplementary_low_priority_review"],
        "do_not_report": [row for row in rows if row["latest_skill_bucket"] == "do_not_report_without_more_evidence"],
    }
    for name, data in groups.items():
        write_csv(out_dir / f"{args.prefix}_{name}.csv", data, fieldnames)
    write_xlsx(out_dir / f"{args.prefix}_latest_evidence_package.xlsx", {"all": rows, **groups}, fieldnames)

    summary = {
        "total_candidates": len(rows),
        "latest_bucket_counts": dict(Counter(row["latest_skill_bucket"] for row in rows)),
        "mgf_quality_counts": dict(Counter(row.get("mgf_quality", "") for row in rows)),
        "adduct_gate_counts": dict(Counter(row.get("adduct_gate", "") for row in rows)),
        "identity_consistency_counts": dict(Counter(row.get("identity_consistency_status", "") for row in rows)),
        "sirius_status": sirius_status,
        "sirius_reason": sirius_reason,
        "q1_literature_records": len(q1_rows),
    }
    (out_dir / f"{args.prefix}_latest_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    with (out_dir / f"{args.prefix}_latest_summary.md").open("w", encoding="utf-8") as handle:
        handle.write("# Latest Skill Rerun Summary\n\n")
        handle.write(f"- Total candidate peaks: {summary['total_candidates']}\n")
        for key, value in summary["latest_bucket_counts"].items():
            handle.write(f"- {key}: {value}\n")
        handle.write(f"- SIRIUS status: {sirius_status} ({sirius_reason})\n")
        handle.write(f"- Q1 literature records added: {len(q1_rows)}\n")
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
