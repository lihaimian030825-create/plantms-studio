from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig
from plantms_agent.application.run_preparation_service import METADATA_BLOCKERS

SOURCE = Path(__file__).resolve().parents[2]
NORMALIZER = 'plantms_agent.application.run_preparation_service.normalize_with_ai'


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='metadata-recovery-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = AppConfig(skill_dir=SOURCE/'skill', python_exe=Path(sys.executable),
            run_root=self.root/'runs', knowledge_base_dir=self.root/'kb',
            pubchem_cache_db=self.root/'kb/cache.sqlite', config_path=self.root/'config.json',
            ai_model='fixture-model', ai_base_url='https://fixture.invalid/v1')
        self.agent = PlantMSAgent(self.config)
        self.record = self.agent._create_run_record(dict(plant='桃金娘', plant_part='果实 绿果',
            flower_state='flower', polarity='POS', raw_file=str(self.root/'sample.wiff'),
            raw_scan_file=str(self.root/'sample.wiff.scan'), analysis_profile='full_evidence', metadata_ai_enabled=False,
            quick_online_literature=True, run_mode='final_pipeline'))
        self.record.status = 'needs_user'
        self.record.blockers = ['blocked_offline_metadata_needs_code']
        self.agent._save(self.record)
        self.manifest = Path(self.record.artifacts['source_input_manifest'])
        self.original_manifest = self.manifest.read_bytes()
        self.no_network = mock.patch(NORMALIZER, side_effect=AssertionError('unapproved network'))
        self.no_network.start()
        self.addCleanup(self.no_network.stop)

    def proposal(self, confidence=0.94):
        return SimpleNamespace(to_dict=lambda: dict(status='complete_ai_metadata_normalization',
            source='ai', plant_code='fixture_berry', plant_part_code='fruit',
            anthocyanin_state='present', legacy_flower_state='flower', confidence=confidence,
            reason='fixture proposal, not a botanical assertion'))


