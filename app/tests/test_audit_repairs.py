import csv,json,hashlib,os,sys,tempfile,time,unittest
from pathlib import Path
from unittest import mock
from plantms_agent.manual_decisions import save_decision,read_decisions,decision_for
from plantms_agent.literature_review_export import export_review_package
from plantms_agent.analysis_form import route_summary,optical_result_summary
from plantms_agent.agent_core import PlantMSAgent
from plantms_agent.config import AppConfig
from plantms_agent.domain.sample_request import SampleRequest
from plantms_agent.domain.run_record import RunRecord
from plantms_agent.application.batch_analysis_service import BatchAnalysisService
from plantms_agent.application.cleanup_intents import save_intent,read_intents

class AuditRepairTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.path=self.root/'manual_identity_decisions.json'
        self.a=dict(feature_id='F1',candidate_id='A',candidate_name='A')
        self.b=dict(feature_id='F1',candidate_id='B',candidate_name='B')
    def test_competing_candidates_survive_reload_and_history(self):
        save_decision(self.path,'run1',self.a,'accepted','checked')
        save_decision(self.path,'run1',self.b,'excluded')
        d=read_decisions(self.path)
        self.assertEqual(decision_for(d,self.a)['decision'],'accepted')
        self.assertEqual(decision_for(d,self.b)['decision'],'excluded')
        save_decision(self.path,'run1',self.a,'excluded')
        self.assertEqual([h['decision'] for h in decision_for(read_decisions(self.path),self.a)['history']],['accepted','excluded'])
    def test_legacy_read_is_read_only_and_save_keeps_original(self):
        raw=json.dumps(dict(run_id='run1',decisions={'F1':dict(decision='accepted',candidate_id='A')})).encode()
        self.path.write_bytes(raw);d=read_decisions(self.path)
        self.assertEqual(self.path.read_bytes(),raw)
        save_decision(self.path,'run1',self.b,'excluded')
        self.assertEqual(next(self.root.glob('*.legacy-*.json')).read_bytes(),raw)
        self.assertEqual(decision_for(read_decisions(self.path),self.a)['decision'],'accepted')
    def test_corrupt_manual_file_not_overwritten_or_exported_as_blank(self):
        self.path.write_text('not json')
        with self.assertRaises(ValueError):save_decision(self.path,'run1',self.a,'accepted')
        with self.assertRaises(ValueError):export_review_package(self.root/'absent.csv',self.root/'export',decisions_path=self.path)
        self.assertEqual(self.path.read_text(),'not json')
    def test_export_carries_real_decisions_and_history(self):
        import openpyxl
        row={**self.a,'screening_status':'group_ms1_two_fragment_screening_only','ms2_matched_count':'2',
             'ms1_error_ppm':'1','ms2_error_mean_abs_da':'.01','ms2_pairs_json':'[]'}
        other={**row,**self.b};inp=self.root/'input.csv'
        with inp.open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,list(row));w.writeheader();w.writerows([row,other])
        save_decision(self.path,'run1',self.a,'accepted','note A');save_decision(self.path,'run1',self.b,'excluded')
        result=export_review_package(inp,self.root/'export',decisions_path=self.path)
        wb=openpyxl.load_workbook(result['workbook'],read_only=True,data_only=True)
        rows=list(wb['候选汇总'].values);h=rows[0];idx=h.index('人工核对结论（填写）')
        self.assertEqual([r[idx] for r in rows[1:]],['accepted','excluded'])
        self.assertIn('人工判断历史',wb.sheetnames);wb.close()
        self.assertIn('accepted',Path(result['report']).read_text(encoding='utf-8'))
    def test_optical_summary_uses_real_configuration_and_state(self):
        for mode in ['none','wiff_auto','csv']:
            text=route_summary(dict(analysis_profile='group_ms_match',optical_source_mode=mode,dad_wavelengths='280,520'))[1]
            self.assertNotIn('不执行结构预测、DAD',text)
            if mode!='none':self.assertIn('280,520',text);self.assertIn('未校准',text)
        self.assertIn('已读取',optical_result_summary(dict(optical_review=dict(status='reviewed',wavelengths_nm=[280,520]))))
    def test_old_quality_never_claimed_failed_or_passed(self):
        from plantms_agent.desktop_fluent_app import _result_filter_accepts
        row=dict(screening_status='group_ms1_two_fragment_screening_only')
        self.assertTrue(_result_filter_accepts(row,'旧版未计算质量'))
        self.assertFalse(_result_filter_accepts(row,'仅质量复核合格'))
        self.assertFalse(_result_filter_accepts({**row,'quality_status':'fail'},'旧版未计算质量'))
    def config(self):
        return AppConfig(run_root=self.root/'runs',knowledge_base_dir=self.root/'kb')
    def test_new_provenance_does_not_invent_old_version(self):
        agent=PlantMSAgent(self.config());r=agent._create_run_record(dict(plant='x',plant_part='fruit',polarity='NEG'))
        self.assertEqual(r.app_version,'0.14.41');self.assertEqual(len(r.engine_fingerprint),64)
        data=r.to_dict();data.pop('app_version');data.pop('engine_fingerprint')
        agent.state_path(r.run_id).write_text(json.dumps(data),encoding='utf-8')
        self.assertEqual(agent.load_run(r.run_id).app_version,'')
    def test_cleanup_intent_survives_fresh_read(self):
        save_intent(self.root,'r1');self.assertEqual(read_intents(self.root)['r1']['status'],'pending')
        save_intent(self.root,'r1','review_required');self.assertEqual(read_intents(self.root)['r1']['status'],'review_required')
    @unittest.skipUnless(os.name=='nt','Native compression requires Windows')
    def test_retained_compression_keeps_bytes_and_ignores_source_files(self):
        from plantms_agent.application.retained_storage import compress_report_tables
        table=self.root/'group_ms_matches.csv';table.write_bytes(b'F1,100.1,source,review\n'*70000)
        raw=self.root/'original.wiff';raw.write_bytes(b'original instrument bytes')
        before=hashlib.sha256(table.read_bytes()).hexdigest();raw_stat=raw.stat()
        result=compress_report_tables(self.root)
        self.assertEqual(hashlib.sha256(table.read_bytes()).hexdigest(),before)
        self.assertEqual(raw.read_bytes(),b'original instrument bytes');self.assertEqual(raw.stat().st_mtime_ns,raw_stat.st_mtime_ns)
        self.assertEqual(result['status'],'complete');self.assertGreater(result['saved_bytes'],0)
    def payload(self):
        raw=self.root/'a.wiff';raw.write_bytes(b'synthetic');scan=self.root/'a.wiff.scan';scan.write_bytes(b'synthetic')
        return dict(plant='test',plant_part='fruit',flower_state='unknown',polarity='NEG',analysis_profile='group_ms_match',
                    raw_file=str(raw),raw_scan_file=str(scan),ms_match_sources='public,literature')
    def test_queue_pause_persisted_and_corrected_retry_keeps_original(self):
        agent=PlantMSAgent(self.config());q=BatchAnalysisService(agent);q.create([self.payload()]);q.paused=False
        second=BatchAnalysisService(agent);second.batch_id=q.batch_id;self.assertFalse(second.paused)
        second.paused=True;self.assertTrue(q.paused)
        q.edit_or_retry(0,dict(plant='corrected'));self.assertEqual(q.load()['items'][0]['payload']['plant'],'corrected')
        b=q.load();b['items'][0].update(status='failed',run_id='oldrun');q._save(b)
        q.edit_or_retry(0,dict(plant='retry species'))
        b=q.load();self.assertEqual(b['items'][0]['payload']['plant'],'corrected')
        self.assertEqual(b['items'][1]['retry_of'],'oldrun');self.assertEqual(b['items'][1]['payload']['plant'],'retry species')
    def test_stop_owns_process_and_never_finishes_as_complete(self):
        agent=PlantMSAgent(self.config());r=agent._create_run_record(dict(plant='x',plant_part='fruit',polarity='NEG'))
        marker=self.root/'started';content="import pathlib,time; pathlib.Path(r'"+str(marker)+"').write_text('started'); time.sleep(20)"
        def execute(run_id):
            record=agent.load_run(run_id);agent._set_status(record,'running','synthetic lifecycle test')
            agent.command_service.run(record,[sys.executable,'-c',content],'synthetic')
        agent._execute_run_locked=execute;agent._start_execution(r.run_id,True)
        until=time.monotonic()+10
        while not marker.exists() and time.monotonic()<until:time.sleep(.05)
        self.assertTrue(marker.exists());agent.request_stop(r.run_id)
        until=time.monotonic()+10
        while agent.active_run_ids() and time.monotonic()<until:time.sleep(.05)
        self.assertFalse(agent.active_run_ids());self.assertEqual(agent.load_run(r.run_id).status,'cancelled')
        self.assertFalse((Path(r.request.analysis_dir)/'final_outputs').exists())

if __name__=='__main__':unittest.main()
