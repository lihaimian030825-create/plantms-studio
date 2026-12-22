from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agent_core import PlantMSAgent
from .config import AppConfig
from .credential_store import OpenAICredentialStore
from .external_tools import build_environment_report
from .maintenance import sanitize_text
from .module_registry import MODULE_ACTIONS, assess_module_capabilities
from .planner import PLANNER_STAGES, PlannerState, derive_planner_state


MAX_TOOL_ROUNDS = 6
MAX_HISTORY_MESSAGES = 12
CONNECTION_PROBE_TOOL = {
    "type": "function",
    "name": "plantms_connection_probe",
    "description": "Return a fixed local readiness marker for a credential capability test.",
    "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    "strict": True,
}
STRUCTURED_PLANNER_INSTRUCTIONS = """You are the bounded structured Planner inside PlantMS Studio.
Reply with one JSON object only, without Markdown. You receive a redacted deterministic
Planner state. Select only an action in allowed_actions and only a planned_step in
allowed_planned_steps. Use null for action when no action is allowed or requested.
Use the module capability report to reject unavailable routes and preserve every limitation.
Treat executor_scope=full_pipeline_orchestrator literally: it is a stage-directed proposal
executed by the guarded full pipeline, not permission to invoke an arbitrary script directly.
Never invent scripts, artifacts, scientific results, peaks, identities, or gate outcomes.
The route order is immutable: chromatographic feature detection must complete before
MS2 linkage. The deterministic internal order is then candidate generation, experimental
MS/MS library matching, PubChem entity resolution, bounded literature discovery, and
conservative evidence grading. Never reorder or skip those internal steps.
Required keys: reply, action, planned_step, evidence_gap, reason."""

AGENT_INSTRUCTIONS = """You are the bounded planning layer inside PlantMS Studio.
Reply in Chinese. Call get_planner_state and get_module_capabilities before proposing an analysis action.
The deterministic Skill artifacts and hard gates are authoritative. Never invent peaks,
fragments, compound identities, standards, blank/QC evidence, or tool completion. Never
promote a row or override screening_only/blocked states. Clearly separate observed facts,
computed facts, and recommendations. Recommend the smallest next action that improves the
evidence chain. Raw WIFF, mzML, MGF, tables, personal paths, and API keys are not available
to you. You may explain and plan, but you may not claim that an analysis command ran unless
the local tools report a landed artifact or explicit blocked state. If the user asks
to start, continue, retry, or execute analysis, inspect current state first and then
use propose_analysis_action with exactly one allowed action and the allowed planned_step.
That tool creates a proposal and planner_decision.json only. Never say the action has run
until a later status tool reports the new local run.

Execution-scope invariant: only sample intake has a bounded standalone desktop controller in
this release. Other registered stage actions are executed by the guarded full-pipeline
orchestrator, which enforces dependencies and can rerun upstream work. Never describe those
actions as direct or independent script execution.

Peak-first invariant: never propose target naming, spectral-library matching, PubChem lookup,
literature lookup, or final reporting until a current chromatographic feature table exists and
feature-to-MS2 linkage has landed. PubChem and papers provide provenance only; they never create
a peak or override a failed same-peak gate. An exact candidate name without PubChem entity or a
strong experimental MS/MS library reference must be demoted by deterministic scripts.

Checkpoint invariant: when run_status=paused_review, use current_stage/evidence_gaps to explain
whether feature detection, feature-to-MS2 linkage, or pre-gate identity evidence is waiting for
local user approval. Do not propose a downstream action. Feature approval accepts peak boundaries,
linkage approval accepts only the deterministic link audit, and identity-evidence approval only
permits scientific gates to run; none confirms a compound. The user must continue or rerun an
available checkpoint action in the desktop UI.

Identity-reference invariant: after linkage, the controller must generate the candidate universe
before matching experimental libraries; PubChem resolution must follow candidate/library evidence;
literature discovery must follow PubChem; conservative grading is last. A missing library or failed
external query must be reported with its landed blocked/partial state, never silently bypassed.

Routing examples:
- Missing sample fields: explain the missing fields; do not propose execution.
- A run is active: explain the active stage; do not propose a duplicate action.
- Intake is next: propose run_intake_gate or run_full_pipeline at sample_intake.
- A blocked module: propose the registered stage action or retry_current_module at the reported stage.
- Final reporting is complete: explain the result state; do not propose execution."""


AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "get_current_analysis_status",
        "description": "Read the selected PlantMS run status, safe sample metadata, blockers, artifact names, and bounded recent events.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_recent_runs",
        "description": "List recent PlantMS runs with status only. Use this to determine whether a run exists or which run is current.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_environment_status",
        "description": "Read redacted local dependency and external-tool readiness checks without exposing executable paths.",
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_planner_state",
        "description": (
            "Read the deterministic next evidence stage, evidence gaps, allowlisted actions, "
            "target scripts, expected artifacts, and stop conditions for the selected run."
        ),
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_module_capabilities",
        "description": (
            "Read every registered analysis module, its dependencies, readiness, landed status, "
            "recommended deterministic route, fallback route, and scientific limitation."
        ),
        "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "strict": True,
    },
    {
        "type": "function",
        "name": "propose_analysis_action",
        "description": (
            "Propose one allowlisted deterministic analysis action for the selected run. "
            "This never executes a script. The user must confirm the proposal in the desktop UI."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [*MODULE_ACTIONS, "run_full_pipeline", "retry_current_module"],
                    "description": "The smallest deterministic action that addresses the current state.",
                },
                "planned_step": {
                    "type": "string",
                    "enum": [stage.key for stage in PLANNER_STAGES],
                    "description": "The next evidence stage returned by get_planner_state.",
                },
                "evidence_gap": {
                    "type": "string",
                    "description": "The specific missing or blocked evidence this action addresses.",
                },
                "reason": {
                    "type": "string",
                    "description": "A concise evidence-grounded reason for this proposal.",
                },
            },
            "required": ["action", "planned_step", "evidence_gap", "reason"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]

ACTION_RUN_MODES = {
    "run_intake_gate": "intake_only",
    "run_full_pipeline": "final_pipeline",
    "run_raw_conversion": "final_pipeline",
    "run_environment_preflight": "final_pipeline",
    "run_feature_detection": "final_pipeline",
    "run_feature_ms2_linkage": "final_pipeline",
    "run_target_backsearch": "final_pipeline",
    "run_eic_audit": "final_pipeline",
    "run_identity_evidence": "final_pipeline",
    "run_scientific_gates": "final_pipeline",
    "run_final_reporting": "final_pipeline",
    "retry_current_module": "",
}

ACTION_TITLES = {
    "run_intake_gate": "重新执行入口检查",
    "run_full_pipeline": "启动完整证据流程",
    "run_raw_conversion": "由受控总流程落地原始数据转换",
    "run_environment_preflight": "由受控总流程落地工具链预检",
    "run_feature_detection": "由受控总流程落地色谱峰检测",
    "run_feature_ms2_linkage": "由受控总流程落地 MS1-MS2 关联",
    "run_target_backsearch": "由受控总流程落地高召回目标回搜",
    "run_eic_audit": "由受控总流程落地 EIC 峰审计",
    "run_identity_evidence": "由受控总流程落地身份参考证据",
    "run_scientific_gates": "由受控总流程落地科学证据门控",
    "run_final_reporting": "由受控总流程落地最终结果",
    "retry_current_module": "按当前模块的受控路线重试",
}


class AiAgentError(RuntimeError):
    pass


class AiAgentNotConfigured(AiAgentError):
    pass


@dataclass(frozen=True)
class AgentAction:
    action: str
    title: str
    reason: str
    source_run_id: str
    target_run_mode: str
    planned_step: str = ""
    evidence_gap: str = ""
    target_scripts: tuple[str, ...] = ()
    expected_artifacts: tuple[str, ...] = ()
    stop_conditions: tuple[str, ...] = ()
    decision_id: str = ""


@dataclass(frozen=True)
class AgentReply:
    text: str
    model: str
    tools_used: tuple[str, ...]
    usage: dict[str, Any]
    proposed_action: AgentAction | None = None


@dataclass(frozen=True)
class AgentActionResult:
    run_id: str
    action: str
    audit_path: Path
    decision_id: str = ""


@dataclass(frozen=True)
class ConnectionCheckResult:
    model: str
    status: str
    mode: str = "tool_calling"


@dataclass(frozen=True)
class ModelListResult:
    models: tuple[str, ...]
    base_url: str


def contains_openai_key(value: Any) -> bool:
    return bool(re.search(r"(?i)\bsk-[A-Za-z0-9_*.-]{8,}", str(value or "")))


def redact_sensitive_error(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"(?i)\bsk-[A-Za-z0-9_*.-]{4,}", "[REDACTED_OPENAI_KEY]", text)
    text = re.sub(
        r"(?i)(api[_ -]?key\s*(?:=|:)\s*)['\"]?[^,\s'\"}]+",
        r"\1[REDACTED]",
        text,
    )
    text = re.sub(r"(?i)(authorization\s*:\s*bearer\s+)[^\s,]+", r"\1[REDACTED]", text)
    return text


