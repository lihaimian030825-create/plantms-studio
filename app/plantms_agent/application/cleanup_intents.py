"""Persist intent, not deletion instructions; every execution still requires a fresh preview."""
import json,os,uuid,time
from pathlib import Path
from .run_lock import run_operation_lock

def read_intents(root):
    path=Path(root)/'.automatic-cleanup-intents.json'
    if not path.exists():return {}
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or not isinstance(data.get('tasks'),dict):raise ValueError('自动清理意图记录损坏')
    return data['tasks']

def save_intent(root,run_id,status='pending'):
    root=Path(root)
    if not run_id or any(c in run_id for c in '/\\:') or run_id in {'.','..'}:raise ValueError('任务标识无效')
    with run_operation_lock(root):
        tasks=read_intents(root);tasks[run_id]=dict(status=status,updated_at=time.time())
        path=root/'.automatic-cleanup-intents.json';tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
        try:
            tmp.write_text(json.dumps(dict(schema_version=1,tasks=tasks),ensure_ascii=False,indent=2),encoding='utf-8')
            os.replace(tmp,path)
        finally:tmp.unlink(missing_ok=True)
