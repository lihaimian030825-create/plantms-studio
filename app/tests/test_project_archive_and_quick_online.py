from __future__ import annotations
import csv
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from plantms_agent.agent_core import PlantMSAgent, SampleRequest, RunRecord
from plantms_agent.application.run_repository import RunRepository
from plantms_agent.application.run_lock import run_operation_lock, RunBusyError
from plantms_agent.application.quick_online_literature import QuickOnlineLiterature, MAX_QUERIES, bounded_fetch
from plantms_agent.config import AppConfig
from plantms_agent.analysis_form import route_summary

SOURCE = Path(__file__).resolve().parents[2]

class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='plantms-project-network-tests-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repository = RunRepository(self.root / 'runs')
        self.analysis = self.root / 'runs/test-run/analysis'
        self.analysis.mkdir(parents=True)
        self.input = self.root / 'sample.wiff'
        self.input.write_bytes(b'test source; never a real raw sample')
        self.request = SampleRequest('berry', 'fruit', 'nonflower', 'POS', str(self.input),
            str(self.input)+'.scan', str(self.analysis), run_mode='final_pipeline', analysis_profile='group_ms_match')
        self.record = RunRecord('test-run', self.request, status='complete')
        self.repository.save(self.record)
        self.source = self.analysis / 'group_ms_pipeline_v1/group_ms_matches.csv'
        self.source.parent.mkdir()
        self.source.write_text('candidate_name,feature_id\nsynthetic,F1\nsynthetic,F2\n', encoding='utf-8')
        self.online = QuickOnlineLiterature(self.repository.run_root)
        self.before = {p: p.read_bytes() for p in (self.input, self.source, self.repository.state_path('test-run'))}

    def unchanged(self):
        for path, raw in self.before.items():
            self.assertEqual(path.read_bytes(), raw)

    def items(self, query, timeout):
        self.assertLessEqual(timeout, 8)
        self.assertIn('LC-MS/MS', query)
        return [{'DOI': '10.0000/test-fixture', 'title': ['=external spreadsheet formula'],
                 'container-title': ['Synthetic test'], 'published': {'date-parts': [[2000]]}}]

class ProjectArchiveTests(Fixture):
    def test_archive_and_restore_preserve_every_input_and_result(self):
        self.repository.archive('test-run')
        self.assertEqual(self.repository.list(), [])
        self.assertTrue(self.repository.list(archived=True)[0]['archived'])
        with self.assertRaises(FileNotFoundError):
            self.repository.load('test-run')
        with self.assertRaises(ValueError):
            self.repository.save(self.record)
        self.repository.restore('test-run')
        self.assertEqual(self.repository.load('test-run').status, 'complete')
        self.assertEqual(self.repository.list(archived=True), [])
        self.unchanged()

    def test_waiting_failed_blocked_and_invalid_can_be_removed(self):
        for status in ('needs_user', 'paused_review', 'failed', 'blocked', 'invalid'):
            self.record.status = status
            self.repository.save(self.record)
            self.repository.archive('test-run')
            self.repository.restore('test-run')
            self.assertEqual(self.repository.load('test-run').status, status)

    def test_running_and_starting_projects_cannot_be_removed(self):
        for status in ('running', 'created'):
            self.record.status = status
            self.repository.save(self.record)
            with self.assertRaises(ValueError):
                self.repository.archive('test-run')
            self.assertFalse(self.repository.is_archived('test-run'))

    def test_execution_or_cleanup_lease_blocks_remove(self):
        with run_operation_lock(self.repository.run_dir('test-run')):
            with self.assertRaises(RunBusyError):
                self.repository.archive('test-run')
        self.unchanged()

    def test_invalid_project_paths_are_rejected(self):
        for value in ('', '..', '../test-run', 'test-run/analysis', 'C:\\data'):
            with self.assertRaises(ValueError):
                self.repository.archive(value)
        self.unchanged()

    def test_restore_rejects_marker_identity_mismatch(self):
        self.repository.archive('test-run')
        self.repository._archive_path('test-run').write_text('{"run_id":"another"}')
        with self.assertRaises(ValueError):
            self.repository.restore('test-run')
        self.assertTrue(self.repository.is_archived('test-run'))

    def test_archived_project_cannot_start_execution(self):
        self.repository.archive('test-run')
        agent = PlantMSAgent(AppConfig(run_root=self.repository.run_root, knowledge_base_dir=self.root/'kb', config_path=self.root/'config.json'))
        with mock.patch.object(agent, '_validate_environment') as execute:
            agent.execute_run('test-run')
            execute.assert_not_called()
        self.unchanged()

