from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from plantms_agent.ai_agent import (
    AgentAction,
    AiAgentError,
    AiAgentNotConfigured,
    PlantMSAiAgent,
    contains_openai_key,
    current_analysis_status,
    execute_agent_action,
    planner_status,
    public_agent_error,
    record_planner_feedback,
    redact_sensitive_error,
    _tool_calling_unavailable,
)
from plantms_agent.config import AppConfig, normalize_ai_base_url, normalize_literature_ai_model
from plantms_agent.credential_store import OpenAICredentialStore


class _OutputItem(SimpleNamespace):
    def model_dump(self, exclude_none: bool = True) -> dict[str, object]:
        return dict(self.__dict__)


class _Usage:
    def model_dump(self, exclude_none: bool = True) -> dict[str, int]:
        return {"total_tokens": 42}


class _FakeResponses:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            call = _OutputItem(
                type="function_call",
                name="get_current_analysis_status",
                arguments="{}",
                call_id="call-1",
            )
            return SimpleNamespace(output=[call], output_text="", usage=_Usage())
        return SimpleNamespace(output=[], output_text="根据本地状态，当前没有可确认的主表结果。", usage=_Usage())


class _FakeClient:
    def __init__(self) -> None:
        self.responses = _FakeResponses()


class _ActionResponses:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            call = _OutputItem(
                type="function_call",
                name="get_planner_state",
                arguments="{}",
                call_id="call-planner-1",
            )
            return SimpleNamespace(output=[call], output_text="", usage=_Usage())
        if len(self.calls) == 2:
            call = _OutputItem(
                type="function_call",
                name="get_module_capabilities",
                arguments="{}",
                call_id="call-modules-2",
            )
            return SimpleNamespace(output=[call], output_text="", usage=_Usage())
        if len(self.calls) == 3:
            call = _OutputItem(
                type="function_call",
                name="propose_analysis_action",
                arguments=json.dumps(
                    {
                        "action": "run_full_pipeline",
                        "planned_step": "sample_intake",
                        "evidence_gap": "missing_artifact:strict_entry_gate_manifest.json",
                        "reason": "入口信息完整，需要运行确定性证据流程。",
                    },
                    ensure_ascii=False,
                ),
                call_id="call-action-3",
            )
            return SimpleNamespace(output=[call], output_text="", usage=_Usage())
        return SimpleNamespace(output=[], output_text="建议启动完整流程，等待用户确认。", usage=_Usage())


class _ActionClient:
    def __init__(self) -> None:
        self.responses = _ActionResponses()


class _ConnectionResponses:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        call = _OutputItem(
            type="function_call",
            name="plantms_connection_probe",
            arguments="{}",
            call_id="connection-probe",
        )
        return SimpleNamespace(output=[call], output_text="", usage=_Usage())


class _ConnectionClient:
    def __init__(self) -> None:
        self.responses = _ConnectionResponses()
        self.models = SimpleNamespace(
            list=lambda: SimpleNamespace(
                data=[SimpleNamespace(id="gpt-z"), SimpleNamespace(id="gpt-a"), SimpleNamespace(id="gpt-a")]
            )
        )


class _StructuredPlannerResponses:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if kwargs.get("tools"):
            raise RuntimeError("Error code: 502 - Upstream request failed")
        payload = {
            "reply": "入口已经落地，下一步执行完整确定性流程。",
            "action": "run_full_pipeline",
            "planned_step": "sample_intake",
            "evidence_gap": "missing_artifact:strict_entry_gate_manifest.json",
            "reason": "当前白名单允许完整流程。",
        }
        return SimpleNamespace(output=[], output_text=json.dumps(payload, ensure_ascii=False), usage=_Usage())


class _StructuredPlannerClient:
    def __init__(self) -> None:
        self.responses = _StructuredPlannerResponses()


