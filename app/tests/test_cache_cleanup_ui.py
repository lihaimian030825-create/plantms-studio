from __future__ import annotations

import csv
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from plantms_agent import desktop_fluent_app as desktop
from plantms_agent.config import AppConfig


class CacheCleanupUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="plantms-cleanup-ui-test-")
        self.root = Path(self.temporary.name)
        self.run_id = "completed-test"
        self.run_dir = self.root / "runs" / self.run_id
        self.run_dir.mkdir(parents=True)
        self.analysis = self.run_dir / "analysis"
        self.pipeline = self.analysis / "final_pipeline_v1"
        self.queue = self.pipeline / "08b_review_priority_queue" / "review_priority_queue.csv"
        self.queue.parent.mkdir(parents=True)
        self._write_record("complete")
        project = Path(__file__).resolve().parents[2]
        config = AppConfig(
            skill_dir=project / "skill", tools_dir=self.root / "tools",
            run_root=self.root / "runs", knowledge_base_dir=self.root / "knowledge",
            pubchem_cache_db=self.root / "knowledge" / "cache.sqlite",
            config_path=self.root / "config.json",
        )
        with mock.patch.object(AppConfig, "load", return_value=config):
            self.window = desktop.PlantMSFluentApp()
        self.window.timer.stop()
        self.toast_patch = mock.patch.object(self.window, "_toast")
        self.toast = self.toast_patch.start()

    def tearDown(self) -> None:
        self.window.close()
        self.window._cleanup_executor.shutdown(wait=True)
        self.toast_patch.stop()
        self.temporary.cleanup()

    def _write_record(self, status: str) -> None:
        (self.run_dir / "plantms_agent_run.json").write_text(json.dumps({
            "run_id": self.run_id, "status": status,
            "created_at": time.time(), "updated_at": time.time(),
            "message": "test", "artifacts": {}, "blockers": [], "events": [], "commands": [],
            "request": {"plant": "test", "plant_part": "peel", "polarity": "NEG", "analysis_dir": str(self.analysis), "run_mode": "final_pipeline"},
        }), encoding="utf-8")

    def _write_rows(self, count: int = 3, *, status: str = "strong_literature_ms_match") -> None:
        fields = ["feature_id", "substance_literature_tentative_name", "substance_literature_candidate",
                  "substance_literature_match_status", "rt_min", "precursor_mz", "inchikey"]
        with self.queue.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for index in range(count):
                writer.writerow({"feature_id": f"F{index:03}", "substance_literature_tentative_name": f"candidate-{index}",
                                 "substance_literature_candidate": f"candidate-{index}",
                                 "substance_literature_match_status": status, "rt_min": "1.2",
                                 "precursor_mz": "301.1", "inchikey": f"STRUCTURE-{index}"})

    def _run(self):
        self.window.selected_run_id = self.run_id
        return self.window.agent.load_run(self.run_id)

    def _plan(self) -> dict:
        return {"eligible": True, "reason": "", "run_id": self.run_id, "signature": "test-only",
                "directories": [{"path": str(self.analysis / "conversion"), "files": 2, "bytes": 2048}],
                "file_count": 2, "bytes": 2048}

    def _wait_future(self) -> None:
        deadline = time.monotonic() + 3
        while self.window._cleanup_future is not None and not self.window._cleanup_future.done():
            if time.monotonic() >= deadline:
                self.fail("cleanup future did not finish within 3 seconds")
            QTest.qWait(10)

    def test_cleanup_buttons_protect_empty_active_and_recoverable_tasks(self) -> None:
        self.assertFalse(self.window.result_cleanup_button.isEnabled())
        self.assertFalse(self.window.history_cleanup_button.isEnabled())
        self.window.history_table.selectRow(0)
        self.assertTrue(self.window.history_cleanup_button.isEnabled())
        self.window.selected_run_id = self.run_id
        for status in ("created", "running", "paused_review", "needs_user", "blocked", "failed", "invalid"):
            with self.subTest(status=status):
                self._write_record(status)
                self.window._update_cache_cleanup_buttons()
                self.assertFalse(self.window.result_cleanup_button.isEnabled())
                self.assertFalse(self.window.history_cleanup_button.isEnabled())
        self._write_record("complete")
        self.window._update_cache_cleanup_buttons()
        self.assertTrue(self.window.result_cleanup_button.isEnabled())

    def test_preview_and_apply_are_background_and_confirmation_keeps_captured_task(self) -> None:
        gate = threading.Event()
        worker_threads = []
        main_thread = threading.get_ident()
        plan = self._plan()

        def preview(run_id):
            worker_threads.append(threading.get_ident())
            gate.wait(2)
            self.assertEqual(run_id, self.run_id)
            return plan

        def apply(given):
            worker_threads.append(threading.get_ident())
            self.assertIs(given, plan)
            return {"removed_files": 2, "removed_bytes": 2048, "errors": [], "summary": "完成", "status": "complete"}

        service = mock.Mock(preview=mock.Mock(side_effect=preview), apply=mock.Mock(side_effect=apply))
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service), mock.patch.object(
            self.window, "_confirm_cache_cleanup", return_value=True
        ) as confirm:
            self.window._start_cache_cleanup(self.run_id)
            self.assertEqual(self.window._cleanup_phase, "preview")
            self.assertFalse(self.window._cleanup_future.done())
            self.window.selected_run_id = None
            gate.set()
            self._wait_future()
            self.window._poll()  # completion must work even without an open task
            self._wait_future()
            self.window._poll_cache_cleanup()
        confirm.assert_called_once_with(plan)
        self.assertEqual(len(worker_threads), 2)
        self.assertTrue(all(thread != main_thread for thread in worker_threads))
        self.assertEqual(self.window._cleanup_phase, "")
        self.assertIn("2.0 KiB", self.window.history_cleanup_status_label.text())

    def test_cancel_and_no_cache_never_apply(self) -> None:
        service = mock.Mock()
        service.preview.return_value = self._plan()
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service), mock.patch.object(
            self.window, "_confirm_cache_cleanup", return_value=False
        ):
            self.window._start_cache_cleanup(self.run_id)
            self._wait_future()
            self.window._poll_cache_cleanup()
            self.assertIn("已取消", self.window.history_cleanup_status_label.text())
            service.preview.return_value = {**self._plan(), "eligible": False, "reason": "没有可清理的缓存。", "directories": [], "bytes": 0, "file_count": 0}
            self.window._start_cache_cleanup(self.run_id)
            self._wait_future()
            self.window._poll_cache_cleanup()
        service.apply.assert_not_called()
        self.assertIn("没有可清理", self.window.history_cleanup_status_label.text())

    def test_partial_failure_and_exception_restore_buttons_with_error_feedback(self) -> None:
        self._run()
        service = mock.Mock()
        service.preview.return_value = self._plan()
        service.apply.return_value = {"removed_files": 1, "removed_bytes": 1024, "status": "partial",
                                      "errors": [{"path": "locked.tmp", "error": "文件被占用"}], "summary": "部分完成"}
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service), mock.patch.object(
            self.window, "_confirm_cache_cleanup", return_value=True
        ):
            self.window._start_cache_cleanup(self.run_id)
            self._wait_future()
            self.window._poll_cache_cleanup()
            self._wait_future()
            self.window._poll_cache_cleanup()
            self.assertIn("文件被占用", self.window.result_cleanup_status_label.text())
            self.assertTrue(self.window.result_cleanup_button.isEnabled())
            service.preview.side_effect = OSError("扫描失败")
            self.window._start_cache_cleanup(self.run_id)
            self._wait_future()
            self.window._poll_cache_cleanup()
        self.assertIn("扫描失败", self.window.result_cleanup_status_label.text())
        self.assertTrue(self.window.result_cleanup_button.isEnabled())

    def test_close_does_not_wait_for_or_cancel_in_progress_cleanup(self) -> None:
        gate = threading.Event()
        entered = threading.Event()

        def apply(_plan):
            entered.set()
            gate.wait(3)
            return {"removed_files": 1, "removed_bytes": 1, "errors": [], "summary": "完成", "status": "complete"}

        service = mock.Mock()
        service.preview.return_value = self._plan()
        service.apply.side_effect = apply
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service), mock.patch.object(
            self.window, "_confirm_cache_cleanup", return_value=True
        ):
            self.window._start_cache_cleanup(self.run_id)
            self._wait_future()
            self.window._poll_cache_cleanup()
            self.assertTrue(entered.wait(1))
            future = self.window._cleanup_future
            started = time.monotonic()
            self.window.close()
            elapsed = time.monotonic() - started
            gate.set()
            self.assertLess(elapsed, 1)
            self.assertFalse(future.cancelled())
            self.assertEqual(future.result(timeout=3)["status"], "complete")

    def test_review_cache_reuses_csv_and_invalidates_on_file_change(self) -> None:
        self._write_rows()
        run = self._run()
        original = desktop._read_csv
        with mock.patch.object(desktop, "_read_csv", wraps=original) as read:
            self.window._render_review_priority_preview(run)
            self.window._render_review_priority_preview(run)
            self.window.result_search_input.setText("candidate-1")
            self.window._refresh_result_filter()
            self.assertEqual(read.call_count, 1)
            self.assertEqual(self.window.final_preview_table.rowCount(), 1)
            self._write_rows(4)
            self.window._render_review_priority_preview(run)
            self.assertEqual(read.call_count, 2)

    def test_search_debounces_and_default_filter_reads_queue_once(self) -> None:
        self._write_rows(status="partial_literature_ms_match")
        run = self._run()
        with mock.patch.object(desktop, "_read_csv", wraps=desktop._read_csv) as read:
            self.window._render_final_outputs(run)
            queue_reads = [call for call in read.call_args_list if call.args[0] == self.queue]
            self.assertEqual(len(queue_reads), 1)
        with mock.patch.object(self.window, "_render_review_priority_preview") as render:
            for text in ("c", "ca", "can"):
                self.window.result_search_input.setText(text)
            render.assert_not_called()
            QTest.qWait(260)
            render.assert_called_once()

    def test_manual_decision_preserves_selection_and_prediction_ignores_search_limit(self) -> None:
        self._write_rows(205)
        run = self._run()
        decisions = {"F204": {"decision": "accepted"}}
        (self.run_dir / "manual_identity_decisions.json").write_text(json.dumps({"decisions": decisions}), encoding="utf-8")
        self.window._render_review_priority_preview(run)
        self.assertEqual(self.window.final_preview_table.rowCount(), 200)
        self.assertEqual(self.window.activity_candidate_table.item(0, 0).text(), "candidate-204")
        self.window.final_preview_table.selectRow(2)
        self.window._set_selected_result_decision("accepted")
        self.assertEqual(self.window.final_preview_table.currentRow(), 2)
        self.window.result_search_input.setText("candidate-1")
        self.window._refresh_result_filter()
        activity_names = [self.window.activity_candidate_table.item(row, 0).text()
                          for row in range(self.window.activity_candidate_table.rowCount())]
        self.assertIn("candidate-204", activity_names)
        self.assertIn("candidate-2", activity_names)

    def test_storage_policy_defaults_off_and_saves_without_cleaning_history(self) -> None:
        self.assertFalse(self.window.storage_auto_checkbox.isChecked())
        self.assertEqual(self.window.storage_warning_spin.value(), 10)
        with mock.patch.object(self.window, "_start_cache_cleanup") as cleanup:
            self.window.storage_auto_checkbox.setChecked(True)
            self.window.storage_warning_spin.setValue(2)
            self.window._poll_auto_cache_cleanup()
        cleanup.assert_not_called()
        saved = json.loads(self.window.config.config_path.read_text(encoding="utf-8"))
        self.assertTrue(saved["cleanup_after_success"])
        self.assertEqual(saved["cache_warning_gib"], 2)
        self.assertEqual(self.window.config.ai_model, saved["ai_model"])

    def test_only_explicitly_armed_new_runs_auto_cleanup_even_without_selection(self) -> None:
        self.window.storage_auto_checkbox.setChecked(True)
        with mock.patch.object(self.window, "_start_cache_cleanup") as cleanup:
            self.window._poll_auto_cache_cleanup()
            cleanup.assert_not_called()
            self.window._arm_auto_cache_cleanup(self.run_id)
            with mock.patch.object(desktop.time, "monotonic", return_value=10):
                self.window._poll_auto_cache_cleanup()
            cleanup.assert_not_called()
            self.window.selected_run_id = None
            with mock.patch.object(desktop.time, "monotonic", return_value=13):
                self.window._poll()
            cleanup.assert_called_once_with(self.run_id, automatic=True)
            self.window._poll_auto_cache_cleanup()
            self.assertEqual(cleanup.call_count, 1)

    def test_auto_preview_skips_confirmation_but_disabling_cancels_pending_apply(self) -> None:
        self.window.storage_auto_checkbox.setChecked(True)
        service = mock.Mock()
        service.preview.return_value = self._plan()
        service.apply.return_value = {"removed_files": 2, "removed_bytes": 2048, "errors": [], "summary": "完成", "status": "complete"}
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service), mock.patch.object(
            self.window, "_confirm_cache_cleanup"
        ) as confirm:
            self.window._start_cache_cleanup(self.run_id, automatic=True)
            self._wait_future()
            self.window._poll_cache_cleanup()
            self._wait_future()
            self.window._poll_cache_cleanup()
            service.apply.assert_called_once()
            confirm.assert_not_called()
            service.apply.reset_mock()
            self.window._start_cache_cleanup(self.run_id, automatic=True)
            self._wait_future()
            self.window.storage_auto_checkbox.setChecked(False)
            self.window._poll_cache_cleanup()
            service.apply.assert_not_called()

    def test_storage_scan_background_and_warning_never_deletes_files(self) -> None:
        summary = {"bytes": 12 * 1024 ** 3, "cache_bytes": 11 * 1024 ** 3, "retained_bytes": 1024 ** 3, "status": "complete"}
        service = mock.Mock()
        service.storage_summary.return_value = summary
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service):
            self.window._start_storage_scan()
            self.window._storage_future.result(timeout=3)
            self.window._poll_storage_scan()
        self.assertIn("已达到预警", self.window.storage_status_label.text())
        self.assertIn("12.0 GiB", self.window.storage_status_label.text())
        service.apply.assert_not_called()
        self.assertTrue(self.window.storage_scan_button.isEnabled())

    def test_missing_original_source_never_auto_deletes_last_conversion_copy(self) -> None:
        self.window.storage_auto_checkbox.setChecked(True)
        service = mock.Mock()
        service.preview.return_value = {**self._plan(), "missing_source_files": ["missing-source.wiff"]}
        with mock.patch.object(desktop, "CacheCleanupService", return_value=service):
            self.window._start_cache_cleanup(self.run_id, automatic=True)
            self._wait_future()
            self.window._poll_cache_cleanup()
        service.apply.assert_not_called()
        self.assertIn("未自动清理", self.window.history_cleanup_status_label.text())

    def test_large_review_streams_and_keeps_accepted_row_beyond_preview(self) -> None:
        self._write_rows(205)
        run = self._run()
        (self.run_dir/'manual_identity_decisions.json').write_text(
            json.dumps({'decisions':{'F204':{'decision':'accepted'}}}),encoding='utf-8')
        signature = (run.run_id,str(self.queue),10,5*1024**2)
        with mock.patch.object(self.window,'_review_file_signature',return_value=signature), mock.patch.object(
            desktop,'_read_csv',side_effect=AssertionError('large review must not be fully cached')):
            self.window._render_review_priority_preview(run)
        self.assertIsInstance(self.window._review_rows_cache,desktop.ReviewRowFile)
        self.assertEqual(self.window.final_preview_table.rowCount(),200)
        self.assertIn('200 / 205',self.window.result_preview_count_label.text())
        self.assertEqual(self.window.activity_candidate_table.item(0,0).text(),'candidate-204')

    def test_literature_storage_cancel_has_no_write_and_success_is_audited(self) -> None:
        service = mock.Mock()
        service.preview.return_value = {'duplicate_groups':[],'duplicate_logical_bytes':0,'text_files':[]}
        service.apply.return_value = {'status':'complete','saved_bytes':1024,'merged_files':0,
                                     'compressed_files':1,'errors':[],'entries':[]}
        with mock.patch.object(desktop,'LiteratureStorageService',return_value=service), mock.patch.object(
            desktop.QMessageBox,'question',return_value=desktop.QMessageBox.StandardButton.No) as question:
            self.window._start_literature_storage()
            self.window._literature_storage_future.result(timeout=3)
            self.window._poll_literature_storage()
            service.apply.assert_not_called()
            self.assertTrue(self.window.literature_storage_button.isEnabled())
            question.return_value = desktop.QMessageBox.StandardButton.Yes
            self.window._start_literature_storage()
            self.window._literature_storage_future.result(timeout=3)
            self.window._poll_literature_storage()
            self.window._literature_storage_future.result(timeout=3)
            self.window._poll_literature_storage()
            service.apply.assert_called_once()
            self.assertIn('1.0 KiB',self.window.storage_status_label.text())
            self.assertEqual(len(list((self.root/'storage_reports').glob('*.json'))),1)

    def test_failed_tasks_and_root_changes_never_trigger_auto_cleanup(self) -> None:
        self.window.storage_auto_checkbox.setChecked(True)
        self.window._arm_auto_cache_cleanup(self.run_id)
        self._write_record("failed")
        with mock.patch.object(self.window, "_start_cache_cleanup") as cleanup:
            self.window._poll_auto_cache_cleanup()
            cleanup.assert_not_called()
        self.assertNotIn(self.run_id, self.window._auto_cleanup_pending)
        self._write_record("complete")
        self.window._arm_auto_cache_cleanup(self.run_id)
        self.window.config = self.window.config.with_updates(run_root=self.root / "other-runs")
        with mock.patch.object(self.window, "_start_cache_cleanup") as cleanup:
            self.window._poll_auto_cache_cleanup()
            cleanup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
