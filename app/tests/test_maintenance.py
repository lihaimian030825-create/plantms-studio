from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from plantms_agent import config as config_module
from plantms_agent.config import AppConfig
from plantms_agent import external_tools as external_tools_module
from plantms_agent.maintenance import (
    adopt_workspace_plan,
    build_log_index,
    discover_run_groups,
    export_support_bundle,
    plan_prune_runs,
    sanitize_text,
)


class MaintenanceTests(unittest.TestCase):
    def test_discovers_per_user_proteowizard_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "Local"
            msconvert = local_app_data / "Apps" / "ProteoWizard 3.0.test 64-bit" / "msconvert.exe"
            msconvert.parent.mkdir(parents=True)
            msconvert.write_bytes(b"stub")
            external_tools_module._resolve_tool_path.cache_clear()
            try:
                with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data)}):
                    found = external_tools_module.discover_external_tools(AppConfig(tools_dir=root / "tools"))
                self.assertEqual(Path(found["proteowizard"]["path"]), msconvert)
            finally:
                external_tools_module._resolve_tool_path.cache_clear()

    def test_config_repairs_stale_msconvert_path_from_per_user_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "Local"
            msconvert = local_app_data / "Apps" / "ProteoWizard 3.0.test 64-bit" / "msconvert.exe"
            msconvert.parent.mkdir(parents=True)
            msconvert.write_bytes(b"stub")
            config_path = root / "config.json"
            config_path.write_text(json.dumps({"msconvert_exe": str(root / "removed" / "msconvert.exe")}), encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data)}),
                mock.patch.object(config_module, "CONFIG_PATH", config_path),
            ):
                loaded = AppConfig.load()
            self.assertEqual(loaded.msconvert_exe, msconvert)

    def test_frozen_release_ignores_stale_bundled_runtime_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "moved-release"
            internal = install / "_internal"
            internal.mkdir(parents=True)
            config_path = root / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "skill_dir": str(root / "old-release" / "_internal" / "skill"),
                        "python_exe": str(root / "old-release" / "PlantMS-Worker.exe"),
                    }
                ),
                encoding="utf-8",
            )
            clean_env = {
                key: value
                for key, value in os.environ.items()
                if key not in {"PLANTMS_SKILL_DIR", "PLANTMS_PYTHON_EXE"}
            }
            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch.object(config_module, "CONFIG_PATH", config_path),
                mock.patch.object(config_module.sys, "frozen", True, create=True),
                mock.patch.object(config_module.sys, "executable", str(install / "PlantMS-Studio.exe")),
                mock.patch.object(config_module.sys, "_MEIPASS", str(internal), create=True),
            ):
                loaded = AppConfig.load()

            self.assertEqual(loaded.skill_dir, internal / "skill")
            self.assertEqual(loaded.python_exe, install / "PlantMS-Worker.exe")

    def test_frozen_release_ignores_removed_external_tools_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "installed"
            internal = install / "_internal"
            internal.mkdir(parents=True)
            tools = install / "tools"
            tools.mkdir()
            (tools / "msconvert.exe").write_bytes(b"stub")
            config_path = root / "config.json"
            config_path.write_text(
                json.dumps({"tools_dir": str(root / "removed-release" / "tools")}),
                encoding="utf-8",
            )
            clean_env = {key: value for key, value in os.environ.items() if key != "PLANTMS_TOOLS_DIR"}
            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch.object(config_module, "CONFIG_PATH", config_path),
                mock.patch.object(config_module.sys, "frozen", True, create=True),
                mock.patch.object(config_module.sys, "executable", str(install / "PlantMS-Studio.exe")),
                mock.patch.object(config_module.sys, "_MEIPASS", str(internal), create=True),
            ):
                loaded = AppConfig.load()

            self.assertEqual(loaded.tools_dir, tools)

    def test_run_group_keeps_wrapper_and_analysis_together(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wrapper = root / "run-001"
            analysis = root / "analysis-001"
            wrapper.mkdir()
            analysis.mkdir()
            (analysis / "final_pipeline_v1").mkdir()
            (wrapper / "plantms_agent_run.json").write_text(
                json.dumps(
                    {
                        "run_id": "run-001",
                        "status": "complete",
                        "updated_at": 100.0,
                        "request": {"analysis_dir": str(analysis)},
                    }
                ),
                encoding="utf-8",
            )
            groups = discover_run_groups(root)
            self.assertEqual(len(groups), 1)
            self.assertEqual(set(groups[0].paths), {wrapper.resolve(), analysis.resolve()})

    def test_prune_is_dry_run_and_protects_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, status in enumerate(["complete", "complete", "running"], 1):
                run = root / f"run-{index}"
                run.mkdir()
                (run / "plantms_agent_run.json").write_text(
                    json.dumps(
                        {
                            "run_id": run.name,
                            "status": status,
                            "updated_at": float(index),
                            "request": {"analysis_dir": str(run)},
                        }
                    ),
                    encoding="utf-8",
                )
            plan = plan_prune_runs(root, keep=1)
            self.assertEqual(len(plan["removable"]), 1)
            self.assertTrue((root / "run-1").exists())
            self.assertIn("run-3", {item["key"] for item in plan["kept"]})

    def test_support_bundle_redacts_paths_and_excludes_raw_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            logs = root / "logs"
            skill = root / "skill"
            tools = root / "tools"
            kb = root / "knowledge_base"
            for path in (runs, logs, skill, tools, kb):
                path.mkdir()
            (skill / "SKILL.md").write_text("---\nname: x\ndescription: x\n---\n", encoding="utf-8")
            for script in (
                "run_lcmsms_analysis_agent.py",
                "run_final_lcmsms_pipeline.py",
                "build_candidate_identity_assignment.py",
                "build_script_role_catalog.py",
            ):
                (skill / "scripts").mkdir(exist_ok=True)
                (skill / "scripts" / script).write_text("", encoding="utf-8")
            secret_path = root / "sample.wiff"
            secret_path.write_bytes(b"RAW")
            (logs / "plantms-studio.log").write_text(f"opened {secret_path}\n", encoding="utf-8")
            config = AppConfig(
                skill_dir=skill,
                tools_dir=tools,
                run_root=runs,
                knowledge_base_dir=kb,
                pubchem_cache_db=kb / "pubchem.sqlite",
                config_path=root / "config.json",
            )
            output = root / "support.zip"
            result = export_support_bundle(config, output)
            self.assertTrue(result["paths_redacted"])
            with zipfile.ZipFile(output) as archive:
                names = archive.namelist()
                self.assertNotIn("sample.wiff", names)
                combined = "\n".join(
                    archive.read(name).decode("utf-8", errors="replace")
                    for name in names
                    if name.endswith((".json", ".log"))
                )
            self.assertNotIn(str(root), combined)

    def test_log_index_and_sanitize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            logs = root / "logs"
            runs.mkdir()
            logs.mkdir()
            (runs / "step.log").write_text("ok", encoding="utf-8")
            config = AppConfig(run_root=runs, config_path=root / "config.json")
            payload = build_log_index(config)
            self.assertEqual(payload["log_count"], 1)
            self.assertIn("{RUN_ROOT}", sanitize_text(str(runs / "step.log"), config))

    def test_workspace_adoption_is_non_copying(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            (workspace / "runs").mkdir(parents=True)
            (workspace / "knowledge_base").mkdir()
            config = AppConfig(config_path=root / "appdata" / "config.json")
            plan = adopt_workspace_plan(config, workspace)
            self.assertEqual(plan["status"], "ready")
            self.assertFalse(plan["data_copy_required"])
            self.assertEqual(plan["updates"]["python_exe"], str(config.python_exe))
            self.assertFalse(config.config_path.exists())


if __name__ == "__main__":
    unittest.main()
