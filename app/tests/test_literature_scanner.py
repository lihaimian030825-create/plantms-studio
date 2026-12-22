from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from plantms_agent.config import AppConfig
from plantms_agent.literature_scanner import (
    LiteratureScanSettings,
    LiteratureScannerError,
    RouteSeparatedLiteratureExtractor,
    SourceSnippet,
    extract_text_pages,
    run_literature_scan,
    select_candidate_snippets,
)
from plantms_agent.literature_tri_route import TriRoutePayload


ROOT = Path(__file__).resolve().parents[2]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


class FakeExtractor:
    def probe(self) -> str:
        return "verified_chat_json"

    def extract(self, snippet: SourceSnippet) -> list[dict[str, str]]:
        base = {
            "doi": snippet.document_doi,
            "paper_title": "Synthetic LC-MS study",
            "journal": "Synthetic Journal",
            "year": "2026",
            "compound_name": "Caffeic acid",
            "precursor_mz": "179.0350",
            "diagnostic_ms2": "135.0440;89.0380",
            "ion_mode": "NEG",
            "adduct": "[M-H]-",
            "formula": "",
            "rt_min": "4.2",
            "table_id": "Table 1",
            "table_row_index": "1",
            "source_location": snippet.location,
            "confirmation_method": "tentative_source_identification",
            "source_file": str(snippet.source_file),
            "source_sha256": snippet.source_sha256,
            "source_type": "ai_extracted_user_private_table",
            "extraction_model": "gpt-5.4-mini",
            "distribution_scope": "user_private_local_only",
            "bundled_distribution_allowed": "false",
        }
        invalid = dict(base)
        invalid.update(
            {
                "compound_name": "Invalid row without product ions",
                "precursor_mz": "301.0350",
                "diagnostic_ms2": "",
                "table_row_index": "2",
            }
        )
        return [base, invalid]


class BlockedExtractor:
    def probe(self) -> str:
        raise LiteratureScannerError("blocked_ai_model_channel_unavailable")

    def extract(self, snippet: SourceSnippet) -> list[dict[str, str]]:
        raise AssertionError("extract must not run after a blocked probe")


class FakeTriRouteExtractor:
    def probe(self) -> str:
        return "verified_chat_json"

    def extract_routes(self, snippet: SourceSnippet) -> TriRoutePayload:
        common = {
            "doi": snippet.document_doi, "paper_title": "Tri-route study", "journal": "Food Chemistry",
            "year": "2026", "source_file": str(snippet.source_file), "source_sha256": snippet.source_sha256,
            "source_type": "ai_tri_route_extraction", "extraction_method": "plantms.tri-route/v1",
            "extraction_model": "gpt-5.4-mini", "distribution_scope": "user_private_local_only",
            "bundled_distribution_allowed": "false", "source_location": snippet.location,
        }
        ms = {
            **common, "source_id": "ms-1", "compound_name": "Caffeic acid",
            "inchikey": "UWHZIFQPPBDJPM-UHFFFAOYSA-N", "smiles": "C1=CC(=C(C=C1C=CC(=O)O)O)O",
            "pubchem_cid": "689043", "formula": "C9H8O4", "precursor_mz": "179.0350",
            "diagnostic_ms2": "135.0440;89.0380", "ion_mode": "NEG", "adduct": "[M-H]-",
            "rt_min": "4.2", "collision_energy": "30 eV", "instrument": "QTOF",
            "confirmation_method": "reference standard", "table_id": "T1", "table_row_index": "1",
        }
        pure = {
            **common, "assay_id": "assay-pure", "activity_object": "compound", "activity_subject": "Caffeic acid",
            "inchikey": "UWHZIFQPPBDJPM-UHFFFAOYSA-N", "smiles": "C1=CC(=C(C=C1C=CC(=O)O)O)O",
            "pubchem_cid": "689043", "endpoint": "dpph_ic50", "endpoint_raw": "DPPH IC50",
            "activity_value_raw": "12.5", "activity_value": "12.5", "activity_relation": "=",
            "activity_unit_raw": "uM", "activity_unit_normalized": "uM", "target_id": "", "assay_target": "DPPH",
            "assay_method": "DPPH", "sample_concentration": "", "reaction_time": "30 min",
            "positive_control": "Trolox", "replicate_count": "3", "error_value": "0.5",
            "sample_label": "", "fraction_label": "", "table_id": "T2", "table_row_index": "1",
            "table_column_index": "2",
        }
        mixture = {
            **common, "assay_id": "assay-mix", "activity_object": "sample", "activity_subject": "extract A",
            "inchikey": "", "smiles": "", "pubchem_cid": "", "endpoint": "dpph_ic50",
            "endpoint_raw": "DPPH IC50", "activity_value_raw": "35", "activity_value": "35",
            "activity_relation": "=", "activity_unit_raw": "ug/mL", "activity_unit_normalized": "ug/mL",
            "target_id": "", "assay_target": "DPPH", "assay_method": "DPPH", "sample_concentration": "",
            "reaction_time": "30 min", "positive_control": "Trolox", "replicate_count": "3", "error_value": "1.2",
            "sample_label": "extract A", "fraction_label": "", "table_id": "T2", "table_row_index": "2",
            "table_column_index": "2",
        }
        content = {
            **common, "content_id": "content-1", "sample_label": "extract A", "fraction_label": "",
            "analyte_name": "Caffeic acid", "inchikey": "UWHZIFQPPBDJPM-UHFFFAOYSA-N",
            "smiles": "C1=CC(=C(C=C1C=CC(=O)O)O)O", "pubchem_cid": "689043", "formula": "C9H8O4",
            "content_metric": "compound_content", "content_value_raw": "2.1", "content_value": "2.1",
            "content_unit_raw": "mg/g", "content_unit_normalized": "mg/g", "quantification_method": "LC-MS",
            "replicate_count": "3", "error_value": "0.1", "table_id": "T3", "table_row_index": "1",
            "table_column_index": "2",
        }
        return TriRoutePayload((ms,), (pure, mixture), (content,))

    def extract(self, snippet: SourceSnippet) -> list[dict[str, str]]:
        raise AssertionError("tri-route scan must call extract_routes only")


