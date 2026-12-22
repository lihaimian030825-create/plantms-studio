"""Synthetic adaptive-rule regressions, not chemical identity validation."""
import csv
import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'skill/scripts'))
import run_group_ms_screening as group
from literature_screening_policy import required_fragment_matches
from plantms_agent.literature_review_export import export_review_package, validate_adaptive_row
from plantms_agent.analysis_form import route_summary


class AdaptiveFragmentTests(unittest.TestCase):
    def feature(self, products='100:10', **extra):
        return dict(feature_id='F1', feature_mz='300', mgf_link_status='linked_ms2',
                    all_ms2_fragments=products, polarity='POS', **extra)

    def reference(self, products=(100.,), **extra):
        row = dict(precursor_mz=300., fragment_masses=list(products), compound_name='fixture',
                   polarity='POS', match_source='public', reference_id='fixture',
                   reference_file='fixture.mgf', reference_sha256='synthetic', source_location='fixture')
        row.update(extra)
        return row

    def match(self, feature, references):
        return group.match_rows([feature], references, 10., .06, 'POS')[0]

    def test_thresholds_zero_one_two_many(self):
        self.assertEqual([required_fragment_matches(n) for n in (0, 1, 2, 5)], [None, 1, 2, 2])

    def test_single_reference_single_observed_pass_with_weak_label(self):
        row = self.match(self.feature(), [self.reference()])[0]
        self.assertEqual(row['fragment_match_summary'], '1/1')
        self.assertEqual(row['required_fragment_matches'], 1)
        self.assertEqual(row['fragment_evidence_level'], 'single_fragment_support')
        self.assertIn('single_fragment_support_not_unique_identity', row['review_flags'])
        validate_adaptive_row(row)

    def test_multi_reference_only_one_match_fails(self):
        self.assertEqual(self.match(self.feature(), [self.reference((100., 150.))]), [])

    def test_two_matches_in_five_pass_and_unmatched_products_retained(self):
        row = self.match(self.feature('100:1;150:1'), [self.reference((100., 150., 175., 200., 250.))])[0]
        self.assertEqual(row['fragment_match_summary'], '2/5')
        self.assertEqual(row['fragment_evidence_label'], '多碎片支持')
        self.assertEqual(row['unmatched_reference_fragments'], '175.000000; 200.000000; 250.000000')

    def test_repeated_and_precursor_peaks_never_count_as_two(self):
        row = self.match(self.feature('100:1;100:2;300:999'), [self.reference((100., 100., 300.))])[0]
        self.assertEqual(row['fragment_match_summary'], '1/1')
        self.assertEqual(self.match(self.feature('100:1;100:2;300:999'), [self.reference((100., 150.))]), [])

    def test_reported_count_mismatch_does_not_relax_to_single(self):
        for raw in ('2', '1.5', 'nan', '-1', 'invalid'):
            self.assertEqual(self.match(self.feature(), [self.reference(source_independent_fragment_count=raw)]), [])

    def test_empty_full_spectrum_and_parent_only_do_not_pass(self):
        self.assertEqual(self.match(self.feature('', top_ms2_fragments='100:1'), [self.reference()]), [])
        self.assertEqual(self.match(self.feature('300:1'), [self.reference()]), [])
        self.assertEqual(self.match(self.feature(), [self.reference(())]), [])

    def test_adaptive_does_not_relax_precursor_polarity_or_link(self):
        for feature in (self.feature(feature_mz_override='unused'),):
            feature['feature_mz'] = '300.004'
            self.assertEqual(self.match(feature, [self.reference()]), [])
        for status in ('weak_ms2_link', 'ambiguous_ms2_link', 'no_ms2_link'):
            feature = self.feature()
            feature['mgf_link_status'] = status
            self.assertEqual(self.match(feature, [self.reference()]), [])
        self.assertEqual(self.match(self.feature(), [self.reference(polarity='NEG')]), [])

    def test_unsorted_references_and_multi_before_single_not_coverage_score(self):
        refs = [self.reference((100.,), reference_id='one', precursor_mz=300.001),
                self.reference((100., 150., 200.), reference_id='three'),
                self.reference((100., 150.), reference_id='two', precursor_mz=299.999)]
        rows = self.match(self.feature('100:1;150:1;200:1'), refs)
        self.assertEqual([r['ms2_matched_count'] for r in rows], [3, 2, 1])

    def test_source_gate_and_duplicate_library_file_still_enforced(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'evidence.csv'
            row = dict(source_id='synthetic', precursor_mz='300', fragments='100',
                       screening_eligible='false', screening_exclusion_reason='source_not_reviewed')
            with path.open('w', newline='', encoding='utf-8') as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader(); writer.writerow(row)
            (path.parent / 'library_manifest.json').write_text(json.dumps({'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}))
            refs, sources = group.load_references([], [path, path])
            self.assertEqual(refs, [])
            self.assertEqual(len(sources), 1)
            self.assertEqual(sources[0]['excluded_rows'][0]['reason'], 'source_not_reviewed')

    def test_export_both_levels_new_columns_safe_text_and_no_overwrite(self):
        rows = self.match(self.feature('100:1;150:1'), [self.reference(), self.reference((100., 150.), reference_id='two')])
        rows[0]['candidate_name'] = '=NOT_A_FORMULA <script>'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); path = root / 'results.csv'
            group.write_csv(path, rows)
            result = export_review_package(path, root / 'exports')
            self.assertEqual(result['candidate_rows'], 2)
            text = Path(result['report']).read_text(encoding='utf-8')
            self.assertIn('单碎片支持', text); self.assertIn('多碎片支持', text)
            self.assertIn('非置信度', text); self.assertNotIn('<script>', text)
            with zipfile.ZipFile(result['workbook']) as archive:
                xml = archive.read('xl/worksheets/sheet1.xml').decode()
                self.assertIn('参考有效碎片数', xml); self.assertNotIn('<f>', xml)
            with self.assertRaises(FileExistsError): export_review_package(path, root / 'exports')

    def test_export_refuses_corrupt_counts_and_duplicate_pairs(self):
        row = self.match(self.feature(), [self.reference()])[0]
        for update in ({'reference_fragment_count': 2}, {'fragment_evidence_level': 'multiple_fragment_support'},
                       {'ms2_pairs_json': '[]'}, {'fragment_match_summary': '100%'}):
            with self.assertRaises(ValueError): validate_adaptive_row({**row, **update})

    def test_form_describes_same_adaptive_rule(self):
        title, text = route_summary({'analysis_profile': 'group_ms_match', 'ms_match_sources': 'literature'})
        self.assertIn('参考只有1个', text); self.assertIn('至少匹配2个', text)

    def test_gui_filter_accepts_single_without_mislabelling_legacy_two(self):
        from plantms_agent import desktop_fluent_app as ui
        row = self.match(self.feature(), [self.reference()])[0]
        self.assertTrue(ui._result_filter_accepts(row,'课题组 MS1+MS2 统一筛查'))
        self.assertTrue(ui._result_filter_accepts(row,'单碎片支持'))
        self.assertFalse(ui._result_filter_accepts(row,'课题组 MS1+≥2 MS2 筛查'))
        self.assertFalse(ui._result_filter_accepts(row,'多碎片支持'))
        self.assertTrue(ui._result_candidate_name(row).startswith('候选：'))

    def test_advanced_uses_same_exact_pairing_not_lossy_greedy_assignment(self):
        import match_feature_literature_ms_evidence as advanced
        self.assertEqual(len(advanced.match_fragments([100., 100.05], [100.03, 100.10], .06)), 2)
        self.assertEqual(len(advanced.match_fragments_by_mode([100., 100.05], [100.03, 100.10], mode='da', tolerance_da=.06, decimal_places=3)), 2)

    def test_advanced_single_fragment_support_is_never_strong_identity(self):
        import match_feature_literature_ms_evidence as advanced
        feature = {'precursor_mz':'300', 'ion_mode':'POS', 'top_ms2_fragments':'100', 'same_peak_status':'strict_ms1_ms2_same_peak_pass'}
        evidence = {'precursor_mz':'300', 'ion_mode':'POS', 'diagnostic_ms2':'100', 'doi':'10.0000/fixture', 'precursor_precision_class':'high_precision'}
        match = advanced.score_match(feature,evidence,precursor_ppm=10,precursor_floor_da=0,fragment_tolerance_da=.06)
        self.assertTrue(match['adaptive_fragment_rule_pass'])
        self.assertEqual(match['fragment_evidence_level'], 'single_fragment_support')
        self.assertEqual(match['status'], 'partial_literature_ms_match')

    def test_frozen_worker_links_and_matches_single_fragment_end_to_end(self):
        import test_group_ms_routes as fixtures
        case = fixtures.GroupRouteIntegrationTests()
        case.setUp()
        try:
            case.mgf.write_text('BEGIN IONS\nTITLE=query\nSCANS=1\nPEPMASS=300\nRTINSECONDS=60\n100 1000\nEND IONS\n')
            case.public.write_text('BEGIN IONS\nNAME=single\nPEPMASS=300\nIONMODE=Positive\n100.01 100\nEND IONS\n')
            manifest = case.execute('public')
            self.assertEqual(manifest['match_rows'], 1)
            self.assertEqual(manifest['rule']['required_matched_fragments'], 'min(2, reference_fragment_count)')
            self.assertEqual(manifest['fragment_evidence_counts']['single_fragment_support'], 1)
            self.assertFalse(manifest['exact_identity_confirmed'])
            self.assertEqual(group.read_csv(case.output / 'group_ms_matches.csv')[0]['fragment_match_summary'], '1/1')
        finally:
            case.doCleanups()


if __name__ == '__main__': unittest.main()
