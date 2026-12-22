import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'skill/scripts'))
from literature_screening_policy import COMPONENT_BINDING_FIELDS, literature_gate_reason


class NonTablePolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'source_review.json'
        self.row = {'screening_eligible': 'true', 'evidence_review_status': 'source_checked_screening',
            'source_id': 'synthetic', 'doi': '10.0000/synthetic', 'pmcid': 'synthetic',
            'compound_name': 'synthetic', 'source_location': 'synthetic spectrum',
            'xml_sha256': 'a'*64, 'library_version': 'synthetic', 'precursor_mz': '300.1234',
            'diagnostic_ms2': '100.1234;150.1234', 'polarity': 'POS', 'adduct': '[M+H]+',
            'source_component_type': 'spectrum_image',
            'precursor_mass_role': 'prose_and_spectrum_observed_precursor_source_checked',
            'fragment_semantics': 'product_peaks_in_source_checked_spectrum_image',
            'source_prose_quote': 'synthetic reported precursor 300.1234 [M+H]+',
            'source_document_path': 'synthetic.doc', 'source_document_sha256': 'b'*64,
            'source_image_path': 'synthetic.png', 'source_image_sha256': 'c'*64,
            'source_component_review_file': str(self.path)}
        self.review = {'checks': [], 'source_component_replay_verified': True,
            'row_bindings': {k: self.row.get(k, '') for k in COMPONENT_BINDING_FIELDS},
            'precursor_value': 300.1234, 'product_values': [100.1234, 150.1234]}
        self.write_review()

    def write_review(self):
        self.path.write_text(json.dumps(self.review), encoding='utf-8')
        self.row['review_record_sha256'] = hashlib.sha256(json.dumps(self.review, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def test_complete_spectrum_review_is_eligible(self):
        self.assertEqual(literature_gate_reason(self.row), '')

    def test_status_flag_without_real_review_is_rejected(self):
        self.path.unlink()
        self.assertTrue(literature_gate_reason(self.row))

    def test_edited_mass_name_product_or_source_cannot_reuse_review(self):
        for key, value in [('precursor_mz', '300.1235'), ('diagnostic_ms2', '100.1234;150.1235'),
                           ('compound_name', 'different'), ('source_image_sha256', 'd'*64)]:
            row = {**self.row, key: value}
            self.assertEqual(literature_gate_reason(row), 'literature_component_review_field_binding_mismatch')

    def test_review_digest_tamper_is_rejected(self):
        self.path.write_text('{}', encoding='utf-8')
        self.assertEqual(literature_gate_reason(self.row), 'literature_component_review_digest_mismatch')

    def test_column_semantics_cannot_be_claimed_for_spectrum(self):
        row = {**self.row, 'fragment_semantics': 'product_ion_column'}
        self.assertEqual(literature_gate_reason(row), 'literature_non_table_role_pair_conflict')

    def test_missing_source_image_digest_is_rejected(self):
        row = {**self.row, 'source_image_sha256': ''}
        self.assertTrue(literature_gate_reason(row))

    def test_reviewed_single_or_duplicate_is_one_product_not_two(self):
        for raw in ('100.1234', '100.1234;100.1234'):
            self.row['diagnostic_ms2'] = raw
            self.review['row_bindings']['diagnostic_ms2'] = raw
            self.review['product_values'] = sorted(set(float(v) for v in raw.split(';')))
            self.write_review()
            self.assertEqual(literature_gate_reason(self.row), '')
            self.row['source_independent_fragment_count'] = '2'
            self.assertEqual(literature_gate_reason(self.row), 'reference_reported_fragment_count_mismatch_requires_source_review')
            self.row.pop('source_independent_fragment_count')

    def test_higher_product_still_rejected_with_fresh_review(self):
        self.row['diagnostic_ms2'] = '100.1234;301.0'
        self.review['row_bindings']['diagnostic_ms2'] = self.row['diagnostic_ms2']
        self.review['product_values'] = [100.1234,301.]
        self.write_review()
        self.assertEqual(literature_gate_reason(self.row), 'literature_component_at_least_one_lower_product_ion_required')

    def test_source_replay_or_numeric_inconsistency_is_rejected(self):
        self.review['product_values'] = [100.1234, 150.1235]
        self.write_review()
        self.assertEqual(literature_gate_reason(self.row), 'literature_component_review_numeric_replay_mismatch')
        self.review['source_component_replay_verified'] = False
        self.write_review()
        self.assertTrue(literature_gate_reason(self.row))


if __name__ == '__main__':
    unittest.main()