class LiteratureScannerTests(unittest.TestCase):
    def config(self, root: Path) -> AppConfig:
        return AppConfig(
            skill_dir=ROOT / "skill",
            tools_dir=root / "tools",
            run_root=root / "runs",
            knowledge_base_dir=root / "knowledge_base",
            python_exe=Path(sys.executable),
            config_path=root / "appdata" / "config.json",
            literature_ai_model="gpt-5.4-mini",
        )

    def test_candidate_snippets_require_ms_signal_and_multiple_masses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            useful = root / "useful.txt"
            useful.write_text(
                "DOI 10.1000/synthetic-ms\nTable 1\nCaffeic acid precursor m/z 179.0350 "
                "MS/MS product ions 135.0440 and 89.0380",
                encoding="utf-8",
            )
            irrelevant = root / "irrelevant.txt"
            irrelevant.write_text("This article reports antioxidant activity at 280 nm.", encoding="utf-8")
            snippets = select_candidate_snippets(useful)
            self.assertEqual(len(snippets), 1)
            self.assertEqual(snippets[0].document_doi, "10.1000/synthetic-ms")
            self.assertEqual(select_candidate_snippets(irrelevant), [])

    def test_jats_xml_tables_preserve_doi_table_and_row_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "article.xml"
            source.write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
                <article><front><journal-meta><journal-title>Test Journal</journal-title></journal-meta>
                <article-meta><article-id pub-id-type="doi">10.1000/jats-test</article-id>
                <title-group><article-title>Test article</article-title></title-group><pub-date><year>2026</year></pub-date>
                </article-meta></front><body><sec id="results"><title>Results</title>
                <table-wrap id="T1"><label>Table 1</label><caption><p>LC-MS/MS compounds.</p></caption>
                <table><tr><th>Name</th><th>Precursor m/z</th><th>Product ions m/z</th></tr>
                <tr><td>Rutin</td><td>609.145</td><td>301.035, 179.034</td></tr></table></table-wrap>
                </sec></body></article>""",
                encoding="utf-8",
            )
            pages = extract_text_pages(source)
            table_pages = [(location, text) for location, text in pages if location == "table:Table 1"]
            self.assertEqual(len(table_pages), 1)
            self.assertIn("DOI: 10.1000/jats-test", table_pages[0][1])
            self.assertIn("[row 2]", table_pages[0][1])
            snippets = select_candidate_snippets(source)
            self.assertEqual(len(snippets), 1)
            self.assertEqual(snippets[0].document_doi, "10.1000/jats-test")

    def test_route_separated_extractor_calls_each_configured_model(self) -> None:
        class FakeCompletions:
            def __init__(self) -> None:
                self.calls: list[dict[str, object]] = []

            def create(self, **kwargs: object) -> object:
                self.calls.append(kwargs)
                system = str(kwargs["messages"][0]["content"])  # type: ignore[index]
                if "exactly two array keys" in system:
                    payload = {"compound_or_mixture_activity": [], "mixture_composition": []}
                elif "ms evidence route" in system:
                    payload = {"ms_evidence": []}
                else:
                    payload = {"compound_or_mixture_activity": []}
                message = type("Message", (), {"content": json.dumps(payload)})()
                choice = type("Choice", (), {"message": message})()
                usage = type("Usage", (), {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12})()
                return type("Response", (), {"choices": [choice], "usage": usage})()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            completions = FakeCompletions()
            client = type("Client", (), {"chat": type("Chat", (), {"completions": completions})()})()
            extractor = RouteSeparatedLiteratureExtractor(
                self.config(root), ms_model="model-ms", compound_model="model-compound",
                mixture_model="model-mixture", client=client,
            )
            source = root / "paper.txt"
            source.write_text("LC-MS/MS and DPPH", encoding="utf-8")
            payload = extractor.extract_routes(
                SourceSnippet(source, "abc", "table:T1", source.read_text(encoding="utf-8"), "10.1000/routes")
            )
            self.assertEqual(payload.total_rows, 0)
            self.assertEqual(
                [str(call["model"]) for call in completions.calls],
                ["model-ms", "model-compound", "model-mixture"],
            )
            usage = extractor.usage_summary()
            self.assertEqual(set(usage["by_model"]), {"model-ms", "model-compound", "model-mixture"})
            self.assertEqual(sum(item["total_tokens"] for item in usage["by_model"].values()), 36)

    def test_one_pass_tri_route_scan_imports_three_independent_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "paper.txt"
            source.write_text(
                "DOI 10.1000/tri-route Table 1 LC-MS/MS precursor 179.035 product ions 135.044 and 89.038. "
                "Table 2 DPPH IC50 12.5 uM and extract A IC50 35 ug/mL. Table 3 extract A content 2.1 mg/g.",
                encoding="utf-8",
            )
            result = run_literature_scan(
                LiteratureScanSettings(inputs=(source,), out_dir=root / "private"),
                self.config(root),
                extractor=FakeTriRouteExtractor(),
            )
            self.assertEqual(result.ms_rows_this_run, 1)
            self.assertEqual(result.activity_rows_this_run, 2)
            self.assertEqual(result.content_rows_this_run, 1)
            self.assertTrue(result.evidence_import_run_id)
            manifest = json.loads(result.tri_route_manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "complete_tri_route_evidence_import")
            self.assertFalse(manifest["training_export_allowed"])
            self.assertEqual(manifest["validated_counts"]["pure_compound_activity"], 1)
            self.assertEqual(manifest["validated_counts"]["mixture_activity"], 1)
            self.assertEqual(manifest["validated_counts"]["paired_mixtures"], 1)
            for output in manifest["outputs"].values():
                output_path = Path(output)
                self.assertTrue(output_path.is_file())
                self.assertEqual(output_path.parent.name, result.import_run_id)
            database = root / "knowledge_base" / "plantms_evidence.sqlite"
            from plantms_agent.evidence_store import EvidenceStore
            summary = EvidenceStore(database).summary()
            self.assertEqual(summary["counts"]["spectra"], 1)
            self.assertEqual(summary["counts"]["assays"], 2)
            self.assertEqual(summary["counts"]["contents"], 1)
            self.assertEqual(sum(group["admitted"] for group in summary["admission"].values()), 0)

    def test_fulltext_referencing_missing_supplement_is_blocked_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            article = root / "food_chemistry.html"
            article.write_text(
                "<html><body>doi:10.1016/j.foodchem.2026.1 Methods Results LC-MS/MS Table S1 supplementary</body></html>",
                encoding="utf-8",
            )
            result = run_literature_scan(
                LiteratureScanSettings(inputs=(article,), out_dir=root / "private", ai_enabled=False),
                self.config(root),
            )
            self.assertEqual(result.status, "blocked_incomplete_fulltext")
            self.assertIn("supplement_referenced_but_not_supplied", result.file_rows[0]["reason"])
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["fulltext_audit"]["blocked"], 1)

    def test_fulltext_and_supplied_table_are_packaged_before_structured_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            article = root / "food_chemistry.html"
            article.write_text(
                "<html><body>doi:10.1016/j.foodchem.2026.2 Methods Results LC-MS/MS Table S1 supplementary</body></html>",
                encoding="utf-8",
            )
            supplement = root / "table_s1.csv"
            supplement.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi,ion_mode,adduct\n"
                "Rutin,609.1450,301.0350;179.0340,10.1016/j.foodchem.2026.2,NEG,[M-H]-\n",
                encoding="utf-8",
            )
            result = run_literature_scan(
                LiteratureScanSettings(inputs=(article, supplement), out_dir=root / "private", ai_enabled=False),
                self.config(root),
            )
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["fulltext_audit"]["ready"], 1)
            reports = list((root / "knowledge_base" / "fulltext_repository").rglob("completeness_report.json"))
            self.assertEqual(len(reports), 1)
            report = json.loads(reports[0].read_text(encoding="utf-8"))
            self.assertEqual(report["adapter"], "elsevier_sciencedirect_local_fulltext_v1")

    def test_locked_history_blocks_before_any_scan_script_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "structured.csv"
            source.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi\n"
                "Rutin,609.1450,301.0350;179.0340,10.1000/locked-history\n",
                encoding="utf-8",
            )
            out = root / "private"
            out.mkdir()
            with (
                mock.patch(
                    "plantms_agent.literature_scanner._assert_output_targets_writable",
                    side_effect=LiteratureScannerError("blocked_output_file_locked:literature_import_runs.csv"),
                ),
                mock.patch("plantms_agent.literature_scanner._run_script") as run_script,
            ):
                with self.assertRaisesRegex(LiteratureScannerError, "blocked_output_file_locked"):
                    run_literature_scan(
                        LiteratureScanSettings(inputs=(source,), out_dir=out, ai_enabled=False),
                        self.config(root),
                    )
            run_script.assert_not_called()

    def test_structured_and_nano_routes_merge_only_after_deterministic_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            structured = root / "structured.csv"
            structured.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi,ion_mode,adduct\n"
                "Rutin,609.1450,301.0350;179.0340,10.1000/structured-ms,NEG,[M-H]-\n",
                encoding="utf-8",
            )
            text = root / "paper.txt"
            text.write_text(
                "DOI 10.1000/nano-ms\nTable 1\nCaffeic acid precursor m/z 179.0350 "
                "MS/MS product ions 135.0440 and 89.0380",
                encoding="utf-8",
            )
            out = root / "private"
            result = run_literature_scan(
                LiteratureScanSettings(
                    inputs=(structured, text),
                    out_dir=out,
                    model="gpt-5.4-mini",
                ),
                self.config(root),
                extractor=FakeExtractor(),
            )
            self.assertEqual(result.status, "complete_literature_sidecar_scan")
            self.assertEqual(result.accepted_rows_this_run, 2)
            self.assertEqual(result.rejected_rows_this_run, 1)
            self.assertEqual(result.snippets_sent, 1)
            self.assertEqual(result.quality_status, "complete_literature_extraction_quality_audit")
            self.assertIsNotNone(result.quality_summary_path)
            self.assertTrue(result.quality_summary_path.is_file())
            rows = read_csv(out / "private_literature_ms_evidence.csv")
            self.assertEqual({row["doi"] for row in rows}, {"10.1000/structured-ms", "10.1000/nano-ms"})
            self.assertTrue(all(row["distribution_scope"] == "user_private_local_only" for row in rows))
            manifest = json.loads((out / "literature_sidecar_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["ai_model"], "gpt-5.4-mini")
            self.assertFalse(manifest["bundled_distribution_allowed"])
            self.assertFalse(manifest["public_release_eligible"])
            self.assertEqual(manifest["quality_audit_status"], "complete_literature_extraction_quality_audit")
            self.assertTrue(result.run_manifest_path.is_file())
            run_rows = read_csv(out / "literature_import_runs.csv")
            file_rows = read_csv(out / "literature_import_files.csv")
            release_rows = read_csv(out / "public_library_release_registry.csv")
            self.assertEqual(len(run_rows), 1)
            self.assertEqual(len(file_rows), 2)
            self.assertEqual(len(release_rows), 2)
            self.assertTrue(all(row["public_release_eligible"] == "false" for row in release_rows))
            self.assertTrue(all(row["license_review_status"] == "pending_explicit_license_review" for row in release_rows))

            cached = run_literature_scan(
                LiteratureScanSettings(inputs=(text,), out_dir=out, model="gpt-5.4-mini"),
                self.config(root),
                extractor=FakeExtractor(),
            )
            self.assertEqual(cached.cache_hits, 1)
            self.assertEqual(cached.snippets_sent, 0)
            self.assertEqual(len(read_csv(out / "literature_import_runs.csv")), 2)
            self.assertEqual(len(read_csv(out / "literature_import_files.csv")), 3)

    def test_pre_history_manifest_is_migrated_before_a_new_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_source = root / "old.csv"
            old_source.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi\n"
                "Rutin,609.1450,301.0350;179.0340,10.1000/old\n",
                encoding="utf-8",
            )
            current_source = root / "current.csv"
            current_source.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi\n"
                "Caffeic acid,179.0350,135.0440;89.0380,10.1000/current\n",
                encoding="utf-8",
            )
            out = root / "private"
            out.mkdir()
            (out / "private_literature_ms_evidence.csv").write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi,source_file\n"
                f"Rutin,609.1450,301.0350;179.0340,10.1000/old,{old_source}\n",
                encoding="utf-8-sig",
            )
            (out / "literature_sidecar_manifest.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "status": "complete_literature_sidecar_scan",
                        "input_files": 1,
                        "tables_scanned": 1,
                        "structured_files": 1,
                        "ai_files": 0,
                        "ai_model": "gpt-5.4-mini",
                        "ai_model_status": "not_used_no_ai_inputs",
                        "accepted_rows_this_run": 1,
                        "rejected_rows_this_run": 0,
                        "total_private_evidence_rows": 1,
                        "distinct_dois": 1,
                        "files": [
                            {
                                "source_file": str(old_source),
                                "route": "deterministic_structured_table",
                                "status": "complete",
                                "accepted_rows": "1",
                                "rejected_rows": "0",
                                "reason": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            run_literature_scan(
                LiteratureScanSettings(inputs=(current_source,), out_dir=out, ai_enabled=False),
                self.config(root),
            )

            run_rows = read_csv(out / "literature_import_runs.csv")
            file_rows = read_csv(out / "literature_import_files.csv")
            self.assertEqual(len(run_rows), 2)
            self.assertTrue(any(row["import_run_id"].startswith("legacy_") for row in run_rows))
            self.assertEqual({Path(row["source_file"]).name for row in file_rows}, {"old.csv", "current.csv"})

    def test_missing_summary_row_is_recovered_from_immutable_run_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first_source = root / "first.csv"
            first_source.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi\n"
                "Rutin,609.1450,301.0350;179.0340,10.1000/first\n",
                encoding="utf-8",
            )
            second_source = root / "second.csv"
            second_source.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi\n"
                "Caffeic acid,179.0350,135.0440;89.0380,10.1000/second\n",
                encoding="utf-8",
            )
            out = root / "private"
            first = run_literature_scan(
                LiteratureScanSettings(inputs=(first_source,), out_dir=out, ai_enabled=False),
                self.config(root),
            )
            pending = json.loads(first.run_manifest_path.read_text(encoding="utf-8"))
            pending["import_run_id"] = "lit_pending_recovery"
            pending["files"][0]["source_file"] = str(second_source)
            (out / "import_history" / "lit_pending_recovery.json").write_text(
                json.dumps(pending),
                encoding="utf-8",
            )

            run_literature_scan(
                LiteratureScanSettings(inputs=(second_source,), out_dir=out, ai_enabled=False),
                self.config(root),
            )

            run_ids = {row["import_run_id"] for row in read_csv(out / "literature_import_runs.csv")}
            self.assertIn(first.import_run_id, run_ids)
            self.assertIn("lit_pending_recovery", run_ids)
            self.assertEqual(len(run_ids), 3)

    def test_nano_block_does_not_erase_structured_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            structured = root / "structured.csv"
            structured.write_text(
                "compound_name,precursor_mz,diagnostic_ms2,doi,ion_mode,adduct\n"
                "Rutin,609.1450,301.0350;179.0340,10.1000/structured-ms,NEG,[M-H]-\n",
                encoding="utf-8",
            )
            text = root / "paper.txt"
            text.write_text(
                "DOI 10.1000/nano-ms\nCompound precursor m/z 179.0350 MS/MS 135.0440 89.0380",
                encoding="utf-8",
            )
            out = root / "private"
            result = run_literature_scan(
                LiteratureScanSettings(inputs=(structured, text), out_dir=out),
                self.config(root),
                extractor=BlockedExtractor(),
            )
            self.assertEqual(result.status, "usable_partial_ai_blocked_structured_complete")
            self.assertEqual(result.accepted_rows_this_run, 1)
            self.assertIn("blocked_ai_model_channel_unavailable", result.model_status)
            self.assertEqual(len(read_csv(out / "private_literature_ms_evidence.csv")), 1)


if __name__ == "__main__":
    unittest.main()
