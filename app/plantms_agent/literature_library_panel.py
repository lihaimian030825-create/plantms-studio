"""Desktop library visibility and bounded berry metadata discovery."""
from __future__ import annotations
import csv
import html
import importlib.util
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit, QComboBox, QTableWidget, QTableWidgetItem, QTabWidget, QHeaderView, QPlainTextEdit
from .berry_discovery import discover_berries
from .workspace_theme import apply_workspace_theme

DISPLAY_LABELS = {
    'source_checked_screening': '来源复验通过／仅筛查', 'human_reviewed_screening': '人工核对通过／仅筛查',
    'review_required': '待审，不参与默认匹配', 'metadata_candidate_not_ms_evidence': '待核对全文／非 MS 证据',
    'explicit_observed_column': '原文实测前体',
    'reported_precursor_ion_column_observed_vs_calculated_not_explicit': '原文报告前体／实测理论未明示',
    'outside_parentheses_mass_distinguished_by_source_footnote': '括号外报告质量',
    'separate_theoretical_column_present': '报告质量／另有理论列',
    'confirmed_exact_column_selected_instead_of_measured': '误选理论质量列，待修订',
    'exact_label_mass_role_unresolved': 'Exact 质量角色待核对',
    'open_access_metadata_flag': '题录标记开放／仍需核实许可',
    'institution_or_manual_review': '机构／人工获取',
    'license_and_institution_check_required': '权限与许可待核实',
}


def display_value(value):
    raw = str(value or '')
    return DISPLAY_LABELS.get(raw, re.sub(r'<[^>]+>', '', html.unescape(raw)))