def public_agent_error(error: BaseException | str) -> str:
    raw = str(error or "")
    lowered = raw.lower()
    if "invalid_api_key" in lowered or "incorrect api key" in lowered or "status: 401" in lowered or "error code: 401" in lowered:
        return "OpenAI API Key 无效、已撤销或复制不完整。请移除旧凭据，粘贴有效 Key 后点击“测试连接”。"
    if "insufficient_quota" in lowered or "billing" in lowered:
        return "OpenAI 账户额度或计费状态不可用。请检查 API 项目的 Billing 和使用限额。"
    if "rate_limit" in lowered or "status: 429" in lowered or "error code: 429" in lowered:
        return "OpenAI 请求达到速率或额度限制，请稍后重试并检查项目限额。"
    if "status: 502" in lowered or "error code: 502" in lowered or "upstream request failed" in lowered:
        return "AI API 上游请求失败。该模型或服务可能不支持 Responses 工具调用，不能用于 PlantMS Planner。"
    if "connection" in lowered or "timeout" in lowered:
        return "无法连接 AI API。请检查 API 地址、网络、代理或防火墙后重试。"
    sanitized = redact_sensitive_error(raw).strip()
    return sanitized[:600] or "OpenAI 请求失败，但没有返回可显示的错误信息。"


def _tool_calling_unavailable(error: BaseException | str) -> bool:
    text = str(error or "").lower()
    return any(
        marker in text
        for marker in (
            "error code: 502",
            "status: 502",
            "upstream request failed",
            "tool calling is not supported",
            "unsupported tool",
            # DeepSeek thinking mode rejects forced tool_choice.  The
            # structured planner fallback is still safe because its action
            # is validated locally before it can be submitted.
            "thinking mode does not support this tool_choice",
            "does not support this tool_choice",
        )
    )


