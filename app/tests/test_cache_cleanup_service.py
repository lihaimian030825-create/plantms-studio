from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plantms_agent.application.cache_cleanup_service import CacheCleanupService
from plantms_agent.application.run_lock import run_operation_lock


class CacheCleanupServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.runs = self.root / "runs"
        self.run_dir = self.runs / "run-1"
        self.analysis = self.run_dir / "analysis"
        self.pipeline = self.analysis / "final_pipeline_v1"
        self.final = self.analysis / "final_outputs"
        self.pipeline.mkdir(parents=True)
        self.final.mkdir()
        self.source = self.root / "source.wiff"
        self.source.write_bytes(b"irreplaceable source")
        self.manual = self.run_dir / "manual_identity_decisions.json"
        self.manual.write_text('{"accepted":["feature-1"]}', encoding="utf-8")
        self.record_path = self.run_dir / "plantms_agent_run.json"
        self.source_manifest = self.run_dir / "source_inputs.json"
        self._write_json(self.source_manifest, {"inputs": {"raw_file": str(self.source)}})
        self.record = {
            "run_id": "run-1", "status": "complete", "updated_at": 10,
            "request": {
                "run_mode": "final_pipeline", "analysis_dir": str(self.analysis),
                "raw_file": str(self.source), "raw_scan_file": "",
            },
            "artifacts": {"source_input_manifest": str(self.source_manifest)},
        }
        self._save_record()
        manifest = {
            "status": "complete_postflight_verified", "landing_blockers": [], "postflight_blockers": [],
            "final_reporting_allowed": True,
        }
        items = {
            "pipeline_manifest_json": ("final_pipeline_manifest.json", json.dumps(manifest).encode()),
            "master_evidence_csv": ("final_master_evidence_table.csv", b"feature,value\n1,2\n"),
            "paper_table_csv": ("Table1.csv", b"name,value\none,two\n"),
            "paper_table_png": ("Table1.png", b"image-fixture"),
            "supplementary_review_csv": ("supplementary_review.csv", b"feature,value\n1,2\n"),
            "review_priority_queue_csv": ("review_priority_queue.csv", b"feature,priority\n1,P1\n"),
            "review_priority_summary_json": ("review_priority_summary.json", b'{"rows":1}'),
            "count_ladder_csv": ("final_count_ladder.csv", b"stage,count\nfinal,1\n"),
        }
        entries = []
        for key, (name, data) in items.items():
            (self.pipeline / name).write_bytes(data)
            (self.final / name).write_bytes(data)
            entries.append({"key": key, "file": str(self.final / name), "source": str(self.pipeline / name)})
        self.index_path = self.final / "final_output_index.json"
        self.index = {"status": "complete_final_output_package", "files": entries}
        self._write_json(self.index_path, self.index)
        self.checkpoints = self.analysis / "checkpoints"
        (self.checkpoints / "nested").mkdir(parents=True)
        self.conversion = self.analysis / "conversion"
        self.conversion.mkdir()
        self.cache_files = [
            self.checkpoints / "features.dat", self.checkpoints / "nested" / "stage.tmp",
            self.conversion / "source-copy.wiff",
        ]
        for path, data in zip(self.cache_files, (b"abc", b"12345", b"1234567")):
            path.write_bytes(data)
        self.service = CacheCleanupService(self.runs)

    @staticmethod
    def _write_json(path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload), encoding="utf-8")

    def _save_record(self) -> None:
        self._write_json(self.record_path, self.record)

    def _retained(self) -> dict[Path, bytes]:
        paths = [self.record_path, self.source, self.manual, self.source_manifest]
        paths.extend(self.pipeline.iterdir())
        paths.extend(self.final.iterdir())
        return {path: path.read_bytes() for path in paths}

    def test_completed_run_cleans_only_cache_and_preserves_result_and_source_bytes(self) -> None:
        retained = self._retained()
        plan = self.service.preview("run-1")
        self.assertTrue(plan["eligible"], plan["reason"])
        self.assertEqual(plan["file_count"], 3)
        self.assertEqual(plan["bytes"], 15)
        self.assertEqual({row["path"] for row in plan["directories"]}, {str(self.checkpoints), str(self.conversion)})
        self.assertTrue(all(path.exists() for path in self.cache_files))
        result = self.service.apply(plan)
        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(result["removed_files"], 3)
        self.assertEqual(result["removed_bytes"], 15)
        self.assertEqual(result["errors"], [])
        self.assertFalse(self.checkpoints.exists())
        self.assertFalse(self.conversion.exists())
        for path, data in retained.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertFalse(self.service.preview("run-1")["eligible"])
        again = self.service.apply(plan)
        self.assertEqual(again["removed_files"], 0)

    def test_all_non_complete_states_and_non_pipeline_modes_are_protected(self) -> None:
        for state in ("created", "running", "paused_review", "needs_user", "blocked", "failed", "invalid", "unknown"):
            with self.subTest(state=state):
                self.record["status"] = state
                self._save_record()
                self.assertFalse(self.service.preview("run-1")["eligible"])
        self.record["status"] = "complete"
        for mode in ("intake_only", "demo", ""):
            with self.subTest(mode=mode):
                self.record["request"]["run_mode"] = mode
                self._save_record()
                self.assertFalse(self.service.preview("run-1")["eligible"])
        self.assertTrue(all(path.exists() for path in self.cache_files))

    def test_missing_or_damaged_final_files_block_cleanup(self) -> None:
        target = self.final / "Table1.csv"
        original = target.read_bytes()
        for data in (b"", b"different"):
            with self.subTest(data=data):
                target.write_bytes(data)
                self.assertFalse(self.service.preview("run-1")["eligible"])
        target.unlink()
        self.assertFalse(self.service.preview("run-1")["eligible"])
        target.write_bytes(original)
        self.index["files"] = [entry for entry in self.index["files"] if entry["key"] != "paper_table_png"]
        self._write_json(self.index_path, self.index)
        self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_manifest_must_be_verified_with_explicit_empty_blocker_lists(self) -> None:
        for manifest in (
            {"status": "complete_postflight_verified", "final_reporting_allowed": True, "landing_blockers": [], "postflight_blockers": ["missing"]},
            {"status": "complete_postflight_verified", "final_reporting_allowed": True, "landing_blockers": []},
            {"status": "blocked", "landing_blockers": [], "postflight_blockers": []},
            {"status": "complete_postflight_verified", "final_reporting_allowed": False, "landing_blockers": [], "postflight_blockers": []},
        ):
            with self.subTest(manifest=manifest):
                for directory in (self.pipeline, self.final):
                    self._write_json(directory / "final_pipeline_manifest.json", manifest)
                self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_record_blockers_protect_run_even_with_verified_package(self) -> None:
        self.record["blockers"] = ["still_blocked"]
        self._save_record()
        self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_declared_final_hashes_and_sizes_are_verified(self) -> None:
        for entry in self.index["files"]:
            data = Path(entry["file"]).read_bytes()
            entry["bytes"] = len(data)
            entry["sha256"] = hashlib.sha256(data).hexdigest()
        self._write_json(self.index_path, self.index)
        self.assertTrue(self.service.preview("run-1")["eligible"])
        for field, value in (("sha256", "0" * 64), ("bytes", -1)):
            with self.subTest(field=field):
                damaged = copy.deepcopy(self.index)
                damaged["files"][0][field] = value
                self._write_json(self.index_path, damaged)
                self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_source_snapshot_protects_user_input_inside_named_cache_directory(self) -> None:
        source_in_cache = self.cache_files[2]
        self._write_json(self.source_manifest, {"inputs": {
            "raw_file": str(self.source), "mgf": str(source_in_cache),
        }})
        plan = self.service.preview("run-1")
        self.assertTrue(plan["eligible"], plan)
        self.assertEqual([row["path"] for row in plan["directories"]], [str(self.checkpoints)])
        self.assertEqual(len(plan["skipped_directories"]), 1)
        self.service.apply(plan)
        self.assertEqual(source_in_cache.read_bytes(), b"1234567")

    def test_malformed_initial_input_is_not_silently_ignored(self) -> None:
        self._write_json(self.source_manifest, {"inputs": {"mgf": [str(self.cache_files[2])]}})
        self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_duplicate_final_target_cannot_stand_in_for_two_required_outputs(self) -> None:
        self.index["files"][1]["file"] = self.index["files"][2]["file"]
        self.index["files"][1]["source"] = self.index["files"][2]["source"]
        self._write_json(self.index_path, self.index)
        self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_initial_snapshot_allows_generated_request_inputs_but_legacy_record_protects_them(self) -> None:
        self.record["request"]["ms_feature_table"] = str(self.cache_files[0])
        self._save_record()
        self.assertEqual(self.service.preview("run-1")["file_count"], 3)
        self.record["artifacts"] = {}
        self._save_record()
        plan = self.service.preview("run-1")
        self.assertTrue(plan["eligible"], plan)
        self.assertEqual([row["path"] for row in plan["directories"]], [str(self.conversion)])
        self.service.apply(plan)
        self.assertTrue(self.cache_files[0].exists())

    def test_raw_source_protected_even_if_snapshot_omits_it(self) -> None:
        self.record["request"]["raw_file"] = str(self.cache_files[0])
        self._save_record()
        plan = self.service.preview("run-1")
        self.assertEqual([row["path"] for row in plan["directories"]], [str(self.conversion)])

    def test_cross_task_request_artifact_and_initial_source_references_are_protected(self) -> None:
        other = self.runs / "run-2"
        other.mkdir()
        for kind in ("request", "artifact", "snapshot"):
            with self.subTest(kind=kind):
                payload = {"run_id": "run-2", "status": "running", "request": {}, "artifacts": {}}
                if kind == "request":
                    payload["request"]["mgf"] = str(self.cache_files[2])
                elif kind == "artifact":
                    payload["artifacts"]["imported"] = str(self.cache_files[2])
                else:
                    source_manifest = other / "source_inputs.json"
                    self._write_json(source_manifest, {"inputs": {"mgf": str(self.cache_files[2])}})
                    payload["artifacts"]["source_input_manifest"] = str(source_manifest)
                self._write_json(other / "plantms_agent_run.json", payload)
                plan = self.service.preview("run-1")
                self.assertTrue(plan["eligible"], plan)
                self.assertEqual([row["path"] for row in plan["directories"]], [str(self.checkpoints)])

    def test_shared_analysis_directory_and_unreadable_other_record_block_cleanup(self) -> None:
        other = self.runs / "run-2"
        other.mkdir()
        path = other / "plantms_agent_run.json"
        self._write_json(path, {"request": {"analysis_dir": str(self.analysis)}})
        self.assertFalse(self.service.preview("run-1")["eligible"])
        path.write_text("not json", encoding="utf-8")
        self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_stale_plan_rejected_when_cache_or_protection_records_change(self) -> None:
        for change in ("cache", "source", "other"):
            with self.subTest(change=change):
                plan = self.service.preview("run-1")
                self.assertTrue(plan["eligible"], plan)
                if change == "cache":
                    self.cache_files[0].write_bytes(b"cache changed")
                elif change == "source":
                    self._write_json(self.source_manifest, {"inputs": {
                        "raw_file": str(self.source), "mgf": str(self.root / "new-input.mgf"),
                    }})
                else:
                    other = self.runs / "new-run"
                    other.mkdir()
                    self._write_json(other / "plantms_agent_run.json", {"request": {}})
                result = self.service.apply(plan)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["removed_files"], 0)
                self.assertTrue(all(path.exists() for path in self.cache_files))

    def test_status_change_after_preview_blocks_apply(self) -> None:
        plan = self.service.preview("run-1")
        self.record["status"] = "running"
        self._save_record()
        self.assertEqual(self.service.apply(plan)["removed_files"], 0)

    def test_external_analysis_and_run_id_traversal_are_rejected(self) -> None:
        for run_id in ("..", "../run-1", "run-1/analysis", "run-1\\analysis", str(self.run_dir)):
            with self.subTest(run_id=run_id):
                self.assertFalse(self.service.preview(run_id)["eligible"])
        self.record["request"]["analysis_dir"] = str(self.root)
        self._save_record()
        self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_tampered_directory_list_cannot_redirect_deletion(self) -> None:
        plan = self.service.preview("run-1")
        plan["directories"] = [{"path": str(self.root), "files": 99, "bytes": 100}]
        result = self.service.apply(plan)
        self.assertEqual(result["status"], "complete", result)
        self.assertTrue(self.source.exists())
        self.assertTrue(self.manual.exists())

    def test_windows_reparse_attribute_blocks_even_internal_junction(self) -> None:
        original_lstat = Path.lstat

        def lstat(path: Path, *args: object, **kwargs: object) -> os.stat_result:
            value = original_lstat(path, *args, **kwargs)
            if path == self.checkpoints:
                return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=0x400)  # type: ignore[return-value]
            return value

        with mock.patch.object(Path, "lstat", lstat):
            self.assertFalse(self.service.preview("run-1")["eligible"])

    def test_symbolic_link_inside_cache_is_not_followed(self) -> None:
        link = self.checkpoints / "external-link"
        try:
            link.symlink_to(self.source)
        except OSError as exc:
            self.skipTest(f"symlink not available: {exc}")
        self.assertFalse(self.service.preview("run-1")["eligible"])
        self.assertEqual(self.source.read_bytes(), b"irreplaceable source")

    def test_busy_lock_blocks_preview_and_apply_but_existing_unlocked_file_does_not(self) -> None:
        plan = self.service.preview("run-1")
        with run_operation_lock(self.run_dir):
            self.assertFalse(self.service.preview("run-1")["eligible"])
            self.assertEqual(self.service.apply(plan)["removed_files"], 0)
        self.assertTrue(self.service.preview("run-1")["eligible"])

    def test_root_registration_lock_blocks_cleanup_and_is_held_during_deletion(self) -> None:
        plan = self.service.preview("run-1")
        with run_operation_lock(self.runs):
            self.assertFalse(self.service.preview("run-1")["eligible"])
            self.assertEqual(self.service.apply(plan)["removed_files"], 0)
        original_unlink = Path.unlink
        from plantms_agent.application.run_lock import RunBusyError

        def unlink(path: Path, *args: object, **kwargs: object) -> None:
            with self.assertRaises(RunBusyError):
                with run_operation_lock(self.runs):
                    self.fail("run registration lock was released during deletion")
            original_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", unlink):
            result = self.service.apply(plan)
        self.assertEqual(result["status"], "complete", result)

    def test_locked_file_reports_partial_cleanup_without_touching_retained_files(self) -> None:
        retained = self._retained()
        plan = self.service.preview("run-1")
        occupied = self.cache_files[0]
        original_unlink = Path.unlink

        def unlink(path: Path, *args: object, **kwargs: object) -> None:
            if path == occupied:
                raise PermissionError("file is in use")
            original_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", unlink):
            result = self.service.apply(plan)
        self.assertEqual(result["status"], "partial", result)
        self.assertEqual(result["removed_files"], 2)
        self.assertEqual(result["removed_bytes"], 12)
        self.assertEqual(result["errors"][0]["path"], str(occupied))
        self.assertTrue(occupied.exists())
        for path, data in retained.items():
            self.assertEqual(path.read_bytes(), data)

    def test_final_index_cannot_name_cache_or_external_file_as_source(self) -> None:
        for source in (self.cache_files[0], self.source):
            with self.subTest(source=source):
                index = copy.deepcopy(self.index)
                index["files"][0]["source"] = str(source)
                self._write_json(self.index_path, index)
                self.assertFalse(self.service.preview("run-1")["eligible"])

    def _migration_alias(self) -> Path:
        alias = self.root / "migration-alias"
        if os.name == "nt":
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(alias), str(self.root)], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.addCleanup(lambda: alias.rmdir() if alias.exists() else None)
        else:
            alias.symlink_to(self.root, target_is_directory=True)
            self.addCleanup(lambda: alias.unlink(missing_ok=True))
        return alias

    def test_migrated_root_accepts_legacy_index_and_source_manifest_paths(self) -> None:
        alias = self._migration_alias()
        alias_runs = alias / "runs"
        for path in (self.record_path, self.index_path):
            payload = path.read_text(encoding="utf-8").replace(
                str(self.runs).replace("\\", "\\\\"), str(alias_runs).replace("\\", "\\\\")
            )
            path.write_text(payload, encoding="utf-8")
        retained = self._retained()
        service = CacheCleanupService(alias_runs)
        plan = service.preview("run-1")
        self.assertTrue(plan["eligible"], plan)
        self.assertEqual(plan["bytes"], 15)
        self.assertTrue(all(Path(item["path"]).is_relative_to(self.runs) for item in plan["directories"]))
        self.assertEqual(service.apply(plan)["removed_files"], 3)
        for path, data in retained.items():
            self.assertEqual(path.read_bytes(), data)

    def test_migration_root_target_change_blocks_old_plan_and_preserves_cache(self) -> None:
        alias = self._migration_alias()
        service = CacheCleanupService(alias / "runs")
        plan = service.preview("run-1")
        self.assertTrue(plan["eligible"], plan)
        other = self.root / "other-target"
        (other / "runs").mkdir(parents=True)
        if os.name == "nt":
            alias.rmdir()
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(alias), str(other)], capture_output=True)
            self.assertEqual(result.returncode, 0)
        else:
            alias.unlink()
            alias.symlink_to(other, target_is_directory=True)
        self.assertEqual(service.apply(plan)["removed_files"], 0)
        self.assertTrue(all(path.exists() for path in self.cache_files))

    def test_migration_does_not_allow_internal_junctions(self) -> None:
        alias = self._migration_alias()
        link = self.checkpoints / "unsafe-child"
        if os.name == "nt":
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.pipeline)], capture_output=True)
            self.assertEqual(result.returncode, 0)
            self.addCleanup(lambda: link.rmdir() if link.exists() else None)
        else:
            link.symlink_to(self.pipeline, target_is_directory=True)
            self.addCleanup(lambda: link.unlink(missing_ok=True))
        plan = CacheCleanupService(alias / "runs").preview("run-1")
        self.assertFalse(plan["eligible"], plan)
        self.assertTrue(all(path.exists() for path in self.cache_files))

    def test_storage_inventory_is_read_only_and_cache_is_not_deletion_eligibility(self) -> None:
        retained = self._retained()
        self.record["status"] = "failed"
        self._save_record()
        summary = self.service.storage_summary()
        self.assertEqual(summary["status"], "complete", summary)
        self.assertEqual(summary["cache_bytes"], 15)
        self.assertEqual(summary["bytes"], summary["cache_bytes"] + summary["retained_bytes"])
        self.assertFalse(self.service.preview("run-1")["eligible"])
        for path, data in retained.items():
            if path != self.record_path:
                self.assertEqual(path.read_bytes(), data)
        self.assertTrue(all(path.exists() for path in self.cache_files))

    def test_group_cleanup_preserves_small_mgf_for_future_library_rematching(self) -> None:
        mgf = self.cache_files[2]
        manifest = {
            "status": "complete_group_ms_screening", "analysis_profile": "group_ms_match",
            "group_screening_complete": True, "final_reporting_allowed": False,
            "exact_identity_confirmed": False, "landing_blockers": [], "postflight_blockers": [],
            "inputs": {"mgf": {"path": str(mgf), "sha256": _sha(mgf)},
                       "feature_ms2_link_audit": {"path": str(self.pipeline / "review_priority_queue.csv"),
                                                 "sha256": _sha(self.pipeline / "review_priority_queue.csv")}},
        }
        for directory in (self.pipeline, self.final):
            self._write_json(directory / "final_pipeline_manifest.json", manifest)
        self.index["analysis_profile"] = "group_ms_match"
        for key, name in (("group_ms_matches_csv", "matches.csv"), ("unmatched_or_unusable_features_csv", "unmatched.csv")):
            for directory in (self.pipeline, self.final):
                (directory / name).write_bytes(b"feature,value\n1,2\n")
            self.index["files"].append({"key": key, "file": str(self.final / name), "source": str(self.pipeline / name)})
        self._write_json(self.index_path, self.index)
        plan = self.service.preview("run-1")
        self.assertTrue(plan["eligible"], plan)
        self.assertEqual(plan["bytes"], 8)
        result = self.service.apply(plan)
        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(result["removed_files"], 2)
        self.assertEqual(mgf.read_bytes(), b"1234567")
        self.assertTrue(self.conversion.is_dir())

    def test_audit_records_kept_when_deletable_file_shares_the_same_folder(self) -> None:
        audit = self.conversion / "conversion_manifest.json"
        audit.write_bytes(b'{"status":"complete"}')
        log = self.conversion / "conversion.log"
        log.write_bytes(b"conversion audit")
        plan = self.service.preview("run-1")
        self.assertTrue(plan["eligible"], plan)
        self.assertEqual(plan["bytes"], 15)
        result = self.service.apply(plan)
        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(audit.read_bytes(), b'{"status":"complete"}')
        self.assertEqual(log.read_bytes(), b"conversion audit")

    def test_source_disappears_after_preview_requires_new_confirmation(self) -> None:
        plan = self.service.preview("run-1")
        self.assertEqual(plan["missing_source_files"], [])
        self.source.unlink()
        self.assertEqual(self.service.apply(plan)["removed_files"], 0)
        self.assertTrue(self.service.preview("run-1")["missing_source_files"])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
