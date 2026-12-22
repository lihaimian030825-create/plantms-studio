"""Synthetic integrity boundaries and a source-bound conversion contract."""
import array
import base64
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[2] / 'skill/scripts'
sys.path.insert(0, str(SCRIPTS))
from partial_ms_conversion import (audit_mzml, cycle_key, exclusion_plan, index_intervals,
                                   verify_retained, split_gap_features, conversion_context, sha)
from plantms_agent.domain.sample_request import SampleRequest
from plantms_agent.analysis_form import route_summary
from plantms_agent.literature_review_export import export_review_package
from plantms_agent.application.library_rematch_service import LibraryRematchService


def spectrum(index, cycle, level=1, reasons=None):
    return dict(index=index, cycle=(1, 1, cycle), native_id=f'sample=1 period=1 cycle={cycle} experiment={level}',
                ms_level=level, polarity='NEG', rt_min=float(cycle), centroid=False, reasons=reasons or [])


class PartialConversionTests(unittest.TestCase):
    def inventory(self):
        rows = [spectrum(i * 2 + level - 1, i + 1, level) for i in range(200) for level in (1, 2)]
        return dict(spectra=rows)

    def test_default_and_false_string_do_not_enable_partial(self):
        payload = dict(plant='berry', plant_part='fruit', flower_state='unknown', polarity='NEG',
                       raw_file='a.wiff', raw_scan_file='a.wiff.scan', analysis_dir='new',
                       analysis_profile='group_ms_match', run_mode='final_pipeline')
        self.assertFalse(SampleRequest.from_dict(payload).allow_partial_conversion)
        self.assertFalse(SampleRequest.from_dict({**payload, 'allow_partial_conversion':'false'}).allow_partial_conversion)
        self.assertTrue(SampleRequest.from_dict({**payload, 'allow_partial_conversion':'true'}).allow_partial_conversion)

    def test_bad_ms2_excludes_entire_cycle_including_ms1(self):
        data = self.inventory()
        data['spectra'][3]['reasons'] = ['mz_outside_window']
        plan = exclusion_plan(data)
        self.assertEqual([r['index'] for r in plan['excluded']], [2, 3])
        self.assertEqual(plan['excluded_cycles'], 1)
        self.assertEqual(plan['retained_spectra'] + plan['excluded_spectra'], 400)
        self.assertNotIn('2-3', plan['keep_index_filter'])

    def test_orphan_ms2_cycle_is_explicitly_excluded(self):
        data = self.inventory()
        data['spectra'].append(spectrum(400, 201, 2))
        plan = exclusion_plan(data)
        self.assertEqual(plan['excluded_spectra'], 1)
        self.assertIn('cycle_without_survey_scan', plan['excluded'][0]['reasons'])

    def test_more_than_one_percent_is_blocked(self):
        data = self.inventory()
        for i in (0, 2, 4):
            data['spectra'][i]['reasons'] = ['bad']
        with self.assertRaisesRegex(ValueError, 'exclusions_exceed'):
            exclusion_plan(data)

    def test_clean_acquisition_is_not_labelled_partial(self):
        self.assertFalse(exclusion_plan(self.inventory())['partial_data'])

    def test_native_id_parser_does_not_confuse_cycle_and_index(self):
        self.assertEqual(cycle_key('sample=1 period=2 cycle=99 experiment=11'), (1,2,99))
        with self.assertRaises(ValueError):
            cycle_key('scan=99')
        self.assertEqual(index_intervals([0,1,4,7,8]), '0-1 4 7-8')

    def test_changed_id_or_dropped_retained_scan_is_blocked(self):
        plan = exclusion_plan(self.inventory())
        rows = copy.deepcopy(plan['retained'])
        for row in rows:
            row['centroid'] = True
        verify_retained({'spectra': rows}, plan)
        with self.assertRaises(ValueError):
            verify_retained({'spectra': rows[:-1]}, plan)
        rows[0]['native_id'] = 'changed'
        with self.assertRaisesRegex(ValueError, 'identity'):
            verify_retained({'spectra': rows}, plan)

    def test_profile_never_passes_centroid_verification(self):
        plan = exclusion_plan(self.inventory())
        with self.assertRaisesRegex(ValueError, 'invalid'):
            verify_retained({'spectra': plan['retained']}, plan)

    def test_gap_crossing_feature_is_excluded_even_apex_outside(self):
        features = [dict(feature_id='cross', rt_start_min='1', rt_end_min='3', rt_min='1.1'),
                    dict(feature_id='safe', rt_start_min='3', rt_end_min='4'),
                    dict(feature_id='unknown', rt_min='1')]
        kept, excluded = split_gap_features(features, [dict(start_min=2., end_min=2.01)])
        self.assertEqual([r['feature_id'] for r in kept], ['safe'])
        self.assertEqual(len(excluded), 2)

    def test_source_bound_manifest_rejects_changed_mgf(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            mzml, mgf, receipt = [root / name for name in ('a.mzML', 'a.mgf', 'manifest.json')]
            mzml.write_bytes(b'fixture'); mgf.write_bytes(b'fixture')
            plan = exclusion_plan(self.inventory())
            payload = {**plan, 'retained_array_verification':'passed', 'source_hashes_unchanged':True,
                       'outputs':dict(mzml=str(mzml),mgf_ms2=str(mgf)),
                       'output_sha256':{str(mzml):sha(mzml),str(mgf):sha(mgf)}}
            receipt.write_text(json.dumps(payload))
            self.assertFalse(conversion_context(receipt,mzml,mgf)['partial_data'])
            mgf.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'binding'):
                conversion_context(receipt,mzml,mgf)

    def test_full_xml_parse_does_not_accept_truncated_container(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'a.mzML'
            path.write_text('<mzML xmlns="http://psi.hupo.org/ms/mzml"><run><spectrumList count="1">')
            with self.assertRaises(Exception):
                audit_mzml(path)

    def test_array_audit_keeps_all_issues_and_does_not_sort_bad_values(self):
        def encoded(values):
            return base64.b64encode(array.array('d', values).tobytes()).decode()
        parts = ['<mzML xmlns="http://psi.hupo.org/ms/mzml"><run><spectrumList count="52">']
        for index in range(52):
            level = 1 if index % 2 == 0 else 2
            mz = [150., 100.] if index < 50 else [100., 150.]
            parts.append(f'<spectrum index="{index}" id="sample=1 period=1 cycle={index//2+1} experiment={level}" defaultArrayLength="2">'
                         f'<cvParam accession="MS:1000511" value="{level}"/><cvParam accession="MS:1000129"/><cvParam accession="MS:1000744" value="300"/>'
                         '<cvParam accession="MS:1000127"/><scanList><scan><cvParam accession="MS:1000016" value="1" unitAccession="UO:0000031"/>'
                         '<scanWindowList><scanWindow><cvParam accession="MS:1000501" value="50"/><cvParam accession="MS:1000500" value="2000"/></scanWindow></scanWindowList></scan></scanList>'
                         f'<binaryDataArrayList><binaryDataArray><cvParam accession="MS:1000514"/><cvParam accession="MS:1000523"/><cvParam accession="MS:1000576"/><binary>{encoded(mz)}</binary></binaryDataArray>'
                         f'<binaryDataArray><cvParam accession="MS:1000515"/><cvParam accession="MS:1000523"/><cvParam accession="MS:1000576"/><binary>{encoded([10.,20.])}</binary></binaryDataArray></binaryDataArrayList></spectrum>')
        parts.append('</spectrumList></run></mzML>')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'a.mzML'
            path.write_text(''.join(parts))
            before = sha(path)
            result = audit_mzml(path, require_centroid=True)
            self.assertEqual(sum(bool(r['reasons']) for r in result['spectra']), 50)
            self.assertEqual(before, sha(path))

    def test_partial_route_summary_explicitly_states_exclusions(self):
        title, detail = route_summary(dict(run_mode='final_pipeline', analysis_profile='group_ms_match',
                                          ms_match_sources='public', allow_partial_conversion='true'))
        self.assertIn('1%', detail)
        self.assertIn('跨缺口', detail)

    def test_zero_candidate_export_still_discloses_partial_data(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            table, manifest, excluded = [root / x for x in ('matches.csv', 'manifest.json', 'excluded_scans.csv')]
            table.write_text('screening_status\n')
            excluded.write_text('native_id,ms_level,rt_min,cycle,reason\nfixture,1,1,1,bad\n')
            scope = dict(partial_data=True, excluded_spectra=1, excluded_cycles=1)
            manifest.write_text(json.dumps(dict(data_scope=scope)))
            result = export_review_package(table, root / 'export', manifest_path=manifest)
            workbook = openpyxl.load_workbook(result['workbook'], read_only=True)
            self.assertIn('排除扫描', workbook.sheetnames)
            self.assertIn('部分数据', workbook['参数与版本']['B2'].value)
            workbook.close()
            self.assertIn('部分数据分析', Path(result['report']).read_text(encoding='utf-8'))

    def test_match_only_reuse_cannot_drop_partial_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'manifest.json'
            path.write_text(json.dumps({'data_scope':{'partial_data':True}}))
            record = SimpleNamespace(status='complete', blockers=[],
                request=SimpleNamespace(run_mode='final_pipeline',analysis_profile='group_ms_match',analysis_dir=temp),
                artifacts={'final_pipeline_manifest':str(path)})
            with self.assertRaisesRegex(ValueError, '部分数据任务'):
                LibraryRematchService(None).inspect(record)


if __name__ == '__main__':
    unittest.main()
