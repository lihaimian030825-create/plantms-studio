from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from . import __version__
from .config import AppConfig
from .runtime_logging import configure_runtime_logging, write_crash_record


def _smoke_test_output() -> Path | None:
    try:
        index = sys.argv.index("--smoke-test")
    except ValueError:
        return None
    if index + 1 >= len(sys.argv):
        raise ValueError("--smoke-test requires an output JSON path")
    return Path(sys.argv[index + 1]).resolve()


def main() -> None:
    config = AppConfig.load()
    logger, log_path = configure_runtime_logging(config)
    smoke_output = _smoke_test_output()
    if smoke_output is not None:
        import openai
        import pypdf
        from openai import OpenAI

        from .desktop_fluent_app import PlantMSFluentApp  # noqa: F401 - import is the GUI dependency smoke test.

        client = OpenAI(api_key="release-smoke-test-key", base_url=config.ai_base_url)
        client.close()

        payload = {
            "status": "pass",
            "application_version": __version__,
            "frozen": bool(getattr(sys, "frozen", False)),
            "executable": sys.executable,
            "skill_dir": str(config.skill_dir),
            "python_exe": str(config.python_exe),
            "config_path": str(config.config_path),
            "config_problems": config.validate(),
            "ai_model": config.ai_model,
            "literature_ai_model": config.literature_ai_model,
            "ai_base_url": config.ai_base_url,
            "openai_sdk_version": openai.__version__,
            "pypdf_version": pypdf.__version__,
            "literature_required_scripts": {
                name: (config.scripts_dir / name).is_file()
                for name in (
                    "scan_local_literature_ms_tables.py",
                    "build_private_literature_ms_library.py",
                )
            },
        }
        from .reporting_policy import POLICY_VERSION
        payload['reporting_contract_version'] = POLICY_VERSION
        if '--smoke-test-gui' in sys.argv:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance() or QApplication([])
            window = PlantMSFluentApp()
            try:
                window.timer.stop()
                window.show()
                app.processEvents()
                for index, button in window.nav_buttons.items():
                    button.click()
                    app.processEvents()
                    if window.right_tabs.currentIndex() != index:
                        raise RuntimeError('gui_navigation_smoke_failed')
                if not all((window.history_remove_button, window.history_restore_button,
                            window.history_archive_toggle, window.quick_online_checkbox,
                            window.quick_online_start_button, window.quick_online_open_button)):
                    raise RuntimeError('gui_project_or_network_controls_missing')
                if window._payload()['quick_online_literature'] != 'false':
                    raise RuntimeError('optional_network_must_default_off')
                if window._payload()['allow_partial_conversion'] != 'false':
                    raise RuntimeError('partial_conversion_must_default_off')
                if not window.partial_recovery_button:
                    raise RuntimeError('partial_recovery_control_missing')
                payload['partial_conversion_controls_present'] = True
                payload['gui_constructed'] = True
                if '--smoke-test-product-flow' in sys.argv:
                    from .product_smoke import verify_product_workflow
                    payload['product_workflow'] = verify_product_workflow(window, smoke_output)
                if (window.result_feature_list is not None
                        or window.result_plot_tabs.currentIndex() != 2
                        or window.result_detail_tabs.count() != 3
                        or window.result_review_splitter.count() != 2
                        or window.result_more_menu.actions()[0].defaultWidget() is None):
                    raise RuntimeError('result_review_layout_smoke_failed')
                payload['result_review_layout_passed'] = True
                payload['navigation_pages'] = window.right_tabs.count()
                payload['project_archive_controls_present'] = True
                payload['quick_online_controls_present'] = True
                if '--smoke-test-ai-settings' in sys.argv:
                    page = window.ai_agent_page
                    page.model_input.setText('smoke-unified')
                    page.base_url_input.setText('https://settings-smoke.invalid/v1')
                    page._save_model_settings()
                    app.processEvents()
                    if ('smoke-unified' not in window.ai_route_summary.text()
                            or window.ai_route_table.rowCount() != 3
                            or hasattr(page, 'literature_model_input')
                            or window.literature_scanner_widget.model != 'smoke-unified'
                            or window.literature_scanner_widget.config.ai_base_url != 'https://settings-smoke.invalid/v1'
                            or AppConfig.load().literature_ai_model != 'smoke-unified'
                            or AppConfig.load().ai_model != 'smoke-unified'):
                        raise RuntimeError('gui_ai_settings_sync_smoke_failed')
                    window._open_ai_model_settings()
                    if not page.settings_toggle.isChecked():
                        raise RuntimeError('gui_ai_model_settings_entry_failed')
                    payload['ai_settings_sync_passed'] = True
                    payload['unified_ai_model_passed'] = True
                    payload['model_requests_sent'] = 0
                if '--smoke-test-metadata-recovery' in sys.argv:
                    from .domain.run_record import RunRecord
                    from .domain.sample_request import SampleRequest
                    from unittest import mock
                    run = RunRecord(run_id='isolated-metadata-smoke', status='needs_user',
                        request=SampleRequest.from_dict(dict(plant='待核对浆果', plant_part='果实 绿果',
                            flower_state='flower', polarity='POS', raw_file='smoke.wiff',
                            raw_scan_file='smoke.wiff.scan', analysis_dir=str(config.run_root/'smoke-analysis'),
                            analysis_profile='group_ms_match', quick_online_literature=True)),
                        blockers=['blocked_offline_metadata_needs_code'])
                    window.agent.run_dir(run.run_id).mkdir(parents=True)
                    window.agent._save(run)
                    window.selected_run_id = run.run_id
                    window._render_metadata_confirmation(run)
                    if window.metadata_confirmation_card.isHidden() or not window.metadata_retry_button.isEnabled():
                        raise RuntimeError('metadata_recovery_controls_missing')
                    window.metadata_part_input.setText('未保存描述')
                    window._render_metadata_confirmation(run)
                    if window.metadata_part_input.text() != '未保存描述':
                        raise RuntimeError('metadata_refresh_overwrote_draft')
                    with mock.patch.object(window.agent, '_start_execution', side_effect=RuntimeError('unexpected_analysis')), mock.patch('plantms_agent.application.run_preparation_service.normalize_with_ai', side_effect=RuntimeError('unexpected_network')):
                        ready = window.agent.retry_metadata_normalization(run.run_id,
                            updates={'plant': 'smoke_berry', 'plant_part': 'fruit'}, use_ai=False, background=False)
                    window._render_metadata_confirmation(ready)
                    if ready.blockers != ['metadata_ready_to_continue'] or window.metadata_continue_button.isHidden():
                        raise RuntimeError('metadata_retry_did_not_wait_for_explicit_continue')
                    payload['metadata_recovery_passed'] = True
                    payload['model_requests_sent'] = 0
                if '--smoke-test-progress-stages' in sys.argv:
                    from .domain.run_record import RunRecord
                    from .domain.sample_request import SampleRequest
                    failed = RunRecord('isolated-progress-smoke', SampleRequest.from_dict(dict(
                        plant='smoke_berry', plant_part='fruit', flower_state='flower', polarity='POS',
                        analysis_profile='group_ms_match', run_mode='final_pipeline')),
                        status='failed', blockers=['final_pipeline_failed'], events=[
                            dict(step='intake_agent', status='complete', command=['worker','run_lcmsms_analysis_agent.py']),
                            dict(step='conversion', status='complete', command=['worker','convert_raw_dual_route.py']),
                            dict(step='group_ms_screening', stage='feature_detection', status='running')])
                    window._render_levels(window._derive_script_states(failed), failed)
                    if window.progress.value() != 40 or window.stage_table.item(1, 1).text() != '完成' or window.stage_table.item(2, 1).text() != '失败':
                        raise RuntimeError('stage_failure_or_progress_misreported')
                    payload['progress_stage_fix_passed'] = True
                    group_dir = smoke_output.parent / 'isolated-summary' / 'group_ms_pipeline_v1'
                    group_dir.mkdir(parents=True, exist_ok=True)
                    (group_dir / 'final_pipeline_manifest.json').write_text(json.dumps(dict(
                        status='complete_group_ms_screening', group_screening_complete=True,
                        exact_identity_confirmed=False, feature_count=90392, matched_feature_count=22,
                        match_rows=86)), encoding='utf-8')
                    failed.request.analysis_dir = str(group_dir.parent)
                    failed.status, failed.blockers = 'complete', []
                    window._render_levels(window._derive_script_states(failed), failed)
                    window._render_evidence(failed)
                    if '22 个命中特征' not in window.evidence_box.text() or '86 条候选' not in window.evidence_box.text():
                        raise RuntimeError('quick_completed_summary_missing')
                    if 'SIRIUS' in window.stage_table.item(5, 2).text():
                        raise RuntimeError('quick_summary_uses_legacy_predictor_route')
                    payload['quick_completion_summary_passed'] = True
                    payload['model_requests_sent'] = 0
            finally:
                # Release-only fixtures must never leave an offscreen exit prompt.
                # No real sample execution is started by these smoke checks.
                window._exit_when_idle=True
                window.close()
                for executor in (window.ai_agent_page.executor, window._cleanup_executor,
                                 window._dad_probe_executor, window.literature_scanner_widget.executor):
                    executor.shutdown(wait=True)
                app.processEvents()
        if '--smoke-test-network' in sys.argv:
            from .application.quick_online_literature import bounded_fetch, fetch_items
            items = bounded_fetch(fetch_items, 'cyanidin berry LC-MS/MS', 8)
            payload['public_network_smoke'] = {
                'status': 'reachable', 'result_rows': len(items),
                'doi_rows': sum(bool(item.get('DOI')) for item in items),
                'raw_data_uploaded': False, 'key_used': False,
            }
        smoke_output.parent.mkdir(parents=True, exist_ok=True)
        smoke_output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info("smoke_test_complete output=%s", smoke_output)
        return

    def exception_hook(exc_type: type[BaseException], exc: BaseException, tb: object) -> None:
        crash_path = write_crash_record(config, exc_type, exc, tb)
        logger.critical("unhandled_exception crash_record=%s", crash_path, exc_info=(exc_type, exc, tb))
        traceback.print_exception(exc_type, exc, tb)

    sys.excepthook = exception_hook
    logger.info("desktop_launcher_ready log=%s", log_path)
    try:
        from .desktop_fluent_app import main as fluent_main

        fluent_main()
    except Exception as exc:
        exception_hook(type(exc), exc, exc.__traceback__)
        raise


if __name__ == "__main__":
    main()
