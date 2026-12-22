"""Persistent serial queue. Each sample uses the existing, isolated run engine."""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from ..analysis_form import validate_analysis_form
from .run_lock import run_operation_lock


class BatchAnalysisService:
    def __init__(self, agent):
        self.agent = agent
        self.root = agent.config.run_root.parent / 'analysis_batches'
        self.root.mkdir(parents=True, exist_ok=True)
        self.batch_id = ''
        # Restart/open never starts pending samples without an explicit click.
        self._paused = True

    @property
    def paused(self):
        return bool(self.load().get('paused',True)) if self.batch_id else self._paused

    @paused.setter
    def paused(self,value):
        self._paused=bool(value)
        if self.batch_id:
            with run_operation_lock(self.root):
                batch=self.load();batch['paused']=bool(value);self._save(batch)

    def _path(self, batch_id):
        if not batch_id or any(c not in '0123456789abcdef_' for c in batch_id):
            raise ValueError('批次编号无效')
        return self.root / (batch_id + '.json')

    def list(self):
        result = []
        for path in self.root.glob('*.json'):
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if self._path(data['batch_id']) == path:
                    result.append(data)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(result, key=lambda row: row['created_at'], reverse=True)

    def load(self):
        return json.loads(self._path(self.batch_id).read_text(encoding='utf-8'))

    def _save(self, batch):
        path = self._path(batch['batch_id'])
        temporary = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def create(self, payloads):
        if not payloads:
            raise ValueError('请先添加样品')
        seen, items = set(), []
        for index, original in enumerate(payloads, 1):
            payload = dict(original)
            if payload.get('analysis_profile') != 'group_ms_match':
                raise ValueError('批量队列目前只支持通用本地 MS1+MS2 筛查')
            payload.update(analysis_dir='', run_mode='final_pipeline', metadata_ai_enabled=False,
                           quick_online_literature=False, review_checkpoints='')
            # A shared advanced file must never masquerade as all samples.
            for key in ('mzml', 'mgf', 'mdmsp', 'ms_feature_table', 'feature_ms2_link_audit',
                        'manual_targets', 'raw_feature_universe', 'dad_chromatogram', 'dad_pda'):
                payload[key] = ''
            problems = validate_analysis_form(payload)
            if problems:
                raise ValueError(f'第{index}个样品：' + '；'.join(issue.message for issue in problems))
            identity = (str(Path(payload['raw_file']).resolve()).casefold(), payload['polarity'])
            if identity in seen:
                raise ValueError(f'第{index}个样品重复选择了相同文件与极性')
            seen.add(identity)
            items.append(dict(payload=payload, status='queued', run_id='', message='等待运行'))
        batch_id = time.strftime('%Y%m%d_%H%M%S_') + uuid.uuid4().hex[:8]
        batch = dict(schema_version=2, batch_id=batch_id, created_at=time.time(), items=items,paused=True)
        with run_operation_lock(self.root):
            self._save(batch)
        self.batch_id = batch_id
        self.paused = True
        return batch

    def tick(self, *, schedule=True):
        if not self.batch_id:
            return None
        with run_operation_lock(self.root):
            batch = self.load()
            occupied = False
            for item in batch['items']:
                if not item['run_id']:
                    continue
                try:
                    run = self.agent.load_run(item['run_id'])
                    item.update(status=run.status, message=run.message)
                    occupied |= run.status in {'created', 'running'}
                except FileNotFoundError:
                    item.update(status='unavailable', message='任务已移除、删除或不可读；不会自动重跑')
                except (OSError, ValueError):
                    item.update(status='unavailable', message='任务记录暂不可读，暂停后续调度；不会并发启动下个样品')
                    occupied = True
            # Respect manually launched jobs, including resumed earlier samples.
            records = self.agent.list_runs()
            occupied |= any(row.get('status') in {'created', 'running'} for row in records)
            expected = sum(not self.agent.run_repository.is_archived(path.parent.name)
                           for path in self.agent.config.run_root.glob('*/plantms_agent_run.json'))
            unreadable = len(records) != expected
            occupied |= unreadable
            if schedule and not batch.get('paused',True) and not occupied:
                item = next((row for row in batch['items'] if row['status'] == 'queued'), None)
                if item is not None:
                    try:
                        run = self.agent.create_run(item['payload'], background=True)
                        item.update(run_id=run.run_id, status=run.status, message=run.message)
                    except Exception as exc:
                        item.update(status='failed', message=f'创建失败：{type(exc).__name__}；可单项重试')
            self._save(batch)
            batch['queue_paused'] = bool(batch.get('paused',True))
            batch['waiting_for_running_job'] = occupied
            batch['unreadable_run_records'] = unreadable
            return batch

    def cancel_pending(self):
        with run_operation_lock(self.root):
            batch = self.load()
            for item in batch['items']:
                if item['status'] == 'queued':
                    item.update(status='cancelled', message='用户取消；未启动样品')
            self._save(batch)

    def edit_or_retry(self,index,updates):
        if set(updates)-{'sample_name','plant','plant_part','flower_state','polarity','raw_file','raw_scan_file'}:
            raise ValueError('只允许修改该样品的入口字段')
        with run_operation_lock(self.root):
            batch=self.load();item=batch['items'][index]
            if item['status'] not in {'queued','failed','blocked','needs_user','invalid','unavailable','cancelled'}:
                raise ValueError('运行中或已完成项不可改写')
            payload={**item['payload'],**updates}
            problems=validate_analysis_form(payload)
            if problems:raise ValueError('；'.join(p.message for p in problems))
            identity=(str(Path(payload['raw_file']).resolve()).casefold(),payload['polarity'])
            if any(i!=index and row['status'] in {'queued','created','running'} and
                   (str(Path(row['payload']['raw_file']).resolve()).casefold(),row['payload']['polarity'])==identity
                   for i,row in enumerate(batch['items'])):raise ValueError('与已有待跑项重复')
            if item['status']=='queued':
                item.setdefault('edits',[]).append(dict(at=time.time(),before=item['payload']))
                item.update(payload=payload,message='已修改并重新预检，等待运行')
            else:
                batch['items'].append(dict(payload=payload,status='queued',run_id='',retry_of=item['run_id'],message='修正后新建重试；旧记录保留'))
            self._save(batch)

    def retry(self, index):
        with run_operation_lock(self.root):
            batch = self.load()
            item = batch['items'][index]
            if item['status'] not in {'failed', 'blocked', 'needs_user', 'invalid', 'unavailable', 'cancelled'}:
                raise ValueError('只可重试失败、阻塞、需补充或取消的样品')
            batch['items'].append(dict(payload=dict(item['payload']), status='queued', run_id='',
                                       retry_of=item['run_id'], message='新建独立重试；旧结果不覆盖'))
            self._save(batch)
