"""Explicit release-only synthetic UI checks, confined to the smoke output tree."""
import csv
import json
from concurrent.futures import Future
from pathlib import Path
from unittest import mock

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QMessageBox

from .batch_analysis_ui import BatchAnalysisDialog
from .application.project_deletion_service import ProjectDeletionService
from .manual_decisions import read_decisions,decision_for
from .literature_review_export import export_review_package


def verify_product_workflow(window, output):
    # Qt's offscreen plugin on Windows does not enumerate system fonts.
    # Load the installed fonts explicitly for release screenshot QA only.
    for name in ('msyh.ttc', 'msyhl.ttc', 'segoeui.ttf', 'consola.ttf'):
        font = Path('C:/Windows/Fonts')/name
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))
    root = Path(output).resolve().parent
    config = window.config
    if not (config.run_root.resolve().is_relative_to(root) and config.knowledge_base_dir.resolve().is_relative_to(root)):
        raise ValueError('Product smoke requires isolated runs and knowledge base under the output directory')
    fixtures = root/'synthetic_product_fixtures'
    fixtures.mkdir(exist_ok=True)
    paths = []
    for name in ('one', 'two'):
        raw = fixtures/(name+'.wiff')
        raw.write_bytes(b'synthetic queue fixture; not an instrument acquisition')
        Path(str(raw)+'.scan').write_bytes(b'synthetic paired fixture')
        paths.append(str(raw))
    template = dict(plant='未定浆果', plant_part='果实', flower_state='unknown', polarity='POS',
                    analysis_profile='group_ms_match', ms_match_sources='public,literature', discovery_scope='ms_first',
                    literature_ms1_match_mode='ppm', literature_ms1_match_value='10',
                    literature_ms2_match_mode='da', literature_ms2_match_value='0.06')
    assert [window.analysis_wizard_tabs.tabText(i) for i in range(3)]==['1  数据与样品','2  分析内容','3  核对并启动']
    for key,value in dict(plant='流程测试样品',plant_part='果实',raw_file=paths[0]).items():
        window.inputs[key].setText(value)
    window.inputs['polarity'].setCurrentText('POS')
    window.analysis_wizard_tabs.setCurrentIndex(0)
    window._move_analysis_wizard(1)
    assert window.analysis_wizard_tabs.currentIndex()==1
    window._move_analysis_wizard(1)
    assert window.analysis_wizard_tabs.currentIndex()==2 and window.analysis_start_button.isEnabled()
    assert paths[0] in window.analysis_confirmation.text()
    window.inputs['literature_ms1_match_value'].setCurrentText('20')
    window.inputs['analysis_profile'].setCurrentText('完整证据分析（高级）')
    window.inputs['analysis_profile'].setCurrentText('课题组 MS1+MS2 筛查（快速）')
    assert window._payload()['literature_ms1_match_value']=='20'
    window.inputs['literature_ms1_match_value'].setCurrentText('10')
    assert window.quick_online_checkbox.isEnabled()
    dialog = BatchAnalysisDialog(window.agent, template, window)
    dialog.timer.stop()
    signalled = []
    dialog.runStarted.connect(signalled.append)
    dialog.add_paths(paths)
    assert dialog.table.rowCount() == 2
    assert dialog.table.item(0, 6).text() == paths[0]+'.scan'
    dialog.common_plant.setText('共同浆果（合成测试）')
    dialog.apply_common()
    assert all(dialog.table.item(i, 1).text() == '共同浆果（合成测试）' for i in range(2))
    started = []

    def synthetic_execution(run_id, background):
        started.append(run_id)
        record = window.agent.load_run(run_id)
        record.status = 'failed' if len(started) == 1 else 'complete'
        record.message = 'synthetic orchestration fixture only'
        window.agent._save(record)

    with mock.patch.object(window.agent, '_start_execution', side_effect=synthetic_execution):
        dialog.start()
        window._last_batch_tick=0
        window._poll_batch_queues()
        dialog.poll()
        window._last_batch_tick=0
        window._poll_batch_queues()
        dialog.poll()
    batch = dialog.service.load()
    assert len(started) == 2 and len(set(started)) == 2
    assert signalled == started
    assert [item['status'] for item in batch['items']] == ['failed', 'complete']
    dialog.show()
    QApplication.processEvents()
    dialog.grab().save(str(root/'batch_queue_smoke.png'))
    dialog.close()
    assert not dialog.service.paused
    run = window.agent.load_run(started[1])
    pipeline = Path(run.request.analysis_dir)/'group_ms_pipeline_v1'
    queue = pipeline/'08b_review_priority_queue/review_priority_queue.csv'
    queue.parent.mkdir(parents=True)
    rows = []
    for index in range(205):
        rows.append(dict(candidate_id=f'FIXTURE{index}', feature_id=f'F{index}', candidate_name=f'Synthetic {index}',
                         screening_status='group_ms1_adaptive_fragment_screening_only',
                         match_source='literature' if index else 'public', precursor_mz='301.1',
                         reference_precursor_mz='301.1001', rt_min='1.2', ms1_error_ppm='-0.33',
                         ms1_error_da='-0.0001', ms2_matched_count='2', reference_fragment_count='2',
                         required_fragment_matches='2', fragment_evidence_level='multiple_fragment_support',
                         fragment_match_summary='2/2',
                         ms2_pairs_json=json.dumps([dict(observed_mz=150.,reference_mz=150.01,error_da=-.01,error_ppm=-66.66),dict(observed_mz=200.,reference_mz=200.02,error_da=-.02,error_ppm=-99.99)]),
                         ms2_error_mean_abs_da='0.005', review_flags='eic_peak_shape_not_verified'))
    rows[1]['feature_id']=rows[0]['feature_id']
    with queue.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    manifest = pipeline/'final_pipeline_manifest.json'
    manifest.write_text(json.dumps(dict(status='complete_group_ms_screening', group_screening_complete=True,
                                       exact_identity_confirmed=False, feature_count=204, matched_feature_count=204,
                                       match_rows=205, selected_sources=['public', 'literature'])), encoding='utf-8')
    run.artifacts.update(final_pipeline_manifest=str(manifest), review_priority_queue=str(queue))
    window.agent._save(run)
    window.selected_run_id = run.run_id
    window._render_run(run)
    from . import __version__
    assert '生成版本 '+__version__ in window.result_run_label.toolTip()
    assert window.final_preview_table.rowCount() == 200, window.pulse.findChildren(type(window.result_status_label))
    assert window.result_filter_combo.currentText() == '全部峰'
    assert '204' in window.result_preview_count_label.text()
    window.result_filter_combo.setCurrentText('逐条证据')
    window._change_result_page(1)
    assert window.final_preview_table.rowCount() == 5
    assert window.final_preview_table.item(0, 0).data(256)['candidate_id'] == 'FIXTURE200'
    window.result_evidence_filter_combo.setCurrentText('文献碎片筛查')
    assert window._result_page == 0
    window._result_filter_initialized_run_id = 'another-fixture'
    window._render_run(run)
    assert window.result_filter_combo.currentText() == '全部峰'
    assert window.final_preview_table.rowCount() == 200
    window.final_preview_table.selectRow(0)
    assert not window.result_accept_button.isEnabled()
    window.result_peak_candidate_combo.setCurrentIndex(2)
    window._set_selected_result_decision('excluded')
    decisions_path=window.agent.run_dir(run.run_id)/'manual_identity_decisions.json'
    decisions=read_decisions(decisions_path,run.run_id)
    assert decision_for(decisions,rows[0]).get('decision','')==''
    assert decision_for(decisions,rows[1])['decision']=='excluded'
    window.result_filter_combo.setCurrentText('逐条证据')
    window.result_evidence_filter_combo.setCurrentIndex(0)
    window.final_preview_table.selectRow(0)
    window._set_selected_result_decision('accepted')
    window.final_preview_table.selectRow(1)
    window._set_selected_result_decision('excluded')
    decisions_path=window.agent.run_dir(run.run_id)/'manual_identity_decisions.json'
    decisions=read_decisions(decisions_path,run.run_id)
    assert decision_for(decisions,rows[0])['decision']=='accepted'
    assert decision_for(decisions,rows[1])['decision']=='excluded'
    review_export=export_review_package(queue,fixtures/'review_export',manifest_path=manifest,
                                        decisions_path=decisions_path,expected_run_id=run.run_id)
    import zipfile
    with zipfile.ZipFile(review_export['workbook']) as z:
        text=z.read('xl/worksheets/sheet2.xml').decode('utf-8')  # Complete audit follows the admitted-result sheet.
        assert 'accepted' in text and 'excluded' in text
    window._navigate_to(window.final_results_tab_index)
    QApplication.processEvents()
    window.grab().save(str(root/'result_page_smoke.png'))
    window.agent.run_repository.archive(run.run_id)
    deletion = ProjectDeletionService(config.run_root)
    plan = deletion.preview(run.run_id)
    assert plan['eligible'], plan
    source = Path(run.request.raw_file)
    original = source.read_bytes()
    future = Future()
    future.set_result(plan)
    window._project_delete_future, window._project_delete_phase = future, 'preview'
    window._project_delete_service = deletion
    with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
        window._poll_project_delete()
    assert window.agent.state_path(run.run_id).is_file()
    result = deletion.apply(plan)
    assert result['status'] == 'complete', result
    assert not window.agent.run_dir(run.run_id).exists()
    assert source.read_bytes() == original
    return dict(status='passed', synthetic_orchestration_samples=2, actual_sample_analysis_run=False,
                analysis_three_step_flow=True,analysis_source_first=True,route_parameters_preserved=True,
                queue_failure_continues=True, closing_queue_pauses=False, closing_queue_keeps_dispatch=True, raw_scan_auto_pair=True,
                result_default_load=True, result_pagination=True, cross_run_filter_sync=True,
                candidate_decisions_independent=True,manual_decisions_exported=True,
                delete_confirmation_cancel_preserves=True, archived_analysis_deleted=True,
                original_source_preserved=True, model_requests_sent=0)
