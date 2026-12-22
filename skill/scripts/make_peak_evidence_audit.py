from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path

PLAUSIBLE_LIBRARY = re.compile(
    r"quinic|malic|citric|succinic|caffeic|ferulic|coumaric|chlorogenic|caffeoyl|catechin|epicatechin|rutin|quercetin|kaempferol|isorhamnetin",
    re.I,
)
SUSPECT_LIBRARY = re.compile(
    r"nitrophenol|dodecyl|sulfate|selleck|pharmacologically|PI 34|LPE |lipid|benzenesulfonic",
    re.I,
)
SMALL_ORGANIC = re.compile(r"citric acid|quinic acid|malic acid|succinic acid", re.I)
ISOMER_RISK = re.compile(r"isomer|/|rutinoside|epicatechin|catechin", re.I)


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as f:
        return list(csv.DictReader(f))


def to_float(value: str | None, default: float | None = None) -> float | None:
    try:
        return float(str(value).strip())
    except Exception:
        return default


def split_fragments(text: str | None) -> list[str]:
    if not text:
        return []
    return [x.strip() for x in re.split(r"[;/,]+", text) if x.strip()]


def index_by_peak(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    out = {}
    for row in rows:
        peak = row.get("Feature ID") or row.get("peak_id") or ""
        if peak:
            out[peak] = row
    return out


def library_summary(rows: list[dict[str, str]]) -> tuple[str, str, float, int]:
    plausible = []
    suspect = []
    best_cos = 0.0
    best_shared = 0
    for row in rows:
        name = row.get("library_compound", "")
        cos = to_float(row.get("cosine"), 0.0) or 0.0
        shared = int(to_float(row.get("shared_bins"), 0.0) or 0)
        if cos > best_cos:
            best_cos = cos
            best_shared = shared
        entry = f"{name} cosine={cos:.3f}, shared={shared}"
        if PLAUSIBLE_LIBRARY.search(name):
            plausible.append(entry)
        if SUSPECT_LIBRARY.search(name):
            suspect.append(entry)
    return "; ".join(plausible[:3]), "; ".join(suspect[:3]), best_cos, best_shared


def evidence_for_row(row: dict[str, str], pubchem: dict[str, str], libs: list[dict[str, str]], network: dict[str, str]) -> dict[str, str]:
    name = row.get("Tentative identification", "")
    class_name = row.get("Class", "")
    peak_id = row.get("Feature ID", "")
    rt = to_float(row.get("RT (min)"), 0.0) or 0.0
    ppm = to_float(row.get("Error (ppm)"), 999.0) or 999.0
    ms2 = split_fragments(row.get("MS2 (m/z)"))
    matched_diag = split_fragments(pubchem.get("matched_fragments"))
    plausible_lib, suspect_lib, best_cos, best_shared = library_summary(libs)
    pubchem_status = pubchem.get("pubchem_ms_status", "")
    pubchem_sections = pubchem.get("pubchem_ms_sections", "")

    score = 0
    positives: list[str] = []
    cautions: list[str] = []
    next_steps: list[str] = []

    if row.get("RT (min)"):
        score += 8
        positives.append("有RT")
    if row.get("MS (m/z) [M-H]-"):
        score += 10
        positives.append("有母离子m/z")

    appm = abs(ppm)
    if appm <= 3:
        score += 22
        positives.append("质量误差<=3 ppm")
    elif appm <= 5:
        score += 17
        positives.append("质量误差<=5 ppm")
    elif appm <= 10:
        score += 8
        cautions.append("质量误差在5-10 ppm，只适合候选/待复核")
        next_steps.append("重新用校准/锁质量或完整峰表核对精确质量")
    else:
        score -= 15
        cautions.append("质量误差>10 ppm，不建议报告")
        next_steps.append("先排查母离子匹配是否错误")

    diag_count = len(matched_diag) if matched_diag else len(ms2)
    if diag_count >= 3:
        score += 24
        positives.append(">=3个诊断碎片")
    elif diag_count == 2:
        score += 16
        positives.append("2个诊断碎片")
    elif diag_count == 1:
        score += 7
        cautions.append("只有1个诊断碎片，特异性不足")
        next_steps.append("人工查看原始MS2，寻找更多特征碎片或公共谱库支持")
    else:
        score -= 25
        cautions.append("没有可用诊断碎片")

    if "has_mass_spectrometry" in pubchem_status:
        score += 6
        positives.append("PubChem有外部质谱记录")
    if "MS-MS" in pubchem_sections or "LC-MS" in pubchem_sections:
        score += 5
        positives.append("PubChem链接到MS-MS/LC-MS记录")

    if plausible_lib:
        if best_cos >= 0.85 and best_shared >= 4:
            score += 18
            positives.append("公共实验谱库强支持")
        else:
            score += 10
            positives.append("公共实验谱库支持")
    if suspect_lib:
        score -= 12
        cautions.append("公共谱库也出现疑似污染物/非水果代谢物命中")
        next_steps.append("用blank和QC排除背景污染；不要仅靠该谱库命中报告")

    if class_name in {"organic acid", "phenolic acid", "flavanol", "flavonol", "flavonol glycoside"}:
        score += 8
        positives.append("类别与水果/多酚样品合理")

    if SMALL_ORGANIC.search(name) and rt > 10:
        penalty = 28 if rt > 20 else 18
        score -= penalty
        cautions.append("小分子有机酸RT偏晚，可能是共流出、源内碎片或同质量干扰")
        next_steps.append("用标准品RT或blank/QC确认，不建议直接放主表")

    if ISOMER_RISK.search(name):
        score -= 10
        cautions.append("存在异构体/位置异构体风险，当前不能确定具体结构")
        next_steps.append("需要标准品RT、文献同条件RT或更高阶碎片确认")

    if not plausible_lib and diag_count <= 1:
        score -= 8
        cautions.append("碎片少且缺少合理公共谱库支持")

    if not network:
        cautions.append("未进入当前Top1200 MS2网络，网络层证据不足")
    else:
        positives.append(f"本地MS2网络簇 {network.get('ms2_cluster_id', '')}")

    status = row.get("Evidence status", "")
    if score >= 70 and not (SMALL_ORGANIC.search(name) and rt > 10):
        improved_tier = "main_candidate_after_audit"
    elif score >= 45:
        improved_tier = "supplementary_high_priority_review"
    elif score >= 25:
        improved_tier = "supplementary_low_priority_review"
    else:
        improved_tier = "do_not_report_before_more_evidence"

    if status == "manuscript_main_tentative":
        final_action = "可保留主表tentative；标准品可升级"
    elif improved_tier == "supplementary_high_priority_review":
        final_action = "补充表优先复核；有标准品/RT后可能救回"
    elif improved_tier == "supplementary_low_priority_review":
        final_action = "补充表保留，不建议主表"
    else:
        final_action = "暂不报告或仅内部记录"

    return {
        "Peak": row.get("Peak", ""),
        "Feature ID": peak_id,
        "RT (min)": row.get("RT (min)", ""),
        "Observed precursor m/z": row.get("MS (m/z) [M-H]-", ""),
        "Error (ppm)": row.get("Error (ppm)", ""),
        "Tentative identification": name,
        "Class": class_name,
        "Original evidence status": status,
        "Audit score": str(score),
        "Audit tier": improved_tier,
        "Final action": final_action,
        "Positive evidence": "; ".join(dict.fromkeys(positives)),
        "Why review / limitations": "; ".join(dict.fromkeys(cautions)) or "主要证据完整；仍缺标准品",
        "Next evidence to add": "; ".join(dict.fromkeys(next_steps)) or "补标准品RT/MS2可升级为Level 1",
        "Matched diagnostic fragments": pubchem.get("matched_fragments", ""),
        "PubChem CID": pubchem.get("pubchem_cid", ""),
        "PubChem MS status": pubchem_status,
        "PubChem MS sections": pubchem_sections,
        "Plausible public library support": plausible_lib,
        "Suspect public library hits": suspect_lib,
        "Best public library cosine": f"{best_cos:.3f}" if libs else "",
        "Best public library shared bins": str(best_shared) if libs else "",
        "MS2 network cluster": network.get("ms2_cluster_id", ""),
        "MS2 network id": network.get("network_id", ""),
    }


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_xlsx(path: Path, sheets: dict[str, list[dict[str, str]]]) -> None:
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
    except Exception:  # pragma: no cover
        return

    if openpyxl is None:
        return
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name[:31])
        fields = list(rows[0].keys()) if rows else ["empty"]
        ws.append(fields)
        for row in rows:
            ws.append([row.get(field, "") for field in fields])
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9EAF7")
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for row_cells in ws.iter_rows(min_row=2):
            for cell in row_cells:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        widths = {
            "Tentative identification": 28,
            "Positive evidence": 48,
            "Why review / limitations": 56,
            "Next evidence to add": 50,
            "Plausible public library support": 55,
            "Suspect public library hits": 55,
        }
        for idx, field in enumerate(fields, start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = widths.get(field, min(max(len(field) + 2, 12), 24))
        ws.freeze_panes = "A2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-table", required=True, type=Path)
    parser.add_argument("--pubchem-table", required=True, type=Path)
    parser.add_argument("--library-table", required=True, type=Path)
    parser.add_argument("--network-nodes", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    all_rows = read_csv(args.all_table)
    pubchem_by_peak = index_by_peak(read_csv(args.pubchem_table))
    network_by_peak = index_by_peak(read_csv(args.network_nodes))
    libs_by_peak: dict[str, list[dict[str, str]]] = {}
    for row in read_csv(args.library_table):
        peak = row.get("peak_id", "")
        if peak:
            libs_by_peak.setdefault(peak, []).append(row)

    audit_rows = [
        evidence_for_row(row, pubchem_by_peak.get(row.get("Feature ID", ""), {}), libs_by_peak.get(row.get("Feature ID", ""), []), network_by_peak.get(row.get("Feature ID", ""), {}))
        for row in all_rows
    ]
    fields = list(audit_rows[0].keys()) if audit_rows else []
    review_rows = [r for r in audit_rows if r["Original evidence status"] != "manuscript_main_tentative"]
    main_rows = [r for r in audit_rows if r["Original evidence status"] == "manuscript_main_tentative"]
    rescue_rows = [r for r in review_rows if r["Audit tier"] == "supplementary_high_priority_review"]
    do_not_rows = [r for r in review_rows if r["Audit tier"] == "do_not_report_before_more_evidence"]

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.out_dir / "20260402_6_evidence_audit_all35.csv", audit_rows, fields)
    write_csv(args.out_dir / "20260402_6_review24_reasons.csv", review_rows, fields)
    write_csv(args.out_dir / "20260402_6_review24_high_priority_rescue.csv", rescue_rows, fields)
    write_csv(args.out_dir / "20260402_6_do_not_report_without_more_evidence.csv", do_not_rows, fields)
    write_xlsx(
        args.out_dir / "20260402_6_evidence_audit_package.xlsx",
        {
            "all35_audit": audit_rows,
            "main11": main_rows,
            "review24_reasons": review_rows,
            "review_rescue_priority": rescue_rows,
            "do_not_report": do_not_rows,
        },
    )

    summary = [
        "# 20260402_6 evidence audit",
        "",
        f"- All candidate peaks audited: {len(audit_rows)}",
        f"- Manuscript-main tentative rows: {len(main_rows)}",
        f"- Supplementary / needs-review rows: {len(review_rows)}",
        f"- Review rows that may be rescued first: {len(rescue_rows)}",
        f"- Rows not recommended before more evidence: {len(do_not_rows)}",
        "",
        "## What was added by this audit",
        "",
        "- ppm / fragment count / PubChem / public-library / RT-plausibility / MS2-network evidence were combined.",
        "- Repeated tentative names were not merged.",
        "- Small organic acids with late RT were flagged because they may represent coelution, in-source fragments, or same-mass interference.",
        "- Isomeric candidates were kept tentative because standards or RT anchors are missing.",
        "",
        "## Still blocked without user/lab input",
        "",
        "- Level 1 identification remains blocked without authentic standards.",
        "- lambda max remains blocked without PDA/DAD data.",
        "- blank/QC/repeated-sample filtering remains blocked without those injections.",
    ]
    (args.out_dir / "20260402_6_evidence_audit_summary.md").write_text("\n".join(summary), encoding="utf-8")
    print(f"Wrote {args.out_dir / '20260402_6_evidence_audit_package.xlsx'}")


if __name__ == "__main__":
    main()
