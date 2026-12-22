from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from plantms_agent import desktop_fluent_app as desktop
from plantms_agent.config import AppConfig


class StorageInventoryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="plantms-storage-center-ui-")
        self.root = Path(self.temp.name)
        source = Path(__file__).resolve().parents[2]
        self.config = AppConfig(skill_dir=source/"skill",tools_dir=self.root/"tools",
            run_root=self.root/"runs",knowledge_base_dir=self.root/"kb",
            pubchem_cache_db=self.root/"kb/cache.sqlite",config_path=self.root/"appdata/config.json")
        self.config.app_data_dir.mkdir(parents=True)
        with mock.patch.object(AppConfig,"load",return_value=self.config):
            self.window = desktop.PlantMSFluentApp()
        self.window.timer.stop()
        self.toast = mock.patch.object(self.window,"_toast")
        self.toast.start()

    def tearDown(self):
        self.window.close()
        for executor in (self.window._inventory_executor,self.window._cleanup_executor,self.window._dad_probe_executor,
                         self.window.ai_agent_page.executor,self.window.literature_scanner_widget.executor):
            executor.shutdown(wait=True)
        self.toast.stop()
        self.temp.cleanup()

    def wait(self):
        deadline = time.monotonic()+5
        while self.window._inventory_future is not None and not self.window._inventory_future.done():
            if time.monotonic()>deadline:
                self.fail("inventory did not finish")
            QTest.qWait(10)

    def test_storage_center_runs_in_background_and_renders_without_current_project(self):
        gate = threading.Event()
        main_thread = threading.get_ident()
        original = desktop.StorageInventoryService.scan
        threads = []
        def scan(service):
            threads.append(threading.get_ident())
            gate.wait(2)
            return original(service)
        with mock.patch.object(desktop.StorageInventoryService,"scan",scan):
            self.window._open_storage_center()
            self.assertFalse(self.window.storage_inventory_scan.isEnabled())
            self.assertFalse(self.window.storage_inventory_export.isEnabled())
            self.assertEqual(self.window.right_tabs.currentIndex(),self.window.system_tab_index)
            self.assertEqual(self.window.system_settings_tabs.currentIndex(),self.window.storage_settings_tab_index)
            gate.set()
            self.wait()
            self.window._poll()
        self.assertNotEqual(threads,[main_thread])
        self.assertEqual(len(threads),1)
        self.assertTrue(self.window.storage_inventory_scan.isEnabled())
        self.assertTrue(self.window.storage_inventory_export.isEnabled())
        self.assertEqual(self.window.storage_inventory_table.rowCount(),7)
        self.assertIn('旧版本',self.window.storage_inventory_table.item(0,0).text())
        self.assertIn("实际占用",self.window.storage_inventory_summary.text())
        self.assertIn("不是承诺可释放",self.window.storage_inventory_summary.text())
        self.assertEqual(self.window.storage_inventory_table.item(0,1).text(),"未扫描")

    def test_export_is_redacted_new_file_only_and_cancel_is_noop(self):
        self.window._start_storage_inventory()
        self.wait()
        self.window._poll_storage_inventory()
        target = self.root/"export.json"
        with mock.patch.object(desktop.QFileDialog,"getSaveFileName",return_value=(str(target),"JSON")):
            self.window._export_storage_inventory()
            first = target.read_bytes()
            self.window._export_storage_inventory()
            self.assertEqual(target.read_bytes(),first)
        report = json.loads(first)
        self.assertFalse(report["cleanup_authorized"])
        self.assertNotIn(str(self.root),first.decode())
        with mock.patch.object(desktop.QFileDialog,"getSaveFileName",return_value=("","")):
            self.window._export_storage_inventory()

    def test_config_change_discards_stale_scan_and_export(self):
        self.window._start_storage_inventory()
        self.wait()
        self.window.config = self.config.with_updates(run_root=self.root/"new-runs")
        self.window._poll_storage_inventory()
        self.assertIsNone(self.window._inventory_result)
        self.assertFalse(self.window.storage_inventory_export.isEnabled())
        self.assertIn("配置已变化",self.window.storage_inventory_summary.text())

    def test_config_update_invalidates_existing_snapshot(self):
        self.window._start_storage_inventory()
        self.wait()
        self.window._poll_storage_inventory()
        self.window._accept_ai_config(self.config.with_updates(run_root=self.root/"new-runs"))
        self.assertIsNone(self.window._inventory_result)
        self.assertFalse(self.window.storage_inventory_export.isEnabled())
        self.assertEqual(self.window.storage_inventory_table.rowCount(),0)

    def test_failed_scan_recovers_controls_and_close_cancels_readonly_scan(self):
        with mock.patch.object(desktop.StorageInventoryService,"scan",side_effect=OSError("test error")):
            self.window._start_storage_inventory()
            self.wait()
            self.window._poll_storage_inventory()
        self.assertTrue(self.window.storage_inventory_scan.isEnabled())
        self.assertFalse(self.window.storage_inventory_export.isEnabled())
        self.assertIn("未删除",self.window.storage_inventory_summary.text())
        service = desktop.StorageInventoryService([])
        self.window._inventory_service = service
        self.window.close()
        self.assertTrue(service.cancelled.is_set())
