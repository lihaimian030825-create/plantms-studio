"""Regression tests for independently reproduced input and evidence defects."""
import array
import base64
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

S=Path(__file__).resolve().parents[2]/'skill/scripts'
sys.path.insert(0,str(S))
import ms_data_validation as validation
import convert_raw_dual_route as conversion
import extract_openms_feature_table as finder
import link_feature_table_to_mgf as linkage
import run_group_ms_screening as group
from review_group_evidence import diagnostics
from optical_channel_review import review_optical, peaks
from plantms_agent.application.input_resolver import AnalysisInputResolver
from plantms_agent.application.conversion_service import ConversionService
from plantms_agent.application.report_package_service import ReportPackageService


def xml_spectrum(index,level,rt,masses=(100.,200.),polarity='NEG',native=None):
    native=native or f'sample=1 period=1 cycle=1 experiment={level}'
    def binary(kind,values):
        data=base64.b64encode(array.array('d',values).tobytes()).decode()
        return f'<binaryDataArray><cvParam accession="{kind}"/><cvParam accession="MS:1000523"/><cvParam accession="MS:1000576"/><binary>{data}</binary></binaryDataArray>'
    return f'<spectrum id="{native}" index="{index}" defaultArrayLength="{len(masses)}"><cvParam accession="MS:1000511" value="{level}"/><cvParam accession="MS:1000127"/><cvParam accession="{"MS:1000129" if polarity=="NEG" else "MS:1000130"}"/><cvParam accession="MS:1000501" value="50"/><cvParam accession="MS:1000500" value="1000"/><cvParam accession="MS:1000016" value="{rt}" unitAccession="UO:0000031"/><cvParam accession="MS:1000744" value="500"/><binaryDataArrayList>{binary("MS:1000514",masses)}{binary("MS:1000515",[100.]*len(masses))}</binaryDataArrayList></spectrum>'


class IntegrityRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def pair(self,pol='NEG'):
        mzml=self.root/'a.mzML';mgf=self.root/'a.mgf'
        mzml.write_text('<mzML xmlns="http://psi.hupo.org/ms/mzml"><run><spectrumList count="2">'+xml_spectrum(0,1,1.,polarity=pol)+xml_spectrum(1,2,1.01,polarity=pol)+'</spectrumList></run></mzML>')
        mgf.write_text('BEGIN IONS\nTITLE=sample=1 period=1 cycle=1 experiment=2\nPEPMASS=500\nRTINSECONDS=60.6\n100 100\n200 100\nEND IONS\n')
        return mzml,mgf

    def test_full_arrays_and_paired_inventory_pass(self):
        a,b=self.pair();self.assertEqual(validation.validate_pair(a,b,'NEG')['ms2_count'],1)

    def test_wrong_declared_polarity_blocks_before_analysis(self):
        a,b=self.pair()
        with self.assertRaisesRegex(ValueError,'polarity_conflicts'):validation.validate_pair(a,b,'POS')

    def test_truncated_mgf_and_empty_mzml_never_rescue_nonzero_exit(self):
        a,b=self.pair();b.write_text(b.read_text()+'BEGIN IONS\nPEPMASS=600\n')
        self.assertFalse(conversion.validate_output(b,'MGF')['output_valid'])
        self.assertEqual(conversion.reconcile_step_status({'returncode':1,'status':'failed'},b,'MGF')['status'],'failed')
        a.write_text('<indexedmzML><mzML/></indexedmzML>')
        self.assertFalse(conversion.validate_output(a,'mzML')['output_valid'])

    def test_closed_but_bad_mass_array_is_blocked(self):
        a,b=self.pair();a.write_text(a.read_text().replace(xml_spectrum(0,1,1.),xml_spectrum(0,1,1.,(100.,20000000.))))
        with self.assertRaisesRegex(ValueError,'invalid_mzml_spectra'):validation.validate_pair(a,b,'NEG')

    def test_mgf_same_counts_wrong_scan_or_rt_is_blocked(self):
        a,b=self.pair();b.write_text(b.read_text().replace('RTINSECONDS=60.6','RTINSECONDS=61.6'))
        with self.assertRaisesRegex(ValueError,'metadata_differs'):validation.validate_pair(a,b,'NEG')

    def test_high_recall_dedup_uses_requested_ppm_not_001da(self):
        feature=lambda mz:SimpleNamespace(getMZ=lambda:mz,getRT=lambda:300.)
        a,b=feature(100.),feature(100.009)
        self.assertFalse(finder.same_feature(a,b,20.,6.))
        self.assertFalse(finder.indexed_same_feature_exists(b,finder.build_feature_neighbor_index([a]),ppm=20.,rt_tolerance_seconds=6.))
        self.assertTrue(finder.same_feature(a,feature(100.001),20.,6.))

    def test_query_mgf_polarity_is_preserved(self):
        a,b=self.pair();b.write_text(b.read_text().replace('PEPMASS=500','IONMODE=NEG\nCHARGE=1-\nPEPMASS=500'))
        spectra=linkage.parse_mgf(b)
        self.assertEqual(spectra[0]['polarity'],'NEG')
        args=SimpleNamespace(ppm_tolerance=10.,mz_abs_tolerance=0.,rt_tolerance_min=.2,min_fragments=1,min_replicate_cosine=.6,sample_polarity='POS')
        r=linkage.audit_row({'feature_id':'F1','mz':'500','rt_min':'1.01','rt_start_min':'1','rt_end_min':'1.1'},0,spectra,[500.],args)
        self.assertEqual(r['mgf_link_status'],'ambiguous_ms2_link')

    def test_reuse_does_not_take_other_samples_latest_files(self):
        raw=self.root/'A.wiff';raw.write_bytes(b'a');(self.root/'B.mzML').write_text('B');(self.root/'C.mgf').write_text('C')
        req=SimpleNamespace(reuse_existing_analysis_inputs=True,raw_file=str(raw),analysis_dir=str(self.root),mzml='',mgf='')
        self.assertEqual(AnalysisInputResolver().resolve(req),{})

    def test_equal_length_new_source_replaces_old_staging(self):
        source=self.root/'source';source.mkdir();raw=source/'a.wiff';raw.write_bytes(b'NEW1');scan=self.root/'scan';scan.write_bytes(b'NEW2')
        target=self.root/'conversion/raw_staging';target.mkdir(parents=True);(target/'a.wiff').write_bytes(b'OLD1');(target/'a.wiff.scan').write_bytes(b'OLD2')
        svc=ConversionService(None,None,SimpleNamespace(emit_event=lambda *a,**kw:None))
        rec=SimpleNamespace(request=SimpleNamespace(raw_file=str(raw),raw_scan_file=str(scan)),artifacts={})
        self.assertEqual(svc.prepare_raw(rec,self.root/'conversion').read_bytes(),b'NEW1')
        self.assertEqual((target/'a.wiff.scan').read_bytes(),b'NEW2')

    def test_tiny_fragment_support_is_reviewed_not_called_quality_pass(self):
        f={'all_ms2_fragments':'100:1000;150:0.000001;200:0.000001'}
        result=diagnostics(f,[{'observed_mz':150.},{'observed_mz':200.}],2)
        self.assertEqual(result['ms2_supported_fragment_count'],0)
        self.assertTrue(result['quality_flags'])

    def test_optical_unknown_delay_never_becomes_calibrated_support(self):
        p=self.root/'uv.csv';p.write_text('rt_min,520\n0.4,0\n0.5,0\n0.6,0\n0.7,0\n0.8,0\n0.9,5\n1.0,10\n1.1,5\n1.2,0\n1.3,0\n1.4,0\n1.5,0\n1.6,0\n')
        rs=[{'feature_rt_min':'1','rt_min':'1'}]
        result=review_optical(rs,p,'520',None)
        self.assertFalse(result['delay_calibrated'])
        self.assertEqual(rs[0]['optical_review_status'],'nearby_peak_uncalibrated_review')
        review_optical(rs,p,'520',0.)
        self.assertEqual(rs[0]['optical_review_status'],'aligned_peak_support')

    def test_no_reference_detail_is_distinct_from_fragment_failure(self):
        f={'feature_id':'F','feature_mz':'667.2711684','mgf_link_status':'linked_ms2','all_ms2_fragments':'333:100'}
        rs=group.detailed_unmatched([f],[],[],[],10.,.06,'NEG')
        self.assertEqual(rs[0]['reason_detail'],'no_enabled_reference_precursor_within_ppm')

    def test_optical_negative_baseline_peak_and_gap_are_not_fabricated(self):
        values=[-10,-10,-10,-10,-10,-5,0,-5,-10,-10,-10,-10,-10]
        points=[(i*.01,v) for i,v in enumerate(values)]
        self.assertEqual(peaks(points),[(.06,0)])
        separated=[(i*.01+(1 if i>=6 else 0),v) for i,v in enumerate(values)]
        self.assertEqual(peaks(separated),[])

    def test_packaging_does_not_unlink_optical_source_already_in_final_dir(self):
        base=self.root/'analysis';pipeline=base/'group_ms_pipeline_v1';final=base/'final_outputs'
        pipeline.mkdir(parents=True);final.mkdir()
        optical=final/'optical_channels.csv';optical.write_text('rt_min,520\n1,0\n')
        for name in ['group_ms_matches.csv','final_master_evidence_table.csv','unmatched_or_unusable_features.csv']:
            (pipeline/name).write_text('feature_id\n')
        (pipeline/'08b_review_priority_queue').mkdir()
        (pipeline/'08b_review_priority_queue/review_priority_queue.csv').write_text('feature_id\n')
        (pipeline/'final_pipeline_manifest.json').write_text(json.dumps(dict(status='complete_group_ms_screening',
            group_screening_complete=True,final_reporting_allowed=False,exact_identity_confirmed=False,
            landing_blockers=[],postflight_blockers=[],optical_review={'status':'reviewed','source':str(optical)})))
        r=SimpleNamespace(status='complete',request=SimpleNamespace(analysis_profile='group_ms_match',analysis_dir=str(base)),artifacts={},blockers=[])
        ReportPackageService().collect_group_screening(r,base)
        self.assertEqual(optical.read_text(),'rt_min,520\n1,0\n')


if __name__=='__main__':unittest.main()
