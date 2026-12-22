from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plantms_agent.agent_core import PlantMSAgent, RunRecord, SampleRequest
from plantms_agent.config import AppConfig


ROOT = Path(__file__).resolve().parents[2]
LINK_OVERVIEW = ROOT / "skill" / "scripts" / "build_ms1_ms2_linkage_overview.py"
IDENTITY_OVERVIEW = ROOT / "skill" / "scripts" / "build_identity_evidence_overview.py"


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def request(root: Path, **changes: object) -> SampleRequest:
    values: dict[str, object] = {
        "plant": "citron",
        "plant_part": "peel",
        "flower_state": "nonflower",
        "polarity": "NEG",
        "raw_file": str(root / "sample.wiff"),
        "raw_scan_file": str(root / "sample.wiff.scan"),
        "analysis_dir": str(root / "analysis"),
        "mzml": str(root / "sample.mzML"),
        "mgf": str(root / "sample.mgf"),
        "mdmsp": str(root / "sample.msp"),
        "run_mode": "final_pipeline",
    }
    values.update(changes)
    return SampleRequest(**values)  # type: ignore[arg-type]


class DownstreamCheckpointTests(unittest.TestCase):
    def test_final_pipeline_command_passes_literature_match_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = AppConfig(
                skill_dir=ROOT / "skill",
                run_root=root / "runs",
                config_path=root / "config.json",
            )
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="literature-threshold-command",
                status="running",
                request=request(
                    root,
                    literature_ms1_match_mode="leading_three",
                    literature_ms1_match_value="3",
                    literature_ms2_match_mode="leading_three",
                    literature_ms2_match_value="3",
                ),
            )
            with patch.object(agent, "_prepare_route_knowledge_targets", return_value=""):
                command = agent._build_final_pipeline_command(record, root / "pipeline")
            self.assertEqual(command[command.index("--literature-ms1-match-mode") + 1], "leading_three")
            self.assertEqual(command[command.index("--literature-ms1-match-value") + 1], "3")
            self.assertEqual(command[command.index("--literature-ms2-match-mode") + 1], "leading_three")
            self.assertEqual(command[command.index("--literature-ms2-match-value") + 1], "3")

    def test_final_pipeline_command_passes_configured_sirius_executable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sirius = root / "sirius.exe"
            sirius.write_bytes(b"exe")
            config = AppConfig(
                skill_dir=ROOT / "skill",
                run_root=root / "runs",
                config_path=root / "config.json",
                sirius_exe=sirius,
            )
            agent = PlantMSAgent(config)
            record = RunRecord(run_id="sirius-command", status="running", request=request(root))
            with patch.object(agent, "_prepare_route_knowledge_targets", return_value=""):
                command = agent._build_final_pipeline_command(record, root / "pipeline")
            self.assertIn("--sirius-exe", command)
            self.assertEqual(command[command.index("--sirius-exe") + 1], str(sirius))

    def test_final_pipeline_command_auto_uses_private_literature_ms_library(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            knowledge = root / "knowledge"
            private = knowledge / "private_literature_ms_library" / "private_literature_ms_evidence.csv"
            write_csv(
                private,
                [{
                    "doi": "10.1000/private-library",
                    "compound_name": "Rutin",
                    "precursor_mz": "609.1440",
                    "diagnostic_ms2": "301;300;271",
                    "distribution_scope": "user_private_local_only",
                    "bundled_distribution_allowed": "false",
                }],
            )
            config = AppConfig(
                skill_dir=ROOT / "skill",
                run_root=root / "runs",
                knowledge_base_dir=knowledge,
                config_path=root / "config.json",
            )
            agent = PlantMSAgent(config)
            record = RunRecord(run_id="private-literature-command", status="running", request=request(root))
            with patch.object(agent, "_prepare_route_knowledge_targets", return_value=""):
                command = agent._build_final_pipeline_command(record, root / "pipeline")
            self.assertIn("--private-literature-ms-evidence", command)
            self.assertEqual(
                command[command.index("--private-literature-ms-evidence") + 1],
                str(private),
            )
            integration = json.loads(
                (root / "analysis" / "private_literature_integration.json").read_text(encoding="utf-8")
            )
            self.assertEqual(integration["status"], "complete_private_literature_library_attached")
            self.assertTrue(integration["used_by_pipeline"])
            self.assertEqual(integration["source_rows"], 1)
            self.assertEqual(integration["distinct_dois"], 1)
            self.assertEqual(len(integration["source_sha256"]), 64)

    def test_sirius_pipeline_block_preserves_reason_and_expected_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            agent = PlantMSAgent(AppConfig(skill_dir=ROOT / "skill", run_root=root / "runs", config_path=root / "config.json"))
            record = RunRecord(run_id="sirius-block", status="running", request=request(root))
            agent._save(record)
            agent._import_final_pipeline_steps(
                record,
                {
                    "steps": [
                        {
                            "step": "01f_sirius_identity_evidence",
                            "status": "blocked_method_or_license",
                            "reason": "SIRIUS is not logged in.",
                            "expected_artifact": "sirius_feature_evidence.csv",
                        }
                    ]
                },
            )
            event = record.events[-1]
            self.assertEqual(event["status"], "blocked_method_or_license")
            self.assertEqual(event["message"], "SIRIUS is not logged in.")
            self.assertEqual(event["expected_artifact"], "sirius_feature_evidence.csv")

    def test_linkage_overview_writes_counts_and_bounded_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audit = root / "links.csv"
            out = root / "out"
            write_csv(
                audit,
                [
                    {
                        "feature_id": "F1", "feature_rt_apex_min": "1.1", "feature_rt_start_min": "1.0",
                        "feature_rt_end_min": "1.2", "feature_mz": "301.1", "area": "1000",
                        "mgf_link_status": "linked_ms2", "ms2_rt_min": "1.1", "delta_rt_to_apex_min": "0",
                        "delta_mz_ppm": "1.2", "ms2_position_in_peak": "near_apex", "mgf_link_flags": "",
                    },
                    {
                        "feature_id": "F2", "feature_rt_apex_min": "2.1", "feature_rt_start_min": "2.0",
                        "feature_rt_end_min": "2.3", "feature_mz": "401.2", "area": "500",
                        "mgf_link_status": "ambiguous_ms2_link", "ms2_rt_min": "2.25",
                        "delta_rt_to_apex_min": "0.15", "delta_mz_ppm": "4.2",
                        "ms2_position_in_peak": "edge", "mgf_link_flags": "same_ms2_scan_linked_to_multiple_features",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(LINK_OVERVIEW), "--link-audit", str(audit), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            summary = json.loads((out / "ms1_ms2_linkage_checkpoint_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["strict_link_rows"], 1)
            self.assertEqual(summary["review_link_rows"], 1)
            self.assertGreater((out / "ms1_ms2_linkage_overview.png").stat().st_size, 1000)

    def test_identity_overview_keeps_level1_at_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evidence = root / "identity.csv"
            out = root / "out"
            write_csv(
                evidence,
                [
                    {
                        "feature_id": "F1", "rt_min": "1.1", "precursor_mz": "301.1",
                        "assigned_conservative_name": "quercetin candidate", "identity_evidence_score": "78",
                        "identity_evidence_confidence": "high_tentative_annotation",
                        "same_peak_status": "strict_ms1_ms2_same_peak_pass",
                        "substance_reference_status": "exact_entity_reference_supported", "identity_blockers": "-",
                    },
                    {
                        "feature_id": "F2", "rt_min": "2.1", "precursor_mz": "401.2",
                        "assigned_conservative_name": "unknown feature", "identity_evidence_score": "10",
                        "identity_evidence_confidence": "insufficient_identity_evidence",
                        "same_peak_status": "ambiguous_same_peak_review",
                        "substance_reference_status": "family_or_unknown_reference_missing",
                        "identity_blockers": "ms1_ms2_not_strict_same_peak",
                    },
                ],
            )
            subprocess.run(
                [sys.executable, str(IDENTITY_OVERVIEW), "--identity-evidence", str(evidence), "--out-dir", str(out)],
                check=True,
                capture_output=True,
                text=True,
            )
            summary = json.loads((out / "identity_evidence_checkpoint_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["confirmed_level1_rows"], 0)
            self.assertEqual(summary["candidate_rows"], 2)
            self.assertGreater((out / "identity_evidence_overview.png").stat().st_size, 1000)

    def test_linkage_checkpoint_pauses_and_approval_lands_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("sample.wiff", "sample.wiff.scan", "sample.mzML", "sample.mgf", "sample.msp"):
                (root / name).write_text("x", encoding="utf-8")
            features = root / "features.csv"
            write_csv(features, [{"feature_id": "F1", "rt_apex_min": "1", "mz": "100", "area": "10"}])
            config = AppConfig(skill_dir=ROOT / "skill", run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="link-checkpoint",
                status="running",
                request=request(
                    root,
                    ms_feature_table=str(features),
                    review_checkpoints="feature_ms2_linkage",
                    approved_checkpoints="feature_detection",
                ),
            )
            agent._save(record)

            def fake_run(current: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
                out = Path(command[command.index("--out-dir") + 1])
                if "overview" in label:
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "ms1_ms2_linkage_overview.png").write_bytes(b"png")
                    write_csv(out / "ms1_ms2_linkage_review_queue.csv", [{"feature_id": "F1"}])
                    (out / "ms1_ms2_linkage_checkpoint_summary.json").write_text(
                        json.dumps({"feature_rows": 1, "strict_link_rows": 1}), encoding="utf-8"
                    )
                else:
                    write_csv(out / "feature_mgf_ms2_link_audit.csv", [{"feature_id": "F1", "mgf_link_status": "linked_ms2"}])
                    (out / "feature_mgf_ms2_link_summary.json").write_text("{}", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch.object(agent, "_run_command", side_effect=fake_run):
                self.assertTrue(agent._pause_for_feature_ms2_linkage_checkpoint(record))
            paused = agent.load_run(record.run_id)
            self.assertEqual(paused.status, "paused_review")
            self.assertEqual(paused.artifacts["active_review_checkpoint"], "feature_ms2_linkage")
            with patch("plantms_agent.agent_core.threading.Thread"):
                resumed = agent.resume_feature_ms2_linkage_checkpoint(record.run_id, "continue", background=True)
            self.assertIn("feature_ms2_linkage", resumed.request.approved_checkpoints)
            self.assertTrue(Path(resumed.request.feature_ms2_link_audit).is_file())

    def test_identity_checkpoint_pauses_before_scientific_gates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("sample.wiff", "sample.wiff.scan", "sample.mzML", "sample.mgf", "sample.msp"):
                (root / name).write_text("x", encoding="utf-8")
            link = root / "links.csv"
            write_csv(link, [{"feature_id": "F1", "mgf_link_status": "linked_ms2"}])
            config = AppConfig(skill_dir=ROOT / "skill", run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAgent(config)
            record = RunRecord(
                run_id="identity-checkpoint",
                status="running",
                request=request(
                    root,
                    feature_ms2_link_audit=str(link),
                    review_checkpoints="identity_evidence",
                    approved_checkpoints="feature_detection,feature_ms2_linkage",
                ),
            )
            agent._save(record)

            def fake_pipeline(current: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
                out = Path(command[command.index("--out-dir") + 1])
                evidence_dir = out / "04a2_substance_reference_evidence"
                write_csv(
                    evidence_dir / "substance_reference_evidence.csv",
                    [{"feature_id": "F1", "identity_evidence_confidence": "medium_review_annotation"}],
                )
                (out / "identity_evidence_checkpoint_manifest.json").write_text(
                    json.dumps({"status": "paused_review_identity_evidence", "scientific_gates_executed": False}),
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(command, 0, "", "")

            def fake_overview(current: RunRecord, command: list[str], label: str) -> subprocess.CompletedProcess[str]:
                out = Path(command[command.index("--out-dir") + 1])
                out.mkdir(parents=True, exist_ok=True)
                (out / "identity_evidence_overview.png").write_bytes(b"png")
                write_csv(out / "identity_evidence_review_queue.csv", [{"feature_id": "F1"}])
                (out / "identity_evidence_checkpoint_summary.json").write_text(
                    json.dumps({"candidate_rows": 1, "confirmed_level1_rows": 0}), encoding="utf-8"
                )
                return subprocess.CompletedProcess(command, 0, "", "")

            with patch.object(
                agent,
                "_build_final_pipeline_command",
                side_effect=lambda _record, out_dir, **_kwargs: ["python", "pipeline", "--out-dir", str(out_dir)],
            ), patch.object(
                agent, "_run_command_with_final_pipeline_progress", side_effect=fake_pipeline
            ), patch.object(agent, "_run_command", side_effect=fake_overview):
                self.assertTrue(agent._pause_for_identity_evidence_checkpoint(record))
            paused = agent.load_run(record.run_id)
            manifest = json.loads(Path(paused.artifacts["identity_evidence_checkpoint_manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(paused.status, "paused_review")
            self.assertEqual(paused.artifacts["active_review_checkpoint"], "identity_evidence")
            self.assertFalse(manifest["scientific_gates_executed"])


if __name__ == "__main__":
    unittest.main()