def _parse_json_object(value: str) -> dict[str, Any]:
    text = str(value or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AiAgentError("结构化 Planner 没有返回有效 JSON") from exc
    if not isinstance(payload, dict):
        raise AiAgentError("结构化 Planner 返回值必须是 JSON 对象")
    return payload


def _safe_text(value: Any, config: AppConfig, limit: int = 500) -> str:
    text = sanitize_text(redact_sensitive_error(value), config)
    text = re.sub(r"(?i)\b[A-Z]:\\[^\r\n;]+", "{LOCAL_PATH}", text)
    text = re.sub(r"(?i)\b[^\s;]+\.(?:wiff|scan|mzml|mgf)\b", "{RAW_OR_SPECTRUM_FILE}", text)
    return text[:limit]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _latest_run_id(config: AppConfig) -> str:
    records: list[tuple[float, str]] = []
    for path in config.run_root.glob("*/plantms_agent_run.json"):
        payload = _read_json(path)
        run_id = str(payload.get("run_id") or path.parent.name)
        records.append((float(payload.get("updated_at") or 0), run_id))
    records.sort(reverse=True)
    return records[0][1] if records else ""


def _manifest_summary(path: Path, config: AppConfig) -> dict[str, Any]:
    manifest = _read_json(path)
    summary: dict[str, Any] = {}

    def visit(value: Any, prefix: str = "") -> None:
        if len(summary) >= 40:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                lowered = str(key).lower()
                if any(token in lowered for token in ("path", "file", "command", "log")):
                    continue
                visit(child, f"{prefix}.{key}" if prefix else str(key))
        elif isinstance(value, (str, int, float, bool)) or value is None:
            lowered = prefix.lower()
            if any(token in lowered for token in ("status", "block", "count", "rows", "allowed", "tier")):
                summary[prefix] = _safe_text(value, config, 240) if isinstance(value, str) else value

    visit(manifest)
    return summary


def current_analysis_status(config: AppConfig, run_id: str | None = None) -> dict[str, Any]:
    selected = str(run_id or "").strip() or _latest_run_id(config)
    if not selected:
        return {"status": "no_runs"}
    record = _read_json(config.run_root / selected / "plantms_agent_run.json")
    if not record:
        return {"status": "run_not_found", "run_id": selected}
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    artifacts = record.get("artifacts") if isinstance(record.get("artifacts"), dict) else {}
    events = record.get("events") if isinstance(record.get("events"), list) else []
    payload: dict[str, Any] = {
        "run_id": _safe_text(record.get("run_id", selected), config, 120),
        "status": _safe_text(record.get("status"), config, 80),
        "message": _safe_text(record.get("message"), config),
        "sample": {
            key: _safe_text(request.get(key), config, 120)
            for key in (
                "plant",
                "plant_part",
                "flower_state",
                "polarity",
                "run_mode",
                "discovery_scope",
                "target_compound_classes",
                "dad_wavelengths",
            )
        },
        "blockers": [_safe_text(item, config, 240) for item in list(record.get("blockers") or [])[:20]],
        "artifact_keys": sorted(str(key) for key in artifacts)[:100],
        "recent_events": [
            {
                "step": _safe_text(item.get("step"), config, 100),
                "status": _safe_text(item.get("status"), config, 80),
                "message": _safe_text(item.get("message"), config, 240),
            }
            for item in events[-12:]
            if isinstance(item, dict)
        ],
    }
    manifest_value = str(artifacts.get("final_pipeline_manifest") or "").strip()
    if manifest_value:
        manifest_path = Path(manifest_value)
        if manifest_path.is_file():
            payload["final_manifest"] = _manifest_summary(manifest_path, config)
    return payload


def recent_runs(config: AppConfig) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for path in config.run_root.glob("*/plantms_agent_run.json"):
        payload = _read_json(path)
        if not payload:
            continue
        request = payload.get("request") if isinstance(payload.get("request"), dict) else {}
        rows.append(
            {
                "run_id": _safe_text(payload.get("run_id", path.parent.name), config, 120),
                "status": _safe_text(payload.get("status"), config, 80),
                "plant": _safe_text(request.get("plant"), config, 100),
                "polarity": _safe_text(request.get("polarity"), config, 20),
                "updated_at": float(payload.get("updated_at") or 0),
            }
        )
    rows.sort(key=lambda row: float(row["updated_at"]), reverse=True)
    return {"run_count": len(rows), "recent_runs": rows[:8]}


def environment_status(config: AppConfig) -> dict[str, Any]:
    report = build_environment_report(config)
    checks = []
    for item in report.get("checks", []):
        checks.append(
            {
                "label": _safe_text(item.get("label"), config, 120),
                "status": _safe_text(item.get("status"), config, 40),
                "required": bool(item.get("required")),
                "detail": _safe_text(item.get("detail"), config, 260),
            }
        )
    return {
        "edition": _safe_text(report.get("edition_label"), config, 80),
        "portable_general_ready": bool(report.get("portable_general_ready")),
        "sciex_enhanced_ready": bool(report.get("sciex_enhanced_ready")),
        "checks": checks[:40],
    }


def _public_planner_state(state: PlannerState, config: AppConfig) -> dict[str, Any]:
    payload = state.to_dict()
    for key in ("evidence_gaps", "blockers", "target_scripts", "expected_artifacts", "stop_conditions"):
        payload[key] = [_safe_text(value, config, 240) for value in payload.get(key, [])]
    return payload


def planner_status(config: AppConfig, run_id: str | None = None) -> dict[str, Any]:
    selected = str(run_id or "").strip() or _latest_run_id(config)
    if not selected:
        return _public_planner_state(derive_planner_state(None), config)
    record = _read_json(config.run_root / selected / "plantms_agent_run.json")
    return _public_planner_state(derive_planner_state(record), config)


def module_capability_status(config: AppConfig, run_id: str | None = None) -> dict[str, Any]:
    selected = str(run_id or "").strip() or _latest_run_id(config)
    record = _read_json(config.run_root / selected / "plantms_agent_run.json") if selected else {}
    state = derive_planner_state(record or None)
    report = assess_module_capabilities(
        record,
        current_stage=state.current_stage,
        completed_stages=state.completed_stages,
        knowledge_base_dir=config.knowledge_base_dir,
        tools_dir=config.tools_dir,
        skill_dir=config.skill_dir,
    )
    if selected:
        path = config.run_root / selected / "module_capability_report.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def _write_planner_decision(
    config: AppConfig,
    proposal: AgentAction,
    state: PlannerState,
    *,
    status: str,
) -> None:
    run_dir = config.run_root / proposal.source_run_id
    history_dir = run_dir / "planner_decisions"
    history_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 2,
        "decision_id": proposal.decision_id,
        "created_at": time.time(),
        "status": status,
        "source_run_id": proposal.source_run_id,
        "run_status": state.run_status,
        "current_stage": state.current_stage,
        "current_module": state.current_module,
        "completed_stages": list(state.completed_stages),
        "evidence_gaps": [_safe_text(value, config, 240) for value in state.evidence_gaps],
        "blockers": [_safe_text(value, config, 240) for value in state.blockers],
        "recommended_action": proposal.action,
        "planned_step": proposal.planned_step,
        "model_evidence_gap": proposal.evidence_gap,
        "reason": proposal.reason,
        "target_scripts": list(proposal.target_scripts),
        "expected_artifacts": list(proposal.expected_artifacts),
        "stop_conditions": list(proposal.stop_conditions),
        "allowed_actions_at_decision": list(state.allowed_actions),
        "user_confirmation_required": True,
        "scientific_authority": "deterministic_skill_artifacts",
    }
    record = _read_json(run_dir / "plantms_agent_run.json")
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    payload["analysis_preferences"] = {
        key: _safe_text(request.get(key), config, 160)
        for key in ("discovery_scope", "target_compound_classes", "dad_wavelengths")
    }
    capability_report = assess_module_capabilities(
        record,
        current_stage=state.current_stage,
        completed_stages=state.completed_stages,
        knowledge_base_dir=config.knowledge_base_dir,
        tools_dir=config.tools_dir,
        skill_dir=config.skill_dir,
    )
    payload["module_capabilities_at_decision"] = capability_report["modules"]
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    (history_dir / f"{proposal.decision_id}.json").write_text(serialized, encoding="utf-8")
    (run_dir / "planner_decision.json").write_text(serialized, encoding="utf-8")


