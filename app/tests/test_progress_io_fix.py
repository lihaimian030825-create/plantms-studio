"""Synthetic progress conflicts; no user samples, library writes or network requests."""
import contextlib
import ctypes
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2]/'skill/scripts'
sys.path.insert(0, str(SCRIPTS))
from progress_io import ProgressWriter


class ProgressWriterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/'openms_progress.json'
        self.writer = ProgressWriter(self.path, min_interval=0)

    def test_transient_sharing_conflict_retries_then_publishes(self):
        original = Path.replace
        calls = []
        def replace(source, dest):
            calls.append(source)
            if len(calls) < 3:
                raise PermissionError('simulated WinError 5')
            return original(source, dest)
        with mock.patch.object(Path, 'replace', replace), mock.patch('progress_io.time.sleep') as pause:
            self.assertTrue(self.writer.publish({'stage': 'load_ms1'}))
        self.assertEqual(len(calls), 3)
        self.assertEqual(pause.call_count, 2)
        self.assertEqual(json.loads(self.path.read_text())['stage'], 'load_ms1')
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_permanent_conflict_is_nonfatal_preserves_last_progress_and_warns_once(self):
        self.path.write_text('{"stage":"old"}')
        stderr = io.StringIO()
        with mock.patch.object(Path, 'replace', side_effect=PermissionError('simulated WinError 5')) as replace, mock.patch('progress_io.time.sleep'), contextlib.redirect_stderr(stderr):
            for stage in ('load_ms1', 'feature_detection'):
                self.assertFalse(self.writer.publish({'stage': stage}))
        self.assertEqual(replace.call_count, 8)
        self.assertEqual(json.loads(self.path.read_text())['stage'], 'old')
        self.assertEqual(stderr.getvalue().count('progress_file_unavailable_analysis_continues'), 1)
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_unavailable_progress_directory_is_nonfatal(self):
        self.writer.path = self.root/'absent/progress.json'
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(self.writer.publish({'stage': 'load_ms1'}))

    def test_throttles_repeated_counts_but_publishes_stage_change_and_final(self):
        self.writer.min_interval = 10
        with mock.patch('progress_io.time.monotonic', return_value=1), mock.patch.object(Path, 'replace', wraps=None) as replace:
            for count in range(100):
                self.writer.publish({'stage': 'feature_detection', 'completed': count})
            self.writer.publish({'stage': 'feature_ms2_linkage'})
            self.writer.publish({'stage': 'complete'})
        self.assertEqual(replace.call_count, 3)

    def test_only_telemetry_is_best_effort_scientific_file_failure_still_raises(self):
        import extract_openms_feature_table as extract
        with mock.patch.object(Path, 'open', side_effect=PermissionError('science output failed')):
            with self.assertRaises(PermissionError):
                extract.write_csv(self.root/'features.csv', [{'feature_id': 'F1'}])

    @unittest.skipUnless(os.name == 'nt', 'native Windows file sharing fixture')
    def test_real_windows_file_handle_does_not_abort_and_recovers_after_release(self):
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        self.path.write_text('{"stage":"old"}')
        handle = kernel.CreateFileW(str(self.path), 0x80000000, 1, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(self.writer.publish({'stage': 'feature_detection'}))
            self.assertEqual(json.loads(self.path.read_text())['stage'], 'old')
        finally:
            kernel.CloseHandle(handle)
        self.assertTrue(self.writer.publish({'stage': 'complete'}))
        self.assertEqual(json.loads(self.path.read_text())['stage'], 'complete')


class ProgressStageUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from plantms_agent.desktop_fluent_app import PlantMSFluentApp, PIPELINE_LEVELS
        from plantms_agent.agent_core import RunRecord, SampleRequest
        from PySide6.QtWidgets import QTableWidget
        from qfluentwidgets import ProgressBar
        self.desktop = PlantMSFluentApp
        self.levels = PIPELINE_LEVELS
        self.view = SimpleNamespace(stage_table=QTableWidget(len(PIPELINE_LEVELS), 4),
            script_panel=SimpleNamespace(catalog_rows=[]), progress=ProgressBar(),
            _group_stage_states=PlantMSFluentApp._group_stage_states)
        self.record = RunRecord('synthetic', SampleRequest(plant='fixture_berry', plant_part='fruit',
            flower_state='flower', polarity='POS', raw_file='', raw_scan_file='', analysis_dir='',
            analysis_profile='group_ms_match', run_mode='final_pipeline'))
        self.record.events = [dict(step='intake_agent', status='complete', command=['worker','run_lcmsms_analysis_agent.py']),
            dict(step='conversion', status='complete', command=['worker','convert_raw_dual_route.py'])]

    def render(self):
        states = self.desktop._derive_script_states(None, self.record)
        self.desktop._render_levels(self.view, states, self.record)
        return {module: self.view.stage_table.item(row, 1).text() for row, (module, *_rest) in enumerate(self.levels)}

    def test_reproduced_failed_feature_stage_shows_conversion_complete_not_100_percent(self):
        self.record.status, self.record.blockers = 'failed', ['final_pipeline_failed']
        self.record.events += [dict(step='group_ms_screening', stage='feature_detection', status='running', detail_status='running')]
        states = self.render()
        self.assertEqual(states['intake_conversion'], '完成')
        self.assertEqual(states['conversion'], '完成')
        self.assertEqual(states['feature_extraction'], '失败')
        self.assertEqual(states['identity_annotation'], '等待')
        self.assertEqual(self.view.progress.value(), 40)

    def test_queued_command_is_not_completion(self):
        self.record.events = []
        self.record.commands = [['worker','run_lcmsms_analysis_agent.py']]
        states = self.render()
        self.assertEqual(states['intake_conversion'], '等待')
        self.assertEqual(self.view.progress.value(), 0)

    def test_retry_running_event_supersedes_historical_failure(self):
        self.record.events = [dict(step='conversion', status='failed', command=['worker','convert_raw_dual_route.py']),
            dict(step='conversion', status='running', command=['worker','convert_raw_dual_route.py'])]
        self.assertEqual(self.render()['conversion'], '运行中')

    def test_results_progress_does_not_replace_final_verification(self):
        self.record.status = 'failed'
        self.record.blockers = ['final_pipeline_manifest_invalid']
        self.record.events.append(dict(step='group_ms_screening', stage='group_results', status='complete'))
        self.assertEqual(self.render()['reporting'], '失败')
        self.assertEqual(self.view.progress.value(), 80)

    def test_only_verified_complete_run_reaches_100_percent(self):
        self.record.status = 'complete'
        states = self.render()
        self.assertEqual(self.view.progress.value(), 100)
        self.assertTrue(all(states[key] == '完成' for key in ('intake_conversion','conversion','feature_extraction','identity_annotation','reporting')))

    def test_quick_route_does_not_report_unused_tool_failures_or_missing_manifest_as_produced(self):
        from PySide6.QtWidgets import QLabel
        self.view._final_pipeline_dir_for_run = lambda run: Path('nonexistent-synthetic')
        self.view._read_reporting_summary = lambda path: {}
        self.view._refresh_knowledge_tables = mock.Mock()
        self.view.evidence_box = QLabel()
        self.record.artifacts.update(environment_report_status='pass_selected_local_route', final_pipeline_manifest='nonexistent-synthetic/final_pipeline_manifest.json')
        with mock.patch('plantms_agent.desktop_fluent_app.build_environment_report', side_effect=AssertionError('unused tool probe')):
            self.desktop._render_evidence(self.view, self.record)
        text = self.view.evidence_box.text()
        self.assertIn('已通过', text)
        self.assertIn('未产生', text)
        self.assertNotIn('final_pipeline_manifest.json', text)


if __name__ == '__main__':
    unittest.main()
