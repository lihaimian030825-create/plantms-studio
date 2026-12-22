"""Read-only form validation and route summaries; never executes analysis."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class FormIssue:
    field: str
    step: int
    message: str


def validate_analysis_form(payload: dict[str, str]) -> list[FormIssue]:
    issues: list[FormIssue] = []
    add = lambda field, step, text: issues.append(FormIssue(field, step, text))
    intake = payload.get("run_mode") == "intake_only"
    group = payload.get("analysis_profile") == "group_ms_match"
    partial = str(payload.get('allow_partial_conversion', '')).lower() in {'true', '1', 'yes'}
    if partial and (not group or intake):
        add('analysis_profile', 0, '异常周期排除仅用于快速筛查，结果标为部分数据分析。')
    if partial and any(payload.get(key) for key in ('mzml', 'mgf', 'ms_feature_table', 'feature_ms2_link_audit', 'reuse_existing_analysis_inputs')):
        add('raw_file', 2, '部分数据分析须从原始WIFF新建任务；请清空已有转换文件、特征表与关联表。')
    if not intake and group:
        sources = set(payload.get("ms_match_sources", "").split(",")) - {""}
        if not sources or not sources <= {"public", "literature"}:
            add("analysis_profile", 0, "至少勾选完整参考谱库或文献碎片证据库。")
        optical=payload.get('optical_source_mode','none')
        if optical=='csv' and not Path(payload.get('dad_chromatogram') or '').is_file():
            add('quick_dad_chromatogram',0,'已选择光学 CSV 复核，请提供同次进样的文件；不使用时将光学来源改为“不使用”。')
        if optical!='none' and payload.get('optical_time_offset_min') not in {None,''}:
            try:
                if not math.isfinite(float(payload['optical_time_offset_min'])):raise ValueError
            except (ValueError,TypeError):
                add('optical_time_offset_min',0,'光学时间偏移须为有限数值；未校准可留空。')
    if not intake:
        for key, label, mode in (
            ("literature_ms1_match_value", "MS1", payload.get("literature_ms1_match_mode", "ppm")),
            ("literature_ms2_match_value", "MS2", payload.get("literature_ms2_match_mode", "da")),
        ):
            try:
                value = float(payload.get(key, "10" if label == "MS1" else "0.06"))
                valid = math.isfinite(value) and value > 0
                if mode == "decimal_places":
                    valid = math.isfinite(value) and value.is_integer() and 0 <= value <= 6
                if mode == "leading_three":
                    valid = value == 3
                if mode == "ppm":
                    valid = valid and value < 1e6
                if not valid:
                    raise ValueError
            except ValueError:
                add(key, 0, f"{label} 阈值无效，请按所选匹配方式填写有限数值。")
    for field, label in (("plant", "植物 / 品种"), ("plant_part", "样品部位")):
        if not payload.get(field, "").strip():
            add(field, 1, f"请填写{label}；不确定时不要猜测。")
    allowed_states = {"flower", "nonflower", "含花青素", "不含花青素"}
    if group:
        allowed_states |= {"unknown", "未知 / 未检测"}
    if payload.get("flower_state") not in allowed_states:
        add("flower_state", 1, "请选择花色苷状态；未知信息不能自动填为“无”。")
    if payload.get("polarity") not in {"POS", "NEG"}:
        add("polarity", 1, "请选择采集极性：POS 正离子或 NEG 负离子。")
    raw = Path(payload.get("raw_file", ""))
    scan = Path(payload.get("raw_scan_file", ""))
    if not raw.is_file() or raw.suffix.lower() != ".wiff":
        add("raw_file", 2, "请选择存在的 .wiff 原始文件。")
    if not scan.is_file() or not scan.name.lower().endswith(".wiff.scan"):
        add("raw_scan_file", 2, "请选择对应的 .wiff.scan 配套文件。")
    elif raw.is_file() and raw.name.lower() + ".scan" != scan.name.lower():
        add("raw_scan_file", 2, "WIFF 与 SCAN 文件名不配套，请重新选择。")
    directory = payload.get("analysis_dir", "").strip()
    if directory and Path(directory).exists() and not Path(directory).is_dir():
        add("analysis_dir", 2, "分析目录不能指向文件；留空可自动创建。")
    # Only inputs consumed by the chosen route can block its launch.
    if not intake:
        optional = [("mzml", "mzML"), ("mgf", "MGF"), ("ms_feature_table", "MS1 特征表"),
                    ("feature_ms2_link_audit", "MS1-MS2 关联审计")]
        if not group:
            optional += [("mdmsp", "MSP/MDMSP"), ("manual_targets", "人工目标表"),
                         ("raw_feature_universe", "原始特征全集")]
            if payload.get("discovery_scope") in {"dad_targeted", "parallel"}:
                optional += [("dad_chromatogram", "DAD/PDA 色谱"), ("dad_pda", "DAD/PDA 证据")]
                if not payload.get("dad_wavelengths", "").strip():
                    add("discovery_scope", 0, "DAD 路线至少选择一个实际采集的波长。")
            if not payload.get("target_compound_classes", "").strip():
                add("discovery_scope", 0, "至少选择一个优先物质类别；不确定时选全部类别。")
        for key, label in optional:
            value = payload.get(key, "").strip()
            if value and not Path(value).is_file():
                add(key, 2, f"{label}文件不存在；请修正路径或留空。")
    return issues


def match_parameter_summary(payload: dict[str, str], level: str) -> str:
    prefix = f"literature_{level.lower()}_match_"
    mode = payload.get(prefix + "mode", "ppm" if level == "MS1" else "da")
    value = payload.get(prefix + "value", "10" if level == "MS1" else "0.06")
    if mode == "decimal_places":
        return f"{level} 小数位相同 {value} 位（粗筛）"
    if mode == "leading_three":
        return f"{level} 前三位有效数字（粗筛）"
    return f"{level} ±{value} {'ppm' if mode == 'ppm' else 'Da' if mode == 'da' else mode}"


def optical_request_summary(payload):
    mode=payload.get('optical_source_mode','none')
    if mode=='none':return '光学复核：未选择。'
    source={'wiff_auto':'从WIFF读取实测通道','csv':'同次进样实测CSV'}.get(mode,'来源无效')
    waves=payload.get('dad_wavelengths') or '未选择波长'
    offset=payload.get('optical_time_offset_min')
    return f'光学复核：{source}；波长 {waves} nm；'+(f'声明的光学→MS偏移 {offset} min。' if offset not in {None,''} else '时间偏移未校准，仅辅助待核。')

def optical_result_summary(manifest):
    optical=manifest.get('optical_review') or {}
    if optical.get('status')=='reviewed':
        return '已读取实测光学通道 '+','.join(str(w) for w in optical.get('wavelengths_nm',[]))+' nm；'+('时间偏移已声明。' if optical.get('delay_calibrated') else '时间偏移未校准，仅辅助待核。')
    if optical.get('status') in {'unavailable','failed'}:return '光学未取得：'+str(optical.get('reason') or optical.get('error') or '见执行清单')
    return '本任务未执行光学复核。' if optical else '历史任务未记录光学执行状态。'

def route_summary(payload: dict[str, str]) -> tuple[str, str]:
    """Describe the effective payload, not hidden controls or remembered runs."""
    if payload.get("run_mode") == "intake_only":
        return "仅入口检查", "核对样品信息与文件配套。\n不转换、不找峰、不匹配库。"
    if payload.get("analysis_profile") == "group_ms_match":
        names = {"public": "完整参考谱库", "literature": "文献碎片证据库"}
        sources = " + ".join(names[key] for key in payload.get("ms_match_sources", "").split(",") if key in names)
        return "本地 MS1 + MS2 快速筛查", (
            f"使用：{sources or '尚未选择库'}\n"
            f"{match_parameter_summary(payload, 'MS1')}\n"
            f"{match_parameter_summary(payload, 'MS2')}；参考只有1个有效碎片时匹配1个，有≥2个时至少匹配2个\n"
            "转换 → 找峰 → 关联 MS2 → 库匹配\n" +
            ("已允许排除异常采集周期（最多1%扫描）；跨缺口特征不进入匹配，导出保留排除清单。\n" if str(payload.get('allow_partial_conversion', '')).lower() in {'true', '1', 'yes'} else "异常扫描：遇错停止，不自动排除。\n") +
            "排序：匹配数降序 → MS1 绝对误差 → MS2 平均绝对误差\n" +
            ("本地完成后后台联网补充文献线索（最多10个名称，每批90秒）；不影响本地结果。\n" if str(payload.get('quick_online_literature', '')).lower() in {'true', '1', 'yes'} else "未开启后台联网补充。\n") +
            optical_request_summary(payload)+"\n不执行结构预测或论文确证分级。联网线索不等于MS证据，结果仅为候选。"
        )
    checkpoints = [key for key in payload.get("review_checkpoints", "").split(",") if key]
    return "完整证据分析", (
        "转换 → 找峰 → 同峰关联 → 峰证据 → 库 / 结构支持 → 科学分级\n"
        "包含在线信息补全；外部工具可能要求安装、许可或登录。\n"
        f"人工检查点：{len(checkpoints)} 个；开启后会等待你确认。\n"
        "结果按证据等级保守标注，不自动确证化合物。"
    )
