from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plantms_agent.config import AppConfig
from plantms_agent.spectral_library import import_spectral_libraries, massbank_install_command, read_library_catalog


class SpectralLibraryTests(unittest.TestCase):
    def test_massbank_install_command_is_bounded_and_uses_catalog_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = Path(__file__).resolve().parents[2]
            config = AppConfig(
                skill_dir=project / "skill",
                python_exe=Path(__import__("sys").executable),
                knowledge_base_dir=root / "knowledge_base",
                config_path=root / "config.json",
            )
            command = massbank_install_command(config, root / "install", max_records=25)
            self.assertIn(str(project / "skill" / "scripts" / "install_massbank_public_library.py"), command)
            self.assertIn(str(root / "knowledge_base" / "spectral_libraries"), command)
            self.assertEqual(command[command.index("--max-records") + 1], "25")
            workers = int(command[command.index("--download-workers") + 1])
            self.assertGreaterEqual(workers, 1)
            self.assertLessEqual(workers, 8)

    def test_app_service_imports_validated_library(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = Path(__file__).resolve().parents[2]
            source = root / "lab.mgf"
            source.write_text(
                "BEGIN IONS\nTITLE=Lab standard\nPEPMASS=300.1\nIONMODE=POSITIVE\n100 10\n150 20\n200 30\nEND IONS\n",
                encoding="utf-8",
            )
            config = AppConfig(
                skill_dir=project / "skill",
                python_exe=Path(__import__("sys").executable),
                knowledge_base_dir=root / "knowledge_base",
                config_path=root / "config.json",
            )
            manifest = import_spectral_libraries(config, [source], "Lab standards", "v1")
            self.assertEqual(manifest["status"], "complete_library_import")
            catalog = read_library_catalog(config)
            self.assertEqual(catalog["library_count"], 1)
            self.assertEqual(catalog["libraries"][0]["source_name"], "Lab standards")


if __name__ == "__main__":
    unittest.main()
