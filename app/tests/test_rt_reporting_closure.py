"""Reproductions of neighbour-apex substitution and unsafe result admission."""
import csv
import json
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'skill/scripts'))
from review_group_evidence import bounded_eic_score, verify_feature_links
from reporting_contract import POLICY_VERSION, annotate_reporting, is_retraceable
from plantms_agent.literature_review_export import export_review_package


class ReportingClosureTests(unittest.TestCase):
    def row(self,**changes):
        r=dict(candidate_id='C1',feature_id='F1',candidate_name='fixture A',
          reporting_policy_version=POLICY_VERSION,quality_status='pass',eic_apex_verified='yes',
          feature_rt_start_min='0',feature_rt_end_min='1',rt_min='.5',eic_apex_rt_min='.5',
          ms2_rt_min='.51',mgf_link_status='linked_ms2',ms2_scan_id='sample=1 period=1 cycle=2 experiment=3',
          traceability_status='linked_to_validated_conversion',raw_file='sample.wiff',raw_file_sha256='a'*64,
          mzml_file='sample.mzML',ms2_supported_fragment_count='2',reference_fragment_count='2',
          ms2_matched_count='2',ms1_error_ppm='1',ms2_error_mean_abs_da='.001',
          screening_status='group_ms1_adaptive_fragment_screening_only',required_fragment_matches='2',
          fragment_match_summary='2/2',fragment_evidence_level='multiple_fragment_support',
          ms2_pairs_json=json.dumps([dict(observed_mz=100,reference_mz=100,error_da=0,error_ppm=0),
                                    dict(observed_mz=150,reference_mz=150,error_da=0,error_ppm=0)]))
        r.update(changes);return r

    def test_stronger_neighbour_never_substitutes_current_apex(self):
        values=[0,1,5,20,50,100,50,20,5,1,0,10,100,1000,100,10,0]
        r=bounded_eic_score(list(range(len(values))),values,5/60,0,10/60,5/60)
        self.assertEqual(r['quality_status'],'pass')
        self.assertEqual(r['eic_apex_rt_min'],5/60)
        self.assertEqual(r['eic_context_max_rt_min'],13/60)
        self.assertEqual(r['eic_context_max_outside_boundary'],'yes')

    def test_empty_or_noisy_peak_never_exports_expected_rt_as_measured_apex(self):
        for values in [[],[0]*11,[100]*11]:
            r=bounded_eic_score(list(range(len(values))),values,5/60,0,10/60)
            self.assertEqual(r['eic_apex_rt_min'],'')
            self.assertEqual(r['eic_apex_verified'],'no')

    def test_ms2_inside_wide_boundary_but_off_actual_peak_is_review(self):
        v=[0,1,5,20,50,100,50,20,5,1,0]
        r=bounded_eic_score(list(range(11)),v,5/60,0,10/60,0.)
        self.assertIn('ms2_outside_eic_peak_core',r['quality_flags'])
        self.assertEqual(r['eic_apex_rt_min'],'')

    def test_full_feature_quality_route_also_respects_measured_hull(self):
        from types import SimpleNamespace
        import numpy as np
        from extract_openms_feature_table import feature_eic_score
        box=SimpleNamespace(minPosition=lambda:[0,299.99],maxPosition=lambda:[10,300.01])
        feature=SimpleNamespace(getRT=lambda:5.,getWidth=lambda:20.,getMZ=lambda:300.,
            getConvexHulls=lambda:[1],getConvexHull=lambda:SimpleNamespace(getBoundingBox=lambda:box))
        values=[0,1,5,20,50,100,50,20,5,1,0,10,100,1000,100,10,0]
        cache=[(float(i),np.array([300.]),np.array([v])) for i,v in enumerate(values)]
        result=feature_eic_score(feature,cache,mass_error_ppm=10,mz_abs_tolerance=0,
            min_points=5,min_snr=3.)
        self.assertEqual(result['apex_rt_seconds'],5.)

    def test_false_eligible_flag_does_not_bypass_evidence_or_single_fragment_rule(self):
        self.assertTrue(is_retraceable(self.row()))
        for change in [dict(quality_status='review'),dict(eic_apex_rt_min='2'),
                       dict(ms2_supported_fragment_count='1'),dict(reference_fragment_count='1'),
                       dict(raw_file_sha256=''),dict(ms2_scan_id=''),dict(eic_apex_verified='no'),
                       dict(reporting_policy_version='legacy'),dict(manual_review_decision='exclude'),
                       dict(manual_review_decision='excluded')]:
            self.assertFalse(is_retraceable(self.row(reporting_status='retraceable_peak_tentative_annotation',**change)))

    def test_competing_names_remain_tentative_even_after_manual_acceptance(self):
        a=self.row(manual_review_decision='accept');b=self.row(candidate_id='C2',candidate_name='fixture B')
        annotate_reporting([a,b])
        self.assertEqual(a['competing_candidate_count'],2)
        self.assertEqual(a['annotation_status'],'competing_tentative_candidates')
        self.assertEqual(a['exact_identity_confirmed'],'no')

    def test_same_counts_stale_fragment_table_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'a.mgf'
            p.write_text('BEGIN IONS\nTITLE=scan1\nPEPMASS=300\nRTINSECONDS=60\n100 10\n150 20\nEND IONS\n')
            f={'F1':dict(ms2_scan_id='scan1',ms2_rt_min='1',ms2_precursor_mz='300',all_ms2_fragments='100:10;150:20')}
            metadata={'scan1':dict(rt_min=1,precursor_mz=300)}
            verify_feature_links(f,p,metadata)
            f['F1']['all_ms2_fragments']='101:10;151:20'
            with self.assertRaisesRegex(ValueError,'stale_feature_ms2_link_fragments'):
                verify_feature_links(f,p,metadata)

    def test_group_result_fields_reach_reference_and_full_sample_spectrum(self):
        from plantms_agent.result_workbench_widgets import ms2_display_spectra,literature_precursor_difference
        row=dict(precursor_mz='300.001',reference_precursor_mz='300',
            all_ms2_fragments='100:100;150:1;200:50',top_ms2_fragments='100:100;200:50',
            reference_fragments='100;150;200')
        observed,reference=ms2_display_spectra(row)
        self.assertEqual([m for m,i in observed],[100,150,200])
        self.assertEqual([m for m,i in reference],[100,150,200])
        self.assertAlmostEqual(literature_precursor_difference(row)['ppm_difference'],10/3)

    def test_export_keeps_audit_rows_but_first_sheet_only_retraceable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'input.csv';rows=[self.row(),self.row(candidate_id='C2',feature_id='F2',quality_status='fail',eic_apex_rt_min='2')]
            with p.open('w',encoding='utf-8',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
            before=p.read_bytes();result=export_review_package(p,Path(tmp)/'export')
            self.assertEqual(p.read_bytes(),before)
            self.assertEqual(result['candidate_rows'],2)
            self.assertEqual(result['retraceable_candidate_rows'],1)
            with zipfile.ZipFile(result['workbook']) as z:
                wb=ET.fromstring(z.read('xl/workbook.xml'));ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                self.assertEqual(wb.find('s:sheets',ns)[0].get('name'),'可回查候选')
                main=z.read('xl/worksheets/sheet1.xml').decode()
                self.assertIn('原始MS2扫描ID',main)
                self.assertNotIn('>C2<',main)
                self.assertIn('legacy_out_of_boundary_apex_suppressed',z.read('xl/worksheets/sheet2.xml').decode())


if __name__=='__main__':unittest.main()
