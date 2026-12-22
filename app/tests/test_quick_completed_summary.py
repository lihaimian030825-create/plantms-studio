import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from plantms_agent.agent_core import RunRecord, SampleRequest
from plantms_agent.desktop_fluent_app import PlantMSFluentApp
from PySide6.QtWidgets import QApplication, QLabel


class QuickCompletedSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.record=RunRecord('summary-test',SampleRequest.from_dict({'analysis_profile':'group_ms_match'}),status='complete')
        self.record.artifacts={'environment_report_status':'pass_selected_local_route'}
        self.view=SimpleNamespace(config=None,evidence_box=QLabel(),_final_pipeline_dir_for_run=lambda run:self.folder,
            _read_reporting_summary=lambda folder:{},_refresh_knowledge_tables=lambda:None)

    def render(self,payload=None):
        if payload is not None:
            (self.folder/'final_pipeline_manifest.json').write_text(json.dumps(payload),encoding='utf-8')
        PlantMSFluentApp._render_evidence(self.view,self.record)
        return self.view.evidence_box.text()

    @staticmethod
    def payload(**updates):
        return dict(status='complete_group_ms_screening',group_screening_complete=True,exact_identity_confirmed=False,
                    feature_count=90392,matched_feature_count=22,match_rows=86,**updates)

    def test_real_case_counts_and_quick_route_queue_label(self):
        text=self.render(self.payload())
        self.assertIn('22 个命中特征 / 90392 个输入特征，86 条候选',text)
        self.assertIn('非结构确证',text)
        self.assertIn('候选复核队列',text)
        self.assertNotIn('尚未获得',text)
        self.assertNotIn('补充复核表',text)

    def test_missing_manifest_does_not_become_zero_result(self):
        self.assertIn('缺少有效汇总清单',self.render())

    def test_failed_run_cannot_use_present_completed_manifest(self):
        self.record.status='failed'
        self.assertIn('尚未完成',self.render(self.payload()))

    def test_invalid_counters_and_non_dictionary_are_not_displayed_as_completed(self):
        for payload in ([],{'status':'complete_group_ms_screening'},
                        dict(self.payload(),matched_feature_count=-1),dict(self.payload(),match_rows=True)):
            self.assertIn('缺少有效汇总清单',self.render(payload))

    def test_verified_empty_result_is_reported_as_zero_not_missing(self):
        payload=dict(self.payload(),matched_feature_count=0,match_rows=0)
        self.assertIn('0 个命中特征 / 90392 个输入特征，0 条候选',self.render(payload))

if __name__=='__main__':
    unittest.main()
