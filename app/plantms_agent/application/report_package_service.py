from __future__ import annotations

import json
import hashlib
import shutil
import os
import uuid
from pathlib import Path

from ..domain.run_record import RunRecord
from ..knowledge_base import LiteratureKnowledgeBase
from .retained_storage import compress_report_tables


class ReportPackageService:
    """Collect landed reporting artifacts and create the user-facing final package."""

    def collect(self, record: RunRecord) -> None:
        analysis_dir = Path(record.request.analysis_dir)
        if record.request.analysis_profile == "group_ms_match":
            self.collect_group_screening(record, analysis_dir)
            return
        candidates = {
            "analysis_route": analysis_dir / "analysis_route.json",
            "final_pipeline_manifest": analysis_dir / "final_pipeline_v1" / "final_pipeline_manifest.json",
            "final_count_ladder": analysis_dir / "final_pipeline_v1" / "final_count_ladder.csv",
            "final_master_evidence_table": analysis_dir / "final_pipeline_v1" / "final_master_evidence_table.csv",
            "supplementary_review": analysis_dir / "final_pipeline_v1" / "08_final_reporting_tables" / "supplementary_review.csv",
            "review_priority_queue": analysis_dir / "final_pipeline_v1" / "08b_review_priority_queue" / "review_priority_queue.csv",
            "review_priority_p1": analysis_dir / "final_pipeline_v1" / "08b_review_priority_queue" / "review_priority_p1.csv",
            "review_priority_summary": analysis_dir / "final_pipeline_v1" / "08b_review_priority_queue" / "review_priority_summary.json",
            "ms2_acquisition_gap_list": analysis_dir / "final_pipeline_v1" / "01a1_ms2_acquisition_gap" / "ms2_acquisition_gap_list.csv",
            "ms2_targeted_acquisition_top": analysis_dir / "final_pipeline_v1" / "01a1_ms2_acquisition_gap" / "ms2_targeted_acquisition_top.csv",
            "ms2_acquisition_gap_summary": analysis_dir / "final_pipeline_v1" / "01a1_ms2_acquisition_gap" / "ms2_acquisition_gap_summary.json",
            "literature_ms_evidence_union_manifest": analysis_dir / "final_pipeline_v1" / "04a1a_literature_ms_evidence_union" / "literature_ms_evidence_union_manifest.json",
            "feature_literature_ms_match_summary": analysis_dir / "final_pipeline_v1" / "04a1b_feature_literature_ms_match" / "feature_literature_ms_match_summary.json",
            "final_table_image": analysis_dir / "final_pipeline_v1" / "09_final_table_image" / "final_reporting_table.png",
            "final_table_image_source": analysis_dir / "final_pipeline_v1" / "09_final_table_image" / "final_reporting_table_image_source.csv",
        }
        for key, path in candidates.items():
            if path.exists():
                record.artifacts[key] = str(path)
        self._build_final_package(record, analysis_dir)

    def collect_group_screening(self, record: RunRecord, analysis_dir: Path) -> None:
        pipeline = analysis_dir / "group_ms_pipeline_v1"
        manifest_path = pipeline / "final_pipeline_manifest.json"
        if not manifest_path.is_file():
            return
        record.artifacts["final_pipeline_manifest"] = str(manifest_path)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if getattr(record,'app_version',''):
            manifest['execution_provenance']=dict(app_version=record.app_version,engine_fingerprint=record.engine_fingerprint)
            temporary=manifest_path.with_name(manifest_path.name+'.provenance.tmp')
            temporary.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
            temporary.replace(manifest_path)
        verified = (
            isinstance(manifest, dict)
            and manifest.get("status") == "complete_group_ms_screening"
            and manifest.get("group_screening_complete") is True
            and manifest.get("final_reporting_allowed") is False
            and manifest.get("exact_identity_confirmed") is False
            and manifest.get("landing_blockers") == []
            and manifest.get("postflight_blockers") == []
            and record.status in {"running", "complete"}
            and not record.blockers
        )
        if not verified:
            return
        final_dir = analysis_dir / "final_outputs"
        final_dir.mkdir(parents=True, exist_ok=True)
        files = []
        for key, relative in (("group_ms_matches", "group_ms_matches.csv"), ("final_master_evidence_table", "final_master_evidence_table.csv"), ("review_priority_queue", "08b_review_priority_queue/review_priority_queue.csv"), ("unmatched_or_unusable_features", "unmatched_or_unusable_features.csv"), ("final_pipeline_manifest", "final_pipeline_manifest.json")):
            source = pipeline / relative
            if not source.is_file() or source.stat().st_size == 0:
                raise ValueError("group_screening_output_missing:" + relative)
            record.artifacts[key] = str(source)
            target = final_dir / source.name
            if not (target.exists() and os.path.samefile(source,target)):
                temporary=target.with_name(target.name+'.'+uuid.uuid4().hex+'.tmp')
                try:
                    try:os.link(source,temporary)
                    except OSError:shutil.copy2(source,temporary)
                    temporary.replace(target)
                finally:temporary.unlink(missing_ok=True)
            package_key = {"group_ms_matches": "group_ms_matches_csv", "final_master_evidence_table": "master_evidence_csv", "review_priority_queue": "review_priority_queue_csv", "unmatched_or_unusable_features": "unmatched_or_unusable_features_csv", "final_pipeline_manifest": "pipeline_manifest_json"}[key]
            record.artifacts["final_output_" + package_key] = str(target)
            files.append({"key": package_key, "file": str(target.resolve()), "source": str(source.resolve()), "bytes": target.stat().st_size, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
        index = final_dir / "final_output_index.json"
        for name in ('all_detected_features.csv','quality_passed_candidates.csv',
                     'retraceable_candidates.csv','candidates_requiring_review.csv'):
            source=pipeline/name
            if source.is_file():
                target=final_dir/name
                if target.exists():target.unlink()
                try:os.link(source,target)
                except OSError:shutil.copy2(source,target)
                record.artifacts[name.removesuffix('.csv')]=str(target)
                files.append(dict(key=name,file=str(target.resolve()),source=str(source.resolve()),
                    bytes=target.stat().st_size,sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
        if manifest.get('optical_review',{}).get('status')=='reviewed':
            for source,name in ((Path(manifest['optical_review']['source']),'optical_channels.csv'),
                                (pipeline/'optical_channels/dad_auto_export_manifest.json','optical_channel_manifest.json')):
                if source.is_file():
                    target=final_dir/name
                    if source.resolve()!=target.resolve():
                        if target.exists():target.unlink()
                        try:os.link(source,target)
                        except OSError:shutil.copy2(source,target)
                    record.artifacts[name.removesuffix('.csv').removesuffix('.json')]=str(target)
                    files.append(dict(key=name,file=str(target.resolve()),source=str(source.resolve()),
                        bytes=target.stat().st_size,sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
        if manifest.get('data_scope'):
            for name in ('conversion_manifest.json', 'excluded_scans.csv', 'exclusion_plan.json', 'features_excluded_at_data_gaps.csv'):
                source = pipeline / name
                if source.is_file():
                    target = final_dir / name
                    shutil.copy2(source, target)
                    files.append(dict(key=name, file=str(target.resolve()), source=str(source.resolve()),
                                      bytes=target.stat().st_size, sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
        index.write_text(json.dumps({"status": "complete_final_output_package", "analysis_profile": "group_ms_match", "screening_only": True, "data_scope": manifest.get('data_scope'), "files": files}, ensure_ascii=False, indent=2), encoding="utf-8")
        compression=pipeline/'retained_storage_compression.json'
        compression.write_text(json.dumps(compress_report_tables(pipeline),ensure_ascii=False,indent=2),encoding='utf-8')
        record.artifacts['retained_storage_compression']=str(compression)
        record.artifacts.update({"final_output_dir": str(final_dir), "final_output_index": str(index)})

    def build_demo(self, record: RunRecord, run_dir: Path, knowledge_base_dir: Path) -> None:
        """Write a clearly non-scientific UI/state-machine demonstration package."""
        demo_steps = [
            ("intake_agent", "complete", "Sample metadata accepted for demonstration"),
            ("conversion", "complete", "Demonstration conversion stage completed"),
            ("feature", "blocked", "Real chromatographic feature evidence was not supplied"),
            ("ms2", "blocked", "Real same-feature MS1-MS2 evidence was not supplied"),
            ("peak", "blocked", "Real peak boundaries and apex evidence were not supplied"),
            ("identity", "blocked", "Real library or SIRIUS identity evidence was not supplied"),
            ("gate", "complete", "Scientific reporting remains blocked in demo mode"),
            ("report", "complete", "Demonstration report generated"),
        ]
        for step, status, message in demo_steps:
            record.events.append(
                {
                    "time": record.updated_at,
                    "step": step,
                    "status": status,
                    "message": message,
                    "demo": True,
                }
            )
        report_path = run_dir / "demo_evaluation_report.md"
        report_path.write_text(
            "# PlantMS-Agent Demo Evaluation\n\n"
            "This is a UI and state-machine demo. It is not a scientific LC-MS/MS result.\n\n"
            "## Findings\n\n"
            "- The software shell can collect metadata and show step-level execution.\n"
            "- Accuracy requires real feature tables, same-feature MS1-MS2 links, peak evidence, and current-run identity evidence.\n"
            "- Literature ingestion creates back-search targets only; it does not prove sample identity.\n"
            "- Without standards and required controls, results remain tentative, unresolved, or not reportable.\n",
            encoding="utf-8",
        )
        record.artifacts["demo_evaluation_report"] = str(report_path)
        kb = LiteratureKnowledgeBase(knowledge_base_dir)
        record.artifacts.update(
            {
                "knowledge_base_targets": str(kb.target_csv),
                "knowledge_base_sources": str(kb.source_json),
                "knowledge_base_useful_evidence": str(kb.evidence_csv),
                "knowledge_base_rejected_segments": str(kb.rejected_csv),
            }
        )

    @staticmethod
    def copy_artifacts(record: RunRecord, target_dir: Path) -> dict[str, str]:
        target_dir.mkdir(parents=True, exist_ok=True)
        copied: dict[str, str] = {}
        for key, value in record.artifacts.items():
            path = Path(value)
            if path.exists() and path.is_file():
                destination = target_dir / path.name
                shutil.copy2(path, destination)
                copied[key] = str(destination)
        return copied

    def _build_final_package(self, record: RunRecord, analysis_dir: Path) -> None:
        pipeline = analysis_dir / "final_pipeline_v1"
        final_dir = analysis_dir / "final_outputs"
        items = [
            ("paper_table_png", "Table1_detection_tentative_identification.png", pipeline / "09_final_table_image" / "final_reporting_table.png"),
            ("paper_table_csv", "Table1_detection_tentative_identification.csv", pipeline / "09_final_table_image" / "final_reporting_table_image_source.csv"),
            ("master_evidence_csv", "final_master_evidence_table.csv", pipeline / "final_master_evidence_table.csv"),
            ("supplementary_review_csv", "supplementary_review.csv", pipeline / "08_final_reporting_tables" / "supplementary_review.csv"),
            ("review_priority_queue_csv", "review_priority_queue.csv", pipeline / "08b_review_priority_queue" / "review_priority_queue.csv"),
            ("review_priority_p1_csv", "review_priority_p1.csv", pipeline / "08b_review_priority_queue" / "review_priority_p1.csv"),
            ("review_priority_summary_json", "review_priority_summary.json", pipeline / "08b_review_priority_queue" / "review_priority_summary.json"),
            ("ms2_acquisition_gap_csv", "ms2_acquisition_gap_list.csv", pipeline / "01a1_ms2_acquisition_gap" / "ms2_acquisition_gap_list.csv"),
            ("ms2_targeted_acquisition_top_csv", "ms2_targeted_acquisition_top.csv", pipeline / "01a1_ms2_acquisition_gap" / "ms2_targeted_acquisition_top.csv"),
            ("ms2_acquisition_gap_summary_json", "ms2_acquisition_gap_summary.json", pipeline / "01a1_ms2_acquisition_gap" / "ms2_acquisition_gap_summary.json"),
            ("substance_reference_csv", "substance_reference_evidence.csv", pipeline / "04a2_substance_reference_evidence" / "substance_reference_evidence.csv"),
            ("substance_reference_summary_json", "substance_reference_summary.json", pipeline / "04a2_substance_reference_evidence" / "substance_reference_summary.json"),
            ("private_literature_integration_json", "private_literature_integration.json", analysis_dir / "private_literature_integration.json"),
            ("literature_union_manifest_json", "literature_ms_evidence_union_manifest.json", pipeline / "04a1a_literature_ms_evidence_union" / "literature_ms_evidence_union_manifest.json"),
            ("literature_match_summary_json", "feature_literature_ms_match_summary.json", pipeline / "04a1b_feature_literature_ms_match" / "feature_literature_ms_match_summary.json"),
            ("count_ladder_csv", "final_count_ladder.csv", pipeline / "final_count_ladder.csv"),
            ("pipeline_manifest_json", "final_pipeline_manifest.json", pipeline / "final_pipeline_manifest.json"),
            ("workflow_gate_manifest_csv", "workflow_gate_manifest.csv", pipeline / "99_postflight_strict_landing_audits" / "workflow_gate_manifest" / "workflow_gate_manifest.csv"),
        ]
        copied: list[dict[str, object]] = []
        for key, destination_name, source in items:
            if not source.exists() or source.stat().st_size <= 0:
                continue
            final_dir.mkdir(parents=True, exist_ok=True)
            destination = final_dir / destination_name
            if source.resolve() != destination.resolve():
                shutil.copy2(source, destination)
            record.artifacts[f"final_output_{key}"] = str(destination)
            with destination.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            copied.append({"key": key, "file": str(destination), "source": str(source),
                           "bytes": destination.stat().st_size, "sha256": digest})
        if not copied:
            return
        record.artifacts["final_output_dir"] = str(final_dir)
        index_path = final_dir / "final_output_index.json"
        try:
            manifest = json.loads((pipeline / "final_pipeline_manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
        required_keys = {"paper_table_png", "paper_table_csv", "master_evidence_csv",
                         "supplementary_review_csv", "review_priority_queue_csv",
                         "review_priority_summary_json", "count_ladder_csv", "pipeline_manifest_json"}
        verified = (
            isinstance(manifest, dict)
            and manifest.get("status") == "complete_postflight_verified"
            and manifest.get("final_reporting_allowed") is True
            and manifest.get("landing_blockers") == []
            and manifest.get("postflight_blockers") == []
            and record.status in {"running", "complete"}
            and not record.blockers
            and required_keys.issubset({item["key"] for item in copied})
        )
        index_path.write_text(json.dumps({
            "status": "complete_final_output_package" if verified else "incomplete_final_output_package",
            "analysis_dir": str(analysis_dir),
            "files": copied, "table_format": "paper-style Table 1 image plus CSV source",
            "hard_rule": "These outputs are only final if final_pipeline_manifest has no landing or postflight blockers.",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        readme = final_dir / "README_final_outputs.md"
        readme.write_text(
            "# Final outputs\n\n"
            "- `Table1_detection_tentative_identification.png`: paper-style table image.\n"
            "- `Table1_detection_tentative_identification.csv`: editable source table with RT, MS1, MS2, tentative identification, lambda max, and reference columns.\n"
            "- `final_master_evidence_table.csv`: full row-level evidence table.\n"
            "- `supplementary_review.csv`: review/supplementary candidates.\n"
            "- `review_priority_queue.csv`: confidence-banded review queue; P1 is the default bounded manual-review set.\n"
            "- `substance_reference_evidence.csv`: PubChem, experimental MS/MS library, and literature provenance closure.\n"
            "- `ms2_acquisition_gap_list.csv`: all chromatographic features lacking usable linked MS2.\n"
            "- `ms2_targeted_acquisition_top.csv`: bounded next-run targeted MS2/iterative-exclusion queue.\n"
            "- `final_count_ladder.csv`: count ladder and filtering stages.\n"
            "- `final_pipeline_manifest.json`: final authority for whether reporting is allowed.\n\n"
            "Do not call rows confirmed without same-method authentic standards. Missing blank/QC or DAD/PDA evidence must remain visible.\n",
            encoding="utf-8",
        )
        record.artifacts["final_output_index"] = str(index_path)
        record.artifacts["final_output_readme"] = str(readme)
