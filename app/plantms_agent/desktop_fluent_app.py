from __future__ import annotations

import csv
import html
import json
import os
import re
import sys
import ctypes
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QCloseEvent, QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QMenu,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSplitter,
    QSpinBox,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QSystemTrayIcon,
    QStyle,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    CheckBox,
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    PrimaryPushButton,
    ProgressBar,
    ProgressRing,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    Theme,
    setTheme,
    isDarkTheme,
)

from .agent_core import PlantMSAgent
from .manual_decisions import read_decisions, save_decision, decision_for
from . import __version__
from .analysis_form import match_parameter_summary, route_summary, validate_analysis_form, optical_result_summary
from .application.cache_cleanup_service import CacheCleanupService
from .application.batch_analysis_service import BatchAnalysisService
from .application.cleanup_intents import read_intents, save_intent
from .application.storage_registry import registered_roots
from .application.storage_inventory_service import StorageInventoryService, StorageRoot, public_storage_report
from .application.literature_storage_service import LiteratureStorageService
from .review_row_source import ReviewRowFile, preview_rows, group_review_peaks, current_run_rows
from .reporting_policy import is_retraceable, POLICY_VERSION
from .application.run_preparation_service import METADATA_BLOCKERS
from .application.desktop_tool_service import DesktopToolService
from .ai_agent_ui import AiAgentPage
from .config import AppConfig
from .dad_guided_search import DAD_TARGET_CATALOG
from .evidence_store import EvidenceStore
from .external_tools import build_environment_report, discover_external_tools, open_external_tool
from .knowledge_base import LiteratureKnowledgeBase
from .literature_scanner_app import LiteratureScannerWindow
from .literature_library_panel import LiteratureLibraryPanel, display_value
from .literature_review_export import (export_review_package, GROUP_SCREENING_STATUSES,
                                      fragment_support_label, fragment_match_summary)
from .maintenance import build_log_index, export_support_bundle
from .module_registry import MODULE_SPECS
from .model_package import export_model_package
from .workspace_theme import CONTROL_HEIGHT, SIDEBAR_STYLE, SIDEBAR_WIDTH, apply_workspace_theme, page_layout, page_title
from .result_workbench_widgets import (
    ScientificEvidencePlot,
    literature_precursor_difference,
    theoretical_precursor_evidence,
)
from .spectral_library import (
    import_spectral_libraries,
    library_dir,
    read_library_catalog,
    start_massbank_plant_phenolics_install,
)


MODE_ITEMS = {
    "全局发现": "ms_first",
    "定向筛选": "dad_targeted",
    "全局 + 定向": "parallel",
}

RUN_MODE_ITEMS = {
    "只做入口检查": "intake_only",
    "执行所选路线": "final_pipeline",
}

LITERATURE_MS1_MODE_ITEMS = {
    "严格 ppm": "ppm",
    "小数位相同（粗筛）": "decimal_places",
    "前三位有效数字（粗筛）": "leading_three",
}

LITERATURE_MS2_MODE_ITEMS = {
    "严格 Da": "da",
    "小数位相同（粗筛）": "decimal_places",
    "前三位有效数字（粗筛）": "leading_three",
}

LITERATURE_MATCH_VALUE_OPTIONS = {
    "ppm": ["5", "10", "20"],
    "da": ["0.01", "0.02", "0.05", "0.06", "0.5"],
    "decimal_places": ["1", "2", "3", "4"],
    "leading_three": ["3"],
}

CUSTOM_LITERATURE_SCREENING_STATUSES = {
    "custom_threshold_literature_screening_only",
    "custom_threshold_single_fragment_review",
    "custom_threshold_precursor_only_review",
    "custom_threshold_missing_traceable_doi_review",
}

FLOW_HINTS = {
    "全局发现": "先从 MS 数据里系统找峰，再做 MS1-MS2 链接、EIC 证据和候选命名。",
    "定向筛选": "先按波长和目标类别做回搜入口，再回到 MS1、MS2 和峰证据裁决。",
    "全局 + 定向": "同时做非靶向发现和知识库/波长定向回搜，适合正式分析。",
}

WAVELENGTH_ROWS = [
    ("254", "芳香族与共轭化合物", "通用紫外吸收筛选"),
    ("280", "酚酸、多酚、黄酮、部分黄烷酮", "默认；常用于酚类与黄酮筛选"),
    ("320", "羟基肉桂酸、香豆素", "适合咖啡酸、绿原酸相关目标"),
    ("360", "黄酮醇与黄酮", "适合槲皮素、山柰酚相关候选"),
    ("520", "花色苷、红紫色色素", "常用于 POS 果实花色苷筛选"),
]

WAVELENGTH_TARGETS = {
    "254": ["phenolics_280"],
    "280": ["phenolics_280", "flavanols_tannins", "flavanones_flavones"],
    "320": ["hydroxycinnamic_acids", "coumarins"],
    "360": ["flavonols", "flavanones_flavones"],
    "520": ["anthocyanins"],
}

TARGET_CLASS_ROWS = [(item.target_id, item.label_cn) for item in DAD_TARGET_CATALOG]

PIPELINE_LEVELS = [
    ("intake_conversion", "01", "样品入口", "元数据、原始文件、极性和入口闸门"),
    ("conversion", "02", "格式转换", "WIFF 转 mzML / MGF，并确认可读"),
    ("feature_extraction", "03", "找峰建表", "MZmine/MS-DIAL/内部特征表与峰边界"),
    ("peak_evidence", "04", "峰真实性", "EIC、PeakView、峰顶、峰边界和图证据"),
    ("target_backsearch", "05", "目标回搜", "文献、师姐表、知识库目标逐个回找"),
    ("identity_annotation", "06", "候选命名", "库、SIRIUS、PubChem、碎片和保守命名"),
    ("reporting", "07", "证据闸门", "主表、复核表、阻塞表、论文措辞"),
    ("quality_audit", "维护", "质量审计", "发布前脚本、孤儿脚本、严格性检查"),
    ("optional_helpers", "辅助", "辅助脚本", "格式、工具函数、待合并支援路线"),
    ("orchestrator", "编排", "总编排器", "把所有硬证据链跑到底"),
]

STAGE_EXPECTED_ARTIFACTS = {
    "intake_conversion": "入口清单 / analysis_route.json",
    "conversion": "mzML + MGF / 转换审计",
    "feature_extraction": "特征表 / MS1-MS2 链接表",
    "peak_evidence": "候选级 EIC / PeakView 证据",
    "target_backsearch": "目标回搜 / 漏检审计",
    "identity_annotation": "候选身份表 / 谱库与 SIRIUS 证据",
    "reporting": "主表 / 复核表 / 阻塞表",
    "quality_audit": "严格性 / 脚本审计",
    "optional_helpers": "按路线触发的辅助产物",
    "orchestrator": "最终 manifest / count ladder",
}

CORE_ROUTE_MODULES = {module for module, *_rest in PIPELINE_LEVELS[:7]}
SIDE_ROUTE_MODULES = {"quality_audit", "optional_helpers", "orchestrator"}
MODULE_ORDER = {module: index for index, (module, *_rest) in enumerate(PIPELINE_LEVELS)}
MODULE_TO_LEVEL = {module: (level, title) for module, level, title, _desc in PIPELINE_LEVELS}

STATUS_TEXT = {
    'cancelled':'已停止（未完成）',
    "pending": "待执行",
    "optional": "可选未触发",
    "running": "正在执行",
    "complete": "已完成",
    "blocked": "阻塞",
    "failed": "失败",
    "invalid": "结果无效",
    "paused_review": "等待阶段检查",
    "called": "已调用",
}

STATUS_COLORS = {
    "待执行": ("#4b5563", "#f3f4f6"),
    "可选未触发": ("#7a746b", "#fbfaf7"),
    "正在执行": ("#9a4b16", "#fff1e6"),
    "已调用": ("#1d4ed8", "#eff6ff"),
    "已完成": ("#047857", "#ecfdf5"),
    "阻塞": ("#b42318", "#fff0ed"),
    "失败": ("#b42318", "#fff0ed"),
    "等待检查": ("#9a4b16", "#fff8e8"),
}

EVENT_TO_STATUS = {
    "running": "正在执行",
    "complete": "已完成",
    "pass": "已完成",
    "not_used_optional": "可选未触发",
    "usable_partial": "已调用",
    "blocked": "阻塞",
    "needs_user": "阻塞",
    "paused_review": "等待检查",
    "failed": "失败",
}


def _status_from_event(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("complete") or text == "pass":
        return "已完成"
    return EVENT_TO_STATUS.get(text, "已调用")


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        return list(csv.DictReader(handle))


def _format_ms2_fragments(row: dict[str, str], limit: int = 3) -> str:
    raw = next(
        (
            str(row.get(key) or "").strip()
            for key in ("top3_ms2_fragments", "top_ms2_fragments", "peak_top_ms2_fragments")
            if str(row.get(key) or "").strip()
        ),
        "",
    )
    fragments: list[str] = []
    for token in re.split(r"[;,|/]\s*", raw):
        mz_text = token.split(":", 1)[0].strip()
        if not mz_text:
            continue
        try:
            fragments.append(f"{float(mz_text):.4f}")
        except ValueError:
            continue
        if len(fragments) >= limit:
            break
    return " · ".join(fragments)


def _display_independent_identity(row: dict[str, str]) -> str:
    """Show a name only when it came from an independent identity branch."""
    independent = (row.get("identity_name_independent_of_target_prior") or "").strip().lower()
    source = (row.get("identity_decision_source") or "").strip().lower()
    independent_sources = {
        "experimental_msms_library",
        "experimental_msms_library_isomer_unresolved",
        "screening_experimental_library",
        "in_silico_structure",
        "independent_fragment_structure_rules",
    }
    if independent == "yes" or (not independent and source in independent_sources):
        return (row.get("assigned_conservative_name") or "").strip()
    return ""


def _literature_match_status(row: dict[str, str]) -> str:
    return str(row.get("substance_literature_match_status", "") or "").strip()


def _literature_doi_url(row: dict[str, str]) -> str:
    url = str(row.get("substance_literature_url", "") or "").strip()
    doi = str(row.get("substance_literature_doi", "") or "").strip()
    return url or (f"https://doi.org/{doi}" if doi else "")


def _result_candidate_name(row: dict[str, str]) -> str:
    if row.get("screening_status") in GROUP_SCREENING_STATUSES:
        if str(row.get("candidate_name") or "").strip().lower() in {"", "unidentified", "unknown", "unknown compound", "unidentified compound"}:
            return "未命名参考（仅谱图匹配）"
        return "候选：" + str(row.get("candidate_name") or "未命名参考")
    literature_status = _literature_match_status(row)
    if literature_status == "strong_literature_ms_match":
        paper_name = str(
            row.get("substance_literature_tentative_name")
            or row.get("substance_literature_candidate")
            or ""
        ).strip()
        if paper_name:
            return paper_name
    if literature_status in CUSTOM_LITERATURE_SCREENING_STATUSES:
        paper_name = str(row.get("substance_literature_candidate", "") or "").strip()
        independent = _display_independent_identity(row)
        if paper_name and independent:
            return f"{independent} | 论文粗筛：{paper_name}"
        if paper_name:
            return f"论文粗筛：{paper_name}"
    independent = _display_independent_identity(row)
    if independent:
        return independent
    assigned = str(row.get("assigned_conservative_name", "") or "").strip()
    return assigned if assigned.lower() in {"unknown feature", "unknown ms2-linked chromatographic feature"} else "未命名峰"


def _result_filter_accepts(row: dict[str, str], selected_filter: str) -> bool:
    if row.get("screening_status") in GROUP_SCREENING_STATUSES:
        if selected_filter=='可回查候选（名称暂定）':return is_retraceable(row)
        if selected_filter=='未通过回查条件':return not is_retraceable(row)
        if selected_filter=='旧版未计算质量':return not row.get('quality_status')
        if selected_filter=='仅质量复核合格':return row.get('quality_status')=='pass'
        if selected_filter=='质量待核／未评估':return row.get('quality_status')!='pass'
        if selected_filter=='花色苷名称线索（待核）':return row.get('target_relation')=='target_reference_name_hint_review'
        if selected_filter=='其他类别／类别待核':return row.get('target_relation') not in {'target_reference_name_hint_review','not_requested'}
        if selected_filter == "单碎片支持":
            return row.get('fragment_evidence_level') == 'single_fragment_support'
        if selected_filter == "多碎片支持":
            return row.get('fragment_evidence_level') == 'multiple_fragment_support' or row.get('screening_status') == 'group_ms1_two_fragment_screening_only'
        if selected_filter == "课题组 MS1+≥2 MS2 筛查":
            return str(row.get('ms2_matched_count', '0')).isdigit() and int(row['ms2_matched_count']) >= 2
        if selected_filter == "实验谱库匹配":
            return row.get("match_source") == "public"
        if selected_filter == "文献碎片筛查":
            return row.get("match_source") == "literature"
        return selected_filter in {"课题组 MS1+MS2 统一筛查", "全部审计"}
    if selected_filter in {"课题组 MS1+MS2 统一筛查", "课题组 MS1+≥2 MS2 筛查", "单碎片支持", "多碎片支持"}:
        return False
    literature_status = _literature_match_status(row)
    if selected_filter == "论文 MS1+MS2 强匹配":
        return literature_status == "strong_literature_ms_match"
    if selected_filter == "论文 MS2 部分匹配":
        return literature_status == "partial_literature_ms_match"
    if selected_filter == "论文自定义阈值粗筛":
        return literature_status == "custom_threshold_literature_screening_only"
    if selected_filter == "实验谱库匹配":
        return str(row.get("substance_library_reference_status", "") or "") == "strong_experimental_match"
    if selected_filter == "算法候选":
        return bool(_display_independent_identity(row)) and not literature_status
    if selected_filter == "未知峰":
        return _result_candidate_name(row) == "未命名峰"
    return True


def _script_names_from_command(command: Any) -> list[str]:
    if not isinstance(command, list):
        return []
    names: list[str] = []
    for part in command:
        text = str(part)
        if text.lower().endswith(".py"):
            names.append(Path(text).name)
    return names


def _scripts_from_progress_event(event: dict[str, Any]) -> list[str]:
    step_text = str(event.get("step", "") or "").strip().lower()
    haystack = " ".join(
        str(value or "")
        for value in [
            event.get("step", ""),
            event.get("message", ""),
            event.get("artifact", ""),
            event.get("log", ""),
        ]
    ).lower()
    scripts: list[str] = []
    if step_text in {"pipeline", "final_pipeline"}:
        scripts.append("run_final_lcmsms_pipeline.py")
    rules: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
        (("intake_agent", "strict entry gate", "sample-intake", "sample intake"), ("run_lcmsms_analysis_agent.py",)),
        (("conversion", "mzml", "mgf conversion"), ("convert_raw_dual_route.py",)),
        (("proteowizard",), ("ensure_proteowizard.py", "convert_raw_dual_route.py")),
        (("dad_targeted", "wavelength", "dad/pda"), ("select_plant_literature_targets.py",)),
        (("knowledge_targets", "route knowledge targets"), ("select_plant_literature_targets.py", "target_backsearch_raw_features.py")),
        (("00_auto_raw_feature_universe", "raw feature universe", "ms2 原始候选宇宙"), ("discover_from_mgf.py",)),
        (("00b_mzmine_formal_batch", "mzmine formal batch"), ("prepare_mzmine_formal_batch.py",)),
        (("00_independent_full_raw_target_rescue", "target_backsearch_audit", "目标已回搜", "目标回搜"), ("target_backsearch_raw_features.py", "score_target_coverage.py")),
        (("01_feature_first_fresh_screening", "feature-first"), ("build_feature_first_fresh_screening.py",)),
        (("01a_feature_mgf_ms2_link_audit", "feature_mgf_ms2_link_audit", "ms1-ms2 同峰链接"), ("link_feature_table_to_mgf.py",)),
        (("01b_candidate_mgf_from_features",), ("build_candidate_mgf_from_features.py",)),
        (("01c_extract_targeted_eic_peak_images", "eic 峰图进度", "eic_images_written"), ("extract_eic_peak_images.py",)),
        (("01c_merge_eic_feature_peak_evidence", "feature_peak_evidence_audit", "eic 峰真实性证据"), ("audit_feature_peak_evidence.py",)),
        (("02_candidate_to_feature_same_peak", "candidate_to_feature_ms1_ms2_same_peak_audit", "同峰审计"), ("audit_candidate_to_feature_same_peak.py",)),
        (("03_isotope_adduct_grouping", "isotope_adduct_feature_groups"), ("group_isotopes_adducts.py",)),
        (("04_strict_same_peak_refinement", "strict_same_peak"), ("refine_strict_same_peak_candidates.py",)),
        (("04a_candidate_identity_assignment", "candidate identity"), ("build_candidate_identity_assignment.py",)),
        (("04a0_pubchem_local_cache", "pubchem"), ("build_pubchem_local_cache.py", "query_pubchem_ms_spectral_info.py")),
        (("04b_precursor_adduct_audit",), ("audit_precursor_adduct_consistency.py",)),
        (("04c_ms1_ms2_identity_consistency",), ("audit_ms1_ms2_identity_consistency.py",)),
        (("04d_plant_tissue_plausibility",), ("build_plant_tissue_plausibility_gate.py",)),
        (("04e_peak_coelution_isomer_gate",), ("build_peak_coelution_isomer_gate.py",)),
        (("05_paper_gap_audit",), ("build_paper_gap_audit.py",)),
        (("06_blank_qc_main_table_gate", "blank/qc"), ("apply_blank_qc_main_table_gate.py",)),
        (("06b_human_like_candidate_review", "候选复核卡进度", "candidate_cards_written"), ("build_human_like_candidate_review.py",)),
        (("07_standard_priority_list",), ("build_standard_priority_list.py",)),
        (("08_final_reporting_tables", "supplementary_review"), ("split_final_reporting_tables.py",)),
        (("09_final_table_image", "final_reporting_table.png"), ("render_final_paper_table_image.py",)),
        (("10_manuscript_text",), ("generate_manuscript_text.py",)),
        (("workflow_gate", "postflight"), ("build_workflow_gate_manifest.py",)),
        (("peakview/vendor route", "peakview_fast_route", "peakview route"), ("run_peakview_escalation_controller.py", "run_peakview_fast_route_review.py")),
    ]
    for tokens, names in rules:
        if any(token in haystack for token in tokens):
            for name in names:
                if name not in scripts:
                    scripts.append(name)
    return scripts


def _short_text(value: str, limit: int = 95) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _short_multiline_text(value: str, limit: int = 180) -> str:
    text = "\n".join(" ".join(line.split()) for line in str(value or "").splitlines())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _clean_source_text(value: Any) -> str:
    """Normalize publisher markup for compact, plain-text evidence views."""
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _compact_path(value: str, limit: int = 92) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    path = Path(text)
    tail = f"{path.parent.name}\\{path.name}" if path.name else text[-limit:]
    prefix = text[: max(12, limit - len(tail) - 5)]
    return f"{prefix}...\\{tail}"


def _script_display_name(script: str, limit: int = 34) -> str:
    name = Path(script).name.removesuffix(".py").replace("_", " ")
    return _short_text(name, limit)


class LevelCard(CardWidget):
    def __init__(self, level: str, title: str, desc: str) -> None:
        super().__init__()
        self.setFixedHeight(90)
        self.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:12px;}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(8)

        self.badge = QLabel(level)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setFixedWidth(50)
        layout.addWidget(self.badge)

        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        self.title_label = StrongBodyLabel(title)
        self.desc_label = CaptionLabel(_short_text(desc, 24))
        self.desc_label.setWordWrap(True)
        self.desc_label.setStyleSheet("color:#667085;")
        text_box.addWidget(self.title_label)
        text_box.addWidget(self.desc_label)
        layout.addLayout(text_box, 1)

        self.state_label = CaptionLabel("等待")
        self.state_label.setFixedWidth(44)
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.state_label)
        self.set_state("等待")

    def set_state(self, state: str) -> None:
        color, bg = {
            "通关": ("#067647", "#dcfae6"),
            "战斗中": ("#4338ca", "#eef2ff"),
            "卡住": ("#b42318", "#fff0ed"),
            "等待": ("#667085", "#f2f4f7"),
        }.get(state, ("#667085", "#f2f4f7"))
        self.badge.setStyleSheet(
            f"border-radius:6px;background:{bg};color:{color};font-weight:800;padding:4px;"
        )
        self.state_label.setText(state)
        self.state_label.setStyleSheet(f"color:{color};font-weight:700;")


class AnalystPulse(CardWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setStyleSheet(
            "CardWidget{background:#f0fdfa;border:1px solid #99f6e4;border-radius:8px;}"
            "QLabel{background:transparent;}"
        )
        self._tick = 0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(12)

        self.ring = ProgressRing()
        self.ring.setFixedSize(54, 54)
        self.ring.setValue(0)
        layout.addWidget(self.ring)

        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        self.status = QLabel("等待样品")
        self.status.setFont(QFont("Microsoft YaHei UI", 18, QFont.Weight.Bold))
        self.status.setStyleSheet("color:#101828;")
        self.thought = BodyLabel("选择样本与原始文件后启动；系统会保留每一步证据和阻塞原因。")
        self.thought.setWordWrap(True)
        self.thought.setStyleSheet("color:#344054;")
        self.evidence = CaptionLabel("证据状态：未开始")
        self.evidence.setStyleSheet("color:#667085;")
        text_box.addWidget(self.status)
        text_box.addWidget(self.thought)
        text_box.addWidget(self.evidence)
        layout.addLayout(text_box, 1)

    def animate(self, active: bool) -> None:
        if not active:
            self.ring.setValue(0)
            return
        self._tick = (self._tick + 5) % 100
        self.ring.setValue(max(10, self._tick))

    def update_text(self, status: str, thought: str, evidence: str, severity: str) -> None:
        colors = {"ok": "#067647", "warn": "#b54708", "bad": "#b42318", "idle": "#101828"}
        self.status.setText(status)
        self.status.setStyleSheet(f"color:{colors.get(severity, '#344054')};")
        self.thought.setText(thought)
        self.evidence.setText(evidence)


class ScriptBattlePanel(CardWidget):
    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #ebe7df;border-radius:8px;}")
        self.config = config
        self.catalog_rows = self._load_catalog()
        self._scan_index = 0
        self._row_by_script: dict[str, int] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("流程模块与内部脚本")
        title.setFont(QFont("Microsoft YaHei UI", 20, QFont.Weight.Bold))
        title.setStyleSheet("color:#111111;")
        title_box.addWidget(title)
        self.summary_label = CaptionLabel(
            f"{len(MODULE_SPECS)} 个 Agent 流程模块 · {len(self.catalog_rows)} 个内部脚本；未触发不等于无用。"
        )
        self.summary_label.setStyleSheet("color:#7a746b;")
        title_box.addWidget(self.summary_label)
        top.addLayout(title_box, 1)

        self.filter_box = ComboBox()
        self.filter_box.addItems(["全部", "主链必跑", "本次调用", "正在执行", "阻塞/失败", "可选未触发"])
        self.filter_box.setFixedWidth(132)
        self.filter_box.currentTextChanged.connect(lambda _text: self.render({}))
        top.addWidget(self.filter_box)
        layout.addLayout(top)

        self.current_label = QLabel("当前关卡：无")
        self.current_label.setStyleSheet(
            "QLabel{background:#111111;color:#ffffff;border-radius:8px;padding:10px 12px;font-weight:800;}"
        )
        layout.addWidget(self.current_label)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["状态", "关卡", "脚本", "本次", "作用", "职责"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setStyleSheet(
            "QTableWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;outline:none;"
            "selection-background-color:#dff1ee;selection-color:#17262c;alternate-background-color:#f7f9fb;}"
            "QTableWidget::item{border:none;padding:7px 6px;outline:none;}"
            "QTableWidget::item:selected,QTableWidget::item:selected:active,"
            "QTableWidget::item:selected:!active,QTableView::item:selected{"
            "background:#dff1ee;color:#17262c;border:0px solid transparent;outline:0;}"
            "QHeaderView::section{background:#f7f9fb;color:#65757c;font-weight:700;border:none;"
            "border-bottom:1px solid #d8e0e4;padding:8px 6px;}"
        )
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        self.render({})

    def _load_catalog(self) -> list[dict[str, str]]:
        catalog = DesktopToolService(self.config).ensure_script_catalog()
        rows = _read_csv(catalog)
        if not rows:
            rows = _read_csv(
                self.config.run_root
                / "_skill_audit_selfcheck"
                / "role_catalog"
                / "script_role_catalog.csv"
            )
        rows.sort(
            key=lambda row: (
                MODULE_ORDER.get(row.get("module", ""), 99),
                0 if row.get("script") == "run_final_lcmsms_pipeline.py" else 1,
                row.get("script", ""),
            )
        )
        return rows

    def default_status(self, row: dict[str, str]) -> str:
        weight = row.get("decision_weight", "")
        if weight in {"decisive_for_all_full_runs", "decisive_for_active_route"}:
            return "待执行"
        return "可选未触发"

    def render(self, states: dict[str, dict[str, str]]) -> None:
        selected_filter = self.filter_box.currentText() if self.filter_box else "全部"
        visible_rows: list[tuple[dict[str, str], dict[str, str]]] = []
        for row in self.catalog_rows:
            script = row.get("script", "")
            state = states.get(script, {})
            status = state.get("status") or self.default_status(row)
            used = state.get("used", "否")
            if selected_filter == "主链必跑" and row.get("run_in_every_dataset") != "yes":
                continue
            if selected_filter == "本次调用" and used != "是":
                continue
            if selected_filter == "正在执行" and status != "正在执行":
                continue
            if selected_filter == "阻塞/失败" and status not in {"阻塞", "失败"}:
                continue
            if selected_filter == "可选未触发" and status != "可选未触发":
                continue
            visible_rows.append((row, state))

        self.table.setRowCount(len(visible_rows))
        self._row_by_script.clear()
        complete = 0
        called = 0
        blocked = 0
        running_script = ""
        for row_index, (row, state) in enumerate(visible_rows):
            script = row.get("script", "")
            self._row_by_script[script] = row_index
            status = state.get("status") or self.default_status(row)
            used = state.get("used", "否")
            if status == "已完成":
                complete += 1
            if used == "是":
                called += 1
            if status in {"阻塞", "失败"}:
                blocked += 1
            if status == "正在执行":
                running_script = script
            level, level_title = MODULE_TO_LEVEL.get(row.get("module", ""), ("辅助", row.get("module", "")))
            values = [
                status,
                f"{level} {level_title}",
                script,
                used,
                self._decision_label(row.get("decision_weight", "")),
                self._role_text(row),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(self._tooltip(row, state))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row_index, column, item)
            self._paint_row(row_index, status)

        total = len(self.catalog_rows)
        if running_script:
            self.current_label.setText(f"当前关卡：{running_script}")
        elif called:
            self.current_label.setText("当前关卡：本轮没有正在执行的脚本，等待下一步事件")
        else:
            self.current_label.setText("当前关卡：未开始，正在巡检脚本地图")
        self.summary_label.setText(
            f"脚本 {total} 个 · 本次 {called} · 完成 {complete} · 阻塞/失败 {blocked}"
        )
        self.table.resizeRowsToContents()

    def tick_idle_highlight(self) -> None:
        if self.table.rowCount() == 0:
            return
        self._scan_index = (self._scan_index + 1) % self.table.rowCount()
        self.table.selectRow(self._scan_index)

    def _paint_row(self, row_index: int, status: str) -> None:
        color, bg = STATUS_COLORS.get(status, STATUS_COLORS["待执行"])
        for column in range(self.table.columnCount()):
            item = self.table.item(row_index, column)
            if not item:
                continue
            item.setForeground(QColor(color))
            item.setBackground(QColor(bg))
        self.table.item(row_index, 0).setText(f"● {status}")

    def _decision_label(self, value: str) -> str:
        return {
            "decisive_for_all_full_runs": "全流程总控",
            "decisive_for_active_route": "主链必跑",
            "conditional_decisive_for_feature_extraction": "找峰条件必跑",
            "conditional_decisive_for_identity_annotation": "命名条件必跑",
            "conditional_decisive_for_peak_evidence": "峰证据条件必跑",
            "conditional_decisive_for_target_backsearch": "目标回搜条件必跑",
            "conditional_decisive_for_intake_conversion": "转换条件必跑",
            "decisive_for_skill_release_not_for_each_sample": "发布审计",
            "supporting_or_legacy_review": "支援/待合并",
        }.get(value, value or "-")

    def _role_text(self, row: dict[str, str]) -> str:
        script = row.get("script", "")
        action = self._script_action_cn(script, row.get("module", ""))
        output = self._output_cn(row.get("module", ""))
        trigger = self._trigger_cn(row.get("decision_weight", ""))
        return _short_text(f"{action}；输出：{output}；触发：{trigger}", 130)

    def _script_action_cn(self, script: str, module: str) -> str:
        stem = script.removesuffix(".py")
        exact = {
            "run_final_lcmsms_pipeline.py": "总编排整条 LC-MS/MS 证据链",
            "run_lcmsms_analysis_agent.py": "检查样品信息和入口闸门",
            "preflight_analysis_toolchain.py": "检查 ProteoWizard、MZmine、SIRIUS、PeakView 等工具",
            "convert_raw_dual_route.py": "把原始数据转换成 mzML/MGF",
            "link_feature_table_to_mgf.py": "把特征表峰和 MGF 二级谱按 m/z/RT 链接",
            "audit_candidate_to_feature_same_peak.py": "审计 MS1 和 MS2 是否属于同一个峰",
            "extract_eic_peak_images.py": "为候选生成 EIC 峰图证据",
            "audit_feature_peak_evidence.py": "审计峰真实性、峰顶和边界证据",
            "target_backsearch_raw_features.py": "把文献/历史/人工目标回搜到原始特征中",
            "build_literature_corpus.py": "批量建立可追溯的植物 LC-MS 文献题录库",
            "match_feature_literature_ms_evidence.py": "按前体、极性和碎片把当前峰匹配到具体文献",
            "merge_manual_target_evidence_into_master.py": "把回搜到的目标证据合并进主证据表",
            "build_candidate_identity_assignment.py": "按当前证据给候选保守命名",
            "build_human_like_candidate_review.py": "模拟人工复核逻辑但只使用硬证据",
            "apply_blank_qc_main_table_gate.py": "按 blank/QC 缺失或证据不足降级主表资格",
            "split_final_reporting_tables.py": "拆分主表、补充复核表和不报告表",
            "build_script_role_catalog.py": "生成静态脚本职责与调用目录",
            "build_script_value_audit.py": "核对脚本的真实运行、产物、下游消费和基准价值",
            "audit_skill_scripts.py": "检查脚本是否能编译、help 是否可用、是否孤儿脚本",
            "audit_skill_strictness.py": "检查 skill 是否违反严格执行规则",
        }
        if script in exact:
            return exact[script]
        patterns = [
            ("sirius", "接入 SIRIUS 公式/结构候选证据"),
            ("pubchem", "接入 PubChem 名称、结构或候选信息"),
            ("gnps", "接入 GNPS/公共谱库证据"),
            ("metfrag", "接入 MetFrag 候选碎片解释"),
            ("library", "处理谱库匹配或库证据"),
            ("mzmine", "处理 MZmine 特征表或批处理路线"),
            ("msdial", "处理 MS-DIAL 特征表或导出路线"),
            ("openms", "处理 OpenMS 特征表路线"),
            ("feature", "生成、转换或审计色谱特征表"),
            ("peakview", "处理 PeakView/SCIEX 候选级峰证据"),
            ("vendor", "处理厂商软件导出的峰证据"),
            ("eic", "生成或审计 EIC 峰证据"),
            ("sic", "生成或审计 SIC/XIC 峰证据"),
            ("same_peak", "判断 MS1、MS2 与峰是否同源"),
            ("adduct", "处理同位素、加合物或去重分组"),
            ("isotope", "处理同位素、加合物或去重分组"),
            ("target", "处理靶向目标、回搜或覆盖率审计"),
            ("manual", "处理人工/历史/截图目标对比与合并"),
            ("reference", "处理参考表、文献表或人工表证据"),
            ("blank", "处理 blank/QC 缺失、污染或降级逻辑"),
            ("qc", "处理 blank/QC 缺失、污染或降级逻辑"),
            ("report", "生成报告、表格、图片或论文文本"),
            ("render", "渲染最终表格或可视化文件"),
            ("manuscript", "生成论文式文字或表格说明"),
            ("count", "统计最终候选数量和漏检阶梯"),
            ("route", "推断样品路线、植物部位或极性"),
            ("entry_gate", "执行入口闸门和元数据一致性检查"),
            ("proteowizard", "检查或调用 ProteoWizard 转换能力"),
            ("raw", "处理原始文件、转换或原始证据入口"),
            ("audit", "审计证据链、脚本质量或方法完整性"),
            ("diagnose", "诊断工具或流程失败原因"),
        ]
        lower = stem.lower()
        for token, text in patterns:
            if token in lower:
                return text
        return {
            "intake_conversion": "处理入口、转换或路线推断",
            "feature_extraction": "处理找峰、特征表或特征链接",
            "peak_evidence": "处理峰真实性和峰图证据",
            "target_backsearch": "处理目标回搜和漏检审计",
            "identity_annotation": "处理候选命名和注释证据",
            "reporting": "处理最终报告和交付物",
            "quality_audit": "处理发布和质量审计",
            "optional_helpers": "辅助函数或可合并支援路线",
        }.get(module, "路线专用脚本")

    def _output_cn(self, module: str) -> str:
        return {
            "orchestrator": "最终 manifest、证据主表、数量阶梯",
            "intake_conversion": "入口状态、路线、转换文件或工具预检结果",
            "feature_extraction": "特征表、MS2 链接审计或失败状态",
            "peak_evidence": "EIC/PeakView 证据、峰真实性审计或阻塞原因",
            "target_backsearch": "目标回搜、漏检审计、覆盖率结果",
            "identity_annotation": "保守候选名、碎片/库/SIRIUS/PubChem 支持",
            "reporting": "主表、补充表、不报告表、论文文字或图片",
            "quality_audit": "脚本审计、严格性审计、角色目录",
            "optional_helpers": "路线专用中间文件或辅助结果",
        }.get(module, "路线专用输出")

    def _trigger_cn(self, decision_weight: str) -> str:
        return {
            "decisive_for_all_full_runs": "每次完整分析都必须跑",
            "decisive_for_active_route": "主流程激活时必须跑",
            "conditional_decisive_for_feature_extraction": "需要正式找峰/特征表时跑",
            "conditional_decisive_for_identity_annotation": "需要命名、库、SIRIUS 或候选解释时跑",
            "conditional_decisive_for_peak_evidence": "需要 EIC/PeakView/峰真实性证据时跑",
            "conditional_decisive_for_target_backsearch": "有历史、文献、人工或知识库目标时跑",
            "conditional_decisive_for_intake_conversion": "需要入口、转换、工具诊断时跑",
            "decisive_for_skill_release_not_for_each_sample": "发布或自检 skill 时跑",
            "supporting_or_legacy_review": "被主流程调用或整理合并时才跑",
        }.get(decision_weight, "按路线条件触发")

    def _tooltip(self, row: dict[str, str], state: dict[str, str]) -> str:
        return "\n".join(
            [
                f"脚本：{row.get('script', '')}",
                f"模块：{row.get('module', '')}",
                f"触发：{row.get('trigger_condition', '')}",
                f"输入：{row.get('required_input', '')}",
                f"输出：{row.get('primary_output', '')}",
                f"当前：{state.get('status', self.default_status(row))}",
                f"原因：{state.get('reason', '-')}",
            ]
        )


class ScriptChip(QLabel):
    def __init__(self, script: str, status: str, tooltip: str) -> None:
        super().__init__()
        self.script = script
        self.setFixedHeight(34)
        self.setMinimumWidth(150)
        self.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.setToolTip(tooltip)
        self.setText(self._label(script, status))
        self._apply_style(status)

    def _label(self, script: str, status: str) -> str:
        icon = {
            "已完成": "✓",
            "正在执行": "▶",
            "阻塞": "!",
            "失败": "!",
            "已调用": "•",
            "待执行": "○",
            "可选未触发": "·",
        }.get(status, "○")
        name = _script_display_name(script, 30)
        return f" {icon}  {name}"

    def _apply_style(self, status: str) -> None:
        color, bg, border = {
            "已完成": ("#047857", "#ecfdf5", "#b7ebc6"),
            "正在执行": ("#9a4b16", "#fff1e6", "#ffc99f"),
            "阻塞": ("#b42318", "#fff0ed", "#ffb4a8"),
            "失败": ("#b42318", "#fff0ed", "#ffb4a8"),
            "已调用": ("#1d4ed8", "#eff6ff", "#bfdbfe"),
            "待执行": ("#4b5563", "#f8f7f3", "#e8e2d8"),
            "可选未触发": ("#8a8178", "#fbfaf7", "#eee9df"),
        }.get(status, ("#4b5563", "#f8f7f3", "#e8e2d8"))
        self.setStyleSheet(
            "QLabel{"
            f"background:{bg};color:{color};border:1px solid {border};border-radius:12px;"
            "padding:5px 10px;font-weight:800;"
            "}"
        )


class AtelierScriptPanel(ScriptBattlePanel):
    def __init__(self, config: AppConfig) -> None:
        CardWidget.__init__(self)
        self.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #ebe7df;border-radius:10px;}")
        self.config = config
        self.catalog_rows = self._load_catalog()
        self._scan_index = 0
        self._chips: list[ScriptChip] = []
        self._spark_tick = 0
        self._last_states: dict[str, dict[str, str]] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title = QLabel("分析流程")
        title.setFont(QFont("Microsoft YaHei UI", 24, QFont.Weight.Bold))
        title.setStyleSheet("color:#111111;")
        title_box.addWidget(title)
        self.summary_label = CaptionLabel("默认只显示已解锁工序和本次调用模块。")
        self.summary_label.setStyleSheet("color:#7a746b;font-weight:600;")
        title_box.addWidget(self.summary_label)
        top.addLayout(title_box, 1)

        self.filter_box = ComboBox()
        self.filter_box.addItems(["流程视图", "本次调用", "正在执行", "阻塞/失败", "主链必跑"])
        self.filter_box.setFixedWidth(132)
        self.filter_box.currentTextChanged.connect(lambda _text: self.render(self._last_states))
        top.addWidget(self.filter_box)
        layout.addLayout(top)

        self.current_card = QWidget()
        self.current_card.setObjectName("CurrentStepCard")
        self.current_card.setFixedHeight(104)
        self.current_card.setStyleSheet(
            "QWidget#CurrentStepCard{background:#fffaf0;border:1px solid #e0b24a;border-radius:14px;}"
        )
        current_layout = QVBoxLayout(self.current_card)
        current_layout.setContentsMargins(18, 12, 18, 12)
        current_layout.setSpacing(5)
        self.current_phase_label = CaptionLabel("当前工序")
        self.current_phase_label.setStyleSheet("color:#8a5a00;font-weight:900;")
        self.current_script_label = QLabel("未开始")
        self.current_script_label.setFont(QFont("Microsoft YaHei UI", 20, QFont.Weight.Bold))
        self.current_script_label.setStyleSheet("color:#111111;")
        self.current_reason_label = CaptionLabel("等待样品进入证据链")
        self.current_reason_label.setStyleSheet("color:#6f5a33;")
        self.current_spark_label = CaptionLabel("···")
        self.current_spark_label.setStyleSheet("color:#9a6b12;font-weight:900;letter-spacing:0px;")
        current_layout.addWidget(self.current_phase_label)
        current_layout.addWidget(self.current_script_label)
        current_layout.addWidget(self.current_reason_label)
        current_layout.addWidget(self.current_spark_label)
        layout.addWidget(self.current_card)

        legend = QLabel("默认展示主流程路线；运行后按真实状态逐段推进。")
        legend.setStyleSheet("color:#7a746b;font-weight:700;padding-left:2px;")
        layout.addWidget(legend)

        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")
        self.map_holder = QWidget()
        self.map_layout = QVBoxLayout(self.map_holder)
        self.map_layout.setContentsMargins(0, 0, 0, 0)
        self.map_layout.setSpacing(12)
        self.scroll.setWidget(self.map_holder)
        layout.addWidget(self.scroll, 1)
        self.render({})

    def render(self, states: dict[str, dict[str, str]]) -> None:
        self._last_states = states or self._last_states
        states = self._last_states
        selected_filter = self.filter_box.currentText() if self.filter_box else "流程视图"
        rows = self._filtered_rows(states, selected_filter)
        grouped: dict[str, list[tuple[dict[str, str], dict[str, str], str]]] = {}
        for row, state, status in rows:
            grouped.setdefault(row.get("module", "optional_helpers"), []).append((row, state, status))

        self._clear_map()
        self._chips = []
        self._spark_tick += 1
        complete = 0
        called = 0
        blocked = 0
        running: tuple[str, str, str] | None = None
        route_preview = selected_filter == "流程视图" and not states
        preview_modules = CORE_ROUTE_MODULES if route_preview else set()
        shown_modules = 0
        for module, level, title, desc in PIPELINE_LEVELS:
            items = grouped.get(module, [])
            if not items and module not in preview_modules:
                continue
            shown_modules += 1
            counts = self._count_statuses(items)
            complete += counts.get("已完成", 0)
            called += sum(1 for _row, state, _status in items if state.get("used") == "是")
            blocked += counts.get("阻塞", 0) + counts.get("失败", 0)
            for row, state, status in items:
                if status == "正在执行":
                    running = (title, row.get("script", ""), state.get("reason", ""))
            self.map_layout.addWidget(self._module_card(level, title, desc, items, counts))

        self.map_layout.addStretch(1)
        total = len(self.catalog_rows)
        if selected_filter == "流程视图" and not states:
            self.summary_label.setText(
                f"路线预览 · 主流程 {shown_modules} 段 · 本次 0 · 完成 0 · 阻塞/失败 0"
            )
        elif selected_filter == "流程视图":
            self.summary_label.setText(f"流程视图 · 已解锁 {len(grouped)} 段 · 本次 {called} · 完成 {complete} · 阻塞/失败 {blocked}")
        else:
            self.summary_label.setText(f"脚本 {total} 个 · 本次 {called} · 完成 {complete} · 阻塞/失败 {blocked}")
        if running:
            self.current_phase_label.setText(f"正在执行：{running[0]}")
            self.current_script_label.setText(_script_display_name(running[1], 46))
            self.current_reason_label.setText(_short_text(running[2] or "正在执行当前脚本", 120))
            self._set_current_card_style("running")
        elif called:
            last_module = self._last_unlocked_module(states)
            self.current_phase_label.setText(f"已推进到：{MODULE_TO_LEVEL.get(last_module, ('', '等待下一步'))[1]}")
            self.current_script_label.setText("等待下一步")
            self.current_reason_label.setText("本轮暂无正在执行的脚本，等待下一个事件。")
            self._set_current_card_style("done")
        else:
            self.current_phase_label.setText("当前工序")
            self.current_script_label.setText("未开始")
            self.current_reason_label.setText("等待样品进入证据链。")
            self._set_current_card_style("idle")

    def tick_idle_highlight(self) -> None:
        return

    def _set_current_card_style(self, state: str) -> None:
        frames = ["▰▱▱▱▱▱", "▰▰▱▱▱▱", "▰▰▰▱▱▱", "▰▰▰▰▱▱", "▰▰▰▰▰▱", "▰▰▰▰▰▰"]
        self.current_spark_label.setText(frames[self._spark_tick % len(frames)])
        if state == "running":
            self.current_card.setStyleSheet(
                "QWidget#CurrentStepCard{background:#fffaf0;border:1px solid #d6a01d;border-radius:14px;}"
            )
        elif state == "done":
            self.current_card.setStyleSheet(
                "QWidget#CurrentStepCard{background:#f0fff4;border:1px solid #87d69d;border-radius:14px;}"
            )
        else:
            self.current_card.setStyleSheet(
                "QWidget#CurrentStepCard{background:#fbfaf7;border:1px solid #e4ded3;border-radius:14px;}"
            )

    def _filtered_rows(
        self, states: dict[str, dict[str, str]], selected_filter: str
    ) -> list[tuple[dict[str, str], dict[str, str], str]]:
        out: list[tuple[dict[str, str], dict[str, str], str]] = []
        unlocked = self._unlocked_modules(states) if selected_filter == "流程视图" else set(MODULE_ORDER)
        for row in self.catalog_rows:
            script = row.get("script", "")
            module = row.get("module", "")
            state = states.get(script, {})
            status = state.get("status") or self.default_status(row)
            used = state.get("used", "否")
            if selected_filter == "流程视图":
                if module not in unlocked:
                    continue
                if used != "是" and row.get("run_in_every_dataset") != "yes":
                    continue
            if selected_filter == "主链必跑" and row.get("run_in_every_dataset") != "yes":
                continue
            if selected_filter == "本次调用" and used != "是":
                continue
            if selected_filter == "正在执行" and status != "正在执行":
                continue
            if selected_filter == "阻塞/失败" and status not in {"阻塞", "失败"}:
                continue
            if selected_filter == "可选未触发" and status != "可选未触发":
                continue
            out.append((row, state, status))
        return out

    def _unlocked_modules(self, states: dict[str, dict[str, str]]) -> set[str]:
        if not states:
            return set(CORE_ROUTE_MODULES)
        max_index = 0
        side_modules: set[str] = set()
        catalog_by_script = {row.get("script", ""): row for row in self.catalog_rows}
        for script, state in states.items():
            row = catalog_by_script.get(script, {})
            module = row.get("module", "")
            status = state.get("status", "")
            if state.get("used") == "是" or status in {"正在执行", "已调用", "已完成", "阻塞", "失败"}:
                if module in CORE_ROUTE_MODULES:
                    max_index = max(max_index, MODULE_ORDER.get(module, 0))
                elif module in SIDE_ROUTE_MODULES:
                    side_modules.add(module)
        core_limit = min(max_index + 1, len(CORE_ROUTE_MODULES) - 1)
        core_modules = {
            module
            for module, index in MODULE_ORDER.items()
            if module in CORE_ROUTE_MODULES and index <= core_limit
        }
        return core_modules | side_modules

    def _last_unlocked_module(self, states: dict[str, dict[str, str]]) -> str:
        unlocked = self._unlocked_modules(states) & CORE_ROUTE_MODULES
        return max(unlocked, key=lambda module: MODULE_ORDER.get(module, 0)) if unlocked else PIPELINE_LEVELS[0][0]

    def _module_card(
        self,
        level: str,
        title: str,
        desc: str,
        items: list[tuple[dict[str, str], dict[str, str], str]],
        counts: dict[str, int],
    ) -> CardWidget:
        card = CardWidget()
        active = counts.get("正在执行", 0) > 0
        blocked = counts.get("阻塞", 0) + counts.get("失败", 0) > 0
        done = counts.get("已完成", 0) and counts.get("正在执行", 0) == 0 and not blocked
        if active:
            card.setStyleSheet("CardWidget{background:#fffaf0;border:1px solid #d6a01d;border-radius:14px;}")
        elif blocked:
            card.setStyleSheet("CardWidget{background:#fff0ed;border:1px solid #ffb4a8;border-radius:14px;}")
        elif done:
            card.setStyleSheet("CardWidget{background:#f0fff4;border:1px solid #b7ebc6;border-radius:14px;}")
        else:
            card.setStyleSheet("CardWidget{background:#fbfaf7;border:1px solid #eee9df;border-radius:14px;}")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        badge = QLabel(level)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(72, 32)
        badge_bg = "#f2c14e" if active else "#111111"
        badge_fg = "#111111" if active else "#ffffff"
        badge.setStyleSheet(f"QLabel{{background:{badge_bg};color:{badge_fg};border-radius:16px;font-weight:900;}}")
        header.addWidget(badge)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        title_label = QLabel(title)
        title_label.setFont(QFont("Microsoft YaHei UI", 16, QFont.Weight.Bold))
        title_label.setStyleSheet("color:#111111;")
        desc_label = CaptionLabel(desc)
        desc_label.setStyleSheet(f"color:{'#8a5a00' if active else '#7a746b'};")
        text_box.addWidget(title_label)
        text_box.addWidget(desc_label)
        header.addLayout(text_box, 1)

        count_label = CaptionLabel(self._count_label(counts, len(items)))
        count_label.setStyleSheet(f"color:{'#8a5a00' if active else '#7a746b'};font-weight:800;")
        header.addWidget(count_label)
        layout.addLayout(header)

        if active:
            boss = QLabel("正在分析这一段：上一步完成后自动推进到下一段")
            boss.setStyleSheet("color:#5c3a00;background:#fff2c7;border:1px solid #edc764;border-radius:8px;padding:8px;font-weight:900;")
            layout.addWidget(boss)

        if not items:
            empty = QLabel("等待本关触发")
            empty.setStyleSheet(
                "QLabel{background:#ffffff;color:#8a8178;border:1px dashed #ddd4c6;"
                "border-radius:10px;padding:9px 12px;font-weight:800;}"
            )
            layout.addWidget(empty)
            return card

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        columns = 3 if len(items) > 4 else 2
        ordered_items = sorted(items, key=lambda item: self._status_rank(item[2]))
        for index, (row, state, status) in enumerate(ordered_items):
            chip = ScriptChip(row.get("script", ""), status, self._tooltip(row, state))
            self._chips.append(chip)
            grid.addWidget(chip, index // columns, index % columns)
        layout.addLayout(grid)
        return card

    def _status_rank(self, status: str) -> int:
        return {
            "正在执行": 0,
            "阻塞": 1,
            "失败": 1,
            "已完成": 2,
            "已调用": 3,
            "待执行": 4,
            "可选未触发": 5,
        }.get(status, 6)

    def _count_statuses(self, items: list[tuple[dict[str, str], dict[str, str], str]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for _row, _state, status in items:
            counts[status] = counts.get(status, 0) + 1
        return counts

    def _count_label(self, counts: dict[str, int], total: int) -> str:
        return " · ".join(
            [
                f"{total} scripts",
                f"完成 {counts.get('已完成', 0)}",
                f"运行 {counts.get('正在执行', 0)}",
                f"阻塞 {counts.get('阻塞', 0) + counts.get('失败', 0)}",
            ]
        )

    def _clear_map(self) -> None:
        while self.map_layout.count():
            item = self.map_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


class WavelengthOption(QWidget):
    def __init__(self, wavelength: str, purpose: str, note: str, selected: bool) -> None:
        super().__init__()
        self.setObjectName("WavelengthOption")
        self.wavelength = wavelength
        self._selected = selected
        self.setFixedHeight(58)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(12)

        self.indicator = QLabel()
        self.indicator.setObjectName("WavelengthIndicator")
        self.indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.indicator.setFixedSize(24, 24)
        layout.addWidget(self.indicator)

        wavelength_label = QLabel(f"{wavelength} nm")
        wavelength_label.setFixedWidth(72)
        wavelength_label.setStyleSheet("font-weight:900;color:#111111;")
        layout.addWidget(wavelength_label)

        text_box = QVBoxLayout()
        text_box.setSpacing(1)
        purpose_label = QLabel(_short_text(purpose, 30))
        purpose_label.setStyleSheet("font-weight:800;color:#39342f;")
        note_label = CaptionLabel(_short_text(note, 36))
        note_label.setStyleSheet("color:#7a746b;")
        text_box.addWidget(purpose_label)
        text_box.addWidget(note_label)
        layout.addLayout(text_box, 1)
        self._apply_style()

    def is_selected(self) -> bool:
        return self._selected

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._selected = not self._selected
            self._apply_style()
        super().mousePressEvent(event)

    def _apply_style(self) -> None:
        if self._selected:
            self.indicator.setText("✓")
            self.indicator.setStyleSheet(
                "QLabel#WavelengthIndicator{background:#111111;color:#ffffff;border:1px solid #111111;"
                "border-radius:6px;font-weight:900;}"
            )
            self.setStyleSheet(
                "QWidget#WavelengthOption{background:#fffaf4;border:1px solid #111111;border-radius:10px;}"
            )
        else:
            self.indicator.setText("")
            self.indicator.setStyleSheet(
                "QLabel#WavelengthIndicator{background:#ffffff;color:#ffffff;border:1px solid #b8b1a7;"
                "border-radius:6px;}"
            )
            self.setStyleSheet(
                "QWidget#WavelengthOption{background:#ffffff;border:1px solid #eee9df;border-radius:10px;}"
            )


def _env_default(name: str, default: str) -> str:
    return os.environ.get(name, default).strip() or default


class WavelengthSelector(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.options: dict[str, WavelengthOption] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        selected_env = os.environ.get("PLANTMS_DEFAULT_DAD_WAVELENGTHS", "280")
        selected = {item.strip() for item in selected_env.split(",") if item.strip()}
        for wavelength, purpose, note in WAVELENGTH_ROWS:
            option = WavelengthOption(wavelength, purpose, note, wavelength in selected)
            self.options[wavelength] = option
            layout.addWidget(option)

        custom_row = QHBoxLayout()
        self.custom_wavelength = LineEdit()
        self.custom_wavelength.setPlaceholderText("自定义波长 190-800 nm")
        self.custom_wavelength.setFixedHeight(34)
        add_button = PushButton(FIF.ADD, "添加")
        add_button.setFixedHeight(34)
        add_button.clicked.connect(self._add_custom_wavelength)
        custom_row.addWidget(self.custom_wavelength, 1)
        custom_row.addWidget(add_button)
        layout.addLayout(custom_row)

    def _add_custom_wavelength(self) -> None:
        text = self.custom_wavelength.text().strip()
        try:
            numeric = float(text)
        except ValueError:
            self.custom_wavelength.setText("")
            self.custom_wavelength.setPlaceholderText("请输入 190-800 之间的数字")
            return
        if not 190 <= numeric <= 800:
            self.custom_wavelength.setText("")
            self.custom_wavelength.setPlaceholderText("波长必须在 190-800 nm")
            return
        wavelength = f"{numeric:g}"
        if wavelength not in self.options:
            option = WavelengthOption(wavelength, "自定义", "由用户指定；仅控制 DAD 找峰入口", True)
            self.options[wavelength] = option
            self.layout().insertWidget(max(0, self.layout().count() - 1), option)
        self.custom_wavelength.clear()

    def selected_wavelengths(self) -> list[str]:
        return [wavelength for wavelength, option in self.options.items() if option.is_selected()]


class CompoundClassSelector(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._updating = False
        self.checkboxes: dict[str, QCheckBox] = {}
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(14)
        layout.setVerticalSpacing(6)
        rows = [("all", "全部类别"), *TARGET_CLASS_ROWS]
        for index, (target_id, label) in enumerate(rows):
            checkbox = QCheckBox(label)
            checkbox.setProperty("targetClassId", target_id)
            checkbox.setStyleSheet(
                "QCheckBox{color:#344054;font-weight:700;spacing:7px;}"
                "QCheckBox::indicator{width:17px;height:17px;}"
            )
            checkbox.toggled.connect(
                lambda checked, value=target_id: self._selection_changed(value, checked)
            )
            self.checkboxes[target_id] = checkbox
            layout.addWidget(checkbox, index // 2, index % 2)
        self.checkboxes["all"].setChecked(True)

    def _selection_changed(self, target_id: str, checked: bool) -> None:
        if self._updating or not checked:
            return
        self._updating = True
        try:
            if target_id == "all":
                for value, checkbox in self.checkboxes.items():
                    if value != "all":
                        checkbox.setChecked(False)
            else:
                self.checkboxes["all"].setChecked(False)
        finally:
            self._updating = False

    def selected_target_ids(self) -> list[str]:
        return [target_id for target_id, checkbox in self.checkboxes.items() if checkbox.isChecked()]


class PlantMSFluentApp(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.config = AppConfig.load()
        self.agent = PlantMSAgent(self.config)
        self.desktop_tool_service = DesktopToolService(self.config, self.agent.process_executor)
        self.kb = LiteratureKnowledgeBase(self.config.knowledge_base_dir)
        self.evidence_store = EvidenceStore(self.config.knowledge_base_dir / "plantms_evidence.sqlite")
        self.selected_run_id: str | None = None
        self.inputs: dict[str, LineEdit | ComboBox] = {}
        self.review_checkpoint_checkboxes: dict[str, QCheckBox] = {}
        self.level_cards: dict[str, LevelCard] = {}
        self.stage_table: QTableWidget | None = None
        self.tool_selector: ComboBox | None = None
        self.dad_wavelength_table: WavelengthSelector | None = None
        self.target_class_selector: CompoundClassSelector | None = None
        self.dad_route_status_label: CaptionLabel | None = None
        self.dad_probe_button: PushButton | None = None
        self._dad_probe_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plantms-dad-probe")
        self._dad_probe_future: Future[dict[str, Any]] | None = None
        self._cleanup_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plantms-cache-cleanup")
        self._cleanup_future: Future[dict[str, Any]] | None = None
        self._cleanup_service: CacheCleanupService | None = None
        self._cleanup_phase = ""
        self._cleanup_run_id = ""
        self._cleanup_automatic = False
        self._auto_cleanup_pending: dict[str, tuple[Path, float | None]] = {}
        try:
            self._auto_cleanup_pending={key:(self.config.run_root.resolve(),None) for key,value in read_intents(self.config.run_root).items() if value.get('status')=='pending'}
        except (OSError,ValueError):
            pass  # Never turn an unreadable intent file into deletion instructions.
        self._storage_future: Future[dict[str, Any]] | None = None
        self._inventory_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plantms-storage-inventory")
        self._inventory_future: Future[dict[str, Any]] | None = None
        self._inventory_service: StorageInventoryService | None = None
        self._inventory_result: dict[str, Any] | None = None
        self._inventory_config_token: tuple[str, ...] | None = None
        self._literature_storage_future: Future[dict[str, Any]] | None = None
        self._literature_storage_service: LiteratureStorageService | None = None
        self._literature_storage_phase = ""
        self.result_cleanup_button: PushButton | None = None
        self.history_cleanup_button: PushButton | None = None
        self.history_remove_button: PushButton | None = None
        self.history_restore_button: PushButton | None = None
        self.history_archive_toggle: QCheckBox | None = None
        self.quick_online_status_label: CaptionLabel | None = None
        self.quick_online_start_button: PushButton | None = None
        self.quick_online_open_button: PushButton | None = None
        self._quick_online_eligible = ('', False)
        self.result_cleanup_status_label: CaptionLabel | None = None
        self.history_cleanup_status_label: CaptionLabel | None = None
        self.kb_summary_table: QTableWidget | None = None
        self.kb_evidence_table: QTableWidget | None = None
        self.compound_master_table: QTableWidget | None = None
        self.pure_activity_table: QTableWidget | None = None
        self.mixture_relation_table: QTableWidget | None = None
        self.evidence_relations_table: QTableWidget | None = None
        self.evidence_provenance_table: QTableWidget | None = None
        self.evidence_admission_table: QTableWidget | None = None
        self.evidence_integrity_label: CaptionLabel | None = None
        self.evidence_reviewer_input: LineEdit | None = None
        self.evidence_review_note: LineEdit | None = None
        self.final_preview_table: QTableWidget | None = None
        self.result_feature_list: QListWidget | None = None
        self.result_eic_plot: ScientificEvidencePlot | None = None
        self.result_ms1_plot: ScientificEvidencePlot | None = None
        self.result_ms2_plot: ScientificEvidencePlot | None = None
        self.result_plot_tabs: QTabWidget | None = None
        self.result_candidate_header: QLabel | None = None
        self.final_image_preview: QLabel | None = None
        self.final_output_box: QLabel | None = None
        self.result_run_label: QLabel | None = None
        self.result_status_label: QLabel | None = None
        self.result_metric_labels: dict[str, QLabel] = {}
        self.result_blocker_box: QLabel | None = None
        self.result_filter_combo: ComboBox | None = None
        self.result_search_input: LineEdit | None = None
        self.result_evidence_detail: QLabel | None = None
        self.result_spectrum_detail: QLabel | None = None
        self.result_provenance_detail: QLabel | None = None
        self.result_evidence_doi_button: PushButton | None = None
        self.result_manual_decision_label: QLabel | None = None
        self._selected_result_doi_url = ""
        self._syncing_result_selection = False
        self.environment_box: QLabel | None = None
        self.library_status_label: QLabel | None = None
        self.library_install_button: PushButton | None = None
        self._library_install_process: Any | None = None
        self._library_install_manifest: Path | None = None
        self.literature_scan_status_label: QLabel | None = None
        self.literature_scan_button: PushButton | None = None
        self.literature_scanner_widget: LiteratureScannerWindow | None = None
        self.fulltext_audit_table: QTableWidget | None = None
        self.literature_research_tabs: QTabWidget | None = None
        self.tri_route_batch_table: QTableWidget | None = None
        self.tri_route_status_label: QLabel | None = None
        self.literature_review_queue_table: QTableWidget | None = None
        self.literature_review_reviewer_input: LineEdit | None = None
        self.literature_review_note_input: LineEdit | None = None
        self.tri_route_history_table: QTableWidget | None = None
        self.right_tabs: QTabWidget | None = None
        self.nav_buttons: dict[int, QToolButton] = {}
        self.workflow_context_label: QLabel | None = None
        self.workflow_position_label: QLabel | None = None
        self.ai_workspace_button: PushButton | None = None
        self._last_business_tab_index = 0
        self.overview_tab_index = 0
        self.history_tab_index = 0
        self.literature_tab_index = 0
        self.new_analysis_tab_index = 0
        self.evidence_library_tab_index = 0
        self.activity_prediction_tab_index = 0
        self.system_tab_index = 0
        self.ai_agent_tab_index = -1
        self.final_results_tab_index = 4
        self.ai_agent_page: AiAgentPage | None = None
        self.history_table: QTableWidget | None = None
        self.history_search_input: LineEdit | None = None
        self.history_status_filter: ComboBox | None = None
        self.history_metric_labels: dict[str, QLabel] = {}
        self.overview_selection_label: QLabel | None = None
        self.checkpoint_card: CardWidget | None = None
        self.metadata_confirmation_card: CardWidget | None = None
        self.metadata_confirmation_label: QLabel | None = None
        self.conversion_dependency_card: CardWidget | None = None
        self.checkpoint_title_label: QLabel | None = None
        self.checkpoint_subtitle_label: QLabel | None = None
        self.checkpoint_summary_label: QLabel | None = None
        self.checkpoint_image_label: QLabel | None = None
        self.checkpoint_noise_input: LineEdit | None = None
        self.checkpoint_primary_label: QLabel | None = None
        self.checkpoint_rt_input: LineEdit | None = None
        self.checkpoint_rt_label: QLabel | None = None
        self.checkpoint_rerun_button: PushButton | None = None
        self.overview_body_widget: QWidget | None = None
        self._auto_final_tab_run_id: str | None = None
        self._result_filter_initialized_run_id: str | None = None
        self._last_render_signature: tuple[Any, ...] | None = None
        # The run state is written by a background worker.  Keep the last file
        # mtime so the UI timer does not parse the full JSON once per second
        # when nothing has changed.
        self._last_run_state_mtime_ns: int | None = None
        self._review_preview_signature: tuple[Any, ...] | None = None
        self._review_rows_signature: tuple[Any, ...] | None = None
        self._review_rows_cache: list[dict[str, str]] | ReviewRowFile = []
        self._result_page = 0
        self._result_page_count = 1
        self._result_query = None
        self._result_search_timer = QTimer(self)
        self._result_search_timer.setSingleShot(True)
        self._result_search_timer.setInterval(200)
        self._result_search_timer.timeout.connect(self._refresh_result_filter)
        self._last_run_status = ""
        self._submitting_analysis = False
        self._batch_dialog = None
        self._exit_when_idle=False
        self._background_mode=False
        self._batch_dispatch_enabled=True
        self._background_finished=set()
        self._tray=None
        self._last_batch_tick=0.
        # Restore queues as paused; reboot must not silently read new samples.
        queues=BatchAnalysisService(self.agent)
        for batch in queues.list():
            if not batch.get('paused',True):
                queues.batch_id=batch['batch_id'];queues.paused=True
        self._project_delete_future = None
        self._project_delete_phase = ''
        self._analysis_form_ready = False
        self._review_export_in_progress = False
        self.diagnostics_tab_index = -1

        if isDarkTheme():setTheme(Theme.LIGHT)
        self.setWindowTitle("PlantMS Studio · 植物 LC-MS/MS 证据分析")
        self.resize(1480, 900)
        self.setMinimumSize(1060, 700)
        self.setStyleSheet(
            "QWidget{font-family:'Segoe UI','Microsoft YaHei UI','Microsoft YaHei';background:#eef2f5;color:#17262c;}"
            "QLabel{background:transparent;}"
            "CardWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:5px;}"
            "QTableWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;outline:none;"
            "gridline-color:#e8edef;alternate-background-color:#f7f9fb;"
            "selection-background-color:#dff1ee;selection-color:#17262c;}"
            "QTableWidget::item{padding:4px 7px;border:none;outline:none;}"
            "QTableWidget::item:selected,QTableWidget::item:selected:active,"
            "QTableWidget::item:selected:!active,QTableView::item:selected{"
            "background:#dff1ee;color:#17262c;border:0px solid transparent;outline:0;}"
            "QHeaderView::section{background:#f7f9fb;color:#65757c;font-weight:700;border:none;"
            "border-bottom:1px solid #d8e0e4;padding:6px;}"
            "LineEdit, ComboBox{background:#ffffff;border:1px solid #c5d0d5;border-radius:4px;min-height:30px;}"
            "PushButton, PrimaryPushButton{border-radius:4px;font-weight:700;min-height:30px;}"
        )
        self._build()
        apply_workspace_theme(self)
        self._refresh_knowledge_tables()
        self._refresh_fulltext_audit_table()
        self._refresh_tri_route_tables()
        self._refresh_history_table()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(1000)

    def closeEvent(self, event: QCloseEvent) -> None:
        active=self.agent.active_run_ids()
        queued=self._has_queued_batch()
        if (active or queued) and not self._exit_when_idle:
            box=QMessageBox(self);box.setWindowTitle('分析仍在运行')
            box.setText(f'当前运行 {len(active)} 项。请选择继续后台，或停止当前任务并暂停后续。')
            background=box.addButton('继续后台',QMessageBox.ButtonRole.AcceptRole)
            stop=box.addButton('停止任务后退出',QMessageBox.ButtonRole.DestructiveRole)
            box.addButton('取消关闭',QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(background);box.exec()
            if box.clickedButton()==background:
                if self._continue_background():event.ignore();return
                event.ignore();return
            if box.clickedButton()!=stop:event.ignore();return
            self._batch_dispatch_enabled=False
            queue=BatchAnalysisService(self.agent)
            for batch in queue.list():
                queue.batch_id=batch['batch_id'];queue.paused=True
            for run_id in active:self.agent.request_stop(run_id)
            self._exit_when_idle=True
            self._toast('正在停止','等待本软件拥有的执行任务释放文件；未完成输出不作为最终结果。')
            event.ignore();return
        if active:
            event.ignore();return
        self.timer.stop()
        self._result_search_timer.stop()
        if getattr(self, '_batch_dialog', None) is not None:
            self._batch_dialog.timer.stop()
            self._batch_dialog.deleteLater()
            self._batch_dialog=None
        self._dad_probe_executor.shutdown(wait=False, cancel_futures=False)
        # An in-progress cleanup finishes its current service operation. Never
        # interrupt deletion midway or wait for disk I/O on the GUI thread.
        self._cleanup_executor.shutdown(wait=False, cancel_futures=False)
        if self._inventory_service is not None:
            self._inventory_service.cancel()
        self._inventory_executor.shutdown(wait=False, cancel_futures=True)
        if self._tray is not None:self._tray.hide()
        QApplication.instance().setQuitOnLastWindowClosed(True)
        super().closeEvent(event)

    def _has_queued_batch(self):
        return any(not b.get('paused',True) and any(i['status']=='queued' for i in b['items'])
                   for b in BatchAnalysisService(self.agent).list())

    def _continue_background(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._toast('后台入口不可用','系统托盘不可用，窗口保持打开，分析继续。',error=True);return False
        if self._tray is None:
            self._tray=QSystemTrayIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon),self)
            menu=QMenu(self)
            menu.addAction('打开PlantMS Studio',self._restore_from_tray)
            menu.addAction('退出…',self.close)
            self._tray.setContextMenu(menu)
            self._tray.activated.connect(lambda reason:self._restore_from_tray() if reason==QSystemTrayIcon.ActivationReason.DoubleClick else None)
        QApplication.instance().setQuitOnLastWindowClosed(False)
        self._tray.show();self._background_mode=True;self._background_finished.discard('done')
        if self._batch_dialog is not None:self._batch_dialog.hide()
        self.hide();return True

    def _restore_from_tray(self):
        self.showNormal();self.raise_();self.activateWindow();self._background_mode=False

    def _poll_batch_queues(self):
        if self._batch_dispatch_enabled and time.monotonic()-self._last_batch_tick>=2:
            self._last_batch_tick=time.monotonic()
            queue=BatchAnalysisService(self.agent)
            for batch in queue.list():
                if not batch.get('paused',True) and any(i['status']=='queued' for i in batch['items']):
                    queue.batch_id=batch['batch_id']
                    try:queue.tick()
                    except (OSError,ValueError,RuntimeError) as exc:
                        queue.paused=True;self._toast('队列已暂停',str(exc),error=True)
        if self._exit_when_idle and not self.agent.active_run_ids():
            self.close();return
        if self._background_mode and not self.agent.active_run_ids() and not self._has_queued_batch():
            if self._tray is not None and 'done' not in self._background_finished:
                self._tray.showMessage('批量分析已结束','请打开软件核对完成、失败或需补充的任务。')
                self._background_finished.add('done')

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        tabs = QTabWidget()
        self.right_tabs = tabs
        # Kept off-screen as the runtime state adapter; conditional scripts stay hidden until used.
        self.script_panel = AtelierScriptPanel(self.config)
        tabs.setDocumentMode(True)
        tabs.tabBar().hide()
        tabs.setStyleSheet(
            "QTabWidget::pane{border:none;background:#f5f7f8;}"
        )

        self.overview_tab_index = tabs.addTab(self._center_panel(), "分析进度")
        self.new_analysis_tab_index = tabs.addTab(self._left_panel(), "数据分析")
        self.history_tab_index = tabs.addTab(self._history_page(), "项目")
        self.literature_tab_index = tabs.addTab(self._literature_page(), "文献提取")
        # Keep results at index 4 because background completion and historical
        # releases use this stable position when restoring a finished run.
        self.final_results_tab_index = tabs.addTab(self._final_results_page(), "结果报告")
        self.evidence_library_tab_index = tabs.addTab(self._evidence_library_page(), "证据库")
        self.activity_prediction_tab_index = tabs.addTab(self._activity_prediction_page(), "活性预测")
        self.system_tab_index = tabs.addTab(self._system_page(), "设置与诊断")
        # Do not present unfinished, inert workspaces as workflow choices.
        for notebook in tabs.findChildren(QTabWidget):
            for index in range(notebook.count()):
                if notebook.widget(index).property('unavailableWorkspace'):
                    notebook.setTabVisible(index,False)
            if sum(notebook.isTabVisible(i) for i in range(notebook.count()))==1:
                notebook.tabBar().hide()
        self.ai_agent_page = AiAgentPage(
            self.config,
            lambda: self.selected_run_id,
            self._accept_ai_config,
            self._select_ai_started_run,
        )
        self.ai_agent_tab_index = tabs.addTab(self.ai_agent_page, "AI 助手")
        tabs.setTabToolTip(self.history_tab_index, "选择或继续一个独立项目")
        tabs.setTabToolTip(self.new_analysis_tab_index, "导入数据并配置找峰入口")
        tabs.setTabToolTip(self.overview_tab_index, "查看分析进度并处理人工检查点")
        tabs.setTabToolTip(self.final_results_tab_index, "审阅候选、MS2、证据等级和 DOI")
        tabs.setTabToolTip(self.literature_tab_index, "批量提取论文中的 MS 和活性证据")
        tabs.setTabToolTip(self.evidence_library_tab_index, "管理可追溯证据与模型数据准入")
        tabs.setTabToolTip(self.activity_prediction_tab_index, "从人工接受的候选进入活性预测")
        tabs.setTabToolTip(self.system_tab_index, "管理环境、AI路由、存储、隐私和支持包")
        # Advanced diagnostics stay available in code but are not exposed in the primary workflow.
        self.diagnostics_tab_index = -1
        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._navigation_sidebar(tabs))
        workspace = QWidget()
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)
        workspace_layout.addWidget(self._workflow_context_bar())
        workspace_layout.addWidget(tabs, 1)
        content_layout.addWidget(workspace, 1)
        root.addWidget(content, 1)
        tabs.setCurrentIndex(self.history_tab_index)

    def _navigation_sidebar(self, tabs: QTabWidget) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("navigationSidebar")
        sidebar.setFixedWidth(SIDEBAR_WIDTH)
        sidebar.setStyleSheet(SIDEBAR_STYLE)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 16, 12, 12)
        layout.setSpacing(4)

        brand = QWidget()
        brand.setStyleSheet("background:transparent;")
        brand_row = QHBoxLayout(brand)
        brand_row.setContentsMargins(8, 0, 4, 16)
        brand_row.setSpacing(10)
        mark = QLabel("P")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(30, 30)
        mark.setFont(QFont("Segoe UI", 14, QFont.Weight.DemiBold))
        mark.setStyleSheet("background:#27272a;color:#ffffff;border:none;border-radius:7px;")
        mark.setToolTip("PlantMS Studio · 植物 LC-MS/MS 证据工作台")
        brand_row.addWidget(mark)
        brand_title = QLabel("PlantMS Studio")
        brand_title.setObjectName("sidebarBrandTitle")
        brand_title.setStyleSheet("color:#242424;font-size:14px;font-weight:600;")
        brand_row.addWidget(brand_title, 1)
        layout.addWidget(brand)

        def add_nav(index: int, icon: Any, title: str, tooltip: str) -> None:
            button = QToolButton()
            button.setText(title)
            button.setIcon(icon.icon(Theme.LIGHT))
            button.setIconSize(QSize(17, 17))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFixedHeight(36)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setToolTip(tooltip)
            button.clicked.connect(lambda _checked=False, target=index: self._navigate_to(target))
            self.nav_buttons[index] = button
            layout.addWidget(button)

        def section(text: str) -> None:
            label = QLabel(text)
            label.setStyleSheet("color:#71717a;padding:16px 10px 4px;font-size:11px;font-weight:500;")
            layout.addWidget(label)

        section("分析工作流")
        add_nav(self.history_tab_index, FIF.HOME, "项目总览", "选择项目或继续历史任务")
        add_nav(self.new_analysis_tab_index, FIF.ADD, "新建分析", "导入原始数据并配置分析")
        add_nav(self.overview_tab_index, FIF.VIEW, "运行监控", "查看找峰、关联和人工检查点")
        add_nav(self.final_results_tab_index, FIF.DOCUMENT, "结果复核", "审阅候选物质和证据")
        section("文献与证据")
        add_nav(self.literature_tab_index, FIF.LIBRARY, "文献导入", "批量提取MS和活性数据")
        add_nav(self.evidence_library_tab_index, FIF.DICTIONARY, "证据库", "管理谱图、活性和准入状态")
        add_nav(self.activity_prediction_tab_index, FIF.IOT, "模型与预测", "管理模型并运行活性预测")
        section("系统")
        add_nav(self.system_tab_index, FIF.SETTING, "设置与诊断", "环境、模型路由、存储、隐私和支持")
        layout.addStretch(1)
        version_label = QLabel(f"本地工作台  v{__version__}")
        version_label.setStyleSheet("color:#71717a;padding:8px 8px;font-size:11px;")
        layout.addWidget(version_label)
        tabs.currentChanged.connect(self._sync_navigation_state)
        self._sync_navigation_state(tabs.currentIndex())
        return sidebar

    def _sync_navigation_state(self, index: int) -> None:
        for target, button in self.nav_buttons.items():
            button.setChecked(target == index)
        if index in self.nav_buttons:
            self._last_business_tab_index = index
        positions = {
            self.history_tab_index: "工作台  /  项目总览",
            self.new_analysis_tab_index: "工作台  /  新建分析",
            self.overview_tab_index: "分析  /  运行监控",
            self.final_results_tab_index: "分析  /  结果复核",
            self.literature_tab_index: "研究  /  文献导入",
            self.evidence_library_tab_index: "研究  /  证据库",
            self.activity_prediction_tab_index: "研究  /  模型与预测",
            self.system_tab_index: "系统  /  设置与诊断",
            self.ai_agent_tab_index: "上下文助手",
        }
        if self.workflow_position_label is not None:
            self.workflow_position_label.setText(positions.get(index, "PlantMS Studio"))
        if self.ai_workspace_button is not None:
            self.ai_workspace_button.setText("返回工作流" if index == self.ai_agent_tab_index else "AI 助手")
        if self.workflow_context_label is not None:
            if index == self.new_analysis_tab_index:
                self.workflow_context_label.setText("新建草稿 · 尚未启动")
            elif self.selected_run_id:
                try:
                    request = self.agent.load_run(self.selected_run_id).request
                    self.workflow_context_label.setText(f"项目 · {request.plant} · {request.plant_part} · {request.polarity}")
                except (OSError, ValueError, KeyError):
                    self.workflow_context_label.setText("所选项目不可读")
            else:
                self.workflow_context_label.setText("未选择项目")

    def _navigate_to(self, index: int) -> None:
        if self.right_tabs is None:
            return
        self.right_tabs.setCurrentIndex(index)

    def _toggle_ai_workspace(self) -> None:
        if self.right_tabs is None:
            return
        if self.right_tabs.currentIndex() == self.ai_agent_tab_index:
            self.right_tabs.setCurrentIndex(self._last_business_tab_index)
            return
        if self.right_tabs.currentIndex() in self.nav_buttons:
            self._last_business_tab_index = self.right_tabs.currentIndex()
        self.right_tabs.setCurrentIndex(self.ai_agent_tab_index)

    def _workflow_context_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("workflowContextBar")
        bar.setFixedHeight(56)
        bar.setStyleSheet(
            "QWidget#workflowContextBar{background:#ffffff;border-bottom:1px solid #d8e0e4;}"
        )
        row = QHBoxLayout(bar)
        row.setContentsMargins(24, 8, 24, 8)
        row.setSpacing(10)
        self.workflow_position_label = CaptionLabel("工作台  /  项目总览")
        self.workflow_position_label.setStyleSheet("color:#65757c;font-weight:700;")
        row.addWidget(self.workflow_position_label)
        row.addStretch(1)
        audit_mode = CaptionLabel("本地证据")
        audit_mode.setToolTip("本地证据审计模式：身份、来源、模型和人工决定分别记录")
        audit_mode.setStyleSheet(
            "color:#71717a;background:transparent;border:none;padding:4px 8px;font-weight:500;"
        )
        row.addWidget(audit_mode)
        self.workflow_context_label = StrongBodyLabel("未选择项目")
        self.workflow_context_label.setStyleSheet(
            "background:#f4f4f5;color:#52525b;border:1px solid #e4e4e7;border-radius:6px;padding:5px 9px;"
        )
        row.addWidget(self.workflow_context_label)
        self.ai_workspace_button = PushButton(FIF.ROBOT, "AI 助手")
        self.ai_workspace_button.setToolTip("围绕当前项目解释状态、阻塞原因和下一步；执行仍需确认")
        self.ai_workspace_button.clicked.connect(self._toggle_ai_workspace)
        row.addWidget(self.ai_workspace_button)
        return bar

    def _research_tabs(self) -> QTabWidget:
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.setStyleSheet(
            "QTabWidget::pane{border:1px solid #e2e8ef;background:#ffffff;border-radius:8px;}"
            "QTabBar::tab{padding:9px 14px;color:#536170;font-weight:700;background:#f7f9fb;"
            "border:none;border-bottom:2px solid #e2e8ef;}"
            "QTabBar::tab:selected{color:#0f6662;background:#ffffff;border-bottom:2px solid #14908a;}"
        )
        return tabs

    def _placeholder_workspace(
        self,
        title: str,
        description: str,
        columns: list[str],
        empty_text: str,
        actions: list[tuple[Any, str, str]],
        *,
        status_text: str = "UI已建立 · 后端尚未接通",
    ) -> QWidget:
        page = QWidget()
        page.setProperty("unavailableWorkspace",True)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        top = QHBoxLayout()
        copy = QVBoxLayout()
        copy.setSpacing(2)
        copy.addWidget(StrongBodyLabel(title))
        note = CaptionLabel(description)
        note.setWordWrap(True)
        note.setStyleSheet("color:#667085;")
        copy.addWidget(note)
        top.addLayout(copy, 1)
        badge = QLabel(status_text)
        badge.setStyleSheet(
            "background:#fff7ed;color:#9a4b16;border:1px solid #fed7aa;border-radius:7px;"
            "padding:6px 9px;font-weight:700;"
        )
        top.addWidget(badge)
        layout.addLayout(top)

        toolbar = QHBoxLayout()
        search = LineEdit()
        search.setPlaceholderText(f"搜索{title}中的记录")
        search.setClearButtonEnabled(True)
        search.setEnabled(False)
        toolbar.addWidget(search, 1)
        for icon, label, tooltip in actions:
            button = PushButton(icon, label)
            button.setEnabled(False)
            button.setToolTip(tooltip)
            toolbar.addWidget(button)
        layout.addLayout(toolbar)

        table = QTableWidget(1, len(columns))
        table.setHorizontalHeaderLabels(columns)
        self._prepare_table(table)
        table.setItem(0, 0, QTableWidgetItem(empty_text))
        table.setSpan(0, 0, 1, len(columns))
        table.setMinimumHeight(280)
        layout.addWidget(table, 1)

        footer = CaptionLabel("所有按钮会在对应数据结构、确定性校验和回归测试接通后启用。")
        footer.setWordWrap(True)
        footer.setStyleSheet("color:#667085;background:#f8fafc;border:1px solid #e2e8ef;border-radius:7px;padding:8px;")
        layout.addWidget(footer)
        return page

    def _tri_route_workspace(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        copy = QVBoxLayout()
        copy.addWidget(StrongBodyLabel("一次解析，三条独立证据路线"))
        note = CaptionLabel(
            "同一篇正文和补充材料只解析一次；MS鉴定、纯化合物活性、混合样品组成/活性分别校验，原始提取结果不会直接进入模型。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#667085;")
        copy.addWidget(note)
        header.addLayout(copy, 1)
        self.tri_route_status_label = QLabel("尚无三路线提取批次")
        self.tri_route_status_label.setStyleSheet(
            "background:#f2f4f7;color:#475467;border:1px solid #d0d5dd;border-radius:7px;"
            "padding:6px 9px;font-weight:700;"
        )
        header.addWidget(self.tri_route_status_label)
        layout.addLayout(header)

        actions = QHBoxLayout()
        refresh = PushButton(FIF.SYNC, "刷新")
        refresh.clicked.connect(self._refresh_tri_route_tables)
        manifest = PushButton(FIF.DOCUMENT, "打开本批 Manifest")
        manifest.clicked.connect(lambda: self._open_selected_tri_route_manifest(self.tri_route_batch_table))
        outputs = PushButton(FIF.FOLDER, "打开提取产物")
        outputs.clicked.connect(lambda: self._open_selected_tri_route_output(self.tri_route_batch_table))
        review = PrimaryPushButton(FIF.RIGHT_ARROW, "进入人工复核")
        review.clicked.connect(lambda: self.literature_research_tabs.setCurrentIndex(4) if self.literature_research_tabs else None)
        actions.addWidget(refresh)
        actions.addStretch(1)
        actions.addWidget(manifest)
        actions.addWidget(outputs)
        actions.addWidget(review)
        layout.addLayout(actions)

        self.tri_route_batch_table = QTableWidget(0, 10)
        self.tri_route_batch_table.setHorizontalHeaderLabels(
            ["批次", "时间", "文件", "MS记录", "纯品活性", "混合物活性", "组成记录", "配对样品", "拒绝", "状态"]
        )
        self._prepare_table(self.tri_route_batch_table)
        self.tri_route_batch_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tri_route_batch_table.setMinimumHeight(300)
        layout.addWidget(self.tri_route_batch_table, 1)

        boundary = CaptionLabel(
            "准入边界：MS记录只进入鉴定证据路线；纯品活性必须绑定同一compound_id；混合物训练必须由同一sample_id或fraction_id连接组成与活性。"
        )
        boundary.setWordWrap(True)
        boundary.setStyleSheet("color:#7a5d24;background:#fffaeb;border:1px solid #fedf89;border-radius:7px;padding:8px;")
        layout.addWidget(boundary)
        return page

    def _literature_review_workspace(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        copy = QVBoxLayout()
        copy.addWidget(StrongBodyLabel("人工准入工作台"))
        note = CaptionLabel("接受只代表该记录可进入指定用途；有硬阻塞字段时系统拒绝准入，并保留原始证据不变。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#667085;")
        copy.addWidget(note)
        header.addLayout(copy, 1)
        refresh = PushButton(FIF.SYNC, "刷新队列")
        refresh.clicked.connect(self._refresh_tri_route_tables)
        header.addWidget(refresh)
        layout.addLayout(header)

        identity = QHBoxLayout()
        identity.addWidget(StrongBodyLabel("复核人"))
        self.literature_review_reviewer_input = LineEdit()
        self.literature_review_reviewer_input.setText(os.environ.get("USERNAME", "local_reviewer"))
        self.literature_review_reviewer_input.setMaximumWidth(180)
        identity.addWidget(self.literature_review_reviewer_input)
        identity.addWidget(StrongBodyLabel("复核说明"))
        self.literature_review_note_input = LineEdit()
        self.literature_review_note_input.setPlaceholderText("接受前填写已核对的表格、页码、单位或身份处理")
        identity.addWidget(self.literature_review_note_input, 1)
        layout.addLayout(identity)

        self.literature_review_queue_table = QTableWidget(0, 8)
        self.literature_review_queue_table.setHorizontalHeaderLabels(
            ["记录", "名称", "用途", "状态", "阻塞原因", "DOI", "复核记录", "更新时间"]
        )
        self._prepare_table(self.literature_review_queue_table)
        self.literature_review_queue_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.literature_review_queue_table.setMinimumHeight(300)
        layout.addWidget(self.literature_review_queue_table, 1)

        actions = QHBoxLayout()
        source = PushButton(FIF.DOCUMENT, "回放来源")
        source.clicked.connect(lambda: self._replay_review_source(self.literature_review_queue_table))
        package = PushButton(FIF.SAVE, "生成模型数据包")
        package.clicked.connect(self._export_evidence_model_package)
        hold = PushButton(FIF.PAUSE, "暂缓")
        hold.clicked.connect(lambda: self._review_literature_evidence("hold"))
        reject = PushButton(FIF.CANCEL, "排除")
        reject.clicked.connect(lambda: self._review_literature_evidence("rejected"))
        accept = PrimaryPushButton(FIF.ACCEPT, "接受准入")
        accept.clicked.connect(lambda: self._review_literature_evidence("accepted"))
        actions.addWidget(source)
        actions.addWidget(package)
        actions.addStretch(1)
        actions.addWidget(hold)
        actions.addWidget(reject)
        actions.addWidget(accept)
        layout.addLayout(actions)
        return page

    def _tri_route_history_workspace(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        header = QHBoxLayout()
        copy = QVBoxLayout()
        copy.addWidget(StrongBodyLabel("不可变提取批次历史"))
        note = CaptionLabel("每个批次保留模型、提示模板版本、文件数、三路线计数、拒绝数、导入ID和状态。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#667085;")
        copy.addWidget(note)
        header.addLayout(copy, 1)
        refresh = PushButton(FIF.SYNC, "刷新")
        refresh.clicked.connect(self._refresh_tri_route_tables)
        open_manifest = PushButton(FIF.DOCUMENT, "打开所选 Manifest")
        open_manifest.clicked.connect(lambda: self._open_selected_tri_route_manifest(self.tri_route_history_table))
        open_outputs = PushButton(FIF.FOLDER, "打开所选产物")
        open_outputs.clicked.connect(lambda: self._open_selected_tri_route_output(self.tri_route_history_table))
        header.addWidget(refresh)
        header.addWidget(open_manifest)
        header.addWidget(open_outputs)
        layout.addLayout(header)

        self.tri_route_history_table = QTableWidget(0, 9)
        self.tri_route_history_table.setHorizontalHeaderLabels(
            ["批次ID", "时间", "文件", "模型", "MS", "活性", "组成", "拒绝", "EvidenceStore导入"]
        )
        self._prepare_table(self.tri_route_history_table)
        self.tri_route_history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tri_route_history_table.setMinimumHeight(330)
        layout.addWidget(self.tri_route_history_table, 1)
        return page

    def _literature_page(self) -> QWidget:
        outer = ScrollArea()
        outer.setWidgetResizable(True)
        outer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.setStyleSheet("QScrollArea{border:none;background:transparent;}")

        page = QWidget()
        layout = QVBoxLayout(page)
        page_layout(layout)

        title_row = QHBoxLayout()
        title = QLabel("文献导入")
        page_title(title)
        title.setStyleSheet("color:#101828;")
        title_row.addWidget(title)
        title_row.addStretch(1)
        to_library = PushButton(FIF.DICTIONARY, "查看证据库")
        to_library.clicked.connect(lambda: self._navigate_to(self.evidence_library_tab_index))
        title_row.addWidget(to_library)
        layout.addLayout(title_row)
        intro = CaptionLabel(
            "批量处理正文与补充材料；MS证据、纯品活性和同一样品/馏分关系分别提取、校验和准入。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#667085;font-weight:600;")
        layout.addWidget(intro)

        tabs = self._research_tabs()
        self.literature_research_tabs = tabs
        import_page = QWidget()
        import_layout = QVBoxLayout(import_page)
        import_layout.setContentsMargins(14, 12, 14, 14)
        import_layout.setSpacing(10)

        flow = QHBoxLayout()
        flow.setSpacing(6)
        for number, text_value in [
            ("1", "全文与补充材料"),
            ("2", "MS/活性字段提取"),
            ("3", "确定性校验"),
            ("4", "人工准入证据库"),
        ]:
            step = QLabel(f"{number}  {text_value}")
            step.setAlignment(Qt.AlignmentFlag.AlignCenter)
            step.setMinimumHeight(36)
            step.setStyleSheet(
                "QLabel{background:#ffffff;color:#475467;border:1px solid #d0d5dd;"
                "border-radius:7px;padding:6px;font-weight:800;}"
            )
            flow.addWidget(step, 1)
        import_layout.addLayout(flow)

        self.literature_scanner_widget = LiteratureScannerWindow(self.config, embedded=True)
        self.literature_scanner_widget.signals.finished.connect(self._on_literature_scan_finished)
        self.literature_scan_button = self.literature_scanner_widget.start_button
        self.literature_scan_status_label = self.literature_scanner_widget.detail
        import_layout.addWidget(self.literature_scanner_widget)

        secondary = CardWidget()
        secondary.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}")
        secondary_layout = QVBoxLayout(secondary)
        secondary_layout.setContentsMargins(16, 14, 16, 14)
        secondary_layout.setSpacing(10)
        secondary_layout.addWidget(StrongBodyLabel("其他知识来源"))
        secondary_note = CaptionLabel(
            "题录和研究笔记只用于检索提示，不作为 MS1/MS2 硬匹配；MGF/MSP 实验谱库按谱图匹配路线使用。"
        )
        secondary_note.setWordWrap(True)
        secondary_note.setStyleSheet("color:#667085;")
        secondary_layout.addWidget(secondary_note)
        actions = QHBoxLayout()
        notes_button = PushButton(FIF.DOCUMENT, "导入题录 / 研究笔记")
        notes_button.clicked.connect(self._import_literature)
        library_button = PushButton(FIF.ADD, "导入 MS/MS 实验谱库")
        library_button.clicked.connect(self._import_spectral_library)
        folder_button = PushButton(FIF.FOLDER, "打开知识库目录")
        folder_button.clicked.connect(lambda: self._open_tool("knowledge_base_folder"))
        actions.addWidget(notes_button, 1)
        actions.addWidget(library_button, 1)
        actions.addWidget(folder_button, 1)
        secondary_layout.addLayout(actions)
        path_label = CaptionLabel(f"本机库位置：{self.config.knowledge_base_dir}")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_label.setStyleSheet("color:#667085;")
        secondary_layout.addWidget(path_label)
        import_layout.addWidget(secondary)
        tabs.addTab(import_page, "导入队列")

        self.literature_library_panel = LiteratureLibraryPanel(self.config)
        tabs.addTab(self.literature_library_panel, "浆果补库与筛查库")
        audit_page = QWidget()
        audit_layout = QVBoxLayout(audit_page)
        audit_layout.setContentsMargins(14, 12, 14, 14)
        audit_header = QHBoxLayout()
        audit_copy = QVBoxLayout()
        audit_copy.addWidget(StrongBodyLabel("全文完整性审计"))
        audit_note = CaptionLabel("核对DOI、解析页、方法/结果、图片页和补充材料；硬阻塞不会进入字段提取。")
        audit_note.setStyleSheet("color:#667085;")
        audit_copy.addWidget(audit_note)
        audit_header.addLayout(audit_copy, 1)
        refresh_audit = PushButton(FIF.SYNC, "刷新清单")
        refresh_audit.clicked.connect(self._refresh_fulltext_audit_table)
        open_audit = PushButton(FIF.DOCUMENT, "打开所选报告")
        open_audit.clicked.connect(self._open_selected_fulltext_audit)
        audit_header.addWidget(refresh_audit)
        audit_header.addWidget(open_audit)
        audit_layout.addLayout(audit_header)
        self.fulltext_audit_table = QTableWidget(0, 8)
        self.fulltext_audit_table.setHorizontalHeaderLabels(
            ["DOI", "全文状态", "解析页/总页", "图片页", "方法/结果", "补充文件", "适配器", "阻塞原因"]
        )
        self._prepare_table(self.fulltext_audit_table)
        self.fulltext_audit_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        audit_layout.addWidget(self.fulltext_audit_table, 1)
        tabs.addTab(audit_page, "完整性审计")
        tabs.addTab(self._tri_route_workspace(), "提取与关联")
        tabs.addTab(self._literature_review_workspace(), "人工复核")
        tabs.addTab(self._tri_route_history_workspace(), "批次历史")
        layout.addWidget(tabs, 1)

        outer.setWidget(page)
        return outer

    def _open_literature_tab(self) -> None:
        if self.right_tabs is not None:
            self.right_tabs.setCurrentIndex(self.literature_tab_index)

    def _evidence_library_page(self) -> QWidget:
        outer = ScrollArea()
        outer.setWidgetResizable(True)
        outer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.setStyleSheet("QScrollArea{border:none;background:transparent;}")

        page = QWidget()
        layout = QVBoxLayout(page)
        page_layout(layout)

        title_row = QHBoxLayout()
        title = QLabel("证据库")
        page_title(title)
        title_row.addWidget(title)
        title_row.addStretch(1)
        import_button = PushButton(FIF.ADD, "导入实验谱库")
        import_button.clicked.connect(self._import_spectral_library)
        open_button = PushButton(FIF.FOLDER, "打开库目录")
        open_button.clicked.connect(self._open_spectral_library_dir)
        activity_button = PrimaryPushButton(FIF.RIGHT_ARROW, "模型与预测")
        activity_button.clicked.connect(lambda: self._navigate_to(self.activity_prediction_tab_index))
        title_row.addWidget(import_button)
        title_row.addWidget(open_button)
        title_row.addWidget(activity_button)
        layout.addLayout(title_row)
        intro = CaptionLabel(
            "只把可回放、可校验的证据送入库；MS鉴定、纯品活性和混合物组成-活性关系分开保存，最后按稳定ID汇合。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#667085;font-weight:600;")
        layout.addWidget(intro)

        summary = QHBoxLayout()
        summary.setSpacing(10)
        self.library_metric_labels: dict[str, QLabel] = {}
        for key, label, value, color in [
            ("spectra", "MS证据库存（含待审）", "-", "#175cd3"),
            ("pure_activity", "纯品活性记录", "待导入", "#067647"),
            ("mixture_activity", "样品-活性关系", "待导入", "#9a3412"),
            ("admission", "各用途待人工准入", "-", "#6941c6"),
        ]:
            metric = QLabel(f"{label}\n{value}")
            metric.setAlignment(Qt.AlignmentFlag.AlignCenter)
            metric.setMinimumHeight(58)
            metric.setStyleSheet(
                f"QLabel{{background:#ffffff;color:{color};border:1px solid #dfe5ec;"
                "border-radius:8px;padding:8px;font-weight:800;}"
            )
            self.library_metric_labels[key] = metric
            summary.addWidget(metric, 1)
        layout.addLayout(summary)
        matching_note = CaptionLabel("这里统计证据库存与人工准入，不是分析可用库条数。可筛查的公开／私有文献及版本校验见“文献导入 → 浆果补库与筛查库”。")
        matching_note.setWordWrap(True)
        matching_note.setStyleSheet("color:#475467;")
        layout.addWidget(matching_note)

        source_line = QHBoxLayout()
        source_line.addWidget(StrongBodyLabel("当前库版本"))
        self.library_version_label = CaptionLabel("本地私有库；公共发布前需完成许可证和准入审计")
        self.library_version_label.setWordWrap(True)
        self.library_version_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.library_version_label.setStyleSheet("color:#667085;")
        source_line.addWidget(self.library_version_label, 1)
        refresh = PushButton(FIF.SYNC, "刷新")
        refresh.clicked.connect(self._refresh_knowledge_tables)
        source_line.addWidget(refresh)
        layout.addLayout(source_line)

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.setStyleSheet(
            "QTabWidget::pane{border:1px solid #dfe5ec;background:#ffffff;}"
            "QTabBar::tab{padding:8px 14px;color:#475467;font-weight:700;}"
            "QTabBar::tab:selected{color:#075e57;border-bottom:2px solid #0f766e;}"
        )
        compound_page = QWidget()
        compound_layout = QVBoxLayout(compound_page)
        compound_layout.setContentsMargins(0, 10, 0, 0)
        compound_layout.addWidget(CaptionLabel("化合物主数据：InChIKey是结构身份锚点；只有名称的记录保留为临时身份。"))
        self.compound_master_table = QTableWidget(0, 7)
        self.compound_master_table.setHorizontalHeaderLabels(
            ["名称", "InChIKey", "分子式", "SMILES", "PubChem CID", "身份状态", "compound_id"]
        )
        self._prepare_table(self.compound_master_table)
        compound_layout.addWidget(self.compound_master_table, 1)
        tabs.addTab(compound_page, "化合物")
        ms_page = QWidget()
        ms_layout = QVBoxLayout(ms_page)
        ms_layout.setContentsMargins(0, 10, 0, 0)
        ms_layout.addWidget(CaptionLabel("MS证据：名称、前体、加合物、极性、碎片、来源位置和证据用途。"))
        self.kb_evidence_table = QTableWidget(0, 7)
        self.kb_evidence_table.setHorizontalHeaderLabels(["物质", "前体m/z", "加合物/极性", "MS2碎片", "证据类型", "DOI", "准入"])
        self._prepare_table(self.kb_evidence_table)
        ms_layout.addWidget(self.kb_evidence_table, 1)
        tabs.addTab(ms_page, "MS与谱图")

        pure_page = QWidget()
        pure_layout = QVBoxLayout(pure_page)
        pure_layout.setContentsMargins(0, 10, 0, 0)
        pure_layout.addWidget(CaptionLabel("纯品活性：只有明确compound_id的纯化合物活性才能进入结构-活性模型。"))
        self.pure_activity_table = QTableWidget(0, 7)
        self.pure_activity_table.setHorizontalHeaderLabels(["物质", "终点", "数值", "单位", "方法", "来源 DOI", "准入"])
        self._prepare_table(self.pure_activity_table)
        pure_layout.addWidget(self.pure_activity_table, 1)
        tabs.addTab(pure_page, "纯品活性")

        mixture_page = QWidget()
        mixture_layout = QVBoxLayout(mixture_page)
        mixture_layout.setContentsMargins(0, 10, 0, 0)
        mixture_layout.addWidget(CaptionLabel("混合物关系：同一sample_id/fraction_id下保存物质组成、峰面积/含量和活性终点。"))
        self.mixture_relation_table = QTableWidget(0, 7)
        self.mixture_relation_table.setHorizontalHeaderLabels(
            ["样品/馏分", "物质", "含量", "含量单位", "对应活性终点", "来源 DOI", "准入"]
        )
        self._prepare_table(self.mixture_relation_table)
        mixture_layout.addWidget(self.mixture_relation_table, 1)
        tabs.addTab(mixture_page, "混合物关系")

        tabs.addTab(
            self._placeholder_workspace(
                "活性实验与靶点定义",
                "规范DPPH、ABTS、IC50、Ki、MIC等终点，关联标准靶点、物种、细胞系、对照和方法版本。",
                ["assay_id", "endpoint", "target_id", "实验对象", "方法", "时间", "阳性对照", "来源DOI"],
                "暂无已规范化的实验与靶点记录",
                [(FIF.ADD, "定义实验", "活性实验编辑器尚未接入"), (FIF.LINK, "映射靶点", "靶点标准化服务尚未接入")],
            ),
            "实验与靶点",
        )
        relation_page = QWidget()
        relation_layout = QVBoxLayout(relation_page)
        relation_layout.setContentsMargins(0, 10, 0, 0)
        relation_layout.addWidget(CaptionLabel("实体关系只表达直接实验、同论文同物质或组成-活性配对；不把共现改写成因果。"))
        self.evidence_relations_table = QTableWidget(0, 7)
        self.evidence_relations_table.setHorizontalHeaderLabels(["关系", "主体类型", "主体ID", "客体类型", "客体ID", "证据等级", "因果允许"])
        self._prepare_table(self.evidence_relations_table)
        relation_layout.addWidget(self.evidence_relations_table, 1)
        tabs.addTab(relation_page, "关系")

        provenance_page = QWidget()
        provenance_layout = QVBoxLayout(provenance_page)
        provenance_layout.setContentsMargins(0, 10, 0, 0)
        provenance_layout.addWidget(CaptionLabel("来源回放保存DOI、原始文件、哈希和表格/页码；闭源全文默认仅限本机私有使用。"))
        self.evidence_provenance_table = QTableWidget(0, 7)
        self.evidence_provenance_table.setHorizontalHeaderLabels(["实体", "DOI", "原始位置", "文件", "SHA-256", "访问范围", "可再分发"])
        self._prepare_table(self.evidence_provenance_table)
        self.evidence_provenance_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        provenance_layout.addWidget(self.evidence_provenance_table, 1)
        provenance_actions = QHBoxLayout()
        provenance_actions.addStretch(1)
        replay = PushButton(FIF.DOCUMENT, "回放所选来源")
        replay.clicked.connect(self._replay_selected_provenance)
        provenance_actions.addWidget(replay)
        provenance_layout.addLayout(provenance_actions)
        tabs.addTab(provenance_page, "来源与许可")

        audit_page = QWidget()
        audit_layout = QVBoxLayout(audit_page)
        audit_layout.setContentsMargins(0, 10, 0, 0)
        audit_layout.addWidget(CaptionLabel("准入审计：每条记录保留原始值、标准化值、来源位置、模型名和阻塞原因。"))
        self.evidence_integrity_label = CaptionLabel("数据库完整性尚未检查")
        self.evidence_integrity_label.setStyleSheet("color:#667085;font-weight:700;")
        audit_layout.addWidget(self.evidence_integrity_label)
        review_identity = QHBoxLayout()
        review_identity.addWidget(StrongBodyLabel("复核人"))
        self.evidence_reviewer_input = LineEdit()
        self.evidence_reviewer_input.setText(os.environ.get("USERNAME", "local_reviewer"))
        self.evidence_reviewer_input.setMaximumWidth(180)
        review_identity.addWidget(self.evidence_reviewer_input)
        review_identity.addWidget(StrongBodyLabel("复核说明"))
        self.evidence_review_note = LineEdit()
        self.evidence_review_note.setPlaceholderText("接受前应说明已核对的表格、页码或冲突处理")
        review_identity.addWidget(self.evidence_review_note, 1)
        audit_layout.addLayout(review_identity)
        self.evidence_admission_table = QTableWidget(0, 8)
        self.evidence_admission_table.setHorizontalHeaderLabels(
            ["实体", "名称", "用途", "状态", "阻塞原因", "DOI", "复核记录", "更新时间"]
        )
        self._prepare_table(self.evidence_admission_table)
        self.evidence_admission_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        audit_layout.addWidget(self.evidence_admission_table, 1)
        audit_actions = QHBoxLayout()
        integrity = PushButton(FIF.SYNC, "完整性检查")
        integrity.clicked.connect(self._audit_evidence_store)
        accept = PrimaryPushButton(FIF.ACCEPT, "接受")
        accept.clicked.connect(lambda: self._review_selected_evidence("accepted"))
        hold = PushButton(FIF.PAUSE, "暂缓")
        hold.clicked.connect(lambda: self._review_selected_evidence("hold"))
        reject = PushButton(FIF.CANCEL, "排除")
        reject.clicked.connect(lambda: self._review_selected_evidence("rejected"))
        source = PushButton(FIF.DOCUMENT, "回放来源")
        source.clicked.connect(self._replay_selected_admission_source)
        audit_actions.addWidget(integrity)
        audit_actions.addStretch(1)
        audit_actions.addWidget(source)
        audit_actions.addWidget(hold)
        audit_actions.addWidget(reject)
        audit_actions.addWidget(accept)
        build_package = PushButton(FIF.SAVE, "生成模型数据包")
        build_package.clicked.connect(self._export_evidence_model_package)
        audit_actions.addWidget(build_package)
        audit_layout.addLayout(audit_actions)
        tabs.addTab(audit_page, "准入审计")
        layout.addWidget(tabs, 1)

        note = QLabel(
            "边界：题录、预测谱和只报告名称的文献不会自动升级为实验MS证据；没有标准品时最高只能进入暂定鉴定。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#7a5d24;background:#fffaeb;border:1px solid #fedf89;border-radius:6px;padding:9px;")
        layout.addWidget(note)
        outer.setWidget(page)
        return outer

    def _activity_prediction_page(self) -> QWidget:
        outer = ScrollArea()
        outer.setWidgetResizable(True)
        outer.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.setStyleSheet("QScrollArea{border:none;background:transparent;}")

        page = QWidget()
        layout = QVBoxLayout(page)
        page_layout(layout)
        title_row = QHBoxLayout()
        title = QLabel("模型与预测")
        page_title(title)
        title_row.addWidget(title)
        title_row.addStretch(1)
        to_results = PushButton(FIF.DOCUMENT, "回到结果复核")
        to_results.clicked.connect(lambda: self._navigate_to(self.final_results_tab_index))
        title_row.addWidget(to_results)
        layout.addLayout(title_row)
        self.activity_source_label = CaptionLabel("先在结果报告中人工接受候选物质；预测模块不会使用未确认的名称。")
        self.activity_source_label.setWordWrap(True)
        self.activity_source_label.setStyleSheet("color:#667085;font-weight:600;")
        layout.addWidget(self.activity_source_label)

        tabs = self._research_tabs()
        prediction_page = QWidget()
        prediction_layout = QVBoxLayout(prediction_page)
        prediction_layout.setContentsMargins(14, 12, 14, 14)
        prediction_layout.setSpacing(10)

        flow = QHBoxLayout()
        flow.setSpacing(8)
        for number, text_value in [("1", "人工接受候选"), ("2", "选择终点与模型"), ("3", "输出预测与不确定性")]:
            step = QLabel(f"{number}  {text_value}")
            step.setAlignment(Qt.AlignmentFlag.AlignCenter)
            step.setMinimumHeight(38)
            step.setStyleSheet(
                "QLabel{background:#ffffff;color:#475467;border:1px solid #d0d5dd;"
                "border-radius:7px;padding:7px;font-weight:800;}"
            )
            flow.addWidget(step, 1)
        prediction_layout.addLayout(flow)

        setup = QWidget()
        setup_layout = QGridLayout(setup)
        setup_layout.setContentsMargins(0, 0, 0, 0)
        setup_layout.setHorizontalSpacing(14)
        setup_layout.setVerticalSpacing(8)
        setup_layout.addWidget(StrongBodyLabel("预测对象"), 0, 0)
        self.activity_object_combo = ComboBox()
        self.activity_object_combo.addItems(["纯化合物（结构→活性）", "混合样品（组成/含量→活性）"])
        self.activity_object_combo.setEnabled(False)
        setup_layout.addWidget(self.activity_object_combo, 0, 1)
        setup_layout.addWidget(StrongBodyLabel("活性终点"), 1, 0)
        self.activity_endpoint_combo = ComboBox()
        self.activity_endpoint_combo.addItems(["DPPH", "ABTS", "α-葡萄糖苷酶抑制", "MIC", "细胞毒性"])
        self.activity_endpoint_combo.setEnabled(False)
        setup_layout.addWidget(self.activity_endpoint_combo, 1, 1)
        setup_layout.addWidget(StrongBodyLabel("模型版本"), 2, 0)
        self.activity_model_combo = ComboBox()
        self.activity_model_combo.addItem("暂无已注册模型")
        self.activity_model_combo.setEnabled(False)
        setup_layout.addWidget(self.activity_model_combo, 2, 1)
        setup_layout.setColumnStretch(1, 1)
        prediction_layout.addWidget(setup)

        self.activity_candidate_table = QTableWidget(1, 5)
        self.activity_candidate_table.setHorizontalHeaderLabels(["候选物质", "身份等级", "InChIKey/结构", "直接活性证据", "进入预测"])
        self._prepare_table(self.activity_candidate_table)
        self.activity_candidate_table.setItem(0, 0, QTableWidgetItem("暂无人工接受候选"))
        self.activity_candidate_table.setSpan(0, 0, 1, 5)
        prediction_layout.addWidget(self.activity_candidate_table, 1)

        action_row = QHBoxLayout()
        action_row.addWidget(StrongBodyLabel("模型操作"))
        action_row.addStretch(1)
        import_model = PushButton(FIF.ADD, "导入模型包")
        import_model.setEnabled(False)
        import_model.setToolTip("模型注册接口尚未接入，避免导入未经验证的模型。")
        build_dataset = PushButton(FIF.SAVE, "生成训练数据包")
        build_dataset.setEnabled(False)
        build_dataset.setToolTip("需要证据库完成纯品/混合物准入审计后启用。")
        run_prediction = PrimaryPushButton(FIF.PLAY, "运行预测")
        run_prediction.setEnabled(False)
        run_prediction.setToolTip("当前没有已注册且通过外部测试的模型。")
        action_row.addWidget(import_model)
        action_row.addWidget(build_dataset)
        action_row.addWidget(run_prediction)
        prediction_layout.addLayout(action_row)

        block = QLabel('成分分析到“结果复核”即可。此页仅展示人工接受的候选；活性预测模型尚未接入，无需在此选择模型或终点。')
        block.setWordWrap(True)
        block.setStyleSheet("color:#9a3412;background:#fff7ed;border:1px solid #fed7aa;border-radius:6px;padding:10px;")
        prediction_layout.addWidget(block)
        setup.hide()
        for row in (flow,action_row):
            for index in range(row.count()):
                widget=row.itemAt(index).widget()
                if widget is not None:widget.hide()
        tabs.addTab(prediction_page, "已接受候选")

        tabs.addTab(
            self._placeholder_workspace(
                "模型数据集构建器",
                "按任务、终点、数据版本和准入规则生成PlantMS ModelPackage；固定DOI、骨架、批次和时间切分。",
                ["dataset_id", "任务", "终点", "记录数", "独立化合物/样品", "切分版本", "数据哈希", "审计状态"],
                "暂无已冻结的模型数据集",
                [(FIF.ADD, "新建数据集", "ModelPackage构建器尚未接入"), (FIF.SAVE, "导出ModelPackage", "尚无通过审计的数据集")],
            ),
            "数据集构建",
        )
        tabs.addTab(
            self._placeholder_workspace(
                "模型实验室",
                "在相同数据和固定切分上比较read-across、Morgan+RF/SVM/XGBoost、Chemprop、预训练模型及混合物模型。",
                ["experiment_id", "任务/终点", "模型", "特征版本", "切分", "主要指标", "适用域", "状态"],
                "暂无可比较的训练实验",
                [(FIF.PLAY, "启动实验", "训练编排器尚未接入"), (FIF.VIEW, "比较模型", "尚无实验指标")],
            ),
            "模型实验",
        )
        tabs.addTab(
            self._placeholder_workspace(
                "评测与不确定性",
                "统一展示回归/分类指标、概率校准、共形区间、标签打乱、泄漏审计和外部测试。",
                ["model_id", "外部集", "回归指标", "分类指标", "校准", "覆盖率", "泄漏审计", "结论"],
                "暂无已完成的正式评测",
                [(FIF.DOCUMENT, "生成评测报告", "评测流水线尚未接入"), (FIF.VIEW, "查看误差样本", "尚无预测误差记录")],
            ),
            "评测与不确定性",
        )
        tabs.addTab(
            self._placeholder_workspace(
                "模型注册中心",
                "记录model_id、版本、终点、数据哈希、特征与切分版本、指标、适用域、许可证和上线状态。",
                ["model_id", "版本", "任务/终点", "数据集", "主要指标", "适用域", "许可证", "部署状态"],
                "暂无已注册模型",
                [(FIF.ADD, "导入模型包", "模型包校验和注册尚未接入"), (FIF.UP, "上线", "需先完成外部测试"), (FIF.DOWN, "回滚", "暂无历史版本")],
            ),
            "模型注册",
        )
        tabs.addTab(
            self._placeholder_workspace(
                "外部验证与前瞻实验",
                "登记模型冻结后的新样品、LC-MS/MS、定量含量、活性实验、技术重复、空白/QC和纯品加回验证。",
                ["validation_id", "样品队列", "终点", "模型版本", "冻结时间", "实验设计", "主要结果", "验证状态"],
                "暂无外部或前瞻验证项目",
                [(FIF.ADD, "登记验证", "验证项目管理尚未接入"), (FIF.DOCUMENT, "生成验证方案", "实验方案模板尚未接入")],
            ),
            "外部验证",
        )
        tabs.addTab(
            self._placeholder_workspace(
                "预测任务历史",
                "每次预测保存输入候选、身份等级、模型与数据版本、适用域、不确定性、直接文献证据和输出manifest。",
                ["任务ID", "项目/样品", "终点", "模型版本", "候选数", "适用域内", "时间", "状态"],
                "暂无正式预测任务",
                [(FIF.HISTORY, "打开任务", "尚无预测历史"), (FIF.SAVE, "导出报告", "尚无正式预测产物")],
            ),
            "预测历史",
        )
        layout.addWidget(tabs, 1)
        outer.setWidget(page)
        return outer

    def _system_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        page_layout(layout)

        title_row = QHBoxLayout()
        copy = QVBoxLayout()
        copy.setSpacing(2)
        title = QLabel("设置与诊断")
        page_title(title)
        copy.addWidget(title)
        note = CaptionLabel("管理仪器接口、分析组件、AI任务路由、本地存储、隐私和脱敏支持包。")
        note.setStyleSheet("color:#667085;font-weight:600;")
        copy.addWidget(note)
        title_row.addLayout(copy, 1)
        refresh = PrimaryPushButton(FIF.SYNC, "重新检测环境")
        refresh.clicked.connect(self._refresh_environment)
        title_row.addWidget(refresh)
        layout.addLayout(title_row)

        tabs = self._research_tabs()

        environment = QWidget()
        environment_layout = QVBoxLayout(environment)
        environment_layout.setContentsMargins(16, 14, 16, 16)
        environment_layout.setSpacing(10)
        environment_layout.addWidget(StrongBodyLabel("仪器与分析组件"))
        environment_note = CaptionLabel("可用性只表示组件能被调用，不表示已经产生有效鉴定证据。")
        environment_note.setStyleSheet("color:#667085;")
        environment_layout.addWidget(environment_note)
        tool_table = QTableWidget(7, 5)
        tool_table.setHorizontalHeaderLabels(["组件", "用途", "位数/版本", "当前状态", "证据边界"])
        self._prepare_table(tool_table)
        tools = [
            ("Analyst COM", "WIFF DAD/PDA读取", "32-bit bridge", "等待检测", "真实通道读取"),
            ("PlantMS-DAD-Bridge", "64/32位进程桥接", "未登记", "等待检测", "不能用TIC冒充DAD"),
            ("ProteoWizard", "WIFF转mzML/MGF", "自动发现", "等待检测", "格式转换"),
            ("MZmine / MS-DIAL", "可选找峰交叉验证", "可选", "等待检测", "不替代主流程"),
            ("SIRIUS / CANOPUS", "分子式与类别候选", "外部工具", "等待检测", "不能单独确认名称"),
            ("PubChem", "结构与标识解析", "在线+缓存", "等待检测", "不属于实验谱库"),
            ("实验谱库", "MS/MS谱图匹配", "本地版本", "等待检测", "按来源和许可准入"),
        ]
        for row, values in enumerate(tools):
            for column, value in enumerate(values):
                tool_table.setItem(row, column, QTableWidgetItem(value))
        environment_layout.addWidget(tool_table, 1)
        self._settings_options(environment_layout)
        tabs.addTab(environment, "组件与仪器")

        ai_routing = QWidget()
        ai_layout = QVBoxLayout(ai_routing)
        ai_layout.setContentsMargins(16, 14, 16, 16)
        ai_layout.setSpacing(10)
        ai_header = QHBoxLayout()
        ai_copy = QVBoxLayout()
        ai_copy.addWidget(StrongBodyLabel("统一 AI"))
        ai_note = CaptionLabel("一个模型处理全部已接入的AI任务，不再按任务分配模型；本地脚本负责计算、校验和最终准入。")
        ai_note.setWordWrap(True)
        ai_note.setStyleSheet("color:#667085;")
        ai_copy.addWidget(ai_note)
        ai_header.addLayout(ai_copy, 1)
        ai_settings = PushButton(FIF.ROBOT, "连接与模型")
        ai_settings.clicked.connect(self._open_ai_model_settings)
        ai_header.addWidget(ai_settings)
        ai_layout.addLayout(ai_header)
        self.ai_route_summary = CaptionLabel("")
        self.ai_route_summary.setWordWrap(True)
        ai_layout.addWidget(self.ai_route_summary)
        route_table = QTableWidget(3, 3)
        route_table.setHorizontalHeaderLabels(["统一模型处理的任务", "操作入口", "输出与执行边界"])
        self._prepare_table(route_table)
        self.ai_route_table = route_table
        self._refresh_ai_route_table()
        ai_layout.addWidget(route_table, 1)
        tabs.addTab(ai_routing, "统一AI")

        storage = QWidget()
        storage_layout = QVBoxLayout(storage)
        storage_layout.setContentsMargins(16, 14, 16, 16)
        storage_layout.setSpacing(10)
        storage_layout.addWidget(StrongBodyLabel("存储管理"))
        self.storage_inventory_summary = CaptionLabel(
            "尚未扫描。按实际磁盘占用分类统计；压缩后的文件大小可能大于实际占用。")
        self.storage_inventory_summary.setWordWrap(True)
        storage_layout.addWidget(self.storage_inventory_summary)
        inventory_actions = QHBoxLayout()
        self.storage_inventory_scan = PrimaryPushButton(FIF.SYNC,"扫描占用")
        self.storage_inventory_scan.clicked.connect(self._start_storage_inventory)
        self.storage_inventory_cancel=PushButton('停止扫描')
        self.storage_inventory_cancel.setEnabled(False)
        self.storage_inventory_cancel.clicked.connect(lambda:self._inventory_service.cancel() if self._inventory_service is not None else None)
        self.storage_inventory_export = PushButton(FIF.SAVE,"导出诊断")
        self.storage_inventory_export.setEnabled(False)
        self.storage_inventory_export.clicked.connect(self._export_storage_inventory)
        compact_literature = PushButton("整理文献副本")
        compact_literature.clicked.connect(self._storage_center_compact_literature)
        manage_cache = PushButton("管理分析缓存")
        manage_cache.clicked.connect(lambda: self._navigate_to(self.history_tab_index))
        for button in (self.storage_inventory_scan,self.storage_inventory_cancel,self.storage_inventory_export,compact_literature,manage_cache):
            inventory_actions.addWidget(button)
        inventory_actions.addStretch(1)
        storage_layout.addLayout(inventory_actions)
        storage_table = QTableWidget(0, 5)
        self.storage_inventory_table = storage_table
        storage_table.setHorizontalHeaderLabels(["类别", "实际占用", "文件大小", "文件数", "保留与清理规则"])
        self._prepare_table(storage_table)
        for column,width in ((0,150),(1,98),(2,98),(3,65)):
            storage_table.horizontalHeader().setSectionResizeMode(column,QHeaderView.ResizeMode.Interactive)
            storage_table.setColumnWidth(column,width)
        storage_table.verticalHeader().setDefaultSectionSize(54)
        storage_layout.addWidget(storage_table, 1)
        storage_note = CaptionLabel(
            "保护边界：不删除用户源文件、唯一文献原文、正式 MS 证据、最终结果或人工判定。\n"
            "转换／检查点容量不是可释放容量：清理前仍需验证结果完整性、原文件及跨任务引用。\n"
            "应用配置可能包含本地保存的密钥，请勿直接分享；导出诊断不含配置内容和个人路径。")
        storage_note.setWordWrap(True)
        storage_layout.addWidget(storage_note)
        self.storage_inventory_scope = CaptionLabel(
            "范围：当前配置的数据目录、安装程序与已配置工具；不扫描开发历史或目录外的原始样品。")
        self.storage_inventory_scope.setWordWrap(True)
        storage_layout.addWidget(self.storage_inventory_scope)
        storage_actions = QHBoxLayout()
        storage_actions.addStretch(1)
        open_runs = PushButton(FIF.FOLDER, "打开项目目录")
        open_runs.clicked.connect(lambda: os.startfile(str(self.config.run_root)))  # type: ignore[attr-defined]
        open_kb = PushButton(FIF.DICTIONARY, "打开证据库")
        open_kb.clicked.connect(lambda: self._open_tool("knowledge_base_folder"))
        storage_actions.addWidget(open_runs)
        storage_actions.addWidget(open_kb)
        storage_layout.addLayout(storage_actions)
        self.system_settings_tabs = tabs
        self.storage_settings_tab_index = tabs.addTab(storage, "存储管理")

        tabs.addTab(
            self._placeholder_workspace(
                "隐私、许可证与发布审计",
                "分离用户私有全文、可分发公共证据、模型许可证、数据库许可证和商业安装包范围。",
                ["资源", "来源", "访问权限", "再分发权限", "商业使用", "版本", "审计人", "状态"],
                "许可证统一审计尚未接通",
                [(FIF.DOCUMENT, "生成许可证清单", "许可证报告尚未接入"), (FIF.SAVE, "导出发布清单", "发布审计尚未接入")],
            ),
            "隐私与许可",
        )

        support = QWidget()
        support_layout = QVBoxLayout(support)
        support_layout.setContentsMargins(16, 14, 16, 16)
        support_layout.setSpacing(10)
        support_layout.addWidget(StrongBodyLabel("日志、支持与恢复"))
        support_note = CaptionLabel("支持包会脱敏个人路径，不包含WIFF、mzML、MGF或完整结果表。")
        support_note.setWordWrap(True)
        support_note.setStyleSheet("color:#667085;")
        support_layout.addWidget(support_note)
        support_actions = QHBoxLayout()
        index_logs = PushButton(FIF.SYNC, "刷新日志索引")
        index_logs.clicked.connect(self._write_log_index)
        export_support = PrimaryPushButton(FIF.SAVE, "导出脱敏支持包")
        export_support.clicked.connect(self._export_support_bundle)
        open_logs = PushButton(FIF.FOLDER, "打开日志目录")
        open_logs.clicked.connect(self._open_logs_dir)
        support_actions.addWidget(index_logs)
        support_actions.addWidget(export_support)
        support_actions.addWidget(open_logs)
        support_actions.addStretch(1)
        support_layout.addLayout(support_actions)
        support_layout.addWidget(
            self._placeholder_workspace(
                "任务恢复记录",
                "显示异常退出、重复任务、取消请求、恢复点和版本迁移状态。",
                ["时间", "任务ID", "事件", "恢复点", "应用版本", "处理决定"],
                "暂无统一恢复记录",
                [],
            ),
            1,
        )
        tabs.addTab(support, "日志与恢复")

        layout.addWidget(tabs, 1)
        return page

    def _product_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("productHeader")
        header.setFixedHeight(62)
        header.setStyleSheet(
            "QWidget#productHeader{background:#ffffff;border-bottom:1px solid #e4e7ec;}"
            "QLabel{background:transparent;}"
        )
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 9, 18, 9)
        row.setSpacing(10)

        mark = QLabel("P")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(34, 34)
        mark.setFont(QFont("Microsoft YaHei UI", 16, QFont.Weight.Bold))
        mark.setStyleSheet("background:#0f766e;color:#ffffff;border-radius:7px;")
        row.addWidget(mark)

        copy = QVBoxLayout()
        copy.setSpacing(2)
        title = QLabel("PlantMS Studio")
        title.setFont(QFont("Microsoft YaHei UI", 15, QFont.Weight.Bold))
        subtitle = CaptionLabel("植物 LC-MS/MS 证据工作台")
        subtitle.setStyleSheet("color:#667085;")
        copy.addWidget(title)
        copy.addWidget(subtitle)
        row.addLayout(copy, 1)

        mode = QLabel("本地工作区")
        mode.setStyleSheet(
            "background:#f2f4f7;color:#475467;border-radius:6px;"
            "font-weight:700;padding:5px 9px;"
        )
        row.addWidget(mode)
        return header

    def _diagnostics_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        actions = CardWidget()
        actions.setStyleSheet("CardWidget{background:#f8fafc;border:1px solid #dfe5ec;border-radius:10px;}")
        row = QHBoxLayout(actions)
        row.setContentsMargins(14, 12, 14, 12)
        intro = QVBoxLayout()
        intro.setSpacing(2)
        intro.addWidget(StrongBodyLabel("运行诊断与支持"))
        note = CaptionLabel("日志索引和支持包不包含 WIFF、mzML、MGF 或结果表原始数据；个人路径会被替换。")
        note.setStyleSheet("color:#667085;")
        intro.addWidget(note)
        row.addLayout(intro, 1)

        index_button = PushButton(FIF.SYNC, "刷新日志索引")
        index_button.clicked.connect(self._write_log_index)
        support_button = PrimaryPushButton(FIF.SAVE, "导出支持包")
        support_button.clicked.connect(self._export_support_bundle)
        logs_button = PushButton(FIF.FOLDER, "打开日志目录")
        logs_button.clicked.connect(self._open_logs_dir)
        row.addWidget(index_button)
        row.addWidget(support_button)
        row.addWidget(logs_button)
        layout.addWidget(actions)

        self.script_panel = AtelierScriptPanel(self.config)
        layout.addWidget(self.script_panel, 1)
        return page

    def _write_log_index(self) -> None:
        try:
            path = self.config.logs_dir / "log-index.json"
            payload = build_log_index(self.config, path)
            self._toast("日志索引已更新", f"共 {payload['log_count']} 个日志：{path}")
        except OSError as exc:
            self._toast("日志索引失败", str(exc), error=True)

    def _export_support_bundle(self) -> None:
        default = Path.home() / "Documents" / f"PlantMS-Support-{datetime.now():%Y%m%d-%H%M%S}.zip"
        value, _ = QFileDialog.getSaveFileName(self, "导出脱敏支持包", str(default), "ZIP 文件 (*.zip)")
        if not value:
            return
        path = Path(value)
        if path.suffix.lower() != ".zip":
            path = path.with_suffix(".zip")
        try:
            result = export_support_bundle(self.config, path)
            self._toast("支持包已生成", f"{result['files_written']} 个文件；未包含原始数据：{path}")
        except OSError as exc:
            self._toast("支持包导出失败", str(exc), error=True)

    def _open_logs_dir(self) -> None:
        try:
            self.config.logs_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.config.logs_dir))  # type: ignore[attr-defined]
        except OSError as exc:
            self._toast("打开日志目录失败", str(exc), error=True)

    def _left_panel(self) -> QWidget:
        shell = QWidget()
        shell.setObjectName('analysisShell')
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0,0,0,0)
        header = QWidget()
        heading = QVBoxLayout(header)
        heading.setContentsMargins(24,20,24,12)
        title=QLabel('新建分析');page_title(title);heading.addWidget(title)
        heading.addWidget(CaptionLabel('先选数据和样品，再选分析内容，最后核对启动。每一步只处理当前需要的信息。'))
        shell_layout.addWidget(header)
        self.analysis_wizard_tabs=QTabWidget()
        self.analysis_wizard_tabs.setDocumentMode(True)
        self._analysis_folds=[]
        self._advanced_route_widgets=[]
        self._quick_route_widgets=[]

        def page(title):
            scroll=ScrollArea();scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            body=QWidget();box=QVBoxLayout(body)
            box.setContentsMargins(24,12,24,20);box.setSpacing(10)
            scroll.setWidget(body);self.analysis_wizard_tabs.addTab(scroll,title)
            return box

        def fold(parent,title):
            button=PushButton('展开 · '+title);button.setCheckable(True)
            panel=QWidget();box=QVBoxLayout(panel);box.setContentsMargins(12,8,12,12)
            panel.hide()
            def toggle(checked):
                panel.setVisible(checked);button.setText(('收起 · ' if checked else '展开 · ')+title)
            button.toggled.connect(toggle)
            parent.addWidget(button);parent.addWidget(panel)
            self._analysis_folds.append((button,panel))
            return box,button,panel

        data=page('1  数据与样品')
        data.addWidget(self._form_section_heading('1','选择原始数据','先选一个样品的 WIFF，软件自动匹配同名 SCAN'))
        self._path(data,'原始数据（WIFF）','raw_file',_env_default('PLANTMS_DEFAULT_RAW_FILE',''))
        self.analysis_source_status=CaptionLabel('选择文件后显示配套文件状态。')
        self.analysis_source_status.setWordWrap(True);data.addWidget(self.analysis_source_status)
        self._line(data,'植物 / 品种','plant',_env_default('PLANTMS_DEFAULT_PLANT',''))
        self._line(data,'样品部位','plant_part',_env_default('PLANTMS_DEFAULT_PLANT_PART',''))
        polarity=_env_default('PLANTMS_DEFAULT_POLARITY','')
        self._combo(data,'采集极性','polarity',['请选择','POS','NEG'],polarity if polarity in {'POS','NEG'} else '请选择')
        box,_,_=fold(data,'配套文件与输出位置（自动匹配成功时不用修改）')
        self._path(box,'SCAN 配套文件','raw_scan_file',_env_default('PLANTMS_DEFAULT_RAW_SCAN_FILE',''))
        self._directory(box,'本次分析目录（留空自动创建）','analysis_dir',_env_default('PLANTMS_DEFAULT_ANALYSIS_DIR',''))
        box,_,_=fold(data,'补充样品描述（可选）')
        state=_env_default('PLANTMS_DEFAULT_FLOWER_STATE','')
        default='含花青素' if state in {'flower','present','含花青素'} else '不含花青素' if state in {'nonflower','absent','不含花青素'} else '未知 / 未检测'
        self._combo(box,'已知花色苷状态','flower_state',['请选择','不含花青素','含花青素','未知 / 未检测'],default)
        note=CaptionLabel('未检测保留“未知 / 未检测”。这项描述与采集极性、筛查目标分别设置。')
        note.setWordWrap(True);box.addWidget(note);data.addStretch(1)

        strategy=page('2  分析内容')
        strategy.addWidget(self._form_section_heading('2','选择分析内容','常规成分筛查使用默认设置即可'))
        self._combo(strategy,'分析任务','analysis_profile',['课题组 MS1+MS2 筛查（快速）','完整证据分析（高级）'],'课题组 MS1+MS2 筛查（快速）')
        self.analysis_profile_hint=CaptionLabel('');self.analysis_profile_hint.setWordWrap(True)
        strategy.addWidget(self.analysis_profile_hint)
        quick=QWidget();quick_box=QVBoxLayout(quick);quick_box.setContentsMargins(0,0,0,0)
        self._combo(quick_box,'筛查范围','quick_target_class',['全部成分','花色苷候选复核'],'全部成分')
        strategy.addWidget(quick);self._quick_route_widgets.append(quick)
        self.analysis_default_note=CaptionLabel('默认：全部成分；完整参考谱库 + 文献碎片证据库；MS1 ±10 ppm，MS2 ±0.06 Da。需要调整时展开下方设置。')
        self.analysis_default_note.setWordWrap(True);strategy.addWidget(self.analysis_default_note)
        rules,_,_=fold(strategy,'匹配库与误差阈值（可选）')
        self.ms_route_checkboxes={}
        for key,label in [('public','完整参考谱库'),('literature','文献碎片证据库（含可用私有库）')]:
            check=QCheckBox(label);check.setChecked(True)
            self.ms_route_checkboxes[key]=check;rules.addWidget(check)
        self._literature_match_options(rules)

        optical,button,panel=fold(strategy,'增加光学复核（可选）')
        self._quick_route_widgets.extend([button,panel])
        self._combo(optical,'光学数据来源','optical_source_mode',['不使用','从WIFF自动读取','使用同一针CSV'],'不使用')
        self._path(optical,'同次进样光学 CSV','quick_dad_chromatogram','')
        self._combo(optical,'复核波长（nm）','quick_dad_wavelengths',['280,520','280','520'],'280,520')
        self._line(optical,'光学→MS 时间偏移（min；未校准留空）','optical_time_offset_min','')
        self.inputs['optical_source_mode'].currentTextChanged.connect(self._update_optical_form_controls)

        advanced,button,panel=fold(strategy,'完整证据路线设置')
        self._advanced_route_widgets.extend([button,panel])
        self._combo(advanced,'找峰与回搜方式','discovery_scope',list(MODE_ITEMS),'全局 + 定向')
        self.mode_hint=CaptionLabel('');self.mode_hint.setWordWrap(True);advanced.addWidget(self.mode_hint)
        self.inputs['discovery_scope'].currentTextChanged.connect(self._update_mode_hint)
        self._target_class_options(advanced);self._dad_options(advanced)
        self._checkpoint_options(advanced)
        self.metadata_ai_checkbox=CheckBox('允许 AI 标准化样品描述（建议需确认）')
        advanced.addWidget(self.metadata_ai_checkbox)
        self.metadata_ai_checkbox.toggled.connect(self._refresh_analysis_summary)

        tools,_,_=fold(strategy,'复用已有文件及其他操作（可选）')
        self._advanced_input_options(tools)
        self._combo(tools,'执行范围','run_mode',list(RUN_MODE_ITEMS),'执行所选路线')
        self.quick_online_checkbox=QCheckBox('本地筛查结束后，后台联网补充文献线索')
        self.quick_online_checkbox.setToolTip('仅查询候选名称及样品描述；不上传原始文件。')
        tools.addWidget(self.quick_online_checkbox)
        self.partial_conversion_checkbox=CheckBox('允许排除异常采集周期后继续（部分数据筛查）')
        self.partial_conversion_checkbox.setToolTip('默认关闭；最多排除1%扫描，跨缺口峰不进入匹配，导出保留排除清单。')
        tools.addWidget(self.partial_conversion_checkbox)
        demo=PushButton('运行流程演示（不分析样品）');demo.clicked.connect(self._start_demo);tools.addWidget(demo)
        for checkbox in [self.quick_online_checkbox,self.partial_conversion_checkbox]:
            checkbox.toggled.connect(self._refresh_analysis_summary)
        strategy.addStretch(1)

        confirm=page('3  核对并启动')
        confirm.addWidget(self._form_section_heading('3','核对本次分析','确认样品、原始文件和实际执行内容后再启动'))
        self.analysis_confirmation=BodyLabel('');self.analysis_confirmation.setWordWrap(True)
        confirm.addWidget(self.analysis_confirmation)
        details,_,_=fold(confirm,'查看完整执行明细')
        self.analysis_confirmation_details=CaptionLabel('');self.analysis_confirmation_details.setWordWrap(True)
        details.addWidget(self.analysis_confirmation_details)
        for label,target in [('修改数据与样品',0),('修改分析内容',1)]:
            button=PushButton(label);button.clicked.connect(lambda _checked=False,i=target:self.analysis_wizard_tabs.setCurrentIndex(i))
            confirm.addWidget(button)
        confirm.addStretch(1)

        body=QHBoxLayout();body.setContentsMargins(0,0,0,0);body.addWidget(self.analysis_wizard_tabs,1)
        summary=QWidget()
        summary_box=QVBoxLayout(summary);summary_box.setContentsMargins(16,16,16,16)
        summary_box.addWidget(StrongBodyLabel('当前步骤'))
        self.analysis_summary_title=StrongBodyLabel('');self.analysis_summary_title.setWordWrap(True)
        self.analysis_summary_detail=CaptionLabel('');self.analysis_summary_detail.setWordWrap(True)
        self.analysis_input_status=CaptionLabel('');self.analysis_input_status.setWordWrap(True)
        self.analysis_issues_list=QListWidget();self.analysis_issues_list.setWordWrap(True)
        self.analysis_issues_list.itemClicked.connect(self._focus_analysis_issue)
        for widget in [self.analysis_summary_title,self.analysis_summary_detail,self.analysis_input_status,self.analysis_issues_list]:summary_box.addWidget(widget)
        summary_box.addStretch(1)
        summary_scroll=ScrollArea();summary_scroll.setWidgetResizable(True);summary_scroll.setFixedWidth(260)
        summary_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        summary_scroll.setWidget(summary);body.addWidget(summary_scroll);shell_layout.addLayout(body,1)
        footer=QWidget();footer.setObjectName('analysisActionFooter')
        actions=QHBoxLayout(footer);actions.setContentsMargins(24,10,24,10)
        self.analysis_wizard_position=CaptionLabel('');actions.addWidget(self.analysis_wizard_position);actions.addStretch(1)
        self.analysis_back_button=PushButton('上一步');self.analysis_back_button.clicked.connect(lambda:self._move_analysis_wizard(-1))
        self.analysis_next_button=PrimaryPushButton('下一步');self.analysis_next_button.clicked.connect(lambda:self._move_analysis_wizard(1))
        self.analysis_start_button=PrimaryPushButton(FIF.PLAY,'开始分析');self.analysis_start_button.clicked.connect(self._start_run)
        for button in [self.analysis_back_button,self.analysis_next_button,self.analysis_start_button]:actions.addWidget(button)
        shell_layout.addWidget(footer)
        self.analysis_wizard_tabs.currentChanged.connect(self._sync_analysis_wizard_buttons)
        for key,widget in self.inputs.items():
            signal=widget.currentTextChanged if isinstance(widget,ComboBox) else widget.textChanged
            signal.connect(self._refresh_analysis_summary)
        for checkbox in [*self.ms_route_checkboxes.values(),*self.review_checkpoint_checkboxes.values(),*self.target_class_selector.findChildren(QCheckBox)]:
            checkbox.toggled.connect(self._refresh_analysis_summary)
        self.inputs['analysis_profile'].currentTextChanged.connect(self._update_analysis_profile)
        self.inputs['run_mode'].currentTextChanged.connect(self._update_analysis_profile)
        self.inputs['raw_file'].textChanged.connect(self._autofill_scan_companion)
        self.inputs['raw_file'].textChanged.connect(self._update_dad_controls_state)
        self.inputs['dad_chromatogram'].textChanged.connect(self._update_dad_controls_state)
        self._analysis_form_ready=True
        self._autofill_scan_companion(self.inputs['raw_file'].text())
        self._update_analysis_profile();self._update_optical_form_controls()
        self.analysis_wizard_tabs.setCurrentIndex(0);self._sync_analysis_wizard_buttons(0)
        return shell


    def _update_analysis_profile(self, *_args: Any) -> None:
        profile = self.inputs.get("analysis_profile")
        group = isinstance(profile, ComboBox) and profile.currentText() == "课题组 MS1+MS2 筛查（快速）"
        execute=RUN_MODE_ITEMS.get(self.inputs['run_mode'].currentText())=='final_pipeline'
        key='group' if group else 'full'
        previous=getattr(self,'_profile_form_key',key)
        fields=('literature_ms1_match_mode','literature_ms1_match_value','literature_ms2_match_mode','literature_ms2_match_value')
        if previous!=key:
            saved=getattr(self,'_profile_form_parameters',{})
            saved[previous]={k:self.inputs[k].currentText() for k in fields}
            values=saved.get(key,dict(zip(fields,('严格 ppm','10','严格 Da','0.06'))))
            blockers=[QSignalBlocker(self.inputs[k]) for k in fields]
            for k in fields[::2]:self.inputs[k].setCurrentText(values[k])
            self._update_literature_match_controls()
            for k in fields[1::2]:self.inputs[k].setCurrentText(values[k])
            for blocker in blockers:blocker.unblock()
            self._profile_form_parameters=saved
        self._profile_form_key=key
        self.quick_online_checkbox.setEnabled(group and execute)
        self.metadata_ai_checkbox.setEnabled(not group and execute)
        self.metadata_ai_checkbox.setToolTip("通用本地筛查保留人工样品描述，不依赖AI；高级证据路线可授权AI提出标准化建议。")
        self.quick_online_checkbox.setVisible(group)
        self.analysis_profile_hint.setText('从原始数据找峰，再与所选谱库和文献证据匹配。适合常规成分筛查，物质名称仍需复核。' if group else '增加目标回搜、峰证据与结构支持，需要核对外部工具和人工检查点。展开“完整证据路线设置”查看。')
        self.ms_match_rule_title.setText("课题组 MS1 / MS2 筛查规则" if group else "论文 MS1 / MS2 核对规则")
        self.ms_match_rule_hint.setText("统一门槛：匹配数≥min(2,参考有效碎片数)。单碎片为弱支持，匹配比例不是置信度；误差相对参考报告值，不使用余弦或覆盖率硬门槛。" if group else "高级模式保留科学分级：单碎片只作候选支持，至少两个 MS2 碎片且覆盖率≥50%才可进入原强匹配分级。")
        panels={panel:button for button,panel in self._analysis_folds}
        for widgets,visible in [(self._advanced_route_widgets,not group),(self._quick_route_widgets,group)]:
            for widget in widgets:
                widget.setVisible(visible and (panels[widget].isChecked() if widget in panels else True))
        mode = self.inputs.get("discovery_scope")
        if isinstance(mode, ComboBox):
            mode.setEnabled(not group)
            self.mode_hint.setText("先找色谱峰并关联MS2，再执行所勾选本地库；不运行EIC图片、结构预测或候选命名分级。" if group else FLOW_HINTS.get(mode.currentText(), FLOW_HINTS["全局 + 定向"]))
        for key, default in (("literature_ms1_match_mode", "严格 ppm"), ("literature_ms2_match_mode", "严格 Da")):
            widget = self.inputs.get(key)
            if isinstance(widget, ComboBox):
                widget.setEnabled(not group and execute)
        for checkbox in self.review_checkpoint_checkboxes.values():
            checkbox.setEnabled(not group)
        for checkbox in self.ms_route_checkboxes.values():
            checkbox.setEnabled(group)
            checkbox.setVisible(group)
        if self.target_class_selector is not None:
            self.target_class_selector.setEnabled(not group)
        self.partial_conversion_checkbox.setEnabled(group and execute)
        self.partial_conversion_checkbox.setVisible(group)
        self._refresh_analysis_summary()

    def _update_optical_form_controls(self, *_args: Any) -> None:
        source=self.inputs['optical_source_mode'].currentText()
        self.inputs['quick_dad_chromatogram'].setEnabled(source=='使用同一针CSV')
        for key in ('quick_dad_wavelengths','optical_time_offset_min'):
            self.inputs[key].setEnabled(source!='不使用')

    def _analysis_field_step(self, field: str, fallback: int=0) -> int:
        widget=self.inputs.get(field)
        for index in range(self.analysis_wizard_tabs.count()):
            if widget is not None and self.analysis_wizard_tabs.widget(index).isAncestorOf(widget):return index
        return fallback

    def _move_analysis_wizard(self, delta: int) -> None:
        if not hasattr(self, "analysis_wizard_tabs"):
            return
        current = self.analysis_wizard_tabs.currentIndex()
        if delta > 0:
            issues = [issue for issue in validate_analysis_form(self._payload()) if self._analysis_field_step(issue.field,issue.step) == current]
            if issues:
                self._focus_analysis_field(issues[0].field, current)
                self._toast("本步信息未完成", "全部待补项目已列在右侧；点击可定位字段。", error=True)
                return
        target = max(0, min(self.analysis_wizard_tabs.count() - 1, current + delta))
        self.analysis_wizard_tabs.setCurrentIndex(target)

    def _sync_analysis_wizard_buttons(self, index: int) -> None:
        if hasattr(self, "analysis_back_button"):
            self.analysis_back_button.setEnabled(index > 0)
        if hasattr(self, "analysis_next_button"):
            self.analysis_next_button.setEnabled(index < self.analysis_wizard_tabs.count() - 1)
            self.analysis_next_button.setVisible(index < self.analysis_wizard_tabs.count() - 1)
            self.analysis_next_button.setText('下一步：分析内容' if index==0 else '下一步：核对启动')
        if hasattr(self,'analysis_start_button'):
            self.analysis_start_button.setVisible(index == self.analysis_wizard_tabs.count()-1)
        if hasattr(self, "analysis_wizard_position"):
            self.analysis_wizard_position.setText(f"第 {index + 1} 步，共 {self.analysis_wizard_tabs.count()} 步")
        self._refresh_analysis_summary()

    def _refresh_analysis_summary(self, *_args: Any) -> None:
        if not self._analysis_form_ready:
            return
        payload = self._payload()
        title, detail = route_summary(payload)
        detail += "\n样品信息：" + ("保留人工描述；花色苷未知可继续，不调用模型。" if payload.get('analysis_profile') == 'group_ms_match' else "允许统一模型联网给出建议，需人工确认。" if self.metadata_ai_checkbox.isChecked() else "仅本地处理；未识别的名称可在运行监控中修改或授权重试。")
        step=self.analysis_wizard_tabs.currentIndex()
        self.analysis_summary_title.setText(['先准备样品与文件','再决定分析什么','确认本次执行内容'][step])
        sources=' + '.join({'public':'参考谱库','literature':'文献证据库'}.get(k,k) for k in payload.get('ms_match_sources','').split(',') if k)
        concise=f"{title}\n{match_parameter_summary(payload,'MS1')}\n{match_parameter_summary(payload,'MS2')}\n使用：{sources or '尚未选择库'}"
        self.analysis_summary_detail.setText('① 选择 WIFF，同名 SCAN 自动配对。\n② 填植物和样品部位。\n③ 按仪器采集设置选择正／负离子。\n\n完成后点“下一步：分析内容”。' if step==0 else concise if step==1 else '核对左侧样品、文件和分析内容。\n\n点击“开始分析”后会创建独立任务，并进入运行监控。\n\n需要修改时使用左侧按钮返回对应步骤。')
        self.analysis_default_note.setText('常规筛查可直接进入下一步。需要换库或改误差范围时，再展开下方设置。' if payload['analysis_profile']=='group_ms_match' else '完整证据分析需要更多输入及外部工具；展开路线设置核对所需内容。')
        raw=payload.get('raw_file','')
        scan=payload.get('raw_scan_file','')
        self.analysis_source_status.setText('SCAN 已配对：'+Path(scan).name if scan and Path(scan).is_file() and Path(raw).name.casefold()+'.scan'==Path(scan).name.casefold() else '请选择原始数据；同名 SCAN 应位于旁边。' if not raw else 'SCAN 尚未正确配对；展开“配套文件与输出位置”检查。')
        task='仅核对输入文件，不找峰、不匹配库' if payload['run_mode']=='intake_only' else title
        scope='花色苷候选复核' if payload.get('target_compound_classes')=='anthocyanins' else '全部成分' if payload.get('target_compound_classes')=='all' else payload.get('target_compound_classes','')
        execution='仅核对样品信息与文件配套。不转换、不找峰、不匹配库。' if payload['run_mode']=='intake_only' else f"筛查范围：{scope}\n匹配来源：{sources if payload['analysis_profile']=='group_ms_match' else '按完整执行明细'}\n{match_parameter_summary(payload,'MS1')}；{match_parameter_summary(payload,'MS2')}\n"+('光学复核：不使用' if payload['optical_source_mode']=='none' else '已选择光学辅助复核，详见执行明细')+f"\n后台补文献：{'开启' if payload['quick_online_literature']=='true' else '关闭'}\n\n输出为待复核的候选结果；物质名称需要结合证据确认。"
        self.analysis_confirmation.setText(f"样品：{payload.get('plant') or '未填写'} · {payload.get('plant_part') or '未填写'}\n采集极性：{payload.get('polarity') or '未选择'}\n原始文件：{raw or '未选择'}\n配套文件：{scan or '未选择'}\n结果位置：{payload.get('analysis_dir') or '自动创建独立任务目录'}\n\n本次任务：{task}\n{execution}")
        self.analysis_confirmation_details.setText(detail)
        issues = validate_analysis_form(payload)
        visible_issues=issues if step==2 else [issue for issue in issues if self._analysis_field_step(issue.field,issue.step)==step]
        self.analysis_issues_list.clear()
        for issue in visible_issues:
            item = QListWidgetItem(issue.message + "  ›")
            item.setData(Qt.ItemDataRole.UserRole, (issue.field, self._analysis_field_step(issue.field,issue.step)))
            self.analysis_issues_list.addItem(item)
        self.analysis_issues_list.setVisible(bool(visible_issues))
        self.analysis_issues_list.setMinimumHeight(min(280, max(90, len(visible_issues) * 52)))
        self.analysis_input_status.setText(f"{'全部' if step==2 else '本步'}还需处理 {len(visible_issues)} 项 · 点击定位" if visible_issues else '本步已填写完整 · 可继续' if step<2 else '检查通过 · 可以启动')
        self.analysis_input_status.setStyleSheet("color:#b42318;font-weight:700;" if visible_issues else "color:#047857;font-weight:700;")
        last = self.analysis_wizard_tabs.currentIndex() == self.analysis_wizard_tabs.count() - 1
        self.analysis_start_button.setEnabled(last and not issues and not self._submitting_analysis)
        self.analysis_start_button.setText("正在创建…" if self._submitting_analysis else "开始入口检查" if payload.get("run_mode") == "intake_only" else "开始分析")
        self.analysis_start_button.setToolTip("请先补齐待处理项，并进入核对启动页。" if issues or not last else "按核对内容执行；源文件保留。")

    def _focus_analysis_field(self, field: str, step: int) -> None:
        step=self._analysis_field_step(field,step)
        self.analysis_wizard_tabs.setCurrentIndex(step)
        widget = self.inputs.get(field)
        if widget is not None:
            for button,panel in self._analysis_folds:
                if panel.isAncestorOf(widget):button.setChecked(True)
            page = self.analysis_wizard_tabs.widget(step)
            if isinstance(page, ScrollArea):
                page.ensureWidgetVisible(widget)
            widget.setFocus()

    def _focus_analysis_issue(self, item: QListWidgetItem) -> None:
        field, step = item.data(Qt.ItemDataRole.UserRole)
        self._focus_analysis_field(field, step)

    def _autofill_scan_companion(self, raw_text: str) -> None:
        scan_widget = self.inputs.get("raw_scan_file")
        if not isinstance(scan_widget, LineEdit):
            return
        old_auto = getattr(self, "_auto_scan_path", "")
        current = scan_widget.text().strip()
        # Never overwrite a manually selected companion silently.
        if current and current != old_auto:
            return
        raw = Path(raw_text)
        candidate = Path(str(raw) + ".scan")
        auto = str(candidate) if raw.suffix.lower() == ".wiff" and candidate.is_file() else ""
        self._auto_scan_path = auto
        scan_widget.setText(auto)

    def _analysis_steps_strip(self) -> QWidget:
        strip = QWidget()
        strip.setStyleSheet("QWidget{background:#f8fafc;border:1px solid #e4e7ec;border-radius:8px;}")
        row = QHBoxLayout(strip)
        row.setContentsMargins(12, 9, 12, 9)
        row.setSpacing(8)
        for number, text in [("1", "样品"), ("2", "数据"), ("3", "策略与复核")]:
            step = QLabel(f"{number}  {text}")
            step.setStyleSheet(
                "background:#ffffff;color:#475467;border:1px solid #d0d5dd;"
                "border-radius:6px;padding:5px 10px;font-weight:700;"
            )
            row.addWidget(step, 1)
        return strip

    def _form_section_heading(self, number: str, title: str, note: str) -> QWidget:
        heading = QWidget()
        row = QHBoxLayout(heading)
        row.setContentsMargins(0, 15, 0, 3)
        row.setSpacing(8)
        badge = QLabel(number)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(24, 24)
        badge.setStyleSheet("background:#ededf0;color:#242424;border-radius:6px;font-weight:600;")
        row.addWidget(badge)
        label = StrongBodyLabel(title)
        row.addWidget(label)
        detail = CaptionLabel(note)
        detail.setWordWrap(True)
        detail.setStyleSheet("color:#98a2b3;")
        row.addWidget(detail,1)
        return heading

    def _target_class_options(self, layout: QVBoxLayout) -> None:
        self._field_label(layout, "优先查找物质类别")
        note = CaptionLabel("类别用于目标扩展、DAD证据标记和结果优先级；全峰表仍保留，避免漏掉未知或非目标峰。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#667085;")
        layout.addWidget(note)
        self.target_class_selector = CompoundClassSelector()
        layout.addWidget(self.target_class_selector)

    def _literature_match_options(self, layout: QVBoxLayout) -> None:
        panel = CardWidget()
        panel.setStyleSheet("CardWidget{background:#f8fafc;border:1px solid #d9e2ec;border-radius:8px;}")
        box = QVBoxLayout(panel)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)
        self.ms_match_rule_title = StrongBodyLabel("论文 MS1 / MS2 核对规则")
        box.addWidget(self.ms_match_rule_title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        grid.addWidget(CaptionLabel("信号"), 0, 0)
        grid.addWidget(CaptionLabel("匹配方式"), 0, 1)
        grid.addWidget(CaptionLabel("阈值 / 位数"), 0, 2)

        for row_index, (label, mode_key, value_key, mode_items, default_mode, default_value) in enumerate(
            [
                ("MS1", "literature_ms1_match_mode", "literature_ms1_match_value", LITERATURE_MS1_MODE_ITEMS, "严格 ppm", "10"),
                ("MS2", "literature_ms2_match_mode", "literature_ms2_match_value", LITERATURE_MS2_MODE_ITEMS, "严格 Da", "0.06"),
            ],
            start=1,
        ):
            signal_label = StrongBodyLabel(label)
            mode_combo = ComboBox()
            mode_combo.addItems(list(mode_items.keys()))
            mode_combo.setCurrentText(default_mode)
            mode_combo.setMinimumWidth(210)
            mode_combo.setFixedHeight(34)
            value_combo = ComboBox()
            value_combo.addItems([default_value])
            value_combo.setCurrentText(default_value)
            value_combo.setMinimumWidth(105)
            value_combo.setFixedHeight(34)
            self.inputs[mode_key] = mode_combo
            self.inputs[value_key] = value_combo
            grid.addWidget(signal_label, row_index, 0)
            grid.addWidget(mode_combo, row_index, 1)
            grid.addWidget(value_combo, row_index, 2)
        box.addLayout(grid)

        note = CaptionLabel(
            "严格模式可进入论文强/部分匹配；小数位和前三位只扩大候选召回，至少两个 MS2 碎片且覆盖率≥50%才进入粗筛列表。"
        )
        self.ms_match_rule_hint = note
        note.setWordWrap(True)
        note.setStyleSheet("color:#475467;")
        box.addWidget(note)
        layout.addWidget(panel)

        for key in ("literature_ms1_match_mode", "literature_ms2_match_mode"):
            widget = self.inputs.get(key)
            if isinstance(widget, ComboBox):
                widget.currentTextChanged.connect(self._update_literature_match_controls)
        self._update_literature_match_controls()

    def _update_literature_match_controls(self, _text: str = "") -> None:
        configurations = [
            (
                "literature_ms1_match_mode",
                "literature_ms1_match_value",
                LITERATURE_MS1_MODE_ITEMS,
                {"ppm": "10", "decimal_places": "3", "leading_three": "3"},
            ),
            (
                "literature_ms2_match_mode",
                "literature_ms2_match_value",
                LITERATURE_MS2_MODE_ITEMS,
                {"da": "0.06", "decimal_places": "3", "leading_three": "3"},
            ),
        ]
        for mode_key, value_key, mapping, defaults in configurations:
            mode_widget = self.inputs.get(mode_key)
            value_widget = self.inputs.get(value_key)
            if not isinstance(mode_widget, ComboBox) or not isinstance(value_widget, ComboBox):
                continue
            mode = mapping.get(mode_widget.currentText(), "")
            options = LITERATURE_MATCH_VALUE_OPTIONS.get(mode, ["3"])
            current = value_widget.currentText()
            value_widget.clear()
            value_widget.addItems(options)
            value_widget.setCurrentText(current if current in options else defaults[mode])
            value_widget.setEnabled(mode != "leading_three")

    def _checkpoint_options(self, layout: QVBoxLayout) -> None:
        panel = CardWidget()
        panel.setStyleSheet("CardWidget{background:#fffaf0;border:1px solid #f0d7a1;border-radius:8px;}")
        box = QVBoxLayout(panel)
        box.setContentsMargins(12, 10, 12, 10)
        checkbox = QCheckBox("找峰完成后暂停检查")
        checkbox.setChecked(True)
        checkbox.setToolTip("生成全程找峰大图和峰区间复核表；确认后再进行 MS1-MS2 关联。")
        checkbox.setStyleSheet("QCheckBox{color:#344054;font-weight:800;spacing:7px;}")
        self.review_checkpoint_checkboxes["feature_detection"] = checkbox
        box.addWidget(checkbox)
        linkage_checkbox = QCheckBox("MS1-MS2 关联完成后暂停检查")
        linkage_checkbox.setChecked(True)
        linkage_checkbox.setToolTip("检查 MS2 是否位于对应色谱峰内、是否接近峰顶，以及是否存在混合或歧义关联。")
        linkage_checkbox.setStyleSheet("QCheckBox{color:#344054;font-weight:800;spacing:7px;}")
        self.review_checkpoint_checkboxes["feature_ms2_linkage"] = linkage_checkbox
        box.addWidget(linkage_checkbox)
        identity_checkbox = QCheckBox("最终命名前暂停检查")
        identity_checkbox.setChecked(True)
        identity_checkbox.setToolTip("检查候选名称的同峰、谱库、PubChem、文献和异构体证据，再进入科学分级。")
        identity_checkbox.setStyleSheet("QCheckBox{color:#344054;font-weight:800;spacing:7px;}")
        self.review_checkpoint_checkboxes["identity_evidence"] = identity_checkbox
        box.addWidget(identity_checkbox)
        note = CaptionLabel("建议正式分析开启。关闭后会连续跑到底；开启后可确认峰区间或调整噪声阈值重跑。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#7a5d24;")
        box.addWidget(note)
        layout.addWidget(panel)

    def _advanced_input_options(self, layout: QVBoxLayout) -> None:
        panel = CardWidget()
        panel.setStyleSheet("CardWidget{background:#fbfaf7;border:1px solid #eee9df;border-radius:8px;}")
        box = QVBoxLayout(panel)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(8)
        intro = CaptionLabel("可选证据文件。留空时软件会从原始文件转换或自动寻找，填了就按这里的文件走。")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#7a746b;")
        box.addWidget(intro)
        self._path(box, "mzML（可留空，软件自动找）", "mzml")
        self._path(box, "MGF（可留空，软件自动找）", "mgf")
        self._path(box, "MSP/MDMSP（可由 MGF 兜底生成）", "mdmsp")
        self._path(box, "已接受的 MS1 特征表（可选，需含 m/z、RT 和峰边界）", "ms_feature_table")
        self._path(box, "已接受的 MS1-MS2 关联审计（可选）", "feature_ms2_link_audit")
        self._path(box, "人工/历史目标表（可选）", "manual_targets")
        self._path(box, "原始特征全集（可选）", "raw_feature_universe")
        panel.setVisible(False)

        toggle = PushButton("高级输入：mzML / MGF / 特征表 / 目标表")
        toggle.setFixedHeight(40)
        toggle.setStyleSheet(
            "PushButton{background:#ffffff;color:#39342f;border:1px solid #eee9df;border-radius:8px;"
            "font-weight:800;padding:8px;}"
        )
        toggle.setCheckable(True)
        toggle.toggled.connect(panel.setVisible)
        self._analysis_folds.append((toggle,panel))
        layout.addWidget(toggle)
        layout.addWidget(panel)

    def _settings_options(self, layout: QVBoxLayout) -> None:
        settings = CardWidget()
        settings.setStyleSheet("CardWidget{background:#fbfaf7;border:1px solid #eee9df;border-radius:8px;}")
        box = QVBoxLayout(settings)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(8)
        title = StrongBodyLabel("软件环境")
        box.addWidget(title)
        self._combo(
            box,
            "版本模式",
            "edition",
            ["通用版", "SCIEX增强版"],
            "SCIEX增强版" if self.config.edition == "sciex_enhanced" else "通用版",
        )
        self._directory(box, "Skill 路径", "skill_dir", str(self.config.skill_dir))
        self._directory(box, "工具目录", "tools_dir", str(self.config.tools_dir))
        self._directory(box, "运行输出目录", "run_root", str(self.config.run_root))
        self._directory(box, "知识库目录", "knowledge_base_dir", str(self.config.knowledge_base_dir))
        self._path_with_value(box, "PeakView/Analyst 程序", "peakview_exe", str(self.config.peakview_exe or ""))
        self._path_with_value(box, "ProteoWizard msconvert", "msconvert_exe", str(self.config.msconvert_exe or ""))
        self._path_with_value(box, "MZmine 程序", "mzmine_exe", str(self.config.mzmine_exe or ""))
        self._path_with_value(box, "SIRIUS 程序", "sirius_exe", str(self.config.sirius_exe or ""))
        self._path_with_value(box, "MZmine batch 模板", "mzmine_batch_template", str(self.config.mzmine_batch_template or ""))
        self._path_with_value(box, "PubChem 本地库", "pubchem_cache_db", str(self.config.pubchem_cache_db))
        library_row = QHBoxLayout()
        import_library = PushButton(FIF.ADD, "导入 MS/MS 谱库")
        import_library.clicked.connect(self._import_spectral_library)
        install_public = PushButton(FIF.DOWNLOAD, "安装公开植物酚类库")
        install_public.clicked.connect(self._install_public_spectral_library)
        self.library_install_button = install_public
        open_library = PushButton(FIF.FOLDER, "打开谱库目录")
        open_library.clicked.connect(self._open_spectral_library_dir)
        library_row.addWidget(import_library, 1)
        library_row.addWidget(install_public, 1)
        library_row.addWidget(open_library, 1)
        box.addLayout(library_row)
        self.library_status_label = CaptionLabel("")
        self.library_status_label.setWordWrap(True)
        self.library_status_label.setStyleSheet("color:#475467;")
        box.addWidget(self.library_status_label)
        self._refresh_library_status()
        action_row = QHBoxLayout()
        save = PushButton(FIF.SAVE, "保存配置")
        save.clicked.connect(self._save_settings)
        check = PushButton(FIF.SYNC, "重新检测")
        check.clicked.connect(self._refresh_environment)
        action_row.addWidget(save, 1)
        action_row.addWidget(check, 1)
        box.addLayout(action_row)
        self.environment_box = QLabel("环境检测等待中")
        self.environment_box.setWordWrap(True)
        self.environment_box.setStyleSheet(
            "QLabel{background:#ffffff;color:#39342f;border:1px solid #eee9df;border-radius:8px;padding:8px;}"
        )
        box.addWidget(self.environment_box)
        settings.setVisible(False)
        toggle = PushButton("高级环境设置")
        toggle.setFixedHeight(40)
        toggle.setStyleSheet(
            "PushButton{background:#ffffff;color:#39342f;border:1px solid #eee9df;border-radius:8px;"
            "font-weight:800;padding:8px;}"
        )
        toggle.clicked.connect(
            lambda _checked=False, panel=settings, button=toggle: self._toggle_collapsible(
                panel,
                button,
                "高级环境设置",
                "收起高级环境设置",
            )
        )
        layout.addWidget(toggle)
        layout.addWidget(settings)

    def _center_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        page_layout(layout)

        title_row = QHBoxLayout()
        title = QLabel("运行监控")
        page_title(title)
        title_row.addWidget(title)
        title_row.addStretch(1)
        result_button = PushButton(FIF.DOCUMENT, "查看结果复核")
        result_button.clicked.connect(lambda: self._navigate_to(self.final_results_tab_index))
        title_row.addWidget(result_button)
        layout.addLayout(title_row)
        intro = CaptionLabel("按固定顺序监控找峰、峰区间检查、MS1-MS2关联、候选生成和证据门控。")
        self.overview_route_label = intro
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#667085;font-weight:600;")
        layout.addWidget(intro)

        empty_card = CardWidget()
        empty_card.setStyleSheet("CardWidget{background:#f8fafc;border:1px solid #dfe5ec;border-radius:8px;}")
        empty_row = QHBoxLayout(empty_card)
        empty_row.setContentsMargins(16, 12, 16, 12)
        empty_copy = QVBoxLayout()
        empty_copy.setSpacing(2)
        self.overview_selection_label = StrongBodyLabel("当前未选择分析")
        empty_hint = CaptionLabel("新建任务，或从项目总览主动打开已有结果。启动时不会自动载入旧数据。")
        empty_hint.setStyleSheet("color:#667085;")
        empty_copy.addWidget(self.overview_selection_label)
        empty_copy.addWidget(empty_hint)
        empty_row.addLayout(empty_copy, 1)
        new_button = PrimaryPushButton(FIF.ADD, "新建分析")
        new_button.clicked.connect(lambda: self.right_tabs.setCurrentIndex(self.new_analysis_tab_index) if self.right_tabs else None)
        history_button = PushButton(FIF.HISTORY, "项目总览")
        history_button.clicked.connect(self._show_history_page)
        empty_row.addWidget(new_button)
        empty_row.addWidget(history_button)
        layout.addWidget(empty_card)

        self.pulse = AnalystPulse()
        layout.addWidget(self.pulse)
        self.progress = ProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        progress_note = CaptionLabel("进度表示已完成的流程阶段，不是剩余时间估计。")
        progress_note.setStyleSheet("color:#667085;")
        layout.addWidget(progress_note)

        self.metadata_confirmation_card = CardWidget()
        self.metadata_confirmation_card.setStyleSheet(
            "CardWidget{background:#fffaf0;border:1px solid #f0b44c;border-radius:8px;}"
        )
        metadata_layout = QVBoxLayout(self.metadata_confirmation_card)
        metadata_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        metadata_layout.setContentsMargins(14, 12, 14, 12)
        metadata_layout.setSpacing(8)
        metadata_layout.addWidget(StrongBodyLabel("样品信息 · 修改与重试本步"))
        self.metadata_confirmation_label = QLabel("等待AI标准化建议")
        self.metadata_confirmation_label.setTextFormat(Qt.TextFormat.PlainText)
        self.metadata_confirmation_label.setWordWrap(True)
        self.metadata_confirmation_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.metadata_confirmation_label.setStyleSheet("color:#475467;")
        metadata_layout.addWidget(self.metadata_confirmation_label)
        metadata_form = QGridLayout()
        metadata_form.setVerticalSpacing(8)
        metadata_form.setRowMinimumHeight(1, 36)
        self.metadata_plant_input = LineEdit()
        self.metadata_part_input = LineEdit()
        self.metadata_flower_input = ComboBox()
        self.metadata_flower_input.setMinimumWidth(160)
        self.metadata_flower_input.addItems(["请选择花青素状态", "含花青素", "不含花青素", "未知 / 未检测"])
        self.metadata_plant_input.setPlaceholderText("植物中文名，或已确认的英文代码")
        self.metadata_part_input.setPlaceholderText("原部位描述，或 fruit / peel / pulp 等代码")
        for col, (label, widget) in enumerate((("植物", self.metadata_plant_input), ("部位", self.metadata_part_input), ("花青素状态", self.metadata_flower_input))):
            metadata_form.addWidget(QLabel(label), 0, col)
            metadata_form.addWidget(widget, 1, col)
        metadata_layout.addLayout(metadata_form)
        self.metadata_retry_ai_checkbox = CheckBox("本步允许AI联网标准化 · 使用统一模型；不上传原始文件")
        self.metadata_retry_ai_checkbox.setMinimumHeight(28)
        metadata_layout.addWidget(self.metadata_retry_ai_checkbox)
        metadata_layout.addWidget(CaptionLabel("重试只检查上面的样品信息，不运行转换、找峰或MS匹配。通过后仍需点击继续。原始部位描述保留在审计记录中。"))
        metadata_actions = QHBoxLayout()
        metadata_actions.addStretch(1)
        edit_metadata_button = PushButton(FIF.EDIT, "修改样品信息")
        edit_metadata_button.clicked.connect(self._edit_metadata_input)
        self.metadata_retry_button = PushButton(FIF.SYNC, "重试本步")
        self.metadata_retry_button.clicked.connect(self._retry_metadata_step)
        self.metadata_accept_button = PrimaryPushButton(FIF.ACCEPT, "接受建议并继续分析")
        self.metadata_accept_button.clicked.connect(self._accept_metadata_confirmation)
        self.metadata_continue_button = PrimaryPushButton(FIF.PLAY, "继续分析")
        self.metadata_continue_button.clicked.connect(self._continue_metadata_step)
        metadata_actions.addWidget(edit_metadata_button)
        metadata_actions.addWidget(self.metadata_retry_button)
        metadata_actions.addWidget(self.metadata_accept_button)
        metadata_actions.addWidget(self.metadata_continue_button)
        metadata_layout.addLayout(metadata_actions)
        self.metadata_confirmation_card.setVisible(False)
        layout.addWidget(self.metadata_confirmation_card)

        self.conversion_dependency_card = CardWidget()
        self.conversion_dependency_card.setStyleSheet(
            "CardWidget{background:#fff5f3;border:1px solid #e38b78;border-radius:8px;}"
        )
        dependency_layout = QVBoxLayout(self.conversion_dependency_card)
        dependency_layout.setContentsMargins(14, 12, 14, 12)
        dependency_layout.setSpacing(8)
        dependency_layout.addWidget(StrongBodyLabel("转换未完成"))
        dependency_text = QLabel(
            "当前输入是SCIEX WIFF。PlantMS需要ProteoWizard把它转换为mzML和MGF；"
            "安装许可由ProteoWizard及相应厂商组件提供方决定。"
        )
        dependency_text.setWordWrap(True)
        dependency_text.setStyleSheet("color:#475467;")
        dependency_layout.addWidget(dependency_text)
        dependency_actions = QHBoxLayout()
        dependency_actions.addStretch(1)
        download_dependency = PushButton(FIF.DOWNLOAD, "打开官方下载页")
        download_dependency.clicked.connect(self._open_proteowizard_download)
        retry_dependency = PrimaryPushButton(FIF.SYNC, "已安装，检测并继续")
        retry_dependency.clicked.connect(self._resume_after_proteowizard_install)
        dependency_actions.addWidget(download_dependency)
        dependency_actions.addWidget(retry_dependency)
        self.partial_recovery_button = PushButton('排除异常周期后新建筛查')
        self.partial_recovery_button.setToolTip('新建独立任务；保留本次失败记录。最多排除1%扫描，导出标明部分数据。无法读取完整扫描清单时仍会停止。')
        self.partial_recovery_button.clicked.connect(self._start_partial_recovery)
        self.partial_recovery_button.setVisible(False)
        dependency_actions.addWidget(self.partial_recovery_button)
        dependency_layout.addLayout(dependency_actions)
        self.conversion_dependency_card.setVisible(False)
        layout.addWidget(self.conversion_dependency_card)

        self.checkpoint_card = CardWidget()
        self.checkpoint_card.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #f0c36a;border-radius:8px;}")
        checkpoint_layout = QVBoxLayout(self.checkpoint_card)
        checkpoint_layout.setContentsMargins(14, 12, 14, 12)
        checkpoint_layout.setSpacing(8)
        checkpoint_header = QHBoxLayout()
        self.checkpoint_title_label = StrongBodyLabel("找峰阶段检查")
        self.checkpoint_subtitle_label = CaptionLabel("确认峰区间后再进入 MS1-MS2 关联")
        checkpoint_header.addWidget(self.checkpoint_title_label)
        checkpoint_header.addWidget(self.checkpoint_subtitle_label)
        checkpoint_header.addStretch(1)
        open_image = PushButton(FIF.FOLDER, "打开大图")
        open_image.clicked.connect(self._open_checkpoint_overview)
        checkpoint_header.addWidget(open_image)
        checkpoint_layout.addLayout(checkpoint_header)
        self.checkpoint_summary_label = QLabel("等待阶段检查产物")
        self.checkpoint_summary_label.setWordWrap(True)
        self.checkpoint_summary_label.setStyleSheet("color:#475467;font-weight:600;")
        checkpoint_layout.addWidget(self.checkpoint_summary_label)
        self.checkpoint_image_label = QLabel("找峰总览图尚未生成")
        self.checkpoint_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.checkpoint_image_label.setMinimumHeight(330)
        self.checkpoint_image_label.setStyleSheet(
            "QLabel{background:#f8fafc;border:1px solid #d0d5dd;border-radius:6px;color:#667085;}"
        )
        checkpoint_layout.addWidget(self.checkpoint_image_label)
        checkpoint_actions = QHBoxLayout()
        self.checkpoint_primary_label = CaptionLabel("重新找峰噪声阈值：")
        checkpoint_actions.addWidget(self.checkpoint_primary_label)
        self.checkpoint_noise_input = LineEdit()
        self.checkpoint_noise_input.setPlaceholderText("留空=自动估计")
        self.checkpoint_noise_input.setMaximumWidth(190)
        checkpoint_actions.addWidget(self.checkpoint_noise_input)
        self.checkpoint_rt_label = CaptionLabel("RT 容差（分钟）：")
        self.checkpoint_rt_label.setVisible(False)
        checkpoint_actions.addWidget(self.checkpoint_rt_label)
        self.checkpoint_rt_input = LineEdit()
        self.checkpoint_rt_input.setPlaceholderText("默认 0.20")
        self.checkpoint_rt_input.setMaximumWidth(120)
        self.checkpoint_rt_input.setVisible(False)
        checkpoint_actions.addWidget(self.checkpoint_rt_input)
        checkpoint_actions.addStretch(1)
        rerun_button = PushButton(FIF.SYNC, "重新找峰")
        rerun_button.clicked.connect(self._rerun_feature_detection_checkpoint)
        self.checkpoint_rerun_button = rerun_button
        continue_button = PrimaryPushButton(FIF.PLAY, "确认并继续")
        continue_button.clicked.connect(self._continue_feature_detection_checkpoint)
        checkpoint_actions.addWidget(rerun_button)
        checkpoint_actions.addWidget(continue_button)
        checkpoint_layout.addLayout(checkpoint_actions)
        self.checkpoint_card.setVisible(False)
        layout.addWidget(self.checkpoint_card)

        self.overview_body_widget = QWidget()
        body = QHBoxLayout(self.overview_body_widget)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)

        level_card = CardWidget()
        level_card.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}")
        level_layout = QVBoxLayout(level_card)
        level_layout.setContentsMargins(14, 12, 14, 12)
        level_layout.setSpacing(8)
        headline_row = QHBoxLayout()
        headline_row.addWidget(StrongBodyLabel("证据流程"))
        headline_note = CaptionLabel("状态、产物和下一步必须可追溯")
        headline_note.setStyleSheet("color:#667085;")
        headline_row.addWidget(headline_note)
        headline_row.addStretch(1)
        level_layout.addLayout(headline_row)

        self.stage_table = QTableWidget(len(PIPELINE_LEVELS), 4)
        self.stage_table.setHorizontalHeaderLabels(["阶段", "状态", "预期产物 / 当前工具", "下一步"])
        self.stage_table.verticalHeader().setVisible(False)
        self.stage_table.setShowGrid(False)
        self.stage_table.setAlternatingRowColors(True)
        self.stage_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.stage_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.stage_table.verticalHeader().setDefaultSectionSize(35)
        self.stage_table.setStyleSheet(
            "QTableWidget{background:#ffffff;border:1px solid #e4e7ec;border-radius:6px;"
            "alternate-background-color:#f8fafc;selection-background-color:#dff4ef;selection-color:#17212b;}"
            "QTableWidget::item{padding:5px 7px;border:none;}"
            "QHeaderView::section{background:#f2f4f7;color:#475467;font-weight:800;border:none;"
            "border-bottom:1px solid #dfe5ec;padding:7px;}"
        )
        stage_header = self.stage_table.horizontalHeader()
        stage_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        stage_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        stage_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        stage_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for row, (module, _level, title, _desc) in enumerate(PIPELINE_LEVELS):
            self.stage_table.setItem(row, 0, QTableWidgetItem(title))
            self.stage_table.setItem(row, 1, QTableWidgetItem("等待"))
            self.stage_table.setItem(row, 2, QTableWidgetItem(STAGE_EXPECTED_ARTIFACTS[module]))
            self.stage_table.setItem(row, 3, QTableWidgetItem("等待前一阶段"))
        level_layout.addWidget(self.stage_table, 1)
        body.addWidget(level_card, 5)

        evidence_card = CardWidget()
        evidence_card.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}")
        evidence_layout = QVBoxLayout(evidence_card)
        evidence_layout.setContentsMargins(14, 12, 14, 12)
        evidence_layout.addWidget(StrongBodyLabel("结论与证据缺口"))
        self.evidence_box = QLabel(
            "未选择分析\n\n新建分析，或从“项目总览”主动打开一项任务。\n历史结果不会在启动时自动载入。"
        )
        self.evidence_box.setWordWrap(True)
        self.evidence_box.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.evidence_box.setStyleSheet(
            "QLabel{background:#f8fafc;color:#344054;border:1px solid #e4e7ec;border-radius:6px;"
            "padding:10px;line-height:150%;}"
        )
        evidence_layout.addWidget(self.evidence_box, 1)
        ai_button = PushButton(FIF.ROBOT, "让 AI 检查下一步")
        ai_button.clicked.connect(self._toggle_ai_workspace)
        evidence_layout.addWidget(ai_button)
        body.addWidget(evidence_card, 3)
        layout.addWidget(self.overview_body_widget, 1)
        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")
        scroll.setWidget(panel)
        return scroll

    def _history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        page_layout(layout)

        header = QWidget()
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        copy = QVBoxLayout()
        title = QLabel("项目总览")
        page_title(title)
        copy.addWidget(title)
        hint = CaptionLabel("默认显示每份原始数据的当前结果；需要比较旧分析时，展开历史版本。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#667085;")
        copy.addWidget(hint)
        row.addLayout(copy, 1)
        new_button = PrimaryPushButton(FIF.ADD, "新建分析")
        new_button.clicked.connect(lambda: self._navigate_to(self.new_analysis_tab_index))
        open_button = PushButton(FIF.VIEW, "打开所选")
        self.history_open_button = open_button
        open_button.setEnabled(False)
        open_button.clicked.connect(self._open_selected_history)
        row.addWidget(new_button)
        batch_button = PushButton("批量分析")
        batch_button.clicked.connect(self._open_batch_analysis)
        row.addWidget(batch_button)
        row.addWidget(open_button)
        refresh_button = PushButton(FIF.SYNC, "刷新")
        refresh_button.clicked.connect(self._refresh_history_table)
        row.addWidget(refresh_button)
        self.history_cleanup_button = PushButton(FIF.DELETE, "清理任务缓存")
        self.history_cleanup_button.setEnabled(False)
        self.history_cleanup_button.clicked.connect(lambda: self._start_cache_cleanup(self._history_cleanup_run_id()))
        row.addWidget(self.history_cleanup_button)
        layout.addWidget(header)
        self.history_cleanup_status_label = CaptionLabel("选择已完成任务可清理软件副本和中间文件。")
        self.history_cleanup_status_label.setWordWrap(True)
        layout.addWidget(self.history_cleanup_status_label)
        storage_controls = QHBoxLayout()
        self.storage_scan_button = PushButton("查看任务占用")
        self.storage_scan_button.clicked.connect(self._start_storage_scan)
        self.literature_storage_button = PushButton("整理文献存储")
        self.literature_storage_button.clicked.connect(self._start_literature_storage)
        self.storage_auto_checkbox = CheckBox("新分析完成后自动清理转换缓存")
        self.storage_auto_checkbox.setChecked(self.config.cleanup_after_success)
        self.storage_auto_checkbox.setToolTip(
            "新启动分析的清理意图会保存并在重启后恢复。保留源文件、最终结果、谱图核对证据及人工判定。"
            "执行前重新预览并核验保护项；未登记的旧任务仍需手动清理。重新转换需要源文件。"
        )
        self.storage_warning_spin = QSpinBox()
        self.storage_warning_spin.setFixedHeight(40)
        self.storage_warning_spin.setRange(1, 1000)
        self.storage_warning_spin.setSuffix(" GiB")
        self.storage_warning_spin.setValue(self.config.cache_warning_gib)
        self.storage_warning_spin.setToolTip("转换／检查点缓存容量预警；不是硬上限，不会自动删除旧项目。")
        storage_controls.addWidget(self.storage_scan_button)
        storage_controls.addWidget(self.literature_storage_button)
        storage_controls.addWidget(self.storage_auto_checkbox)
        storage_controls.addStretch(1)
        storage_controls.addWidget(CaptionLabel("缓存预警"))
        storage_controls.addWidget(self.storage_warning_spin)
        layout.addLayout(storage_controls)
        self.storage_status_label = CaptionLabel("容量统计仅包括任务目录，不包含文献库和原始样品；旧任务不会自动删除。")
        self.storage_status_label.setWordWrap(True)
        layout.addWidget(self.storage_status_label)
        self.storage_auto_checkbox.toggled.connect(self._save_storage_policy)
        self.storage_warning_spin.valueChanged.connect(self._save_storage_policy)
        project_actions = QHBoxLayout()
        self.history_remove_button = PushButton(FIF.DELETE, '移除项目')
        self.history_remove_button.clicked.connect(self._remove_history_project)
        self.history_restore_button = PushButton('恢复项目')
        self.history_restore_button.clicked.connect(self._restore_history_project)
        self.history_archive_toggle = QCheckBox('回收区（仅已移除项目）')
        self.history_archive_toggle.toggled.connect(self._refresh_history_table)
        project_actions.addWidget(self.history_remove_button)
        project_actions.addWidget(self.history_restore_button)
        self.history_delete_button = PushButton(FIF.DELETE, '彻底删除分析')
        self.history_delete_button.clicked.connect(self._delete_history_project)
        project_actions.addWidget(self.history_delete_button)
        storage_center = PushButton("存储管理")
        storage_center.clicked.connect(self._open_storage_center)
        project_actions.addWidget(storage_center)
        project_actions.addStretch(1)
        project_actions.addWidget(self.history_archive_toggle)
        layout.addLayout(project_actions)

        # Keep maintenance available without placing it in the daily task flow.
        management = QWidget()
        management_layout = QVBoxLayout(management)
        management_layout.setContentsMargins(0,0,0,0)
        for widget in (self.history_cleanup_status_label,self.storage_status_label):layout.removeWidget(widget)
        layout.removeItem(storage_controls);layout.removeItem(project_actions)
        row.removeWidget(self.history_cleanup_button)
        project_actions.insertWidget(0,self.history_cleanup_button)
        management_layout.addWidget(self.history_cleanup_status_label)
        management_layout.addLayout(storage_controls)
        management_layout.addWidget(self.storage_status_label)
        management_layout.addLayout(project_actions)
        management.hide()
        self.history_management_button=PushButton('管理')
        self.history_management_button.setCheckable(True)
        self.history_management_button.toggled.connect(management.setVisible)
        row.addWidget(self.history_management_button)
        layout.addWidget(management)

        summary = QHBoxLayout()
        summary.setSpacing(8)
        for key, label, color in [
            ("total", "全部项目", "#253746"),
            ("active", "运行或待处理", "#1b64a5"),
            ("complete", "分析完成", "#177245"),
            ("blocked", "阻塞或失败", "#a33a2b"),
        ]:
            metric = QLabel(f"{label}\n0")
            metric.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            metric.setMinimumHeight(54)
            metric.setStyleSheet(
                f"QLabel{{background:#ffffff;color:{color};border:1px solid #e2e8ef;"
                "border-radius:9px;padding:8px 12px;font-weight:800;}"
            )
            self.history_metric_labels[key] = metric
            summary.addWidget(metric, 1)
        layout.addLayout(summary)

        filters = QHBoxLayout()
        self.history_search_input = LineEdit()
        self.history_search_input.setPlaceholderText("搜索项目：样品、部位或任务编号")
        self.history_search_input.setClearButtonEnabled(True)
        self.history_search_input.textChanged.connect(self._refresh_history_table)
        self.history_status_filter = ComboBox()
        self.history_status_filter.addItems(
            ["全部状态", "运行中", "等待阶段检查", "等待输入", "已阻塞", "已完成", "失败", "结果无效"]
        )
        self.history_status_filter.currentTextChanged.connect(self._refresh_history_table)
        filters.addWidget(self.history_search_input, 1)
        filters.addWidget(self.history_status_filter)
        self.history_versions_toggle=QCheckBox('显示历史版本')
        self.history_versions_toggle.toggled.connect(self._refresh_history_table)
        filters.addWidget(self.history_versions_toggle)
        self.history_versions_note=CaptionLabel('')
        filters.addWidget(self.history_versions_note)
        layout.addLayout(filters)

        self.history_table = QTableWidget(0, 6)
        self.history_table.setHorizontalHeaderLabels(["时间", "样品", "部位", "极性", "状态", "任务编号"])
        self._prepare_table(self.history_table)
        history_header = self.history_table.horizontalHeader()
        history_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        history_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        history_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        history_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        history_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        history_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.history_table.doubleClicked.connect(lambda _index: self._open_selected_history())
        self.history_table.itemSelectionChanged.connect(self._update_cache_cleanup_buttons)
        self.history_table.itemSelectionChanged.connect(self._update_project_actions)
        layout.addWidget(self.history_table, 1)
        return page

    def _show_history_page(self) -> None:
        self._refresh_history_table()
        if self.right_tabs is not None:
            self.right_tabs.setCurrentIndex(self.history_tab_index)

    def _refresh_history_table(self) -> None:
        table = self.history_table
        if table is None:
            return
        table.clearSpans()
        archived = self.history_archive_toggle is not None and self.history_archive_toggle.isChecked()
        rows = self.agent.list_runs(archived=True) if archived else self.agent.list_runs()
        show_versions=archived or bool(getattr(self,'history_versions_toggle',None) and self.history_versions_toggle.isChecked())
        rows,hidden_versions=current_run_rows(rows,show_history=show_versions)
        if hasattr(self,'history_versions_note'):
            self.history_versions_note.setText(f'历史版本 {hidden_versions} 项' if hidden_versions else '')
        status_labels = {
            'cancelled':'已停止（未完成）',
            "created": "已创建",
            "running": "运行中",
            "paused_review": "等待阶段检查",
            "needs_user": "等待输入",
            "blocked": "已阻塞",
            "complete": "已完成",
            "failed": "失败",
            "invalid": "结果无效",
        }
        if self.history_metric_labels:
            active_statuses = {"created", "running", "paused_review", "needs_user"}
            blocked_statuses = {"blocked", "failed", "invalid"}
            counts = {
                "total": len(rows),
                "active": 0 if archived else sum(str(record.get("status") or "") in active_statuses for record in rows),
                "complete": sum(str(record.get("status") or "") == "complete" for record in rows),
                "blocked": sum(str(record.get("status") or "") in blocked_statuses for record in rows),
            }
            labels = {"total": "当前任务" if not show_versions else "全部版本", "active": "运行或待处理", "complete": "分析完成", "blocked": "需要处理"}
            if archived:
                labels.update(total="回收区项目", active="活动任务", complete="移除前已完成", blocked="移除前阻塞或失败")
            for key, metric in self.history_metric_labels.items():
                metric.setText(f"{labels[key]}\n{counts[key]}")
        search_widget = getattr(self, "history_search_input", None)
        status_widget = getattr(self, "history_status_filter", None)
        search = search_widget.text().strip().lower() if search_widget is not None else ""
        status_filter = status_widget.currentText() if status_widget is not None else "全部状态"
        filtered_rows = []
        for record in rows:
            request = record.get("request") if isinstance(record.get("request"), dict) else {}
            haystack = " ".join(
                str(value or "")
                for value in (
                    request.get("plant"),
                    request.get('sample_name'),request.get('raw_file'),
                    request.get("plant_part"),
                    request.get("polarity"),
                    record.get("run_id"),
                )
            ).lower()
            status_text = status_labels.get(str(record.get("status") or ""), str(record.get("status") or "-"))
            if search and search not in haystack:
                continue
            if status_filter != "全部状态" and status_text != status_filter:
                continue
            filtered_rows.append(record)
        rows = filtered_rows
        table.setColumnHidden(5,not show_versions)
        table.setRowCount(len(rows))
        for row_index, record in enumerate(rows):
            request = record.get("request") if isinstance(record.get("request"), dict) else {}
            timestamp = float(record.get("created_at") or record.get("updated_at") or 0)
            created = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M") if timestamp else "-"
            values = [
                created,
                str(request.get("sample_name") or request.get("plant") or "-"),
                str(request.get("plant_part") or "-"),
                str(request.get("polarity") or "-"),
                ('已移除 · ' if archived else '') + status_labels.get(str(record.get("status") or ""), str(record.get("status") or "-")),
                str(record.get("run_id") or "-"),
            ]
            if str(request.get('sample_name') or '').endswith('_RT修复重算'):
                values[1]=str(request.get('plant') or request['sample_name'].removesuffix('_RT修复重算'))
            raw_stem=Path(str(request.get('raw_file') or '')).stem
            if raw_stem and raw_stem not in values[1]:values[1]+=' · '+raw_stem
            values[3]={'POS':'正离子','NEG':'负离子'}.get(values[3],values[3])
            if not archived and not record.get('_current_version',True):values[4]+=' · 历史版本'
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(f"原始文件：{request.get('raw_file') or '未记录'}\n任务：{record.get('run_id')}\n生成版本：{record.get('app_version') or '未记录'}")
                item.setData(Qt.ItemDataRole.UserRole, str(record.get("run_id") or ""))
                table.setItem(row_index, column, item)
        if not rows:
            table.setRowCount(1)
            item = QTableWidgetItem("暂无历史分析")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            table.setItem(0, 0, item)
            table.setSpan(0, 0, 1, table.columnCount())
        self._update_cache_cleanup_buttons()
        self._update_project_actions()

    def _update_project_actions(self) -> None:
        run_id = self._history_cleanup_run_id()
        archived = self.history_archive_toggle is not None and self.history_archive_toggle.isChecked()
        reason = ''
        if run_id and not archived:
            try:
                record = self.agent.load_run(run_id)
                if record.status in {'running', 'created'}:
                    reason = '项目正在运行或启动，请先结束运行。'
                elif self.agent.quick_online.is_running(run_id):
                    reason = '后台联网补充仍在进行，结束后可移除。'
                elif self._cleanup_phase and self._cleanup_run_id == run_id:
                    reason = '正在清理此项目，结束后可移除。'
            except (OSError, ValueError):
                reason = '项目记录不可读，请刷新。'
        if self.history_remove_button is not None:
            self.history_remove_button.setEnabled(bool(run_id) and not archived and not reason)
            self.history_remove_button.setToolTip(reason or '移入可恢复的回收区；不删除源文件、结果或缓存。')
        if self.history_restore_button is not None:
            self.history_restore_button.setEnabled(bool(run_id) and archived)
        if self.history_open_button is not None:
            self.history_open_button.setEnabled(bool(run_id) and not archived)
        if hasattr(self, 'history_delete_button'):
            self.history_delete_button.setEnabled(bool(run_id) and not reason and not self._cleanup_phase)
            self.history_delete_button.setToolTip("先预览，后删除本分析的受管文件，包括结果与人工判定；不删除外部源文件。")

    def _remove_history_project(self) -> None:
        run_id = self._history_cleanup_run_id()
        if not run_id or (self.history_archive_toggle and self.history_archive_toggle.isChecked()):
            return
        answer = QMessageBox.question(self, '确认移除项目',
            f'将项目 {run_id} 移入可恢复的回收区。\n源文件、结果和缓存均保留，不会释放磁盘空间。\n勾选“显示已移除项目”后可恢复。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.agent.run_repository.archive(run_id)
        except (OSError, ValueError, RuntimeError) as exc:
            self._toast('未移除项目', str(exc), error=True)
            return
        if self.selected_run_id == run_id:
            self.selected_run_id = None
            self._last_run_state_mtime_ns = None
            self._last_render_signature = None
            self.pulse.animate(False)
            self._quick_online_eligible = ('', False)
            self.final_preview_table.setRowCount(0)
            if self.result_feature_list is not None:
                self.result_feature_list.clear()
            if self.result_candidate_header is not None:
                self.result_candidate_header.setText('项目已移除；请恢复或打开其他项目')
            for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
                if plot is not None:
                    plot.clear()
            for button in (self.result_output_button, self.result_master_button, self.review_export_button):
                button.setEnabled(False)
            if self.workflow_context_label is not None:
                self.workflow_context_label.setText('尚未选择项目')
            if self.overview_selection_label is not None:
                self.overview_selection_label.setText('项目已移除；请恢复或打开其他项目')
            if self.final_output_box is not None:
                self.final_output_box.setText('未选择项目，不显示此前结果。')
            if self.final_image_preview is not None:
                self.final_image_preview.clear()
            self._update_quick_online_status()
        self._refresh_history_table()
        self._toast('项目已移除', '可在“显示已移除项目”中恢复；文件未删除。')

    def _restore_history_project(self) -> None:
        run_id = self._history_cleanup_run_id()
        if not run_id or not self.history_archive_toggle.isChecked():
            return
        try:
            self.agent.run_repository.restore(run_id)
        except (OSError, ValueError, RuntimeError) as exc:
            self._toast('未恢复项目', str(exc), error=True)
            return
        self.history_archive_toggle.setChecked(False)
        self._refresh_history_table()
        self._toast('项目已恢复', '项目记录和原有文件均保留。')

    def _open_selected_history(self) -> None:
        if self.history_archive_toggle is not None and self.history_archive_toggle.isChecked():
            self._toast('项目已移除', '请先恢复项目，再打开或运行。', error=True)
            return
        table = self.history_table
        if table is None or table.currentRow() < 0:
            self._toast("未选择历史任务", "请先选择一行历史分析。", error=True)
            return
        item = table.item(table.currentRow(), 0)
        run_id = str(item.data(Qt.ItemDataRole.UserRole) or "") if item else ""
        if not run_id:
            return
        try:
            run = self.agent.load_run(run_id)
        except (FileNotFoundError, json.JSONDecodeError):
            self._toast("历史任务不可用", "运行记录不存在或已经损坏。", error=True)
            self._refresh_history_table()
            return
        self.selected_run_id = run_id
        self._auto_final_tab_run_id = run_id
        self._last_run_state_mtime_ns = None
        self._review_preview_signature = None
        self._last_run_status = ""
        self._render_run(run)
        if self.right_tabs is not None:
            self.right_tabs.setCurrentIndex(self.overview_tab_index)

    def _history_cleanup_run_id(self) -> str:
        table = self.history_table
        if table is None or table.currentRow() < 0:
            return ""
        item = table.item(table.currentRow(), 0)
        return str(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else ""

    def _cache_cleanup_unavailable_reason(self, run_id: str) -> str:
        if not run_id:
            return "请先选择一个已完成任务。"
        if self._cleanup_phase:
            return "当前缓存清理仍在进行，请等待结束。"
        if self._literature_storage_phase:
            return "文献存储整理仍在进行，请等待结束。"
        try:
            run = self.agent.run_repository.load(run_id, include_archived=True)
        except (OSError, ValueError, KeyError):
            return "任务记录不可读，请刷新项目列表。"
        if run.status != "complete":
            return "仅可清理已完成任务；运行中、等待复核或输入、失败及阻塞任务均保留恢复文件。"
        if str(getattr(run.request, "run_mode", "")) != "final_pipeline":
            return "仅已完成的完整分析可清理；入口检查和演示任务不适用。"
        return ""

    def _update_cache_cleanup_buttons(self) -> None:
        for button, run_id in (
            (self.history_cleanup_button, self._history_cleanup_run_id()),
            (self.result_cleanup_button, self.selected_run_id or ""),
        ):
            if button is None:
                continue
            reason = self._cache_cleanup_unavailable_reason(run_id)
            button.setEnabled(not reason)
            button.setToolTip(reason or "先扫描当前任务，确认清理范围和可释放空间；保留源文件、最终结果及人工判定。")
            button.setText({"preview": "扫描缓存中…", "apply": "清理缓存中…", "confirm": "等待清理确认…"}.get(self._cleanup_phase, "清理任务缓存"))

    @staticmethod
    def _format_cleanup_bytes(value: Any) -> str:
        size = max(0, int(value or 0))
        for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
            if size < 1024 or unit == "TiB":
                return f"{size:.1f} {unit}"
            size /= 1024
        return "0 B"

    def _set_cache_cleanup_status(self, message: str, *, error: bool = False) -> None:
        for label in (self.result_cleanup_status_label, self.history_cleanup_status_label):
            if label is not None:
                label.setText(message)
                label.setStyleSheet("color:#b42318;" if error else "color:#65757c;")

    def _save_storage_policy(self, *_args: Any) -> None:
        previous = self.config
        try:
            updated = self.config.with_updates(
                cleanup_after_success=self.storage_auto_checkbox.isChecked(),
                cache_warning_gib=self.storage_warning_spin.value(),
            )
            updated.save()
            self._accept_ai_config(updated)
            if not updated.cleanup_after_success:
                self._auto_cleanup_pending.clear()
            self.storage_status_label.setText(
                "已保存：仅对本次软件会话中新启动的分析生效；旧任务需手动清理。缓存预警不是硬上限。"
            )
        except Exception as exc:
            with QSignalBlocker(self.storage_auto_checkbox), QSignalBlocker(self.storage_warning_spin):
                self.storage_auto_checkbox.setChecked(previous.cleanup_after_success)
                self.storage_warning_spin.setValue(previous.cache_warning_gib)
            self._toast("缓存设置保存失败", str(exc), error=True)

    def _start_storage_scan(self) -> None:
        if self._storage_future is not None:
            return
        service = CacheCleanupService(self.config.run_root)
        self.storage_scan_button.setEnabled(False)
        self.storage_status_label.setText("正在后台统计任务占用，不读取整份谱图到内存，不删除文件…")
        self._storage_future = self._cleanup_executor.submit(service.storage_summary)

    def _storage_inventory_roots(self) -> list[StorageRoot]:
        roots = [StorageRoot("knowledge",self.config.knowledge_base_dir),
                 StorageRoot("results",self.config.run_root),
                 StorageRoot("settings",self.config.app_data_dir)]
        if getattr(sys,"frozen",False):
            roots.insert(0,StorageRoot("program",Path(sys.executable).parent))
        for tool in (self.config.msconvert_exe,self.config.mzmine_exe):
            if tool is not None:
                roots.append(StorageRoot("tools",tool.parent))
        roots.extend(registered_roots(self.config.run_root.resolve().parent))
        return roots

    def _storage_inventory_token(self) -> tuple[str,...]:
        return tuple(f"{root.kind}:{root.path}" for root in self._storage_inventory_roots())

    def _open_storage_center(self) -> None:
        self._navigate_to(self.system_tab_index)
        self.system_settings_tabs.setCurrentIndex(self.storage_settings_tab_index)
        if self._inventory_future is None:
            self._start_storage_inventory()

    def _storage_center_compact_literature(self) -> None:
        self._navigate_to(self.history_tab_index)
        self._start_literature_storage()

    def _start_storage_inventory(self) -> None:
        if self._inventory_future is not None:
            return
        try:
            roots=self._storage_inventory_roots()
        except (OSError,ValueError,KeyError) as exc:
            self._toast('存储目录登记无效',str(exc),error=True)
            return
        self._inventory_result = None
        self._inventory_config_token = self._storage_inventory_token()
        self.storage_inventory_table.setRowCount(0)
        self.storage_inventory_export.setEnabled(False)
        self.storage_inventory_scan.setEnabled(False)
        self.storage_inventory_cancel.setEnabled(True)
        self._inventory_started=time.monotonic()
        self.storage_inventory_summary.setText("后台读取文件元数据，不载入全文或谱图，不删除文件…")
        self._inventory_service = StorageInventoryService(roots)
        self._inventory_future = self._inventory_executor.submit(self._inventory_service.scan)

    def _poll_storage_inventory(self) -> None:
        future = self._inventory_future
        if future is None:
            return
        if not future.done():
            if self._inventory_service is not None:
                progress = self._inventory_service.progress()
                self.storage_inventory_summary.setText(
                    f"正在扫描{progress.get('category','')}：已统计 {progress.get('files',0):,} 个文件；已用 {time.monotonic()-self._inventory_started:.0f} 秒；可停止，不删除文件。")
            return
        self._inventory_future = None
        self.storage_inventory_scan.setEnabled(True)
        self.storage_inventory_cancel.setEnabled(False)
        try:
            result = future.result()
            if self._inventory_config_token != self._storage_inventory_token():
                self.storage_inventory_summary.setText("扫描期间数据目录配置已变化，旧统计已丢弃；请重新扫描。")
                return
            if result.get("status") == "cancelled":
                self.storage_inventory_summary.setText("已停止扫描，未删除文件。")
                return
            self._inventory_result = result
            self.storage_inventory_export.setEnabled(True)
            self.storage_inventory_summary.setText(
                f"{'部分统计' if result['status']!='complete' else '统计完成'} · 实际占用 "
                f"{self._format_cleanup_bytes(result['allocated_bytes'])} · 文件大小 "
                f"{self._format_cleanup_bytes(result['logical_bytes'])} · {result['files']:,} 个文件\n"
                "重复路径与硬链接只计一次；这是当前快照，不是承诺可释放的容量。")
            table = self.storage_inventory_table
            table.setRowCount(len(result["rows"]))
            for row,entry in enumerate(result["rows"]):
                values = (entry["label"],self._format_cleanup_bytes(entry["allocated_bytes"]) if entry["paths"] else "未扫描",
                    self._format_cleanup_bytes(entry["logical_bytes"]) if entry["paths"] else "—",f"{entry['files']:,}",entry["policy"])
                for column,value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setToolTip("\n".join(entry["paths"]) if column==0 else str(value))
                    table.setItem(row,column,item)
            disks = "；".join(f"{volume['volume']} 可用 {self._format_cleanup_bytes(volume['free_bytes'])}"
                             for volume in result["volumes"])
            details = f"错误 {len(result['errors'])} 项；跳过链接 {result['skipped_links']} 项；未找到目录 {len(result['missing_roots'])} 项。"
            self.storage_inventory_scope.setText(f"{disks}\n{details} 不含开发历史及目录外的原始样品。")
        except Exception as exc:
            self.storage_inventory_summary.setText(f"存储扫描失败：{exc}；未删除文件。")
        finally:
            self._inventory_service = None

    def _export_storage_inventory(self) -> None:
        if self._inventory_result is None:
            return
        if self._inventory_config_token != self._storage_inventory_token():
            self._toast("请重新扫描","数据目录配置已变化，不能导出旧统计。",error=True)
            return
        value,_ = QFileDialog.getSaveFileName(self,"导出脱敏存储诊断","plantms-storage.json","JSON 文件 (*.json)")
        if not value:
            return
        target = Path(value)
        # Export a new diagnostic, never overwrite a source/config/result file.
        try:
            with target.open("x",encoding="utf-8") as handle:
                json.dump(public_storage_report(self._inventory_result),handle,ensure_ascii=False,indent=2)
                handle.write("\n")
            self._toast("已导出存储诊断","报告不含个人路径、样品名称或配置凭据。")
        except FileExistsError:
            self._toast("未覆盖文件","目标已存在，请选择新的文件名。",error=True)
        except OSError as exc:
            self._toast("导出失败",str(exc),error=True)

    def _start_literature_storage(self) -> None:
        if self._literature_storage_future is not None or self._cleanup_phase:
            self._toast("请等待", "另一项存储整理仍在进行。")
            return
        try:
            self._literature_storage_service = LiteratureStorageService(self.config.knowledge_base_dir)
            self._literature_storage_phase = "preview"
            self.literature_storage_button.setEnabled(False)
            self._update_cache_cleanup_buttons()
            self.storage_status_label.setText("后台核对文献副本：只扫描，不删除；已入库原文证据仍需保留。")
            self._literature_storage_future = self._cleanup_executor.submit(self._literature_storage_service.preview)
        except (OSError,ValueError) as exc:
            self._literature_storage_phase = ""
            self.literature_storage_button.setEnabled(True)
            self._toast("文献存储扫描失败",str(exc),error=True)

    def _poll_literature_storage(self) -> None:
        future = self._literature_storage_future
        if future is None:
            return
        if not future.done():
            if self._literature_storage_service is not None:
                progress = self._literature_storage_service.progress()
                if progress.get("phase") == "apply":
                    self.storage_status_label.setText(
                        f"后台整理文献 {progress.get('done',0)} / {progress.get('total',0)}；"
                        f"累计节省 {self._format_cleanup_bytes(progress.get('saved_bytes'))}。原文路径与内容保留。")
            return
        self._literature_storage_future = None
        try:
            result = future.result()
            if self._literature_storage_phase == "preview":
                copies = sum(len(group["files"])-1 for group in result["duplicate_groups"])
                message = (
                    f"发现 {copies} 份完全相同的受管文献副本，重复文件大小合计 "
                    f"{self._format_cleanup_bytes(result['duplicate_logical_bytes'])}。\n"
                    f"另有 {len(result['text_files'])} 个文本文件可尝试无损压缩。\n\n"
                    "同一磁盘的相同文献附件将共用一份只读内容，但所有原路径仍可打开。"
                    "不要直接编辑共享原文，需要修改时请另存新文件。\n"
                    "不删除唯一原文、正式MS记录、数据库、原始样品或最终结果。"
                    "文本压缩后的实际节省量完成后显示。是否继续？")
                answer = QMessageBox.question(self,"整理文献存储",message,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Yes:
                    self._literature_storage_phase = "apply"
                    self._literature_storage_future = self._cleanup_executor.submit(self._literature_storage_service.apply,result)
                else:
                    self.storage_status_label.setText("已取消文献整理，未合并或压缩文件。")
            else:
                report_dir = self.config.app_data_dir / "storage_reports"
                report_dir.mkdir(parents=True,exist_ok=True)
                report = report_dir / ("literature_storage_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".json")
                report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
                self.storage_status_label.setText(
                    f"文献整理完成：合并 {result['merged_files']} 份重复附件，处理 {result['compressed_files']} 个文本；"
                    f"实际节省 {self._format_cleanup_bytes(result['saved_bytes'])}；跳过 {len(result['errors'])} 项。原文路径与校验值保留。")
                self.storage_status_label.setToolTip(f"完整整理记录：{report}")
        except Exception as exc:
            self.storage_status_label.setText(f"文献整理已停止：{exc}；未清空任何文献目录。")
            self._toast("文献整理未完成",str(exc),error=True)
        finally:
            if self._literature_storage_future is None:
                self._literature_storage_phase = ""
                self._literature_storage_service = None
                self.literature_storage_button.setEnabled(True)
                self._update_cache_cleanup_buttons()

    def _poll_storage_scan(self) -> None:
        if self._storage_future is None or not self._storage_future.done():
            return
        future, self._storage_future = self._storage_future, None
        self.storage_scan_button.setEnabled(True)
        try:
            result = future.result()
            cache_bytes = int(result.get("cache_bytes", 0))
            over = cache_bytes >= self.config.cache_warning_gib * 1024 ** 3
            self.storage_status_label.setText(
                f"任务总占用 {self._format_cleanup_bytes(result.get('bytes'))}；"
                f"转换／检查点缓存 {self._format_cleanup_bytes(cache_bytes)}；"
                f"其他文件 {self._format_cleanup_bytes(result.get('retained_bytes'))}。"
                + ("已达到预警阈值。" if over else "")
                + ("统计不完整，请检查目录访问权限。" if result.get("status") != "complete" else "")
                + "缓存数量不等于可删除数量；清理前仍会逐任务核验。"
            )
            self.storage_status_label.setStyleSheet("color:#b42318;" if over else "color:#65757c;")
        except Exception as exc:
            self.storage_status_label.setText(f"容量统计失败，未删除文件：{exc}")

    def _arm_auto_cache_cleanup(self, run_id: str) -> None:
        if self.config.cleanup_after_success:
            try:save_intent(self.config.run_root,run_id)
            except (OSError,ValueError,RuntimeError) as exc:
                self._toast('自动清理未登记',str(exc),error=True);return
            self._auto_cleanup_pending[run_id] = (self.config.run_root.resolve(), None)

    def _poll_auto_cache_cleanup(self) -> None:
        if not self.config.cleanup_after_success or self._cleanup_phase or self._literature_storage_phase:
            return
        for run_id, (root, seen_complete) in list(self._auto_cleanup_pending.items()):
            if root != self.config.run_root.resolve():
                self._auto_cleanup_pending.pop(run_id, None)
                continue
            try:
                run = self.agent.load_run(run_id)
            except (OSError, ValueError, KeyError):
                self._auto_cleanup_pending.pop(run_id, None)
                continue
            if run.status in {"failed", "blocked", "invalid", "cancelled"}:
                self._auto_cleanup_pending.pop(run_id, None)
                save_intent(root,run_id,'analysis_not_complete')
            elif run.status == "complete":
                if seen_complete is None:
                    self._auto_cleanup_pending[run_id] = (root, time.monotonic())
                elif time.monotonic() - seen_complete >= 2:
                    self._auto_cleanup_pending.pop(run_id, None)
                    self._start_cache_cleanup(run_id, automatic=True)
                    return

    def _start_cache_cleanup(self, run_id: str, *, automatic: bool = False) -> None:
        reason = self._cache_cleanup_unavailable_reason(run_id)
        if reason:
            self._set_cache_cleanup_status(reason, error=True)
            self._toast("暂不可清理", reason, error=True)
            self._update_cache_cleanup_buttons()
            return
        self._cleanup_run_id = run_id
        self._cleanup_automatic = automatic
        self._cleanup_service = CacheCleanupService(self.config.run_root)
        self._cleanup_phase = "preview"
        self._set_cache_cleanup_status(f"任务 {run_id}：正在后台扫描软件副本和中间文件…")
        self._update_cache_cleanup_buttons()
        self._cleanup_future = self._cleanup_executor.submit(self._cleanup_service.preview, run_id)

    def _confirm_cache_cleanup(self, plan: dict[str, Any]) -> bool:
        directories = plan.get("directories") or []
        detail = "\n".join(
            f"{item.get('path', '')}\n  {int(item.get('files', 0) or 0)} 个文件，{self._format_cleanup_bytes(item.get('bytes', 0))}"
            for item in directories
        )
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("确认清理任务缓存")
        dialog.setText(
            f"任务 {plan.get('run_id', self._cleanup_run_id)}\n"
            f"将删除 {len(directories)} 个中间目录中的 {int(plan.get('file_count', 0) or 0)} 个文件，"
            f"预计释放 {self._format_cleanup_bytes(plan.get('bytes', 0))}。"
        )
        dialog.setInformativeText(
            "只清理该任务的软件副本和中间文件。\n"
            "保留最初选择的源文件、最终结果、最终证据和人工判定记录。\n"
            "删除不可撤销；重新分析时需要从源文件重新生成缓存。\n"
            "展开“详细信息”可核对将删除的完整目录范围。"
            + ("\n警告：部分原始输入已不在记录位置。清理转换缓存后，可能无法重新分析；请先找回源文件。"
               if plan.get("missing_source_files") else "")
        )
        dialog.setDetailedText(detail + ("\n\n源文件位置缺失：\n" + "\n".join(plan["missing_source_files"])
                                        if plan.get("missing_source_files") else ""))
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        dialog.button(QMessageBox.StandardButton.Ok).setText("确认清理")
        dialog.button(QMessageBox.StandardButton.Cancel).setText("取消")
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return dialog.exec() == QMessageBox.StandardButton.Ok

    def _poll_cache_cleanup(self) -> None:
        future = self._cleanup_future
        if future is None or not future.done():
            return
        self._cleanup_future = None
        phase = self._cleanup_phase
        run_id = self._cleanup_run_id
        failed=True
        try:
            result = future.result()
            if phase == "preview":
                if not result.get("eligible"):
                    message = str(result.get("reason") or "当前任务不符合清理条件。")
                    empty = bool(result.get("signature")) and not result.get("directories")
                    self._set_cache_cleanup_status(f"任务 {run_id}：{message}", error=not empty)
                    self._toast("无需清理" if empty else "未执行清理", message, error=not empty)
                elif not result.get("directories"):
                    self._set_cache_cleanup_status(f"任务 {run_id}：没有可清理的中间文件。")
                    self._toast("无需清理", "当前任务没有可清理的中间文件。")
                elif self._cleanup_automatic and result.get("missing_source_files"):
                    self._set_cache_cleanup_status(
                        f"任务 {run_id}：源文件已不在记录位置，为保留重新分析能力，未自动清理转换缓存。", error=True
                    )
                else:
                    self._cleanup_phase = "confirm"
                    self._update_cache_cleanup_buttons()
                    approved = self.config.cleanup_after_success if self._cleanup_automatic else self._confirm_cache_cleanup(result)
                    if approved:
                        assert self._cleanup_service is not None
                        self._cleanup_phase = "apply"
                        self._set_cache_cleanup_status(f"任务 {run_id}：正在后台清理，完成后显示实际释放空间…")
                        self._cleanup_future = self._cleanup_executor.submit(self._cleanup_service.apply, result)
                    else:
                        self._set_cache_cleanup_status(f"任务 {run_id}：已取消，未删除文件。")
            else:
                errors = result.get("errors") or []
                status = str(result.get("status") or "")
                failed = bool(errors) or status.startswith(("blocked", "failed", "refused"))
                summary = str(result.get("summary") or "清理已结束。")
                message = (
                    f"任务 {run_id}：{summary} "
                    f"已删除 {int(result.get('removed_files', 0) or 0)} 个文件，"
                    f"释放 {self._format_cleanup_bytes(result.get('removed_bytes', 0))}。"
                )
                if errors:
                    first_error = errors[0]
                    message += f" 未完成 {len(errors)} 项：{first_error.get('error', first_error)}"
                self._set_cache_cleanup_status(message, error=failed)
                self._toast("清理未全部完成" if failed else "缓存清理完成", message, error=failed)
                if self.selected_run_id == run_id:
                    self._review_rows_signature = None
                    self._review_rows_cache = []
                    self._review_preview_signature = None
                    self._last_run_state_mtime_ns = None
                    self._last_render_signature = None
        except Exception as exc:
            message = f"任务 {run_id}：清理未完成：{exc}。已保留的源文件和最终结果不会作为重试删除目标。"
            self._set_cache_cleanup_status(message, error=True)
            self._toast("缓存清理失败", message, error=True)
        finally:
            if self._cleanup_future is None:
                if self._cleanup_automatic:
                    try:save_intent(self.config.run_root,run_id,'completed' if phase=='apply' and not failed else 'review_required')
                    except (OSError,ValueError,RuntimeError):pass
                self._cleanup_phase = ""
                self._cleanup_service = None
                self._cleanup_automatic = False
            self._update_cache_cleanup_buttons()

    def _right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        tabs = QTabWidget()
        self.right_tabs = tabs

        tabs.setDocumentMode(True)
        tabs.setStyleSheet(
            "QTabWidget::pane{border:1px solid #ebe7df;border-radius:8px;background:#ffffff;}"
            "QTabBar::tab{background:#fbfaf7;color:#39342f;border:1px solid #eee9df;"
            "padding:9px 18px;border-top-left-radius:8px;border-top-right-radius:8px;font-weight:800;}"
            "QTabBar::tab:selected{background:#111111;color:#ffffff;border-color:#111111;}"
        )
        self.script_panel = AtelierScriptPanel(self.config)
        tabs.addTab(self.script_panel, "执行进度")
        tabs.addTab(self._final_results_page(), "结果与复核")
        layout.addWidget(tabs, 1)
        return panel

    def _legacy_final_results_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        page_layout(layout)

        title_row = QHBoxLayout()
        title = QLabel("结果复核")
        page_title(title)
        title_row.addWidget(title)
        title_row.addStretch(1)
        back_to_review = PushButton(FIF.LEFT_ARROW, "运行监控")
        back_to_review.clicked.connect(lambda: self._navigate_to(self.overview_tab_index))
        to_activity = PrimaryPushButton(FIF.RIGHT_ARROW, "模型与预测")
        to_activity.clicked.connect(lambda: self._navigate_to(self.activity_prediction_tab_index))
        title_row.addWidget(back_to_review)
        title_row.addWidget(to_activity)
        self.result_status_label = QLabel("未选择任务")
        self.result_status_label.setStyleSheet(
            "QLabel{background:#f2f4f7;color:#475467;border-radius:6px;padding:5px 10px;font-weight:800;}"
        )
        title_row.addWidget(self.result_status_label)
        layout.addLayout(title_row)

        self.result_run_label = QLabel("请从项目总览中打开一项任务。")
        self.result_run_label.setStyleSheet("color:#667085;font-weight:700;")
        self.result_run_label.setWordWrap(True)
        layout.addWidget(self.result_run_label)

        metrics = QHBoxLayout()
        metrics.setSpacing(8)
        self.result_metric_labels.clear()
        for key, label, color in [
            ("features", "真实色谱峰", "#344054"),
            ("same_peak", "同峰 MS1-MS2", "#175cd3"),
            ("literature", "论文强匹配", "#7a2e0e"),
            ("main", "可报告候选", "#067647"),
        ]:
            metric = QLabel(f"{label}\n-")
            metric.setAlignment(Qt.AlignmentFlag.AlignCenter)
            metric.setMinimumHeight(58)
            metric.setStyleSheet(
                f"QLabel{{background:#f8fafc;color:{color};border:1px solid #e4e7ec;"
                "border-radius:6px;padding:6px;font-weight:800;}"
            )
            self.result_metric_labels[key] = metric
            metrics.addWidget(metric, 1)
        layout.addLayout(metrics)

        self.final_output_box = QLabel("未选择运行。")
        self.final_output_box.setWordWrap(True)
        self.final_output_box.setMinimumHeight(38)
        self.final_output_box.setStyleSheet(
            "QLabel{background:#ecfdf3;color:#065f46;border:1px solid #a7f3d0;border-radius:6px;"
            "padding:8px 10px;font-weight:700;}"
        )
        layout.addWidget(self.final_output_box)

        self.result_blocker_box = QLabel("证据限制会显示在这里。")
        self.result_blocker_box.setWordWrap(True)
        self.result_blocker_box.setStyleSheet(
            "QLabel{background:#fff7ed;color:#9a3412;border:1px solid #fed7aa;border-radius:6px;"
            "padding:7px 10px;font-weight:700;}"
        )
        layout.addWidget(self.result_blocker_box)

        controls = QHBoxLayout()
        self.result_search_input = LineEdit()
        self.result_search_input.setPlaceholderText("搜索候选名称、Feature、DOI或m/z")
        self.result_search_input.setClearButtonEnabled(True)
        self.result_search_input.setMinimumWidth(240)
        self.result_search_input.textChanged.connect(self._schedule_result_search)
        controls.addWidget(self.result_search_input, 1)
        self.result_filter_combo = ComboBox()
        self.result_filter_combo.addItems(
            [
                "论文 MS1+MS2 强匹配",
                "论文 MS2 部分匹配",
                "论文自定义阈值粗筛",
                "实验谱库匹配",
                "算法候选",
                "未知峰",
                "全部审计",
            ]
        )
        self.result_filter_combo.setMinimumWidth(210)
        self.result_filter_combo.currentTextChanged.connect(self._refresh_result_filter)
        controls.addWidget(self.result_filter_combo)
        open_output = PushButton(FIF.FOLDER, "打开输出目录")
        open_output.clicked.connect(
            lambda _checked=False: self._open_current_artifact("final_output_dir")
        )
        controls.addWidget(open_output)
        export_result = PushButton(FIF.DOCUMENT, "打开完整证据表")
        export_result.clicked.connect(
            lambda _checked=False: self._open_current_artifact("final_output_master_evidence_csv")
        )
        controls.addWidget(export_result)
        layout.addLayout(controls)

        self.final_preview_table = QTableWidget(0, 6)
        self.final_preview_table.setMinimumHeight(390)
        self.final_preview_table.setHorizontalHeaderLabels(
            ["候选物质", "RT", "MS1", "MS2 匹配", "证据结论", "论文 DOI"]
        )
        self._prepare_table(self.final_preview_table)
        self.final_preview_table.setWordWrap(False)
        self.final_preview_table.setStyleSheet(
            "QTableWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;outline:none;"
            "alternate-background-color:#f7f9fb;selection-background-color:#dff1ee;"
            "selection-color:#17262c;}"
            "QTableWidget::item{padding:4px 7px;border:none;outline:none;}"
            "QTableWidget::item:selected{background:#dff1ee;color:#17262c;border:none;outline:none;}"
            "QHeaderView::section{background:#f7f9fb;color:#65757c;font-weight:700;border:none;"
            "border-bottom:1px solid #d8e0e4;padding:6px;}"
        )
        self.final_preview_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.final_preview_table.itemSelectionChanged.connect(self._render_selected_result_evidence)
        self.final_preview_table.cellClicked.connect(self._handle_result_table_click)
        self.final_preview_table.verticalHeader().setDefaultSectionSize(58)
        header = self.final_preview_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        review_splitter = QSplitter(Qt.Orientation.Horizontal)
        review_splitter.setChildrenCollapsible(False)
        review_splitter.setHandleWidth(6)
        review_splitter.setStyleSheet("QSplitter::handle{background:#eef1f4;}")
        table_panel = QWidget()
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.addWidget(self.final_preview_table)
        review_splitter.addWidget(table_panel)

        detail_row = QHBoxLayout()
        detail_row.addWidget(StrongBodyLabel("证据详情"))
        detail_row.addStretch(1)
        self.result_evidence_doi_button = PushButton(FIF.LINK, "打开 DOI")
        self.result_evidence_doi_button.setEnabled(False)
        self.result_evidence_doi_button.clicked.connect(self._open_selected_result_doi)
        detail_row.addWidget(self.result_evidence_doi_button)
        detail_panel = CardWidget()
        detail_panel.setMinimumWidth(320)
        detail_panel.setMaximumWidth(440)
        detail_panel.setStyleSheet(
            "CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}"
        )
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(14, 13, 14, 14)
        detail_layout.setSpacing(10)
        detail_layout.addLayout(detail_row)

        detail_tabs = QTabWidget()
        detail_tabs.setDocumentMode(True)
        detail_tabs.setStyleSheet(
            "QTabWidget::pane{border:none;background:transparent;}"
            "QTabBar::tab{padding:6px 9px;color:#667085;font-weight:700;}"
            "QTabBar::tab:selected{color:#0f6662;border-bottom:2px solid #14908a;}"
        )

        evidence_page = QWidget()
        evidence_page_layout = QVBoxLayout(evidence_page)
        evidence_page_layout.setContentsMargins(0, 6, 0, 0)
        self.result_evidence_detail = QLabel("选择结果行查看当前样品与论文逐项匹配证据。")
        self.result_evidence_detail.setWordWrap(True)
        self.result_evidence_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_evidence_detail.setMinimumHeight(96)
        self.result_evidence_detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.result_evidence_detail.setStyleSheet(
            "QLabel{background:#f8fafc;color:#344054;border:1px solid #e4e7ec;"
            "border-radius:6px;padding:9px;}"
        )
        evidence_page_layout.addWidget(self.result_evidence_detail, 1)
        detail_tabs.addTab(evidence_page, "证据")

        spectrum_page = QWidget()
        spectrum_page_layout = QVBoxLayout(spectrum_page)
        spectrum_page_layout.setContentsMargins(0, 6, 0, 0)
        self.result_spectrum_detail = QLabel("选择结果行后显示前体m/z、当前MS2碎片、论文碎片和匹配碎片。")
        self.result_spectrum_detail.setWordWrap(True)
        self.result_spectrum_detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.result_spectrum_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_spectrum_detail.setStyleSheet(
            "QLabel{background:#f8fafc;color:#344054;border:1px solid #e4e7ec;border-radius:6px;padding:9px;}"
        )
        spectrum_page_layout.addWidget(self.result_spectrum_detail, 1)
        detail_tabs.addTab(spectrum_page, "MS1/MS2")

        provenance_page = QWidget()
        provenance_page_layout = QVBoxLayout(provenance_page)
        provenance_page_layout.setContentsMargins(0, 6, 0, 0)
        self.result_provenance_detail = QLabel("选择结果行后显示DOI、原始表格/页码、证据用途和分发范围。")
        self.result_provenance_detail.setWordWrap(True)
        self.result_provenance_detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.result_provenance_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_provenance_detail.setStyleSheet(
            "QLabel{background:#f8fafc;color:#344054;border:1px solid #e4e7ec;border-radius:6px;padding:9px;}"
        )
        provenance_page_layout.addWidget(self.result_provenance_detail, 1)
        detail_tabs.addTab(provenance_page, "来源")
        detail_layout.addWidget(detail_tabs, 1)
        decision_row = QHBoxLayout()
        self.result_manual_decision_label = CaptionLabel("人工决策：未处理")
        self.result_manual_decision_label.setStyleSheet("color:#667085;font-weight:700;")
        decision_row.addWidget(self.result_manual_decision_label, 1)
        exclude_button = PushButton(FIF.DELETE, "排除")
        self.result_exclude_button = exclude_button
        exclude_button.setEnabled(False)
        exclude_button.clicked.connect(lambda: self._set_selected_result_decision("excluded"))
        accept_button = PrimaryPushButton(FIF.ACCEPT, "接受候选")
        self.result_accept_button = accept_button
        accept_button.setEnabled(False)
        accept_button.clicked.connect(lambda: self._set_selected_result_decision("accepted"))
        decision_row.addWidget(exclude_button)
        decision_row.addWidget(accept_button)
        detail_layout.addLayout(decision_row)
        review_splitter.addWidget(detail_panel)
        review_splitter.setStretchFactor(0, 3)
        review_splitter.setStretchFactor(1, 1)
        review_splitter.setSizes([900, 360])
        layout.addWidget(review_splitter, 1)

        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")
        scroll.setWidget(page)
        return scroll

    def _final_results_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        command_bar = QWidget()
        command_bar.setObjectName("resultCommandBar")
        command_bar.setMinimumHeight(76)
        command_bar.setStyleSheet(
            "QWidget#resultCommandBar{background:#ffffff;border-bottom:1px solid #d8e0e4;}"
        )
        command_row = QHBoxLayout(command_bar)
        command_row.setContentsMargins(24, 16, 24, 12)
        command_row.setSpacing(8)
        title_copy = QVBoxLayout()
        title_copy.setSpacing(0)
        title = QLabel("结果复核")
        page_title(title)
        title_copy.addWidget(title)
        self.result_run_label = QLabel("请从项目总览中打开一项任务。")
        self.result_run_label.setMaximumWidth(230)
        self.result_run_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_run_label.setWordWrap(True)
        self.result_run_label.setStyleSheet("color:#65757c;font-size:10px;")
        title_copy.addWidget(self.result_run_label)
        command_row.addLayout(title_copy)
        self.result_status_label = QLabel("未选择任务")
        self.result_status_label.setStyleSheet(
            "QLabel{background:#f7f9fb;color:#65757c;border:1px solid #d8e0e4;"
            "border-radius:4px;padding:4px 8px;font-weight:700;}"
        )
        command_row.addWidget(self.result_status_label)
        self.result_metric_labels.clear()
        for key, label, color in (
            ("features", "色谱峰", "#344054"),
            ("same_peak", "同峰", "#175cd3"),
            ("literature", "论文", "#9a4b16"),
            ("main", "候选", "#067647"),
        ):
            metric = QLabel(f"{label}  -")
            metric.setStyleSheet(
                "QLabel{color:#52525b;background:#f7f7f8;border:1px solid #e4e4e7;"
                "border-radius:6px;padding:4px 7px;font-size:12px;font-weight:500;}"
            )
            self.result_metric_labels[key] = metric
            command_row.addWidget(metric)
            metric.setVisible(key in {"same_peak", "main"})
        command_row.addStretch(1)
        self.review_export_button = PrimaryPushButton(FIF.SAVE, "导出文献核对包")
        self.review_export_button.setEnabled(False)
        self.review_export_button.clicked.connect(self._export_literature_review)
        command_row.addWidget(self.review_export_button)
        self.result_more_button = QToolButton()
        self.result_more_button.setText("更多操作")
        self.result_more_button.setFixedHeight(CONTROL_HEIGHT)
        self.result_more_button.setMinimumWidth(104)
        self.result_more_button.setStyleSheet(
            "QToolButton{background:#ffffff;color:#344054;border:1px solid #e4e4e7;"
            "border-radius:7px;padding:0 12px;}QToolButton:hover{background:#f7f7f8;}"
        )
        self.result_more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.result_more_menu = QMenu(self.result_more_button)
        self.result_more_button.setMenu(self.result_more_menu)
        command_row.addWidget(self.result_more_button)
        layout.addWidget(command_bar)

        # Detailed run messages belong to the audit tab, not a second command bar.
        self.final_output_box = QLabel("未选择运行。")
        self.final_output_box.setWordWrap(True)
        self.final_output_box.setStyleSheet(
            "QLabel{background:#ecfdf3;color:#065f46;border:1px solid #b7e4cb;"
            "border-radius:4px;padding:4px 8px;font-size:10px;font-weight:700;}"
        )
        self.result_blocker_box = QLabel("证据限制会显示在这里。")
        self.result_blocker_box.setWordWrap(True)
        self.result_blocker_box.setStyleSheet(
            "QLabel{background:#fff7ed;color:#9a3412;border:1px solid #fed7aa;"
            "border-radius:4px;padding:4px 8px;font-size:10px;font-weight:700;}"
        )
        scope_row = QHBoxLayout()
        scope_row.setContentsMargins(24, 6, 24, 6)
        self.result_scope_label = CaptionLabel("筛查候选，不是结构确证。选中一行查看谱图和来源。")
        self.result_scope_label.setStyleSheet("color:#65757c;")
        scope_row.addWidget(self.result_scope_label)
        scope_row.addStretch(1)
        self.result_preview_count_label = CaptionLabel("尚无候选")
        scope_row.addWidget(self.result_preview_count_label)
        layout.addLayout(scope_row)

        def more_operation(button: QWidget) -> None:
            action = QWidgetAction(self.result_more_menu)
            action.setDefaultWidget(button)
            self.result_more_menu.addAction(action)
            if isinstance(button, PushButton):
                button.clicked.connect(self.result_more_menu.close)

        back_to_review = PushButton(FIF.LEFT_ARROW, "返回运行监控")
        back_to_review.clicked.connect(lambda: self._navigate_to(self.overview_tab_index))
        more_operation(back_to_review)

        self.result_all_features_button=PushButton(FIF.DOCUMENT,'全部检出峰与未匹配原因')
        self.result_all_features_button.setEnabled(False)
        self.result_all_features_button.clicked.connect(lambda _checked=False:self._open_current_artifact('all_detected_features'))
        more_operation(self.result_all_features_button)

        self.result_rematch_button = PushButton(FIF.SYNC, '用当前库重新匹配')
        self.result_rematch_button.setEnabled(False)
        self.result_rematch_button.clicked.connect(self._start_library_rematch)
        more_operation(self.result_rematch_button)
        self.result_rematch_comparison_button = PushButton(FIF.DOCUMENT, '查看新旧匹配数量对照')
        self.result_rematch_comparison_button.setEnabled(False)
        self.result_rematch_comparison_button.clicked.connect(self._open_rematch_comparison)
        more_operation(self.result_rematch_comparison_button)

        workbench = QSplitter(Qt.Orientation.Horizontal)
        workbench.setChildrenCollapsible(False)
        workbench.setHandleWidth(4)
        workbench.setStyleSheet("QSplitter::handle{background:#d8e0e4;}")

        self.result_search_input = LineEdit()
        self.result_search_input.setPlaceholderText("搜索名称、m/z、RT、DOI")
        self.result_search_input.setClearButtonEnabled(True)
        self.result_search_input.textChanged.connect(self._schedule_result_search)
        # A second list duplicated every table row and consumed review space.
        self.result_feature_list = None

        center_panel = QWidget()
        center_layout = QVBoxLayout(center_panel)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_splitter = QSplitter(Qt.Orientation.Vertical)
        center_splitter.setChildrenCollapsible(False)
        center_splitter.setHandleWidth(4)
        center_splitter.setStyleSheet("QSplitter::handle{background:#d8e0e4;}")
        plot_deck = QWidget()
        plot_layout = QVBoxLayout(plot_deck)
        plot_layout.setContentsMargins(7, 7, 7, 5)
        plot_layout.setSpacing(4)
        self.result_plot_tabs = QTabWidget()
        self.result_plot_tabs.setDocumentMode(True)
        self.result_plot_tabs.setStyleSheet(
            "QTabWidget::pane{border:1px solid #d8e0e4;background:#ffffff;}"
            "QTabBar::tab{min-width:120px;padding:7px 14px;color:#65757c;font-weight:700;}"
            "QTabBar::tab:selected{color:#075e57;background:#ffffff;border-bottom:2px solid #087f75;}"
        )

        def add_plot_page(title_text: str, note_text: str, mode: str) -> ScientificEvidencePlot:
            plot_page = QWidget()
            page_layout = QVBoxLayout(plot_page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(0)
            plot = ScientificEvidencePlot(mode)
            plot.setMinimumHeight(150)
            page_layout.addWidget(plot, 1)
            note = QLabel(note_text)
            note.setWordWrap(True)
            note.setStyleSheet(
                "QLabel{background:#f7f9fb;color:#65757c;border-top:1px solid #e4e9ec;"
                "padding:6px 10px;font-size:10px;}"
            )
            # Explanations stay available without occupying every plot's footer.
            note.hide()
            plot.setToolTip(note_text)
            self.result_plot_tabs.addTab(plot_page, title_text)
            return plot

        self.result_eic_plot = add_plot_page(
            "1  EIC 与边界",
            "检查峰顶RT、起止边界和真实EIC；没有保存强度数组时只显示边界，不绘制伪色谱。",
            ScientificEvidencePlot.EIC,
        )
        self.result_ms1_plot = add_plot_page(
            "2  MS1 误差",
            "理论误差使用化学式单同位素质量和加合物计算；论文前体差单独显示，二者不混用。",
            ScientificEvidencePlot.MS1,
        )
        self.result_ms2_plot = add_plot_page(
            "3  MS2 镜像",
            "上方为样品碎片，下方为论文碎片；共享数量和覆盖率只支持候选，不等于标准品确认。",
            ScientificEvidencePlot.MS2,
        )
        for index, explanation in enumerate(("色谱峰、保留时间与真实峰边界", "MS1 前体与质量误差", "样品与参考的 MS2 镜像证据")):
            self.result_plot_tabs.setTabToolTip(index, explanation)
        self.result_plot_tabs.setCurrentIndex(2)
        plot_layout.addWidget(self.result_plot_tabs, 1)

        table_panel = QWidget()
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(24, 6, 24, 8)
        table_layout.setSpacing(4)
        table_toolbar = QHBoxLayout()
        table_toolbar.addWidget(self.result_search_input, 1)
        self.result_filter_combo = ComboBox()
        self.result_filter_combo.addItems(
            [
                "论文 MS1+MS2 强匹配",
                "论文 MS2 部分匹配",
                "论文自定义阈值粗筛",
                "实验谱库匹配",
                "算法候选",
                "未知峰",
                "全部审计",
            ]
        )
        self.result_filter_combo.setMinimumWidth(178)
        self.result_filter_combo.currentTextChanged.connect(self._refresh_result_filter)
        table_toolbar.addWidget(self.result_filter_combo)
        self.result_evidence_filter_combo=ComboBox()
        self.result_evidence_filter_combo.addItems(['课题组 MS1+MS2 统一筛查','文献碎片筛查','实验谱库匹配',
            '多碎片支持','单碎片支持','仅质量复核合格','质量待核／未评估','旧版未计算质量',
            '花色苷名称线索（待核）','其他类别／类别待核'])
        self.result_evidence_filter_combo.currentTextChanged.connect(self._refresh_result_filter)
        self.result_evidence_filter_combo.hide()
        table_toolbar.addWidget(self.result_evidence_filter_combo)
        open_output = PushButton(FIF.FOLDER, "输出目录")
        self.result_output_button = open_output
        open_output.setEnabled(False)
        open_output.clicked.connect(lambda _checked=False: self._open_current_artifact("final_output_dir"))
        more_operation(open_output)
        self.result_cleanup_button = PushButton(FIF.DELETE, "清理任务缓存")
        self.result_cleanup_button.setEnabled(False)
        self.result_cleanup_button.clicked.connect(lambda: self._start_cache_cleanup(self.selected_run_id or ""))
        export_result = PushButton(FIF.DOCUMENT, "完整证据表")
        self.result_master_button = export_result
        export_result.setEnabled(False)
        export_result.clicked.connect(
            lambda _checked=False: self._open_current_artifact("final_output_master_evidence_csv")
        )
        more_operation(export_result)
        table_layout.addLayout(table_toolbar)
        pagination = QHBoxLayout()
        self.result_previous_page = PushButton("上一页")
        self.result_next_page = PushButton("下一页")
        self.result_page_label = CaptionLabel("第 1 / 1 页 · 每页200条")
        self.result_previous_page.clicked.connect(lambda: self._change_result_page(-1))
        self.result_next_page.clicked.connect(lambda: self._change_result_page(1))
        pagination.addStretch(1)
        pagination.addWidget(self.result_previous_page)
        pagination.addWidget(self.result_page_label)
        pagination.addWidget(self.result_next_page)
        table_layout.addLayout(pagination)
        self.quick_online_start_button = PushButton('联网补充文献')
        self.quick_online_start_button.clicked.connect(self._start_quick_online_literature)
        self.quick_online_open_button = PushButton('查看联网文献')
        self.quick_online_open_button.clicked.connect(self._open_quick_online_literature)
        self.quick_online_status_label = CaptionLabel('联网文献仅提供待核对线索，不参与MS匹配。')
        self.quick_online_status_label.setWordWrap(True)
        self.result_more_menu.addSeparator()
        more_operation(self.quick_online_start_button)
        more_operation(self.quick_online_open_button)
        self._update_quick_online_status()
        self.result_cleanup_status_label = CaptionLabel("清理仅适用于已完成任务；保留源文件、最终结果和人工判定。")
        self.result_cleanup_status_label.setWordWrap(True)
        self.result_more_menu.addSeparator()
        more_operation(self.result_cleanup_button)
        self.final_preview_table = QTableWidget(0, 6)
        self.final_preview_table.setMinimumHeight(180)
        self.final_preview_table.setHorizontalHeaderLabels(
            ["候选物质", "RT", "MS1", "MS2 匹配", "证据结论", "论文 DOI"]
        )
        self._prepare_table(self.final_preview_table)
        self.final_preview_table.setWordWrap(False)
        self.final_preview_table.setStyleSheet(
            "QTableWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;outline:none;"
            "alternate-background-color:#f7f9fb;selection-background-color:#dff1ee;"
            "selection-color:#17262c;}"
            "QTableWidget::item{padding:4px 7px;border:none;outline:none;}"
            "QTableWidget::item:selected,QTableWidget::item:selected:active,"
            "QTableWidget::item:selected:!active,QTableView::item:selected{"
            "background:#dff1ee;color:#17262c;border:0px solid transparent;outline:0;}"
            "QHeaderView::section{background:#f7f9fb;color:#65757c;font-weight:700;border:none;"
            "border-bottom:1px solid #d8e0e4;padding:6px;}"
        )
        self.final_preview_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.final_preview_table.itemSelectionChanged.connect(self._render_selected_result_evidence)
        self.final_preview_table.cellClicked.connect(self._handle_result_table_click)
        self.final_preview_table.verticalHeader().setDefaultSectionSize(48)
        header = self.final_preview_table.horizontalHeader()
        # Keep evidence columns readable at the minimum window size; use the
        # horizontal scrollbar rather than squeezing six columns into a sliver.
        header.setMinimumSectionSize(60)
        header.setStretchLastSection(True)
        for column, width in enumerate((260, 85, 160, 180, 180, 210)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.final_preview_table.setColumnWidth(column, width)
        table_layout.addWidget(self.final_preview_table, 1)
        center_splitter.addWidget(table_panel)
        center_layout.addWidget(center_splitter)
        workbench.addWidget(center_panel)

        self.result_review_splitter = center_splitter
        evidence_splitter = QSplitter(Qt.Orientation.Horizontal)
        evidence_splitter.setChildrenCollapsible(False)
        evidence_splitter.setHandleWidth(4)
        evidence_splitter.addWidget(plot_deck)

        detail_panel = QWidget()
        detail_panel.setObjectName("resultInspector")
        detail_panel.setMinimumWidth(300)
        detail_panel.setStyleSheet(
            "QWidget#resultInspector{background:#ffffff;border-left:1px solid #d8e0e4;}"
        )
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(0)
        detail_row = QHBoxLayout()
        detail_row.setContentsMargins(12, 9, 10, 8)
        detail_row.addWidget(StrongBodyLabel("候选详情"))
        detail_row.addStretch(1)
        self.result_audit_button = PushButton("复核事项")
        self.result_audit_button.setEnabled(False)
        self.result_audit_button.clicked.connect(lambda: self.result_detail_tabs.setCurrentIndex(2))
        detail_row.addWidget(self.result_audit_button)
        self.result_evidence_doi_button = PushButton(FIF.LINK, "打开 DOI")
        self.result_evidence_doi_button.setEnabled(False)
        self.result_evidence_doi_button.clicked.connect(self._open_selected_result_doi)
        detail_row.addWidget(self.result_evidence_doi_button)
        detail_layout.addLayout(detail_row)
        self.result_candidate_header = QLabel("选择候选后显示名称、分子式和前体信息")
        self.result_candidate_header.setWordWrap(True)
        self.result_candidate_header.setTextFormat(Qt.TextFormat.PlainText)
        self.result_candidate_header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.result_candidate_header.setStyleSheet(
            "QLabel{background:#f7f9fb;color:#17262c;border-top:1px solid #d8e0e4;"
            "border-bottom:1px solid #d8e0e4;padding:10px 12px;font-size:12px;font-weight:700;}"
        )
        detail_layout.addWidget(self.result_candidate_header)
        self.result_peak_candidate_combo=ComboBox()
        self.result_peak_candidate_combo.setMinimumWidth(0)
        self.result_peak_candidate_combo.setToolTip('选择这个峰的一条具体候选证据，再查看比对或记录判断。')
        self.result_peak_candidate_combo.currentIndexChanged.connect(self._select_peak_candidate)
        self.result_peak_candidate_combo.hide()
        detail_layout.addWidget(self.result_peak_candidate_combo)
        self.result_detail_tabs = QTabWidget()
        self.result_detail_tabs.setDocumentMode(True)
        self.result_evidence_detail = QLabel("选择结果行查看当前样品与论文逐项匹配证据。")
        self.result_spectrum_detail = QLabel("选择结果行后显示前体m/z、当前MS2碎片、论文碎片和匹配碎片。")
        self.result_provenance_detail = QLabel("选择结果行后显示DOI、原始表格/页码、证据用途和分发范围。")

        def detail_tab(title_text: str, labels: tuple[QLabel, ...]) -> None:
            scroll = ScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            body = QWidget()
            body_layout = QVBoxLayout(body)
            body_layout.setContentsMargins(14, 12, 14, 12)
            body_layout.setSpacing(12)
            for label in labels:
                label.setWordWrap(True)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                body_layout.addWidget(label)
            body_layout.addStretch(1)
            scroll.setWidget(body)
            self.result_detail_tabs.addTab(scroll, title_text)

        detail_tab("文献来源", (self.result_provenance_detail,))
        detail_tab("匹配明细", (self.result_spectrum_detail,))
        detail_tab("审计与限制", (self.result_evidence_detail, self.final_output_box,
                                   self.result_blocker_box, self.quick_online_status_label,
                                   self.result_cleanup_status_label))
        detail_layout.addWidget(self.result_detail_tabs, 1)
        self.result_detail_tabs.setCurrentIndex(1)
        decision_box = QWidget()
        decision_box.setStyleSheet("background:#f7f9fb;border-top:1px solid #d8e0e4;")
        decision_layout = QVBoxLayout(decision_box)
        decision_layout.setContentsMargins(10, 6, 10, 9)
        decision_layout.setSpacing(5)
        self.result_manual_decision_label = CaptionLabel("人工决策：未处理")
        self.result_manual_decision_label.setStyleSheet("color:#65757c;font-weight:700;")
        decision_layout.addWidget(self.result_manual_decision_label)
        decision_row = QHBoxLayout()
        decision_row.setSpacing(6)
        exclude_button = PushButton(FIF.DELETE, "排除")
        self.result_exclude_button = exclude_button
        exclude_button.setEnabled(False)
        exclude_button.clicked.connect(lambda: self._set_selected_result_decision("excluded"))
        accept_button = PrimaryPushButton(FIF.ACCEPT, "接受候选")
        self.result_accept_button = accept_button
        accept_button.setEnabled(False)
        accept_button.clicked.connect(lambda: self._set_selected_result_decision("accepted"))
        decision_row.addWidget(exclude_button, 1)
        decision_row.addWidget(accept_button, 1)
        decision_layout.addLayout(decision_row)
        detail_layout.addWidget(decision_box)
        evidence_splitter.addWidget(detail_panel)
        evidence_splitter.setStretchFactor(0, 3)
        evidence_splitter.setStretchFactor(1, 2)
        evidence_splitter.setSizes([750, 450])
        center_splitter.addWidget(evidence_splitter)
        center_splitter.setStretchFactor(0, 3)
        center_splitter.setStretchFactor(1, 2)
        center_splitter.setSizes([430, 340])
        layout.addWidget(workbench, 1)
        return page

    def _select_result_from_feature_list(self, row_index: int) -> None:
        table = self.final_preview_table
        if self._syncing_result_selection or table is None or row_index < 0:
            return
        if self.result_feature_list is not None:
            item=self.result_feature_list.item(row_index)
            mapped=item.data(Qt.ItemDataRole.UserRole+1) if item is not None else None
            if mapped is not None:row_index=int(mapped)
        if row_index >= table.rowCount():
            return
        self._syncing_result_selection = True
        try:
            table.selectRow(row_index)
        finally:
            self._syncing_result_selection = False
        self._render_selected_result_evidence()

    def _add_quick_actions(self, layout: QVBoxLayout) -> None:
        action_row = QHBoxLayout()
        start = PrimaryPushButton(FIF.PLAY, "开始分析")
        start.setStyleSheet(
            "PrimaryPushButton{background:#0f766e;color:#ffffff;border:none;border-radius:8px;"
            "font-weight:800;padding:8px 14px;}"
            "PrimaryPushButton:hover{background:#0b625d;}"
        )
        start.clicked.connect(self._start_run)
        demo = PushButton("演示自检")
        demo.setStyleSheet(
            "PushButton{background:#fff8f2;color:#9a4b16;border:1px solid #ffd7bd;"
            "border-radius:8px;font-weight:800;}"
        )
        demo.clicked.connect(self._start_demo)
        action_row.addWidget(start, 1)
        action_row.addWidget(demo, 1)
        layout.addLayout(action_row)

    def _prepare_table(self, table: QTableWidget) -> None:
        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setWordWrap(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setStyleSheet(
            "QTableWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;outline:none;"
            "alternate-background-color:#f7f9fb;selection-background-color:#dff1ee;selection-color:#17262c;}"
            "QTableWidget::item{padding:6px;border:none;outline:none;}"
            "QTableWidget::item:selected,QTableWidget::item:selected:active,"
            "QTableWidget::item:selected:!active,QTableView::item:selected{"
            "background:#dff1ee;color:#17262c;border:0px solid transparent;outline:0;}"
            "QHeaderView::section{background:#f7f9fb;color:#65757c;font-weight:700;border:none;"
            "border-bottom:1px solid #d8e0e4;padding:8px;}"
        )

    def _toggle_collapsible(
        self,
        panel: QWidget,
        button: PushButton,
        collapsed_text: str,
        expanded_text: str,
    ) -> None:
        visible = not panel.isVisible()
        panel.setVisible(visible)
        button.setText(expanded_text if visible else collapsed_text)

    def _field_label(self, layout: QVBoxLayout, text: str) -> None:
        label = CaptionLabel(text)
        label.setProperty("visualRole", "fieldLabel")
        label.setWordWrap(True)
        label.setStyleSheet("color:#52525b;font-size:12px;font-weight:600;")
        layout.addWidget(label)

    def _line(self, layout: QVBoxLayout, label: str, key: str, value: str = "") -> None:
        self._field_label(layout, label)
        edit = LineEdit()
        edit.setFixedHeight(34)
        edit.setStyleSheet("LineEdit{background:#ffffff;border:1px solid #dfd8cd;border-radius:8px;padding-left:8px;}")
        edit.setText(value)
        self.inputs[key] = edit
        layout.addWidget(edit)

    def _combo(self, layout: QVBoxLayout, label: str, key: str, values: list[str], value: str) -> None:
        self._field_label(layout, label)
        combo = ComboBox()
        combo.setFixedHeight(34)
        combo.setStyleSheet("ComboBox{background:#ffffff;border:1px solid #dfd8cd;border-radius:8px;}")
        combo.addItems(values)
        combo.setCurrentText(value)
        self.inputs[key] = combo
        layout.addWidget(combo)

    def _dad_options(self, layout: QVBoxLayout) -> None:
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.setContentsMargins(0, 6, 0, 6)
        box.setSpacing(8)

        self._path(
            box,
            "DAD/PDA 色谱 CSV（PeakView/Analyst 导出）",
            "dad_chromatogram",
            _env_default("PLANTMS_DEFAULT_DAD_CHROMATOGRAM", ""),
        )
        source_actions = QHBoxLayout()
        self.dad_probe_button = PushButton(FIF.SEARCH, "测试 DAD/PDA 数据")
        self.dad_probe_button.setToolTip("通过 32 位 PlantMS-DAD-Bridge 读取当前 WIFF 的真实 DAD/PDA 通道")
        self.dad_probe_button.clicked.connect(self._start_dad_probe)
        source_actions.addWidget(self.dad_probe_button)
        open_peakview = PushButton(FIF.LINK, "打开 PeakView / Analyst")
        open_peakview.setToolTip("在厂商软件中打开当前样品并导出指定波长的 RT-吸光度色谱。")
        open_peakview.clicked.connect(lambda: self._open_tool("peakview"))
        source_actions.addWidget(open_peakview)
        source_actions.addStretch(1)
        box.addLayout(source_actions)
        open_peakview.setVisible(False)

        self.dad_route_status_label = CaptionLabel("未参与分析：尚未提供 DAD/PDA 色谱 CSV。")
        self.dad_route_status_label.setWordWrap(True)
        self.dad_route_status_label.setStyleSheet("color:#b42318;font-weight:700;")
        box.addWidget(self.dad_route_status_label)
        self.dad_route_status_label.setText("后台模式：运行时直接从 WIFF 提取选定波长，不启动 PeakView。")
        self.dad_route_status_label.setStyleSheet("color:#047857;font-weight:700;")
        note = CaptionLabel("选定波长会直接限制DAD/PDA找峰；找到DAD峰后，再按RT连接全部共洗脱MS1，并按m/z+RT连接MS2。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#667085;")
        box.addWidget(note)
        backend_note = CaptionLabel(
            "后台通过 32 位 Analyst COM 读取 XWC；CSV 只用于没有 COM 环境时的手工兼容输入。"
        )
        backend_note.setWordWrap(True)
        backend_note.setStyleSheet("color:#667085;")
        box.addWidget(backend_note)
        self.dad_wavelength_table = WavelengthSelector()
        box.addWidget(self.dad_wavelength_table)
        panel.setVisible(False)

        toggle = PushButton("DAD / PDA 波长找峰")
        toggle.setFixedHeight(40)
        toggle.setText("DAD / PDA 后台波长找峰")
        toggle.setStyleSheet(
            "PushButton{background:#ffffff;color:#344054;border:1px solid #dfe5ec;border-radius:8px;"
            "font-weight:800;padding:8px;}"
        )
        toggle.setCheckable(True)
        toggle.toggled.connect(panel.setVisible)
        self._analysis_folds.append((toggle,panel))
        layout.addWidget(toggle)
        layout.addWidget(panel)

    def _start_dad_probe(self) -> None:
        if self._dad_probe_future is not None and not self._dad_probe_future.done():
            self._toast("DAD 测试进行中", "正在读取真实厂商通道，请等待当前测试完成。")
            return
        raw_widget = self.inputs.get("raw_file")
        raw_text = raw_widget.text().strip() if isinstance(raw_widget, LineEdit) else ""
        raw_wiff = Path(raw_text)
        wavelengths = self._selected_wavelengths()
        if not raw_wiff.is_file() or raw_wiff.suffix.lower() != ".wiff":
            self._toast("无法测试 DAD", "请先选择存在的 WIFF 原始文件。", error=True)
            return
        if not wavelengths:
            self._toast("无法测试 DAD", "请至少选择一个波长。", error=True)
            return
        self._apply_settings_from_inputs(save=True)
        if self.dad_probe_button is not None:
            self.dad_probe_button.setEnabled(False)
            self.dad_probe_button.setText("正在测试...")
        if self.dad_route_status_label is not None:
            self.dad_route_status_label.setText("正在通过 32 位 PlantMS-DAD-Bridge 读取真实 DAD/PDA 通道...")
            self.dad_route_status_label.setStyleSheet("color:#b54708;font-weight:700;")
        self._dad_probe_future = self._dad_probe_executor.submit(
            self._run_dad_probe,
            raw_wiff,
            wavelengths,
        )

    def _run_dad_probe(self, raw_wiff: Path, wavelengths: list[str]) -> dict[str, Any]:
        return self.desktop_tool_service.probe_dad(raw_wiff, wavelengths)

    def _poll_dad_probe(self) -> None:
        future = self._dad_probe_future
        if future is None or not future.done():
            return
        self._dad_probe_future = None
        if self.dad_probe_button is not None:
            self.dad_probe_button.setEnabled(True)
            self.dad_probe_button.setText("测试 DAD/PDA 数据")
        try:
            manifest = future.result()
        except Exception as exc:
            if self.dad_route_status_label is not None:
                self.dad_route_status_label.setText(f"DAD 测试失败：{exc}")
                self.dad_route_status_label.setStyleSheet("color:#b42318;font-weight:700;")
            self._toast("DAD 测试失败", str(exc), error=True)
            return
        status = str(manifest.get("status") or "")
        metadata = manifest.get("detector_metadata") or {}
        dad_csv = Path(str(manifest.get("dad_chromatogram_csv") or ""))
        if status == "complete_vendor_com_dad_export" and dad_csv.is_file():
            dad_widget = self.inputs.get("dad_chromatogram")
            if isinstance(dad_widget, LineEdit):
                dad_widget.setText(str(dad_csv))
            message = (
                f"DAD 可用：{metadata.get('wavelength_start_nm', '?')}-"
                f"{metadata.get('wavelength_end_nm', '?')} nm，"
                f"{metadata.get('dad_scan_count', '?')} 次扫描；测试色谱已自动带入。"
            )
            if self.dad_route_status_label is not None:
                self.dad_route_status_label.setText(message)
                self.dad_route_status_label.setStyleSheet("color:#047857;font-weight:700;")
            self._toast("DAD 测试通过", message)
            return
        reason = str(
            manifest.get("bridge_block_reason")
            or manifest.get("block_reason")
            or manifest.get("error")
            or status
        )
        if self.dad_route_status_label is not None:
            self.dad_route_status_label.setText(f"DAD 不可用：{reason}")
            self.dad_route_status_label.setStyleSheet("color:#b42318;font-weight:700;")
        self._toast("DAD 测试未通过", reason, error=True)

    def _build_wavelength_table(self) -> QTableWidget:
        table = QTableWidget(len(WAVELENGTH_ROWS), 4)
        table.setHorizontalHeaderLabels(["选", "波长", "主要寻找", "说明"])
        table.setFixedHeight(240)
        table.setColumnWidth(0, 40)
        table.setColumnWidth(1, 68)
        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setStyleSheet(
            "QTableWidget{background:#ffffff;border:1px solid #d8e0e4;border-radius:4px;outline:none;"
            "alternate-background-color:#f7f9fb;selection-background-color:#dff1ee;selection-color:#17262c;}"
            "QTableWidget::item{padding:6px;border:none;outline:none;}"
            "QTableWidget::item:selected,QTableWidget::item:selected:active,"
            "QTableWidget::item:selected:!active,QTableView::item:selected{"
            "background:#dff1ee;color:#17262c;border:0px solid transparent;outline:0;}"
            "QHeaderView::section{background:#f7f9fb;color:#65757c;font-weight:700;border:none;"
            "border-bottom:1px solid #d8e0e4;padding:8px;}"
        )
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for row_index, (wavelength, purpose, note) in enumerate(WAVELENGTH_ROWS):
            checked = wavelength in {"280", "520"}
            check_item = QTableWidgetItem("✓" if checked else "")
            check_item.setFlags(check_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            check_item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            check_item.setData(Qt.ItemDataRole.UserRole, wavelength)
            check_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row_index, 0, check_item)
            for column, value in enumerate([f"{wavelength} nm", purpose, note], 1):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row_index, column, item)
        table.itemChanged.connect(self._sync_wavelength_check_text)
        return table

    def _sync_wavelength_check_text(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            item.setText("✓" if item.checkState() == Qt.CheckState.Checked else "")

    def _path(self, layout: QVBoxLayout, label: str, key: str, value: str = "") -> None:
        self._field_label(layout, label)
        row = QHBoxLayout()
        edit = LineEdit()
        edit.setFixedHeight(34)
        edit.setStyleSheet("LineEdit{background:#ffffff;border:1px solid #dfd8cd;border-radius:8px;padding-left:8px;}")
        edit.setText(value)
        choose = PushButton("选择")
        choose.setFixedSize(72, 36)
        choose.clicked.connect(lambda: self._choose_file(key))
        self.inputs[key] = edit
        row.addWidget(edit, 1)
        row.addWidget(choose)
        layout.addLayout(row)

    def _path_with_value(self, layout: QVBoxLayout, label: str, key: str, value: str) -> None:
        self._path(layout, label, key)
        widget = self.inputs.get(key)
        if isinstance(widget, LineEdit):
            widget.setText(value)

    def _directory(self, layout: QVBoxLayout, label: str, key: str, value: str) -> None:
        self._field_label(layout, label)
        row = QHBoxLayout()
        edit = LineEdit()
        edit.setFixedHeight(34)
        edit.setText(value)
        edit.setStyleSheet("LineEdit{background:#ffffff;border:1px solid #dfd8cd;border-radius:8px;padding-left:8px;}")
        choose = PushButton("选择")
        choose.setFixedSize(72, 36)
        choose.clicked.connect(lambda: self._choose_directory(key))
        self.inputs[key] = edit
        row.addWidget(edit, 1)
        row.addWidget(choose)
        layout.addLayout(row)

    def _choose_file(self, key: str) -> None:
        filters = {"raw_file": "SCIEX 原始文件 (*.wiff)", "raw_scan_file": "SCIEX 配套文件 (*.wiff.scan)",
                   "mzml": "mzML 数据 (*.mzML *.mzml)", "mgf": "MGF 谱图 (*.mgf)",
                   "mdmsp": "参考谱文件 (*.msp *.mdmsp)", "ms_feature_table": "特征表 (*.csv *.tsv)",
                   "feature_ms2_link_audit": "关联审计 (*.csv)", "manual_targets": "目标表 (*.csv *.tsv)",
                   "dad_chromatogram": "色谱表 (*.csv *.tsv)"}
        path, _ = QFileDialog.getOpenFileName(self, "选择文件", "", filters.get(key, "所有文件 (*)"))
        if path and key in self.inputs and isinstance(self.inputs[key], LineEdit):
            self.inputs[key].setText(path)

    def _choose_directory(self, key: str) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择目录")
        if path and key in self.inputs and isinstance(self.inputs[key], LineEdit):
            self.inputs[key].setText(path)

    def _settings_updates_from_inputs(self) -> dict[str, str]:
        edition_widget = self.inputs.get("edition")
        edition_text = edition_widget.currentText().strip() if isinstance(edition_widget, ComboBox) else "通用版"
        edition = "sciex_enhanced" if edition_text == "SCIEX增强版" else "general"
        updates = {"edition": edition}
        for key in [
            "skill_dir",
            "tools_dir",
            "run_root",
            "knowledge_base_dir",
            "peakview_exe",
            "msconvert_exe",
            "mzmine_exe",
            "sirius_exe",
            "mzmine_batch_template",
            "pubchem_cache_db",
        ]:
            widget = self.inputs.get(key)
            if isinstance(widget, LineEdit):
                updates[key] = widget.text().strip()
        return updates

    def _apply_settings_from_inputs(self, save: bool, refresh_environment: bool = False) -> None:
        updated = self.config.with_updates(**self._settings_updates_from_inputs())
        changed = updated != self.config
        self.config = updated
        if save:
            self.config.save()
        if changed:
            self.agent = PlantMSAgent(self.config)
            self.kb = LiteratureKnowledgeBase(self.config.knowledge_base_dir)
        self.script_panel.config = self.config
        if self.ai_agent_page is not None:
            self.ai_agent_page.config = self.config
            self.ai_agent_page.agent.config = self.config
        self.literature_scanner_widget.apply_config(self.config)
        self._refresh_ai_route_table()
        if refresh_environment:
            self._refresh_environment()

    def _accept_ai_config(self, config: AppConfig) -> None:
        self.config = config
        if self._inventory_config_token is not None and self._inventory_config_token != self._storage_inventory_token():
            self._inventory_result = None
            self.storage_inventory_export.setEnabled(False)
            self.storage_inventory_table.setRowCount(0)
            self.storage_inventory_summary.setText("数据目录配置已变化，请重新扫描存储占用。")
            if self._inventory_service is not None:
                self._inventory_service.cancel()
        # AI-only changes must not replace an agent owning active local jobs.
        self.agent.config = config
        if hasattr(self, "script_panel"):
            self.script_panel.config = config
        if hasattr(self, "literature_scanner_widget"):
            self.literature_scanner_widget.apply_config(config)
        self._refresh_ai_route_table()
        self._refresh_history_table()

    def _refresh_ai_route_table(self) -> None:
        table = getattr(self, "ai_route_table", None)
        if table is None:
            return
        rows = [
            ("流程规划与运行诊断", "AI协作", "读取脱敏状态；执行方案须由你确认"),
            ("使用咨询与流程解释", "AI协作", "解释与建议，不代替实验或鉴定结论"),
            ("文献字段提取", "文献导入", "固定结构输出 → 本地校验 → 待审核区"),
        ]
        self.ai_route_summary.setText(f"统一模型：{self.config.ai_model}\nAPI 地址：{self.config.ai_base_url}\n保存后所有入口同步；连接和提取能力须点击“测试全部AI能力”验证。")
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                table.setItem(row, column, item)

    def _open_ai_model_settings(self) -> None:
        self._navigate_to(self.ai_agent_tab_index)
        if self.ai_agent_page is not None:
            self.ai_agent_page.settings_toggle.setChecked(True)

    def _select_ai_started_run(self, run_id: str) -> None:
        self._arm_auto_cache_cleanup(run_id)
        self.selected_run_id = run_id
        self._auto_final_tab_run_id = None
        self._last_render_signature = None
        self._last_run_state_mtime_ns = None
        self._review_preview_signature = None
        self._last_run_status = ""
        self._refresh_history_table()
        if self.right_tabs is not None:
            self.right_tabs.setCurrentIndex(self.overview_tab_index)

    def _save_settings(self) -> None:
        self._apply_settings_from_inputs(save=True)
        self._toast("配置已保存", f"配置文件：{self.config.config_path}")

    def _refresh_environment(self) -> None:
        if self.environment_box is None:
            return
        report = build_environment_report(self.config.with_updates(**self._settings_updates_from_inputs()))
        self._autofill_detected_tool_paths(report)
        failed = [check for check in report["checks"] if check["status"] == "fail"]
        warned = [check for check in report["checks"] if check["status"] == "warn"]
        lines = [
            f"模式：{report['edition_label']}",
            f"通用版：{'可运行' if report['portable_general_ready'] else '不可运行'}",
            f"SCIEX增强版：{'可运行' if report['sciex_enhanced_ready'] else '降级/不可用'}",
        ]
        if failed:
            lines.append("红色阻断：")
            lines.extend(f"- {item['label']}: {item['detail']}" for item in failed[:5])
        if warned:
            lines.append("黄色降级：")
            lines.extend(f"- {item['label']}: {item['detail']}" for item in warned[:5])
        if not failed and not warned:
            lines.append("所有检测项通过。")
        self.environment_box.setText("\n".join(lines))

    def _autofill_detected_tool_paths(self, report: dict[str, Any]) -> None:
        tool_to_input = {
            "peakview": "peakview_exe",
            "proteowizard": "msconvert_exe",
            "mzmine": "mzmine_exe",
            "sirius": "sirius_exe",
        }
        for tool_key, input_key in tool_to_input.items():
            widget = self.inputs.get(input_key)
            detected_path = str(report.get("tools", {}).get(tool_key, {}).get("path") or "")
            if isinstance(widget, LineEdit) and detected_path and not widget.text().strip():
                widget.setText(detected_path)

    def _payload(self) -> dict[str, str]:
        payload: dict[str, str] = {}
        for key, widget in self.inputs.items():
            payload[key] = widget.currentText().strip() if isinstance(widget, ComboBox) else widget.text().strip()
        payload["discovery_scope"] = MODE_ITEMS.get(payload.get("discovery_scope", ""), payload.get("discovery_scope", "parallel"))
        payload["run_mode"] = RUN_MODE_ITEMS.get(payload.get("run_mode", ""), payload.get("run_mode", "intake_only"))
        payload["literature_ms1_match_mode"] = LITERATURE_MS1_MODE_ITEMS.get(
            payload.get("literature_ms1_match_mode", ""),
            payload.get("literature_ms1_match_mode", "ppm"),
        )
        payload["literature_ms2_match_mode"] = LITERATURE_MS2_MODE_ITEMS.get(
            payload.get("literature_ms2_match_mode", ""),
            payload.get("literature_ms2_match_mode", "da"),
        )
        if payload.get("flower_state") == "请选择":
            payload["flower_state"] = ""
        if payload.get("polarity") == "请选择":
            payload["polarity"] = ""
        payload["edition"] = self._settings_updates_from_inputs()["edition"]
        wavelengths = self._selected_wavelengths()
        target_ids = self.target_class_selector.selected_target_ids() if self.target_class_selector else []
        payload["target_compound_classes"] = ",".join(target_ids)
        payload["dad_wavelengths"] = ",".join(wavelengths)
        payload["dad_targets"] = payload["target_compound_classes"]
        payload["review_checkpoints"] = ",".join(
            key for key, checkbox in self.review_checkpoint_checkboxes.items() if checkbox.isChecked()
        )
        payload["analysis_profile"] = "group_ms_match" if payload.get("analysis_profile") == "课题组 MS1+MS2 筛查（快速）" else "full_evidence"
        payload['quick_online_literature'] = 'true' if self.quick_online_checkbox.isChecked() and payload['analysis_profile'] == 'group_ms_match' and payload['run_mode'] == 'final_pipeline' else 'false'
        payload['metadata_ai_enabled'] = 'true' if self.metadata_ai_checkbox.isChecked() and payload['analysis_profile']=='full_evidence' and payload['run_mode']=='final_pipeline' else 'false'
        payload['allow_partial_conversion'] = 'true' if self.partial_conversion_checkbox.isChecked() and payload['analysis_profile'] == 'group_ms_match' and payload['run_mode'] == 'final_pipeline' else 'false'
        payload["ms_match_sources"] = ",".join(key for key, checkbox in self.ms_route_checkboxes.items() if checkbox.isChecked())
        payload['optical_source_mode']={'不使用':'none','从WIFF自动读取':'wiff_auto','使用同一针CSV':'csv'}.get(payload.get('optical_source_mode'),'none')
        if payload['analysis_profile']!='group_ms_match' or payload['run_mode']!='final_pipeline':payload['optical_source_mode']='none'
        if payload['optical_source_mode']=='none':payload['optical_time_offset_min']=''
        if payload["analysis_profile"] == "group_ms_match":
            payload.update({"discovery_scope": "ms_first", "review_checkpoints": "", "literature_ms1_match_mode": "ppm", "literature_ms2_match_mode": "da", "dad_chromatogram": "", "dad_pda": "", "target_compound_classes": "all", "dad_targets": "all", "dad_wavelengths": "", "manual_targets": "", "raw_feature_universe": "", "mdmsp": ""})
            payload['target_compound_classes']='anthocyanins' if payload.get('quick_target_class')=='花色苷候选复核' else 'all'
            payload['dad_chromatogram']=payload.get('quick_dad_chromatogram','') if payload['optical_source_mode']=='csv' else ''
            payload['dad_wavelengths']=payload.get('quick_dad_wavelengths','280,520') if payload['optical_source_mode']!='none' else ''
        elif payload["discovery_scope"] == "ms_first":
            payload.update({"dad_chromatogram": "", "dad_pda": "", "dad_wavelengths": ""})
        if payload["run_mode"] == "intake_only":
            payload.update({"discovery_scope": "ms_first", "target_compound_classes": "all", "review_checkpoints": "", "dad_wavelengths": "", "dad_chromatogram": "", "dad_pda": "", "literature_ms1_match_mode": "ppm", "literature_ms2_match_mode": "da", "literature_ms1_match_value": "10", "literature_ms2_match_value": "0.06"})
            for key in ("mzml", "mgf", "mdmsp", "ms_feature_table", "feature_ms2_link_audit", "manual_targets", "raw_feature_universe"):
                payload[key] = ""
        return payload

    def _validate_start_payload(self, payload: dict[str, str]) -> list[str]:
        return [issue.message for issue in validate_analysis_form(payload)]


    def _validate_start_payload_legacy(self, payload: dict[str, str]) -> list[str]:
        problems: list[str] = []
        raw_file = Path(payload.get("raw_file", ""))
        raw_scan_file = Path(payload.get("raw_scan_file", ""))
        analysis_dir = Path(payload.get("analysis_dir", ""))
        if not raw_file.is_file() or raw_file.suffix.lower() != ".wiff":
            problems.append("WIFF 原始文件必须指向存在的 .wiff 文件，不能是目录。")
        if not raw_scan_file.is_file() or raw_scan_file.suffix.lower() != ".scan":
            problems.append("SCAN 配套文件必须指向存在的 .scan 文件，不能是目录。")
        if not str(analysis_dir).strip():
            problems.append("分析目录不能为空。")
        selected_classes = [value for value in payload.get("target_compound_classes", "").split(",") if value]
        if not selected_classes:
            problems.append("至少选择一个优先查找物质类别；不确定时选“全部类别”。")
        for optional_key, label in [
            ("mzml", "mzML"),
            ("mgf", "MGF"),
            ("mdmsp", "MSP/MDMSP"),
            ("dad_chromatogram", "DAD/PDA chromatogram"),
            ("ms_feature_table", "MS1 feature table"),
        ]:
            value = payload.get(optional_key, "").strip()
            if value and not Path(value).is_file():
                problems.append(f"{label} 如果填写，必须指向存在的文件；不确定就留空让软件自动找。")
        scope = payload.get("discovery_scope", "ms_first")
        dad_file = payload.get("dad_chromatogram", "").strip()
        wavelengths = [value for value in payload.get("dad_wavelengths", "").split(",") if value]
        if False and scope == "dad_targeted" and not dad_file:
            problems.append("定向筛选必须提供 DAD/PDA 色谱 CSV；没有该文件就不能声称按波长找峰。")
        if scope in {"dad_targeted", "parallel"} and not wavelengths:
            problems.append("已提供 DAD/PDA 文件，必须至少选择一个实际参与找峰的波长。")
        if wavelengths and "all" not in selected_classes:
            compatible = {
                str(wavelength)
                for item in DAD_TARGET_CATALOG
                if item.target_id in selected_classes
                for wavelength in item.wavelengths_nm
            }
            if not compatible.intersection(wavelengths):
                problems.append("所选物质类别与所选波长没有交集；请按类别推荐波长重新选择。")
        return problems

    def _selected_wavelengths(self) -> list[str]:
        table = self.dad_wavelength_table
        if table is None:
            return []
        if hasattr(table, "selected_wavelengths"):
            return table.selected_wavelengths()
        selected: list[str] = []
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                selected.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return selected

    def _targets_for_wavelengths(self, wavelengths: list[str]) -> list[str]:
        targets: list[str] = []
        for wavelength in wavelengths:
            for target in WAVELENGTH_TARGETS.get(wavelength, []):
                if target not in targets:
                    targets.append(target)
        return targets

    def _update_mode_hint(self, text: str) -> None:
        self.mode_hint.setText(FLOW_HINTS.get(text, FLOW_HINTS["全局 + 定向"]))
        self._update_dad_controls_state()

    def _update_dad_controls_state(self, *_args: Any) -> None:
        mode_widget = self.inputs.get("discovery_scope")
        mode_text = mode_widget.currentText() if isinstance(mode_widget, ComboBox) else ""
        mode_value = MODE_ITEMS.get(mode_text, "parallel")
        dad_widget = self.inputs.get("dad_chromatogram")
        has_dad_csv = bool(dad_widget.text().strip()) if isinstance(dad_widget, LineEdit) else False
        raw_widget = self.inputs.get("raw_file")
        raw_text = raw_widget.text().strip() if isinstance(raw_widget, LineEdit) else ""
        has_wiff = bool(raw_text) and Path(raw_text).is_file() and Path(raw_text).suffix.lower() == ".wiff"
        enabled = mode_value != "ms_first"
        if self.dad_wavelength_table is not None:
            self.dad_wavelength_table.setEnabled(enabled)
            if mode_value == "ms_first":
                tooltip = "全局 MS 发现模式不使用 DAD 波长入口"
            elif has_dad_csv:
                tooltip = "使用手工提供的 DAD/PDA 色谱 CSV"
            elif has_wiff:
                tooltip = "运行时通过 Analyst COM 在后台直接从 WIFF 提取所选波长"
            else:
                tooltip = "选择 WIFF 后，软件将在后台提取所选波长"
            self.dad_wavelength_table.setToolTip(tooltip)
        if self.dad_route_status_label is None:
            return
        if mode_value == "ms_first":
            message = "未参与分析：当前为全局 MS 发现模式。"
            color = "#667085"
        elif has_dad_csv:
            message = "手工兼容路线：使用 DAD/PDA 色谱 CSV，不启动 PeakView。"
            color = "#047857"
        elif has_wiff:
            message = "后台自动路线：直接从 WIFF 提取所选波长，不启动 PeakView、不控制鼠标。"
            color = "#047857"
        else:
            message = "等待 WIFF：选择原始文件后，软件将在后台直接提取所选波长。"
            color = "#b54708"
        self.dad_route_status_label.setText(message)
        self.dad_route_status_label.setStyleSheet(f"color:{color};font-weight:700;")

    def _update_dad_controls_state_legacy(self, *_args: Any) -> None:
        mode_widget = self.inputs.get("discovery_scope")
        mode = mode_widget.currentText() if isinstance(mode_widget, ComboBox) else "全局 + 定向"
        dad_widget = self.inputs.get("dad_chromatogram")
        has_dad = bool(dad_widget.text().strip()) if isinstance(dad_widget, LineEdit) else False
        enabled = mode != "全局发现" and has_dad
        if self.dad_wavelength_table is not None:
            self.dad_wavelength_table.setEnabled(enabled)
            if mode == "全局发现":
                tooltip = "全局发现模式不使用DAD波长入口"
            elif not has_dad:
                tooltip = "先在当前区域选择PeakView/Analyst导出的DAD/PDA色谱CSV"
            else:
                tooltip = "所选波长将直接参与DAD/PDA找峰"
            self.dad_wavelength_table.setToolTip(tooltip)
        if self.dad_route_status_label is None:
            return
        if mode == "全局发现":
            message = "未参与分析：当前为全局MS发现模式。"
            color = "#667085"
        elif not has_dad:
            message = "未参与分析：尚未提供DAD/PDA色谱CSV，波长选择已禁用。"
            color = "#b42318"
        else:
            message = "已启用：所选波长将先用于DAD/PDA找峰，再连接MS1和MS2。"
            color = "#047857"
        self.dad_route_status_label.setText(message)
        self.dad_route_status_label.setStyleSheet(f"color:{color};font-weight:700;")

    def _start_run(self) -> None:
        if self._submitting_analysis:
            return
        payload = self._payload()
        problems = self._validate_start_payload(payload)
        if problems:
            self._refresh_analysis_summary()
            first = validate_analysis_form(payload)[0]
            self._focus_analysis_field(first.field, first.step)
            self._toast("输入未通过", f"共 {len(problems)} 项，请查看右侧完整清单。未创建后台任务。", error=True)
            return
        self._submitting_analysis = True
        self._refresh_analysis_summary()
        try:
            self._submit_analysis(payload)
        except Exception as exc:
            self._toast("任务创建失败", str(exc), error=True)
        finally:
            self._submitting_analysis = False
            self._refresh_analysis_summary()

    def _open_batch_analysis(self) -> None:
        from .batch_analysis_ui import BatchAnalysisDialog
        if self._batch_dialog is not None and self._batch_dialog.isVisible():
            self._batch_dialog.raise_()
            self._batch_dialog.activateWindow()
            return
        template = self._payload()
        if template.get('analysis_profile') != 'group_ms_match':
            self._navigate_to(self.new_analysis_tab_index)
            self._focus_analysis_field('analysis_profile', 0)
            self._toast('请先选择本地筛查路线', '已定位路线设置。批量队列目前只支持课题组 MS1+MS2 筛查；请明确选择后再打开批量分析。', error=True)
            return
        self._batch_dialog = BatchAnalysisDialog(self.agent, template, self)
        self._batch_dialog.openRun.connect(self._open_batch_run)
        self._batch_dialog.runStarted.connect(self._arm_auto_cache_cleanup)
        self._batch_dialog.show()

    def _open_batch_run(self, run_id: str) -> None:
        self.selected_run_id = run_id
        self._last_run_state_mtime_ns = None
        self._last_render_signature = None
        self._review_preview_signature = None
        self._render_run(self.agent.load_run(run_id))
        self._navigate_to(self.overview_tab_index)
        self._refresh_history_table()

    def _delete_history_project(self) -> None:
        from .application.project_deletion_service import ProjectDeletionService
        run_id = self._history_cleanup_run_id()
        if not run_id or self._project_delete_future is not None:
            return
        if self.agent.quick_online.is_running(run_id) or self._cleanup_phase or self._literature_storage_phase:
            self._toast('暂不能删除', '分析、联网补充或存储整理仍在进行；请等待结束。', error=True)
            return
        self._project_delete_service = ProjectDeletionService(self.config.run_root, protected_paths=(
            self.config.knowledge_base_dir, self.config.skill_dir, self.config.tools_dir,
            self.config.pubchem_cache_db, self.config.config_path))
        self._project_delete_phase = 'preview'
        self._project_delete_future = self._cleanup_executor.submit(self._project_delete_service.preview, run_id)
        self.history_delete_button.setEnabled(False)
        self._set_cache_cleanup_status('正在检查删除范围和跨任务引用；尚未删除文件。')

    def _poll_project_delete(self) -> None:
        future = self._project_delete_future
        if future is None or not future.done():
            return
        self._project_delete_future = None
        try:
            result = future.result()
            if self._project_delete_phase == 'preview':
                if not result.get('eligible'):
                    raise ValueError(result.get('reason') or '不能安全删除')
                answer = QMessageBox.question(self, '彻底删除此分析？',
                    f"任务：{result['run_id']}\n目录：{result['path']}\n"
                    f"将删除 {result['file_count']} 个文件，逻辑大小 {self._format_cleanup_bytes(result['bytes'])}。\n"
                    '包括本分析的最终结果、缓存、运行记录和人工判定，不可恢复。\n'
                    '外部原始样品、正式证据库、文献原文和项目外导出保持不动。\n是否继续？',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer == QMessageBox.StandardButton.Yes:
                    self._project_delete_phase = 'apply'
                    self._project_delete_future = self._cleanup_executor.submit(self._project_delete_service.apply, result)
                    self._set_cache_cleanup_status('正在删除已确认的分析文件，请等待完成；不要关闭软件。')
                    return
                self._set_cache_cleanup_status('已取消，未删除文件。')
            else:
                if result['status'] != 'complete':
                    reasons = '；'.join(str(item.get('reason', '')) for item in result['errors'])
                    raise ValueError(f"删除未完成；已删除 {result['removed_files']} 个文件。{reasons}")
                if self.selected_run_id == result['run_id']:
                    self.selected_run_id = None
                    self._last_render_signature = None
                    self._review_preview_signature = None
                    self.final_preview_table.setRowCount(0)
                    self._render_selected_result_evidence()
                    self.workflow_context_label.setText('未选择项目')
                    self.overview_selection_label.setText('此分析已删除；请打开其他项目')
                    self.result_status_label.setText('分析已删除')
                    self.result_preview_count_label.setText('未选择项目')
                    for button in (self.review_export_button, self.result_output_button, self.result_master_button):
                        button.setEnabled(False)
                self._set_cache_cleanup_status(f"分析已彻底删除：{result['removed_files']} 个文件；外部源文件与证据库保留。")
                self._toast('删除完成', '本分析受管目录已移除；操作不可恢复，删除记录单独保留。')
        except Exception as exc:
            self._set_cache_cleanup_status(str(exc), error=True)
            self._toast('删除未完成', str(exc), error=True)
        self._project_delete_phase = ''
        self._refresh_history_table()

    def _submit_analysis(self, payload: dict[str, str]) -> None:
        self._apply_settings_from_inputs(save=True)
        try:
            launch_log = self.config.run_root.parent / "desktop_launch.log"
            launch_log.parent.mkdir(parents=True, exist_ok=True)
            with launch_log.open("a", encoding="utf-8", errors="replace") as handle:
                handle.write(f"desktop_start_run payload={json.dumps(payload, ensure_ascii=False)}\n")
        except OSError:
            pass
        duplicate = self.agent.find_recent_duplicate(payload)
        if duplicate is not None:
            self.selected_run_id = duplicate.run_id
            self._auto_final_tab_run_id = None
            self._last_render_signature = None
            self._last_run_state_mtime_ns = None
            self._review_preview_signature = None
            self._last_run_status = ""
            self._refresh_history_table()
            if self.right_tabs is not None:
                self.right_tabs.setCurrentIndex(self.overview_tab_index)
            self._toast("已打开已有任务", "相同输入已在运行或等待确认，没有重复创建分析。")
            return
        run = self.agent.create_run(payload, background=True)
        self._arm_auto_cache_cleanup(run.run_id)
        self.selected_run_id = run.run_id
        self._auto_final_tab_run_id = None
        self._last_render_signature = None
        self._last_run_state_mtime_ns = None
        self._review_preview_signature = None
        self._last_run_status = ""
        self._refresh_history_table()
        if self.right_tabs is not None:
            self.right_tabs.setCurrentIndex(self.overview_tab_index)
        self._toast("任务已创建", "已进入后台执行；运行监控中会显示进度或具体阻塞原因。")

    def _start_demo(self) -> None:
        self._apply_settings_from_inputs(save=True)
        payload = self._payload()
        payload.update(
            {
                "plant": payload.get("plant") or "sea_buckthorn",
                "plant_part": payload.get("plant_part") or "fruit",
                "flower_state": payload.get("flower_state") or "nonflower",
                "polarity": payload.get("polarity") or "POS",
                "raw_file": payload.get("raw_file") or str(self.config.run_root / "demo" / "demo.wiff"),
                "raw_scan_file": payload.get("raw_scan_file") or str(self.config.run_root / "demo" / "demo.wiff.scan"),
                "analysis_dir": payload.get("analysis_dir") or str(self.config.run_root / "demo"),
                "run_mode": "demo",
            }
        )
        run = self.agent.create_run(payload, background=True)
        self.selected_run_id = run.run_id
        self._auto_final_tab_run_id = None
        self._last_render_signature = None
        self._last_run_state_mtime_ns = None
        self._review_preview_signature = None
        self._last_run_status = ""
        self._refresh_history_table()
        if self.right_tabs is not None:
            self.right_tabs.setCurrentIndex(self.overview_tab_index)
        if isinstance(self.inputs["run_mode"], ComboBox):
            self.inputs["run_mode"].setCurrentText("演示自检")
        self._toast("演示开始", "演示只检查流程和界面，不生成真实化学结论。")

    def _import_literature(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "导入题录或研究笔记",
            "",
            "文献 (*.pdf *.txt *.md *.csv *.tsv);;全部文件 (*.*)",
        )
        if not files:
            return
        payload = self._payload()
        result = self.kb.ingest_files(files, payload.get("plant", ""), payload.get("plant_part", ""))
        self._refresh_knowledge_tables()
        self._toast(
            "检索提示库已更新",
            f"新增目标 {result.target_count} 条；有用证据 {result.evidence_count} 条；筛掉片段 {result.rejected_count} 条。",
        )

    def _scan_literature_ms_tables(self) -> None:
        if self.literature_scanner_widget is None:
            self._toast("文献库未初始化", "主程序内嵌文献库控件不可用。", error=True)
            return
        self._open_literature_tab()
        self.literature_scanner_widget.choose_files()

    def _import_spectral_library(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "导入实验 MS/MS 谱库",
            "",
            "质谱谱库 (*.mgf *.msp);;全部文件 (*.*)",
        )
        if not files:
            return
        self._apply_settings_from_inputs(save=True)
        try:
            result = import_spectral_libraries(
                self.config,
                files,
                source_name="user_import",
                version=datetime.now().strftime("%Y-%m-%d"),
            )
        except (OSError, RuntimeError, ValueError) as exc:
            self._toast("谱库导入失败", str(exc), error=True)
            return
        self._refresh_library_status()
        imported = int(result.get("imported_count", 0) or 0)
        errors = len(result.get("errors") or [])
        if imported:
            self._toast("谱库已校验并导入", f"导入 {imported} 个谱库文件；拒绝 {errors} 个；后续新分析会自动匹配。")
        else:
            self._toast("没有可用谱库", "文件缺少可用前体或至少 3 个碎片峰。", error=True)

    def _refresh_library_status(self) -> None:
        if self.library_status_label is None:
            return
        catalog = read_library_catalog(self.config)
        libraries = list(catalog.get("libraries") or [])
        usable = sum(int(item.get("usable_spectra", 0) or 0) for item in libraries)
        self.library_status_label.setText(f"已验证谱库 {len(libraries)} 个；可用实验谱 {usable} 条。只有当前样品匹配并回并后才算证据。")

    def _install_public_spectral_library(self) -> None:
        if self._library_install_process is not None and self._library_install_process.poll() is None:
            self._toast("谱库正在安装", "MassBank植物酚类谱库仍在后台下载和许可筛选。")
            return
        self._apply_settings_from_inputs(save=True)
        try:
            process, manifest = start_massbank_plant_phenolics_install(self.config)
        except OSError as exc:
            self._toast("公开谱库启动失败", str(exc), error=True)
            return
        self._library_install_process = process
        self._library_install_manifest = manifest
        if self.library_install_button is not None:
            self.library_install_button.setEnabled(False)
        if self.library_status_label is not None:
            self.library_status_label.setText("正在后台安装MassBank植物酚类谱库：逐条检查MS2、ESI模式和商业许可。")

    def _poll_public_library_install(self) -> None:
        process = self._library_install_process
        if process is None:
            return
        if process.poll() is None:
            manifest_path = self._library_install_manifest
            progress = self._read_json_file(manifest_path.with_name("public_library_install_progress.json")) if manifest_path else {}
            if progress and self.library_status_label is not None:
                phase_labels = {
                    "metadata": "读取版本信息",
                    "class_search": "检索植物酚类候选",
                    "compound_name_search": "补充同物质跨条件谱",
                    "record_download_and_validation": "下载并逐条校验许可与谱图",
                }
                phase = phase_labels.get(str(progress.get("phase", "")), str(progress.get("phase", "运行中")))
                accepted = int(progress.get("accepted_records", 0) or 0)
                rejected = int(progress.get("rejected_records", 0) or 0)
                processed = int(progress.get("processed_candidates", 0) or 0)
                total = int(progress.get("candidate_records", 0) or 0)
                suffix = f"；候选 {processed}/{total}" if total else ""
                self.library_status_label.setText(f"{phase}{suffix}；已接受 {accepted}；已拒绝 {rejected}。分析主线程不受影响。")
            return
        manifest_path = self._library_install_manifest
        self._library_install_process = None
        self._library_install_manifest = None
        if self.library_install_button is not None:
            self.library_install_button.setEnabled(True)
        payload: dict[str, Any] = {}
        try:
            if manifest_path is not None:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        self._refresh_library_status()
        if process.returncode == 0 and payload.get("status") == "complete_public_library_install":
            accepted = int(payload.get("accepted_records", 0) or 0)
            self._toast("公开谱库安装完成", f"已安装 {accepted} 条经许可筛选的MassBank实验MS2谱。")
        else:
            self._toast("公开谱库安装失败", "未生成有效安装清单；现有谱库未被覆盖。", error=True)

    def _open_spectral_library_dir(self) -> None:
        try:
            path = library_dir(self.config)
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError as exc:
            self._toast("打开谱库目录失败", str(exc), error=True)

    def _open_tool(self, key: str) -> None:
        self._apply_settings_from_inputs(save=False)
        result = open_external_tool(self.config, key)
        if result.get("opened"):
            self._toast("已打开", f"{key} 已打开。打开软件不等于已经产生证据。")
        else:
            self._toast("未找到", f"{key}: {result.get('error', 'unknown')}", error=True)

    def _open_selected_tool(self) -> None:
        if self.tool_selector is None:
            return
        keys = ["sirius", "mzmine", "peakview", "proteowizard"]
        index = max(0, min(self.tool_selector.currentIndex(), len(keys) - 1))
        self._open_tool(keys[index])

    def _poll(self) -> None:
        self._poll_batch_queues()
        self._poll_project_delete()
        self._update_quick_online_status()
        self._poll_cache_cleanup()
        self._poll_storage_inventory()
        self._poll_storage_scan()
        self._poll_literature_storage()
        self._poll_auto_cache_cleanup()
        self._poll_dad_probe()
        self._poll_public_library_install()
        if not self.selected_run_id:
            self.pulse.animate(False)
            if self.right_tabs is not None and self.right_tabs.currentIndex() == self.diagnostics_tab_index:
                self.script_panel.tick_idle_highlight()
            return
        state_path = self.agent.state_path(self.selected_run_id)
        try:
            state_mtime_ns = state_path.stat().st_mtime_ns
        except OSError:
            state_mtime_ns = None
        if state_mtime_ns is not None and state_mtime_ns == self._last_run_state_mtime_ns:
            # Keep the activity pulse responsive without reparsing the run.
            self.pulse.animate(self._last_run_status == "running")
            return
        try:
            run = self.agent.load_run(self.selected_run_id)
        except FileNotFoundError:
            self.selected_run_id = None
            self._last_run_state_mtime_ns = None
            self._review_preview_signature = None
            return
        except json.JSONDecodeError:
            # A background writer may be replacing the state file at this instant.
            # Keep the selection and retry on the next timer tick instead of freezing
            # the live UI on its last rendered state.
            return
        self._last_run_state_mtime_ns = state_mtime_ns
        signature = self._run_render_signature(run)
        if signature == self._last_render_signature:
            self.pulse.animate(run.status == "running")
            return
        self._render_run(run)

    def _update_quick_online_status(self) -> None:
        if self.quick_online_status_label is None:
            return
        run_id = self.selected_run_id or ''
        eligible = False
        if run_id:
            if self._quick_online_eligible[0] == run_id:
                eligible = self._quick_online_eligible[1]
        status = self.agent.quick_online.read_status(run_id) if eligible else {'status': 'not_started'}
        running = bool(run_id) and self.agent.quick_online.is_running(run_id)
        labels = {'not_started': '未联网；本地结果不受影响', 'running': '正在后台检索', 'queued': '等待后台检索',
                  'complete': '检索完成', 'manual_access_required': '访问受限／需要人工处理；已停止后续请求',
                  'rate_limited': '接口限流；已停止后续请求，不自动重试', 'network_unavailable': '网络失败或超时；本地结果仍可使用',
                  'time_limit': '达到本批时间上限；已保留取得的线索', 'failed': '联网补充失败；本地结果仍可使用',
                  'interrupted': '上次后台检索已中断，可手动重试'}
        self.quick_online_start_button.setEnabled(eligible and not running)
        self.quick_online_start_button.setText('后台检索中…' if running else '联网补充文献')
        self.quick_online_open_button.setEnabled(eligible and bool(status.get('output')) and not running)
        detail = labels.get(status['status'], status['status']) if eligible else '仅已完成的快速筛查可补充；不上传原始数据'
        self.quick_online_status_label.setText(f"{detail}；文献线索 {int(status.get('result_rows', 0))} 条，非MS证据。")

    def _start_quick_online_literature(self) -> None:
        self._update_quick_online_status()
        if not self.quick_online_start_button.isEnabled():
            return
        answer = QMessageBox.question(self, '后台联网补充文献',
            '向公开接口发送最多10个候选名称及样品植物／部位，不上传原始数据或密钥。\n每批最多90秒。检索结果仅为待核对文献，不修改匹配结果或正式库。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.agent.quick_online.start(self.selected_run_id)
            self._update_quick_online_status()

    def _open_quick_online_literature(self) -> None:
        if not self.selected_run_id:
            return
        status = self.agent.quick_online.read_status(self.selected_run_id)
        directory = self.agent.quick_online.directory(self.selected_run_id)
        output = Path(str(status.get('output') or ''))
        if output.is_file() and output.resolve().parent == directory.resolve() and not output.is_symlink():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(output.resolve())))

    def _run_render_signature(self, run: Any) -> tuple[Any, ...]:
        artifacts = run.artifacts or {}
        return (
            str(run.run_id or ""),
            str(run.status or ""),
            float(run.updated_at or 0),
            str(artifacts.get("active_review_checkpoint", "") or ""),
            str(artifacts.get("final_output_index", "") or ""),
        )

    def _render_run(self, run: Any) -> None:
        self._quick_online_eligible = (run.run_id, run.status == 'complete' and run.request.analysis_profile == 'group_ms_match' and run.request.run_mode == 'final_pipeline')
        self._update_quick_online_status()
        self._last_render_signature = self._run_render_signature(run)
        self._last_run_status = str(run.status or "")
        self._update_cache_cleanup_buttons()
        self._update_result_actions(run)
        project_name = f"{run.request.plant or '-'} · {run.request.plant_part or '-'} · {run.request.polarity or '-'}"
        if self.workflow_context_label is not None and self.right_tabs.currentIndex() != self.new_analysis_tab_index:
            self.workflow_context_label.setText(f"项目 · {project_name}")
        if hasattr(self, "activity_source_label"):
            self.activity_source_label.setText(
                f"当前项目：{project_name}。仅使用结果报告中人工接受且具有稳定结构ID的候选。"
            )
        try:
            if run.status == "invalid":
                self._render_invalid_run(run)
                return
            if self.overview_selection_label is not None:
                self.overview_selection_label.setText(
                    f"当前分析：{run.request.plant or '-'} · {run.request.plant_part or '-'} · {run.request.polarity or '-'}"
                )
            script_states = self._derive_script_states(run)
            self.script_panel.render(script_states)
            self._render_levels(script_states, run)
            self._render_pulse(run, script_states)
            self._render_metadata_confirmation(run)
            self._render_conversion_dependency(run)
            self._render_feature_detection_checkpoint(run)
            self._render_evidence(run)
            self._render_final_outputs(run)
            self._auto_show_final_results(run)
        except Exception as exc:
            self.pulse.update_text("界面刷新异常", str(exc), "证据状态：UI 刷新失败，后台任务不应被吞掉", "bad")

    def _render_metadata_confirmation(self, run: Any) -> None:
        card = self.metadata_confirmation_card
        if card is None:
            return
        pending = (run.artifacts or {}).get("metadata_retry_pending") == "true"
        visible = pending or (run.status in {"needs_user", "blocked", "failed"} and bool(METADATA_BLOCKERS.intersection(run.blockers or [])))
        card.setVisible(visible)
        if not visible or self.metadata_confirmation_label is None:
            return
        artifact_text = str((run.artifacts or {}).get("metadata_normalization", "") or "")
        payload: dict[str, Any] = {}
        if artifact_text:
            try:
                payload = json.loads(Path(artifact_text).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = {}
        if not isinstance(payload, dict):
            payload = {}
        signature = (run.run_id, run.request.plant, run.request.plant_part, run.request.flower_state, run.request.metadata_ai_enabled)
        if getattr(self, "_metadata_form_signature", None) != signature:
            self.metadata_plant_input.setText(run.request.plant)
            self.metadata_part_input.setText(run.request.plant_part)
            self.metadata_flower_input.setCurrentIndex({"flower": 1, "nonflower": 2, "unknown": 3}.get(run.request.flower_state, 0))
            self.metadata_retry_ai_checkbox.setChecked(run.request.metadata_ai_enabled)
            self._metadata_form_signature = signature
        editable = not pending and not run.commands and not run.artifacts.get("strict_entry_gate_manifest")
        for widget in (self.metadata_plant_input, self.metadata_part_input, self.metadata_flower_input, self.metadata_retry_ai_checkbox, self.metadata_retry_button):
            widget.setEnabled(editable)
        self.metadata_retry_button.setText("正在重试…" if pending else "重试本步")
        self.metadata_accept_button.setVisible("blocked_ai_confirmation_required" in (run.blockers or []))
        self.metadata_accept_button.setEnabled(editable and bool(payload.get("plant_code") and payload.get("plant_part_code") and payload.get("anthocyanin_state") in {"present", "absent"}))
        self.metadata_continue_button.setVisible("metadata_ready_to_continue" in (run.blockers or []))
        self.metadata_continue_button.setEnabled(editable)
        anthocyanin = {"present": "含花青素", "absent": "不含花青素"}.get(
            str(payload.get("anthocyanin_state") or ""), "未确定"
        )
        reason = str(payload.get("reason") or run.message or "请修改后重试本步。")
        if run.request.analysis_profile == 'group_ms_match':
            reason = '此任务停在旧版样品信息检查。请核对人工信息后重试本步；通用本地筛查不再要求AI标准化。通过后点击继续分析。'
            self.metadata_retry_ai_checkbox.setChecked(False)
            self.metadata_retry_ai_checkbox.setEnabled(False)
        if "blocked_offline_metadata_needs_code" in (run.blockers or []):
            reason = "之前勾选的是完成后补文献，并未授权本步。请在下方允许AI后重试，或填写已确认的英文代码后重试。"
        original = payload.get("input_metadata") or {}
        if not isinstance(original, dict):
            original = {}
        proposal = f"AI建议：植物 {payload.get('plant_code') or '-'}；部位 {payload.get('plant_part_code') or '-'}；{anthocyanin}。\n" if payload.get("source") == "ai" else ""
        self.metadata_confirmation_label.setText(
            f"{'正在检查样品信息，不启动下游分析。' if pending else reason}\n"
            f"原输入：{original.get('plant', run.request.plant)} · {original.get('plant_part', run.request.plant_part)}\n"
            f"{proposal}本步模型：{self.config.ai_model}；服务：{self.config.ai_base_url}\n"
            "AI只给路由代码建议，不证明植物身份或化合物；接受或继续将在同一项目启动分析。"
        )

    def _metadata_draft(self) -> dict[str, str]:
        return {"plant": self.metadata_plant_input.text().strip(), "plant_part": self.metadata_part_input.text().strip(),
                "flower_state": {1: "flower", 2: "nonflower", 3: "unknown"}.get(self.metadata_flower_input.currentIndex(), "")}

    def _metadata_draft_is_saved(self) -> bool:
        run = self.agent.load_run(self.selected_run_id)
        if any(value != getattr(run.request, key) for key, value in self._metadata_draft().items()):
            self._toast("信息尚未重试", "你修改了样品信息，请先点击重试本步，再接受建议或继续。", error=True)
            return False
        return True

    def _retry_metadata_step(self) -> None:
        if not self.selected_run_id:
            return
        use_ai = self.metadata_retry_ai_checkbox.isChecked()
        if use_ai and QMessageBox.question(self, "仅允许本步AI标准化", f"向 {self.config.ai_base_url} 的 {self.config.ai_model} 发送植物、部位、花青素状态与极性文字。\n不上传原始文件、不执行转换或找峰。是否重试？", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            run = self.agent.retry_metadata_normalization(self.selected_run_id, updates=self._metadata_draft(), use_ai=use_ai, background=True)
            self._render_metadata_confirmation(run)
            self._toast("仅重试样品信息", "仍使用当前项目，检查通过后需手动继续分析。")
        except (OSError, ValueError, RuntimeError) as exc:
            self._toast("无法重试", str(exc), error=True)

    def _continue_metadata_step(self) -> None:
        if not self.selected_run_id:
            return
        try:
            if self._metadata_draft_is_saved():
                self.agent.continue_after_metadata_check(self.selected_run_id, background=True)
                self._toast("继续当前分析", "从入口检查继续，不创建重复项目。")
        except (OSError, ValueError, RuntimeError) as exc:
            self._toast("无法继续", str(exc), error=True)

    def _accept_metadata_confirmation(self) -> None:
        if not self.selected_run_id:
            return
        try:
            if not self._metadata_draft_is_saved():
                return
            self.agent.confirm_metadata_normalization(self.selected_run_id, background=True)
            self._toast("已确认", "中文样品信息已写入当前任务，分析继续执行。")
        except (OSError, ValueError, RuntimeError) as exc:
            self._toast("无法继续", str(exc), error=True)

    def _edit_metadata_input(self) -> None:
        self.metadata_plant_input.setFocus()
        self.metadata_plant_input.selectAll()

    def _render_conversion_dependency(self, run: Any) -> None:
        card = self.conversion_dependency_card
        if card is None:
            return
        blockers = set(run.blockers or [])
        eligible = (run.status in {'blocked', 'failed'} and 'raw_conversion_failed' in blockers
                    and run.request.analysis_profile == 'group_ms_match'
                    and not getattr(run.request, 'allow_partial_conversion', False))
        self.partial_recovery_button.setVisible(eligible)
        card.setVisible(
            run.status in {"needs_user", "blocked"}
            and bool({"blocked_missing_proteowizard", "raw_conversion_failed"}.intersection(blockers))
        )

    def _start_partial_recovery(self) -> None:
        if not self.selected_run_id:
            return
        from dataclasses import asdict
        run = self.agent.load_run(self.selected_run_id)
        if run.status not in {'blocked', 'failed'} or 'raw_conversion_failed' not in run.blockers:
            self._toast('未新建', '当前任务没有可恢复的转换失败。', error=True)
            return
        payload = asdict(run.request)
        payload.update(analysis_dir='', allow_partial_conversion=True, reuse_existing_analysis_inputs=False,
                       run_mode='final_pipeline', analysis_profile='group_ms_match', review_checkpoints='',
                       approved_checkpoints='', agent_selected_action='', agent_requested_stage='')
        for key in ('mzml', 'mgf', 'mdmsp', 'ms_feature_table', 'feature_ms2_link_audit', 'manual_targets', 'raw_feature_universe'):
            payload[key] = ''
        self._submit_analysis(payload)

    def _open_proteowizard_download(self) -> None:
        QDesktopServices.openUrl(QUrl("https://proteowizard.sourceforge.io/download.html"))
        self._toast("已打开官方下载页", "请选择Windows 64位安装器并阅读、接受相应许可。")

    def _resume_after_proteowizard_install(self) -> None:
        if not self.selected_run_id:
            return
        try:
            self.agent.resume_after_proteowizard_install(self.selected_run_id, background=True)
            self._toast("转换组件已检测", "当前任务继续执行，不会创建重复任务。")
        except (OSError, ValueError) as exc:
            self._toast("仍无法继续", str(exc), error=True)

    def _render_feature_detection_checkpoint(self, run: Any) -> None:
        card = self.checkpoint_card
        if card is None:
            return
        active = str((run.artifacts or {}).get("active_review_checkpoint", "feature_detection") or "feature_detection")
        if active != "feature_detection":
            self._render_downstream_checkpoint(run, active)
            return
        overview_text = str((run.artifacts or {}).get("feature_detection_checkpoint_overview", "") or "")
        overview = Path(overview_text) if overview_text else None
        visible = run.status == "paused_review" and overview is not None and overview.is_file()
        card.setVisible(visible)
        if self.overview_body_widget is not None:
            self.overview_body_widget.setVisible(not visible)
        if not visible:
            return
        if self.checkpoint_title_label is not None:
            self.checkpoint_title_label.setText("找峰阶段检查")
        if self.checkpoint_subtitle_label is not None:
            self.checkpoint_subtitle_label.setText("确认峰区间后再进入 MS1-MS2 关联")
        if self.checkpoint_primary_label is not None:
            self.checkpoint_primary_label.setText("重新找峰噪声阈值：")
            self.checkpoint_primary_label.setVisible(True)
        if self.checkpoint_noise_input is not None:
            self.checkpoint_noise_input.setVisible(True)
        if self.checkpoint_rt_label is not None:
            self.checkpoint_rt_label.setVisible(False)
        if self.checkpoint_rt_input is not None:
            self.checkpoint_rt_input.setVisible(False)
        if self.checkpoint_rerun_button is not None:
            self.checkpoint_rerun_button.setVisible(True)
            self.checkpoint_rerun_button.setText("重新找峰")
        summary_text = str((run.artifacts or {}).get("feature_detection_checkpoint_summary", "") or "")
        summary: dict[str, Any] = {}
        if summary_text:
            try:
                summary = json.loads(Path(summary_text).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                summary = {}
        counts = summary.get("peak_shape_status_counts", {}) if isinstance(summary, dict) else {}
        revision = int(getattr(run.request, "feature_detection_checkpoint_revision", 0) or 0)
        if self.checkpoint_summary_label is not None:
            self.checkpoint_summary_label.setText(
                f"版本 {revision}｜特征 {int(summary.get('feature_rows', 0) or 0):,}｜"
                f"峰形通过 {int(counts.get('pass', 0) or 0):,}｜"
                f"需复核 {int(counts.get('review', 0) or 0):,}｜"
                f"失败 {int(counts.get('fail', 0) or 0):,}。确认只代表接受峰表，不代表确认物质名称。"
            )
        if self.checkpoint_noise_input is not None and not self.checkpoint_noise_input.hasFocus():
            self.checkpoint_noise_input.setText(str(run.request.feature_detection_noise_threshold or ""))
        if self.checkpoint_image_label is not None:
            pixmap = QPixmap(str(overview))
            if pixmap.isNull():
                self.checkpoint_image_label.setText("找峰总览图无法读取")
            else:
                target = self.checkpoint_image_label.size()
                self.checkpoint_image_label.setPixmap(
                    pixmap.scaled(
                        max(600, target.width() - 8),
                        max(300, target.height() - 8),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

    def _render_downstream_checkpoint(self, run: Any, active: str) -> None:
        card = self.checkpoint_card
        if card is None:
            return
        config = {
            "feature_ms2_linkage": {
                "overview": "feature_ms2_linkage_checkpoint_overview",
                "summary": "feature_ms2_linkage_checkpoint_summary",
                "title": "MS1-MS2 关联阶段检查",
            },
            "identity_evidence": {
                "overview": "identity_evidence_checkpoint_overview",
                "summary": "identity_evidence_checkpoint_summary",
                "title": "最终命名前证据检查",
            },
        }.get(active)
        if config is None:
            card.setVisible(False)
            if self.overview_body_widget is not None:
                self.overview_body_widget.setVisible(True)
            return
        overview_text = str((run.artifacts or {}).get(config["overview"], "") or "")
        overview = Path(overview_text) if overview_text else None
        visible = run.status == "paused_review" and overview is not None and overview.is_file()
        card.setVisible(visible)
        if self.overview_body_widget is not None:
            self.overview_body_widget.setVisible(not visible)
        if not visible:
            return
        if self.checkpoint_title_label is not None:
            self.checkpoint_title_label.setText(str(config["title"]))
        if self.checkpoint_subtitle_label is not None:
            self.checkpoint_subtitle_label.setText(
                "确认关联审计后再进入候选生成" if active == "feature_ms2_linkage" else "确认候选证据后再进入科学门控"
            )
        summary: dict[str, Any] = {}
        summary_text = str((run.artifacts or {}).get(config["summary"], "") or "")
        if summary_text:
            try:
                summary = json.loads(Path(summary_text).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                summary = {}
        if self.checkpoint_summary_label is not None:
            if active == "feature_ms2_linkage":
                counts = summary.get("link_status_counts", {}) or {}
                text = (
                    f"{config['title']}｜峰 {int(summary.get('feature_rows', 0) or 0):,}｜"
                    f"严格关联 {int(summary.get('strict_link_rows', 0) or 0):,}｜"
                    f"歧义/较弱 {int(summary.get('review_link_rows', 0) or 0):,}｜"
                    f"无 MS2 {int(counts.get('no_ms2_link', 0) or 0):,}。"
                    "确认只接受关联审计，不确认物质名称。"
                )
            else:
                counts = summary.get("identity_evidence_confidence_counts", {}) or {}
                text = (
                    f"{config['title']}｜候选 {int(summary.get('candidate_rows', 0) or 0):,}｜"
                    f"高证据暂定 {int(counts.get('high_tentative_annotation', 0) or 0):,}｜"
                    f"中等复核 {int(counts.get('medium_review_annotation', 0) or 0):,}｜"
                    f"Level 1 为 {int(summary.get('confirmed_level1_rows', 0) or 0):,}。"
                    "确认只允许进入科学门控，不会提升鉴定等级。"
                )
            self.checkpoint_summary_label.setText(text)
        primary_label = self.checkpoint_primary_label
        if active == "feature_ms2_linkage":
            if primary_label is not None:
                primary_label.setText("m/z 容差（ppm）：")
                primary_label.setVisible(True)
            if self.checkpoint_noise_input is not None:
                self.checkpoint_noise_input.setVisible(True)
                if not self.checkpoint_noise_input.hasFocus():
                    self.checkpoint_noise_input.setText(str(run.request.feature_ms2_linkage_ppm_tolerance or "10"))
            if self.checkpoint_rt_label is not None:
                self.checkpoint_rt_label.setVisible(True)
            if self.checkpoint_rt_input is not None:
                self.checkpoint_rt_input.setVisible(True)
                if not self.checkpoint_rt_input.hasFocus():
                    self.checkpoint_rt_input.setText(str(run.request.feature_ms2_linkage_rt_tolerance_min or "0.20"))
            if self.checkpoint_rerun_button is not None:
                self.checkpoint_rerun_button.setVisible(True)
                self.checkpoint_rerun_button.setText("按参数重新关联")
        else:
            if primary_label is not None:
                primary_label.setVisible(False)
            if self.checkpoint_noise_input is not None:
                self.checkpoint_noise_input.setVisible(False)
            if self.checkpoint_rt_label is not None:
                self.checkpoint_rt_label.setVisible(False)
            if self.checkpoint_rt_input is not None:
                self.checkpoint_rt_input.setVisible(False)
            if self.checkpoint_rerun_button is not None:
                self.checkpoint_rerun_button.setVisible(False)
        if self.checkpoint_image_label is not None:
            pixmap = QPixmap(str(overview))
            if pixmap.isNull():
                self.checkpoint_image_label.setText("阶段总览图无法读取")
            else:
                target = self.checkpoint_image_label.size()
                self.checkpoint_image_label.setPixmap(
                    pixmap.scaled(
                        max(600, target.width() - 8),
                        max(300, target.height() - 8),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

    def _continue_feature_detection_checkpoint(self) -> None:
        if not self.selected_run_id:
            return
        try:
            self.agent.resume_review_checkpoint(self.selected_run_id, "continue", background=True)
            self._toast("继续分析", "已接受当前阶段的确定性产物；下一阶段开始执行。")
        except (OSError, ValueError) as exc:
            self._toast("无法继续", str(exc), error=True)

    def _rerun_feature_detection_checkpoint(self) -> None:
        if not self.selected_run_id:
            return
        threshold = self.checkpoint_noise_input.text().strip() if self.checkpoint_noise_input is not None else ""
        rt_tolerance = self.checkpoint_rt_input.text().strip() if self.checkpoint_rt_input is not None else ""
        try:
            self.agent.resume_review_checkpoint(
                self.selected_run_id,
                "rerun",
                noise_threshold=threshold,
                ppm_tolerance=threshold,
                rt_tolerance_min=rt_tolerance,
                background=True,
            )
            self._toast("重新计算", "已创建新的阶段版本；旧图和旧表保留用于比较。")
        except (OSError, ValueError) as exc:
            self._toast("参数无效", str(exc), error=True)

    def _open_checkpoint_overview(self) -> None:
        if not self.selected_run_id:
            return
        try:
            run = self.agent.load_run(self.selected_run_id)
            active = str((run.artifacts or {}).get("active_review_checkpoint", "feature_detection") or "feature_detection")
            key = {
                "feature_detection": "feature_detection_checkpoint_overview",
                "feature_ms2_linkage": "feature_ms2_linkage_checkpoint_overview",
                "identity_evidence": "identity_evidence_checkpoint_overview",
            }.get(active, "")
            path = Path(str((run.artifacts or {}).get(key, "") or ""))
            if not path.is_file():
                raise OSError("阶段总览图尚未生成")
            os.startfile(str(path))  # type: ignore[attr-defined]
        except (OSError, ValueError) as exc:
            self._toast("无法打开大图", str(exc), error=True)

    def _render_invalid_run(self, run: Any) -> None:
        if self.checkpoint_card is not None:
            self.checkpoint_card.setVisible(False)
        if self.overview_body_widget is not None:
            self.overview_body_widget.setVisible(True)
        if self.overview_selection_label is not None:
            self.overview_selection_label.setText(
                f"历史记录：{run.request.plant or '-'} · {run.request.plant_part or '-'} · "
                f"{run.request.polarity or '-'}（结果无效）"
            )
        self.script_panel.render({})
        self.progress.setValue(0)
        self.pulse.animate(False)
        reasons = [str(item) for item in list(run.blockers or [])]
        reason_text = "；".join(reasons[:3]) or "该历史任务未通过结果完整性检查"
        self.pulse.update_text(
            "结果无效",
            "该历史任务混入了非本样品文件，不能继续显示为分析进度或科学结果。",
            f"失效原因：{reason_text}",
            "bad",
        )
        if self.stage_table is not None:
            for row in range(self.stage_table.rowCount()):
                status_item = QTableWidgetItem("不适用")
                status_item.setForeground(QColor("#b42318"))
                self.stage_table.setItem(row, 1, status_item)
                self.stage_table.setItem(row, 2, QTableWidgetItem("旧产物已隔离，不参与当前分析"))
                self.stage_table.setItem(row, 3, QTableWidgetItem("新建分析"))
        self.evidence_box.setText(
            "结果无效\n"
            "该记录仅保留用于审计，不能报告、复用或作为论文结果。\n\n"
            f"失效原因\n- " + "\n- ".join(reasons or ["历史输入完整性检查未通过"])
        )
        if self.final_output_box is not None:
            self.final_output_box.setText(
                "结果无效：旧结果预览已隐藏。请在“新建分析”中从当前 WIFF/SCAN 和正确元数据重新开始。"
            )
        if self.final_image_preview is not None:
            self.final_image_preview.clear()
            self.final_image_preview.setText("无效历史任务不显示结果图片")
        if self.final_preview_table is not None:
            self.final_preview_table.setRowCount(0)
        if self.result_feature_list is not None:
            self.result_feature_list.clear()
        if self.result_candidate_header is not None:
            self.result_candidate_header.setText("结果无效：该历史任务已隔离")
        for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
            if plot is not None:
                plot.clear()

    def _auto_show_final_results(self, run: Any) -> None:
        artifacts = run.artifacts or {}
        final_ready = bool(artifacts.get("final_output_dir") or artifacts.get("final_output_paper_table_csv"))
        if run.status == "complete" and final_ready and self.right_tabs is not None:
            if self._auto_final_tab_run_id != run.run_id:
                # A background completion must not interrupt a new draft or review.
                if self.right_tabs.currentIndex() == self.overview_tab_index:
                    self.right_tabs.setCurrentIndex(self.final_results_tab_index)
                else:
                    self._toast("所选任务已完成", "结果已保存，可从结果复核查看；当前页面保持不变。")
                self._auto_final_tab_run_id = run.run_id

    def _derive_script_states(self, run: Any) -> dict[str, dict[str, str]]:
        states: dict[str, dict[str, str]] = {}

        def update(script: str, status: str, reason: str = "") -> None:
            current = states.get(script, {})
            current_status = current.get("status", "")
            priority = {"": 0, "可选未触发": 1, "待执行": 1, "已调用": 2, "正在执行": 3, "等待检查": 4, "已完成": 5, "阻塞": 6, "失败": 7}
            new_priority = priority.get(status, 0)
            old_priority = priority.get(current_status, 0)
            if status not in {"已调用", "待执行", "可选未触发"} or not current_status:
                states[script] = {"status": status, "used": "是", "reason": reason}

        for command in run.commands:
            for script in _script_names_from_command(command):
                update(script, "已调用", "命令已进入本轮执行队列")

        for event in run.events:
            event_status = _status_from_event(event.get("status", ""))
            reason = str(event.get("message", ""))
            for script in _script_names_from_command(event.get("command")):
                update(script, event_status, reason)
            for script in _scripts_from_progress_event(event):
                update(script, event_status, reason)

        manifest_text = str(run.artifacts.get("final_pipeline_manifest", "") or "").strip()
        manifest_path: Path | None = None
        if manifest_text and manifest_text not in {".", "\\"}:
            candidate_manifest_path = Path(manifest_text)
            if candidate_manifest_path.suffix.lower() == ".json":
                manifest_path = candidate_manifest_path
        if manifest_path:
            try:
                if not manifest_path.is_file():
                    manifest = {}
                else:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                manifest = {}
            for step in manifest.get("steps", []):
                step_status = _status_from_event(step.get("status", ""))
                reason = str(step.get("step", ""))
                for script in _script_names_from_command(step.get("command")):
                    update(script, step_status, reason)
                for script in _scripts_from_progress_event(step):
                    update(script, step_status, reason)

        for event in run.events:
            text = f"{event.get('step', '')} {event.get('message', '')}".lower()
            status = _status_from_event(event.get("status", ""))
            if ("final_pipeline" in text or "pipeline" in text) and run.request.analysis_profile != "group_ms_match":
                update("run_final_lcmsms_pipeline.py", status, str(event.get("message", "")))
            if event.get("step") in {"intake", "intake_agent"}:
                update("run_lcmsms_analysis_agent.py", status, str(event.get("message", "")))
            if event.get("step") == "conversion":
                update("convert_raw_dual_route.py", status, str(event.get("message", "")))
            if "knowledge_targets" in text:
                update("target_backsearch_raw_features.py", "已调用", str(event.get("message", "")))

        return states

    @staticmethod
    def _group_stage_states(run: Any, script_states: dict[str, dict[str, str]]) -> dict[str, str]:
        """Translate actual quick-route stages, not the legacy script catalog."""
        states = {module: "等待" for module in ("intake_conversion", "conversion", "feature_extraction", "identity_annotation", "reporting")}
        for module, script in (("intake_conversion", "run_lcmsms_analysis_agent.py"), ("conversion", "convert_raw_dual_route.py")):
            states[module] = {"已完成": "完成", "正在执行": "运行中", "等待检查": "等待检查", "阻塞": "阻塞", "失败": "失败"}.get(script_states.get(script, {}).get("status"), "等待")
        current = None
        for event in run.events:
            if event.get("step") != "group_ms_screening":
                continue
            stage = event.get("stage")
            if stage == "load_libraries":
                current = "identity_annotation"
            elif stage in {"feature_detection", "feature_ms2_linkage"}:
                current = "feature_extraction"
                states["identity_annotation"] = "等待"
            elif stage == "local_ms_matching":
                states["feature_extraction"] = "完成"
                current = "identity_annotation"
            elif stage == "group_results":
                states["feature_extraction"] = states["identity_annotation"] = "完成"
                current = "reporting"
            else:
                continue
            status = event.get("detail_status", event.get("status"))
            states[current] = "失败" if status == "failed" else "阻塞" if status == "blocked" else "运行中"
        if run.status == "complete":
            states = dict.fromkeys(states, "完成")
        if run.artifacts.get('rematch_parent_run_id'):
            for module in ('intake_conversion', 'conversion', 'feature_extraction'):
                states[module] = '复用（未重跑）'
        if current and run.status == "failed":
            states[current] = "失败"
        return states

    def _render_levels(self, script_states: dict[str, dict[str, str]], run: Any | None = None) -> None:
        active_route = None
        if run is not None and run.request.run_mode == "intake_only":
            active_route = {"intake_conversion"}
        elif run is not None and run.request.analysis_profile == "group_ms_match":
            active_route = {"intake_conversion", "conversion", "feature_extraction", "identity_annotation", "reporting"}
        if hasattr(self, "overview_route_label") and run is not None:
            self.overview_route_label.setText(route_summary(run.request.__dict__)[0] + " · 只显示当前路线参与的阶段；未启用步骤不计为完成。")
        module_state: dict[str, list[str]] = {module: [] for module, *_rest in PIPELINE_LEVELS}
        catalog_by_script = {row.get("script", ""): row for row in self.script_panel.catalog_rows}
        module_scripts: dict[str, list[str]] = {module: [] for module, *_rest in PIPELINE_LEVELS}
        for script, state in script_states.items():
            module = {"convert_raw_dual_route.py": "conversion", "extract_openms_feature_table.py": "feature_extraction", "link_feature_table_to_mgf.py": "feature_extraction"}.get(script, catalog_by_script.get(script, {}).get("module", ""))
            if module in module_state:
                module_state[module].append(state.get("status", ""))
                module_scripts[module].append(script)
        finished = 0
        active_modules = 0
        group_states = self._group_stage_states(run, script_states) if run is not None and run.request.analysis_profile == "group_ms_match" and run.request.run_mode != "intake_only" else {}
        for row, (module, _level, _title, _desc) in enumerate(PIPELINE_LEVELS):
            statuses = module_state.get(module, [])
            inactive = active_route is not None and module not in active_route
            if self.stage_table is not None:
                self.stage_table.setRowHidden(row, inactive)
            if inactive:
                state = "未启用"
                next_action = "当前路线不执行"
            elif run is not None and module == "intake_conversion" and (METADATA_BLOCKERS.intersection(run.blockers or []) or run.artifacts.get("metadata_retry_pending") == "true"):
                state = "运行中" if run.artifacts.get("metadata_retry_pending") == "true" else "等待检查" if "metadata_ready_to_continue" in run.blockers else "阻塞"
                next_action = "在上方修改信息／重试本步；核准后继续分析"
                active_modules += 1
            elif module in group_states:
                state = group_states[module]
                next_action = {"完成": "已落地", "等待": "等待前一阶段", "运行中": "当前阶段正在执行", "等待检查": "确认当前阶段后继续", "阻塞": "查看本阶段阻塞原因", "失败": "查看本阶段日志；已完成产物保留"}[state]
                finished += int(state == "完成")
            elif run is not None and run.status == "complete":
                state = "完成"
                next_action = "已落地"
                finished += 1
                active_modules += 1
            elif any(status in {"阻塞", "失败"} for status in statuses):
                state = "阻塞"
                next_action = "查看阻塞原因并选择允许的回退"
                active_modules += 1
            elif any(status == "正在执行" for status in statuses):
                state = "运行中"
                next_action = "等待产物落地并校验"
                active_modules += 1
            elif any(status == "等待检查" for status in statuses):
                state = "等待检查"
                next_action = "查看找峰大图，确认继续或调整参数重跑"
                active_modules += 1
            elif statuses and all(status == "已完成" for status in statuses):
                state = "完成"
                next_action = "已落地"
                finished += 1
                active_modules += 1
            else:
                state = "等待"
                next_action = "等待前一阶段"
            if self.stage_table is not None:
                status_item = QTableWidgetItem(state)
                color = {
                    "完成": "#067647",
                    "运行中": "#0f766e",
                    "等待检查": "#9a4b16",
                    "阻塞": "#b42318",
                    "失败": "#b42318",
                    "等待": "#667085",
                    "未启用": "#98a2b3",
                }[state]
                status_item.setForeground(QColor(color))
                scripts = module_scripts.get(module, [])
                evidence = ", ".join(_script_display_name(script, 28) for script in scripts[:2])
                group_expected = {
                    "identity_annotation": "公共谱库 / 文献MS证据比对（按所选来源）",
                    "reporting": "筛查候选表 / 未匹配原因 / 清单核验",
                } if group_states else {}
                self.stage_table.setItem(row, 1, status_item)
                self.stage_table.setItem(row, 2, QTableWidgetItem(evidence or group_expected.get(module, STAGE_EXPECTED_ARTIFACTS[module])))
                self.stage_table.setItem(row, 3, QTableWidgetItem(next_action))
        enabled_count = sum(1 for module, *_rest in PIPELINE_LEVELS if active_route is None or module in active_route)
        percent = int(finished / max(enabled_count, 1) * 100)
        self.progress.setValue(100 if run is not None and run.status == "complete" else min(99, percent))

    def _render_pulse(self, run: Any, script_states: dict[str, dict[str, str]]) -> None:
        # A terminal run can retain historical "running" script events; the run record is authoritative.
        active = run.status == "running"
        self.pulse.animate(active)
        latest = run.events[-1] if run.events else {}
        status = latest.get("status", run.status)
        step = str(latest.get("step", ""))
        message = str(latest.get("message", run.message or "等待运行"))
        if run.request.analysis_profile == "group_ms_match" and "final_pipeline_failed" in (run.blockers or []):
            group_states = self._group_stage_states(run, script_states)
            failed = next((title for module, _level, title, _desc in PIPELINE_LEVELS if group_states.get(module) == "失败"), "本地筛查")
            message = f"{failed}失败；查看该阶段日志。已完成的入口和转换产物保留，不代表整轮完成。"
        if "blocked_offline_metadata_needs_code" in (run.blockers or []):
            message = "样品信息未标准化；请使用下方修改／重试入口。本步AI许可与完成后补文献分开。"
        if run.request.analysis_profile == 'group_ms_match' and METADATA_BLOCKERS.intersection(run.blockers or []):
            message = '等待确认样品信息：可保留人工输入重试本步，不再依赖AI；未知花色苷不等于不含。'
        if "metadata_ready_to_continue" in (run.blockers or []):
            message = "样品信息检查通过，等待你点击继续分析。"
            status = "needs_user"
        if run.status == "complete":
            head, severity = "\u672c\u8f6e\u5b8c\u6210", "ok"
        elif run.status == "paused_review":
            head, severity = "等待阶段检查", "warn"
        elif status in {"blocked", "failed", "needs_user"}:
            head, severity = "证据链卡住", "bad"
        elif active:
            head, severity = "正在分析", "warn"
        else:
            head, severity = "等待样品", "idle"
        blockers = ", ".join(run.blockers[:3]) if run.blockers else "暂无硬阻塞"
        self.pulse.update_text(head, self._thought(step, message, status), f"证据状态：{blockers}", severity)

    def _thought(self, step: str, message: str, status: str) -> str:
        text = f"{step} {message}".lower()
        if "dad" in text or "pda" in text or "wavelength" in text:
            return "正在按波长生成靶向入口；波长只负责提示类别，最终仍由 MS1、MS2、EIC/PeakView 和闸门裁决。"
        if "feature" in text or "mzmine" in text or "msdial" in text:
            return "正在建立特征表；峰顶、峰面积和峰边界必须来自确定性算法，不能靠 AI 想。"
        if "ms2" in text or "same" in text or "link" in text:
            return "正在判断 MS2 是否落在同一个峰里；前体 m/z、ppm、RT 边界和靠近峰顶都要对上。"
        if "eic" in text or "peakview" in text or "peak" in text:
            return "正在检查 RT 处是否真有峰；没有候选级峰证据就不能进主表。"
        if "sirius" in text or "identity" in text or "library" in text:
            return "正在做候选命名；数据库和文献只给候选，不能替代当前样品证据。"
        if status in {"blocked", "failed", "needs_user", "paused_review"}:
            return f"这里不能硬跑：{message}"
        return message

    def _render_evidence(self, run: Any) -> None:
        quick = run.request.analysis_profile == "group_ms_match"
        env_report = {"edition_label": "所选本地MS筛查路线", "checks": []} if quick else build_environment_report(self.config)
        final_pipeline_dir = self._final_pipeline_dir_for_run(run)
        summary = self._read_reporting_summary(final_pipeline_dir)
        main_rows = summary.get("manuscript_main_tentative")
        supplementary_rows = summary.get("supplementary_review")
        failed = [item for item in env_report.get("checks", []) if item.get("status") == "fail"]
        warned = [item for item in env_report.get("checks", []) if item.get("status") == "warn"]

        if quick:
            try:
                group_summary = json.loads((final_pipeline_dir / "final_pipeline_manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                group_summary = {}
            counters = [group_summary.get(key) for key in ("feature_count", "matched_feature_count", "match_rows")] if isinstance(group_summary, dict) else []
            valid_summary = (
                run.status == "complete" and isinstance(group_summary, dict)
                and group_summary.get("status") == "complete_group_ms_screening"
                and group_summary.get("group_screening_complete") is True
                and group_summary.get("exact_identity_confirmed") is False
                and len(counters) == 3 and all(type(value) is int and value >= 0 for value in counters)
                and counters[1] <= counters[0] and counters[1] <= counters[2]
            )
            conclusion = (f"本地筛查完成：{counters[1]} 个命中特征 / {counters[0]} 个输入特征，{counters[2]} 条候选；非结构确证。"
                          if valid_summary else "本地筛查尚未完成或缺少有效汇总清单；不能报告为鉴定结果。")
            supplementary_rows = None  # The quick route has no legacy manuscript reporting table.
        elif main_rows == 0:
            conclusion = "screening_only: \u4e3b\u8868 0 \u884c\uff0c\u4e0d\u53ef\u4f5c\u4e3a\u786e\u8ba4\u9274\u5b9a\u6216\u8bba\u6587\u4e3b\u7ed3\u679c\u3002"
        elif main_rows is None:
            conclusion = "\u5c1a\u672a\u83b7\u5f97\u53ef\u8bfb\u53d6\u7684\u6700\u7ec8\u62a5\u544a\u6c47\u603b\u3002"
        else:
            conclusion = f"\u4e3b\u8868 {main_rows} \u884c\uff1b\u4ecd\u9700\u6309\u884c\u7ea7\u8bc1\u636e\u590d\u6838\u3002"

        status_label = {
            "complete": "\u5df2\u5b8c\u6210",
            "running": "\u8fd0\u884c\u4e2d",
            "paused_review": "\u7b49\u5f85\u627e\u5cf0\u9636\u6bb5\u68c0\u67e5",
            "blocked": "\u88ab\u963b\u585e",
            "needs_user": "\u7f3a\u5c11\u7528\u6237\u8f93\u5165",
            "failed": "\u5931\u8d25",
            "created": "\u5df2\u521b\u5efa",
        }.get(run.status, str(run.status))
        lines = ["\u7ed3\u8bba", conclusion, "", "\u8fd0\u884c\u72b6\u6001", f"- {status_label}"]
        if supplementary_rows is not None:
            lines.append(f"- \u8865\u5145\u590d\u6838\uff1a{supplementary_rows} \u884c")
        lines.extend(["", "\u73af\u5883\u72b6\u6001", f"- {env_report.get('edition_label', '-')}"])
        if failed:
            lines.extend(f"- \u963b\u585e\uff1a{item.get('label', '-') }" for item in failed[:3])
        if warned:
            lines.extend(f"- \u964d\u7ea7\uff1a{item.get('label', '-') }" for item in warned[:3])
        if quick:
            check_status = run.artifacts.get("environment_report_status", "")
            lines.append("- 当前任务所选路线的入口环境检查已通过" if check_status == "pass_selected_local_route" else "- 所选路线检查记录：" + (check_status or "未检查"))
            lines.append("- 本路线不依赖 MZmine 或 SIRIUS；未配置它们不构成本次阻塞")
        elif not failed and not warned:
            lines.append("- \u5f53\u524d\u73af\u5883\u68c0\u67e5\u65e0\u7ea2\u9ec4\u9879")
        if run.blockers:
            lines.extend(["", "\u672c\u6b21\u963b\u585e"])
            lines.extend(f"- {item}" for item in run.blockers[:5])

        lines.extend(["", "\u5173\u952e\u8bc1\u636e\u6587\u4ef6"])
        evidence_files = (
            ("\u4e25\u683c\u5165\u53e3\u68c0\u67e5", "strict_entry_gate_manifest"),
            ("\u539f\u59cb\u6570\u636e\u8f6c\u6362", "conversion_manifest"),
            ("\u6700\u7ec8\u5ba1\u8ba1 manifest", "final_pipeline_manifest"),
            ("\u4e3b\u8bc1\u636e\u8868", "final_master_evidence_table"),
            ("\u8865\u5145\u590d\u6838\u8868", "supplementary_review"),
        )
        if quick:
            evidence_files = evidence_files[:3] + (("筛查候选证据表", "final_master_evidence_table"), ("候选复核队列", "review_priority_queue"))
        for label, key in evidence_files:
            value = str((run.artifacts or {}).get(key, "") or "")
            lines.append(f"- {label}: {Path(value).name if value and Path(value).is_file() else '\u672a\u4ea7\u751f'}")
        self.evidence_box.setText("\n".join(lines))
        self._refresh_knowledge_tables()

    def _render_final_outputs(self, run: Any) -> None:
        if self.final_output_box is None:
            return
        self._update_result_actions(run)
        if run.request.run_mode == "intake_only":
            self.result_run_label.setText(f"任务 {run.run_id} · 仅入口检查")
            self.result_status_label.setText("入口检查完成" if run.status == "complete" else STATUS_TEXT.get(run.status, run.status))
            self.final_output_box.setText("仅核对入口：未转换、未找峰、未进行库匹配；没有样品鉴定结果。")
            self.result_blocker_box.setText("开始正式分析需要从新建分析选择完整分析任务。")
            for label in self.result_metric_labels.values():
                label.setText("未分析")
            self.result_scope_label.setText("仅入口检查，没有样品鉴定结果。")
            return
        self.result_scope_label.setText("筛查候选，不是结构确证。选中一行查看谱图和来源。")
        if getattr(run.request, "analysis_profile", "full_evidence") == "group_ms_match":
            path = Path(str((run.artifacts or {}).get("final_pipeline_manifest") or Path(run.request.analysis_dir) / "group_ms_pipeline_v1/final_pipeline_manifest.json"))
            manifest = self._read_json_file(path)
            count = int(manifest.get("match_rows", 0) or 0)
            ready = manifest.get("status") == "complete_group_ms_screening" and run.status == "complete"
            self.result_run_label.setText(f"{run.request.plant or Path(run.request.raw_file).stem} · "+{'POS':'正离子','NEG':'负离子'}.get(run.request.polarity,run.request.polarity))
            if run.artifacts.get('rematch_parent_run_id'):
                self.result_run_label.setText(self.result_run_label.text()+' · 仅重新匹配（沿用旧找峰）')
            self.result_run_label.setText(self.result_run_label.text()+' · '+Path(run.request.raw_file).stem if run.request.raw_file else self.result_run_label.text())
            self.result_run_label.setToolTip(f"任务 {run.run_id} · 生成版本 {getattr(run,'app_version','') or '未记录'} · 当前查看 {__version__}")
            self.result_status_label.setText("已完成 · 筛查候选" if ready else STATUS_TEXT.get(run.status, run.status))
            scope = manifest.get('data_scope') or {}
            if scope.get('partial_data'):
                self.result_status_label.setText('部分数据 · 筛查完成' if ready else '部分数据 · ' + STATUS_TEXT.get(run.status, run.status))
                self.result_scope_label.setText(f"部分数据分析：排除{scope['excluded_cycles']}个采集周期、{scope['excluded_spectra']}张谱，保留{scope['retained_spectra']}/{scope['original_spectra']}张。跨缺口特征不参与匹配；未命中不能解释为样品中不存在。")
            self.result_status_label.setStyleSheet("QLabel{background:#fffaeb;color:#b54708;border:1px solid #fedf89;border-radius:4px;padding:4px 8px;font-weight:700;}")
            self.final_output_box.setText(f"课题组筛查：{count} 条候选；匹配数优先排序。每页200条，可翻页核对；导出保留全量，非确证结果。" if ready else "结果尚未完成；请在运行监控中处理进度或阻塞。")
            self.final_output_box.setText(self.final_output_box.text()+f" 结果生成版本：{getattr(run,'app_version','') or '未记录（历史任务）'}；当前查看版本：{__version__}。"+(' 本任务未计算新版质量；可另建任务重新分析，换库匹配不等于重找峰。' if not manifest.get('quality_review') else ''))
            self.final_output_box.setToolTip(self.final_output_box.text())
            if self.result_blocker_box is not None:
                self.result_blocker_box.setText(optical_result_summary(manifest)+' 未执行结构确证；缺失元数据见行级标记。')
            contract=manifest.get('reporting_contract') or {}
            peak_count=int(manifest.get('matched_feature_count',0) or 0)
            recalled=int(contract.get('retraceable_features',0) or 0)
            values = {"features": ("结果峰",peak_count), "same_peak": ("可回查峰",recalled),
                      "literature": ("待核峰",peak_count-recalled), "main": ("证据记录",count)}
            for key, label in self.result_metric_labels.items():
                title, value = values[key]
                label.setText(f"{title}  {value if ready else '-'}")
            if self.result_filter_combo is not None:
                self._set_result_filter_options([
                    '可回查峰','待核峰','全部峰','逐条证据',
                ])
                if self._result_filter_initialized_run_id != run.run_id:
                    with QSignalBlocker(self.result_filter_combo):
                        self.result_filter_combo.setCurrentText('可回查峰' if contract.get('version')==POLICY_VERSION else '全部峰')
                    self._result_filter_initialized_run_id = run.run_id
            self._render_review_priority_preview(run)
            return
        self._set_result_filter_options([
            "论文 MS1+MS2 强匹配", "论文 MS2 部分匹配", "论文自定义阈值粗筛",
            "实验谱库匹配", "算法候选", "未知峰", "全部审计",
        ])
        artifacts = run.artifacts or {}
        output_dir = str(artifacts.get("final_output_dir", "") or "")
        manifest = str(artifacts.get("final_output_pipeline_manifest_json") or artifacts.get("final_pipeline_manifest") or "")
        table_png = str(artifacts.get("final_output_paper_table_png") or artifacts.get("final_table_image") or "")
        table_csv = str(artifacts.get("final_output_paper_table_csv") or artifacts.get("final_table_image_source") or "")
        master_csv = str(artifacts.get("final_output_master_evidence_csv") or artifacts.get("final_master_evidence_table") or "")
        index_path = str(artifacts.get("final_output_index") or "")
        if output_dir and (not table_png or not table_csv or not manifest or not master_csv):
            index_payload = self._read_final_output_index(Path(index_path) if index_path else Path(output_dir) / "final_output_index.json")
            table_png = table_png or index_payload.get("paper_table_png", "")
            table_csv = table_csv or index_payload.get("paper_table_csv", "")
            master_csv = master_csv or index_payload.get("master_evidence_csv", "")
            manifest = manifest or index_payload.get("pipeline_manifest_json", "")
        manifest_status = self._read_manifest_status(Path(manifest)) if manifest else {}
        final_pipeline_dir = self._final_pipeline_dir_for_run(run)
        reporting_summary = self._read_reporting_summary(final_pipeline_dir)
        priority_summary = self._read_review_priority_summary(final_pipeline_dir)
        acquisition_summary = self._read_ms2_acquisition_gap_summary(final_pipeline_dir)
        count_ladder = self._read_count_ladder(final_pipeline_dir)
        literature_matches = self._read_json_file(
            final_pipeline_dir
            / "04a1b_feature_literature_ms_match"
            / "feature_literature_ms_match_summary.json"
        )

        main_rows = reporting_summary.get("manuscript_main_tentative")
        supplementary_rows = reporting_summary.get("supplementary_review")
        created = datetime.fromtimestamp(float(run.created_at)).strftime("%Y-%m-%d %H:%M") if run.created_at else "-"
        if self.result_run_label is not None:
            self.result_run_label.setText(
                f"任务 {run.run_id}  ·  {created}  ·  {run.request.plant or '-'} / "
                f"{run.request.plant_part or '-'} / {run.request.polarity or '-'}"
            )
        screening_only = main_rows == 0 and run.status == "complete"
        if self.result_status_label is not None:
            status_text = "已完成 · 仅筛查" if screening_only else "已完成" if run.status == "complete" else STATUS_TEXT.get(run.status, run.status)
            self.result_status_label.setText(status_text)
            self.result_status_label.setStyleSheet(
                "QLabel{background:#fffaeb;color:#b54708;border-radius:12px;padding:5px 10px;font-weight:800;}"
                if screening_only
                else "QLabel{background:#ecfdf3;color:#067647;border-radius:12px;padding:5px 10px;font-weight:800;}"
            )

        priority_counts = priority_summary.get("manual_review_priority_counts", {})
        band_counts = priority_summary.get("identity_confidence_band_counts", {})
        named_rows = sum(
            count
            for metric, count in count_ladder.items()
            if metric.startswith("assigned_name_level:")
            and metric.split(":", 1)[-1] not in {"unknown_or_broad_family", "unknown_feature"}
        )
        status_counts = literature_matches.get("status_counts", {}) if literature_matches else {}
        literature_strong = int(
            literature_matches.get(
                "strong_matched_feature_count",
                status_counts.get("strong_literature_ms_match", 0),
            )
            or 0
        )
        literature_partial = int(
            literature_matches.get(
                "partial_matched_feature_count",
                status_counts.get("partial_literature_ms_match", 0),
            )
            or 0
        )
        literature_custom_screening = int(
            literature_matches.get(
                "custom_threshold_screening_rows",
                status_counts.get("custom_threshold_literature_screening_only", 0),
            )
            or 0
        )
        if not literature_matches:
            legacy_rows = self._read_review_rows(run, self._review_queue_path(run))
            literature_strong = len(
                {
                    row.get("feature_id") or f"row:{index}"
                    for index, row in enumerate(legacy_rows)
                    if _literature_match_status(row) == "strong_literature_ms_match"
                }
            )
            literature_partial = len(
                {
                    row.get("feature_id") or f"row:{index}"
                    for index, row in enumerate(legacy_rows)
                    if _literature_match_status(row) == "partial_literature_ms_match"
                }
            )
        metric_values = {
            "features": int(count_ladder.get("input_chromatographic_feature_rows", 0) or 0),
            "same_peak": int(count_ladder.get("strict_ms1_ms2_same_peak_pass", 0) or 0),
            "literature": literature_strong,
            "main": int(main_rows or 0),
        }
        metric_titles = {
            "features": "真实色谱峰",
            "same_peak": "同峰 MS1-MS2",
            "literature": "论文强匹配",
            "main": "可报告候选",
        }
        for key, label in self.result_metric_labels.items():
            label.setText(f"{metric_titles[key]}  {metric_values[key]}")

        if self.result_filter_combo is not None and self._result_filter_initialized_run_id != run.run_id:
            best_filter = (
                "论文 MS1+MS2 强匹配"
                if literature_strong > 0
                else "论文 MS2 部分匹配"
                if literature_partial > 0
                else "论文自定义阈值粗筛"
                if literature_custom_screening > 0
                else "实验谱库匹配"
                if int(band_counts.get("high", 0) or 0) > 0
                else "全部审计"
            )
            self._result_filter_initialized_run_id = run.run_id
            with QSignalBlocker(self.result_filter_combo):
                self.result_filter_combo.setCurrentText(best_filter)
        eic_summary = self._read_json_file(
            final_pipeline_dir / "01c_targeted_eic_peak_evidence" / "eic_images_and_audit" / "eic_peak_image_summary.json"
        )
        eic_processed = int(eic_summary.get("features_processed", 0) or 0)
        local_peak_counts = eic_summary.get("local_peak_status_counts", {})
        local_peak_pass = int(local_peak_counts.get("local_peak_pass", 0) or 0)
        lines: list[str] = []
        if main_rows == 0:
            lines.append("分析完成：当前没有候选通过论文主表门，结果保留在分级复核表中。")
        elif main_rows is not None:
            lines.append(f"分析完成：论文主表 {main_rows} 行，补充复核 {int(supplementary_rows or 0)} 行。")
        evidence_line = (
            f"严格同峰 {metric_values['same_peak']}；论文 MS1+MS2 强匹配 {literature_strong}；"
            f"部分匹配待复核 {literature_partial}；自定义阈值粗筛 {literature_custom_screening}。"
        )
        if eic_processed:
            evidence_line += f" EIC回写 {eic_processed} 行，局部峰通过 {local_peak_pass} 行。"
        else:
            evidence_line += " 候选级EIC尚未进入最终分级。"
        lines.append(evidence_line)
        literature_union = self._read_json_file(
            final_pipeline_dir
            / "04a1a_literature_ms_evidence_union"
            / "literature_ms_evidence_union_manifest.json"
        )

        if literature_union:
            literature_line = (
                f"文献库已接入：公开 {int(literature_union.get('bundled_rows_in_union', 0) or 0)} 行 + "
                f"私有 {int(literature_union.get('private_rows_in_union', 0) or 0)} 行 = "
                f"{int(literature_union.get('total_union_rows', 0) or 0)} 行。"
            )
            if literature_matches:
                literature_line += (
                    f" 当前数据命中特征 {int(literature_matches.get('matched_feature_count', 0) or 0)} 个，"
                    f"形成 {int(literature_matches.get('match_rows', 0) or 0)} 条文献匹配。"
                )
            lines.append(literature_line)
        if manifest_status:
            blockers = manifest_status.get("blockers", [])
            if blockers:
                lines.append(f"Manifest 阻塞：{'; '.join(blockers[:4])}")
        visible_run_blockers = [
            str(item)
            for item in run.blockers
            if not (
                run.status == "complete"
                and str(item).startswith(("dad_route:blocked_missing_input", "dad_route:not_used_optional"))
            )
        ]
        if visible_run_blockers:
            lines.append(f"运行阻塞：{'; '.join(visible_run_blockers[:4])}")
        full_output_text = "\n".join(lines)
        self.final_output_box.setText(lines[0] if lines else "分析完成。")
        self.final_output_box.setToolTip(full_output_text)
        self.final_output_box.setStyleSheet(
            "QLabel{background:#fff7ed;color:#9a3412;border:1px solid #fed7aa;border-radius:4px;"
            "padding:4px 8px;font-size:10px;font-weight:700;}"
            if main_rows == 0
            else "QLabel{background:#ecfdf3;color:#065f46;border:1px solid #a7f3d0;border-radius:4px;"
            "padding:4px 8px;font-size:10px;font-weight:700;}"
        )
        if self.result_blocker_box is not None:
            gaps: list[str] = []
            library_manifest = self._read_json_file(
                final_pipeline_dir / "01e_public_msms_library_matching" / "public_library_match_manifest.json"
            )
            if library_manifest.get("status") == "blocked_missing_input":
                gaps.append("实验 MS/MS 谱库未配置")
            identity_policy = self._read_json_file(
                self.config.skill_dir / "resources" / "identity_release_policy_v1.json"
            )
            if not (
                identity_policy.get("thresholds_frozen") is True
                and identity_policy.get("exact_name_promotion_enabled") is True
            ):
                release_gate = identity_policy.get("release_gate") or {}
                observed = release_gate.get("observed_blind_recall", "-")
                required = release_gate.get("minimum_recall", "-")
                gaps.append(f"公共谱库具体命名未放行（盲测召回 {observed}，门槛 {required}）；仅显示结构/异构体候选")
            human_summary = self._read_json_file(
                final_pipeline_dir / "06b_human_like_candidate_review" / "human_like_candidate_review_summary.json"
            )
            if human_summary and not human_summary.get("standards_available", False):
                gaps.append("无标准品，不能达到 Level 1")
            if human_summary and not human_summary.get("blank_qc_available", False):
                gaps.append("无 blank/QC，不声明背景排除和重复性")
            if not str(getattr(run.request, "dad_chromatogram", "") or getattr(run.request, "dad_pda", "")).strip():
                gaps.append("无 DAD/PDA，不提供实测 UV 波长证据")
            if not eic_processed:
                gaps.append("候选级 EIC 未进入最终分级")
            full_gap_text = "证据缺口：" + " · ".join(gaps) if gaps else "证据缺口：无全局阻断，继续查看行级证据。"
            short_gap_text = (
                f"证据缺口：{gaps[0]}" + (f"；另 {len(gaps) - 1} 项" if len(gaps) > 1 else "")
                if gaps
                else full_gap_text
            )
            self.result_blocker_box.setText(short_gap_text)
            self.result_blocker_box.setToolTip(full_gap_text)
        self._render_review_priority_preview(run)

    def _read_json_file(self, path: Path) -> dict[str, Any]:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _final_pipeline_dir_for_run(self, run: Any) -> Path:
        """Resolve the current run's pipeline directory from its artifacts.

        Runs created by older builds used ``final_pipeline_v1`` while review
        and benchmark runs use versioned sibling directories. The artifact
        ledger is authoritative; the default path is only a compatibility
        fallback.
        """
        artifacts = run.artifacts if isinstance(getattr(run, "artifacts", None), dict) else {}
        for key in (
            "final_pipeline_manifest",
            "final_output_pipeline_manifest_json",
            "final_master_evidence_table",
            "final_output_master_evidence_csv",
            "review_priority_queue",
        ):
            value = str(artifacts.get(key) or "").strip()
            if not value:
                continue
            path = Path(value)
            if not path.is_file():
                continue
            if path.name == "review_priority_queue.csv":
                return path.parent.parent
            return path.parent
        analysis_dir = Path(str(getattr(run.request, "analysis_dir", "") or ""))
        default = analysis_dir / "final_pipeline_v1"
        if default.is_dir():
            return default
        candidates = sorted(
            (path.parent for path in analysis_dir.glob("*/final_pipeline_manifest.json")),
            key=lambda path: path.stat().st_mtime if path.exists() else 0.0,
            reverse=True,
        )
        return candidates[0] if candidates else default

    def _read_count_ladder(self, final_pipeline_dir: Path) -> dict[str, int]:
        path = final_pipeline_dir / "final_count_ladder.csv"
        result: dict[str, int] = {}
        for row in _read_csv(path) if path.exists() else []:
            try:
                result[str(row.get("metric", ""))] = int(float(row.get("count", "0") or 0))
            except (TypeError, ValueError):
                continue
        return result

    def _read_review_priority_summary(self, final_pipeline_dir: Path) -> dict[str, Any]:
        path = final_pipeline_dir / "08b_review_priority_queue" / "review_priority_summary.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _read_ms2_acquisition_gap_summary(self, final_pipeline_dir: Path) -> dict[str, Any]:
        path = final_pipeline_dir / "01a1_ms2_acquisition_gap" / "ms2_acquisition_gap_summary.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _schedule_result_search(self, _text: str = "") -> None:
        self._result_search_timer.start()

    def _set_result_filter_options(self, options: list[str]) -> None:
        combo = self.result_filter_combo
        if combo is None or [combo.itemText(index) for index in range(combo.count())] == options:
            return
        selected = combo.currentText()
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItems(options)
            if selected in options:
                combo.setCurrentText(selected)

    def _refresh_result_filter(self, _text: str = "") -> None:
        self._result_search_timer.stop()
        if not self.selected_run_id:
            return
        try:
            run = self.agent.load_run(self.selected_run_id)
        except (FileNotFoundError, json.JSONDecodeError):
            return
        self._render_review_priority_preview(run)

    def _change_result_page(self, delta: int) -> None:
        self._result_page = max(0, min(self._result_page + delta, self._result_page_count - 1))
        self._review_preview_signature = None
        self._refresh_result_filter()

    def _render_selected_result_evidence(self) -> None:
        table = self.final_preview_table
        detail = self.result_evidence_detail
        item = table.item(table.currentRow(), 0) if table is not None and table.currentRow() >= 0 else None
        row = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        chooser=getattr(self,'result_peak_candidate_combo',None)
        if isinstance(row,dict) and '_peak_members' in row:
            group=row
            signature=(self.selected_run_id,group.get('feature_id'),tuple(r.get('candidate_id') for r in group['_peak_members']))
            if getattr(self,'_peak_candidate_signature',None)!=signature:
                self._peak_candidate_signature=signature
                blocker=QSignalBlocker(chooser)
                chooser.clear();chooser.addItem('选择候选名称 / 参考证据',userData=None)
                for member in group['_peak_members']:
                    source='谱库' if member.get('match_source')=='public' else '文献'
                    ref=str(member.get('reference_id') or '')
                    chooser.addItem(f"{member.get('candidate_name') or '未命名'} · {source} · {ref[:28]}",userData=dict(member))
                chooser.setCurrentIndex(0);blocker.unblock()
            chooser.show()
            row=chooser.currentData()
            if not isinstance(row,dict):
                self.result_candidate_header.setText(f"{group.get('feature_id')} · {group.get('_peak_name_count')}个候选名称\n选择一条证据后查看比对、接受或排除")
                self.result_provenance_detail.setText('候选名称：\n'+'\n'.join(group.get('_peak_names',[])[:8]))
                self.result_spectrum_detail.setText(f"原始文件：{group.get('raw_file') or '历史结果未记录完整来源'}\n实测 m/z：{group.get('precursor_mz')}\n算法 RT：{group.get('rt_min')} min\nMS2 RT：{group.get('ms2_rt_min') or '未记录'} min\n原始MS2扫描：{group.get('ms2_scan_id') or '未记录'}\n\n请从上方选择具体候选证据。")
                self.result_evidence_detail.setText('本峰的数值证据按候选展开；主表不再重复列出每个参考来源。')
                self.result_manual_decision_label.setText('先选择具体候选，再记录人工判断')
                for button in (self.result_accept_button,self.result_exclude_button,self.result_evidence_doi_button,self.result_audit_button):button.setEnabled(False)
                self._selected_result_doi_url=''
                for plot in (self.result_eic_plot,self.result_ms1_plot,self.result_ms2_plot):plot.clear()
                return
        elif chooser is not None:
            chooser.hide();self._peak_candidate_signature=None
        for button in (getattr(self, "result_accept_button", None), getattr(self, "result_exclude_button", None)):
            if button is not None:
                button.setEnabled(isinstance(row, dict) and bool(self.selected_run_id))
                button.setToolTip("保存本次人工候选决定，不等于标准品确证。" if isinstance(row, dict) else "先选择一条候选，再记录人工判断。")
        if hasattr(self, "result_audit_button"):
            self.result_audit_button.setEnabled(isinstance(row, dict))
            flags = str(row.get('review_flags') or '') if isinstance(row, dict) else ''
            count = len([flag for flag in flags.split(';') if flag.strip()])
            self.result_audit_button.setText(f"复核事项 {count}" if count else "复核事项")
            self.result_audit_button.setToolTip("查看行级复核标记及本次分析的证据限制。")
        if table is None or detail is None or not isinstance(row, dict):
            self._selected_result_doi_url = ""
            if self.result_evidence_doi_button is not None:
                self.result_evidence_doi_button.setEnabled(False)
            if self.result_candidate_header is not None:
                self.result_candidate_header.setText("未选择候选")
                self.result_candidate_header.setToolTip("")
            if self.result_manual_decision_label is not None:
                self.result_manual_decision_label.setText("人工判断：未选择候选")
            for label in (self.result_evidence_detail, self.result_spectrum_detail, self.result_provenance_detail):
                if label is not None:
                    label.setText("选择一条候选后查看对应证据。")
            for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
                if plot is not None:
                    plot.clear()
            return
        if row.get("screening_status") in GROUP_SCREENING_STATUSES:
            if self.result_feature_list is not None and not self._syncing_result_selection:
                self._syncing_result_selection=True
                try:
                    for i in range(self.result_feature_list.count()):
                        stored=self.result_feature_list.item(i).data(Qt.ItemDataRole.UserRole)
                        if isinstance(stored,dict) and stored.get('feature_id')==row.get('feature_id'):
                            self.result_feature_list.setCurrentRow(i);break
                finally:self._syncing_result_selection=False
            self._render_group_match_detail(row)
            return
        if self.result_feature_list is not None and not self._syncing_result_selection:
            self._syncing_result_selection = True
            try:
                self.result_feature_list.setCurrentRow(table.currentRow())
            finally:
                self._syncing_result_selection = False
        for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
            if plot is not None:
                plot.set_result_row(row)
        doi = str(row.get("substance_literature_doi", "") or "").strip()
        doi_url = _literature_doi_url(row)
        self._selected_result_doi_url = doi_url
        if self.result_evidence_doi_button is not None:
            self.result_evidence_doi_button.setEnabled(bool(doi_url))

        current_ms2 = _format_ms2_fragments(row) or "未获取可显示碎片"
        feature_id = str(row.get("feature_id", "") or "-")
        decision = decision_for(self._read_manual_identity_decisions(),row).get('decision','')
        if self.result_manual_decision_label is not None:
            decision_text = {
                "accepted": "已接受，允许进入活性预测",
                "excluded": "已排除，不进入下游",
            }.get(decision, "未处理")
            self.result_manual_decision_label.setText(f"人工决策：{decision_text}")
        rt = str(row.get("rt_min", "") or row.get("peak_feature_rt", "") or "-")
        precursor = str(row.get("precursor_mz", "") or row.get("peak_feature_mz", "") or "-")
        literature_candidate = str(
            row.get("substance_literature_tentative_name")
            or row.get("substance_literature_candidate")
            or "-"
        )
        if self.result_candidate_header is not None:
            candidate_name = _clean_source_text(_result_candidate_name(row))
            formula = _clean_source_text(
                row.get("substance_literature_formula")
                or row.get("formula")
                or row.get("molecular_formula")
                or row.get("sirius_formula")
                or "未提供分子式"
            )
            adduct = _clean_source_text(
                row.get("substance_literature_adduct")
                or row.get("adduct")
                or row.get("peak_adduct")
                or "未报告加合物"
            )
            header_text = (
                f"{_short_text(candidate_name, 72).replace(' | ', chr(10))}\n"
                f"{formula} · {adduct} · m/z {precursor} · RT {rt} min"
            )
            self.result_candidate_header.setText(
                header_text
            )
            self.result_candidate_header.setToolTip(
                f"{candidate_name}\n{formula} · {adduct} · m/z {precursor} · RT {rt} min"
            )
        literature_precursor = str(row.get("substance_literature_reference_precursor_mz", "") or "-")
        matched_fragments = str(row.get("substance_literature_matched_fragments", "") or "-")
        reference_fragments = str(row.get("substance_literature_reference_fragments", "") or "-")
        theoretical_mass = theoretical_precursor_evidence(row)
        literature_difference = literature_precursor_difference(row)
        if theoretical_mass.get("status") == "calculated":
            theoretical_line = (
                f"理论m/z {float(theoretical_mass['theoretical_mz']):.6f} · "
                f"质量误差 {float(theoretical_mass['ppm_error']):+.2f} ppm"
            )
        else:
            theoretical_line = "理论质量误差：不可计算（缺少可靠分子式或加合物）"
        if literature_difference is not None:
            literature_difference_line = (
                f"论文前体差 {literature_difference['ppm_difference']:+.2f} ppm"
            )
        else:
            literature_difference_line = "论文前体差：不可计算"
        coverage = str(row.get("substance_literature_fragment_coverage", "") or "-")
        ms1_mode = str(row.get("substance_literature_ms1_match_mode", "") or "-")
        ms1_value = str(row.get("substance_literature_ms1_match_value", "") or "-")
        ms2_mode = str(row.get("substance_literature_ms2_match_mode", "") or "-")
        ms2_value = str(row.get("substance_literature_ms2_match_value", "") or "-")
        mode_labels = {
            "ppm": "严格 ppm",
            "da": "严格 Da",
            "decimal_places": "小数位相同（粗筛）",
            "leading_three": "前三位有效数字（粗筛）",
        }
        status_labels = {
            "strong_literature_ms_match": "文献MS1通过严格ppm，极性一致，至少两个MS2碎片且覆盖率达标",
            "partial_literature_ms_match": "文献MS1通过严格ppm，但仅一个或低覆盖MS2碎片",
            "literature_ms1_floor_rescue_review": "文献MS1仅落入绝对Da边界，未通过严格ppm",
            "literature_ms_match_polarity_unreported_review": "文献未报告极性，需复核",
            "literature_ms_match_medium_precision_review": "文献前体精度一般，需复核",
            "literature_ms_match_low_precision_screening_only": "文献前体精度低，仅供筛查",
            "custom_threshold_literature_screening_only": "自定义阈值粗筛：至少两个MS2碎片且论文碎片覆盖率达标，不属于强匹配",
            "custom_threshold_single_fragment_review": "自定义阈值仅匹配一个MS2碎片，单独复核",
            "custom_threshold_precursor_only_review": "自定义阈值仅匹配MS1，不能支持名称",
            "custom_threshold_missing_traceable_doi_review": "自定义阈值候选缺少可追溯DOI",
        }
        compact_status_labels = {
            "strong_literature_ms_match": "强文献匹配：MS1、极性、至少两个MS2及覆盖率均通过。",
            "partial_literature_ms_match": "部分文献匹配：MS1通过，但MS2数量或覆盖率不足。",
            "literature_ms1_floor_rescue_review": "边界候选：MS1仅通过绝对Da范围，未通过严格ppm。",
            "literature_ms_match_polarity_unreported_review": "待复核：论文未报告离子极性。",
            "literature_ms_match_medium_precision_review": "待复核：论文前体精度不足。",
            "literature_ms_match_low_precision_screening_only": "仅供筛查：论文前体精度过低。",
            "custom_threshold_literature_screening_only": "自定义阈值粗筛：MS2数量和覆盖率通过，但不属于强匹配。",
            "custom_threshold_single_fragment_review": "自定义阈值粗筛：仅匹配一个MS2碎片。",
            "custom_threshold_precursor_only_review": "自定义阈值粗筛：仅MS1通过，不能支持具体名称。",
            "custom_threshold_missing_traceable_doi_review": "自定义阈值粗筛：缺少可追溯DOI。",
        }
        relation_labels = {
            "agreement": "算法候选与文献候选一致",
            "partial_agreement": "算法候选与文献候选部分一致",
            "conflict_or_not_comparable": "算法候选与文献候选冲突或不可直接比较",
        }
        status = str(row.get("substance_literature_match_status", "") or "")
        relation = str(row.get("substance_literature_name_relation", "") or "")
        source_location = _clean_source_text(row.get("substance_literature_source_location", "") or "-")
        source_title = _clean_source_text(row.get("substance_literature_title", "") or "-")
        scope = str(row.get("substance_literature_distribution_scope", "") or "")
        scope_label = "本机私有文献证据，不进入安装包" if scope == "user_private_local_only" else "可分发公开证据或未声明范围"
        if self.result_spectrum_detail is not None:
            spectrum_text = (
                f"Feature：{feature_id}\n"
                f"RT {rt} min · 前体 {precursor} m/z\n"
                f"{theoretical_line}\n"
                f"{literature_difference_line}\n"
                f"样品MS2：{_short_text(current_ms2, 86)}\n"
                f"论文MS2：{_short_text(reference_fragments, 86)}\n"
                f"共有碎片：{_short_text(matched_fragments, 72)} · 覆盖 {coverage}"
            )
            self.result_spectrum_detail.setText(spectrum_text)
            self.result_spectrum_detail.setToolTip(
                f"Feature：{feature_id}\nRT：{rt} min\n当前前体：{precursor} m/z\n"
                f"{theoretical_line}\n{literature_difference_line}\n"
                f"当前MS2：{current_ms2}\n论文前体：{literature_precursor} m/z\n"
                f"论文MS2：{reference_fragments}\n匹配碎片：{matched_fragments}\n碎片覆盖率：{coverage}"
            )
        if self.result_provenance_detail is not None:
            provenance_text = (
                f"论文：{_short_text(source_title, 92)}\n"
                f"DOI：{doi or '无可追溯DOI'}\n"
                f"位置：{_short_text(source_location, 78)}\n"
                f"范围：{scope_label}"
            )
            self.result_provenance_detail.setText(provenance_text)
            self.result_provenance_detail.setToolTip(
                f"候选名称：{literature_candidate}\n论文：{source_title}\nDOI：{doi or '无可追溯DOI'}\n"
                f"来源位置：{source_location}\n证据用途：候选排序与人工复核\n分发范围：{scope_label}"
            )
        if not doi:
            detail_text = "未形成可追溯论文匹配。\n缺口：前体、极性、MS2碎片或DOI未同时通过门控。"
            detail.setText(detail_text)
            detail.setToolTip(
                f"当前样品：Feature {feature_id} · RT {rt} · MS1 {precursor}\n当前MS2：{current_ms2}\n\n{detail_text}"
            )
            return
        status_text = status_labels.get(status, status or "-")
        compact_status_text = compact_status_labels.get(status, status_text)
        relation_text = relation_labels.get(relation, relation or "-")
        detail_text = (
            f"{compact_status_text}\n"
            f"MS1：样品 {precursor} · 文献MS1 {literature_precursor}\n"
            f"{theoretical_line}\n"
            f"{literature_difference_line}\n"
            f"MS2：{_short_text(matched_fragments, 62)} · 覆盖 {coverage}\n"
            f"名称关系：{relation_text}\n"
            f"来源：{_short_text(source_title, 58)}\n"
            f"DOI：{doi}\n"
            f"范围：{scope_label}\n"
            "限制：论文匹配不是标准品确认。"
        )
        detail.setText(detail_text)
        detail.setToolTip(
            f"当前样品：Feature {feature_id} · RT {rt} · MS1 {precursor}\n当前MS2：{current_ms2}\n\n"
            f"文献候选：{literature_candidate} · 文献MS1 {literature_precursor}\n"
            f"{theoretical_line}\n{literature_difference_line}\n"
            f"匹配碎片：{matched_fragments}\n文献MS2：{reference_fragments}\n"
            f"本次规则：MS1 {mode_labels.get(ms1_mode, ms1_mode)}={ms1_value}；"
            f"MS2 {mode_labels.get(ms2_mode, ms2_mode)}={ms2_value}；碎片覆盖率 {coverage}\n"
            f"匹配结论：{status_text}；{relation_text}\n\n来源：{source_title}\n"
            f"DOI：{doi} · 位置：{source_location}\n使用范围：{scope_label}\n"
            "证据边界：论文匹配支持候选排序，不替代当前样品同峰证据，也不等于标准品确认。"
        )

    def _handle_result_table_click(self, row_index: int, column_index: int) -> None:
        if column_index != 5 or self.final_preview_table is None:
            return
        item = self.final_preview_table.item(row_index, column_index)
        url = str(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else ""
        if url:
            self._open_result_url(url)

    def _open_result_url(self, url: str) -> None:
        if not url:
            self._toast("没有 DOI", "当前候选没有可打开的文献链接。", error=True)
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            self._toast("打开 DOI 失败", url, error=True)

    def _open_selected_result_doi(self) -> None:
        self._open_result_url(self._selected_result_doi_url)

    def _manual_identity_decisions_path(self) -> Path | None:
        if not self.selected_run_id:
            return None
        return self.agent.run_dir(self.selected_run_id) / "manual_identity_decisions.json"

    def _read_manual_identity_decisions(self) -> dict[str, dict[str, str]]:
        path = self._manual_identity_decisions_path()
        if path is None or not path.exists():
            return {}
        try:
            return read_decisions(path,self.selected_run_id)
        except (OSError, json.JSONDecodeError):
            return {}
        except ValueError as exc:
            self._toast('人工判断读取失败',str(exc),error=True)
            return {}

    def _select_peak_candidate(self, _index: int) -> None:
        self._render_selected_result_evidence()

    def _set_selected_result_decision(self, decision: str) -> None:
        table = self.final_preview_table
        if table is None or table.currentRow() < 0 or decision not in {"accepted", "excluded"}:
            self._toast("未选择候选", "请先在结果表中选择一行。", error=True)
            return
        item = table.item(table.currentRow(), 0)
        row = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if isinstance(row,dict) and '_peak_members' in row:
            row=self.result_peak_candidate_combo.currentData()
            if not isinstance(row,dict):
                self._toast('先选择候选','从详情面板选择具体名称及参考证据，再记录判断。',error=True)
                return
        if not isinstance(row, dict):
            return
        feature_id = str(row.get("feature_id", "") or "").strip()
        path = self._manual_identity_decisions_path()
        if not feature_id or path is None:
            self._toast("无法记录决策", "当前候选缺少稳定feature_id。", error=True)
            return
        try:
            save_decision(path,self.selected_run_id,row,decision)
        except (OSError,ValueError,RuntimeError) as exc:
            self._toast('人工判断未保存',str(exc),error=True)
            return
        if self.result_manual_decision_label is not None:
            label = "已接受，允许进入活性预测" if decision == "accepted" else "已排除，不进入下游"
            self.result_manual_decision_label.setText(f"人工决策：{label}")
        self._review_preview_signature = None
        self._refresh_result_filter()
        self._toast("人工决策已保存", "该决策只控制下游候选，不会提高MS身份等级。")

    def _review_queue_path(self, run: Any) -> Path:
        artifacts = run.artifacts or {}
        for key in ("final_output_review_priority_queue_csv", "review_priority_queue"):
            value = str(artifacts.get(key) or "")
            if value and Path(value).is_file():
                return Path(value)
        return self._final_pipeline_dir_for_run(run) / "08b_review_priority_queue" / "review_priority_queue.csv"

    def _review_file_signature(self, run: Any, path: Path) -> tuple[Any, ...] | None:
        try:
            stat = path.stat()
        except OSError:
            return None
        return (run.run_id, str(path.resolve()), stat.st_mtime_ns, stat.st_size)

    def _read_review_rows(self, run: Any, path: Path) -> list[dict[str, str]] | ReviewRowFile:
        signature = self._review_file_signature(run, path)
        if signature is None:
            self._review_rows_signature = None
            self._review_rows_cache = []
            return []
        if signature != self._review_rows_signature:
            rows = ReviewRowFile(path) if signature[-1] > 4 * 1024 ** 2 else _read_csv(path)
            # A writer may replace the table during a read. Do not keep such a
            # snapshot as a valid cache for the next UI refresh.
            self._review_rows_signature = signature if self._review_file_signature(run, path) == signature else None
            self._review_rows_cache = rows
        return self._review_rows_cache

    def _render_review_priority_preview(self, run: Any) -> None:
        table = self.final_preview_table
        if table is None:
            return
        queue_path = self._review_queue_path(run)
        file_signature = self._review_file_signature(run, queue_path)
        if file_signature is None:
            self._review_preview_signature = None
            self._review_rows_signature = None
            self._review_rows_cache = []
            table.setRowCount(0)
            if self.result_feature_list is not None:
                self.result_feature_list.clear()
            for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
                if plot is not None:
                    plot.clear()
            self._selected_result_doi_url = ""
            if self.result_evidence_doi_button is not None:
                self.result_evidence_doi_button.setEnabled(False)
            if self.result_evidence_detail is not None:
                self.result_evidence_detail.setText("当前任务没有可读取的复核表。")
            self.result_preview_count_label.setText("没有可读取的候选表")
            if run.status == 'complete':
                self.result_status_label.setText('结果文件缺失或不可访问')
                self.result_scope_label.setText('任务记录显示已完成，但候选表不可读取；请检查存储设备或恢复文件，不要重跑覆盖。')
            self._render_selected_result_evidence()
            self._render_activity_candidates([])
            return
        selected_filter = (
            self.result_filter_combo.currentText()
            if self.result_filter_combo is not None
            else "论文 MS1+MS2 强匹配"
        )
        group_screening=getattr(run.request,'analysis_profile','full_evidence')=='group_ms_match'
        grouped_view=group_screening and selected_filter in {'可回查峰','待核峰','全部峰'}
        advanced=getattr(self,'result_evidence_filter_combo',None)
        if advanced is not None:advanced.setVisible(group_screening and selected_filter=='逐条证据')
        effective_filter=advanced.currentText() if advanced is not None and group_screening and selected_filter=='逐条证据' else selected_filter
        search = self.result_search_input.text().strip().lower() if self.result_search_input is not None else ""
        query = (*file_signature, selected_filter, effective_filter, search)
        if query != self._result_query:
            self._result_page = 0
            self._result_query = query
        preview_signature = (*query, self._result_page)
        if preview_signature == self._review_preview_signature:
            return
        selected_item = table.item(table.currentRow(), 0) if table.currentRow() >= 0 else None
        selected_row = (
            selected_item.data(Qt.ItemDataRole.UserRole)
            if selected_item is not None and self._review_rows_signature is not None
            and self._review_rows_signature[0] == run.run_id else None
        )
        all_rows = self._read_review_rows(run, queue_path)
        group_screening = getattr(run.request, "analysis_profile", "full_evidence") == "group_ms_match"
        table.setHorizontalHeaderLabels(['峰 / 暂定名称','RT / min','实测 m/z','状态','候选名称数','证据记录数'] if grouped_view else
            ["参考候选（非确证）", "RT / min", "MS1 m/z · 误差", "MS2 匹配 · 误差", "来源 · 支持等级", "论文 DOI"] if group_screening else ["候选名称", "RT / min", "前体 m/z", "MS2碎片", "证据状态", "DOI"])
        displayed_rows=all_rows
        if grouped_view:
            decisions=self._read_manual_identity_decisions()
            displayed_rows=group_review_peaks(all_rows,selected_filter,
                lambda r:is_retraceable({**r,'manual_review_decision':decision_for(decisions,r).get('decision','')}),
                search,('feature_id','rt_min','eic_apex_rt_min','ms2_rt_min','precursor_mz','candidate_name','doi','article_title','reference_id'))
        rows, filtered_count = preview_rows(
            displayed_rows, (lambda row:True) if grouped_view else (lambda row:_result_filter_accepts(row,effective_filter)), '' if grouped_view else search, (
                        "feature_id",
                        "rt_min",
                        "precursor_mz",
                        "peak_feature_mz",
                        "substance_literature_tentative_name",
                        "substance_literature_candidate",
                        "substance_literature_doi",
                        "independent_identity_name",
                        "assigned_conservative_name",
                        "human_like_conservative_name",
                        "candidate_name", "doi", "article_title", "reference_id",
                    ), offset=self._result_page * 200)
        self._result_page_count = max(1, (filtered_count + 199) // 200)
        missing_quality=sum(not r.get('quality_status') for r in all_rows) if effective_filter in {'仅质量复核合格','旧版未计算质量'} else 0
        missing_note=f' · 旧版未计算质量 {missing_quality} 条；不是0分或不合格，需新建任务补算' if missing_quality else ''
        unit='个峰' if grouped_view else '条证据'
        self.result_preview_count_label.setText(f"显示 {len(rows)} / {filtered_count} {unit}" + missing_note + (" · 当前筛选无结果，可切换筛选或清空搜索" if not rows and not missing_quality else ""))
        if grouped_view:self.result_scope_label.setText('每个峰一行。选中后展开候选；名称仍需依据证据核对。')
        self.result_preview_count_label.setToolTip("当前搜索和筛选下的数量；可翻页核对全部候选，导出保留全量。")
        if hasattr(self, 'result_page_label'):
            self.result_page_label.setText(f"第 {self._result_page + 1} / {self._result_page_count} 页 · 每页200条")
            self.result_previous_page.setEnabled(self._result_page > 0)
            self.result_next_page.setEnabled(self._result_page + 1 < self._result_page_count)
        self._review_preview_signature = preview_signature
        table_signal_blocker = QSignalBlocker(table)
        list_signal_blocker = QSignalBlocker(self.result_feature_list) if self.result_feature_list is not None else None
        table.setRowCount(0)
        if self.result_feature_list is not None:
            self.result_feature_list.clear()
        self._selected_result_doi_url = ""
        if self.result_evidence_doi_button is not None:
            self.result_evidence_doi_button.setEnabled(False)
        if self.result_evidence_detail is not None:
            self.result_evidence_detail.setText("选择结果行查看当前样品与论文逐项匹配证据。")
        if self.result_spectrum_detail is not None:
            self.result_spectrum_detail.setText("选择结果行后显示前体m/z、当前MS2碎片、论文碎片和匹配碎片。")
        if self.result_provenance_detail is not None:
            self.result_provenance_detail.setText("选择结果行后显示DOI、原始表格/页码、证据用途和分发范围。")
        if self.result_candidate_header is not None:
            self.result_candidate_header.setText("选择候选后显示名称、分子式和前体信息")
        for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
            if plot is not None:
                plot.clear()
        table.setUpdatesEnabled(False)
        table.setRowCount(len(rows))

        evidence_labels = {
            "strong_literature_ms_match": "论文 MS1+MS2 强匹配",
            "partial_literature_ms_match": "一个或低覆盖 MS2 碎片，待复核",
            "literature_ms1_floor_rescue_review": "MS1 未通过严格 ppm",
            "literature_ms_match_polarity_unreported_review": "文献极性未报告",
            "literature_ms_match_medium_precision_review": "文献 MS1 精度不足",
            "literature_ms_match_low_precision_screening_only": "仅供筛查",
            "custom_threshold_literature_screening_only": "论文自定义阈值粗筛（非强匹配）",
            "custom_threshold_single_fragment_review": "自定义阈值单碎片复核",
            "custom_threshold_precursor_only_review": "自定义阈值仅MS1复核",
            "custom_threshold_missing_traceable_doi_review": "粗筛缺少可追溯DOI",
        }
        feature_list_rows={}
        for row_index, row in enumerate(rows):
            if group_screening:
                table.setRowHeight(row_index, 48)
            literature_status = _literature_match_status(row)
            candidate_name = _result_candidate_name(row)
            try:
                rt_text = f"{float(row.get('rt_min', row.get('peak_feature_rt', ''))):.3f}"
            except (TypeError, ValueError):
                rt_text = str(row.get("rt_min", row.get("peak_feature_rt", "-")) or "-")
            try:
                precursor_text = f"{float(row.get('precursor_mz', row.get('peak_feature_mz', ''))):.5f}"
            except (TypeError, ValueError):
                precursor_text = str(row.get("precursor_mz", row.get("peak_feature_mz", "-")) or "-")

            if self.result_feature_list is not None and (not group_screening or row.get('feature_id') not in feature_list_rows):
                feature_id = str(row.get("feature_id", "") or f"Feature {row_index + 1}")
                feature_list_rows[feature_id]=self.result_feature_list.count()
                compact_candidate_name = _short_text(candidate_name.split(" | ", 1)[0], 34)
                feature_item = QListWidgetItem(
                    f"{compact_candidate_name}\n{feature_id} · {precursor_text} · {rt_text} min"
                )
                feature_item.setToolTip(f"{candidate_name}\n{feature_id}\nm/z {precursor_text}\nRT {rt_text} min")
                feature_item.setData(Qt.ItemDataRole.UserRole, dict(row))
                feature_item.setData(Qt.ItemDataRole.UserRole+1,row_index)
                self.result_feature_list.addItem(feature_item)

            matched_fragments = str(
                row.get("substance_literature_matched_fragments", "") or ""
            ).strip()
            shared_count = str(
                row.get("substance_literature_shared_fragment_count", "") or ""
            ).strip()
            current_ms2 = _format_ms2_fragments(row)
            if matched_fragments:
                ms2_text = f"{shared_count or '?'} 个共享\n{matched_fragments}"
            else:
                ms2_text = current_ms2 or "无可用 MS2"

            if literature_status:
                evidence_text = evidence_labels.get(literature_status, literature_status)
            elif row.get("substance_library_reference_status") == "strong_experimental_match":
                evidence_text = "实验 MS/MS 谱库匹配"
            elif _display_independent_identity(row):
                evidence_text = "算法候选，未获论文硬匹配"
            else:
                evidence_text = "未知峰"

            doi = str(row.get("substance_literature_doi", "") or "").strip()
            doi_url = _literature_doi_url(row)
            values = [candidate_name, rt_text, precursor_text, ms2_text, evidence_text, doi or "-"]
            if row.get("screening_status") in GROUP_SCREENING_STATUSES:
                source_label = "公共谱库" if row.get("match_source") == "public" else "文献证据"
                try:
                    ms1_error_text = f"{float(row.get('ms1_error_ppm')):+.4f} ppm"
                    ms2_error_text = f"平均|Δ| {float(row.get('ms2_error_mean_abs_da')):.4f} Da"
                except (TypeError, ValueError):
                    ms1_error_text, ms2_error_text = "误差待核对", "误差待核对"
                values = [candidate_name, rt_text, f"{precursor_text}\n{ms1_error_text}", f"{fragment_match_summary(row)} 个\n{ms2_error_text}", source_label + "\n" + fragment_support_label(row), doi or "-"]
                if row.get('quality_status'):
                    quality_label={'pass':'质量复核合格','review':'质量待核','fail':'质量未通过','not_evaluated':'质量未评估'}.get(row['quality_status'],'质量待核')
                    values[4]=source_label+'\n'+quality_label
                    relation={'target_reference_name_hint_review':'花色苷名称线索','other_class_reference_name_hint_review':'其他类别名称线索','class_unverified':'类别待核'}.get(row.get('target_relation'),'')
                    if relation:values[4]+=' · '+relation
            if grouped_view:
                names=row.get('_peak_names',[])
                display_name=('名称待定' if len(names)>1 else '候选：'+names[0] if names else '未命名峰')
                peak_rt=row.get('eic_apex_rt_min') if row.get('eic_apex_verified')=='yes' else row.get('rt_min')
                try:peak_rt=f'{float(peak_rt):.3f}'
                except (ValueError,TypeError):peak_rt='待核'
                values=[f"{display_name}\n{row.get('feature_id')}",peak_rt,precursor_text,
                    '可回查 · 名称暂定' if row.get('_peak_retraceable') else '需要复核',
                    row.get('_peak_name_count',0),row.get('_peak_evidence_count',0)]
            for column_index, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if row.get('quality_status') and column_index in {1,4}:
                    item.setToolTip(f"算法特征RT：{row.get('feature_rt_min') or row.get('rt_min')} min\nMS2采集RT：{row.get('ms2_rt_min') or '未记录'} min\n已核验EIC峰顶：{row.get('eic_apex_rt_min') if row.get('eic_apex_verified')=='yes' else '未核验，勿用作峰顶定位'}\n边界内最大点：{row.get('eic_local_max_rt_min') or '未记录'}\n原始文件：{row.get('raw_file') or '旧结果未记录完整来源'}\n原始MS2扫描：{row.get('ms2_scan_id') or '未记录'}\n名称状态：{row.get('annotation_status') or '历史筛查候选，未确证'}\n回查状态：{row.get('reporting_status') or '历史结果需重新核验'}\n回查疑点：{row.get('reporting_reasons') or '无额外标记'}\n质量疑点：{row.get('quality_flags') or '无额外标记'}")
                if row.get("screening_status") in GROUP_SCREENING_STATUSES and column_index == 3:
                    item.setToolTip(str(row.get("matched_fragments", "")))
                if column_index == 0:
                    item.setData(Qt.ItemDataRole.UserRole, dict(row))
                elif column_index in {1, 2}:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                elif column_index == 5 and doi_url and not grouped_view:
                    item.setData(Qt.ItemDataRole.UserRole, doi_url)
                    item.setForeground(QColor("#175cd3"))
                    item.setToolTip("单击在浏览器中打开 DOI")
                if literature_status == "strong_literature_ms_match":
                    item.setBackground(QColor("#ecfdf3"))
                elif literature_status == "partial_literature_ms_match":
                    item.setBackground(QColor("#fffaeb"))
                elif literature_status == "custom_threshold_literature_screening_only":
                    item.setBackground(QColor("#eff6ff"))
                table.setItem(row_index, column_index, item)
        if rows:
            selected_index = next((index for index, row in enumerate(rows) if
                (row.get('feature_id')==selected_row.get('feature_id') if grouped_view and isinstance(selected_row,dict) else row==selected_row)), 0)
            self._syncing_result_selection = True
            try:
                table.selectRow(selected_index)
                if self.result_feature_list is not None:
                    self.result_feature_list.setCurrentRow(feature_list_rows.get(rows[selected_index].get('feature_id'),selected_index) if group_screening else selected_index)
            finally:
                self._syncing_result_selection = False
        table.setUpdatesEnabled(True)
        table_signal_blocker.unblock()
        if list_signal_blocker is not None:
            list_signal_blocker.unblock()
        self._render_selected_result_evidence()
        self._render_activity_candidates(all_rows)

    def _update_result_actions(self, run: Any) -> None:
        # Keep export/file controls in sync as well as the rematch controls.
        self._update_result_file_actions(run)
        artifacts = run.artifacts or {}
        complete = run.status == "complete" and run.request.run_mode == "final_pipeline"
        if hasattr(self, 'result_rematch_button'):
            reason = '尚未完成，不能重新匹配。'
            ready = False
            if complete:
                try:
                    self.agent.library_rematch_service.inspect(run)
                    ready = True
                    reason = '保留旧结果；复用特征和 MS2，以当前库生成独立的新匹配结果。'
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    reason = str(exc)
            self.result_rematch_button.setEnabled(ready and not getattr(self, '_rematch_in_progress', False))
            self.result_rematch_button.setToolTip(reason)
            comparison = str(artifacts.get('rematch_comparison') or '')
            self.result_rematch_comparison_button.setEnabled(complete and bool(comparison) and Path(comparison).is_file())

    def _open_rematch_comparison(self) -> None:
        if not self.selected_run_id:
            return
        run = self.agent.load_run(self.selected_run_id)
        path = Path(str(run.artifacts.get('rematch_comparison') or ''))
        if run.status == 'complete' and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _start_library_rematch(self) -> None:
        if not self.selected_run_id or getattr(self, '_rematch_in_progress', False):
            return
        parent_id = self.selected_run_id
        run = self.agent.load_run(parent_id)
        try:
            self.agent.library_rematch_service.inspect(run)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._toast('不能重新匹配', str(exc), error=True)
            return
        answer = QMessageBox.question(self, '用当前库重新匹配',
            f'复用任务 {parent_id} 的特征和 MS2，生成独立的新任务。\n'
            f'沿用所选库路线：{run.request.ms_match_sources}；{match_parameter_summary(vars(run.request), "MS1")}、'
            f'{match_parameter_summary(vars(run.request), "MS2")}。\n'
            '不转换、不找峰、不联网；保留旧结果，人工决定不自动继承。\n'
            '注册及执行期间会核对输入和库文件；发生变化将停止，不混用版本。是否开始？',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._rematch_in_progress = True
        self.result_rematch_button.setEnabled(False)
        self.result_rematch_button.setText('正在核验并注册…')
        future = self._cleanup_executor.submit(self.agent.rematch_run, parent_id)
        timer = QTimer(self)
        timer.setInterval(150)
        def finish():
            if not future.done():
                return
            timer.stop()
            timer.deleteLater()
            self._rematch_in_progress = False
            self.result_rematch_button.setText('用当前库重新匹配')
            try:
                child = future.result()
                self._refresh_history_table()
                if self.selected_run_id == parent_id:
                    self._select_ai_started_run(child.run_id)
                self._toast('重新匹配已建立', f'新任务 {child.run_id}；旧结果保留。')
            except Exception as exc:
                self._toast('重新匹配未启动', str(exc), error=True)
            if self.selected_run_id:
                self._update_result_actions(self.agent.load_run(self.selected_run_id))
        timer.timeout.connect(finish)
        timer.start()

    def _update_result_file_actions(self, run: Any) -> None:
        artifacts = run.artifacts or {}
        complete = run.status == 'complete' and run.request.run_mode == 'final_pipeline'
        for button, key, label in (
            (getattr(self, "result_output_button", None), "final_output_dir", "最终输出目录"),
            (getattr(self, "result_master_button", None), "final_output_master_evidence_csv", "完整证据表"),
            (getattr(self,'result_all_features_button',None),'all_detected_features','全部检出峰与未匹配原因'),
        ):
            if button is None:
                continue
            value = str(artifacts.get(key) or "")
            ready = complete and bool(value) and Path(value).exists()
            button.setEnabled(ready)
            button.setToolTip(label if ready else "所选任务尚未生成完整结果；请先查看运行监控。")
        if hasattr(self, "review_export_button"):
            ready = complete and run.request.analysis_profile == "group_ms_match" and self._review_queue_path(run).is_file()
            self.review_export_button.setEnabled(ready and not self._review_export_in_progress)
            self.review_export_button.setToolTip("导出全量候选、逐碎片误差、论文来源及人工核对栏；不受界面200行预览限制。" if ready else "仅已完成的快速筛查任务可导出文献核对包；高级分析使用完整证据表。")

    def _export_literature_review(self) -> None:
        if self._review_export_in_progress:
            return
        if not self.selected_run_id:
            self._toast("未选择任务", "请先打开一项快速筛查结果。", error=True)
            return
        run = self.agent.load_run(self.selected_run_id)
        if run.status != "complete" or run.request.run_mode != "final_pipeline":
            self._toast("结果尚未完成", "仅导出已完成任务，避免把运行中的部分结果当成最终结果。", error=True)
            return
        if getattr(run.request, 'analysis_profile', '') != 'group_ms_match':
            self._toast("导出路线", "核对包用于课题组快速筛查；旧完整分析请使用完整证据表。", error=True)
            return
        source = self._review_queue_path(run)
        if not source.is_file():
            self._toast("结果尚未生成", "没有可导出的候选表。", error=True)
            return
        directory = QFileDialog.getExistingDirectory(self, '选择新的核对包目录（不覆盖已有文件）',
                                                     getattr(self, '_last_review_export_dir', str(self.config.run_root.parent)))
        if not directory:
            return
        self._last_review_export_dir = directory
        self.review_export_button.setEnabled(False)
        self._review_export_in_progress = True
        self.review_export_button.setText('正在导出…')
        sample_name = Path(run.request.raw_file).stem
        manifest = self._final_pipeline_dir_for_run(run) / 'final_pipeline_manifest.json'
        future = self._cleanup_executor.submit(export_review_package, source, Path(directory), sample_name=sample_name, manifest_path=manifest, decisions_path=self._manual_identity_decisions_path(),expected_run_id=run.run_id)
        timer = QTimer(self)
        timer.setInterval(150)
        def finish():
            if not future.done():
                return
            timer.stop()
            timer.deleteLater()
            self._review_export_in_progress = False
            if self.selected_run_id:
                self._update_result_actions(self.agent.load_run(self.selected_run_id))
            self.review_export_button.setText('导出文献核对包')
            try:
                result = future.result()
                self._toast('核对包已导出', f"候选 {result['candidate_rows']} 条、逐碎片 {result['fragment_rows']} 行；已保留来源、疑点和人工核对栏。")
                QDesktopServices.openUrl(QUrl.fromLocalFile(directory))
            except Exception as exc:
                self._toast('导出失败', str(exc), error=True)
        timer.timeout.connect(finish)
        timer.start()

    def _render_group_match_detail(self, row: dict[str, str]) -> None:
        unnamed = _result_candidate_name(row).startswith('未命名参考')
        self.result_accept_button.setText('接受谱图线索' if unnamed else '接受候选')
        self.result_accept_button.setToolTip('该参考没有可用化合物名；仅保存谱图匹配，不构成化合物命名。' if unnamed else '保存人工候选决定，不等于标准品确证。')
        for plot in (self.result_eic_plot, self.result_ms1_plot, self.result_ms2_plot):
            if plot is not None:
                plot.set_result_row(row)
        self._selected_result_doi_url = _literature_doi_url(row)
        if self.result_evidence_doi_button is not None:
            self.result_evidence_doi_button.setEnabled(bool(self._selected_result_doi_url))
        if self.result_candidate_header is not None:
            self.result_candidate_header.setText(_result_candidate_name(row))
            self.result_candidate_header.setToolTip(f"Feature {row.get('feature_id')} · m/z {row.get('precursor_mz')} · RT {row.get('rt_min')} min")
        evidence = (f"MS1 样品 {row.get('precursor_mz')} / 参考 {row.get('reference_precursor_mz')}\n"
                    f"算法RT {row.get('rt_min') or '未记录'} min；已核验峰顶 {row.get('eic_apex_rt_min') if row.get('eic_apex_verified')=='yes' else '未核验'}；MS2 RT {row.get('ms2_rt_min') or '未记录'} min\n"
                    f"原始文件：{row.get('raw_file') or '历史结果未记录完整来源'}\n"
                    f"原始MS2扫描：{row.get('ms2_scan_id') or '未记录'}\n"
                    f"MS1 相对参考误差 {row.get('ms1_error_ppm')} ppm / {row.get('ms1_error_da')} Da（不是理论质量误差）\n"
                    f"MS2 匹配 {fragment_match_summary(row)}；{fragment_support_label(row)}；要求 {row.get('required_fragment_matches') or '历史≥2'} 个（比例非置信度）\n"
                    f"参考未匹配碎片：{row.get('unmatched_reference_fragments') or '无／历史未记录'}\n"
                    f"MS2 平均绝对误差 {row.get('ms2_error_mean_abs_da')} Da\n"
                    + str(row.get("matched_fragments", "")).replace('; ', '\n'))
        if self.result_spectrum_detail is not None:
            self.result_spectrum_detail.setText(evidence)
        if self.result_evidence_detail is not None:
            flags = str(row.get("review_flags") or "")
            flag_labels = {
                "adduct_comparison_unavailable": "缺少加合物，未能比较加合物一致性",
                "link_metadata:isolation_window_metadata_missing": "缺少隔离窗元数据，需核对MS1/MS2关联",
                "eic_peak_shape_not_verified": "尚未验证EIC峰形",
                "link_metadata:multiple_mgf_ms2_matches": "同一特征关联多张MS2谱，需核对采用的谱图",
                "multiple_near_apex_mgf_ms2_replicates": "峰顶附近存在重复MS2采集",
                "isolation_window_metadata_missing": "缺少隔离窗元数据，关联纯度尚未验证",
                "literature_partial_ms_evidence_not_reference_spectrum": "文献只报告部分碎片，不是完整参考谱",
                "reported_precursor_precision:printed_resolution_supports_10ppm": "原文打印分辨率可承载10 ppm比较",
                "reference_polarity_unreported": "参考极性未报告，不能作为明确同极性匹配",
            }
            readable_flags = "\n".join("• " + flag_labels.get(flag.strip(), flag.strip()) for flag in flags.split(';') if flag.strip())
            self.result_evidence_detail.setText("筛查候选，不是结构确证。\n碎片匹配比例不是置信度。\n\n行级复核事项\n" + (readable_flags or "无额外标记"))
            self.result_evidence_detail.setToolTip(flags or "无额外标记")
        if self.result_provenance_detail is not None:
            if row.get('match_source') == 'public':
                provenance = (f"公共MS/MS谱库\n记录：{row.get('reference_id') or '未报告'}\n"
                              f"位置：{row.get('source_location') or '未报告'}\n"
                              f"参考文件：{Path(str(row.get('reference_file') or '')).name or '未报告'}\n"
                              f"DOI：{row.get('doi') or '该谱库记录未提供'}")
            else:
                provenance = (f"论文：{display_value(row.get('article_title')) or '未报告'}\n"
                              f"期刊／年份：{row.get('journal') or '-'} / {row.get('year') or '-'}\n"
                              f"DOI：{row.get('doi') or '未报告'}\n"
                              f"原文位置：{row.get('source_location') or '未报告'}\n"
                              f"审核状态：{display_value(row.get('evidence_review_status')) or '未报告'}\n"
                              f"文献库版本：{row.get('library_version') or '未报告'}")
            self.result_provenance_detail.setText(provenance)
            self.result_provenance_detail.setToolTip(f"参考质量角色：{display_value(row.get('precursor_mass_role')) or '未报告'}\n参考文件：{row.get('reference_file') or '-'}\nSHA256：{row.get('reference_sha256') or '-'}")
        if self.result_manual_decision_label is not None:
            decision = decision_for(self._read_manual_identity_decisions(),row)
            same_candidate = decision.get('candidate_id') == row.get('candidate_id')
            decision_text = {'accepted': '已接受候选（非确证）', 'excluded': '已排除此候选'}.get(decision.get('decision'), '未处理') if same_candidate else '未处理'
            self.result_manual_decision_label.setText("人工判断：" + decision_text)

    def _render_activity_candidates(self, rows: list[dict[str, str]] | ReviewRowFile) -> None:
        table = getattr(self, "activity_candidate_table", None)
        if table is None:
            return
        table.clearSpans()
        decisions = self._read_manual_identity_decisions()
        has_accepted = any(value.get("decision") == "accepted" for value in decisions.values())
        accepted = [
            row
            for row in rows
            if decision_for(decisions,row).get('decision')=='accepted'
        ] if has_accepted else []
        table.setRowCount(len(accepted) or 1)
        if not accepted:
            table.setItem(0, 0, QTableWidgetItem("暂无可进入预测的人工接受候选"))
            table.setSpan(0, 0, 1, table.columnCount())
            return
        for row_index, row in enumerate(accepted):
            name = _display_independent_identity(row) or _result_candidate_name(row) or "未知"
            values = [
                name,
                str(row.get("identity_confidence_band", "待复核") or "待复核"),
                str(row.get("inchikey", "未提供") or "未提供"),
                "有直接证据" if row.get("activity_evidence_status") else "待查证",
                "已接受",
            ]
            for column, value in enumerate(values):
                table.setItem(row_index, column, QTableWidgetItem(value))
    def _read_final_output_index(self, path: Path) -> dict[str, str]:
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        out: dict[str, str] = {}
        for item in payload.get("files", []):
            key = str(item.get("key", ""))
            file_path = str(item.get("file", ""))
            if key and file_path:
                out[key] = file_path
        return out

    def _read_manifest_status(self, path: Path) -> dict[str, Any]:
        if not path.exists() or path.suffix.lower() != ".json":
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        blockers = payload.get("postflight_blockers") or payload.get("landing_blockers") or payload.get("blockers") or []
        return {"status": payload.get("status", ""), "blockers": [str(item) for item in blockers]}

    def _read_reporting_summary(self, final_pipeline_dir: Path | None) -> dict[str, int]:
        if final_pipeline_dir is None:
            return {}
        path = final_pipeline_dir / "08_final_reporting_tables" / "final_reporting_tables_summary.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        result: dict[str, int] = {}
        for key in ("manuscript_main_tentative", "supplementary_review", "do_not_report"):
            try:
                result[key] = int(payload[key])
            except (KeyError, TypeError, ValueError):
                continue
        return result

    def _render_final_table_preview(self, path: Path | None) -> None:
        return

    def _render_final_image_preview(self, path: Path | None) -> None:
        label = self.final_image_preview
        if label is None:
            return
        if not path or not path.exists():
            label.setPixmap(QPixmap())
            label.setText("论文式 Table 图片尚未生成。")
            return
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            label.setPixmap(QPixmap())
            label.setText(f"图片无法读取：{path}")
            return
        width = max(label.width() - 20, 520)
        scaled = pixmap.scaled(width, 260, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        label.setText("")
        label.setPixmap(scaled)

    def _open_current_artifact(self, artifact_key: str) -> None:
        if not self.selected_run_id:
            self._toast("没有运行", "先选择或完成一次运行。", error=True)
            return
        try:
            run = self.agent.load_run(self.selected_run_id)
        except (FileNotFoundError, json.JSONDecodeError):
            self._toast("没有运行", "当前运行记录不存在。", error=True)
            return
        value = str((run.artifacts or {}).get(artifact_key, "") or "")
        if not value:
            fallback = {
                "final_output_paper_table_png": "final_table_image",
                "final_output_paper_table_csv": "final_table_image_source",
                "final_output_master_evidence_csv": "final_master_evidence_table",
                "final_output_review_priority_queue_csv": "review_priority_queue",
                "final_output_review_priority_p1_csv": "review_priority_p1",
                "final_output_substance_reference_csv": "substance_reference_evidence",
                "final_output_ms2_targeted_acquisition_top_csv": "ms2_targeted_acquisition_top",
            }.get(artifact_key)
            value = str((run.artifacts or {}).get(fallback, "") or "") if fallback else ""
        if not value and artifact_key in {
            "final_output_review_priority_queue_csv",
            "final_output_review_priority_p1_csv",
        }:
            filename = (
                "review_priority_p1.csv"
                if artifact_key.endswith("review_priority_p1_csv")
                else "review_priority_queue.csv"
            )
            candidate = Path(run.request.analysis_dir) / "final_pipeline_v1" / "08b_review_priority_queue" / filename
            value = str(candidate) if candidate.exists() else ""
        if not value:
            index_path = str((run.artifacts or {}).get("final_output_index", "") or "")
            output_dir = str((run.artifacts or {}).get("final_output_dir", "") or "")
            index_payload = self._read_final_output_index(
                Path(index_path) if index_path else Path(output_dir) / "final_output_index.json"
            ) if (index_path or output_dir) else {}
            index_key = {
                "final_output_paper_table_png": "paper_table_png",
                "final_output_paper_table_csv": "paper_table_csv",
                "final_output_master_evidence_csv": "master_evidence_csv",
                "final_output_review_priority_queue_csv": "review_priority_queue_csv",
                "final_output_review_priority_p1_csv": "review_priority_p1_csv",
                "final_output_substance_reference_csv": "substance_reference_csv",
                "final_output_ms2_targeted_acquisition_top_csv": "ms2_targeted_acquisition_top_csv",
            }.get(artifact_key)
            if artifact_key == "final_output_dir" and output_dir:
                value = output_dir
            elif index_key:
                value = index_payload.get(index_key, "")
        path = Path(value) if value else None
        if not path or not path.exists():
            self._toast("未生成", f"{artifact_key} 还没有可打开文件。", error=True)
            return
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError as exc:
            self._toast("打开失败", str(exc), error=True)

    def _set_evidence_table_rows(self, table: QTableWidget | None, rows: list[tuple[list[str], dict[str, Any]]]) -> None:
        if table is None:
            return
        table.setRowCount(len(rows))
        for row_index, (values, payload) in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value or ""))
                item.setToolTip(str(value or ""))
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, payload)
                table.setItem(row_index, column, item)
        table.resizeRowsToContents()

    def _refresh_fulltext_audit_table(self) -> None:
        root = self.config.knowledge_base_dir / "fulltext_repository"
        rows: list[tuple[list[str], dict[str, Any]]] = []
        reports = sorted(root.rglob("completeness_report.json"), key=lambda path: path.stat().st_mtime_ns, reverse=True) if root.is_dir() else []
        for report_path in reports[:500]:
            report = self._read_json_file(report_path)
            metadata = self._read_json_file(report_path.with_name("metadata.json"))
            primary = report.get("primary") if isinstance(report.get("primary"), dict) else {}
            values = [
                str(report.get("doi") or metadata.get("doi") or ""), str(report.get("status") or ""),
                f"{primary.get('parsed_pages', 0)}/{primary.get('page_count', 0)}",
                str(primary.get("image_only_pages", 0)),
                f"方法 {'是' if primary.get('methods_present') else '否'} / 结果 {'是' if primary.get('results_present') else '否'}",
                str(report.get("supplement_count", 0)), str(report.get("adapter") or metadata.get("adapter") or ""),
                "; ".join(str(value) for value in report.get("reasons", [])),
            ]
            rows.append((values, {"report_path": str(report_path), **metadata, **report}))
        self._set_evidence_table_rows(self.fulltext_audit_table, rows)

    def _on_literature_scan_finished(self, _result: Any) -> None:
        self._refresh_fulltext_audit_table()
        self._refresh_tri_route_tables()
        self._refresh_knowledge_tables()

    def _tri_route_manifest_rows(self) -> list[tuple[Path, dict[str, Any]]]:
        root = self.config.knowledge_base_dir / "private_literature_ms_library" / "tri_route"
        history = root / "history"
        paths = list(history.glob("*.json")) if history.is_dir() else []
        latest = root / "tri_route_manifest.json"
        if latest.is_file() and not paths:
            paths.append(latest)
        rows: list[tuple[Path, dict[str, Any]]] = []
        for path in paths:
            payload = self._read_json_file(path)
            if payload:
                rows.append((path, payload))
        return sorted(rows, key=lambda item: item[0].stat().st_mtime_ns, reverse=True)

    def _refresh_tri_route_tables(self) -> None:
        manifests = self._tri_route_manifest_rows()
        batch_rows: list[tuple[list[str], dict[str, Any]]] = []
        history_rows: list[tuple[list[str], dict[str, Any]]] = []
        for manifest_path, manifest in manifests:
            counts = manifest.get("validated_counts") if isinstance(manifest.get("validated_counts"), dict) else {}
            created_at = str(manifest.get("created_at_utc") or datetime.fromtimestamp(
                manifest_path.stat().st_mtime
            ).astimezone().isoformat(timespec="seconds"))
            outputs = manifest.get("outputs") if isinstance(manifest.get("outputs"), dict) else {}
            payload = {
                **manifest,
                "manifest_path": str(manifest_path),
                "output_dir": str(Path(str(next(iter(outputs.values()), manifest_path))).parent),
            }
            batch_rows.append(([
                str(manifest.get("import_run_id", "")), created_at,
                str(manifest.get("source_files", 0)), str(counts.get("ms", 0)),
                str(counts.get("pure_compound_activity", 0)), str(counts.get("mixture_activity", 0)),
                str(counts.get("content", 0)), str(counts.get("paired_mixtures", 0)),
                str(manifest.get("rejected_count", 0)), str(manifest.get("status", "")),
            ], payload))
            history_rows.append(([
                str(manifest.get("import_run_id", "")), created_at,
                str(manifest.get("source_files", 0)), str(manifest.get("model", "")),
                str(counts.get("ms", 0)), str(counts.get("activity", 0)), str(counts.get("content", 0)),
                str(manifest.get("rejected_count", 0)), str(manifest.get("evidence_import_status", "")),
            ], payload))
        self._set_evidence_table_rows(self.tri_route_batch_table, batch_rows[:1])
        self._set_evidence_table_rows(self.tri_route_history_table, history_rows[:500])

        queue = self.evidence_store.list_admission_queue(limit=1000)
        review_rows = [
            ([f"{row['entity_type']} · {row['entity_id'][:8]}", row.get("entity_label", ""), row["purpose"],
              row["decision"], row.get("block_reason", ""), row.get("doi", ""),
              row.get("review_id", ""), row.get("updated_at_utc", "")], row)
            for row in queue
        ]
        self._set_evidence_table_rows(self.literature_review_queue_table, review_rows)
        if self.tri_route_status_label is not None:
            if not manifests:
                self.tri_route_status_label.setText("尚无三路线提取批次")
                self.tri_route_status_label.setStyleSheet(
                    "background:#f2f4f7;color:#475467;border:1px solid #d0d5dd;border-radius:7px;"
                    "padding:6px 9px;font-weight:700;"
                )
            else:
                latest = manifests[0][1]
                counts = latest.get("validated_counts") if isinstance(latest.get("validated_counts"), dict) else {}
                self.tri_route_status_label.setText(
                    f"最新：MS {counts.get('ms', 0)} · 纯品活性 {counts.get('pure_compound_activity', 0)} · "
                    f"混合物配对 {counts.get('paired_mixtures', 0)}"
                )
                blocked = "blocked" in str(latest.get("status", ""))
                self.tri_route_status_label.setStyleSheet(
                    ("background:#fef3f2;color:#b42318;border:1px solid #fecdca;" if blocked else
                     "background:#ecfdf3;color:#067647;border:1px solid #abefc6;")
                    + "border-radius:7px;padding:6px 9px;font-weight:700;"
                )

    def _open_selected_tri_route_manifest(self, table: QTableWidget | None) -> None:
        payload = self._selected_evidence_payload(table)
        if payload is None:
            self._toast("未选择批次", "请先选择一个提取批次。", error=True)
            return
        path = Path(str(payload.get("manifest_path") or ""))
        if not path.is_file():
            self._toast("Manifest不存在", str(path), error=True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _open_selected_tri_route_output(self, table: QTableWidget | None) -> None:
        payload = self._selected_evidence_payload(table)
        if payload is None:
            self._toast("未选择批次", "请先选择一个提取批次。", error=True)
            return
        path = Path(str(payload.get("output_dir") or ""))
        if not path.is_dir():
            self._toast("提取产物不存在", str(path), error=True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _review_literature_evidence(self, decision: str) -> None:
        payload = self._selected_evidence_payload(self.literature_review_queue_table)
        if payload is None:
            self._toast("未选择记录", "请先选择一条待复核记录。", error=True)
            return
        reviewer = self.literature_review_reviewer_input.text().strip() if self.literature_review_reviewer_input else ""
        note = self.literature_review_note_input.text().strip() if self.literature_review_note_input else ""
        if decision == "accepted" and not note:
            self._toast("缺少复核说明", "接受准入前必须填写来源核对或冲突处理。", error=True)
            return
        try:
            self.evidence_store.record_review(
                entity_type=payload["entity_type"], entity_id=payload["entity_id"], purpose=payload["purpose"],
                decision=decision, reviewer=reviewer, note=note,
            )
        except ValueError as exc:
            self._toast("不能准入", str(exc), error=True)
            return
        if self.literature_review_note_input is not None:
            self.literature_review_note_input.clear()
        self._refresh_tri_route_tables()
        self._refresh_evidence_store_tables()
        self._toast("复核已记录", f"{payload['entity_type']} · {decision}")

    def _replay_review_source(self, table: QTableWidget | None) -> None:
        payload = self._selected_evidence_payload(table)
        if payload is None:
            self._toast("未选择记录", "请先选择一条待复核记录。", error=True)
            return
        sources = self.evidence_store.provenance_for(payload["entity_type"], payload["entity_id"])
        if not sources:
            self._toast("来源缺失", "该记录没有可回放的原始位置或DOI。", error=True)
            return
        self._open_provenance_payload(sources[0])

    def _open_selected_fulltext_audit(self) -> None:
        payload = self._selected_evidence_payload(self.fulltext_audit_table)
        if payload is None:
            self._toast("未选择报告", "请先选择一篇全文完整性记录。", error=True)
            return
        report_path = Path(str(payload.get("report_path") or ""))
        if not report_path.is_file():
            self._toast("报告不存在", str(report_path), error=True)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(report_path.resolve())))

    def _selected_evidence_payload(self, table: QTableWidget | None) -> dict[str, Any] | None:
        if table is None or table.currentRow() < 0:
            return None
        item = table.item(table.currentRow(), 0)
        payload = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return payload if isinstance(payload, dict) else None

    def _refresh_evidence_store_tables(self) -> None:
        summary = self.evidence_store.summary()
        counts = summary["counts"]
        admission = summary.get("admission", {})
        with self.evidence_store.connect() as connection:
            pure_count = int(connection.execute("SELECT COUNT(*) FROM assays WHERE activity_object='compound'").fetchone()[0])
            mixture_count = int(connection.execute("SELECT COUNT(*) FROM assays WHERE activity_object IN ('sample','fraction')").fetchone()[0])
            spectra = [dict(row) for row in connection.execute(
                """
                SELECT s.spectrum_id,c.canonical_name,s.precursor_mz,s.adduct,s.ion_mode,s.spectrum_kind,p.doi,
                       GROUP_CONCAT(f.product_mz,'; ') AS fragments,COALESCE(x.decision,'hold') AS admission
                FROM spectra s LEFT JOIN compounds c ON c.compound_id=s.compound_id
                LEFT JOIN fragments f ON f.spectrum_id=s.spectrum_id LEFT JOIN papers p ON p.paper_id=s.paper_id
                LEFT JOIN admissions x ON x.entity_type='spectrum' AND x.entity_id=s.spectrum_id AND x.purpose='ms_library'
                GROUP BY s.spectrum_id ORDER BY s.created_at_utc DESC LIMIT 500
                """
            ).fetchall()]
            pure = [dict(row) for row in connection.execute(
                """
                SELECT a.assay_id,COALESCE(c.canonical_name,a.subject) AS name,a.endpoint,a.value_normalized,
                       a.unit_normalized,a.assay_method,p.doi,COALESCE(x.decision,'hold') AS admission
                FROM assays a LEFT JOIN compounds c ON c.compound_id=a.compound_id LEFT JOIN papers p ON p.paper_id=a.paper_id
                LEFT JOIN admissions x ON x.entity_type='assay' AND x.entity_id=a.assay_id AND x.purpose='compound_model'
                WHERE a.activity_object='compound' ORDER BY a.created_at_utc DESC LIMIT 500
                """
            ).fetchall()]
            mixtures = [dict(row) for row in connection.execute(
                """
                SELECT n.content_id,COALESCE(f.label,s.label,'') AS sample_label,
                       COALESCE(c.canonical_name,n.analyte_name) AS name,n.value_normalized,n.unit_normalized,p.doi,
                       COALESCE(x.decision,'hold') AS admission,
                       (SELECT GROUP_CONCAT(endpoint,', ') FROM assays a WHERE
                         (n.fraction_id IS NOT NULL AND a.fraction_id=n.fraction_id) OR
                         (n.fraction_id IS NULL AND n.sample_id IS NOT NULL AND a.sample_id=n.sample_id)) AS endpoints
                FROM contents n LEFT JOIN samples s ON s.sample_id=n.sample_id LEFT JOIN fractions f ON f.fraction_id=n.fraction_id
                LEFT JOIN compounds c ON c.compound_id=n.compound_id LEFT JOIN papers p ON p.paper_id=n.paper_id
                LEFT JOIN admissions x ON x.entity_type='content' AND x.entity_id=n.content_id AND x.purpose='mixture_model'
                ORDER BY n.created_at_utc DESC LIMIT 500
                """
            ).fetchall()]
            relations = [dict(row) for row in connection.execute("SELECT * FROM relations ORDER BY created_at_utc DESC LIMIT 500").fetchall()]
            provenance = [dict(row) for row in connection.execute(
                """SELECT v.*,p.doi FROM provenance v LEFT JOIN papers p ON p.paper_id=v.paper_id
                   ORDER BY v.created_at_utc DESC LIMIT 500"""
            ).fetchall()]

        if hasattr(self, "library_metric_labels"):
            held = sum(int(values.get("hold", 0)) for values in admission.values())
            self.library_metric_labels["spectra"].setText(f"MS证据库存（含待审）\n{counts['spectra']:,}")
            self.library_metric_labels["pure_activity"].setText(f"纯品活性记录\n{pure_count:,}")
            self.library_metric_labels["mixture_activity"].setText(f"样品/馏分活性\n{mixture_count:,}")
            self.library_metric_labels["admission"].setText(f"各用途待人工准入\n{held:,}")
        if hasattr(self, "library_version_label"):
            self.library_version_label.setText(
                f"EvidenceStore schema v{summary['schema_version']} · {self.evidence_store.path}"
            )

        compounds = self.evidence_store.list_rows("compounds", limit=500)
        self._set_evidence_table_rows(self.compound_master_table, [
            ([row["canonical_name"], row.get("inchikey", ""), row.get("formula", ""), row.get("smiles", ""),
              row.get("pubchem_cid", ""), row["identity_status"], row["compound_id"]], row) for row in compounds
        ])
        self._set_evidence_table_rows(self.kb_evidence_table, [
            ([row.get("canonical_name", ""), row.get("precursor_mz", ""),
              f"{row.get('adduct','')} / {row.get('ion_mode','')}", row.get("fragments", ""),
              row.get("spectrum_kind", ""), row.get("doi", ""), row.get("admission", "")], row) for row in spectra
        ])
        self._set_evidence_table_rows(self.pure_activity_table, [
            ([row["name"], row["endpoint"], row.get("value_normalized", ""), row.get("unit_normalized", ""),
              row.get("assay_method", ""), row.get("doi", ""), row.get("admission", "")], row) for row in pure
        ])
        self._set_evidence_table_rows(self.mixture_relation_table, [
            ([row.get("sample_label", ""), row.get("name", ""), row.get("value_normalized", ""),
              row.get("unit_normalized", ""), row.get("endpoints", ""), row.get("doi", ""),
              row.get("admission", "")], row) for row in mixtures
        ])
        self._set_evidence_table_rows(self.evidence_relations_table, [
            ([row["relation_type"], row["source_entity_type"], row["source_entity_id"], row["target_entity_type"],
              row["target_entity_id"], row["evidence_level"], "是" if row["causal_claim_allowed"] else "否"], row)
            for row in relations
        ])
        self._set_evidence_table_rows(self.evidence_provenance_table, [
            ([f"{row['entity_type']} · {row['entity_id'][:8]}", row.get("doi", ""), row.get("source_location", ""),
              row.get("source_file", ""), row.get("source_sha256", ""), row.get("access_scope", ""),
              "是" if row.get("redistribution_allowed") else "否"], row) for row in provenance
        ])
        queue = self.evidence_store.list_admission_queue(limit=1000)
        queue_rows = [
            ([f"{row['entity_type']} · {row['entity_id'][:8]}", row.get("entity_label", ""), row["purpose"],
              row["decision"], row.get("block_reason", ""), row.get("doi", ""),
              row.get("review_id", ""), row.get("updated_at_utc", "")], row) for row in queue
        ]
        self._set_evidence_table_rows(self.evidence_admission_table, queue_rows)
        self._set_evidence_table_rows(self.literature_review_queue_table, queue_rows)

    def _audit_evidence_store(self) -> None:
        report = self.evidence_store.integrity_audit()
        passed = report["status"] == "pass"
        if self.evidence_integrity_label is not None:
            self.evidence_integrity_label.setText(
                "完整性通过：SQLite、外键、实体关系和模型身份均无错误"
                if passed else
                f"完整性失败：外键 {len(report['foreign_key_errors'])}，悬空实体 {len(report['dangling_polymorphic_entities'])}，"
                f"悬空关系 {report['dangling_relation_endpoints']}，无结构却已准入 {report['unresolved_compound_model_admissions']}"
            )
            self.evidence_integrity_label.setStyleSheet(
                "color:#067647;font-weight:800;" if passed else "color:#b42318;font-weight:800;"
            )
        self._toast("完整性检查通过" if passed else "完整性检查失败", str(self.evidence_store.path), error=not passed)

    def _review_selected_evidence(self, decision: str) -> None:
        payload = self._selected_evidence_payload(self.evidence_admission_table)
        if payload is None:
            self._toast("未选择记录", "请先在准入队列中选择一条记录。", error=True)
            return
        reviewer = self.evidence_reviewer_input.text().strip() if self.evidence_reviewer_input is not None else ""
        note = self.evidence_review_note.text().strip() if self.evidence_review_note is not None else ""
        if decision == "accepted" and not note:
            self._toast("缺少复核说明", "接受记录前必须填写已核对的来源或冲突处理。", error=True)
            return
        try:
            self.evidence_store.record_review(
                entity_type=payload["entity_type"], entity_id=payload["entity_id"], purpose=payload["purpose"],
                decision=decision, reviewer=reviewer, note=note,
            )
        except ValueError as exc:
            self._toast("不能准入", str(exc), error=True)
            return
        if self.evidence_review_note is not None:
            self.evidence_review_note.clear()
        self._refresh_evidence_store_tables()
        self._refresh_tri_route_tables()
        self._toast("复核已记录", f"{payload['entity_type']} · {decision}")

    def _open_provenance_payload(self, payload: dict[str, Any]) -> None:
        source_file = Path(str(payload.get("source_file") or ""))
        if str(source_file) not in {"", "."} and source_file.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(source_file.resolve())))
            return
        doi = str(payload.get("doi") or "").strip()
        if doi:
            QDesktopServices.openUrl(QUrl(f"https://doi.org/{doi}"))
            return
        self._toast("来源不可回放", "原始文件不存在且没有DOI。", error=True)

    def _replay_selected_provenance(self) -> None:
        payload = self._selected_evidence_payload(self.evidence_provenance_table)
        if payload is None:
            self._toast("未选择来源", "请先选择一条来源记录。", error=True)
            return
        self._open_provenance_payload(payload)

    def _replay_selected_admission_source(self) -> None:
        payload = self._selected_evidence_payload(self.evidence_admission_table)
        if payload is None:
            self._toast("未选择记录", "请先选择一条准入记录。", error=True)
            return
        sources = self.evidence_store.provenance_for(payload["entity_type"], payload["entity_id"])
        if not sources:
            self._toast("来源缺失", "该记录没有可回放的provenance。", error=True)
            return
        self._open_provenance_payload(sources[0])

    def _export_evidence_model_package(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "选择ModelPackage导出目录", str(self.config.knowledge_base_dir))
        if not selected:
            return
        target = Path(selected) / f"plantms_model_package_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        manifest = export_model_package(self.evidence_store, target)
        counts = manifest.get("counts", {})
        self._toast(
            "ModelPackage已生成",
            f"纯品活性 {counts.get('compound_activity', 0)}，混合物含量 {counts.get('mixture_contents', 0)}，"
            f"混合物活性 {counts.get('mixture_activity', 0)}，MS谱 {counts.get('spectra', 0)}",
        )
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

    def _refresh_knowledge_tables(self) -> None:
        if self.literature_scan_status_label is not None:
            manifest = self._read_json_file(
                self.config.knowledge_base_dir
                / "private_literature_ms_library"
                / "literature_sidecar_manifest.json"
            )
            if not manifest:
                manifest = self._read_json_file(
                    self.config.knowledge_base_dir
                    / "private_literature_ms_library"
                    / "literature_ms_scan_manifest.json"
                )
            if manifest:
                model = str(manifest.get("ai_model") or self.config.literature_ai_model)
                self.literature_scan_status_label.setText(
                    f"最近扫描：文件 {int(manifest.get('input_files', 0) or 0)} 个；"
                    f"准入 {int(manifest.get('accepted_rows_this_run', 0) or 0)} 行；"
                    f"拒绝 {int(manifest.get('rejected_rows_this_run', 0) or 0)} 行；"
                    f"私有库 DOI {int(manifest.get('distinct_dois', 0) or 0)} 个；"
                    f"模型 {model}。后续完整分析会自动接入该私有库。"
                )
                self.literature_scan_status_label.setStyleSheet("color:#067647;font-weight:700;")
        if self.kb_summary_table is not None:
            rows = self.kb.category_summary()
            if hasattr(self, "library_metric_labels"):
                total = sum(int(row.get("count", 0) or 0) for row in rows)
                self.library_metric_labels["spectra"].setText(f"实验MS/MS谱\n{total}")
                self.library_metric_labels["admission"].setText(f"待审计记录\n{total}")
            self.kb_summary_table.setRowCount(len(rows))
            for row_index, row in enumerate(rows):
                values = [row.get("type", ""), row.get("name", ""), str(row.get("count", "")), row.get("use", "")]
                for column, value in enumerate(values):
                    self.kb_summary_table.setItem(row_index, column, QTableWidgetItem(value))
            self.kb_summary_table.resizeRowsToContents()
        if self.kb_evidence_table is not None:
            self._refresh_evidence_store_tables()

    def _toast(self, title: str, message: str, error: bool = False) -> None:
        bar = InfoBar.error if error else InfoBar.success
        bar(
            title=title,
            content=message,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=2600,
            parent=self,
        )


def main() -> None:
    app = QApplication(sys.argv)
    window = PlantMSFluentApp()
    window.show()
    window.raise_()
    window.activateWindow()
    _force_foreground_window(int(window.winId()))
    sys.exit(app.exec())


def _force_foreground_window(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.ShowWindow(hwnd, 9)
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except OSError:
        return


if __name__ == "__main__":
    main()




