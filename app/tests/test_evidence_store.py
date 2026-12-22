from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from plantms_agent.evidence_store import EvidenceStore
from plantms_agent.fulltext_repository import LocalFulltextRepository
from plantms_agent.model_package import export_model_package


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class EvidenceStoreTests(unittest.TestCase):
    def make_inputs(self, root: Path) -> tuple[Path, Path, Path]:
        ms = root / "ms.csv"
        activity = root / "activity.csv"
        content = root / "content.csv"
        write_csv(ms, [{
            "doi": "10.1000/test", "compound_name": "Quercetin", "precursor_mz": "301.0354",
            "diagnostic_ms2": "179.0;151.0", "ion_mode": "NEG", "adduct": "[M-H]-",
            "table_id": "T1", "table_row_index": "1", "source_location": "T1:row_1",
            "commercial_use_allowed": "true",
        }])
        write_csv(activity, [{
            "doi": "10.1000/test", "paper_title": "Study", "compound_name": "Quercetin",
            "activity_object": "compound", "activity_subject": "Quercetin", "endpoint": "dpph",
            "endpoint_raw": "DPPH IC50", "activity_value_raw": "2.5", "activity_value": "2.5",
            "activity_unit_raw": "uM", "activity_unit_normalized": "uM", "assay_method": "DPPH",
            "table_id": "T2", "table_row_index": "1", "source_location": "T2:row_1",
        }])
        write_csv(content, [{
            "doi": "10.1000/test", "paper_title": "Study", "analyte_name": "Quercetin",
            "sample_label": "extract A", "content_metric": "compound_content", "content_value_raw": "3.0",
            "content_value": "3.0", "content_unit_raw": "mg/g", "content_unit_normalized": "mg/g",
            "quantification_method": "LC-MS", "table_id": "T3", "table_row_index": "1",
            "source_location": "T3:row_1",
        }])
        return ms, activity, content

    def test_transactional_import_is_relational_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = EvidenceStore(root / "evidence.sqlite")
            ms, activity, content = self.make_inputs(root)
            first = store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            second = store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            self.assertEqual(first.status, "complete")
            self.assertEqual(second.status, "complete_idempotent")
            summary = store.summary()
            self.assertEqual(summary["schema_version"], 1)
            self.assertEqual(summary["counts"]["papers"], 1)
            self.assertEqual(summary["counts"]["spectra"], 1)
            self.assertEqual(summary["counts"]["assays"], 1)
            self.assertEqual(summary["counts"]["contents"], 1)
            self.assertGreaterEqual(summary["counts"]["relations"], 4)
            with store.connect() as connection:
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM provenance WHERE paper_id IS NULL").fetchone()[0], 0)
                relation = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type='same_compound_ms_and_direct_activity'"
                ).fetchone()[0]
                self.assertEqual(relation, 1)
            self.assertEqual(store.integrity_audit()["status"], "pass")

    def test_review_updates_admission_without_changing_source_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = EvidenceStore(root / "evidence.sqlite")
            ms, activity, content = self.make_inputs(root)
            store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            temporary = store.list_rows("compounds", limit=1)[0]
            store.resolve_compound_identity(
                compound_id=temporary["compound_id"], inchikey="REFJWTPEDVJJIY-UHFFFAOYSA-N",
                canonical_name="Quercetin",
            )
            assay = store.list_rows("assays", limit=1)[0]
            review_id = store.record_review(
                entity_type="assay", entity_id=assay["assay_id"], purpose="compound_model",
                decision="accepted", reviewer="test reviewer", note="source checked",
            )
            self.assertTrue(review_id)
            with store.connect() as connection:
                row = connection.execute(
                    "SELECT decision,review_id FROM admissions WHERE entity_type='assay' AND entity_id=? AND purpose='compound_model'",
                    (assay["assay_id"],),
                ).fetchone()
                self.assertEqual(row["decision"], "admitted")
                self.assertEqual(row["review_id"], review_id)

    def test_inchikey_resolution_merges_temporary_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = EvidenceStore(root / "evidence.sqlite")
            ms, activity, content = self.make_inputs(root)
            store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            temporary = store.list_rows("compounds", limit=1)[0]
            resolved = store.resolve_compound_identity(
                compound_id=temporary["compound_id"], inchikey="REFJWTPEDVJJIY-UHFFFAOYSA-N",
                canonical_name="Quercetin",
            )
            self.assertNotEqual(resolved, temporary["compound_id"])
            with store.connect() as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM compounds").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM entity_redirects").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM spectra WHERE compound_id=?", (resolved,)).fetchone()[0], 1)

    def test_model_package_exports_only_admitted_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = EvidenceStore(root / "evidence.sqlite")
            ms, activity, content = self.make_inputs(root)
            store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            temporary = store.list_rows("compounds", limit=1)[0]
            store.resolve_compound_identity(
                compound_id=temporary["compound_id"], inchikey="REFJWTPEDVJJIY-UHFFFAOYSA-N",
                canonical_name="Quercetin",
            )
            for entity_type, table, purpose in (
                ("spectrum", "spectra", "ms_library"),
                ("assay", "assays", "compound_model"),
            ):
                row = store.list_rows(table, limit=1)[0]
                store.record_review(
                    entity_type=entity_type, entity_id=row[f"{entity_type}_id"], purpose=purpose,
                    decision="accepted", reviewer="test reviewer", note="source checked",
                )
            manifest = export_model_package(store, root / "package")
            self.assertEqual(manifest["status"], "complete_model_package")
            self.assertEqual(manifest["counts"]["compound_activity"], 1)
            self.assertEqual(manifest["counts"]["spectra"], 1)
            self.assertTrue((root / "package" / "spectra.mgf").is_file())
            self.assertTrue((root / "package" / "splits.csv").is_file())

    def test_unresolved_compound_activity_stays_on_hold(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = EvidenceStore(root / "evidence.sqlite")
            ms, activity, content = self.make_inputs(root)
            store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            with store.connect() as connection:
                row = connection.execute(
                    "SELECT decision,block_reason FROM admissions WHERE purpose='compound_model'"
                ).fetchone()
            self.assertEqual(row["decision"], "hold")
            self.assertIn("inchikey", row["block_reason"])
            assay = store.list_rows("assays", limit=1)[0]
            with self.assertRaisesRegex(ValueError, "missing_inchikey"):
                store.record_review(
                    entity_type="assay", entity_id=assay["assay_id"], purpose="compound_model",
                    decision="accepted", reviewer="test reviewer",
                )

    def test_source_record_ids_preserve_multiple_cells_from_one_table_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            activity = root / "activity.csv"
            content = root / "content.csv"
            write_csv(activity, [
                {"doi": "10.1000/cells", "assay_id": "assay_a", "table_id": "T1", "table_row_index": "1",
                 "table_column_index": "2", "activity_object": "sample", "activity_subject": "extract A",
                 "endpoint": "dpph", "activity_value": "1"},
                {"doi": "10.1000/cells", "assay_id": "assay_b", "table_id": "T1", "table_row_index": "1",
                 "table_column_index": "3", "activity_object": "sample", "activity_subject": "extract A",
                 "endpoint": "abts", "activity_value": "2"},
            ])
            write_csv(content, [
                {"doi": "10.1000/cells", "content_id": "content_a", "table_id": "T2", "table_row_index": "1",
                 "table_column_index": "2", "sample_label": "extract A", "analyte_name": "TPC",
                 "content_metric": "aggregate_content", "content_value": "3"},
                {"doi": "10.1000/cells", "content_id": "content_b", "table_id": "T2", "table_row_index": "1",
                 "table_column_index": "3", "sample_label": "extract A", "analyte_name": "TFC",
                 "content_metric": "aggregate_content", "content_value": "4"},
            ])
            store = EvidenceStore(root / "evidence.sqlite")
            store.import_csv_evidence(activity_path=activity, content_path=content)
            self.assertEqual(store.summary()["counts"]["assays"], 2)
            self.assertEqual(store.summary()["counts"]["contents"], 2)

    def test_backup_restore_releases_windows_database_handles(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = EvidenceStore(root / "evidence.sqlite")
            ms, activity, content = self.make_inputs(root)
            store.import_csv_evidence(ms_path=ms, activity_path=activity, content_path=content)
            backup = store.backup("test")
            self.assertIsNotNone(backup)
            with store.transaction() as connection:
                connection.execute("DELETE FROM relations")
            store.restore(backup)
            self.assertGreater(store.summary()["counts"]["relations"], 0)
            self.assertFalse(Path(str(store.path) + "-wal").exists())

    def test_food_chemistry_local_package_blocks_missing_supplement(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            article = root / "article.html"
            article.write_text(
                "<html><body>doi:10.1016/j.foodchem.2026.1 Methods Results LC-MS/MS Table S1 supplementary</body></html>",
                encoding="utf-8",
            )
            repository = LocalFulltextRepository(root / "vault")
            blocked = repository.ingest(article, journal="Food Chemistry")
            self.assertEqual(blocked.status, "blocked_incomplete_fulltext")
            supplement = root / "table_s1.csv"
            supplement.write_text("compound,ms2\nquercetin,151\n", encoding="utf-8")
            ready = repository.ingest(article, supplements=[supplement], journal="Food Chemistry")
            self.assertEqual(ready.status, "ready_for_extraction")
            metadata = json.loads(ready.metadata_path.read_text(encoding="utf-8"))
            self.assertEqual(metadata["adapter"], "elsevier_sciencedirect_local_fulltext_v1")
            self.assertFalse(metadata["redistribution_allowed"])


if __name__ == "__main__":
    unittest.main()
