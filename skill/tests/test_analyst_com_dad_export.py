from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_analyst_com_dad_export.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("run_analyst_com_dad_export", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class AnalystComDadExportTests(unittest.TestCase):
    def test_dense_optical_trace_preserves_negative_baseline_and_zero(self):
        rows=[{'time_min':0.,'intensity':-3.},{'time_min':.1,'intensity':0.},{'time_min':.2,'intensity':5.}]
        native={'point_count':3,'all_data_available':1,'status':'exported_vendor_trace'}
        self.assertTrue(MODULE.native_trace_is_complete(rows,native))
        self.assertFalse(MODULE.native_trace_is_complete(rows[2:],native))
        self.assertFalse(MODULE.native_trace_is_complete(rows,{**native,'all_data_available':0}))
        self.assertFalse(MODULE.native_trace_is_complete([rows[0],rows[0],rows[2]],native))

    def test_static_bridge_has_versioned_json_protocol_and_32bit_guard(self) -> None:
        bridge = SCRIPT.with_name("plantms_dad_bridge.ps1").read_text(encoding="utf-8")
        self.assertIn("plantms.dad.bridge/v1", bridge)
        self.assertIn("[IntPtr]::Size -ne 4", bridge)
        self.assertIn("GetNumberOfDADScans", bridge)
        self.assertIn("GetWaveLengthRange", bridge)
        self.assertIn("GetDADXWC", bridge)
        self.assertNotIn("PeakView.exe", bridge)
        self.assertNotIn("mouse", bridge.lower())

    def test_background_script_uses_dad_com_without_gui_automation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = MODULE.build_powershell_script(
                root / "sample.wiff",
                root / "Interop.ExploreDataObjects.dll",
                {280.0: root / "DAD_280nm.txt"},
                4.0,
                1,
                root / "export.log",
            )
        self.assertIn("Analyst.FMANWiffFile", script)
        self.assertIn("GetDADXWC", script)
        self.assertIn("278.00000000, 282.00000000", script)
        self.assertIn("MsiSetInternalUI(2", script)
        self.assertNotIn("PeakView.exe", script)
        self.assertNotIn("mouse", script.lower())

    def test_preflight_blocks_unresolved_analyst_msi_component(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            interop = root / "Interop.ExploreDataObjects.dll"
            server = root / "ExploreDataObjects.dll"
            interop.write_bytes(b"interop")
            server.write_bytes(b"server")
            registrations = [
                {
                    "progid": progid,
                    "status": "registered",
                    "server_value": str(server),
                    "server_path": str(server),
                    "server_exists": True,
                }
                for progid in MODULE.REQUIRED_COM_PROGIDS
            ]
            result = MODULE.evaluate_com_preflight(
                registrations,
                interop,
                [{"product_code": "{PRODUCT}", "display_name": "Analyst TF"}],
                [
                    {
                        "product_code": "{PRODUCT}",
                        "component_code": "{COMPONENT}",
                        "missing_resource": "E:\\",
                    }
                ],
            )
        self.assertEqual(result["status"], "blocked_method_or_license")
        self.assertFalse(result["safe_to_instantiate_com"])
        self.assertIn("analyst_msi_component_health_failed", result["reasons"])

    def test_guard_stops_com_host_when_msiexec_appears(self) -> None:
        class FakeProcess:
            def __init__(self) -> None:
                self.pid = 321
                self.returncode = None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                return self.returncode

            def communicate(self):
                return "", ""

            def kill(self):
                self.returncode = -9

        process = FakeProcess()
        snapshots = iter(({100}, {100, 999}, {100, 999}))

        def stop_process(fake_process) -> None:
            fake_process.returncode = -9

        with patch.object(MODULE, "terminate_owned_process_tree", side_effect=stop_process):
            result = MODULE.run_guarded_com_command(
                ["powershell.exe"],
                timeout_seconds=10,
                process_snapshot=lambda: set(next(snapshots)),
                popen_factory=lambda *args, **kwargs: process,
                poll_seconds=0,
            )
        self.assertTrue(result["msi_self_repair_detected"])
        self.assertEqual(result["new_msiexec_pids"], [999])
        self.assertEqual(result["returncode"], -9)

    def test_merged_csv_preserves_each_native_trace_without_zero_fill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dad.csv"
            count = MODULE.write_wide_csv(
                path,
                {
                    280.0: [{"time_min": 1.0, "intensity": 10.0}],
                    520.0: [{"time_min": 1.0, "intensity": 2.0}],
                },
            )
            self.assertEqual(count, 2)
            lines = path.read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(lines[0], "rt_min,wavelength_nm,intensity")
            self.assertEqual(lines[1:], ["1,280,10", "1,520,2"])


if __name__ == "__main__":
    unittest.main()
