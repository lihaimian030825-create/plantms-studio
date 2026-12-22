import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plantms_agent.agent_core import PlantMSAgent
from plantms_agent.config import AppConfig
from plantms_agent.application.batch_analysis_service import BatchAnalysisService
from plantms_agent.application.project_deletion_service import ProjectDeletionService
from plantms_agent.application.run_lock import run_operation_lock


class ProductWorkflowTests(unittest.TestCase):
    def test_parameter_summary_uses_effective_mode(self):
        from plantms_agent.analysis_form import match_parameter_summary
        self.assertEqual(match_parameter_summary({}, 'MS1'), 'MS1 ±10 ppm')
        self.assertEqual(match_parameter_summary({}, 'MS2'), 'MS2 ±0.06 Da')
        payload = dict(literature_ms1_match_mode='decimal_places', literature_ms1_match_value='2',
                       literature_ms2_match_mode='leading_three', literature_ms2_match_value='3')
        self.assertEqual(match_parameter_summary(payload, 'MS1'), 'MS1 小数位相同 2 位（粗筛）')
        self.assertEqual(match_parameter_summary(payload, 'MS2'), 'MS2 前三位有效数字（粗筛）')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='product-workflow-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = Path(__file__).resolve().parents[2]
        config = AppConfig(skill_dir=self.source/'skill', python_exe=Path(sys.executable),
                           run_root=self.root/'runs', knowledge_base_dir=self.root/'kb',
                           config_path=self.root/'config.json', pubchem_cache_db=self.root/'kb/cache.sqlite')
        self.agent = PlantMSAgent(config)

    def payload(self, name='sample'):
        raw = self.root/(name+'.wiff')
        scan = self.root/(name+'.wiff.scan')
        raw.write_bytes(b'isolated fixture, not an instrument file')
        scan.write_bytes(b'isolated scan fixture')
        return dict(sample_name=name, plant='未知浆果', plant_part='果实', flower_state='unknown',
                    polarity='POS', raw_file=str(raw), raw_scan_file=str(scan), analysis_dir='',
                    ms_match_sources='public,literature',
                    analysis_profile='group_ms_match', run_mode='final_pipeline')

    def record(self, name='sample'):
        record = self.agent._create_run_record(self.payload(name))
        record.status = 'complete'
        self.agent._save(record)
        (self.agent.run_dir(record.run_id)/'analysis/result.csv').write_bytes(b'fixture final result')
        return record

    def test_screening_unknown_and_unicode_need_no_model(self):
        record = self.record()
        with mock.patch('plantms_agent.application.run_preparation_service.normalize_with_ai', side_effect=AssertionError('network forbidden')):
            self.assertTrue(self.agent._normalize_request_metadata(record))
        self.assertEqual(record.request.flower_state, 'unknown')
        self.assertEqual(record.request.plant, '未知浆果')
        data = json.loads(Path(record.artifacts['metadata_normalization']).read_text(encoding='utf-8'))
        self.assertEqual(data['anthocyanin_state'], 'unknown')
        self.assertFalse(data['ai_request_sent'])
        self.assertFalse(record.request.validate())
        record.request.analysis_profile = 'full_evidence'
        self.assertTrue(any('flower_state:' in item for item in record.request.validate()))

    def test_real_intake_unknown_scoped_to_screening_raw_pair_still_required(self):
        payload = self.payload()
        out = self.root/'intake'
        command = [sys.executable, '-B', str(self.source/'skill/scripts/run_lcmsms_analysis_agent.py'),
                   '--raw-file', payload['raw_file'], '--raw-scan-file', payload['raw_scan_file'],
                   '--plant', payload['plant'], '--plant-part', payload['plant_part'],
                   '--flower-state', 'unknown', '--polarity', 'POS', '--out-dir', str(out)]
        result = subprocess.run(command+['--analysis-profile', 'group_ms_match'], capture_output=True, text=True, encoding='utf-8',env={**os.environ,'PYTHONUTF8':'1'})
        self.assertEqual(result.returncode, 0, result.stderr+result.stdout)
        state = json.loads((out/'lcmsms_agent_state.json').read_text(encoding='utf-8'))
        self.assertEqual(state['sample_metadata']['anthocyanin_state'], 'unknown')
        worker = Path(os.getenv('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'Programs' / 'PlantMS Studio' / 'PlantMS-Worker.exe'
        if worker.is_file():
            result = subprocess.run([str(worker), *command[2:], '--analysis-profile', 'group_ms_match'], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        # Exercise the real downstream gate consumer, not only intake's exit code.
        mgf, reference, features = self.root/'sample.mgf', self.root/'reference.mgf', self.root/'features.csv'
        mgf.write_text('BEGIN IONS\nTITLE=fixture\nSCANS=1\nPEPMASS=300\nRTINSECONDS=60\n100 100\n150 50\nEND IONS\n', encoding='utf-8')
        reference.write_text('BEGIN IONS\nNAME=synthetic_reference\nPEPMASS=300\nIONMODE=Positive\n100.01 100\n150.01 50\nEND IONS\n', encoding='utf-8')
        with features.open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=['feature_id', 'mz', 'rt_min', 'rt_start_min', 'rt_end_min'])
            writer.writeheader()
            writer.writerow(dict(feature_id='FIXTURE', mz=300, rt_min=1, rt_start_min=.8, rt_end_min=1.2))
        gate = out/'00_strict_entry_gate/strict_entry_gate_manifest.json'
        match = [str(worker if worker.is_file() else Path(sys.executable)),
                 str(self.source/'skill/scripts/run_group_ms_screening.py'), '--analysis-dir', str(out),
                 '--out-dir', str(out/'matched'), '--agent-state', str(out/'lcmsms_agent_state.json'),
                 '--entry-gate-manifest', str(gate), '--raw-file', payload['raw_file'], '--mgf', str(mgf),
                 '--feature-table', str(features), '--polarity', 'POS', '--match-sources', 'public',
                 '--public-msms-libraries', str(reference)]
        matched = subprocess.run(match, capture_output=True, timeout=45)
        self.assertEqual(matched.returncode, 0, matched.stderr)
        manifest = json.loads((out/'matched/final_pipeline_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['match_rows'], 1)
        self.assertFalse(manifest['final_reporting_allowed'])
        sys.path.insert(0, str(self.source/'skill/scripts'))
        try:
            from run_final_lcmsms_pipeline import validate_entry_gate_manifest
            with self.assertRaisesRegex(SystemExit, 'screening_only'):
                validate_entry_gate_manifest(gate, 'POS', Path(payload['raw_file']))
        finally:
            sys.path.pop(0)
        self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
        Path(payload['raw_scan_file']).unlink()
        self.assertNotEqual(subprocess.run(command+['--analysis-profile', 'group_ms_match'], capture_output=True).returncode, 0)

    def test_batch_serial_failure_continues_pause_resume_and_idempotence(self):
        queue = BatchAnalysisService(self.agent)
        batch = queue.create([self.payload('one'), self.payload('two')])
        queue.paused = False
        with mock.patch.object(self.agent, '_start_execution') as execute:
            first = queue.tick()
            first_id = first['items'][0]['run_id']
            self.assertTrue(first_id)
            self.assertFalse(first['items'][1]['run_id'])
            queue.tick()
            self.assertEqual(execute.call_count, 1)
            record = self.agent.load_run(first_id)
            record.status = 'failed'
            self.agent._save(record)
            queue.paused = True
            self.assertFalse(queue.tick()['items'][1]['run_id'])
            reopened = BatchAnalysisService(self.agent)
            reopened.batch_id = batch['batch_id']
            self.assertTrue(reopened.paused)
            reopened.paused = False
            second = reopened.tick()
            self.assertTrue(second['items'][1]['run_id'])
            self.assertEqual(second['items'][0]['status'], 'failed')
            reopened.tick()
            self.assertEqual(execute.call_count, 2)
            for item in second['items']:
                self.assertTrue(Path(self.agent.load_run(item['run_id']).request.analysis_dir).is_relative_to(self.agent.run_dir(item['run_id'])))

    def test_batch_missing_pair_and_duplicate_are_rejected(self):
        queue = BatchAnalysisService(self.agent)
        payload = self.payload()
        with self.assertRaises(ValueError):
            queue.create([payload, payload])
        Path(payload['raw_scan_file']).unlink()
        with self.assertRaises(ValueError):
            queue.create([payload])
        self.assertFalse(queue.list())

    def test_delete_archived_owned_run_preserves_external_source(self):
        record = self.record()
        source = Path(record.request.raw_file)
        source_bytes = source.read_bytes()
        self.agent.run_repository.archive(record.run_id)
        service = ProjectDeletionService(self.agent.config.run_root)
        plan = service.preview(record.run_id)
        self.assertTrue(plan['eligible'], plan)
        result = service.apply(plan)
        self.assertEqual(result['status'], 'complete', result)
        self.assertFalse(self.agent.run_dir(record.run_id).exists())
        self.assertEqual(source.read_bytes(), source_bytes)
        self.assertFalse(self.agent.list_runs(archived=True))

    def test_delete_blocks_running_changed_source_inside_and_shared(self):
        record = self.record()
        service = ProjectDeletionService(self.agent.config.run_root)
        with run_operation_lock(self.agent.run_dir(record.run_id)):
            self.assertFalse(service.preview(record.run_id)['eligible'])
        plan = service.preview(record.run_id)
        (self.agent.run_dir(record.run_id)/'new.txt').write_text('changed')
        self.assertEqual(service.apply(plan)['status'], 'blocked')
        other = self.record('other')
        other.artifacts['shared'] = str(self.agent.run_dir(record.run_id)/'analysis/result.csv')
        self.agent._save(other)
        self.assertFalse(service.preview(record.run_id)['eligible'])
        other.artifacts = {}
        self.agent._save(other)
        record.request.raw_file = str(self.agent.run_dir(record.run_id)/'source.wiff')
        self.agent._save(record)
        self.assertFalse(service.preview(record.run_id)['eligible'])

    def test_delete_file_failure_keeps_recovery_record(self):
        record = self.record()
        service = ProjectDeletionService(self.agent.config.run_root)
        plan = service.preview(record.run_id)
        original = Path.unlink
        def unlink(path, *args, **kwargs):
            if path.name == 'result.csv':
                raise PermissionError('fixture locked file')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'unlink', unlink):
            result = service.apply(plan)
        self.assertEqual(result['status'], 'partial')
        self.assertTrue(self.agent.state_path(record.run_id).is_file())
        self.assertTrue(service.preview(record.run_id)['eligible'])

    def test_state_permission_retry_is_bounded(self):
        record = self.record()
        original = Path.read_text
        calls = []
        def temporary_denial(path, *args, **kwargs):
            if path.name == 'plantms_agent_run.json':
                calls.append(path)
                if len(calls) == 1:
                    raise PermissionError('transient fixture denial')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'read_text', temporary_denial), mock.patch('plantms_agent.application.run_repository.time.sleep'):
            self.assertEqual(self.agent.load_run(record.run_id).run_id, record.run_id)
        self.assertEqual(len(calls), 2)
        with mock.patch.object(Path, 'read_text', side_effect=PermissionError('permanent denial')) as read, mock.patch('plantms_agent.application.run_repository.time.sleep'):
            with self.assertRaises(PermissionError):
                self.agent.load_run(record.run_id)
            self.assertEqual(read.call_count, 6)

    def test_batch_unreadable_record_cannot_start_next_sample(self):
        queue = BatchAnalysisService(self.agent)
        queue.create([self.payload('one'), self.payload('two')])
        queue.paused = False
        with mock.patch.object(self.agent, '_start_execution') as execute:
            first = queue.tick()
            with mock.patch.object(self.agent, 'load_run', side_effect=PermissionError('fixture read lock')):
                queue.tick()
            self.assertEqual(execute.call_count, 1)
            self.assertFalse(queue.load()['items'][1]['run_id'])

    def test_project_with_protected_library_directory_is_not_deleted(self):
        record = self.record()
        library = self.agent.run_dir(record.run_id)/'formal-library'
        library.mkdir()
        service = ProjectDeletionService(self.agent.config.run_root, protected_paths=(library,))
        self.assertFalse(service.preview(record.run_id)['eligible'])
        self.assertTrue(library.is_dir())


if __name__ == '__main__':
    unittest.main()