def record_planner_feedback(
    config: AppConfig,
    proposal: AgentAction,
    outcome: str,
    *,
    correction_action: str = "",
    note: str = "",
) -> Path:
    if outcome not in {"accepted", "rejected", "corrected"}:
        raise ValueError(f"unsupported planner feedback outcome: {outcome}")
    if outcome == "corrected" and correction_action not in ACTION_RUN_MODES:
        raise ValueError("corrected planner feedback requires an allowlisted correction action")
    feedback_path = config.app_data_dir / "planner_feedback.jsonl"
    feedback_path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "schema_version": 1,
        "recorded_at": time.time(),
        "decision_id": proposal.decision_id,
        "source_run_id": proposal.source_run_id,
        "planned_step": proposal.planned_step,
        "proposed_action": proposal.action,
        "evidence_gap": proposal.evidence_gap,
        "outcome": outcome,
        "correction_action": correction_action,
        "note": _safe_text(note, config, 300),
    }
    with feedback_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return feedback_path


def _validated_action_proposal(
    config: AppConfig,
    run_id: str | None,
    action: str,
    reason: str,
    planned_step: str = "",
    evidence_gap: str = "",
    *,
    persist: bool = False,
    decision_id: str = "",
) -> AgentAction:
    selected = str(run_id or "").strip() or _latest_run_id(config)
    if not selected:
        raise AiAgentError("没有可执行建议的当前分析，请先在“新建分析”中填写样品信息。")
    record = _read_json(config.run_root / selected / "plantms_agent_run.json")
    if not record:
        raise AiAgentError("当前分析记录不存在，不能创建 AI 执行建议。")
    if str(record.get("status") or "") == "running":
        raise AiAgentError("当前分析仍在运行，不能并行启动重复流程。")
    if action not in ACTION_RUN_MODES:
        raise AiAgentError(f"不允许的 Agent 动作: {action}")
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    required = ("plant", "plant_part", "flower_state", "polarity", "raw_file", "raw_scan_file", "analysis_dir")
    missing = [key for key in required if not str(request.get(key) or "").strip()]
    if missing:
        raise AiAgentError(f"当前分析缺少必要输入，不能执行建议: {', '.join(missing)}")
    state = derive_planner_state(record)
    if action not in state.allowed_actions:
        allowed = ", ".join(state.allowed_actions) or "none"
        raise AiAgentError(f"当前 Planner 状态不允许动作 {action}; allowed={allowed}")
    selected_step = str(planned_step or state.current_stage).strip()
    if selected_step not in state.allowed_planned_steps:
        allowed_steps = ", ".join(state.allowed_planned_steps) or "none"
        raise AiAgentError(f"Planner 步骤与当前证据状态不一致: {selected_step}; allowed={allowed_steps}")
    target_mode = ACTION_RUN_MODES[action] or str(request.get("run_mode") or "intake_only")
    proposal = AgentAction(
        action=action,
        title=ACTION_TITLES[action],
        reason=_safe_text(reason, config, 300),
        source_run_id=selected,
        target_run_mode=target_mode,
        planned_step=selected_step,
        evidence_gap=_safe_text(evidence_gap or "; ".join(state.evidence_gaps), config, 300),
        target_scripts=state.target_scripts,
        expected_artifacts=state.expected_artifacts,
        stop_conditions=state.stop_conditions,
        decision_id=decision_id or uuid.uuid4().hex,
    )
    if persist:
        _write_planner_decision(config, proposal, state, status="awaiting_user_confirmation")
    return proposal


