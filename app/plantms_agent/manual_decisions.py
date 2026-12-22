"""Candidate-specific, atomic manual decisions; legacy files are never rewritten on read."""
from __future__ import annotations
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from .application.run_lock import run_operation_lock

def decision_key(feature_id, candidate_id=''):
    return json.dumps([str(feature_id),str(candidate_id or '')],ensure_ascii=False,separators=(',',':'))

def read_decisions(path,expected_run_id=None):
    path=Path(path)
    if not path.exists():return {}
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or not isinstance(data.get('decisions'),dict):
        raise ValueError('人工判断文件损坏；未将其当作空白记录。')
    if expected_run_id is not None and data.get('run_id') not in {None,expected_run_id}:
        raise ValueError('人工判断与当前任务不一致')
    result={}
    for key,value in data['decisions'].items():
        if not isinstance(value,dict) or value.get('decision') not in {'accepted','excluded'}:
            raise ValueError('人工判断条目无效')
        value=dict(value)
        if data.get('schema_version',1)>=2:
            parts=json.loads(key)
            if not isinstance(parts,list) or len(parts)!=2:raise ValueError('人工判断身份键无效')
            feature,candidate=parts
            if value.get('feature_id')!=feature or value.get('candidate_id','')!=candidate:
                raise ValueError('人工判断身份与键不一致')
        else:
            feature,candidate=key,value.get('candidate_id','')
            value.update(feature_id=feature,candidate_id=candidate,legacy_last_record_only=True)
        result[decision_key(feature,candidate)]=value
    return result

def decision_for(decisions,row):
    feature=str(row.get('feature_id') or '')
    candidate=str(row.get('candidate_id') or '')
    return decisions.get(decision_key(feature,candidate),{})

def save_decision(path,run_id,row,decision,note=None):
    if decision not in {'accepted','excluded'}:raise ValueError('人工判断无效')
    feature=str(row.get('feature_id') or '').strip()
    candidate=str(row.get('candidate_id') or '').strip()
    if not feature:raise ValueError('缺少稳定的峰标识')
    if row.get('screening_status') and not candidate:raise ValueError('筛查候选缺少candidate_id，未保存模糊判断')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with run_operation_lock(path.parent):
        old_bytes=path.read_bytes() if path.exists() else None
        previous=json.loads(old_bytes.decode('utf-8')) if old_bytes is not None else {}
        if previous.get('run_id') not in {None,run_id}:raise ValueError('人工判断所属任务不一致')
        decisions=read_decisions(path)
        key=decision_key(feature,candidate);old=decisions.get(key,{})
        history=list(old.get('history',[]))
        if old and not history:history.append({k:old.get(k,'') for k in ('decision','updated_at','note')})
        now=datetime.now(timezone.utc).isoformat(timespec='seconds')
        note=old.get('note','') if note is None else str(note)
        history.append(dict(decision=decision,updated_at=now,note=note))
        decisions[key]=dict(feature_id=feature,candidate_id=candidate,
            candidate_name=str(row.get('candidate_name') or row.get('assigned_conservative_name') or ''),
            decision=decision,note=note,updated_at=now,history=history,
            legacy_last_record_only=bool(old.get('legacy_last_record_only')))
        if old_bytes is not None and previous.get('schema_version',1)<2:
            backup=path.with_name(path.stem+'.legacy-'+hashlib.sha256(old_bytes).hexdigest()[:12]+'.json')
            if not backup.exists():
                with backup.open('xb') as f:f.write(old_bytes)
        tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            tmp.write_text(json.dumps(dict(schema_version=2,run_id=run_id,decisions=decisions),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            os.replace(tmp,path)
        finally:tmp.unlink(missing_ok=True)
    return decisions