class QuickOnlineTests(Fixture):
    def test_trickle_or_dns_request_cannot_hold_the_project_driver_forever(self):
        release = threading.Event()
        def slow(*_args):
            release.wait(2)
            return []
        try:
            with self.assertRaises(TimeoutError):
                bounded_fetch(slow, 'synthetic', 0.05)
        finally:
            release.set()

    def test_valid_local_completion_schedules_online_only_after_lease_release(self):
        self.request.quick_online_literature = True
        self.repository.save(self.record)
        agent = PlantMSAgent(AppConfig(run_root=self.repository.run_root, knowledge_base_dir=self.root/'kb', config_path=self.root/'config.json'))
        def start(run_id):
            with run_operation_lock(agent.run_dir(run_id)):
                return True
        with mock.patch.object(agent, '_execute_run_locked'), mock.patch.object(agent.quick_online, 'start', side_effect=start) as schedule:
            agent.execute_run('test-run')
        schedule.assert_called_once_with('test-run')
        self.request.quick_online_literature = False
        self.repository.save(self.record)
        with mock.patch.object(agent, '_execute_run_locked'), mock.patch.object(agent.quick_online, 'start') as schedule:
            agent.execute_run('test-run')
        schedule.assert_not_called()

    def test_metadata_only_and_local_outputs_and_libraries_are_not_changed(self):
        fetch = mock.Mock(side_effect=self.items)
        self.online.run('test-run', fetch=fetch)
        status = self.online.read_status('test-run')
        self.assertEqual(status['status'], 'complete')
        self.assertEqual(status['result_rows'], 1)
        self.assertFalse(status['chemical_evidence_extracted'])
        self.assertEqual(fetch.call_count, 1)
        with Path(status['output']).open(encoding='utf-8-sig', newline='') as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row['chemical_evidence_extracted'], 'false')
        self.assertEqual(row['evidence_use'], 'discovery_only_not_ms_evidence')
        self.assertTrue(row['title'].startswith("'="))
        self.unchanged()

    def test_access_errors_stop_without_retries_or_identity_promotion(self):
        for code, expected in ((403, 'manual_access_required'), (429, 'rate_limited'), (500, 'network_unavailable')):
            fetch = mock.Mock(side_effect=urllib.error.HTTPError('test', code, 'test', None, None))
            self.online.run('test-run', fetch=fetch)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(self.online.read_status('test-run')['status'], expected)
            self.unchanged()

    def test_timeout_and_non_json_response_do_not_fail_local_run(self):
        for exc, expected in ((TimeoutError(), 'network_unavailable'),
                              (ValueError('non_json_response_requires_manual_check'), 'manual_access_required')):
            self.online.run('test-run', fetch=mock.Mock(side_effect=exc))
            self.assertEqual(self.online.read_status('test-run')['status'], expected)
            self.unchanged()

    def test_unique_query_limit(self):
        self.source.write_text('candidate_name,feature_id\n' + ''.join(f'name-{i},F{i}\n' for i in range(30)))
        fetch = mock.Mock(return_value=[])
        self.online.run('test-run', fetch=fetch)
        self.assertEqual(fetch.call_count, MAX_QUERIES)

    def test_total_deadline_is_bounded(self):
        fetch = mock.Mock(return_value=[])
        self.online.run('test-run', fetch=fetch, clock=mock.Mock(side_effect=[0, 91]))
        fetch.assert_not_called()
        self.assertEqual(self.online.read_status('test-run')['status'], 'time_limit')
        self.unchanged()

    def test_no_local_match_uses_one_sample_query_without_invented_name(self):
        self.source.write_text('candidate_name,feature_id\n')
        fetch = mock.Mock(side_effect=self.items)
        self.online.run('test-run', fetch=fetch)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args[0], 'berry fruit LC-MS/MS')

    def test_network_not_invoked_for_incomplete_or_archived_project(self):
        fetch = mock.Mock()
        self.record.status = 'needs_user'
        self.repository.save(self.record)
        self.online.run('test-run', fetch=fetch)
        self.repository.archive('test-run')
        self.online.run('test-run', fetch=fetch)
        fetch.assert_not_called()

    def test_source_changes_during_fetch_do_not_publish_stale_network_results(self):
        def fetch(*_args):
            self.source.write_text('candidate_name,feature_id\nchanged,F1\n')
            return self.items('LC-MS/MS', 8)
        self.online.run('test-run', fetch=fetch)
        status = self.online.read_status('test-run')
        self.assertEqual(status['status'], 'failed')
        self.assertFalse(status['output'])

    def test_double_start_is_nonblocking_and_prevents_duplicate_requests(self):
        entered, release = threading.Event(), threading.Event()
        def run(*_args):
            entered.set()
            release.wait(3)
        with mock.patch.object(self.online, 'run', side_effect=run):
            self.assertTrue(self.online.start('test-run'))
            self.assertTrue(entered.wait(1))
            self.assertFalse(self.online.start('test-run'))
            release.set()
            self.online._threads[self.online._key('test-run')].join(1)

    def test_old_requests_default_off_and_false_string_is_not_true(self):
        for value in ('false', False, '', None):
            self.assertFalse(SampleRequest.from_dict({**self.request.__dict__, 'quick_online_literature': value}).quick_online_literature)
        self.assertTrue(SampleRequest.from_dict({**self.request.__dict__, 'quick_online_literature': 'true'}).quick_online_literature)
        _, text = route_summary({**self.request.__dict__, 'quick_online_literature': 'true'})
        self.assertIn('后台联网', text)

