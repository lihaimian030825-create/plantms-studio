from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, FluentIcon, PrimaryPushButton, PushButton
from plantms_agent.config import AppConfig
from plantms_agent.desktop_fluent_app import PlantMSFluentApp
from plantms_agent.literature_scanner_app import LiteratureScannerWindow
from plantms_agent.workspace_theme import CONTROL_HEIGHT, PAGE_MARGIN, SIDEBAR_WIDTH, TABLE_ROW_HEIGHT, apply_workspace_theme, neutral_surface_style

ROOT = Path(__file__).resolve().parents[2]


class WorkspaceVisualContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisb.ttf"):
            path = Path(r"C:\Windows\Fonts") / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="plantms-visual-test-")
        self.addCleanup(temporary.cleanup)
        isolated = Path(temporary.name)
        self.config = AppConfig(skill_dir=ROOT / "skill", python_exe=Path(sys.executable),
                                run_root=isolated / "runs", knowledge_base_dir=isolated / "kb",
                                pubchem_cache_db=isolated / "kb/cache.sqlite", config_path=isolated / "config.json")

    def window(self):
        with mock.patch.object(AppConfig, "load", return_value=self.config), \
             mock.patch("plantms_agent.ai_agent_ui.AiAgentPage._refresh_key_status"):
            window = PlantMSFluentApp()
        window.timer.stop()
        self.addCleanup(window.ai_agent_page.executor.shutdown, wait=True)
        self.addCleanup(window._cleanup_executor.shutdown, wait=True)
        self.addCleanup(window._dad_probe_executor.shutdown, wait=True)
        self.addCleanup(window.literature_scanner_widget.executor.shutdown, wait=True)
        self.addCleanup(window.close)
        window.resize(1060, 700)
        window.show()
        self.app.processEvents()
        return window

    def test_neutral_normalization_keeps_semantic_colors(self):
        original = "background:#f8fafc;border:1px solid #dfe5ec;color:#b42318;selection-color:#047857;other:#9a3412;"
        result = neutral_surface_style(original)
        self.assertIn("#f7f7f8", result)
        self.assertIn("#e4e4e7", result)
        for status in ("#b42318", "#047857", "#9a3412"):
            self.assertIn(status, result)

    def test_theme_does_not_emit_input_changes_or_modify_values(self):
        root = QWidget()
        self.addCleanup(root.close)
        box = QVBoxLayout(root)
        combo = ComboBox(root); combo.addItems(["POS", "NEG"]); combo.setCurrentText("NEG")
        edit = QLineEdit("synthetic", root)
        button = PushButton("choice", root); button.setCheckable(True); button.setChecked(True)
        for child in (combo, edit, button):
            box.addWidget(child)
        events = []
        combo.currentTextChanged.connect(lambda *_: events.append("combo"))
        edit.textChanged.connect(lambda *_: events.append("text"))
        button.toggled.connect(lambda *_: events.append("choice"))
        apply_workspace_theme(root)
        self.assertEqual(events, [])
        self.assertEqual(combo.currentText(), "NEG")
        self.assertEqual(edit.text(), "synthetic")
        self.assertTrue(button.isChecked())

    def test_icon_buttons_reserve_text_padding(self):
        root = QWidget(); self.addCleanup(root.close)
        button = PushButton(FluentIcon.ADD, "synthetic action", root)
        primary = PrimaryPushButton(FluentIcon.PLAY, "synthetic start", root)
        apply_workspace_theme(root)
        for child in (button, primary):
            self.assertTrue(child.property("hasIcon"))
            self.assertIn('hasIcon="true"', child.styleSheet())
            self.assertIn("padding-left:32px", child.styleSheet())
            self.assertEqual(child.height(), CONTROL_HEIGHT)

    def test_navigation_keeps_all_existing_routes_and_selection(self):
        window = self.window()
        sidebar = window.findChild(QWidget, "navigationSidebar")
        self.assertEqual(sidebar.width(), SIDEBAR_WIDTH)
        self.assertEqual(window.right_tabs.count(), 9)
        for index, button in window.nav_buttons.items():
            button.click()
            self.assertEqual(window.right_tabs.currentIndex(), index)
            self.assertTrue(button.isChecked())
            self.assertEqual(button.height(), CONTROL_HEIGHT)

    def test_business_page_titles_have_one_visual_scale(self):
        window = self.window()
        for index in range(window.right_tabs.count()):
            window.right_tabs.setCurrentIndex(index)
            self.app.processEvents()
            titles = [label for label in window.right_tabs.widget(index).findChildren(QLabel)
                      if label.property("visualRole") == "pageTitle" and label.isVisible()]
            self.assertTrue(titles, f"page {index} has no visible title")
            self.assertTrue(all(label.font().pixelSize() == 22 for label in titles))

    def test_full_page_margins_are_aligned(self):
        window = self.window()
        for index in (window.history_tab_index, window.overview_tab_index, window.system_tab_index):
            page = window.right_tabs.widget(index)
            if isinstance(page, QScrollArea):
                page = page.widget()
            margins = page.layout().contentsMargins()
            self.assertEqual((margins.left(), margins.top(), margins.right(), margins.bottom()), (PAGE_MARGIN,) * 4)

    def test_tables_share_header_and_row_density(self):
        window = self.window()
        for table in window.findChildren(QTableWidget):
            self.assertEqual(table.verticalHeader().defaultSectionSize(), TABLE_ROW_HEIGHT)
            self.assertEqual(table.horizontalHeader().height(), CONTROL_HEIGHT)

    def test_visual_theme_keeps_table_item_evidence_color(self):
        root = QWidget(); self.addCleanup(root.close)
        table = QTableWidget(1, 1, root)
        item = QTableWidgetItem("synthetic exclusion")
        item.setForeground(QColor("#b42318")); table.setItem(0, 0, item)
        apply_workspace_theme(root)
        self.assertEqual(table.item(0, 0).foreground().color(), QColor("#b42318"))

    def test_visible_action_heights_and_composer_exception(self):
        window = self.window()
        for index in range(window.right_tabs.count()):
            window.right_tabs.setCurrentIndex(index)
            self.app.processEvents()
            for button in window.findChildren(QPushButton):
                if not button.isVisible():
                    continue
                expected = 68 if button.property("preserveVisualHeight") else CONTROL_HEIGHT
                self.assertEqual(button.height(), expected, button.text())

    def test_minimum_window_keeps_wizard_actions_inside_footer(self):
        window = self.window()
        window.right_tabs.setCurrentIndex(window.new_analysis_tab_index)
        self.app.processEvents()
        footer = window.findChild(QWidget, "analysisActionFooter")
        for button in footer.findChildren(QPushButton):
            self.assertGreaterEqual(button.x(), 0)
            self.assertLessEqual(button.x() + button.width(), footer.width())
        self.assertEqual((window.width(), window.height()), (1060, 700))
        window.right_tabs.setCurrentIndex(window.evidence_library_tab_index)
        window.library_version_label.setText("EvidenceStore schema v1 · C:\\" + "very-long-library-directory\\" * 20 + "evidence.sqlite")
        self.app.processEvents()
        for button in window.right_tabs.widget(window.evidence_library_tab_index).findChildren(QPushButton):
            if button.text() in {"导入实验谱库", "打开库目录", "模型与预测", "刷新"}:
                position = button.mapTo(window, QPoint(0, 0))
                self.assertLessEqual(position.x() + button.width(), window.width(), button.text())

    def test_standalone_scanner_uses_same_table_and_action_styles(self):
        scanner = LiteratureScannerWindow(self.config)
        self.addCleanup(scanner.executor.shutdown, wait=True)
        self.addCleanup(scanner.close)
        self.assertEqual(scanner.start_button.height(), CONTROL_HEIGHT)
        self.assertEqual(scanner.file_table.verticalHeader().defaultSectionSize(), TABLE_ROW_HEIGHT)
        self.assertEqual(scanner.objectName(), "plantmsWorkspace")

    def test_theme_is_idempotent_and_preserves_analysis_payload(self):
        window = self.window()
        before = window._payload()
        apply_workspace_theme(window)
        apply_workspace_theme(window)
        self.assertEqual(window._payload(), before)
        self.assertEqual(window.inputs["literature_ms1_match_value"].currentText(), "10")
        self.assertEqual(window.inputs["literature_ms2_match_value"].currentText(), "0.06")

    def test_result_columns_do_not_collapse_below_readable_width(self):
        window = self.window()
        window.right_tabs.setCurrentIndex(window.final_results_tab_index)
        self.app.processEvents()
        self.assertTrue(all(window.final_preview_table.columnWidth(index) >= 60 for index in range(6)))
        self.assertGreater(window.final_preview_table.horizontalHeader().length(), window.final_preview_table.viewport().width())

    def test_result_plot_tabs_have_full_explanatory_tooltips(self):
        window = self.window()
        self.assertEqual([window.result_plot_tabs.tabText(index) for index in range(3)],
                         ["1  EIC 与边界", "2  MS1 误差", "3  MS2 镜像"])
        self.assertTrue(all(window.result_plot_tabs.tabToolTip(index) for index in range(3)))


if __name__ == "__main__":
    unittest.main()
