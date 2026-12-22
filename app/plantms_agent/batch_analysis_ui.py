"""Editable sample sheet and resumable serial execution, with no model calls."""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                              QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                              QVBoxLayout, QHeaderView, QAbstractItemView)

from .application.batch_analysis_service import BatchAnalysisService
from .analysis_form import match_parameter_summary, optical_request_summary


class BatchAnalysisDialog(QDialog):
    openRun = Signal(str)
    runStarted = Signal(str)

    def __init__(self, agent, template, parent=None):
        super().__init__(parent)
        self.service = BatchAnalysisService(agent)
        self.template = dict(template)
        self._known_run_ids = set()
        self.setWindowTitle('批量分析 · 本地 MS1+MS2 串行队列')
        self.resize(1180, 700)
        self.setStyleSheet('QDialog{background:#f7f7f8;} QPushButton{min-height:32px;padding:0 10px;border:1px solid #d4d4d8;border-radius:6px;background:white;} QPushButton:disabled{color:#a1a1aa;background:#f4f4f5;} QPushButton#batchStart{background:#27272a;color:white;} QTableWidget{background:white;alternate-background-color:#fafafa;gridline-color:#e4e4e7;}')
        layout = QVBoxLayout(self)
        note = QLabel('添加多个WIFF，自动配对SCAN。植物、部位、花色苷和极性可逐行修改。\n'
                      '使用新建分析页的MS库与误差参数；不复用单样品高级输入，不调用联网模型。\n'
                      '完成后的自动缓存清理沿用项目总览设置。关闭此窗口仅隐藏视图，队列继续；暂停请点“暂停后续”。')
        note.setWordWrap(True)
        layout.addWidget(note)
        controls = QHBoxLayout()
        self._edit_buttons = []
        for label, callback in [('添加WIFF', self.add_files), ('扫描文件夹', self.add_folder), ('移除选中行', self.remove_rows)]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            self._edit_buttons.append(button)
            controls.addWidget(button)
        self.history = QComboBox()
        self.history.addItem('新建批次', '')
        for batch in self.service.list():
            self.history.addItem(batch['batch_id'], batch['batch_id'])
        self.history.activated.connect(self.restore_batch)
        controls.addStretch(1)
        controls.addWidget(QLabel('恢复批次：'))
        controls.addWidget(self.history)
        layout.addLayout(controls)
        common = QHBoxLayout()
        self.common_plant = QLineEdit(str(template.get('plant') or ''))
        self.common_plant.setPlaceholderText('公共植物 / 品种')
        self.common_part = QLineEdit(str(template.get('plant_part') or ''))
        self.common_part.setPlaceholderText('公共部位，例如果实')
        self.common_flower = QComboBox()
        for label, value in [('未知 / 未检测', 'unknown'), ('含花青素', 'flower'), ('不含花青素', 'nonflower')]:
            self.common_flower.addItem(label, value)
        from .domain.sample_request import canonical_anthocyanin_state
        state = canonical_anthocyanin_state(str(template.get('flower_state') or 'unknown'))
        self.common_flower.setCurrentIndex(max(0, self.common_flower.findData(state)))
        self.common_polarity = QComboBox()
        for label, value in [('请选择极性', ''), ('POS 正离子', 'POS'), ('NEG 负离子', 'NEG')]:
            self.common_polarity.addItem(label, value)
        self.common_polarity.setCurrentIndex(max(0, self.common_polarity.findData(template.get('polarity'))))
        for widget in (self.common_plant, self.common_part, self.common_flower, self.common_polarity):
            widget.setMinimumHeight(32)
            common.addWidget(widget)
            self._edit_buttons.append(widget)
        for label, selected in [('应用到全部样品', False), ('仅应用到选中行', True)]:
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, selected=selected: self.apply_common(selected))
            common.addWidget(button)
            self._edit_buttons.append(button)
        layout.addLayout(common)
        self.parameters = QLabel(self._parameter_text(template))
        self.parameters.setWordWrap(True)
        layout.addWidget(self.parameters)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(['样品编号', '植物/品种', '部位', '花色苷', '极性', 'WIFF', 'SCAN', '状态', '任务编号'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(5, 230)
        self.table.setColumnWidth(6, 190)
        layout.addWidget(self.table, 1)
        self.status = QLabel('尚未启动。花色苷可填 unknown / 含花青素 / 不含花青素；极性必须明确 POS 或 NEG。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        for label, callback in [('开始 / 继续队列', self.start), ('暂停后续', self.pause),
                                ('取消未开始项', self.cancel), ('修正选中项', self.edit_selected), ('重试选中项', self.retry), ('打开选中任务', self.open_selected)]:
            button = QPushButton(label)
            if label == '开始 / 继续队列':
                button.setObjectName('batchStart')
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.poll)
        self.timer.start()

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, '选择多个样品WIFF', '', 'SCIEX (*.wiff)')
        self.add_paths(files)

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, '扫描样品文件夹（不递归）')
        if folder:
            self.add_paths([str(p) for p in sorted(Path(folder).iterdir()) if p.is_file() and p.suffix.lower() == '.wiff'])

    @staticmethod
    def _parameter_text(payload):
        return (f"本批参数：{match_parameter_summary(payload, 'MS1')}；"
                f"{match_parameter_summary(payload, 'MS2')}；库 {payload.get('ms_match_sources', '')}。" +
                ('已允许异常周期排除；结果可能为部分数据。' if str(payload.get('allow_partial_conversion', '')).lower() in {'true', '1', 'yes'} else '异常扫描遇错停止。') +
                optical_request_summary(payload)+f" 目标：{payload.get('target_compound_classes','all')}。"+
                '启动前预检查所有行；每个样品使用独立结果目录。')

    def common_values(self):
        return [self.common_plant.text().strip(), self.common_part.text().strip(),
                self.common_flower.currentData(), self.common_polarity.currentData()]

    def apply_common(self, selected=False):
        if self.service.batch_id:
            return
        rows = sorted({item.row() for item in self.table.selectedIndexes()}) if selected else range(self.table.rowCount())
        values = self.common_values()
        for row in rows:
            for column, value in enumerate(values, 1):
                if value:
                    self.table.item(row, column).setText(value)
                    self.table.item(row, column).setToolTip(value)
        self.status.setText('已应用公共信息；空白公共字段不会覆盖现有行，可继续逐行修改。')

    def add_paths(self, paths):
        if self.service.batch_id:
            QMessageBox.information(self, '批次已冻结', '请在恢复批次下拉框选择“新建批次”后添加。')
            return
        for path in paths:
            raw = Path(path)
            if any(self.table.item(i, 5).text().casefold() == str(raw).casefold() for i in range(self.table.rowCount())):
                continue
            companion = next((p for p in raw.parent.iterdir() if p.name.casefold() == (raw.name + '.scan').casefold()), None)
            values = [raw.stem, *self.common_values(),
                      str(raw), str(companion or ''), '待预检查', '']
            index = self.table.rowCount()
            self.table.insertRow(index)
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if column >= 7:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(index, column, item)

    def remove_rows(self):
        if self.service.batch_id:
            return
        for row in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def restore_batch(self):
        self.service.paused = True
        self.service.batch_id = self.history.currentData() or ''
        restored = self.service.load() if self.service.batch_id else None
        self._known_run_ids = {row['run_id'] for row in restored['items'] if row['run_id']} if restored else set()
        self.parameters.setText(self._parameter_text(restored['items'][0]['payload'] if restored else self.template))
        self.table.setRowCount(0)
        for button in self._edit_buttons:
            button.setEnabled(not self.service.batch_id)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers if self.service.batch_id else QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.poll()

    def start(self):
        try:
            if not self.service.batch_id:
                payloads = []
                for i in range(self.table.rowCount()):
                    row = [self.table.item(i, j).text().strip() for j in range(7)]
                    payloads.append({**self.template, **dict(zip(('sample_name', 'plant', 'plant_part', 'flower_state', 'polarity', 'raw_file', 'raw_scan_file'), row))})
                self.service.create(payloads)
                self.history.addItem(self.service.batch_id, self.service.batch_id)
                self.history.setCurrentIndex(self.history.count() - 1)
                self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
                for button in self._edit_buttons:
                    button.setEnabled(False)
                    button.setToolTip('当前批次已冻结；选择“新建批次”后添加或移除样品。')
            self.service.paused = False
            self.poll()
        except Exception as exc:
            QMessageBox.warning(self, '未启动队列', str(exc))

    def pause(self):
        self.service.paused = True
        self.poll()

    def cancel(self):
        if self.service.batch_id:
            self.service.cancel_pending()
            self.poll()

    def retry(self):
        try:
            if self.service.batch_id and self.table.currentRow() >= 0:
                self.service.retry(self.table.currentRow())
                self.poll()
        except Exception as exc:
            QMessageBox.warning(self, '未重试', str(exc))

    def edit_selected(self):
        index=self.table.currentRow()
        if not self.service.batch_id or index<0:return
        row=self.service.load()['items'][index]
        if row['status'] in {'created','running','complete'}:
            QMessageBox.information(self,'不可修改','运行中或已完成项保留原记录。');return
        dialog=QDialog(self);dialog.setWindowTitle('修改待跑项 / 修正后新建重试')
        layout=QVBoxLayout(dialog);fields={}
        for key,label in zip(('sample_name','plant','plant_part','flower_state','polarity','raw_file','raw_scan_file'),
                             ('样品','植物','部位','花色苷状态','极性 POS/NEG','WIFF路径','SCAN路径')):
            layout.addWidget(QLabel(label));edit=QLineEdit(str(row['payload'].get(key,'')));layout.addWidget(edit);fields[key]=edit
        save=QPushButton('重新预检并保存');layout.addWidget(save)
        def apply():
            try:self.service.edit_or_retry(index,{k:v.text().strip() for k,v in fields.items()})
            except Exception as exc:QMessageBox.warning(dialog,'未保存',str(exc));return
            dialog.accept();self.poll()
        save.clicked.connect(apply);dialog.exec()

    def open_selected(self):
        row = self.table.currentRow()
        if self.service.batch_id and row >= 0:
            run_id = self.service.load()['items'][row]['run_id']
            if run_id:
                self.openRun.emit(run_id)

    def poll(self):
        if not self.service.batch_id:
            return
        try:
            batch = self.service.tick(schedule=False)
            selection = self.table.currentRow()
            self.table.setRowCount(len(batch['items']))
            labels = {'queued': '排队', 'created': '启动中', 'running': '运行中', 'complete': '完成', 'failed': '失败',
                      'blocked': '阻塞', 'needs_user': '需补充', 'paused_review': '待复核', 'cancelled': '已取消', 'unavailable': '不可用'}
            for i, item in enumerate(batch['items']):
                if item['run_id'] and item['run_id'] not in self._known_run_ids:
                    self._known_run_ids.add(item['run_id'])
                    self.runStarted.emit(item['run_id'])
                payload = item['payload']
                values = [payload.get(k, '') for k in ('sample_name', 'plant', 'plant_part', 'flower_state', 'polarity', 'raw_file', 'raw_scan_file')]
                values += [labels.get(item['status'], item['status']), item['run_id']]
                for j, value in enumerate(values):
                    cell = QTableWidgetItem(str(value))
                    cell.setToolTip(item['message'] if j == 7 else str(value))
                    self.table.setItem(i, j, cell)
            if selection >= 0:
                self.table.selectRow(selection)
            pending = sum(row['status'] == 'queued' for row in batch['items'])
            done = sum(row['status'] == 'complete' for row in batch['items'])
            attention = sum(row['status'] in {'failed', 'blocked', 'needs_user', 'paused_review', 'invalid', 'unavailable'} for row in batch['items'])
            self.status.setText(f"批次 {batch['batch_id']} · 完成 {done} · 排队 {pending} · 需处理 {attention} · " +
                                ('已暂停后续调度' if self.service.paused else '有任务记录不可读，已保护后续调度' if batch['unreadable_run_records'] else '等待当前运行任务结束' if batch['waiting_for_running_job'] else '队列调度中' if pending else '队列结束；需处理项未自动算作完成'))
        except Exception as exc:
            self.service.paused = True
            self.status.setText(f'队列已暂停：{exc}')

    def closeEvent(self, event):
        # Main-window scheduler owns dispatch, not this view's lifetime.
        self.hide()
        event.ignore()