class ProjectNetworkUiTests(Fixture):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from plantms_agent.desktop_fluent_app import PlantMSFluentApp
        config = AppConfig(skill_dir=SOURCE/'skill', run_root=self.repository.run_root,
            knowledge_base_dir=self.root/'kb', pubchem_cache_db=self.root/'kb/cache.sqlite', config_path=self.root/'config.json')
        with mock.patch.object(AppConfig, 'load', return_value=config), mock.patch('plantms_agent.ai_agent_ui.AiAgentPage._refresh_key_status'):
            window = PlantMSFluentApp()
        window.timer.stop()
        self.addCleanup(window.ai_agent_page.executor.shutdown, wait=True)
        self.addCleanup(window._cleanup_executor.shutdown, wait=True)
        self.addCleanup(window._dad_probe_executor.shutdown, wait=True)
        self.addCleanup(window.literature_scanner_widget.executor.shutdown, wait=True)
        self.addCleanup(window.close)
        return window

    def test_remove_cancel_restore_and_empty_selection_actions(self):
        from PySide6.QtWidgets import QMessageBox
        window = self.window()
        self.assertFalse(window.history_remove_button.isEnabled())
        window.history_table.selectRow(0)
        self.assertTrue(window.history_remove_button.isEnabled())
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            window._remove_history_project()
        self.assertFalse(self.repository.is_archived('test-run'))
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            window._remove_history_project()
        self.assertTrue(self.repository.is_archived('test-run'))
        window.history_archive_toggle.setChecked(True)
        window.history_table.selectRow(0)
        self.assertTrue(window.history_restore_button.isEnabled())
        self.assertFalse(window.history_open_button.isEnabled())
        self.assertFalse(window.history_remove_button.isEnabled())
        window._restore_history_project()
        self.assertFalse(self.repository.is_archived('test-run'))
        self.unchanged()

    def test_network_switch_only_applies_to_quick_full_analysis(self):
        window = self.window()
        window.quick_online_checkbox.setChecked(True)
        self.assertEqual(window._payload()['quick_online_literature'], 'true')
        window.inputs['run_mode'].setCurrentText('只做入口检查')
        self.assertEqual(window._payload()['quick_online_literature'], 'false')
        self.assertFalse(window.quick_online_checkbox.isEnabled())
        window.inputs['run_mode'].setCurrentText('执行所选路线')
        self.assertTrue(window.quick_online_checkbox.isEnabled())
        self.assertEqual(window._payload()['quick_online_literature'],'true')
        window.inputs['analysis_profile'].setCurrentText('完整证据分析（高级）')
        self.assertEqual(window._payload()['quick_online_literature'], 'false')

    def test_online_status_updates_without_reloading_heavy_run_json_every_tick(self):
        window = self.window()
        window.selected_run_id = 'test-run'
        window._render_run(window.agent.load_run('test-run'))
        with mock.patch.object(window.agent, 'load_run', side_effect=AssertionError('timer should not reload run')):
            window._update_quick_online_status()
        self.assertTrue(window.quick_online_start_button.isEnabled())
        self.assertFalse(window.quick_online_open_button.isEnabled())

if __name__ == '__main__':
    unittest.main()
