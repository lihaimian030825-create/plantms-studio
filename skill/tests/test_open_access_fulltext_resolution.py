from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "resolve_open_access_fulltexts.py"
SPEC = importlib.util.spec_from_file_location("resolve_open_access_fulltexts", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class OpenAccessResolutionTests(unittest.TestCase):
    def test_requires_explicit_open_access_pdf_url(self) -> None:
        queue = {
            "10.1/open": {"primary_category": "flavonoid"},
            "10.1/closed": {"primary_category": "anthocyanin"},
        }
        payload = [
            {
                "paperId": "p1",
                "externalIds": {"DOI": "10.1/OPEN"},
                "isOpenAccess": True,
                "openAccessPdf": {"url": "https://example.org/open.pdf", "status": "GREEN"},
            },
            {
                "paperId": "p2",
                "externalIds": {"DOI": "10.1/CLOSED"},
                "isOpenAccess": False,
                "openAccessPdf": {"url": "", "status": "CLOSED"},
            },
        ]
        rows = MODULE.resolve_rows(queue, payload, list(queue))
        self.assertEqual(rows[0]["status"], "complete_open_pdf_resolved")
        self.assertEqual(rows[0]["primary_category"], "flavonoid")
        self.assertEqual(rows[1]["status"], "blocked_no_explicit_open_pdf")
        self.assertEqual(rows[1]["open_pdf_url"], "")


if __name__ == "__main__":
    unittest.main()