class _StructuredConnectionResponses:
    def create(self, **kwargs: object) -> object:
        if kwargs.get("tools"):
            raise RuntimeError("Error code: 502 - Upstream request failed")
        return SimpleNamespace(output=[], output_text='{"status":"OK"}', usage=_Usage())


class _StructuredConnectionClient:
    def __init__(self) -> None:
        self.responses = _StructuredConnectionResponses()


class _FakeController:
    def __init__(self, run_root: Path) -> None:
        self.run_root = run_root
        self.payloads: list[dict[str, object]] = []

    def create_run(self, payload: dict[str, object], background: bool = True) -> object:
        self.payloads.append(payload)
        run_id = "new-run"
        (self.run_root / run_id).mkdir(parents=True)
        return SimpleNamespace(run_id=run_id)


class _EmptyCredentialStore:
    def get(self) -> tuple[str, str]:
        return "", "not configured"


class AiAgentTests(unittest.TestCase):
    @staticmethod
    def _write_run(root: Path, *, status: str = "blocked", run_mode: str = "intake_only") -> Path:
        run = root / "runs" / "run-1"
        run.mkdir(parents=True)
        record = {
            "run_id": "run-1",
            "status": status,
            "updated_at": 1,
            "request": {
                "plant": "citron",
                "plant_part": "peel",
                "flower_state": "nonflower",
                "polarity": "NEG",
                "raw_file": str(root / "sample.wiff"),
                "raw_scan_file": str(root / "sample.wiff.scan"),
                "analysis_dir": str(root / "analysis"),
                "run_mode": run_mode,
                "discovery_scope": "ms_first",
            },
        }
        (run / "plantms_agent_run.json").write_text(json.dumps(record), encoding="utf-8")
        return run

    def test_environment_key_has_precedence(self) -> None:
        with mock.patch.dict(os.environ, {"PLANTMS_OPENAI_API_KEY": "test-secret"}, clear=True):
            value, source = OpenAICredentialStore().get()
        self.assertEqual(value, "test-secret")
        self.assertEqual(source, "PLANTMS_OPENAI_API_KEY")

    def test_invalid_key_error_is_replaced_before_display(self) -> None:
        leaked = (
            "Error code: 401 - {'error': {'message': 'Incorrect API key provided: "
            "sk-test123******************************xyz.', 'code': 'invalid_api_key'}}"
        )
        public = public_agent_error(leaked)
        self.assertIn("API Key 无效", public)
        self.assertNotIn("sk-test123", public)
        self.assertNotIn("67IV", public)

    def test_generic_secret_redaction_covers_key_and_bearer_headers(self) -> None:
        raw = "api_key='sk-proj-abcdefghijklmnopqrstuvwxyz' Authorization: Bearer token-value"
        redacted = redact_sensitive_error(raw)
        self.assertNotIn("sk-proj", redacted)
        self.assertNotIn("token-value", redacted)
        self.assertIn("[REDACTED", redacted)

    def test_chat_key_detection_blocks_likely_openai_keys(self) -> None:
        self.assertTrue(contains_openai_key("use sk-proj-abcdefghijklmnopqrstuvwxyz please"))
        self.assertFalse(contains_openai_key("explain API key storage"))

    def test_connection_check_sends_only_fixed_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            client = _ConnectionClient()
            agent = PlantMSAiAgent(config, client=client)
            result = agent.check_connection()
            self.assertEqual(result.status, "verified_tool_call")
            call = client.responses.calls[0]
            self.assertFalse(call["store"])
            self.assertEqual(call["tools"][0]["name"], "plantms_connection_probe")
            self.assertEqual(call["tool_choice"]["name"], "plantms_connection_probe")
            self.assertIn("No study data", str(call["input"]))

    def test_model_list_returns_unique_sorted_server_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                run_root=root / "runs",
                config_path=root / "config.json",
                ai_base_url="https://gateway.example/v1",
            )
            result = PlantMSAiAgent(config, client=_ConnectionClient()).list_models()
            self.assertEqual(result.models, ("gpt-a", "gpt-z"))
            self.assertEqual(result.base_url, "https://gateway.example/v1")

    def test_connection_accepts_validated_structured_planner_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            result = PlantMSAiAgent(config, client=_StructuredConnectionClient()).check_connection()
            self.assertEqual(result.status, "verified_structured_planner")
            self.assertEqual(result.mode, "structured_json")

    def test_deepseek_thinking_tool_choice_error_uses_structured_fallback(self) -> None:
        self.assertTrue(
            _tool_calling_unavailable(
                "Error code: 400 - Thinking mode does not support this tool_choice"
            )
        )

    def test_structured_planner_fallback_is_locally_validated_and_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            client = _StructuredPlannerClient()
            reply = PlantMSAiAgent(config, client=client).ask("继续完整分析", "run-1")
            self.assertEqual(reply.tools_used, ("structured_planner_fallback",))
            self.assertIsNotNone(reply.proposed_action)
            assert reply.proposed_action is not None
            self.assertEqual(reply.proposed_action.action, "run_full_pipeline")
            self.assertEqual(
                reply.proposed_action.target_scripts,
                ("run_lcmsms_analysis_agent.py", "strict_entry_gate.py"),
            )
            decision = json.loads((root / "runs" / "run-1" / "planner_decision.json").read_text(encoding="utf-8"))
            self.assertEqual(decision["status"], "awaiting_user_confirmation")
            self.assertEqual(decision["recommended_action"], "run_full_pipeline")
            self.assertNotIn("raw_file", json.dumps(client.responses.calls[1], ensure_ascii=False))

    def test_structured_planner_rejects_unknown_action(self) -> None:
        class _UnsafeResponses:
            def create(self, **kwargs: object) -> object:
                if kwargs.get("tools"):
                    raise RuntimeError("Error code: 502 - Upstream request failed")
                payload = {
                    "reply": "绕过门控。",
                    "action": "run_arbitrary_shell",
                    "planned_step": "sample_intake",
                    "evidence_gap": "",
                    "reason": "不允许的动作。",
                }
                return SimpleNamespace(output=[], output_text=json.dumps(payload), usage=_Usage())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            client = SimpleNamespace(responses=_UnsafeResponses())
            with self.assertRaisesRegex(AiAgentError, "不允许"):
                PlantMSAiAgent(config, client=client).ask("继续", "run-1")
            self.assertFalse((root / "runs" / "run-1" / "planner_decision.json").exists())

    def test_client_uses_configured_api_base_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                config_path=root / "config.json",
                ai_base_url="https://gateway.example/v1",
            )
            store = SimpleNamespace(get=lambda: ("sk-test-abcdefghijklmnopqrstuvwxyz", "test"))
            with mock.patch("openai.OpenAI") as constructor:
                PlantMSAiAgent(config, credential_store=store)._create_client()
            self.assertEqual(constructor.call_args.kwargs["base_url"], "https://gateway.example/v1")

    def test_api_base_url_normalization_and_transport_gate(self) -> None:
        self.assertEqual(normalize_ai_base_url("https://gateway.example"), "https://gateway.example/v1")
        self.assertEqual(normalize_ai_base_url("http://localhost:8080"), "http://localhost:8080/v1")
        with self.assertRaises(ValueError):
            normalize_ai_base_url("http://gateway.example/v1")
        with self.assertRaises(ValueError):
            normalize_ai_base_url("https://user:secret@gateway.example/v1")

    def test_credential_store_rejects_obviously_invalid_format_before_write(self) -> None:
        with self.assertRaises(ValueError):
            OpenAICredentialStore().save("not-an-openai-key")
        with self.assertRaises(ValueError):
            OpenAICredentialStore().save("sk-short")

    def test_context_excludes_paths_and_raw_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = root / "runs"
            run = runs / "run-1"
            run.mkdir(parents=True)
            raw = root / "private" / "sample.wiff"
            record = {
                "run_id": "run-1",
                "status": "blocked",
                "updated_at": 1,
                "message": f"Cannot open {raw}",
                "request": {
                    "plant": "citron",
                    "plant_part": "peel",
                    "flower_state": "nonflower",
                    "polarity": "NEG",
                    "run_mode": "final_pipeline",
                    "discovery_scope": "parallel",
                    "raw_file": str(raw),
                },
                "blockers": [f"missing:{raw}"],
                "artifacts": {"conversion_log": str(root / "secret" / "conversion.log")},
                "events": [{"step": "conversion", "status": "blocked", "message": f"Missing {raw}"}],
            }
            (run / "plantms_agent_run.json").write_text(json.dumps(record), encoding="utf-8")
            config = AppConfig(run_root=runs, config_path=root / "appdata" / "config.json")
            payload = current_analysis_status(config, "run-1")
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn(str(root), serialized)
            self.assertNotIn("sample.wiff", serialized)
            self.assertNotIn("raw_file", serialized)
            self.assertIn("conversion_log", serialized)

    def test_responses_tool_loop_returns_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            client = _FakeClient()
            agent = PlantMSAiAgent(config, client=client)
            reply = agent.ask("当前分析能不能用于论文？")
            self.assertIn("没有可确认", reply.text)
            self.assertEqual(reply.tools_used, ("get_current_analysis_status",))
            self.assertEqual(len(client.responses.calls), 2)
            second_input = client.responses.calls[1]["input"]
            self.assertTrue(any(item.get("type") == "function_call_output" for item in second_input))
            self.assertFalse(client.responses.calls[0]["store"])
            self.assertTrue(all("max_tool_calls" not in call for call in client.responses.calls))

    def test_missing_key_fails_without_touching_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAiAgent(config, credential_store=_EmptyCredentialStore())
            with self.assertRaises(AiAgentNotConfigured):
                agent.ask("检查当前状态")
            self.assertFalse(config.run_root.exists())

    def test_agent_can_only_propose_an_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            client = _ActionClient()
            agent = PlantMSAiAgent(config, client=client)
            reply = agent.ask("继续完成当前分析", "run-1")
            self.assertIsNotNone(reply.proposed_action)
            assert reply.proposed_action is not None
            self.assertEqual(reply.proposed_action.action, "run_full_pipeline")
            self.assertEqual(reply.proposed_action.planned_step, "sample_intake")
            self.assertEqual(reply.proposed_action.target_run_mode, "final_pipeline")
            self.assertFalse((root / "runs" / "new-run").exists())
            self.assertIn("propose_analysis_action", reply.tools_used)
            self.assertEqual(
                reply.tools_used[:3],
                ("get_planner_state", "get_module_capabilities", "propose_analysis_action"),
            )
            latest = root / "runs" / "run-1" / "planner_decision.json"
            self.assertTrue(latest.exists())
            decision = json.loads(latest.read_text(encoding="utf-8"))
            self.assertEqual(decision["status"], "awaiting_user_confirmation")
            self.assertEqual(decision["planned_step"], "sample_intake")

    def test_confirmed_action_clones_request_and_writes_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            controller = _FakeController(config.run_root)
            proposal = AgentAction(
                action="run_full_pipeline",
                title="启动完整证据流程",
                reason="入口信息完整。",
                source_run_id="run-1",
                target_run_mode="final_pipeline",
            )
            result = execute_agent_action(config, proposal, controller=controller)
            self.assertEqual(result.run_id, "new-run")
            self.assertEqual(controller.payloads[0]["run_mode"], "final_pipeline")
            audit = json.loads(result.audit_path.read_text(encoding="utf-8"))
            self.assertTrue(audit["user_confirmed"])
            self.assertEqual(audit["scientific_authority"], "deterministic_skill_artifacts")
            self.assertEqual(audit["planned_step"], "sample_intake")
            self.assertNotIn("api_key", json.dumps(audit).lower())
            feedback = (root / "planner_feedback.jsonl").read_text(encoding="utf-8")
            self.assertIn('"outcome": "accepted"', feedback)

    def test_planner_state_exposes_next_scripts_without_private_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root)
            config = AppConfig(run_root=root / "runs", config_path=root / "appdata" / "config.json")
            payload = planner_status(config, "run-1")
            self.assertEqual(payload["current_stage"], "sample_intake")
            self.assertIn("run_full_pipeline", payload["allowed_actions"])
            self.assertIn("run_lcmsms_analysis_agent.py", payload["target_scripts"])
            self.assertNotIn(str(root), json.dumps(payload, ensure_ascii=False))

    def test_planner_rejects_action_while_run_is_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root, status="running")
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            agent = PlantMSAiAgent(config, client=_ActionClient())
            with self.assertRaises(AiAgentError):
                agent.ask("继续", "run-1")

    def test_agent_cannot_propose_before_reading_planner_state(self) -> None:
        class _DirectProposalResponses:
            def create(self, **kwargs: object) -> object:
                call = _OutputItem(
                    type="function_call",
                    name="propose_analysis_action",
                    arguments=json.dumps(
                        {
                            "action": "run_full_pipeline",
                            "planned_step": "sample_intake",
                            "evidence_gap": "missing_artifact:analysis_route.json",
                            "reason": "继续分析",
                        }
                    ),
                    call_id="unsafe-direct-proposal",
                )
                return SimpleNamespace(output=[call], output_text="", usage=_Usage())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root)
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            client = SimpleNamespace(responses=_DirectProposalResponses())
            with self.assertRaisesRegex(AiAgentError, "get_planner_state"):
                PlantMSAiAgent(config, client=client).ask("继续", "run-1")

    def test_rejected_planner_feedback_is_local_and_structured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(run_root=root / "runs", config_path=root / "appdata" / "config.json")
            proposal = AgentAction(
                action="run_intake_gate",
                title="入口检查",
                reason="检查入口",
                source_run_id="run-1",
                target_run_mode="intake_only",
                planned_step="sample_intake",
                evidence_gap="missing_artifact:analysis_route.json",
                decision_id="decision-1",
            )
            path = record_planner_feedback(config, proposal, "rejected", note="应先补充样品信息")
            row = json.loads(path.read_text(encoding="utf-8").strip())
            self.assertEqual(row["outcome"], "rejected")
            self.assertEqual(row["decision_id"], "decision-1")

    def test_action_is_rejected_while_source_run_is_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root, status="running")
            config = AppConfig(run_root=root / "runs", config_path=root / "config.json")
            proposal = AgentAction(
                action="retry_current_module",
                title="按当前路线重新运行",
                reason="重试。",
                source_run_id="run-1",
                target_run_mode="intake_only",
            )
            with self.assertRaises(AiAgentError):
                execute_agent_action(config, proposal, controller=_FakeController(config.run_root))

    def test_config_never_serializes_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                config_path=root / "config.json",
                ai_base_url="https://gateway.example/v1",
                ai_model="gpt-5.6-terra",
            )
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "must-not-land"}, clear=False):
                config.save()
            text = config.config_path.read_text(encoding="utf-8")
            self.assertNotIn("must-not-land", text)
            self.assertNotIn("api_key", text.lower())
            self.assertIn('"schema_version": 7', text)
            self.assertIn('"literature_ai_model": "gpt-5.6-terra"', text)
            self.assertIn('"ai_base_url": "https://gateway.example/v1"', text)

    def test_legacy_model_normalizer_does_not_switch_selected_model(self) -> None:
        self.assertEqual(normalize_literature_ai_model("gpt-5.4-nano"), "gpt-5.4-nano")
        self.assertEqual(normalize_literature_ai_model("gpt-5.4-mini"), "gpt-5.4-mini")


if __name__ == "__main__":
    unittest.main()
