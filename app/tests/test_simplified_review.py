import copy
from plantms_agent.review_row_source import current_run_rows,group_review_peaks


def test_current_versions_keep_success_and_newer_failure_and_active_attempt():
    def run(name,time,status,raw='C:/data/a.wiff',polarity='POS',part='fruit'):
        return dict(run_id=name,created_at=time,status=status,request=dict(raw_file=raw,polarity=polarity,plant_part=part))
    rows=[run('old',1,'complete'),run('good',3,'complete'),run('failed',4,'failed'),
          run('active',2,'running'),run('different',1,'complete',raw='D:/data/a.wiff'),
          run('negative',1,'complete',polarity='NEG'),run('leaf',1,'complete',part='leaf'),
          run('unknown1',1,'complete',raw=''),run('unknown2',2,'complete',raw='')]
    before=copy.deepcopy(rows)
    current,hidden=current_run_rows(rows)
    assert {r['run_id'] for r in current}=={r['run_id'] for r in rows}-{'old'}
    assert hidden==1
    history,_=current_run_rows(rows,show_history=True)
    assert len(history)==len(rows) and not history[0]['_current_version']
    assert rows==before


def test_unknown_feature_ids_are_not_silently_merged():
    result=group_review_peaks([{},{}],'全部峰',lambda r:False)
    assert len(result)==2


def test_peak_groups_partition_features_and_keep_every_evidence_after_search():
    rows=[dict(feature_id='F0',candidate_id=f'C{i}',candidate_name=f'name{i}',eligible=i==0) for i in range(51)]
    rows.append(dict(feature_id='F1',candidate_id='OTHER',candidate_name='other',eligible=False))
    before=copy.deepcopy(rows)
    predicate=lambda r:r['eligible']
    good=group_review_peaks(rows,'可回查峰',predicate)
    pending=group_review_peaks(rows,'待核峰',predicate)
    assert {r['feature_id'] for r in good}=={'F0'}
    assert {r['feature_id'] for r in pending}=={'F1'}
    matched=group_review_peaks(rows,'全部峰',predicate,'name50',('candidate_name',))
    assert len(matched)==1 and matched[0]['_peak_evidence_count']==51
    assert matched[0]['_peak_name_count']==51
    assert {r['candidate_id'] for r in matched[0]['_peak_members']}=={f'C{i}' for i in range(51)}
    assert rows==before
