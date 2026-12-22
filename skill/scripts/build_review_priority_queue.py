#!/usr/bin/env python3
"""Build an auditable confidence band and bounded manual-review queue.

The output is prioritization, not a calibrated statistical probability and not
an identity gate. Existing deterministic peak, linkage, identity, and reporting
decisions remain authoritative.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any


TARGET_CLASS_PATTERNS: dict[str, tuple[str, ...]] = {
    "anthocyanins": ("anthocyan", "cyanidin", "delphinidin", "pelargonidin", "花色"),
    "phenolics_280": (
        "phenol", "polyphenol", "phenolic", "gallic", "ellagic", "tannin", "catechin",
        "procyanidin", "flavonol", "flavone", "flavanone", "quercetin", "kaempferol",
        "myricetin", "酚", "没食子", "鞣花", "单宁", "儿茶素", "原花青素", "黄酮",
    ),
    "flavanols_tannins": ("flavan-3-ol", "catechin", "procyanidin", "tannin", "黄烷醇", "单宁"),
    "hydroxycinnamic_acids": (
        "hydroxycinnam", "caffe", "ferul", "coumaric", "chlorogenic", "肉桂", "咖啡酸", "阿魏", "绿原酸",
    ),
    "flavonols": ("flavonol", "quercetin", "kaempferol", "myricetin", "黄酮醇", "槲皮", "山柰", "杨梅"),
    "flavanones_flavones": (
        "flavanone", "flavone", "naring", "hesper", "apigenin", "luteolin", "黄烷酮", "黄酮",
    ),
    "coumarins": ("coumarin", "香豆素"),
    "carotenoids": ("carotenoid", "carotene", "xanthophyll", "类胡萝卜素", "胡萝卜素"),
    "chlorophylls": ("chlorophyll", "pheophytin", "叶绿素", "脱镁叶绿素"),
}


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


def bounded_int(value: str, default: int = 0) -> int:
    try:
        return max(0, min(100, int(float(value))))
    except (TypeError, ValueError):
        return default


def confidence_band(row: dict[str, str], score: int) -> str:
    existing = first(row, ["identity_evidence_confidence"]).lower()
    same_peak = first(row, ["same_peak_status", "human_like_same_peak_status"]).lower()
    peak = first(row, ["peak_peak_evidence_status", "peak_evidence_status"]).lower()
    human_peak = first(row, ["human_like_peak_status"]).lower()
    name_level = first(row, ["human_like_name_level", "assigned_name_level"]).lower()
    decision_source = first(row, ["identity_decision_source"]).lower()
    exact_name_allowed = first(row, ["identity_exact_name_allowed"]).lower()
    blockers = first(row, ["identity_blockers", "human_like_limitations"]).lower()
    strict_peak = "strict_ms1_ms2_same_peak_pass" in same_peak or same_peak == "pass"
    peak_pass = "peak_evidence_pass" in peak or peak == "pass"
    peak_review = (
        peak in {"usable_but_needs_manual_review", "peak_review_usable_needs_manual", "review"}
        or (not peak and human_peak == "review")
    )

    strong_tentative_name = (
        decision_source == "experimental_msms_library"
        and exact_name_allowed == "tentative_only"
        and "conflict" not in blockers
    )

    if existing == "high_tentative_annotation" and strict_peak and peak_pass and strong_tentative_name:
        return "high"
    if existing == "high_tentative_annotation" and strict_peak and peak_review and strong_tentative_name:
        return "medium"
    if existing == "medium_review_annotation" and strict_peak:
        return "medium"
    if score >= 70 and strict_peak and peak_pass and "tentative" in name_level and strong_tentative_name:
        return "high"
    if score >= 40 and strict_peak and (peak_pass or peak_review):
        return "medium"
    if score >= 20 and strict_peak:
        return "low"
    return "insufficient"


def manual_priority(row: dict[str, str], band: str, score: int, user_target_match: bool) -> tuple[str, str, str, str]:
    tier = first(row, ["manuscript_tier", "latest_skill_bucket"]).lower()
    name_level = first(row, ["human_like_name_level", "assigned_name_level"]).lower()
    blockers = first(
        row,
        ["identity_blockers", "curation_gap_reason", "human_like_limitations", "paper_gap_summary"],
    ).lower()
    target_support = first(row, ["target_match_level", "identity_evidence_layers"]).lower()
    conflict = any(token in blockers for token in ("identity_conflict", "wrong_adduct", "formula_conflict"))

    if band == "high" or "high_priority" in tier or conflict:
        reason = "high_identity_evidence" if band == "high" else "promotion_or_conflict_review"
        reason_label = "身份证据较强" if band == "high" else "接近晋级或存在证据冲突"
        action = "优先查看 EIC/MS2 证据卡；需要精确命名时补标准品或候选级 vendor XIC。"
        return "P1", reason, reason_label, action
    if user_target_match and band in {"medium", "low"}:
        return (
            "P1",
            "selected_target_with_reviewable_evidence",
            "目标类别候选且已有可复核证据",
            "优先复核 EIC、同峰 MS2 与诊断碎片；类别命中不提高身份可信度。",
        )
    if band in {"medium", "low"} or ("target_" in target_support and score >= 20):
        return (
            "P2",
            "moderate_or_target_backed_evidence",
            "中等证据或目标回搜支持",
            "完成 P1 后再复核；没有正交证据时保持家族/异构体命名。",
        )
    if user_target_match:
        return (
            "P2",
            "user_selected_target_class",
            "命中用户选择的目标物质类别",
            "优先复核该类别的 EIC/MS2 证据；类别命中不提高化学鉴定等级。",
        )
    return (
        "P3",
        "broad_family_or_insufficient_identity_evidence",
        "仅有宽泛家族或身份证据不足",
        "不进入常规人工复核；仅保留搜索覆盖，出现新证据后再复查。",
    )


def target_class_matches(row: dict[str, str], selected_classes: set[str]) -> list[str]:
    if not selected_classes or "all" in selected_classes:
        return []
    text = " ".join(
        first(row, [key])
        for key in (
            "compound_class",
            "target_compound_class",
            "compound_or_family",
            "conservative_identification",
            "tentative_identification",
            "human_like_conservative_name",
            "rule_annotation",
            "library_compound",
            "assigned_conservative_name",
        )
    ).lower()
    return sorted(
        target_id
        for target_id in selected_classes
        if target_id in TARGET_CLASS_PATTERNS
        and any(token.lower() in text for token in TARGET_CLASS_PATTERNS[target_id])
    )


def prioritize(row: dict[str, str], selected_classes: set[str]) -> dict[str, str]:
    out = dict(row)
    score = bounded_int(first(row, ["identity_evidence_score"]))
    band = confidence_band(row, score)
    matches = target_class_matches(row, selected_classes)
    user_target_match = bool(matches)
    priority, reason, reason_label, action = manual_priority(row, band, score, user_target_match)
    out.update(
        {
            "identity_confidence_band": band,
            "identity_confidence_score": str(score),
            "manual_review_priority": priority,
            "manual_review_reason": reason,
            "manual_review_reason_label": reason_label,
            "manual_review_recommended_action": action,
            "confidence_interpretation": "deterministic_evidence_band_not_calibrated_probability",
            "user_target_class_match": "yes" if user_target_match else "no",
            "user_target_class_ids": ";".join(matches),
            "user_target_class_effect": "review_priority_only_no_confidence_promotion",
        }
    )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Build confidence bands and a bounded LC-MS/MS manual-review queue.")
    parser.add_argument("--candidates", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--target-classes", default="all", help="Comma-separated user-selected class IDs.")
    args = parser.parse_args()

    selected_classes = {value.strip().lower() for value in args.target_classes.split(",") if value.strip()}
    rows = [prioritize(row, selected_classes) for row in read_csv(args.candidates)]
    priority_order = {"P1": 0, "P2": 1, "P3": 2}
    band_order = {"high": 0, "medium": 1, "low": 2, "insufficient": 3}
    rows.sort(
        key=lambda row: (
            priority_order.get(row["manual_review_priority"], 9),
            0 if row["user_target_class_match"] == "yes" else 1,
            band_order.get(row["identity_confidence_band"], 9),
            -bounded_int(row["identity_confidence_score"]),
            first(row, ["rt_min", "feature_rt"]),
        )
    )

    fields: list[str] = []
    preferred = [
        "manual_review_priority",
        "identity_confidence_band",
        "identity_confidence_score",
        "manual_review_reason",
        "manual_review_reason_label",
        "manual_review_recommended_action",
        "confidence_interpretation",
        "user_target_class_match",
        "user_target_class_ids",
        "user_target_class_effect",
    ]
    for key in preferred:
        if key not in fields:
            fields.append(key)
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    all_path = args.out_dir / "review_priority_queue.csv"
    write_csv(all_path, rows, fields)
    outputs: dict[str, str] = {"all": str(all_path)}
    priority_counts: dict[str, int] = {}
    for priority in ("P1", "P2", "P3"):
        subset = [row for row in rows if row["manual_review_priority"] == priority]
        path = args.out_dir / f"review_priority_{priority.lower()}.csv"
        write_csv(path, subset, fields)
        outputs[priority.lower()] = str(path)
        priority_counts[priority] = len(subset)

    band_counts = {
        band: sum(row["identity_confidence_band"] == band for row in rows)
        for band in ("high", "medium", "low", "insufficient")
    }
    summary = {
        "status": "complete_review_priority_queue",
        "input_rows": len(rows),
        "manual_review_priority_counts": priority_counts,
        "identity_confidence_band_counts": band_counts,
        "default_ui_filter": "P1",
        "probability_calibrated": False,
        "selected_target_classes": sorted(selected_classes),
        "selected_target_match_rows": sum(row["user_target_class_match"] == "yes" for row in rows),
        "target_class_effect": "review_priority_only_no_confidence_promotion",
        "hard_statement": "Confidence bands prioritize review and do not override scientific identity gates.",
        "review_priority_policy_version": "2.0",
        "outputs": outputs,
    }
    summary_path = args.out_dir / "review_priority_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