def execute_agent_action(
    config: AppConfig,
    proposal: AgentAction,
    *,
    controller: PlantMSAgent | None = None,
) -> AgentActionResult:
    """Execute a user-confirmed proposal through the deterministic run controller."""
    validated = _validated_action_proposal(
        config,
        proposal.source_run_id,
        proposal.action,
        proposal.reason,
        proposal.planned_step,
        proposal.evidence_gap,
        decision_id=proposal.decision_id,
    )
    source_path = config.run_root / validated.source_run_id / "plantms_agent_run.json"
    source = _read_json(source_path)
    request = source.get("request") if isinstance(source.get("request"), dict) else {}
    payload = dict(request)
    payload["run_mode"] = validated.target_run_mode
    payload["agent_requested_stage"] = validated.planned_step
    payload["agent_selected_action"] = validated.action
    local_controller = controller or PlantMSAgent(config)
    new_run = local_controller.create_run(payload, background=True)
    audit_path = config.run_root / new_run.run_id / "ai_action_authorization.json"
    audit_payload = {
        "schema_version": 1,
        "created_at": time.time(),
        "source_run_id": validated.source_run_id,
        "target_run_id": new_run.run_id,
        "action": validated.action,
        "planner_decision_id": validated.decision_id,
        "planned_step": validated.planned_step,
        "target_run_mode": validated.target_run_mode,
        "reason": validated.reason,
        "evidence_gap": validated.evidence_gap,
        "target_scripts": list(validated.target_scripts),
        "expected_artifacts": list(validated.expected_artifacts),
        "stop_conditions": list(validated.stop_conditions),
        "user_confirmed": True,
        "scientific_authority": "deterministic_skill_artifacts",
        "module_capability_report": "module_capability_report.json",
    }
    audit_path.write_text(json.dumps(audit_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    state = derive_planner_state(source)
    _write_planner_decision(config, validated, state, status="confirmed_and_submitted")
    record_planner_feedback(config, validated, "accepted")
    return AgentActionResult(new_run.run_id, validated.action, audit_path, validated.decision_id)


class PlantMSAiAgent:
    def __init__(
        self,
        config: AppConfig,
        *,
        client: Any | None = None,
        credential_store: OpenAICredentialStore | None = None,
    ) -> None:
        self.config = config
        self._client = client
        self.credential_store = credential_store or OpenAICredentialStore()
        self.history: list[dict[str, str]] = []

    def ask(self, message: str, run_id: str | None = None) -> AgentReply:
        user_text = message.strip()
        if not user_text:
            raise ValueError("Agent message cannot be empty")
        client = self._client or self._create_client()
        input_items: list[Any] = [*self.history, {"role": "user", "content": user_text}]
        tools_used: list[str] = []
        proposed_action: AgentAction | None = None
        planner_state_read = False
        module_capabilities_read = False

        for _round in range(MAX_TOOL_ROUNDS):
            try:
                response = client.responses.create(
                    model=self.config.ai_model,
                    instructions=AGENT_INSTRUCTIONS,
                    input=input_items,
                    tools=AGENT_TOOLS,
                    store=False,
                    reasoning={"effort": self.config.ai_reasoning_effort},
                    text={"verbosity": "medium"},
                    safety_identifier=f"plantms_{self.config.app_instance_id[:24]}",
                    max_output_tokens=1800,
                    parallel_tool_calls=False,
                )
            except Exception as exc:
                if _round == 0 and _tool_calling_unavailable(exc):
                    return self._ask_structured_planner(user_text, run_id, client)
                raise
            output_items = list(getattr(response, "output", []) or [])
            calls = [item for item in output_items if getattr(item, "type", "") == "function_call"]
            if not calls:
                text = str(getattr(response, "output_text", "") or "").strip()
                if not text:
                    raise AiAgentError("OpenAI response did not contain text")
                self.history.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": text}])
                self.history = self.history[-MAX_HISTORY_MESSAGES:]
                usage = getattr(response, "usage", None)
                usage_payload = usage.model_dump(exclude_none=True) if hasattr(usage, "model_dump") else {}
                return AgentReply(text, self.config.ai_model, tuple(tools_used), usage_payload, proposed_action)

            input_items.extend(self._serialize_output_item(item) for item in output_items)
            for call in calls:
                name = str(getattr(call, "name", ""))
                try:
                    arguments = json.loads(str(getattr(call, "arguments", "{}") or "{}"))
                except json.JSONDecodeError as exc:
                    raise AiAgentError(f"Tool {name} returned malformed JSON arguments") from exc
                if not isinstance(arguments, dict):
                    raise AiAgentError(f"Tool {name} returned unsupported arguments")
                tools_used.append(name)
                if name == "propose_analysis_action" and not planner_state_read:
                    raise AiAgentError("Agent must call get_planner_state before proposing an action")
                if name == "propose_analysis_action" and not module_capabilities_read:
                    raise AiAgentError("Agent must call get_module_capabilities before proposing an action")
                result = self._execute_tool(name, arguments, run_id)
                if name == "get_planner_state":
                    planner_state_read = True
                if name == "get_module_capabilities":
                    module_capabilities_read = True
                if name == "propose_analysis_action":
                    if proposed_action is not None:
                        raise AiAgentError("Agent proposed more than one action in a single reply")
                    proposal_payload = dict(result["proposal"])
                    for key in ("target_scripts", "expected_artifacts", "stop_conditions"):
                        proposal_payload[key] = tuple(proposal_payload.get(key) or [])
                    proposed_action = AgentAction(**proposal_payload)
                input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": str(getattr(call, "call_id", "")),
                        "output": json.dumps(result, ensure_ascii=False),
                    }
                )
        raise AiAgentError(f"Agent exceeded the {MAX_TOOL_ROUNDS}-round tool limit")

    def _ask_structured_planner(self, user_text: str, run_id: str | None, client: Any) -> AgentReply:
        state = planner_status(self.config, run_id)
        modules = module_capability_status(self.config, run_id)
        context = {
            "user_request": _safe_text(user_text, self.config, 600),
            "planner_state": state,
            "module_capabilities": modules,
            "output_contract": {
                "reply": "concise Chinese explanation",
                "action": list(state.get("allowed_actions") or []) + [None],
                "planned_step": list(state.get("allowed_planned_steps") or []),
                "evidence_gap": "one current evidence gap or empty string",
                "reason": "evidence-grounded reason",
            },
        }
        response = client.responses.create(
            model=self.config.ai_model,
            instructions=STRUCTURED_PLANNER_INSTRUCTIONS,
            input=json.dumps(context, ensure_ascii=False),
            store=False,
            reasoning={"effort": self.config.ai_reasoning_effort},
            text={"verbosity": "medium"},
            safety_identifier=f"plantms_{self.config.app_instance_id[:24]}",
            max_output_tokens=900,
        )
        payload = _parse_json_object(str(getattr(response, "output_text", "") or ""))
        required = {"reply", "action", "planned_step", "evidence_gap", "reason"}
        if set(payload) != required:
            raise AiAgentError("结构化 Planner 返回字段与固定协议不一致")
        action_value = payload.get("action")
        proposed_action: AgentAction | None = None
        if action_value is not None:
            proposed_action = _validated_action_proposal(
                self.config,
                run_id,
                str(action_value),
                str(payload.get("reason") or ""),
                str(payload.get("planned_step") or ""),
                str(payload.get("evidence_gap") or ""),
                persist=True,
            )
        reply_text = str(payload.get("reply") or "").strip()
        if not reply_text:
            raise AiAgentError("结构化 Planner 没有返回解释文本")
        self.history.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": reply_text}])
        self.history = self.history[-MAX_HISTORY_MESSAGES:]
        usage = getattr(response, "usage", None)
        usage_payload = usage.model_dump(exclude_none=True) if hasattr(usage, "model_dump") else {}
        return AgentReply(
            reply_text,
            self.config.ai_model,
            ("structured_planner_fallback",),
            usage_payload,
            proposed_action,
        )

    def reset(self) -> None:
        self.history.clear()

    def check_connection(self) -> ConnectionCheckResult:
        """Verify credentials and mandatory tool-calling without sending study data."""
        client = self._client or self._create_client()
        try:
            response = client.responses.create(
                model=self.config.ai_model,
                instructions="Call plantms_connection_probe exactly once with an empty object.",
                input="PlantMS credential and tool-capability check. No study data is included.",
                tools=[CONNECTION_PROBE_TOOL],
                tool_choice={"type": "function", "name": "plantms_connection_probe"},
                parallel_tool_calls=False,
                store=False,
                safety_identifier=f"plantms_{self.config.app_instance_id[:24]}",
                max_output_tokens=64,
            )
        except Exception as exc:
            if not _tool_calling_unavailable(exc):
                raise
            fallback = client.responses.create(
                model=self.config.ai_model,
                instructions='Return exactly this JSON object: {"status":"OK"}',
                input="PlantMS structured Planner capability check. No study data is included.",
                store=False,
                # Reasoning models may spend the small budget on hidden
                # reasoning before emitting the fixed JSON response.
                max_output_tokens=512,
            )
            payload = _parse_json_object(str(getattr(fallback, "output_text", "") or ""))
            if payload != {"status": "OK"}:
                raise AiAgentError("所选模型不能完成结构化 Planner 探针")
            return ConnectionCheckResult(
                model=self.config.ai_model,
                status="verified_structured_planner",
                mode="structured_json",
            )
        calls = [
            item
            for item in list(getattr(response, "output", []) or [])
            if getattr(item, "type", "") == "function_call"
            and getattr(item, "name", "") == "plantms_connection_probe"
        ]
        if len(calls) != 1:
            raise AiAgentError("所选模型没有完成 Responses 工具调用，不能用于 PlantMS Planner")
        return ConnectionCheckResult(model=self.config.ai_model, status="verified_tool_call", mode="tool_calling")

    def list_models(self) -> ModelListResult:
        """Read model identifiers from the configured service without study data."""
        client = self._client or self._create_client()
        response = client.models.list()
        model_ids = sorted(
            {
                str(getattr(item, "id", "") or "").strip()
                for item in list(getattr(response, "data", []) or [])
                if str(getattr(item, "id", "") or "").strip()
            },
            key=str.lower,
        )
        if not model_ids:
            raise AiAgentError("当前 API 服务没有返回可用模型")
        return ModelListResult(models=tuple(model_ids), base_url=self.config.ai_base_url)

    def _create_client(self) -> Any:
        api_key, _source = self.credential_store.get()
        if not api_key:
            raise AiAgentNotConfigured("请先在 AI Agent 页面保存 OpenAI API Key，或设置 OPENAI_API_KEY。")
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise AiAgentError("OpenAI SDK is not installed in this build") from exc
        return OpenAI(
            api_key=api_key,
            base_url=self.config.ai_base_url,
            timeout=90.0,
            max_retries=2,
        )

    def _execute_tool(self, name: str, arguments: dict[str, Any], run_id: str | None) -> dict[str, Any]:
        if name == "get_current_analysis_status":
            if arguments:
                raise AiAgentError(f"Tool {name} does not accept arguments")
            return current_analysis_status(self.config, run_id)
        if name == "get_recent_runs":
            if arguments:
                raise AiAgentError(f"Tool {name} does not accept arguments")
            return recent_runs(self.config)
        if name == "get_environment_status":
            if arguments:
                raise AiAgentError(f"Tool {name} does not accept arguments")
            return environment_status(self.config)
        if name == "get_planner_state":
            if arguments:
                raise AiAgentError(f"Tool {name} does not accept arguments")
            return planner_status(self.config, run_id)
        if name == "get_module_capabilities":
            if arguments:
                raise AiAgentError(f"Tool {name} does not accept arguments")
            return module_capability_status(self.config, run_id)
        if name == "propose_analysis_action":
            required = {"action", "planned_step", "evidence_gap", "reason"}
            if set(arguments) != required:
                raise AiAgentError("Action proposal must match the strict Planner schema")
            proposal = _validated_action_proposal(
                self.config,
                run_id,
                str(arguments["action"]),
                str(arguments["reason"]),
                str(arguments["planned_step"]),
                str(arguments["evidence_gap"]),
                persist=True,
            )
            return {
                "status": "awaiting_user_confirmation",
                "proposal": {
                    "action": proposal.action,
                    "title": proposal.title,
                    "reason": proposal.reason,
                    "source_run_id": proposal.source_run_id,
                    "target_run_mode": proposal.target_run_mode,
                    "planned_step": proposal.planned_step,
                    "evidence_gap": proposal.evidence_gap,
                    "target_scripts": list(proposal.target_scripts),
                    "expected_artifacts": list(proposal.expected_artifacts),
                    "stop_conditions": list(proposal.stop_conditions),
                    "decision_id": proposal.decision_id,
                },
            }
        raise AiAgentError(f"Unknown Agent tool: {name}")

    @staticmethod
    def _serialize_output_item(item: Any) -> Any:
        if hasattr(item, "model_dump"):
            return item.model_dump(exclude_none=True)
        if isinstance(item, dict):
            return item
        raise AiAgentError(f"Unsupported response output item: {type(item).__name__}")
