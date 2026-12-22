from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QSplitter, QTabWidget, QToolButton  # noqa: E402

from plantms_agent.config import AppConfig  # noqa: E402
from plantms_agent import desktop_fluent_app  # noqa: E402
from plantms_agent.desktop_fluent_app import PlantMSFluentApp  # noqa: E402


class DesktopHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_start_validation_allows_blank_analysis_dir_for_auto_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "sample.wiff"
            scan = root / "sample.wiff.scan"
            raw.write_bytes(b"wiff")
            scan.write_bytes(b"scan")
            problems = PlantMSFluentApp._validate_start_payload(
                None,
                {
                    "plant": "jaboticaba",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "raw_file": str(raw),
                    "raw_scan_file": str(scan),
                    "analysis_dir": "",
                    "target_compound_classes": "all",
                    "discovery_scope": "ms_first",
                },
            )

            self.assertEqual(problems, [])

    def test_default_wavelength_is_280_and_custom_wavelength_can_be_added(self) -> None:
        with mock.patch.dict(os.environ, {"PLANTMS_DEFAULT_DAD_WAVELENGTHS": "280"}):
            selector = desktop_fluent_app.WavelengthSelector()
        try:
            self.assertEqual(selector.selected_wavelengths(), ["280"])
            selector.custom_wavelength.setText("365")
            selector._add_custom_wavelength()
            self.assertIn("365", selector.selected_wavelengths())
        finally:
            selector.close()

    def test_result_name_hides_target_prior_when_independent_branch_is_missing(self) -> None:
        self.assertEqual(
            desktop_fluent_app._display_independent_identity(
                {
                    "assigned_conservative_name": "Rutin",
                    "human_like_conservative_name": "Rutin",
                    "target_review_name": "Rutin",
                    "identity_decision_source": "target_review_only",
                    "identity_name_independent_of_target_prior": "no",
                }
            ),
            "",
        )
        self.assertEqual(
            desktop_fluent_app._display_independent_identity(
                {
                    "assigned_conservative_name": "quercetin glycoside family / isomer",
                    "identity_decision_source": "independent_fragment_structure_rules",
                    "identity_name_independent_of_target_prior": "yes",
                }
            ),
            "quercetin glycoside family / isomer",
        )

    def test_result_filters_keep_paper_and_algorithm_candidates_separate(self) -> None:
        strong = {
            "substance_literature_match_status": "strong_literature_ms_match",
            "substance_literature_tentative_name": "Rutin",
            "substance_literature_doi": "10.1000/rutin",
            "assigned_conservative_name": "quercetin glycoside family",
        }
        partial = {
            "substance_literature_match_status": "partial_literature_ms_match",
            "substance_literature_candidate": "Rutin",
        }
        algorithm = {
            "assigned_conservative_name": "quercetin glycoside family",
            "identity_decision_source": "independent_fragment_structure_rules",
            "identity_name_independent_of_target_prior": "yes",
        }
        screening = {
            "substance_literature_match_status": "custom_threshold_literature_screening_only",
            "substance_literature_candidate": "Rutin",
            "assigned_conservative_name": "quercetin glycoside family",
            "identity_decision_source": "independent_fragment_structure_rules",
            "identity_name_independent_of_target_prior": "yes",
        }
        self.assertTrue(
            desktop_fluent_app._result_filter_accepts(
                strong, "论文 MS1+MS2 强匹配"
            )
        )
        self.assertFalse(
            desktop_fluent_app._result_filter_accepts(
                partial, "论文 MS1+MS2 强匹配"
            )
        )
        self.assertTrue(
            desktop_fluent_app._result_filter_accepts(
                partial, "论文 MS2 部分匹配"
            )
        )
        self.assertTrue(
            desktop_fluent_app._result_filter_accepts(algorithm, "算法候选")
        )
        self.assertTrue(
            desktop_fluent_app._result_filter_accepts(
                screening, "论文自定义阈值粗筛"
            )
        )
        self.assertFalse(
            desktop_fluent_app._result_filter_accepts(
                screening, "论文 MS1+MS2 强匹配"
            )
        )
        self.assertEqual(desktop_fluent_app._result_candidate_name(strong), "Rutin")
        self.assertEqual(
            desktop_fluent_app._result_candidate_name(screening),
            "quercetin glycoside family | 论文粗筛：Rutin",
        )
        self.assertEqual(
            desktop_fluent_app._literature_doi_url(strong),
            "https://doi.org/10.1000/rutin",
        )

    def test_startup_stays_empty_until_history_is_opened(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            run_dir = runs / "run-history"
            run_dir.mkdir(parents=True)
            record = {
                "run_id": "run-history",
                "status": "complete",
                "created_at": 100.0,
                "updated_at": 200.0,
                "message": "complete",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "raw_file": str(root / "sample.wiff"),
                    "raw_scan_file": str(root / "sample.wiff.scan"),
                    "analysis_dir": str(root / "analysis"),
                    "run_mode": "final_pipeline",
                    "discovery_scope": "ms_first",
                },
                "commands": [],
                "artifacts": {},
                "blockers": [],
                "events": [],
            }
            (run_dir / "plantms_agent_run.json").write_text(json.dumps(record), encoding="utf-8")
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=runs,
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                self.assertIsNone(window.selected_run_id)
                self.assertIsNotNone(window.history_table)
                assert window.history_table is not None
                self.assertEqual(window.history_table.rowCount(), 1)
                window.history_table.selectRow(0)
                window._open_selected_history()
                self.assertEqual(window.selected_run_id, "run-history")
                self.assertEqual(window.right_tabs.currentIndex(), window.overview_tab_index)
            finally:
                window.timer.stop()
                window.close()

    def test_startup_does_not_run_environment_scan_on_ui_thread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with (
                mock.patch.object(AppConfig, "load", return_value=config),
                mock.patch.object(desktop_fluent_app, "build_environment_report") as environment_scan,
            ):
                window = PlantMSFluentApp()
            try:
                environment_scan.assert_not_called()
            finally:
                window.timer.stop()
                window.close()

    def test_literature_workspace_shows_real_tri_route_batch_and_review_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_root = Path(__file__).resolve().parents[2]
            knowledge = root / "knowledge_base"
            tri_route = knowledge / "private_literature_ms_library" / "tri_route"
            history = tri_route / "history"
            run_dir = tri_route / "runs" / "tri-test"
            history.mkdir(parents=True)
            run_dir.mkdir(parents=True)
            output = run_dir / "ms_evidence.csv"
            output.write_text("status\n", encoding="utf-8")
            manifest = {
                "import_run_id": "tri-test", "created_at_utc": "2026-08-03T08:00:00+00:00",
                "status": "complete_tri_route_evidence_import", "model": "gpt-5.4-mini", "source_files": 2,
                "validated_counts": {
                    "ms": 4, "activity": 5, "pure_compound_activity": 2,
                    "mixture_activity": 3, "content": 6, "paired_mixtures": 2,
                },
                "rejected_count": 1, "evidence_import_status": "complete",
                "outputs": {"ms": str(output)},
            }
            (history / "tri-test.json").write_text(json.dumps(manifest), encoding="utf-8")
            config = AppConfig(
                skill_dir=project_root / "skill", tools_dir=root / "tools", run_root=root / "runs",
                knowledge_base_dir=knowledge, pubchem_cache_db=knowledge / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                self.assertIsNotNone(window.tri_route_batch_table)
                self.assertIsNotNone(window.tri_route_history_table)
                self.assertIsNotNone(window.literature_review_queue_table)
                assert window.tri_route_batch_table is not None
                assert window.tri_route_history_table is not None
                self.assertEqual(window.tri_route_batch_table.rowCount(), 1)
                self.assertEqual(window.tri_route_batch_table.item(0, 3).text(), "4")
                self.assertEqual(window.tri_route_batch_table.item(0, 4).text(), "2")
                self.assertEqual(window.tri_route_batch_table.item(0, 7).text(), "2")
                self.assertEqual(window.tri_route_history_table.rowCount(), 1)
            finally:
                window.timer.stop()
                window.close()

    def test_completed_run_uses_artifact_pipeline_dir_and_results_tab_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            run_dir = runs / "versioned-run"
            analysis = run_dir / "analysis"
            pipeline = analysis / "27_final_pipeline_custom"
            pipeline.mkdir(parents=True)
            manifest = pipeline / "final_pipeline_manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            record = {
                "run_id": "versioned-run",
                "status": "complete",
                "created_at": 100.0,
                "updated_at": 200.0,
                "message": "complete",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "polarity": "NEG",
                    "analysis_dir": str(analysis),
                },
                "artifacts": {"final_pipeline_manifest": str(manifest)},
                "blockers": [],
                "events": [],
                "commands": [],
            }
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "plantms_agent_run.json").write_text(json.dumps(record), encoding="utf-8")
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=runs,
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                run = window.agent.load_run("versioned-run")
                self.assertEqual(window._final_pipeline_dir_for_run(run), pipeline)
                self.assertEqual(window.final_results_tab_index, 4)
            finally:
                window.timer.stop()
                window.close()

    def test_poll_skips_expensive_render_when_run_state_is_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            run = SimpleNamespace(
                run_id="stable-run",
                status="running",
                updated_at=100.0,
                artifacts={},
            )
            try:
                window.selected_run_id = "stable-run"
                window._last_render_signature = window._run_render_signature(run)
                with (
                    mock.patch.object(window.agent, "load_run", return_value=run),
                    mock.patch.object(window, "_render_run") as render_run,
                ):
                    window._poll()
                render_run.assert_not_called()
            finally:
                window.timer.stop()
                window.close()

    def test_new_analysis_enables_all_evidence_checkpoints_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                # Checkpoints belong to the explicitly selected advanced route,
                # not the default local-only two-fragment screen.
                window.inputs["analysis_profile"].setCurrentText("完整证据分析（高级）")
                self.assertTrue(window.review_checkpoint_checkboxes["feature_detection"].isChecked())
                self.assertTrue(window.review_checkpoint_checkboxes["feature_ms2_linkage"].isChecked())
                self.assertTrue(window.review_checkpoint_checkboxes["identity_evidence"].isChecked())
                self.assertEqual(
                    window._payload()["review_checkpoints"],
                    "feature_detection,feature_ms2_linkage,identity_evidence",
                )
                initial_payload = window._payload()
                self.assertEqual(initial_payload["literature_ms1_match_mode"], "ppm")
                self.assertEqual(initial_payload["literature_ms1_match_value"], "10")
                self.assertEqual(initial_payload["literature_ms2_match_mode"], "da")
                self.assertEqual(initial_payload["literature_ms2_match_value"], "0.06")
                window.inputs["literature_ms1_match_mode"].setCurrentText("前三位有效数字（粗筛）")
                window.inputs["literature_ms2_match_mode"].setCurrentText("前三位有效数字（粗筛）")
                custom_payload = window._payload()
                self.assertEqual(custom_payload["literature_ms1_match_mode"], "leading_three")
                self.assertEqual(custom_payload["literature_ms1_match_value"], "3")
                self.assertEqual(custom_payload["literature_ms2_match_mode"], "leading_three")
                self.assertEqual(custom_payload["literature_ms2_match_value"], "3")
                self.assertIsNotNone(window.checkpoint_card)
                assert window.checkpoint_card is not None
                self.assertFalse(window.checkpoint_card.isVisible())
            finally:
                window.timer.stop()
                window.close()

    def test_downstream_checkpoint_view_switches_controls_by_stage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                skill_dir=Path(__file__).resolve().parents[2] / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            image = root / "overview.png"
            pixmap = QPixmap(80, 40)
            pixmap.fill()
            self.assertTrue(pixmap.save(str(image)))
            linkage_summary = root / "linkage.json"
            linkage_summary.write_text(
                json.dumps({"feature_rows": 10, "strict_link_rows": 3, "review_link_rows": 2, "link_status_counts": {"no_ms2_link": 5}}),
                encoding="utf-8",
            )
            identity_summary = root / "identity.json"
            identity_summary.write_text(
                json.dumps({"candidate_rows": 8, "confirmed_level1_rows": 0, "identity_evidence_confidence_counts": {"medium_review_annotation": 2}}),
                encoding="utf-8",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                request = SimpleNamespace(
                    feature_ms2_linkage_ppm_tolerance="10",
                    feature_ms2_linkage_rt_tolerance_min="0.20",
                )
                linkage = SimpleNamespace(
                    status="paused_review",
                    request=request,
                    artifacts={
                        "active_review_checkpoint": "feature_ms2_linkage",
                        "feature_ms2_linkage_checkpoint_overview": str(image),
                        "feature_ms2_linkage_checkpoint_summary": str(linkage_summary),
                    },
                )
                window._render_feature_detection_checkpoint(linkage)
                self.assertEqual(window.checkpoint_title_label.text(), "MS1-MS2 关联阶段检查")
                self.assertFalse(window.checkpoint_rt_input.isHidden())
                self.assertFalse(window.checkpoint_rerun_button.isHidden())

                identity = SimpleNamespace(
                    status="paused_review",
                    request=request,
                    artifacts={
                        "active_review_checkpoint": "identity_evidence",
                        "identity_evidence_checkpoint_overview": str(image),
                        "identity_evidence_checkpoint_summary": str(identity_summary),
                    },
                )
                window._render_feature_detection_checkpoint(identity)
                self.assertEqual(window.checkpoint_title_label.text(), "最终命名前证据检查")
                self.assertFalse(window.checkpoint_rt_input.isVisible())
                self.assertFalse(window.checkpoint_rerun_button.isVisible())
            finally:
                window.timer.stop()
                window.close()

    def test_invalid_run_has_explicit_history_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            run_dir = runs / "invalid-run"
            run_dir.mkdir(parents=True)
            record = {
                "run_id": "invalid-run",
                "status": "invalid",
                "created_at": 100.0,
                "updated_at": 200.0,
                "message": "contaminated inputs",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "raw_file": str(root / "sample.wiff"),
                    "raw_scan_file": str(root / "sample.wiff.scan"),
                    "analysis_dir": str(root / "analysis"),
                    "run_mode": "final_pipeline",
                    "discovery_scope": "ms_first",
                },
                "commands": [],
                "artifacts": {},
                "blockers": ["invalid_contaminated_cross_run_inputs"],
                "events": [],
            }
            (run_dir / "plantms_agent_run.json").write_text(json.dumps(record), encoding="utf-8")
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=runs,
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                assert window.history_table is not None
                self.assertEqual(window.history_table.item(0, 4).text(), "结果无效")
                window.history_table.selectRow(0)
                window._open_selected_history()
                self.assertEqual(window.pulse.status.text(), "结果无效")
                self.assertEqual(window.progress.value(), 0)
                assert window.stage_table is not None
                self.assertTrue(
                    all(window.stage_table.item(row, 1).text() == "不适用" for row in range(window.stage_table.rowCount()))
                )
                assert window.final_output_box is not None
                self.assertIn("旧结果预览已隐藏", window.final_output_box.text())
            finally:
                window.timer.stop()
                window.close()

    def test_transient_partial_json_does_not_drop_live_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                window.selected_run_id = "live-run"
                with mock.patch.object(
                    window.agent,
                    "load_run",
                    side_effect=json.JSONDecodeError("partial", "{", 1),
                ):
                    window._poll()
                self.assertEqual(window.selected_run_id, "live-run")
            finally:
                window.timer.stop()
                window.close()

    def test_completed_run_forces_all_execution_stages_to_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                from plantms_agent.domain.run_record import RunRecord
                from plantms_agent.domain.sample_request import SampleRequest
                complete = RunRecord('completed-stage-test', SampleRequest.from_dict({"analysis_profile": "full_evidence", "run_mode": "final_pipeline"}), status='complete')
                window._render_levels({}, complete)
                assert window.stage_table is not None
                self.assertTrue(
                    all(
                        window.stage_table.item(row, 1).text() == "完成"
                        for row in range(window.stage_table.rowCount())
                    )
                )
                self.assertEqual(window.progress.value(), 100)
            finally:
                window.timer.stop()
                window.close()

    def test_result_page_defaults_to_strong_literature_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            run_dir = runs / "ranked-run"
            analysis = run_dir / "analysis"
            reporting = analysis / "final_pipeline_v1" / "08_final_reporting_tables"
            priority = analysis / "final_pipeline_v1" / "08b_review_priority_queue"
            acquisition = analysis / "final_pipeline_v1" / "01a1_ms2_acquisition_gap"
            reporting.mkdir(parents=True)
            priority.mkdir(parents=True)
            acquisition.mkdir(parents=True)
            (analysis / "final_pipeline_v1" / "final_count_ladder.csv").write_text(
                "metric,count\n"
                "input_chromatographic_feature_rows,10\n"
                "features_with_linked_ms2,3\n"
                "strict_ms1_ms2_same_peak_pass,2\n"
                "assigned_name_level:tentative_target_backed_family_or_isomer,2\n",
                encoding="utf-8",
            )
            (reporting / "final_reporting_tables_summary.json").write_text(
                json.dumps({"manuscript_main_tentative": 0, "supplementary_review": 3, "do_not_report": 0}),
                encoding="utf-8",
            )
            (priority / "review_priority_summary.json").write_text(
                json.dumps(
                    {
                        "input_rows": 3,
                        "manual_review_priority_counts": {"P1": 1, "P2": 1, "P3": 1},
                        "identity_confidence_band_counts": {"high": 1, "medium": 1, "low": 1, "insufficient": 0},
                    }
                ),
                encoding="utf-8",
            )
            (acquisition / "ms2_acquisition_gap_summary.json").write_text(
                json.dumps({"input_chromatographic_features": 10, "acquisition_gap_features": 2}),
                encoding="utf-8",
            )
            (priority / "review_priority_queue.csv").write_text(
                "manual_review_priority,identity_confidence_band,identity_confidence_score,rt_min,precursor_mz,"
                "human_like_conservative_name,peak_peak_evidence_status,same_peak_status,top3_ms2_fragments,"
                "peak_ms2_rt_min,manual_review_reason,"
                "manual_review_recommended_action,feature_id,substance_literature_doi,substance_literature_title,"
                "substance_literature_candidate,substance_literature_reference_precursor_mz,"
                "substance_literature_precursor_ppm_error,substance_literature_matched_fragments,"
                "substance_literature_reference_fragments,substance_literature_match_status,"
                "substance_literature_name_relation,substance_literature_source_location,"
                "substance_literature_distribution_scope\n"
                "P1,high,80,1.2,301.1,candidate A,peak_evidence_pass,strict_ms1_ms2_same_peak_pass,"
                "151.0035;178.9982;121.0284,1.19,high evidence,review first,F001,10.1000/ms-paper,"
                "Traceable LC-MS evidence,Quercetin,301.0349,0.4,151.0035~151.0000,"
                "151.0000;178.9982,strong_literature_ms_match,agreement,T2:row_7,user_private_local_only\n"
                "P2,medium,50,2.2,401.1,candidate B,peak_evidence_pass,strict_ms1_ms2_same_peak_pass,"
                "201.02;179.03;135.04,2.21,medium evidence,review second\n"
                "P3,low,20,3.2,501.1,candidate C,review,strict_ms1_ms2_same_peak_pass,"
                ",,low evidence,no routine review\n",
                encoding="utf-8",
            )
            record = {
                "run_id": "ranked-run",
                "status": "complete",
                "created_at": 100.0,
                "updated_at": 200.0,
                "message": "complete",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "raw_file": str(root / "sample.wiff"),
                    "raw_scan_file": str(root / "sample.wiff.scan"),
                    "analysis_dir": str(analysis),
                    "run_mode": "final_pipeline",
                    "discovery_scope": "ms_first",
                },
                "commands": [],
                "artifacts": {},
                "blockers": [],
                "events": [],
            }
            run_dir.mkdir(parents=True, exist_ok=True)
            (run_dir / "plantms_agent_run.json").write_text(json.dumps(record), encoding="utf-8")
            project_root = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project_root / "skill",
                tools_dir=root / "tools",
                run_root=runs,
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                assert window.history_table is not None
                window.history_table.selectRow(0)
                window._open_selected_history()
                self.assertIn("ranked-run", window.result_run_label.text())
                self.assertIn("10", window.result_metric_labels["features"].text())
                self.assertIn("1", window.result_metric_labels["literature"].text())
                self.assertEqual(window.final_preview_table.rowCount(), 1)
                self.assertEqual(window.final_preview_table.columnCount(), 6)
                self.assertIn(
                    "论文 MS1+MS2 强匹配",
                    [
                        window.result_filter_combo.itemText(i)
                        for i in range(window.result_filter_combo.count())
                    ],
                )
                self.assertEqual(window.final_preview_table.item(0, 0).text(), "Quercetin")
                self.assertEqual(window.final_preview_table.item(0, 1).text(), "1.200")
                self.assertEqual(window.final_preview_table.item(0, 2).text(), "301.10000")
                self.assertIn("151.0035~151.0000", window.final_preview_table.item(0, 3).text())
                self.assertEqual(window.final_preview_table.item(0, 5).text(), "10.1000/ms-paper")
                self.assertIn("Traceable LC-MS evidence", window.result_evidence_detail.text())
                self.assertIn("DOI：10.1000/ms-paper", window.result_evidence_detail.text())
                self.assertIn("文献MS1 301.0349", window.result_evidence_detail.text())
                self.assertIn("本机私有文献证据", window.result_evidence_detail.text())
                self.assertTrue(window.result_evidence_doi_button.isEnabled())
                with mock.patch.object(window, "_open_result_url") as open_url:
                    window._handle_result_table_click(0, 5)
                open_url.assert_called_once_with("https://doi.org/10.1000/ms-paper")
            finally:
                window.timer.stop()
                window.close()

    def test_literature_ms_batch_scan_stays_inside_main_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                skill_dir=Path(__file__).resolve().parents[2] / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
                try:
                    assert window.literature_scanner_widget is not None
                    with mock.patch.object(
                        window.literature_scanner_widget,
                        "choose_files",
                    ) as choose_files:
                        window._scan_literature_ms_tables()
                    choose_files.assert_called_once_with()
                    self.assertIs(window.literature_scan_button, window.literature_scanner_widget.start_button)
                finally:
                    window.timer.stop()
                    window.close()

    def test_literature_library_is_a_top_level_page_with_primary_scan_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                skill_dir=Path(__file__).resolve().parents[2] / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                self.assertEqual(window.right_tabs.tabText(window.literature_tab_index), "文献提取")
                self.assertIsNotNone(window.literature_scanner_widget)
                self.assertEqual(window.literature_scan_button.text(), "开始扫描")
                assert window.literature_scanner_widget is not None
                self.assertEqual(window.literature_scanner_widget.model, config.ai_model)
                self.assertTrue(window.literature_scanner_widget.embedded)
                self.assertEqual(window.literature_scanner_widget.history_button.text(), "导入历史")
                self.assertEqual(window.literature_scanner_widget.rejections_button.text(), "拒绝记录")
                window._open_literature_tab()
                self.assertEqual(window.right_tabs.currentIndex(), window.literature_tab_index)
            finally:
                window.timer.stop()
                window.close()

    def test_primary_navigation_is_grouped_by_user_task_and_results_are_master_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                skill_dir=Path(__file__).resolve().parents[2] / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                pubchem_cache_db=root / "knowledge_base" / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            with mock.patch.object(AppConfig, "load", return_value=config):
                window = PlantMSFluentApp()
            try:
                self.assertTrue(window.right_tabs.tabBar().isHidden())
                self.assertEqual(
                    set(window.nav_buttons),
                    {
                        window.overview_tab_index,
                        window.new_analysis_tab_index,
                        window.history_tab_index,
                        window.final_results_tab_index,
                        window.literature_tab_index,
                        window.evidence_library_tab_index,
                        window.activity_prediction_tab_index,
                        window.system_tab_index,
                    },
                )
                self.assertNotIn(window.ai_agent_tab_index, window.nav_buttons)
                self.assertEqual(window.right_tabs.tabText(window.history_tab_index), "项目")
                self.assertEqual(window.right_tabs.tabText(window.evidence_library_tab_index), "证据库")
                self.assertEqual(window.right_tabs.tabText(window.activity_prediction_tab_index), "活性预测")
                self.assertEqual(window.nav_buttons[window.history_tab_index].text(), "项目总览")
                self.assertEqual(window.nav_buttons[window.new_analysis_tab_index].text(), "新建分析")
                self.assertEqual(window.nav_buttons[window.overview_tab_index].text(), "运行监控")
                self.assertEqual(window.nav_buttons[window.final_results_tab_index].text(), "结果复核")
                self.assertEqual(window.nav_buttons[window.literature_tab_index].text(), "文献导入")
                self.assertEqual(window.nav_buttons[window.activity_prediction_tab_index].text(), "模型与预测")
                self.assertEqual(window.nav_buttons[window.system_tab_index].text(), "设置与诊断")
                self.assertTrue(all(not button.text()[:1].isdigit() for button in window.nav_buttons.values()))
                window.right_tabs.setCurrentIndex(window.final_results_tab_index)
                self.assertTrue(window.nav_buttons[window.final_results_tab_index].isChecked())
                self.assertEqual(window.workflow_position_label.text(), "分析  /  结果复核")
                self.assertTrue(window.right_tabs.widget(window.final_results_tab_index).findChildren(QSplitter))
                self.assertIsNotNone(window.result_plot_tabs)
                self.assertEqual(window.result_plot_tabs.count(), 3)
                self.assertEqual(
                    [window.result_plot_tabs.tabText(index) for index in range(3)],
                    ["1  EIC 与边界", "2  MS1 误差", "3  MS2 镜像"],
                )
                self.assertIsNotNone(window.history_search_input)
                self.assertIsNotNone(window.history_status_filter)
                self.assertIsNotNone(window.result_search_input)
                self.assertEqual(set(window.history_metric_labels), {"total", "active", "complete", "blocked"})
                self.assertEqual(window.analysis_wizard_tabs.count(), 3)
                self.assertEqual(
                    window.right_tabs.widget(window.literature_tab_index).findChild(QTabWidget).count(),
                    6,
                )
                self.assertEqual(
                    window.right_tabs.widget(window.evidence_library_tab_index).findChild(QTabWidget).count(),
                    8,
                )
                self.assertEqual(
                    window.right_tabs.widget(window.activity_prediction_tab_index).findChild(QTabWidget).count(),
                    7,
                )
                self.assertEqual(
                    window.right_tabs.widget(window.system_tab_index).findChild(QTabWidget).count(),
                    5,
                )
                self.assertTrue(all(isinstance(button, QToolButton) for button in window.nav_buttons.values()))
                for button in window.nav_buttons.values():
                    required = button.fontMetrics().horizontalAdvance(button.text()) + button.iconSize().width() + 38
                    self.assertGreaterEqual(button.width(), required)
            finally:
                window.timer.stop()
                window.close()


if __name__ == "__main__":
    unittest.main()



