import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from plantms_agent.config import AppConfig
from plantms_agent.desktop_fluent_app import PlantMSFluentApp
from plantms_agent.domain.run_record import RunRecord
from plantms_agent.domain.sample_request import SampleRequest


class ResultReviewRedesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = AppConfig(skill_dir=Path(__file__).resolve().parents[2]/'skill',
            run_root=self.root/'runs', knowledge_base_dir=self.root/'kb',
            config_path=self.root/'config.json', pubchem_cache_db=self.root/'kb/cache.sqlite')
        with mock.patch.object(AppConfig, 'load', return_value=self.config), mock.patch('plantms_agent.ai_agent_ui.AiAgentPage._refresh_key_status'):
            self.window = PlantMSFluentApp()
        self.window.timer.stop()
        self.window._toast = mock.Mock()
        self.analysis = self.root/'runs/test/analysis'
        self.pipeline = self.analysis/'group_ms_pipeline_v1'
        self.pipeline.mkdir(parents=True)
        self.queue = self.pipeline/'08b_review_priority_queue/review_priority_queue.csv'
        self.queue.parent.mkdir()
        self.run = RunRecord('test', SampleRequest.from_dict(dict(plant='test', plant_part='fruit', polarity='POS',
            run_mode='final_pipeline', analysis_profile='group_ms_match', analysis_dir=str(self.analysis))), status='complete')
        self.run.artifacts = dict(final_pipeline_manifest=str(self.pipeline/'final_pipeline_manifest.json'),
            review_priority_queue=str(self.queue))
        self.window.agent._save(self.run)
        self.window.selected_run_id = self.run.run_id
        self.rows = [dict(candidate_id=f'C{i}', feature_id=f'F{i}', candidate_name=f'Compound {i}',
            screening_status='group_ms1_adaptive_fragment_screening_only', match_source=source,
            precursor_mz='301.1', reference_precursor_mz='301.1001', rt_min='1.2',
            ms1_error_ppm='-0.3321', ms1_error_da='-0.0001', ms2_matched_count=str(3-i),
            ms2_error_mean_abs_da='0.005', reference_fragment_count='3', required_fragment_matches='2',
            fragment_evidence_level='multiple_fragment_support', matched_fragments='151.005 -> 151.000 (+0.005 Da)',
            doi='10.1000/example' if source=='literature' else '',
            substance_literature_doi='10.1000/example' if source=='literature' else '',
            article_title='Source paper', source_location='Table 1, row 2', reference_id=f'REF{i}',
            review_flags='adduct_comparison_unavailable;eic_peak_shape_not_verified')
            for i, source in enumerate(('public', 'literature'))]
        self.write_rows(self.rows)

    def tearDown(self):
        self.window.close()
        for executor in (self.window.ai_agent_page.executor, self.window._cleanup_executor,
                         self.window._dad_probe_executor, self.window.literature_scanner_widget.executor):
            executor.shutdown(wait=True)
        self.temp.cleanup()

    def write_rows(self, rows):
        with self.queue.open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(self.rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        (self.pipeline/'final_pipeline_manifest.json').write_text(json.dumps(dict(
            status='complete_group_ms_screening', group_screening_complete=True, exact_identity_confirmed=False,
            feature_count=30, matched_feature_count=2, match_rows=len(rows), selected_sources=['public', 'literature'])), encoding='utf-8')

    def render(self):
        self.window._render_final_outputs(self.run)
        self.window._render_review_priority_preview(self.run)
        self.window.right_tabs.setCurrentIndex(self.window.final_results_tab_index)
        self.window.show()
        self.app.processEvents()

    def test_legacy_generation_and_quality_are_visible_without_claiming_zero_quality(self):
        self.render()
        self.assertIn('生成版本 未记录',self.window.result_run_label.toolTip())
        self.window.result_filter_combo.setCurrentText('逐条证据')
        self.window.result_evidence_filter_combo.setCurrentText('仅质量复核合格')
        self.assertIn('旧版未计算质量 2 条',self.window.result_preview_count_label.text())
        self.assertEqual(self.window.final_preview_table.rowCount(),0)

    def test_table_first_default_ms2_source_tabs_and_secondary_menu(self):
        self.render()
        self.assertIsNone(self.window.result_feature_list)
        self.assertEqual(self.window.result_review_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertTrue(self.window.result_review_splitter.widget(0).isAncestorOf(self.window.final_preview_table))
        self.assertEqual(self.window.result_plot_tabs.currentIndex(), 2)
        self.assertEqual([self.window.result_detail_tabs.tabText(i) for i in range(3)], ['文献来源', '匹配明细', '审计与限制'])
        self.assertTrue(self.window.review_export_button.isVisible())
        self.assertFalse(self.window.result_blocker_box.isVisible())
        self.assertFalse(self.window.result_cleanup_button.isVisible())
        self.window.result_more_menu.popup(self.window.result_more_button.mapToGlobal(self.window.result_more_button.rect().bottomLeft()))
        self.app.processEvents()
        self.assertTrue(self.window.result_cleanup_button.isVisible())
        self.assertTrue(self.window.result_output_button.isVisible())
        self.window.result_more_menu.close()

    def test_select_candidate_and_empty_search_do_not_retain_old_evidence(self):
        self.render()
        self.window.final_preview_table.selectRow(1)
        self.window.result_peak_candidate_combo.setCurrentIndex(1)
        self.assertIn('Source paper', self.window.result_provenance_detail.text())
        self.assertTrue(self.window.result_evidence_doi_button.isEnabled())
        self.assertIn('-0.3321', self.window.result_spectrum_detail.text())
        self.assertIn('151.005', self.window.result_spectrum_detail.text())
        self.window.result_search_input.setText('nothing-matches')
        self.window._refresh_result_filter()
        self.assertEqual(self.window.final_preview_table.rowCount(), 0)
        self.assertEqual(self.window.result_candidate_header.text(), '未选择候选')
        self.assertFalse(self.window.result_accept_button.isEnabled())
        self.assertFalse(self.window.result_evidence_doi_button.isEnabled())
        self.assertNotIn('Source paper', self.window.result_provenance_detail.text())
        self.assertIn('0 / 0', self.window.result_preview_count_label.text())

    def test_search_can_find_verified_peak_rt_as_well_as_algorithm_rt(self):
        self.rows[0]['eic_apex_rt_min']='9.87654'
        self.write_rows(self.rows)
        self.render()
        self.window.result_search_input.setText('9.87654')
        self.window._refresh_result_filter()
        self.assertEqual(self.window.final_preview_table.rowCount(),1)
        self.assertEqual(self.window.final_preview_table.item(0,0).data(Qt.ItemDataRole.UserRole)['feature_id'],'F0')

    def test_route_specific_filter_options_and_source_filter(self):
        self.render()
        self.assertEqual([self.window.result_filter_combo.itemText(i) for i in range(4)],['可回查峰','待核峰','全部峰','逐条证据'])
        self.assertGreaterEqual(self.window.result_evidence_filter_combo.findText('仅质量复核合格'),0)
        self.assertGreaterEqual(self.window.result_evidence_filter_combo.findText('花色苷名称线索（待核）'),0)
        self.assertEqual(self.window.result_filter_combo.findText('算法候选'), -1)
        self.window.result_filter_combo.setCurrentText('逐条证据')
        self.window.result_evidence_filter_combo.setCurrentText('文献碎片筛查')
        self.assertEqual(self.window.final_preview_table.rowCount(), 1)
        self.assertEqual(self.window.final_preview_table.item(0, 0).data(Qt.ItemDataRole.UserRole)['match_source'], 'literature')
        self.run.request.analysis_profile = 'full_evidence'
        self.run.run_id = 'full-test'
        self.window._render_final_outputs(self.run)
        self.assertEqual(self.window.result_filter_combo.count(), 7)
        self.assertEqual(self.window.result_filter_combo.findText('单碎片支持'), -1)

    def test_candidate_specific_manual_judgment_is_displayed_and_preserved(self):
        self.rows[1]['feature_id'] = self.rows[0]['feature_id']
        self.write_rows(self.rows)
        self.render()
        self.assertEqual(self.window.final_preview_table.rowCount(),1)
        self.assertFalse(self.window.result_accept_button.isEnabled())
        self.window.result_peak_candidate_combo.setCurrentIndex(1)
        self.window._set_selected_result_decision('accepted')
        self.assertIn('已接受候选', self.window.result_manual_decision_label.text())
        self.window.result_peak_candidate_combo.setCurrentIndex(2)
        self.assertEqual(self.window.result_manual_decision_label.text(), '人工判断：未处理')
        self.window._set_selected_result_decision('excluded')
        self.assertIn('已排除此候选', self.window.result_manual_decision_label.text())
        self.assertEqual(self.window.final_preview_table.currentRow(), 0)
        from plantms_agent.manual_decisions import decision_for
        decisions=self.window._read_manual_identity_decisions()
        self.assertEqual(decision_for(decisions,self.rows[0])['decision'],'accepted')
        self.assertEqual(decision_for(decisions,self.rows[1])['decision'],'excluded')

    def test_preview_cap_is_explicit_and_source_remains_full(self):
        rows = [dict(self.rows[0], candidate_id=f'C{i}', feature_id=f'F{i}') for i in range(205)]
        self.write_rows(rows)
        before = self.queue.read_bytes()
        self.render()
        self.assertEqual(self.window.final_preview_table.rowCount(), 200)
        self.assertIn('200 / 205', self.window.result_preview_count_label.text())
        self.assertEqual(self.queue.read_bytes(), before)
        self.assertTrue(self.window.review_export_button.isEnabled())
        self.window._change_result_page(1)
        self.assertEqual(self.window.final_preview_table.rowCount(), 5)
        self.assertIn('2 / 2', self.window.result_page_label.text())
        self.assertEqual(self.window.final_preview_table.item(0, 0).data(Qt.ItemDataRole.UserRole)['candidate_id'], 'C200')
        self.assertEqual(self.queue.read_bytes(), before)

    def test_normal_run_refresh_loads_default_results_without_a_filter_click(self):
        self.window._render_run(self.run)
        self.assertEqual(self.window.final_preview_table.rowCount(), 2)
        self.assertEqual(self.window.result_filter_combo.currentText(), '全部峰')
        self.window.result_filter_combo.setCurrentText('逐条证据')
        self.window.result_evidence_filter_combo.setCurrentText('文献碎片筛查')
        self.assertEqual(self.window.final_preview_table.rowCount(), 1)
        self.window._result_filter_initialized_run_id = 'another-project'
        self.window._render_run(self.run)
        self.assertEqual(self.window.result_filter_combo.currentText(), '全部峰')
        self.assertEqual(self.window.final_preview_table.rowCount(), 2)

    def test_small_window_keeps_table_and_primary_action_visible(self):
        self.render()
        for width, height in ((1550, 1000), (1280, 800), (1060, 700)):
            self.window.resize(width, height)
            self.app.processEvents()
            self.assertEqual((self.window.width(), self.window.height()), (width, height))
            self.assertGreaterEqual(self.window.final_preview_table.width(), 650)
            self.assertGreaterEqual(self.window.final_preview_table.height(), 180)
            button = self.window.review_export_button
            position = button.mapTo(self.window, button.rect().topLeft())
            self.assertGreaterEqual(position.x(), 0)
            self.assertLessEqual(position.x()+button.width(), width)

    def test_public_spectrum_does_not_masquerade_as_paper_and_flags_are_separate(self):
        self.render()
        self.window.result_peak_candidate_combo.setCurrentIndex(1)
        self.assertIn('公共MS/MS谱库', self.window.result_provenance_detail.text())
        self.assertNotIn('论文：', self.window.result_provenance_detail.text())
        self.assertIn('未能比较加合物一致性', self.window.result_evidence_detail.text())
        self.assertNotIn('151.005', self.window.result_evidence_detail.text())
        self.assertEqual(self.window.result_audit_button.text(), '复核事项 2')
        self.window.result_audit_button.click()
        self.assertEqual(self.window.result_detail_tabs.currentIndex(), 2)


if __name__ == '__main__':
    unittest.main()
