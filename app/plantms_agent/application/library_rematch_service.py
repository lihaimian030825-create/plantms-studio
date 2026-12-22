from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def fingerprint(path: Path) -> dict[str, str]:
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"重新匹配所需文件缺失或为空：{path.name}")
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return dict(path=str(path.resolve()), sha256=digest.hexdigest())


class LibraryRematchService:
    """Register an independent match-only run; never regenerate upstream data."""

    def __init__(self, agent: Any) -> None:
        self.agent = agent

    def inspect(self, record: Any, *, verify_hashes: bool = False) -> dict[str, Any]:
        if record.status != 'complete' or record.blockers or record.request.run_mode != 'final_pipeline':
            raise ValueError('仅能重新匹配已完成且无阻断的分析。')
        if record.request.analysis_profile != 'group_ms_match':
            raise ValueError('目前支持已完成的 MS1＋MS2 统一筛查任务；旧高级分析不能直接复用。')
        manifest_path = Path(record.artifacts.get('final_pipeline_manifest') or
                             str(Path(record.request.analysis_dir)/'group_ms_pipeline_v1/final_pipeline_manifest.json'))
        manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
        if (manifest.get('data_scope') or {}).get('partial_data'):
            raise ValueError('部分数据任务暂不支持“仅重新匹配库”；请勾选异常周期排除后新建筛查，以保留完整排除审计。')
        if (manifest.get('status') != 'complete_group_ms_screening' or
                manifest.get('group_screening_complete') is not True or
                manifest.get('exact_identity_confirmed') is not False or
                manifest.get('final_reporting_allowed') is not False or
                manifest.get('landing_blockers') != [] or manifest.get('postflight_blockers') != []):
            raise ValueError('旧分析未通过最终校验，不能用部分结果重新匹配。')
        inputs = manifest.get('inputs') or {}
        checked = {}
        for field in ('mgf', 'feature_ms2_link_audit'):
            value = inputs.get(field) or {}
            path = Path(str(value.get('path') or ''))
            expected = str(value.get('sha256') or '')
            if not path.is_absolute() or not path.is_file() or path.stat().st_size == 0:
                raise ValueError(f'旧任务的 {field} 已清理或缺失；不能仅重新匹配，请重新分析源文件。')
            if len(expected) != 64:
                raise ValueError(f'旧任务的 {field} 没有可核验的 SHA256，不能安全复用。')
            if verify_hashes and fingerprint(path)['sha256'] != expected:
                raise ValueError(f'旧任务的 {field} 内容已变化，拒绝复用。')
            checked[field] = dict(path=str(path.resolve()), sha256=expected)
        gate = Path(str(inputs.get('entry_gate') or ''))
        state_value = record.artifacts.get('rematch_agent_state')
        state = Path(state_value) if state_value else Path(record.request.analysis_dir)/'lcmsms_agent_state.json'
        raw = Path(record.request.raw_file)
        for path in (manifest_path, gate, state, raw):
            if not path.is_absolute() or not path.is_file() or path.stat().st_size == 0:
                raise ValueError(f'原入口审计或源文件缺失：{path.name}；不能仅重新匹配。')
        # Preserve the original gate/state pair: do not fabricate a new gate pass.
        gate_data = json.loads(gate.read_text(encoding='utf-8-sig'))
        state_data = json.loads(state.read_text(encoding='utf-8-sig'))
        if (gate_data.get('status') != 'pass' or gate_data.get('continue_allowed') is not True or
                Path(str(gate_data.get('raw_file') or '')).resolve() != raw.resolve() or
                state_data.get('status') != 'entry_gate_passed_ready_for_conversion' or
                state_data.get('continue_allowed') is not True or
                Path(str(state_data.get('entry_gate_manifest') or '')).resolve() != gate.resolve()):
            raise ValueError('原入口审计与样品不一致，拒绝重新匹配。')
        return dict(inputs=checked, gate=str(gate.resolve()), state=str(state.resolve()),
                    manifest=str(manifest_path.resolve()), old_manifest=manifest)

    def prepare(self, parent: Any) -> Any:
        original = self.inspect(parent, verify_hashes=True)
        payload = dict(parent.request.__dict__)
        payload.update(analysis_dir='', mzml='', mdmsp='', ms_feature_table='',
                       raw_feature_universe='', manual_targets='', dad_chromatogram='', dad_pda='',
                       reuse_existing_analysis_inputs=False, quick_online_literature=False,
                       metadata_ai_enabled=False, agent_requested_stage='', agent_selected_action='',
                       review_checkpoints='', approved_checkpoints='',
                       **{key: value['path'] for key, value in original['inputs'].items()})
        child = self.agent._create_run_record(payload)
        child.artifacts.update(rematch_parent_run_id=parent.run_id,
                               rematch_agent_state=original['state'], rematch_entry_gate=original['gate'],
                               rematch_pending='true')
        try:
            return self._prepare_child(parent, original, child)
        except Exception as exc:
            child.artifacts['rematch_pending'] = 'false'
            child.blockers.append('library_rematch_registration_failed')
            self.agent._set_status(child, 'failed', str(exc))
            raise

    def _prepare_child(self, parent: Any, original: dict[str, Any], child: Any) -> Any:
        folder = Path(child.request.analysis_dir)/'group_ms_pipeline_v1'
        folder.mkdir(parents=True, exist_ok=True)
        command = self.agent.pipeline_service.build_group_command(child, folder)
        libraries = []
        for flag in ('--public-msms-libraries', '--literature-ms-evidence', '--private-literature-ms-evidence'):
            if flag not in command:
                continue
            index = command.index(flag) + 1
            while index < len(command) and not command[index].startswith('--'):
                libraries.append(fingerprint(Path(command[index])))
                index += 1
        selected = set(child.request.ms_match_sources.split(','))
        default = self.agent.config.skill_dir/'resources/literature_ms_evidence_v4/literature_ms_evidence.csv'
        if 'literature' in selected and '--literature-ms-evidence' not in command:
            libraries.append(fingerprint(default))
            command.extend(['--literature-ms-evidence', str(default)])
        if not libraries:
            raise ValueError('所选匹配路线没有当前可读取的库。')
        frozen_files = {key: value for key, value in original['inputs'].items()}
        for key in ('gate', 'state', 'manifest'):
            frozen_files[key] = fingerprint(Path(original[key]))
        plan = dict(parent_run_id=parent.run_id, inputs=frozen_files, libraries=libraries,
                    command=command, old_counts={key: original['old_manifest'].get(key, 0)
                       for key in ('feature_count', 'matched_feature_count', 'match_rows')},
                    reused_feature_ms2_linkage=True, conversion_executed=False,
                    peak_detection_executed=False, manual_decisions_copied=False)
        path = Path(child.request.analysis_dir)/'library_rematch_plan.json'
        path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
        child.artifacts['rematch_plan'] = str(path)
        child.artifacts['rematch_command_json'] = json.dumps(command, ensure_ascii=False)
        self.agent._set_status(child, 'created', f'旧任务 {parent.run_id}：仅用当前库重新匹配，保留旧结果')
        return child

    @staticmethod
    def verify_plan(record: Any) -> dict[str, Any]:
        plan = json.loads(Path(record.artifacts['rematch_plan']).read_text(encoding='utf-8'))
        for value in [*plan['inputs'].values(), *plan['libraries']]:
            if fingerprint(Path(value['path']))['sha256'] != value['sha256']:
                raise ValueError(f"重新匹配输入或库在注册后发生变化：{Path(value['path']).name}；请重新发起。")
        return plan

    def execute(self, record: Any) -> None:
        try:
            plan = self.verify_plan(record)
            self.agent._set_status(record, 'running', '复用旧特征和 MS2，仅匹配当前库')
            self.agent._event(record, 'library_rematch', 'running', '不转换、不找峰、不调用 AI；旧结果和人工决定不覆盖')
            self.agent.pipeline_service.run(record)
            if record.status != 'running':
                return
            self.verify_plan(record)
            pipeline = Path(record.request.analysis_dir)/'group_ms_pipeline_v1/final_pipeline_manifest.json'
            manifest = json.loads(pipeline.read_text(encoding='utf-8'))
            if manifest.get('steps') != []:
                raise ValueError('重新匹配意外执行了上游阶段，不能发布此结果。')
            expected = {(row['path'], row['sha256']) for row in plan['libraries']}
            actual = {(row['path'], row['sha256']) for row in manifest['sources']}
            if actual != expected:
                raise ValueError('实际匹配库与注册版本不一致，不能发布此结果。')
            for field in ('mgf', 'feature_ms2_link_audit'):
                if manifest['inputs'][field] != plan['inputs'][field]:
                    raise ValueError('实际复用输入与注册版本不一致。')
            counts = {key: manifest.get(key, 0) for key in plan['old_counts']}
            comparison = dict(parent_run_id=plan['parent_run_id'], run_id=record.run_id,
                              old_counts=plan['old_counts'], new_counts=counts,
                              delta={key: counts[key]-plan['old_counts'][key] for key in counts},
                              libraries=plan['libraries'], conversion_executed=False,
                              peak_detection_executed=False, manual_decisions_copied=False,
                              statement='候选数量变化，不表示已确证化合物增加。')
            report = Path(record.request.analysis_dir)/'library_rematch_comparison.json'
            report.write_text(json.dumps(comparison, ensure_ascii=False, indent=2), encoding='utf-8')
            record.artifacts['rematch_comparison'] = str(report)
            record.artifacts['rematch_pending'] = 'false'
            self.agent._collect_artifacts(record)
            self.agent._event(record, 'library_rematch', 'complete',
                              f"重新匹配完成：旧 {plan['old_counts']['match_rows']} → 新 {counts['match_rows']} 条候选；均非确证")
            self.agent._set_status(record, 'complete', '当前库重新匹配完成；旧结果已保留')
        except Exception as exc:
            record.blockers.append('library_rematch_failed')
            self.agent._event(record, 'library_rematch', 'failed', str(exc))
            self.agent._set_status(record, 'failed', str(exc))
