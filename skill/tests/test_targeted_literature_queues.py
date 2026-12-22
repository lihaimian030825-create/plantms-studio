from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_targeted_literature_queues.py"
SPEC = importlib.util.spec_from_file_location("build_targeted_literature_queues", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def candidate(doi: str, classes: dict[str, int], score: int = 10) -> dict:
    return {
        "doi": doi,
        "class_hits": classes,
        "query_classes": {name for name, count in classes.items() if count},
        "selection_score": score,
    }


class TargetedLiteratureQueueTests(unittest.TestCase):
    def test_anthocyanin_is_detected_separately_from_generic_flavonoids(self) -> None:
        row = MODULE.candidate_from_item(
            {
                "DOI": "10.1000/example",
                "title": ["UHPLC-MS/MS characterization of cyanidin glycosides"],
                "container-title": ["Food Chemistry"],
            },
            "anthocyanin",
            "LC-MS/MS anthocyanin plant",
        )
        self.assertIsNotNone(row)
        self.assertGreater(row["class_hits"]["anthocyanin"], 0)
        self.assertEqual(row["selection_tier"], "title_ms_and_class")

    def test_allocation_never_reuses_a_doi_across_categories(self) -> None:
        rows = [
            candidate("10.1/a", {"flavonoid": 2, "anthocyanin": 0, "phenolic_acid": 0}),
            candidate("10.1/b", {"flavonoid": 1, "anthocyanin": 2, "phenolic_acid": 0}),
            candidate("10.1/c", {"flavonoid": 0, "anthocyanin": 0, "phenolic_acid": 2}),
            candidate("10.1/d", {"flavonoid": 2, "anthocyanin": 0, "phenolic_acid": 0}),
            candidate("10.1/e", {"flavonoid": 0, "anthocyanin": 2, "phenolic_acid": 0}),
            candidate("10.1/f", {"flavonoid": 0, "anthocyanin": 0, "phenolic_acid": 2}),
        ]
        queues, _ = MODULE.allocate_quotas(
            rows,
            {"flavonoid": 2, "anthocyanin": 2, "phenolic_acid": 2},
        )
        dois = [row["doi"] for queue in queues.values() for row in queue]
        self.assertEqual(len(dois), 6)
        self.assertEqual(len(set(dois)), 6)

    def test_requires_ms_and_requested_class_metadata(self) -> None:
        no_ms = MODULE.candidate_from_item(
            {"DOI": "10.1000/no-ms", "title": ["Anthocyanins in berries"]},
            "anthocyanin",
            "LC-MS/MS anthocyanin plant",
        )
        no_class = MODULE.candidate_from_item(
            {"DOI": "10.1000/no-class", "title": ["LC-MS/MS metabolomics of berries"]},
            "anthocyanin",
            "LC-MS/MS anthocyanin plant",
        )
        self.assertIsNone(no_ms)
        self.assertIsNone(no_class)


if __name__ == "__main__":
    unittest.main()
