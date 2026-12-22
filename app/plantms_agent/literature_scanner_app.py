from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CardWidget,
    CaptionLabel,
    FluentIcon as FIF,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    StrongBodyLabel,
    Theme,
    setTheme,
)

from . import __version__
from .config import AppConfig
from .workspace_theme import apply_workspace_theme
from .literature_scanner import (
    AI_TEXT_SUFFIXES,
    SUPPORTED_SUFFIXES,
    LiteratureScanResult,
    LiteratureScanSettings,
    MiniLiteratureExtractor,
    run_literature_scan,
)


class _ScannerSignals(QObject):
    progress = Signal(str, object)
    finished = Signal(object)
    failed = Signal(str)
    probe_finished = Signal(str)
    probe_failed = Signal(str)


class LiteratureScannerWindow(QWidget):
    def __init__(
        self,
        config: AppConfig,
        *,
        inputs: list[Path] | None = None,
        out_dir: Path | None = None,
        model: str | None = None,
        embedded: bool = False,
    ) -> None:
        super().__init__()
        self.config = config.with_updates(ai_model=model) if model else config
        self.embedded = embedded
        self.model = self.config.ai_model
        self.out_dir = (out_dir or config.knowledge_base_dir / "private_literature_ms_library").resolve()
        self._last_output_dir = self.out_dir
        self.inputs: list[Path] = []
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="plantms-literature-scanner")
        self.signals = _ScannerSignals(self)
        self.signals.progress.connect(self._on_progress)
        self.signals.finished.connect(self._on_finished)
        self.signals.failed.connect(self._on_failed)
        self.signals.probe_finished.connect(self._on_probe_finished)
        self.signals.probe_failed.connect(self._on_probe_failed)
        self._scan_future: Future[LiteratureScanResult] | None = None
        self._probe_future: Future[str] | None = None
        self._probe_settings: tuple[str, str] | None = None

        # The scanner is also embedded in PlantMS Studio.  Changing the
        # process-wide Fluent theme here makes the parent window repaint and
        # can produce flicker/layout jumps.  Standalone mode keeps the old
        # behaviour; embedded mode inherits the host design system.
        if not embedded:
            setTheme(Theme.LIGHT)
        if embedded:
            self.setMinimumHeight(610)
        else:
            self.setWindowTitle("PlantMS 文献扫描器 · MS1/MS2 表格准入")
            self.resize(1120, 760)
            self.setMinimumSize(900, 640)
        self.setStyleSheet(
            ("QWidget{font-family:'Microsoft YaHei UI';background:transparent;color:#17212b;}"
             if embedded else "QWidget{font-family:'Microsoft YaHei UI';background:#f5f7f8;color:#17212b;}")
            +
            "QLabel{background:transparent;}"
            "CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}"
            "QTableWidget{background:#ffffff;border:1px solid #dfe5ec;alternate-background-color:#f8fafc;"
            "selection-background-color:#0f766e;selection-color:#ffffff;}"
            "QTableWidget::item{padding:6px;border:none;}"
            "QHeaderView::section{background:#f8fafc;color:#475467;font-weight:800;border:none;"
            "border-bottom:1px solid #dfe5ec;padding:8px;}"
        )
        self._build()
        apply_workspace_theme(self, embedded=embedded)
        self.add_inputs(inputs or [])

    def _build(self) -> None:
        root = QVBoxLayout(self)
        if self.embedded:
            root.setContentsMargins(0, 0, 0, 0)
        else:
            root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(10)

        if not self.embedded:
            header = CardWidget()
            header_row = QHBoxLayout(header)
            header_row.setContentsMargins(14, 11, 14, 11)
            mark = QLabel("L")
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setFixedSize(38, 38)
            mark.setFont(QFont("Microsoft YaHei UI", 18, QFont.Weight.Bold))
            mark.setStyleSheet("background:#0f766e;color:#ffffff;border-radius:7px;")
            header_row.addWidget(mark)
            copy = QVBoxLayout()
            copy.setSpacing(2)
            copy.addWidget(StrongBodyLabel("PlantMS 文献扫描器"))
            subtitle = CaptionLabel("批量提取论文中的显式 MS1/MS2 表格，经过本地硬审计后写入私有库")
            subtitle.setStyleSheet("color:#667085;")
            copy.addWidget(subtitle)
            header_row.addLayout(copy, 1)
            model_badge = QLabel(self.model)
            self.model_badge = model_badge
            model_badge.setStyleSheet(
                "background:#e6f5f2;color:#0f5f58;border:1px solid #b7ddd7;border-radius:6px;"
                "font-weight:800;padding:5px 9px;"
            )
            header_row.addWidget(model_badge)
            root.addWidget(header)

        controls = CardWidget()
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(14, 11, 14, 12)
        controls_layout.setSpacing(8)
        controls_layout.addWidget(StrongBodyLabel("输入与传输边界"))
        privacy = CaptionLabel(
            "HTML/XML/CSV/TSV只在本机解析。PDF/TXT/MD仅发送筛出的疑似MS表格文字片段；"
            "不会发送WIFF、mzML、MGF、完整结果表或API Key。"
        )
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color:#0f5f58;font-weight:700;")
        controls_layout.addWidget(privacy)

        button_row = QHBoxLayout()
        add_files = PushButton(FIF.DOCUMENT, "添加文件")
        add_files.clicked.connect(self._choose_files)
        add_folder = PushButton(FIF.FOLDER, "添加目录")
        add_folder.clicked.connect(self._choose_folder)
        remove_selected = PushButton(FIF.DELETE, "移除所选")
        remove_selected.clicked.connect(self._remove_selected)
        button_row.addWidget(add_files)
        button_row.addWidget(add_folder)
        button_row.addWidget(remove_selected)
        button_row.addStretch(1)
        advanced_toggle = PushButton(FIF.SETTING, "处理设置")
        advanced_toggle.setCheckable(True)
        if self.embedded:
            button_row.addWidget(advanced_toggle)
        controls_layout.addLayout(button_row)

        advanced = QWidget()
        advanced_layout = QVBoxLayout(advanced)
        advanced_layout.setContentsMargins(0, 2, 0, 0)
        advanced_layout.setSpacing(6)
        model_row = QHBoxLayout()
        self.ai_toggle = QCheckBox(f"使用 {self.model} 处理PDF/TXT/MD")
        self.ai_toggle.setChecked(True)
        model_row.addWidget(self.ai_toggle)
        model_row.addStretch(1)
        self.probe_button = PushButton(FIF.SYNC, "测试模型")
        self.probe_button.clicked.connect(self._probe_model)
        model_row.addWidget(self.probe_button)
        advanced_layout.addLayout(model_row)

        endpoint = CaptionLabel(f"API服务：{self.config.ai_base_url}　输出目录：{self.out_dir}")
        self.endpoint_label = endpoint
        endpoint.setWordWrap(True)
        endpoint.setStyleSheet("color:#667085;")
        advanced_layout.addWidget(endpoint)
        self.model_status = CaptionLabel("模型尚未探测；本地结构化表格扫描不依赖模型。")
        self.model_status.setStyleSheet("color:#475467;font-weight:700;")
        advanced_layout.addWidget(self.model_status)
        advanced.setVisible(not self.embedded)
        advanced_toggle.toggled.connect(advanced.setVisible)
        controls_layout.addWidget(advanced)
        root.addWidget(controls)

        self.file_table = QTableWidget(0, 4)
        self.file_table.setHorizontalHeaderLabels(["文件", "格式", "处理路线", "状态"])
        self.file_table.verticalHeader().setVisible(False)
        self.file_table.setAlternatingRowColors(True)
        self.file_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.file_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header = self.file_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.file_table, 1)

        status_card = CardWidget()
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(14, 10, 14, 12)
        status_layout.setSpacing(7)
        status_top = QHBoxLayout()
        self.summary = StrongBodyLabel("等待输入")
        status_top.addWidget(self.summary, 1)
        self.history_button = PushButton(FIF.HISTORY, "导入历史")
        self.history_button.clicked.connect(self._open_history)
        status_top.addWidget(self.history_button)
        self.rejections_button = PushButton(FIF.DOCUMENT, "拒绝记录")
        self.rejections_button.clicked.connect(self._open_rejections)
        status_top.addWidget(self.rejections_button)
        open_output = PushButton(FIF.FOLDER, "打开结果目录")
        open_output.clicked.connect(self._open_output)
        status_top.addWidget(open_output)
        self.start_button = PrimaryPushButton(FIF.PLAY, "开始扫描")
        self.start_button.clicked.connect(self._start_scan)
        status_top.addWidget(self.start_button)
        status_layout.addLayout(status_top)
        self.progress_bar = ProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        status_layout.addWidget(self.progress_bar)
        self.detail = CaptionLabel("选择文件或目录；程序会分别统计全文、表格、AI候选、准入、拒绝和DOI。")
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet("color:#667085;")
        status_layout.addWidget(self.detail)
        root.addWidget(status_card)

    def add_inputs(self, paths: list[Path]) -> None:
        known = {str(path).lower() for path in self.inputs}
        for raw_path in paths:
            path = Path(raw_path).resolve()
            if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            if str(path).lower() in known:
                continue
            self.inputs.append(path)
            known.add(str(path).lower())
        self._refresh_table()

    def _refresh_table(self, statuses: dict[str, tuple[str, str]] | None = None) -> None:
        statuses = statuses or {}
        self.file_table.setRowCount(len(self.inputs))
        for row_index, path in enumerate(self.inputs):
            suffix = path.suffix.lower()
            route = "本地结构化解析" if suffix not in AI_TEXT_SUFFIXES else "Mini候选提取 + 本地准入"
            status, reason = statuses.get(str(path), ("等待", ""))
            values = [path.name, suffix.lstrip(".").upper(), route, reason or status]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(str(path) if column == 0 else value)
                self.file_table.setItem(row_index, column, item)
        self.summary.setText(f"已选择 {len(self.inputs)} 个文件")

    def _choose_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择待扫描文献",
            "",
            "文献与表格 (*.pdf *.txt *.md *.html *.htm *.xml *.csv *.tsv *.xlsx *.docx);;全部文件 (*.*)",
        )
        self.add_inputs([Path(value) for value in files])

    def choose_files(self) -> None:
        self._choose_files()

    def _choose_folder(self) -> None:
        value = QFileDialog.getExistingDirectory(self, "选择文献目录", "")
        if not value:
            return
        root = Path(value)
        self.add_inputs([path for path in root.rglob("*") if path.is_file()])

    def _remove_selected(self) -> None:
        selected = sorted({index.row() for index in self.file_table.selectedIndexes()}, reverse=True)
        for row in selected:
            if 0 <= row < len(self.inputs):
                self.inputs.pop(row)
        self._refresh_table()

    def apply_config(self, config: AppConfig) -> None:
        """Update future jobs; running jobs already captured immutable settings."""
        changed = (self.model, self.config.ai_base_url) != (config.ai_model, config.ai_base_url)
        if self.out_dir == (self.config.knowledge_base_dir / "private_literature_ms_library").resolve():
            self.out_dir = (config.knowledge_base_dir / "private_literature_ms_library").resolve()
        self.config = config
        self.model = config.ai_model
        self.ai_toggle.setText(f"使用 {self.model} 处理PDF/TXT/MD")
        self.endpoint_label.setText(f"API服务：{config.ai_base_url}　输出目录：{self.out_dir}")
        if hasattr(self, "model_badge"):
            self.model_badge.setText(self.model)
        if changed:
            self.model_status.setText("模型设置已更新，尚未探测；在途任务保留原设置，新任务使用新设置。")
            self.model_status.setStyleSheet("color:#475467;font-weight:700;")

    def _probe_model(self) -> None:
        if self._probe_future is not None and not self._probe_future.done():
            return
        self.probe_button.setEnabled(False)
        self.model_status.setText(f"正在测试 {self.model}，不发送论文内容……")
        self._probe_settings = (self.model, self.config.ai_base_url)
        extractor = MiniLiteratureExtractor(self.config, model=self.model)
        self._probe_future = self.executor.submit(extractor.probe)
        self._probe_future.add_done_callback(self._probe_done)

    def _probe_done(self, future: Future[str]) -> None:
        try:
            result = future.result()
        except Exception as exc:
            self.signals.probe_failed.emit(str(exc))
        else:
            self.signals.probe_finished.emit(result)

    def _on_probe_finished(self, status: str) -> None:
        self.probe_button.setEnabled(True)
        if self._probe_settings != (self.model, self.config.ai_base_url):
            self.model_status.setText("旧设置探测已结束；当前新模型／地址尚未探测。")
            self.model_status.setStyleSheet("color:#475467;font-weight:700;")
            return
        self.model_status.setText(f"模型可用：{self.model} · {status}")
        self.model_status.setStyleSheet("color:#067647;font-weight:700;")

    def _on_probe_failed(self, reason: str) -> None:
        self.probe_button.setEnabled(True)
        if self._probe_settings != (self.model, self.config.ai_base_url):
            self.model_status.setText("旧设置探测失败；当前新模型／地址尚未探测。")
            self.model_status.setStyleSheet("color:#475467;font-weight:700;")
            return
        self.model_status.setText(f"模型阻塞：{reason}")
        self.model_status.setStyleSheet("color:#b42318;font-weight:700;")

    def _start_scan(self) -> None:
        if self._scan_future is not None and not self._scan_future.done():
            return
        if not self.inputs:
            QMessageBox.warning(self, "没有输入", "请先添加文献文件或目录。")
            return
        ai_files = [path for path in self.inputs if path.suffix.lower() in AI_TEXT_SUFFIXES]
        ai_enabled = self.ai_toggle.isChecked() and bool(ai_files)
        if ai_enabled:
            answer = QMessageBox.question(
                self,
                "确认发送候选表格片段",
                f"将从 {len(ai_files)} 个PDF/TXT/MD中筛选疑似MS表格文字，并发送到\n"
                f"{self.config.ai_base_url}\n使用模型 {self.model}。\n\n"
                "不会发送完整原始质谱数据或API Key。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.start_button.setEnabled(False)
        self.probe_button.setEnabled(False)
        self.progress_bar.setValue(2)
        self.summary.setText("扫描运行中")
        self.detail.setText("正在执行本地解析、候选片段提取和准入审计……")
        settings = LiteratureScanSettings(
            inputs=tuple(self.inputs),
            out_dir=self.out_dir,
            ai_enabled=ai_enabled,
            model=self.model,
        )
        self._scan_future = self.executor.submit(
            run_literature_scan,
            settings,
            self.config,
            progress=lambda event, payload: self.signals.progress.emit(event, payload),
        )
        self._scan_future.add_done_callback(self._scan_done)

    def _scan_done(self, future: Future[LiteratureScanResult]) -> None:
        try:
            result = future.result()
        except Exception as exc:
            self.signals.failed.emit(str(exc))
        else:
            self.signals.finished.emit(result)

    def _on_progress(self, event: str, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        if event == "published_library_staging":
            self.detail.setText(str(data.get("message", "新提取结果保存到待审核区，已发布库保持不变。")))
        elif event == "structured_started":
            self.progress_bar.setValue(12)
            self.detail.setText(f"正在本地解析 {data.get('files', 0)} 个结构化文件……")
        elif event == "structured_finished":
            self.progress_bar.setValue(32)
            self.detail.setText(
                f"结构化扫描：准入 {data.get('accepted_rows_this_run', 0)} 行，"
                f"拒绝 {data.get('rejected_rows_this_run', 0)} 行。"
            )
        elif event == "ai_started":
            self.progress_bar.setValue(40)
            self.detail.setText(f"正在用 {data.get('model', self.model)} 提取 {data.get('snippets', 0)} 个候选片段……")
        elif event == "ai_progress":
            completed = int(data.get("completed", 0) or 0)
            total = max(1, int(data.get("total", 1) or 1))
            self.progress_bar.setValue(40 + int(45 * completed / total))
            self.detail.setText(
                f"AI片段 {completed}/{total}；缓存 {data.get('cache_hits', 0)}；"
                f"已提取候选 {data.get('candidate_rows', 0)} 行，尚未通过准入。"
            )
        elif event == "ai_blocked":
            self.progress_bar.setValue(55)
            self.detail.setText(f"AI路线阻塞：{data.get('reason', 'unknown')}；本地结构化路线继续保留。")
        elif event == "quality_started":
            self.progress_bar.setValue(88)
            self.detail.setText(f"正在审计 {data.get('rows', 0)} 条准入记录的字段完整性和冲突……")
        elif event == "quality_finished":
            self.progress_bar.setValue(94)
            self.detail.setText(f"质量审计：{data.get('status', 'unknown')}")
        elif event == "fulltext_audit_started":
            self.progress_bar.setValue(6)
            self.detail.setText(f"正在核对 {data.get('files', 0)} 篇正文、页数、章节和补充材料……")

    def _on_finished(self, result: LiteratureScanResult) -> None:
        self._last_output_dir = result.manifest_path.parent
        self.start_button.setEnabled(True)
        self.probe_button.setEnabled(True)
        self.progress_bar.setValue(100)
        statuses = {
            row.get("source_file", ""): (row.get("status", ""), row.get("reason", ""))
            for row in result.file_rows
        }
        self._refresh_table(statuses)
        self.summary.setText(
            f"提取通过 {result.accepted_rows_this_run} 行 · 拒绝 {result.rejected_rows_this_run} 行 · "
            f"待审核数据 {result.total_private_evidence_rows} 行（非正式库新增）"
        )
        self.detail.setText(
            f"批次：{result.import_run_id}；状态：{result.status}；模型：{result.model_status}；"
            f"发送片段 {result.snippets_sent} 个；"
            f"缓存命中 {result.cache_hits} 个；本批输出 DOI {result.distinct_dois} 个；"
            f"质量审计：{result.quality_status}。尚未发布，不自动用于鉴定。保存位置：{self._last_output_dir}"
        )
        self.detail.setStyleSheet(
            "color:#067647;font-weight:700;" if result.status.startswith("complete") else "color:#b54708;font-weight:700;"
        )

    def _on_failed(self, reason: str) -> None:
        self.start_button.setEnabled(True)
        self.probe_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.summary.setText("扫描未完成")
        self.detail.setText(reason)
        self.detail.setStyleSheet("color:#b42318;font-weight:700;")

    def _open_output(self) -> None:
        self._last_output_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(self._last_output_dir))  # type: ignore[attr-defined]
        except OSError as exc:
            QMessageBox.warning(self, "打开失败", str(exc))

    def _open_history(self) -> None:
        history_dir = self._last_output_dir / "import_history"
        history_dir.mkdir(parents=True, exist_ok=True)
        target = self._last_output_dir / "literature_import_runs.csv"
        if not target.exists():
            target = history_dir
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except OSError as exc:
            QMessageBox.warning(self, "打开失败", str(exc))

    def _open_rejections(self) -> None:
        path = self._last_output_dir / "private_literature_ms_rejections.csv"
        if not path.exists():
            QMessageBox.information(self, "暂无拒绝记录", "当前文献库还没有拒绝记录。")
            return
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except OSError as exc:
            QMessageBox.warning(self, "打开失败", str(exc))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override.
        self.executor.shutdown(wait=False, cancel_futures=False)
        super().closeEvent(event)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PlantMS private literature MS table scanner")
    parser.add_argument("--inputs", nargs="*", type=Path, default=[])
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--model", default="")
    parser.add_argument("--smoke-test", type=Path)
    return parser


def write_smoke_test(output: Path, config: AppConfig) -> None:
    import pypdf

    payload = {
        "status": "pass",
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
        "skill_dir": str(config.skill_dir),
        "python_exe": str(config.python_exe),
        "config_problems": config.validate(),
        "literature_ai_model": config.literature_ai_model,
        "pypdf_version": pypdf.__version__,
        "required_scripts": {
            name: (config.scripts_dir / name).is_file()
            for name in (
                "scan_local_literature_ms_tables.py",
                "build_private_literature_ms_library.py",
                "audit_literature_extraction_quality.py",
            )
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    config = AppConfig.load()
    if args.smoke_test is not None:
        write_smoke_test(args.smoke_test.resolve(), config)
        return
    app = QApplication.instance() or QApplication([sys.argv[0]])
    window = LiteratureScannerWindow(
        config,
        inputs=list(args.inputs),
        out_dir=args.out_dir,
        model=args.model,
    )
    window.show()
    window.raise_()
    window.activateWindow()
    raise SystemExit(app.exec())
