from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QPoint
from plantms_agent.config import AppConfig
from plantms_agent.ai_agent import ModelListResult, ConnectionCheckResult
from plantms_agent.ai_agent_ui import AiAgentPage
from plantms_agent.literature_scanner_app import LiteratureScannerWindow
from plantms_agent.literature_scanner import MiniLiteratureExtractor

SOURCE = Path(__file__).resolve().parents[2]


class SettingsSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='plantms-settings-sync-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = AppConfig(skill_dir=SOURCE/'skill', python_exe=Path(sys.executable),
            run_root=self.root/'runs', knowledge_base_dir=self.root/'kb',
            pubchem_cache_db=self.root/'kb/cache.sqlite', config_path=self.root/'config.json',
            ai_model='planner-original', literature_ai_model='extractor-original',
            ai_base_url='https://original.invalid/v1')
        # Any accidental live model request fails the test, not the network.
        guard = mock.patch('plantms_agent.ai_agent.PlantMSAiAgent._create_client',
            side_effect=AssertionError('network requests forbidden in settings tests'))
        guard.start()
        self.addCleanup(guard.stop)

    def page(self, callback=None):
        self.callback = callback or mock.Mock()
        with mock.patch.object(AiAgentPage, '_refresh_key_status'):
            page = AiAgentPage(self.config, lambda: None, self.callback, mock.Mock())
        self.addCleanup(page.executor.shutdown, wait=True)
        self.addCleanup(page.close)
        return page

    def scanner(self):
        scanner = LiteratureScannerWindow(self.config, embedded=True)
        self.addCleanup(scanner.executor.shutdown, wait=True)
        self.addCleanup(scanner.close)
        return scanner

    def test_save_one_model_all_tasks_endpoint_and_reopen(self):
        page = self.page()
        page.model_input.setText('planner-new')
        page.base_url_input.setText('https://new.invalid')
        page._save_model_settings()
        data = json.loads(self.config.config_path.read_text(encoding='utf-8'))
        self.assertEqual(data['ai_model'], 'planner-new')
        self.assertEqual(data['literature_ai_model'], 'planner-new')
        self.assertEqual(data['ai_base_url'], 'https://new.invalid/v1')
        self.assertEqual(page.agent.config, page.config)
        self.callback.assert_called_once_with(page.config)
        with mock.patch('plantms_agent.config.CONFIG_PATH', self.config.config_path), \
             mock.patch.dict(os.environ, {'PLANTMS_AI_MODEL': '', 'PLANTMS_LITERATURE_AI_MODEL': '',
                 'PLANTMS_AI_BASE_URL': '', 'OPENAI_BASE_URL': ''}):
            reopened = AppConfig.load()
        self.assertEqual(reopened.ai_model, 'planner-new')
        self.assertEqual(reopened.literature_ai_model, 'planner-new')
        self.assertEqual(reopened.ai_base_url, 'https://new.invalid/v1')
        self.assertNotIn('api_key', data)

    def test_model_change_also_updates_extraction_model(self):
        page = self.page()
        page.model_input.setText('planner-new')
        self.assertTrue(page._apply_model_settings(save=True))
        self.assertEqual(page.config.literature_ai_model, 'planner-new')

    def test_invalid_or_unwritable_config_keeps_previous_runtime(self):
        page = self.page()
        page.base_url_input.setText('not-an-endpoint')
        self.assertFalse(page._apply_model_settings(save=True))
        self.assertEqual(page.config, self.config)
        self.callback.assert_not_called()
        page.base_url_input.setText('https://new.invalid/v1')
        with mock.patch.object(AppConfig, 'save', side_effect=PermissionError('fixture')):
            self.assertFalse(page._apply_model_settings(save=True))
        self.assertEqual(page.config, self.config)
        self.assertEqual(page.agent.config, self.config)
        self.callback.assert_not_called()

    def test_active_ai_request_prevents_mixed_request_settings(self):
        page = self.page()
        page._future = Future()
        page.model_input.setText('planner-new')
        self.assertFalse(page._apply_model_settings(save=True))
        self.assertEqual(page.config, self.config)
        self.callback.assert_not_called()
        page._future.set_result(None)
        self.assertTrue(page._apply_model_settings(save=True))

    def test_model_catalog_does_not_silently_replace_custom_ids_or_save(self):
        page = self.page()
        page._finish_model_list(ModelListResult(models=('server-one', 'server-two'), base_url=self.config.ai_base_url))
        self.assertEqual(page.model_input.currentText(), 'planner-original')
        self.assertFalse(hasattr(page, 'literature_model_input'))
        self.assertFalse(self.config.config_path.exists())
        self.callback.assert_not_called()

    def test_selected_model_is_preserved_without_silent_alias_switch(self):
        page = self.page()
        page.model_input.setText('gpt-5.4-nano')
        self.assertTrue(page._apply_model_settings(save=True))
        self.assertEqual(page.config.literature_ai_model, 'gpt-5.4-nano')
        self.assertEqual(page.model_input.currentText(), page.config.literature_ai_model)

    def test_scanner_uses_updated_config_and_preserves_running_snapshot(self):
        scanner = self.scanner()
        updated = self.config.with_updates(ai_base_url='https://new.invalid/v1', ai_model='unified-new')
        settings_snapshot = scanner.config
        scanner.apply_config(updated)
        self.assertEqual(settings_snapshot.literature_ai_model, 'planner-original')
        self.assertEqual(scanner.config, updated)
        self.assertEqual(scanner.model, 'unified-new')
        self.assertIn('unified-new', scanner.ai_toggle.text())
        self.assertIn('https://new.invalid/v1', scanner.endpoint_label.text())
        # Capture submit arguments rather than launch the actual extraction.
        scanner.inputs = [self.root/'fixture.xml']
        scanner.ai_toggle.setChecked(False)
        submitted = Future()
        with mock.patch.object(scanner.executor, 'submit', return_value=submitted) as submit:
            scanner._start_scan()
        self.assertEqual(submit.call_args.args[1].model, 'unified-new')
        self.assertEqual(submit.call_args.args[2], updated)
        self.assertIn('尚未探测', scanner.model_status.text())

    def test_old_probe_cannot_verify_replacement_model(self):
        scanner = self.scanner()
        scanner._probe_settings = (scanner.model, scanner.config.ai_base_url)
        scanner.apply_config(self.config.with_updates(literature_ai_model='extractor-new'))
        scanner._on_probe_finished('synthetic-pass')
        self.assertIn('尚未探测', scanner.model_status.text())
        self.assertNotIn('模型可用', scanner.model_status.text())

    def test_desktop_table_runtime_and_settings_entry_sync_without_agent_replacement(self):
        from plantms_agent.desktop_fluent_app import PlantMSFluentApp
        with mock.patch.object(AppConfig, 'load', return_value=self.config), \
             mock.patch.object(AiAgentPage, '_refresh_key_status'):
            window = PlantMSFluentApp()
        window.timer.stop()
        self.addCleanup(window.close)
        for executor in (window.ai_agent_page.executor, window._cleanup_executor,
                         window._dad_probe_executor, window.literature_scanner_widget.executor):
            self.addCleanup(executor.shutdown, wait=True)
        previous_agent = window.agent
        page = window.ai_agent_page
        page.model_input.setText('planner-new')
        page.base_url_input.setText('https://new.invalid/v1')
        page._save_model_settings()
        self.assertIs(window.agent, previous_agent)
        self.assertIn('planner-new', window.ai_route_summary.text())
        self.assertIn('https://new.invalid/v1', window.ai_route_summary.text())
        self.assertEqual(window.ai_route_table.rowCount(), 3)
        self.assertEqual(window.ai_route_table.columnCount(), 3)
        self.assertFalse(hasattr(page, 'literature_model_input'))
        for row in range(3):
            self.assertNotIn('尚未接通', window.ai_route_table.item(row, 2).text())
        self.assertEqual(window.literature_scanner_widget.config, window.config)
        self.assertEqual(window.literature_scanner_widget.model, 'planner-new')
        self.assertEqual(window.agent.config, window.config)
        self.assertEqual(window.script_panel.config, window.config)
        window._navigate_to(window.system_tab_index)
        window._open_ai_model_settings()
        self.assertEqual(window.right_tabs.currentIndex(), window.ai_agent_tab_index)
        self.assertTrue(page.settings_toggle.isChecked())
        # General settings must not leave the AI page carrying stale storage paths.
        window.inputs['run_root'].setText(str(self.root/'new-runs'))
        window._apply_settings_from_inputs(save=True)
        page._save_model_settings()
        self.assertEqual(window.config.run_root, self.root/'new-runs')
        self.assertEqual(page.config.run_root, self.root/'new-runs')

    def test_constructor_and_legacy_updates_cannot_create_a_second_model(self):
        self.assertEqual(self.config.ai_model, self.config.literature_ai_model)
        config = self.config.with_updates(literature_ai_model='legacy-updated')
        self.assertEqual(config.ai_model, 'legacy-updated')
        self.assertEqual(config.literature_ai_model, config.ai_model)
        config = self.config.with_updates(ai_model='chosen-primary', literature_ai_model='discard-secondary')
        self.assertEqual(config.ai_model, 'chosen-primary')
        self.assertEqual(config.literature_ai_model, 'chosen-primary')

    def test_legacy_config_and_environment_cannot_override_primary_selection(self):
        self.config.config_path.write_text(json.dumps({'schema_version': 6, 'ai_model': 'chosen-primary',
            'literature_ai_model': 'obsolete-extractor'}), encoding='utf-8')
        raw = self.config.config_path.read_bytes()
        with mock.patch('plantms_agent.config.CONFIG_PATH', self.config.config_path), \
             mock.patch.dict(os.environ, {'PLANTMS_AI_MODEL': '', 'PLANTMS_LITERATURE_AI_MODEL': 'obsolete-env'}):
            loaded = AppConfig.load()
        self.assertEqual(loaded.ai_model, 'chosen-primary')
        self.assertEqual(loaded.literature_ai_model, 'chosen-primary')
        self.assertEqual(loaded.schema_version, 7)
        self.assertEqual(self.config.config_path.read_bytes(), raw)

    def test_primary_environment_override_is_shared_by_all_tasks(self):
        with mock.patch('plantms_agent.config.CONFIG_PATH', self.config.config_path), \
             mock.patch.dict(os.environ, {'PLANTMS_AI_MODEL': 'one-environment-model', 'PLANTMS_LITERATURE_AI_MODEL': 'ignored-secondary'}):
            loaded = AppConfig.load()
        self.assertEqual(loaded.ai_model, 'one-environment-model')
        self.assertEqual(loaded.literature_ai_model, loaded.ai_model)

    def test_old_extraction_only_config_migrates_without_losing_selected_model(self):
        self.config.config_path.write_text(json.dumps({'literature_ai_model': 'legacy-only'}), encoding='utf-8')
        with mock.patch('plantms_agent.config.CONFIG_PATH', self.config.config_path), \
             mock.patch.dict(os.environ, {'PLANTMS_AI_MODEL': '', 'PLANTMS_LITERATURE_AI_MODEL': ''}):
            loaded = AppConfig.load()
        self.assertEqual(loaded.ai_model, 'legacy-only')
        self.assertEqual(loaded.literature_ai_model, 'legacy-only')

    def test_extractor_default_uses_primary_model_not_legacy_default(self):
        extractor = MiniLiteratureExtractor(self.config, client=mock.Mock())
        self.assertEqual(extractor.model, self.config.ai_model)

    def test_all_capabilities_probe_uses_same_configuration_and_credentials(self):
        page = self.page()
        expected = ConnectionCheckResult(model=self.config.ai_model, status='synthetic-pass')
        with mock.patch.object(page.agent, 'check_connection', return_value=expected), \
             mock.patch('plantms_agent.ai_agent_ui.MiniLiteratureExtractor') as extractor:
            result = page._check_all_ai_capabilities()
        self.assertEqual(result, expected)
        extractor.assert_called_once_with(page.config, credential_store=page.credential_store)
        extractor.return_value.probe.assert_called_once_with()

    def test_extraction_probe_failure_does_not_claim_all_tasks_verified(self):
        page = self.page()
        expected = ConnectionCheckResult(model=self.config.ai_model, status='synthetic-pass')
        with mock.patch.object(page.agent, 'check_connection', return_value=expected), \
             mock.patch('plantms_agent.ai_agent_ui.MiniLiteratureExtractor') as extractor:
            extractor.return_value.probe.side_effect = RuntimeError('fixture-extraction-unavailable')
            with self.assertRaisesRegex(RuntimeError, 'extraction-unavailable'):
                page._check_all_ai_capabilities()
        self.assertEqual(page._credential_state, 'unverified')

    def test_empty_model_is_rejected_without_choosing_a_fallback(self):
        page = self.page()
        page.model_input.setText('   ')
        self.assertFalse(page._apply_model_settings(save=True))
        self.assertEqual(page.config, self.config)
        self.assertFalse(self.config.config_path.exists())
        self.callback.assert_not_called()

    def test_expanded_settings_are_scrollable_without_clipping_action_buttons(self):
        page = self.page()
        page.resize(850, 600)
        page.settings_toggle.setChecked(True)
        page.show()
        self.app.processEvents()
        self.assertGreater(page.content_scroll.verticalScrollBar().maximum(), 0)
        page.content_scroll.ensureWidgetVisible(page.execute_button)
        self.app.processEvents()
        position = page.execute_button.mapTo(page.content_scroll.viewport(), QPoint(0, 0))
        self.assertGreaterEqual(position.y(), 0)
        self.assertLessEqual(position.y() + page.execute_button.height(), page.content_scroll.viewport().height())


if __name__ == '__main__':
    unittest.main()
