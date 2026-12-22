import os,tempfile,unittest
from pathlib import Path
from unittest import mock
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication,QMessageBox
from plantms_agent import desktop_fluent_app as desktop
from plantms_agent.config import AppConfig
from plantms_agent.batch_analysis_ui import BatchAnalysisDialog

class BackgroundRepairUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        src=Path(__file__).resolve().parents[2]
        cfg=AppConfig(skill_dir=src/'skill',tools_dir=self.root/'tools',run_root=self.root/'runs',
            knowledge_base_dir=self.root/'kb',pubchem_cache_db=self.root/'kb/cache.sqlite',config_path=self.root/'config.json')
        with mock.patch.object(AppConfig,'load',return_value=cfg):self.window=desktop.PlantMSFluentApp()
        self.window.timer.stop()
    def tearDown(self):
        with mock.patch.object(self.window.agent,'active_run_ids',return_value=[]),mock.patch.object(self.window,'_has_queued_batch',return_value=False):self.window.close()
        for obj in [self.window._cleanup_executor,self.window._inventory_executor,self.window._dad_probe_executor,
                    self.window.ai_agent_page.executor,self.window.literature_scanner_widget.executor]:obj.shutdown(wait=True)
        self.temp.cleanup()
    def choose_close(self,index):
        box=mock.Mock();buttons=[object(),object(),object()]
        box.addButton.side_effect=buttons;box.clickedButton.return_value=buttons[index]
        fake=mock.Mock(return_value=box);fake.ButtonRole=QMessageBox.ButtonRole
        return mock.patch.object(desktop,'QMessageBox',fake)
    def test_close_background_keeps_timer_and_owned_work_alive(self):
        self.window.timer.start(1000)
        with mock.patch.object(self.window.agent,'active_run_ids',return_value=['synthetic']),self.choose_close(0),mock.patch.object(self.window,'_continue_background',return_value=True) as background:
            self.window.close();background.assert_called_once();self.assertTrue(self.window.timer.isActive())
    def test_stop_close_waits_for_worker_instead_of_exiting(self):
        with mock.patch.object(self.window.agent,'active_run_ids',return_value=['synthetic']),self.choose_close(1),mock.patch.object(self.window.agent,'request_stop',return_value=True) as stop:
            self.window.close();stop.assert_called_once_with('synthetic');self.assertTrue(self.window._exit_when_idle)
            self.assertFalse(self.window._batch_dispatch_enabled)
    def test_close_queue_view_does_not_pause_dispatch(self):
        raw=self.root/'a.wiff';raw.write_bytes(b'test');scan=self.root/'a.wiff.scan';scan.write_bytes(b'test')
        payload=dict(analysis_profile='group_ms_match',plant='test',plant_part='fruit',flower_state='unknown',
                     polarity='NEG',raw_file=str(raw),raw_scan_file=str(scan),ms_match_sources='public,literature')
        dialog=BatchAnalysisDialog(self.window.agent,payload,self.window)
        dialog.service.create([payload]);dialog.service.paused=False;dialog.close()
        self.assertFalse(dialog.service.paused)
        with mock.patch.object(self.window.agent,'create_run') as start:
            start.return_value=mock.Mock(run_id='synthetic',status='running',message='synthetic')
            self.window._poll_batch_queues();start.assert_called_once()
        dialog.service.paused=True;dialog.timer.stop()

if __name__=='__main__':unittest.main()
