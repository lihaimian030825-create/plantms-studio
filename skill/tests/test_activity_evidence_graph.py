from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skill" / "scripts" / "build_activity_evidence_graph.py"
POLICY = ROOT / "skill" / "resources" / "literature_model_routing_policy_v1.json"
SPEC = importlib.util.spec_from_file_location("build_activity_evidence_graph", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class ActivityEvidenceGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = json.loads(POLICY.read_text(encoding="utf-8"))

    def test_direct_compound_activity_links_to_same_paper_ms(self) -> None:
        activity = [{
            "doi": "10.1000/test",
            "assay_id": "assay_1",
            "activity_object": "compound",
            "activity_subject": "Quercetin",
            "activity_unit_raw": "ug/mL",
            "model_eligible": "false",
        }]
        content = [{
            "doi": "10.1000/test",
            "content_id": "content_1",
            "content_metric": "compound_content",
            "analyte_name": "Quercetin",
            "quantification_method": "HPLC-DAD",
        }]
        spectra = [{
            "doi": "10.1000/test",
            "source_id": "ms_1",
            "compound_name": "Quercetin a,b,c",
            "precursor_mz": "301.035",
            "diagnostic_ms2": "179.0;151.0",
        }]
        graph = MODULE.build_graph(activity, content, spectra, self.policy)
        relation_types = {row["relation_type"] for row in graph["relations"]}
        self.assertIn("compound_activity_ms_same_paper", relation_types)
        self.assertIn("compound_content_ms_same_paper", relation_types)
        self.assertEqual(len(graph["compounds"]), 1)
        self.assertEqual(len(graph["deterministic_tasks"]), 1)
        self.assertFalse(any(task["task_type"] == "identity_conflict_review" for task in graph["model_tasks"]))

    def test_neutral_and_deprotonated_formula_are_not_sent_to_ai_conflict_review(self) -> None:
        self.assertFalse(MODULE.formula_variants_conflict("C 15 H 10 O 7;C 15 H 9 O 7 -"))
        self.assertFalse(MODULE.formula_variants_conflict("C 18 H 27 O 2 -;C 18 H 29 O 2 +"))
        self.assertFalse(MODULE.formula_variants_conflict("C 10 H 8 O 4;C₁₀H₈O₄"))
        self.assertTrue(MODULE.formula_variants_conflict("C 15 H 10 O 7;C 16 H 12 O 7"))

    def test_extract_activity_is_only_paper_level_cooccurrence(self) -> None:
        activity = [{
            "doi": "10.1000/extract",
            "assay_id": "assay_extract",
            "activity_object": "extract",
            "activity_subject": "Ethanol extract",
            "activity_unit_raw": "%",
        }]
        spectra = [{
            "doi": "10.1000/extract",
            "source_id": "ms_1",
            "compound_name": "Caffeic acid",
            "precursor_mz": "179.035",
            "diagnostic_ms2": "135.044",
        }]
        graph = MODULE.build_graph(activity, [], spectra, self.policy)
        assay_relations = [row for row in graph["relations"] if row["source_entity_id"] == "assay_extract"]
        self.assertEqual(assay_relations, [])
        cooccurrence = [row for row in graph["relations"] if row["relation_type"] == "paper_reports_composition_and_activity"]
        self.assertEqual(len(cooccurrence), 1)
        self.assertEqual(cooccurrence[0]["causal_claim_allowed"], "false")

    def test_model_routes_cannot_admit_evidence(self) -> None:
        graph = MODULE.build_graph(
            [{
                "doi": "10.1000/unknown",
                "assay_id": "assay_unknown",
                "activity_object": "unknown",
                "activity_subject": "X",
                "activity_unit_raw": "",
            }],
            [],
            [],
            self.policy,
        )
        self.assertTrue(graph["model_tasks"])
        self.assertTrue(all(row["ai_may_admit_evidence"] == "false" for row in graph["model_tasks"]))
        self.assertEqual(graph["model_tasks"][0]["primary_model"], "gpt-5.6-terra")


if __name__ == "__main__":
    unittest.main()
