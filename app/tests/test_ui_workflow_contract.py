from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication,QTabWidget
from plantms_agent.analysis_form import route_summary, validate_analysis_form
from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig
from plantms_agent.desktop_fluent_app import PlantMSFluentApp
from plantms_agent.literature_library_panel import LiteratureLibraryPanel

ROOT = Path(__file__).resolve().parents[2]


class UiWorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.raw = self.root / 'sample.wiff'
        self.scan = self.root / 'sample.wiff.scan'
        self.raw.write_bytes(b'synthetic fixture only')
        self.scan.write_bytes(b'synthetic fixture only')
        self.config = AppConfig(skill_dir=ROOT / 'skill', python_exe=Path(sys.executable),
                                run_root=self.root / 'runs', knowledge_base_dir=self.root / 'kb',
                                pubchem_cache_db=self.root / 'kb/cache.sqlite', config_path=self.root / 'config.json')

    def window(self):
        with mock.patch.object(AppConfig, 'load', return_value=self.config):
            window = PlantMSFluentApp()
        window.timer.stop()
        self.addCleanup(window._cleanup_executor.shutdown, wait=True)
        self.addCleanup(window.close)
        return window

    def valid_form(self, window):
        for field, value in {'plant':'blueberry', 'plant_part':'fruit', 'raw_file':str(self.raw)}.items():
            window.inputs[field].setText(value)
        window.inputs['flower_state'].setCurrentText('含花青素')
        window.inputs['polarity'].setCurrentText('POS')

    def test_data_first_and_summary_lists_current_step_issues(self):
        window = self.window()
        self.assertEqual(window.analysis_wizard_tabs.tabText(0), '1  数据与样品')
        issues = validate_analysis_form(window._payload())
        self.assertEqual(window.analysis_issues_list.count(), len(issues))
        self.assertGreaterEqual(len(issues), 5)
        self.assertFalse(window.analysis_start_button.isEnabled())
        self.assertIn('选择 WIFF', window.analysis_summary_detail.text())

    def test_next_stays_on_incomplete_sample_and_clicking_issue_focuses_it(self):
        window = self.window()
        window.analysis_wizard_tabs.setCurrentIndex(0)
        with mock.patch.object(window, '_toast'):
            window._move_analysis_wizard(1)
        self.assertEqual(window.analysis_wizard_tabs.currentIndex(), 0)
        item = window.analysis_issues_list.item(window.analysis_issues_list.count()-1)
        window._focus_analysis_issue(item)
        self.assertEqual(window.analysis_wizard_tabs.currentIndex(), 0)

    def test_valid_form_requires_final_step_and_scan_is_auto_selected(self):
        window = self.window()
        self.valid_form(window)
        self.assertEqual(window.inputs['raw_scan_file'].text(), str(self.scan))
        self.assertEqual(validate_analysis_form(window._payload()), [])
        self.assertFalse(window.analysis_start_button.isEnabled())
        window.analysis_wizard_tabs.setCurrentIndex(2)
        self.assertTrue(window.analysis_start_button.isEnabled())

    def test_regular_analysis_only_needs_data_then_content_then_confirmation(self):
        window=self.window()
        self.valid_form(window)
        self.assertFalse(window.analysis_start_button.isVisible())
        window._move_analysis_wizard(1)
        self.assertEqual(window.analysis_wizard_tabs.currentIndex(),1)
        self.assertTrue(all(not button.isChecked() for button,panel in window._analysis_folds))
        window._move_analysis_wizard(1)
        self.assertEqual(window.analysis_wizard_tabs.currentIndex(),2)
        self.assertTrue(window.analysis_start_button.isEnabled())
        self.assertIn(str(self.raw),window.analysis_confirmation.text())
        self.assertIn('10 ppm',window.analysis_confirmation.text())
        self.assertIn('0.06 Da',window.analysis_confirmation.text())
        self.assertEqual(window._payload()['analysis_profile'],'group_ms_match')

    def test_route_switch_keeps_each_routes_own_parameters_and_hidden_values(self):
        window=self.window()
        window.inputs['literature_ms1_match_value'].setCurrentText('20')
        window.partial_conversion_checkbox.setChecked(True)
        window.inputs['analysis_profile'].setCurrentText('完整证据分析（高级）')
        window.inputs['literature_ms1_match_mode'].setCurrentText('小数位相同（粗筛）')
        window.inputs['literature_ms1_match_value'].setCurrentText('2')
        window.inputs['discovery_scope'].setCurrentText('定向筛选')
        window.inputs['analysis_profile'].setCurrentText('课题组 MS1+MS2 筛查（快速）')
        self.assertEqual(window._payload()['literature_ms1_match_value'],'20')
        self.assertEqual(window._payload()['literature_ms1_match_mode'],'ppm')
        self.assertEqual(window._payload()['discovery_scope'],'ms_first')
        self.assertEqual(window._payload()['allow_partial_conversion'],'true')
        window.inputs['analysis_profile'].setCurrentText('完整证据分析（高级）')
        self.assertEqual(window._payload()['literature_ms1_match_value'],'2')
        self.assertEqual(window._payload()['literature_ms1_match_mode'],'decimal_places')
        self.assertEqual(window._payload()['discovery_scope'],'dad_targeted')
        self.assertEqual(window._payload()['allow_partial_conversion'],'false')

    def test_error_focus_opens_nested_optional_inputs_on_the_actual_page(self):
        window=self.window();self.valid_form(window)
        window.inputs['mgf'].setText('missing.mgf')
        window.analysis_wizard_tabs.setCurrentIndex(2)
        issue=next(issue for issue in validate_analysis_form(window._payload()) if issue.field=='mgf')
        window._focus_analysis_field(issue.field,issue.step)
        self.assertEqual(window.analysis_wizard_tabs.currentIndex(),1)
        parents=[(button,panel) for button,panel in window._analysis_folds if panel.isAncestorOf(window.inputs['mgf'])]
        self.assertEqual(len(parents),2)
        self.assertTrue(all(button.isChecked() for button,panel in parents))

    def test_optical_inputs_only_apply_when_explicitly_selected(self):
        window=self.window();self.valid_form(window)
        window.inputs['quick_dad_chromatogram'].setText('missing.csv')
        window.inputs['optical_time_offset_min'].setText('bad')
        self.assertEqual(validate_analysis_form(window._payload()),[])
        window.inputs['optical_source_mode'].setCurrentText('使用同一针CSV')
        issues=validate_analysis_form(window._payload())
        self.assertEqual({i.field for i in issues},{'quick_dad_chromatogram','optical_time_offset_min'})
        window._focus_analysis_field(issues[0].field,issues[0].step)
        self.assertEqual(window.analysis_wizard_tabs.currentIndex(),1)
        self.assertTrue(window.inputs['quick_dad_chromatogram'].isEnabled())

    def test_unavailable_pages_are_not_choices_and_environment_is_separate(self):
        window=self.window()
        found=0
        for notebook in window.right_tabs.findChildren(QTabWidget):
            for i in range(notebook.count()):
                if notebook.widget(i).property('unavailableWorkspace'):
                    found+=1
                    self.assertFalse(notebook.isTabVisible(i))
        self.assertGreaterEqual(found,8)
        self.assertFalse(window.activity_endpoint_combo.isEnabled())
        self.assertFalse(window.right_tabs.widget(window.new_analysis_tab_index).isAncestorOf(window.inputs['skill_dir']))
        self.assertTrue(window.right_tabs.widget(window.system_tab_index).isAncestorOf(window.inputs['skill_dir']))

    def test_manual_scan_is_not_silently_overwritten_and_wrong_pair_blocks(self):
        window = self.window()
        other = self.root / 'other.wiff.scan'
        other.write_bytes(b'synthetic other')
        window.inputs['raw_scan_file'].setText(str(other))
        self.valid_form(window)
        self.assertEqual(window.inputs['raw_scan_file'].text(), str(other))
        self.assertTrue(any(issue.field == 'raw_scan_file' for issue in validate_analysis_form(window._payload())))

    def test_intake_choice_never_becomes_analysis_and_ignores_hidden_inputs(self):
        window = self.window()
        self.valid_form(window)
        window.inputs['analysis_dir'].setText(str(self.root / 'custom'))
        window.inputs['run_mode'].setCurrentText('只做入口检查')
        window.ms_route_checkboxes['public'].setChecked(False)
        window.ms_route_checkboxes['literature'].setChecked(False)
        window.inputs['mgf'].setText('missing-file.mgf')
        payload = window._payload()
        self.assertEqual(payload['run_mode'], 'intake_only')
        self.assertEqual(payload['mgf'], '')
        self.assertEqual(validate_analysis_form(payload), [])
        req = SampleRequest.from_dict({**payload, 'analysis_dir': str(self.root / 'custom')})
        self.assertEqual(req.validate(), [])
        self.assertIn('不转换', route_summary(payload)[1])

    def test_fast_route_clears_unused_fields_but_preserves_reusable_feature_input(self):
        window = self.window()
        self.valid_form(window)
        for field in ('mdmsp', 'manual_targets', 'raw_feature_universe', 'dad_chromatogram'):
            window.inputs[field].setText('missing-unused-file')
        window.target_class_selector.checkboxes['all'].setChecked(False)
        payload = window._payload()
        self.assertEqual(payload['target_compound_classes'], 'all')
        self.assertEqual(validate_analysis_form(payload), [])
        window.inputs['mgf'].setText('missing-used.mgf')
        self.assertTrue(any(issue.field == 'mgf' for issue in validate_analysis_form(window._payload())))

    def test_invalid_submission_does_not_save_settings_or_create_run(self):
        window = self.window()
        with mock.patch.object(window, '_apply_settings_from_inputs') as save, mock.patch.object(window.agent, 'create_run') as create, mock.patch.object(window, '_toast'):
            window._start_run()
        save.assert_not_called()
        create.assert_not_called()

    def test_duplicate_or_creation_failure_restores_submission_state(self):
        window = self.window()
        self.valid_form(window)
        window.analysis_wizard_tabs.setCurrentIndex(2)
        with mock.patch.object(window, '_submit_analysis', side_effect=RuntimeError('fixture failure')), mock.patch.object(window, '_toast'):
            window._start_run()
        self.assertFalse(window._submitting_analysis)
        self.assertTrue(window.analysis_start_button.isEnabled())

    def test_background_completion_does_not_interrupt_new_draft(self):
        window = self.window()
        window.right_tabs.setCurrentIndex(window.new_analysis_tab_index)
        run = SimpleNamespace(run_id='fixture', status='complete', artifacts={'final_output_dir':'fixture'})
        with mock.patch.object(window, '_toast'):
            window._auto_show_final_results(run)
        self.assertEqual(window.right_tabs.currentIndex(), window.new_analysis_tab_index)
        self.assertEqual(window.workflow_context_label.text(), '新建草稿 · 尚未启动')

    def test_running_group_results_do_not_display_zero_as_finished(self):
        window = self.window()
        req = SampleRequest(plant='blueberry', plant_part='fruit', flower_state='flower', polarity='POS',
                            raw_file=str(self.raw), raw_scan_file=str(self.scan), analysis_dir=str(self.root),
                            run_mode='final_pipeline', analysis_profile='group_ms_match')
        run = RunRecord('fixture', req, status='running')
        window._render_final_outputs(run)
        self.assertIn('尚未完成', window.final_output_box.text())
        self.assertFalse(window.review_export_button.isEnabled())
        self.assertFalse(window.result_master_button.isEnabled())
        self.assertEqual(window.result_status_label.text(), '正在执行')

    def test_fast_progress_does_not_claim_unselected_modules_complete(self):
        window = self.window()
        req = SampleRequest(plant='blueberry', plant_part='fruit', flower_state='flower', polarity='POS',
                            raw_file=str(self.raw), raw_scan_file=str(self.scan), analysis_dir=str(self.root),
                            run_mode='final_pipeline', analysis_profile='group_ms_match')
        window._render_levels({}, RunRecord('fixture', req, status='complete'))
        from plantms_agent.desktop_fluent_app import PIPELINE_LEVELS
        excluded = [index for index, row in enumerate(PIPELINE_LEVELS) if row[0] in {'peak_evidence', 'target_backsearch'}]
        self.assertTrue(all(window.stage_table.isRowHidden(index) for index in excluded))
        self.assertTrue(all(window.stage_table.item(index, 1).text() == '未启用' for index in excluded))

    def test_empty_result_selection_disables_manual_actions_and_clears_old_doi(self):
        window = self.window()
        window._selected_result_doi_url = 'https://doi.org/10.0000/stale'
        window._render_selected_result_evidence()
        self.assertFalse(window.result_accept_button.isEnabled())
        self.assertFalse(window.result_exclude_button.isEnabled())
        self.assertEqual(window._selected_result_doi_url, '')

    def test_intake_backend_never_calls_dad_conversion_or_pipeline(self):
        agent = PlantMSAgent(self.config)
        req = SampleRequest(plant='blueberry', plant_part='fruit', flower_state='flower', polarity='POS',
                            raw_file=str(self.raw), raw_scan_file=str(self.scan), analysis_dir=str(self.root),
                            run_mode='intake_only', discovery_scope='parallel', dad_wavelengths='520')
        record = RunRecord('fixture', req)
        agent._save(record)
        with mock.patch.multiple(agent, _validate_environment=mock.Mock(),
                                 _normalize_request_metadata=mock.Mock(return_value=True),
                                 _resolve_existing_analysis_inputs=mock.Mock(), _run_intake=mock.Mock(),
                                 _ensure_dad_chromatogram=mock.Mock(), _run_conversion_if_needed=mock.Mock(),
                                 _run_final_pipeline=mock.Mock(), _collect_artifacts=mock.Mock()):
            agent.execute_run('fixture')
            agent._ensure_dad_chromatogram.assert_not_called()
            agent._run_conversion_if_needed.assert_not_called()
            agent._run_final_pipeline.assert_not_called()
            agent._collect_artifacts.assert_not_called()
        self.assertEqual(agent.load_run('fixture').status, 'complete')

    def test_intake_environment_does_not_require_spectral_libraries(self):
        agent = PlantMSAgent(self.config)
        req = SampleRequest(plant='blueberry', plant_part='fruit', flower_state='flower', polarity='POS',
                            raw_file=str(self.raw), raw_scan_file=str(self.scan), analysis_dir=str(self.root),
                            run_mode='intake_only', analysis_profile='group_ms_match', ms_match_sources='')
        record = RunRecord('fixture', req, status='running')
        with mock.patch('plantms_agent.application.run_preparation_service.build_environment_report') as preflight:
            agent.run_preparation_service.validate_environment(record)
        preflight.assert_not_called()
        self.assertEqual(record.artifacts['environment_report_status'], 'pass_intake_only')
        self.assertEqual(record.blockers, [])

    def test_private_library_is_visible_and_hash_mismatch_is_not_counted(self):
        directory = self.config.knowledge_base_dir / 'private_literature_ms_library'
        directory.mkdir(parents=True)
        path = directory / 'private_literature_ms_evidence.csv'
        row = dict(compound_name='synthetic_candidate', precursor_mz='300', source_independent_fragment_count='2',
                   screening_eligible='true', evidence_review_status='source_checked_screening',
                   precursor_mass_role='explicit_observed_column', fragment_semantics='product_ion_column',
                   source_id='fixture', doi='10.0000/fixture', source_location='table 1 row 1',
                   xml_sha256='synthetic', library_version='test', review_record_sha256='synthetic')
        with path.open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(row)); writer.writeheader(); writer.writerow(row)
        manifest = directory / 'library_manifest.json'
        manifest.write_text(json.dumps({'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}))
        panel = LiteratureLibraryPanel(self.config)
        self.addCleanup(panel.pool.shutdown, wait=True)
        self.addCleanup(panel.close)
        private = [row for row in panel.rows if row['_library_origin'] == '本机私有库']
        self.assertEqual(len(private), 1)
        self.assertTrue(private[0]['_screening_available'])
        manifest.write_text(json.dumps({'sha256': 'bad'}))
        panel.reload()
        private = [row for row in panel.rows if row['_library_origin'] == '本机私有库']
        self.assertFalse(private[0]['_screening_available'])
        self.assertIn('版本校验失败', panel.status.text())


if __name__ == '__main__':
    unittest.main()
