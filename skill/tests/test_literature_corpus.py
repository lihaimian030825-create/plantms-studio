from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_literature_corpus.py"
SPEC = importlib.util.spec_from_file_location("build_literature_corpus", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class LiteratureCorpusTests(unittest.TestCase):
    def test_relevance_requires_ms_and_chemistry_terms(self) -> None:
        score, ms_terms, chemistry_terms = MODULE.relevance(
            {"title": ["UHPLC-QTOF-MS characterization of anthocyanins in berries"]}
        )
        self.assertGreater(score, 0)
        self.assertIn("qtof", ms_terms)
        self.assertIn("anthocyanins", chemistry_terms)

    def test_normalizes_doi_and_title(self) -> None:
        self.assertEqual(MODULE.normalize_doi("https://doi.org/10.1/ABC."), "10.1/abc")
        self.assertEqual(MODULE.normalize_title("Food Chemistry: X"), "food chemistry x")
        self.assertEqual(MODULE.first_text(["Sea buckthorn (<i>Hippophae</i>)"]), "Sea buckthorn ( Hippophae )")


if __name__ == "__main__":
    unittest.main()
