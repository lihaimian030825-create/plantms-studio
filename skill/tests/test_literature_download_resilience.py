from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from http.client import InvalidURL
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "download_literature_supplements.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("download_literature_supplements", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class LiteratureDownloadResilienceTests(unittest.TestCase):
    def test_build_queue_preserves_category_and_journal(self) -> None:
        rows = [{
            "queue_index": 1,
            "doi": "10.1/x",
            "title": "Paper",
            "journal": "Molecules",
            "primary_category": "anthocyanin",
            "supplementary_links": [{"url": "https://example.org/x.pdf", "filename": "x.pdf"}],
        }]
        queue = MODULE.build_queue(rows, Path("out"))
        self.assertEqual(queue[0]["journal"], "Molecules")
        self.assertEqual(queue[0]["primary_category"], "anthocyanin")

    def test_invalid_url_isolated_as_blocked_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            row = {
                "local_path": str(Path(tmp) / "x.pdf"),
                "source_url": "https://example.org/x y.pdf",
            }
            with mock.patch.object(MODULE.urllib.request, "urlopen", side_effect=InvalidURL("bad")):
                result = MODULE.download_one(row, timeout=1, attempts=1)
        self.assertEqual(result["status"], "blocked_download_failed")
        self.assertIn("InvalidURL", result["reason"])


if __name__ == "__main__":
    unittest.main()