class MetadataRetryTests(Fixture):
    def test_legacy_quick_online_does_not_grant_metadata_ai(self):
        self.assertFalse(self.record.request.metadata_ai_enabled)
        self.assertTrue(self.record.request.quick_online_literature)
        self.assertFalse(self.agent._normalize_request_metadata(self.record))
        self.assertEqual(self.record.blockers, ['blocked_offline_metadata_needs_code'])

    def test_manual_retry_only_checks_metadata_and_preserves_project_sources(self):
        self.agent._normalize_request_metadata(self.record)
        old = Path(self.record.artifacts['metadata_normalization']).read_bytes()
        with mock.patch.object(self.agent, '_start_execution') as execute, mock.patch.object(self.agent, '_run_intake') as intake, mock.patch.object(self.agent.quick_online, 'start') as online:
            result = self.agent.retry_metadata_normalization(self.record.run_id,
                updates={'plant': 'fixture_berry', 'plant_part': 'fruit'}, background=False)
        execute.assert_not_called()
        intake.assert_not_called()
        online.assert_not_called()
        self.assertEqual(result.status, 'needs_user')
        self.assertEqual(result.blockers, ['metadata_ready_to_continue'])
        self.assertEqual(result.request.raw_file, self.record.request.raw_file)
        self.assertEqual(result.request.analysis_dir, self.record.request.analysis_dir)
        self.assertEqual(self.manifest.read_bytes(), self.original_manifest)
        self.assertEqual(len(list(self.config.run_root.glob('*/plantms_agent_run.json'))), 1)
        history = list((self.agent.run_dir(result.run_id)/'metadata_history').glob('*.json'))
        self.assertEqual(history[0].read_bytes(), old)
        self.assertFalse(Path(result.artifacts['metadata_normalization']+'.tmp').exists())

    def test_ai_high_confidence_still_requires_confirmation_uses_new_unified_model(self):
        self.agent.config = self.config.with_updates(ai_model='changed-model')
        with mock.patch(NORMALIZER, return_value=self.proposal()) as normalize, mock.patch.object(self.agent, '_start_execution') as execute:
            result = self.agent.retry_metadata_normalization(self.record.run_id, use_ai=True, background=False)
        self.assertEqual(normalize.call_args.args[0].ai_model, 'changed-model')
        self.assertEqual(result.request.plant, '桃金娘')
        self.assertEqual(result.blockers, ['blocked_ai_confirmation_required'])
        execute.assert_not_called()
        with mock.patch.object(self.agent, '_start_execution') as execute:
            result = self.agent.confirm_metadata_normalization(result.run_id, background=False)
        execute.assert_called_once_with(result.run_id, False)
        artifact = Path(result.artifacts['metadata_normalization'])
        confirmed = artifact.read_bytes()
        self.assertTrue(self.agent._normalize_request_metadata(result))
        self.assertEqual(artifact.read_bytes(), confirmed)
        self.assertEqual(json.loads(confirmed)['input_metadata']['plant_part'], '果实 绿果')

    def test_full_route_ai_also_requires_confirmation(self):
        self.record.request.analysis_profile = 'full_evidence'
        self.record.request.metadata_ai_enabled = True
        with mock.patch(NORMALIZER, return_value=self.proposal()):
            self.assertFalse(self.agent._normalize_request_metadata(self.record))
        self.assertEqual(self.record.blockers, ['blocked_ai_confirmation_required'])

    def test_continue_is_separate_and_requires_success(self):
        with self.assertRaises(ValueError):
            self.agent.continue_after_metadata_check(self.record.run_id, background=False)
        result = self.agent.retry_metadata_normalization(self.record.run_id, updates={'plant': 'fixture_berry', 'plant_part': 'fruit'}, background=False)
        with mock.patch.object(self.agent, '_start_execution') as execute:
            self.agent.continue_after_metadata_check(result.run_id, background=False)
        execute.assert_called_once_with(result.run_id, False)

    def test_errors_missing_key_and_invalid_codes_remain_recoverable(self):
        for response in (RuntimeError('fixture failure'), SimpleNamespace(to_dict=lambda: dict(status='blocked_ai_not_configured', reason='missing key'))):
            with self.subTest(response=type(response).__name__), mock.patch(NORMALIZER, side_effect=response if isinstance(response, Exception) else None, return_value=response):
                result = self.agent.retry_metadata_normalization(self.record.run_id, use_ai=True, background=False)
                self.assertEqual(result.status, 'needs_user')
                self.assertIn(result.blockers[0], METADATA_BLOCKERS)
                self.assertNotIn('metadata_retry_pending', result.artifacts)
        result = self.agent.retry_metadata_normalization(self.record.run_id, updates={'plant': 'bad name', 'plant_part': 'wrong_part'}, background=False)
        self.assertEqual(result.blockers, ['blocked_invalid_metadata_codes'])

    def test_unsafe_edits_wrong_stage_and_downstream_outputs_rejected(self):
        for updates, use_ai in (({'raw_file': 'other'}, False), ({'polarity': 'NEG'}, False), ({'plant': ''}, False), ({'flower_state': ''}, False), ({}, 'false')):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.agent.retry_metadata_normalization(self.record.run_id, updates=updates, use_ai=use_ai, background=False)
        for state, commands, blockers in (('complete', [], self.record.blockers), ('running', [], self.record.blockers), ('needs_user', [{}], self.record.blockers), ('needs_user', [], [*self.record.blockers, 'conversion_failed'])):
            self.record.status, self.record.commands, self.record.blockers = state, commands, blockers
            self.agent._save(self.record)
            with self.subTest(state=state, commands=commands), self.assertRaises(ValueError):
                self.agent.retry_metadata_normalization(self.record.run_id, background=False)
        self.assertEqual(self.manifest.read_bytes(), self.original_manifest)

    def test_double_click_does_not_create_another_worker(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def normalize(*args):
            entered.set()
            release.wait(5)
            return self.proposal()
        with mock.patch(NORMALIZER, side_effect=normalize), mock.patch.object(self.agent, '_save', wraps=self.agent._save) as save:
            result = self.agent.retry_metadata_normalization(self.record.run_id, use_ai=True)
            self.assertTrue(entered.wait(2))
            try:
                with self.assertRaises((ValueError, RuntimeError)):
                    self.agent.retry_metadata_normalization(result.run_id, use_ai=True)
            finally:
                release.set()
            # Join the owned worker via its lock; no user data is involved.
            import time
            for _ in range(100):
                if self.agent.load_run(result.run_id).artifacts.get('metadata_retry_pending') != 'true':
                    finished.set()
                    break
                time.sleep(0.02)
            self.assertTrue(finished.is_set())

    def test_pending_metadata_job_cannot_execute_full_pipeline(self):
        self.record.artifacts['metadata_retry_pending'] = 'true'
        self.agent._save(self.record)
        with mock.patch.object(self.agent, '_validate_environment') as validate:
            self.agent._execute_run_locked(self.record.run_id)
        validate.assert_not_called()


class MetadataRecoveryUiTests(Fixture):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from plantms_agent.desktop_fluent_app import PlantMSFluentApp
        with mock.patch.object(AppConfig, 'load', return_value=self.config), mock.patch('plantms_agent.ai_agent_ui.AiAgentPage._refresh_key_status'):
            window = PlantMSFluentApp()
        window.timer.stop()
        self.addCleanup(window.close)
        for executor in (window.ai_agent_page.executor, window._cleanup_executor, window._dad_probe_executor, window.literature_scanner_widget.executor):
            self.addCleanup(executor.shutdown, wait=True)
        window.selected_run_id = self.record.run_id
        return window

    def test_all_metadata_blockers_show_recovery_controls(self):
        window = self.window()
        for blocker in METADATA_BLOCKERS:
            self.record.blockers = [blocker]
            window._render_metadata_confirmation(self.record)
            self.assertFalse(window.metadata_confirmation_card.isHidden(), blocker)
            self.assertTrue(window.metadata_retry_button.isEnabled(), blocker)
        self.record.blockers = ['unrelated_conversion_failure']
        window._render_metadata_confirmation(self.record)
        self.assertTrue(window.metadata_confirmation_card.isHidden())

    def test_refresh_preserves_unsaved_text_and_ai_permission(self):
        window = self.window()
        window._render_metadata_confirmation(self.record)
        window.metadata_plant_input.setText('人工修订')
        window.metadata_retry_ai_checkbox.setChecked(True)
        window._render_metadata_confirmation(self.record)
        self.assertEqual(window.metadata_plant_input.text(), '人工修订')
        self.assertTrue(window.metadata_retry_ai_checkbox.isChecked())
        self.record.run_id = 'other-project'
        window._render_metadata_confirmation(self.record)
        self.assertEqual(window.metadata_plant_input.text(), '桃金娘')
        self.assertFalse(window.metadata_retry_ai_checkbox.isChecked())

    def test_new_project_ai_permission_is_separate_and_defaults_off(self):
        window = self.window()
        self.assertEqual(window._payload()['metadata_ai_enabled'], 'false')
        window.quick_online_checkbox.setChecked(True)
        self.assertEqual(window._payload()['metadata_ai_enabled'], 'false')
        window.metadata_ai_checkbox.setChecked(True)
        self.assertEqual(window._payload()['metadata_ai_enabled'], 'false')
        window.inputs['analysis_profile'].setCurrentText('完整证据分析（高级）')
        self.assertEqual(window._payload()['metadata_ai_enabled'], 'true')

    def test_cancel_network_retry_does_not_write_or_call_model(self):
        from PySide6.QtWidgets import QMessageBox
        window = self.window()
        window._render_metadata_confirmation(self.record)
        window.metadata_retry_ai_checkbox.setChecked(True)
        before = self.agent.load_run(self.record.run_id).updated_at
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No), mock.patch.object(window.agent, 'retry_metadata_normalization') as retry:
            window._retry_metadata_step()
        retry.assert_not_called()
        self.assertEqual(self.agent.load_run(self.record.run_id).updated_at, before)

    def test_edit_is_in_place_and_draft_must_be_retried_before_continue(self):
        window = self.window()
        window._render_metadata_confirmation(self.record)
        current_page = window.right_tabs.currentIndex()
        window._edit_metadata_input()
        self.assertEqual(window.right_tabs.currentIndex(), current_page)
        window.metadata_part_input.setText('果皮')
        with mock.patch.object(window.agent, 'continue_after_metadata_check') as proceed, mock.patch.object(window, '_toast') as toast:
            window._continue_metadata_step()
        proceed.assert_not_called()
        toast.assert_called_once()

    def test_pending_disables_actions_and_stage_no_longer_all_waiting(self):
        window = self.window()
        self.record.artifacts['metadata_retry_pending'] = 'true'
        self.record.status = 'running'
        window._render_metadata_confirmation(self.record)
        self.assertFalse(window.metadata_retry_button.isEnabled())
        self.assertFalse(window.metadata_plant_input.isEnabled())
        window._render_levels({}, self.record)
        self.assertEqual(window.stage_table.item(0, 1).text(), '运行中')

    def test_malformed_proposal_cannot_enable_accept_or_crash(self):
        window = self.window()
        artifact = self.agent.run_dir(self.record.run_id)/'metadata_normalization.json'
        artifact.write_text(json.dumps({'confidence': 'invalid', 'status': 'blocked_ai_confirmation_required'}), encoding='utf-8')
        self.record.artifacts['metadata_normalization'] = str(artifact)
        self.record.blockers = ['blocked_ai_confirmation_required']
        window._render_metadata_confirmation(self.record)
        self.assertFalse(window.metadata_accept_button.isEnabled())

    def test_metadata_controls_do_not_overlap_at_small_window_size(self):
        from PySide6.QtCore import QPoint
        window = self.window()
        window.resize(1100, 700)
        window.right_tabs.setCurrentIndex(window.overview_tab_index)
        window.show()
        window._render_metadata_confirmation(self.record)
        for _ in range(3):
            self.app.processEvents()
        card = window.metadata_confirmation_card
        label = window.metadata_confirmation_label
        field = window.metadata_plant_input
        checkbox = window.metadata_retry_ai_checkbox
        self.assertLessEqual(label.mapTo(card, QPoint(0, label.height())).y(), field.mapTo(card, QPoint(0, 0)).y())
        self.assertLessEqual(field.mapTo(card, QPoint(0, field.height())).y(), checkbox.mapTo(card, QPoint(0, 0)).y())
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))


if __name__ == '__main__':
    unittest.main()