class LiteratureLibraryPanel(QWidget):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.candidate_path = config.knowledge_base_dir / 'berry_literature_discovery/berry_candidates.json'
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='berry-metadata')
        self.future = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索名称、DOI、论文、排除原因或浆果种类')
        self.search.textChanged.connect(self.refresh)
        controls.addWidget(self.search, 1)
        self.filter = QComboBox()
        self.filter.addItems(['默认可筛查', '待审／不可用证据', '全部文献证据'])
        self.filter.currentIndexChanged.connect(self.refresh)
        controls.addWidget(self.filter)
        reload_button = QPushButton('刷新本机库')
        reload_button.clicked.connect(self.reload)
        controls.addWidget(reload_button)
        self.discover_button = QPushButton('检索六类浆果文献题录')
        self.discover_button.clicked.connect(self.start_discovery)
        controls.addWidget(self.discover_button)
        layout.addLayout(controls)
        self.status = QLabel('只检索公开题录；全文权限需另核实。验证码和访问拦截会暂停该来源，不自动重试。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.tabs = QTabWidget()
        self.library = self.table(['化合物', '参考前体 m/z', '碎片数', '极性', '质量角色', '证据状态', '待审原因', '来源位置', 'DOI', '库来源'])
        self.candidates = self.table(['浆果方向', '论文题名', '年份', '期刊', '来源', '访问状态', '审核状态', 'DOI'])
        self.tabs.addTab(self.library, '公开与私有文献证据')
        self.tabs.addTab(self.candidates, '浆果补库候选（非 MS 证据）')
        layout.addWidget(self.tabs, 1)
        detail_actions = QHBoxLayout()
        open_source = QPushButton('打开所选文献（机构登录／验证码由你操作）')
        open_source.clicked.connect(self.open_source)
        detail_actions.addWidget(open_source)
        layout.addLayout(detail_actions)
        self.detail = QPlainTextEdit('选择一行查看完整来源和待审原因。')
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(140)
        layout.addWidget(self.detail)
        self.library.itemSelectionChanged.connect(self.show_detail)
        self.candidates.itemSelectionChanged.connect(self.show_detail)
        self.tabs.currentChanged.connect(self.show_detail)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.poll)
        self.reload()
        apply_workspace_theme(self, embedded=True)

    @staticmethod
    def table(headers):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().setDefaultSectionSize(30)
        return table

    def reload(self):
        self.rows = []
        warnings = []
        counts = {}
        try:
            spec = importlib.util.spec_from_file_location('_plantms_ui_literature_policy', self.config.scripts_dir / 'literature_screening_policy.py')
            policy = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(policy)
        except (OSError, ImportError, AttributeError) as exc:
            policy = None
            warnings.append('筛查门无法读取；不能把记录计为可用')
        for origin, path in (
            ('公开随附库', self.config.skill_dir / 'resources/literature_ms_evidence_v4/literature_ms_evidence.csv'),
            ('本机私有库', self.config.knowledge_base_dir / 'private_literature_ms_library/private_literature_ms_evidence.csv'),
        ):
            source_rows = []
            snapshot_block = ''
            if path.is_file():
                try:
                    with path.open(encoding='utf-8-sig', newline='') as handle:
                        source_rows = list(csv.DictReader(handle))
                    if policy is not None:
                        policy.check_library_snapshot(path)
                    else:
                        snapshot_block = '筛查门无法读取'
                except (OSError, ValueError) as exc:
                    snapshot_block = '文件或版本校验失败：' + str(exc)
                    warnings.append(origin + '：' + snapshot_block)
            for row in source_rows:
                reason = snapshot_block or (policy.literature_gate_reason(row) if policy is not None else '筛查门无法读取')
                row['_library_origin'] = origin
                row['_screening_available'] = not bool(reason)
                if reason:
                    row['screening_exclusion_reason'] = reason
            counts[origin] = (len(source_rows), sum(row['_screening_available'] for row in source_rows))
            self.rows.extend(source_rows)
        self.candidate_rows = []
        candidate_source = self.candidate_path if self.candidate_path.is_file() else self.config.skill_dir / 'resources/berry_literature_discovery_v1/berry_candidates.json'
        if candidate_source.is_file():
            try:
                payload = json.loads(candidate_source.read_text(encoding='utf-8'))
                self.candidate_rows = payload.get('records', [])
            except (OSError, ValueError):
                self.status.setText('候选题录无法读取；请检查本机候选文件，不能按零候选视为正常。')
        usable = sum(row['_screening_available'] for row in self.rows)
        public, private = counts['公开随附库'], counts['本机私有库']
        self.summary.setText(f'默认可筛查 {usable} 条 = 公开 {public[1]} + 私有 {private[1]}；库存 {len(self.rows)} 条，待审／不可用 {len(self.rows)-usable} 条。\n候选题录 {len(self.candidate_rows)} 篇（非 MS 证据）；以上不是独立化合物数量，也不是身份确证数量。')
        self.summary.setToolTip(f'公开库存 {public[0]} 条；私有库存 {private[0]} 条。来源筛查门与匹配引擎使用相同规则。')
        if warnings:
            self.status.setText('\n'.join(warnings))
        else:
            self.status.setText('本机匹配库已重新读取。来源复验通过仅用于筛查；正式人工准入另行记录。')
        self.refresh()

    def refresh(self, *_):
        query = self.search.text().strip().lower()
        mode = self.filter.currentIndex()
        library = [row for row in self.rows if (mode == 2 or row.get('_screening_available', False) == (mode == 0)) and (not query or query in ' '.join(str(v) for v in row.values()).lower())]
        candidates = [row for row in self.candidate_rows if not query or query in ' '.join(str(v) for v in row.values()).lower()]
        self.populate(self.library, library, ['compound_name', 'precursor_mz', 'source_independent_fragment_count', 'polarity', 'precursor_mass_role', 'evidence_review_status', 'screening_exclusion_reason', 'source_location', 'doi', '_library_origin'])
        self.populate(self.candidates, candidates, ['species', 'title', 'year', 'journal', 'providers', 'access_status', 'review_status', 'doi'])

    @staticmethod
    def populate(table, rows, fields):
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                for col, field in enumerate(fields):
                    item = QTableWidgetItem(display_value(row.get(field, '')))
                    item.setToolTip(str(row.get(field, '')))
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, row)
                    table.setItem(index, col, item)
            table.setColumnWidth(0, 180)
            table.setColumnWidth(1, 280 if fields[1] == 'title' else 130)
        finally:
            table.setUpdatesEnabled(True)

    def selected(self):
        table = self.library if self.tabs.currentIndex() == 0 else self.candidates
        item = table.item(table.currentRow(), 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else {}

    def show_detail(self, *_):
        row = self.selected()
        if not row:
            return
        labels = {'article_title': '论文题名', 'title': '论文题名', 'doi': 'DOI', 'source_location': '原文定位', 'table_caption': '表格标题', 'source_precursor_raw': '前体原文', 'source_fragments_raw': '碎片原文', 'screening_exclusion_reason': '待审原因', 'review_status': '审核状态'}
        self.detail.setPlainText('\n'.join(f'{labels[key]}：{display_value(row.get(key)) or "未报告"}' for key in labels if key in row))

    def open_source(self):
        row = self.selected()
        url = row.get('reference_url') or ('https://doi.org/' + row['doi'] if row.get('doi') else '')
        if url.startswith(('https://', 'http://')):
            QDesktopServices.openUrl(QUrl(url))

    def start_discovery(self):
        if self.future is not None:
            return
        self.discover_button.setEnabled(False)
        self.status.setText('正在查询公开元数据：六类浆果，每来源每类最多 30 条；不下载全文，不自动入 MS 库。')
        self.future = self.pool.submit(discover_berries, self.candidate_path, 30)
        self.timer.start()

    def poll(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.timer.stop()
        self.discover_button.setEnabled(True)
        try:
            payload = future.result()
            self.reload()
            self.status.setText(f'本轮候选 {payload["candidate_count"]} 篇，新增 MS 证据 0 条；检索未穷尽。' + ('\n' + '\n'.join(str(error) for error in payload['errors']) if payload['errors'] else ' 下一步核对果实相关性、全文及补充材料。'))
            self.tabs.setCurrentIndex(1)
        except Exception as exc:
            self.status.setText(f'题录检索失败：{exc}；不能按零候选视为检索成功。')
