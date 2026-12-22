from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from plantms_agent.config import AppConfig
from plantms_agent.literature_scanner_app import LiteratureScannerWindow, write_smoke_test


ROOT = Path(__file__).resolve().parents[2]
APP = QApplication.instance() or QApplication([])


class LiteratureScannerWindowTests(unittest.TestCase):
    def test_smoke_payload_checks_pdf_and_scientific_workers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                skill_dir=ROOT / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                python_exe=Path(__file__),
                config_path=root / "appdata" / "config.json",
                ai_model="gpt-5.4-mini",
            )
            output = root / "scanner-smoke.json"
            write_smoke_test(output, config)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["literature_ai_model"], "gpt-5.4-mini")
            self.assertTrue(payload["pypdf_version"])
            self.assertTrue(all(payload["required_scripts"].values()))

    def test_window_uses_unified_model_and_prefills_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            table = root / "paper.csv"
            table.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi\n"
                "Rutin,609.145,301.035;179.034,10.1000/test\n",
                encoding="utf-8",
            )
            config = AppConfig(
                skill_dir=ROOT / "skill",
                tools_dir=root / "tools",
                run_root=root / "runs",
                knowledge_base_dir=root / "knowledge_base",
                config_path=root / "appdata" / "config.json",
                ai_model="gpt-5.6-terra",
                literature_ai_model="gpt-5.4-mini",
            )
            window = LiteratureScannerWindow(config, inputs=[table])
            try:
                self.assertEqual(window.model, "gpt-5.6-terra")
                self.assertEqual(config.ai_model, "gpt-5.6-terra")
                self.assertEqual(window.file_table.rowCount(), 1)
                self.assertEqual(window.file_table.item(0, 2).text(), "本地结构化解析")
                self.assertTrue(window.ai_toggle.isChecked())
                self.assertEqual(window.history_button.text(), "导入历史")
                self.assertEqual(window.rejections_button.text(), "拒绝记录")
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
