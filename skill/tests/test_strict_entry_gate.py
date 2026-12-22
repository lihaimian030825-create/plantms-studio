#!/usr/bin/env python
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "strict_entry_gate.py"


class StrictEntryGateTests(unittest.TestCase):
    def run_gate(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(SCRIPT), *args], text=True, capture_output=True, check=False)

    def test_structured_label_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "seabuckthorn_leaf_nonflower_NEG_001.wiff"
            scan = root / "seabuckthorn_leaf_nonflower_NEG_001.wiff.scan"
            out = root / "out"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")

            result = self.run_gate("--raw-file", str(raw), "--out-dir", str(out))

            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            manifest = json.loads((out / "strict_entry_gate_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "pass")
            self.assertTrue(manifest["continue_allowed"])

    def test_missing_route_metadata_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "PROJECT20250627-NEG8.wiff"
            scan = root / "PROJECT20250627-NEG8.wiff.scan"
            out = root / "out"
            raw.write_bytes(b"raw")
            scan.write_bytes(b"scan")

            result = self.run_gate("--raw-file", str(raw), "--out-dir", str(out))

            self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
            blocked = json.loads((out / "blocked_route_missing_metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(blocked["status"], "blocked_route_missing_metadata")
            self.assertIn("plant_part", blocked["missing_route_fields"])
            self.assertIn("anthocyanin_state", blocked["missing_route_fields"])

    def test_missing_wiff_scan_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "seabuckthorn_leaf_nonflower_NEG_001.wiff"
            out = root / "out"
            raw.write_bytes(b"raw")

            result = self.run_gate("--raw-file", str(raw), "--out-dir", str(out))

            self.assertEqual(result.returncode, 3, result.stderr + result.stdout)
            blocked = json.loads((out / "blocked_raw_pair_missing.json").read_text(encoding="utf-8"))
            self.assertEqual(blocked["status"], "blocked_raw_pair_missing")
            self.assertIn("raw_scan_file_missing", blocked["entry_gate_stop_reasons"])


if __name__ == "__main__":
    unittest.main()
