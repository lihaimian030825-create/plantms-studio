from __future__ import annotations
import csv
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'skill/scripts'))
import run_group_ms_screening as group
from literature_screening_policy import literature_gate_reason
from plantms_agent import berry_discovery
from plantms_agent.literature_review_export import export_review_package


class ReleaseTests(unittest.TestCase):
    def test_default_library_reconciles_and_legacy_is_unchanged(self):
        directory = ROOT / 'skill/resources/literature_ms_evidence_v4'
        manifest = json.loads((directory / 'library_manifest.json').read_text())
        refs, sources = group.load_references([], [directory / 'literature_ms_evidence.csv'])
        self.assertEqual(len(refs), 403)
        # Active matching CSV is now cleaned; historical exclusions live in
        # the recoverable maintenance snapshot, not the current library.
        self.assertEqual(sources[0]['input_rows'], 403)
        self.assertEqual(len(sources[0]['excluded_rows']), 0)
        self.assertEqual(manifest['input_rows'], 403)
        self.assertEqual(manifest['review_required_rows'], 0)
        self.assertEqual(hashlib.sha256((ROOT / 'skill/resources/literature_ms_evidence_v3/literature_ms_evidence.csv').read_bytes()).hexdigest(), manifest['original_sha256'])
        self.assertFalse(any(ref['precursor_mass_role'] == 'confirmed_exact_column_selected_instead_of_measured' for ref in refs))

    def test_gate_fails_closed_for_unreviewed_or_conflicting_metadata(self):
        self.assertTrue(literature_gate_reason({'precursor_mz': '300', 'fragments': '100;150'}))
        row = {'screening_eligible': 'true', 'evidence_review_status': 'source_checked_screening', 'precursor_mass_role': 'explicit_observed_column', 'fragment_semantics': 'product_ion_column', **{key: 'synthetic' for key in ('source_id', 'doi', 'source_location', 'xml_sha256', 'library_version', 'review_record_sha256')}}
        self.assertFalse(literature_gate_reason(row))
        row['fragment_semantics'] = 'neutral_loss_or_product_mass_unresolved'
        self.assertTrue(literature_gate_reason(row))

    def test_matched_metadata_and_export_keep_every_candidate_and_pair(self):
        feature = {'feature_id': 'F1', 'feature_mz': '300.0009', 'feature_rt': '2', 'mgf_link_status': 'linked_ms2', 'top_ms2_fragments': '100:1000;150:500'}
        reference = {'precursor_mz': 300., 'fragment_masses': [100.01, 150.01], 'compound_name': '=external text <script>', 'polarity': 'POS', 'match_source': 'literature', 'reference_id': 'synthetic', 'reference_file': 'synthetic.csv', 'reference_sha256': 'synthetic', 'source_location': 'Table 2 row 3', 'doi': '10.0000/fixture', 'article_title': 'Synthetic paper', 'library_version': 'synthetic', 'precursor_mass_role': 'explicit_observed_column', 'evidence_review_status': 'source_checked_screening'}
        rows = group.match_rows([feature], [reference], 10, .06, 'POS')[0]
        self.assertEqual(rows[0]['article_title'], 'Synthetic paper')
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / 'results.csv'
            group.write_csv(source, rows)
            result = export_review_package(source, directory / 'export', sample_name='synthetic only')
            # Reader only: validate native XLSX types, rows and formula injection.
            from openpyxl import load_workbook
            workbook = load_workbook(result['workbook'], data_only=False)
            self.assertEqual(workbook.sheetnames, ['可回查候选','候选汇总', '逐碎片匹配', '文献来源与疑点', '参数与版本', '按峰汇总','质量未通过'])
            self.assertEqual(workbook['可回查候选'].max_row,1)  # Legacy evidence stays in audit, never auto-promoted.
            self.assertEqual(workbook['逐碎片匹配'].max_row, 3)
            self.assertEqual(workbook['候选汇总']['D2'].data_type, 's')
            self.assertEqual(workbook['候选汇总']['F2'].data_type, 'n')
            self.assertEqual(workbook['候选汇总'].freeze_panes, 'A2')
            self.assertIn('&lt;script&gt;', Path(result['report']).read_text(encoding='utf-8'))
            self.assertEqual(result['fragment_rows'], 2)
            with self.assertRaises(FileExistsError):
                export_review_package(source, directory / 'export')

    def test_captcha_stops_that_provider_without_retry(self):
        with mock.patch.object(berry_discovery, 'fetch_metadata', side_effect=berry_discovery.HumanActionRequired('synthetic CAPTCHA')) as fetch, mock.patch.object(berry_discovery.time, 'sleep'):
            rows, queries, errors = berry_discovery.discover('Europe PMC')
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(rows, [])
        self.assertEqual(errors[0]['status'], 'paused_human_action_required')

    def test_discovery_deduplicates_doi_not_counted_as_ms_evidence(self):
        row = {'record_id': 'id', 'doi': '10.0000/fixture', 'title': 'Synthetic', 'species': '蓝莓', 'query_species': 'blueberry', 'providers': 'Europe PMC', 'abstract': '', 'pmcid': ''}
        second = {**row, 'providers': 'Crossref', 'species': '树莓', 'query_species': 'raspberry'}
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(berry_discovery, 'discover', side_effect=[([row], [], []), ([second], [], [])]):
            payload = berry_discovery.discover_berries(Path(temp) / 'queue.json')
        self.assertEqual(payload['candidate_count'], 1)
        self.assertEqual(payload['new_ms_evidence_rows'], 0)
        self.assertEqual(payload['fulltext_downloads'], 0)
        self.assertIn('树莓', payload['records'][0]['species'])


if __name__ == '__main__':
    unittest.main()
