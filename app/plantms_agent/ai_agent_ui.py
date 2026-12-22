from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget
from qfluentwidgets import (
    CardWidget,
    CaptionLabel,
    ComboBox,
    EditableComboBox,
    FluentIcon as FIF,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
)

from .ai_agent import (
    ACTION_TITLES,
    AgentAction,
    AgentActionResult,
    AgentReply,
    ConnectionCheckResult,
    ModelListResult,
    PlantMSAiAgent,
    contains_openai_key,
    execute_agent_action,
    module_capability_status,
    public_agent_error,
    record_planner_feedback,
)
from .config import AppConfig
from .literature_scanner import MiniLiteratureExtractor
from .credential_store import CredentialStoreError, OpenAICredentialStore
from .planner import STAGE_BY_KEY
from .workspace_theme import apply_workspace_theme, page_layout, page_title


class _AgentSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    action_finished = Signal(object)
    action_failed = Signal(str)
    credential_checked = Signal(object)
    credential_failed = Signal(str)
    models_loaded = Signal(object)
    models_failed = Signal(str)


class AiAgentPage(QWidget):
    def __init__(
        self,
        config: AppConfig,
        current_run_id: Callable[[], str | None],
        config_updated: Callable[[AppConfig], None],
        run_started: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.config = config
        self.current_run_id = current_run_id
        self.config_updated = config_updated
        self.run_started = run_started
        self.credential_store = OpenAICredentialStore()
        self.agent = PlantMSAiAgent(config, credential_store=self.credential_store)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="plantms-ai-agent")
        self.signals = _AgentSignals(self)
        self.signals.finished.connect(self._finish_request)
        self.signals.failed.connect(self._fail_request)
        self.signals.action_finished.connect(self._finish_action)
        self.signals.action_failed.connect(self._fail_action)
        self.signals.credential_checked.connect(self._finish_credential_check)
        self.signals.credential_failed.connect(self._fail_credential_check)
        self.signals.models_loaded.connect(self._finish_model_list)
        self.signals.models_failed.connect(self._fail_model_list)
        self._future: Future[AgentReply] | None = None
        self._action_future: Future[AgentActionResult] | None = None
        self._credential_future: Future[ConnectionCheckResult] | None = None
        self._models_future: Future[ModelListResult] | None = None
        self._pending_action: AgentAction | None = None
        self._credential_state = "unverified"
        self._build()
        apply_workspace_theme(self, embedded=True)
        self._refresh_key_status()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.content_scroll = QScrollArea()
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        page_layout(layout)
        self.content_scroll.setWidget(content)
        outer.addWidget(self.content_scroll)

        header = CardWidget()
        header.setStyleSheet("CardWidget{background:#f8fafc;border:1px solid #dfe5ec;border-radius:8px;}")
        header_box = QVBoxLayout(header)
        header_box.setContentsMargins(14, 10, 14, 10)
        header_box.setSpacing(4)
        heading_row = QHBoxLayout()
        title = QLabel("AI 协作")
        page_title(title)
        heading_row.addWidget(title)
        heading_row.addStretch(1)
        settings_toggle = PushButton(FIF.SETTING, "连接与模型")
        self.settings_toggle = settings_toggle
        settings_toggle.setCheckable(True)
        heading_row.addWidget(settings_toggle)
        header_box.addLayout(heading_row)
        description = CaptionLabel(
            "AI 负责理解、规划和诊断；峰检测、MS1-MS2 关联、证据门禁与最终表仍由本地 Skill 脚本决定。"
        )
        description.setWordWrap(True)
        description.setStyleSheet("color:#667085;")
        header_box.addWidget(description)
        privacy = CaptionLabel(
            "仅发送脱敏状态摘要：不上传 WIFF、SCAN、mzML、MGF、完整结果表、个人路径或 API Key。请求由你选择的 API 服务处理。"
        )
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color:#0f5f58;font-weight:700;")
        header_box.addWidget(privacy)
        layout.addWidget(header)

        settings = CardWidget()
        settings.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}")
        settings_box = QVBoxLayout(settings)
        settings_box.setContentsMargins(14, 11, 14, 11)
        settings_box.setSpacing(7)
        settings_box.addWidget(StrongBodyLabel("统一模型与凭据"))

        endpoint_row = QHBoxLayout()
        endpoint_row.addWidget(CaptionLabel("API 地址"))
        self.base_url_input = LineEdit()
        self.base_url_input.setText(self.config.ai_base_url)
        self.base_url_input.setPlaceholderText("https://api.openai.com/v1")
        endpoint_row.addWidget(self.base_url_input, 1)
        self.model_refresh_button = PushButton(FIF.SYNC, "读取模型")
        self.model_refresh_button.clicked.connect(self._refresh_models)
        endpoint_row.addWidget(self.model_refresh_button)
        settings_box.addLayout(endpoint_row)

        model_row = QHBoxLayout()
        model_row.addWidget(CaptionLabel("统一模型"))
        self.model_input = EditableComboBox()
        self.model_input.addItem(self.config.ai_model)
        self.model_input.setCurrentText(self.config.ai_model)
        self.model_input.setPlaceholderText("先读取模型，或输入模型 ID")
        model_row.addWidget(self.model_input, 1)
        model_row.addWidget(CaptionLabel("规划推理"))
        self.reasoning_input = ComboBox()
        self.reasoning_input.addItems(["low", "medium", "high", "xhigh", "max"])
        self.reasoning_input.setCurrentText(self.config.ai_reasoning_effort)
        model_row.addWidget(self.reasoning_input)
        self.save_model_button = PushButton(FIF.SAVE, "保存设置")
        self.save_model_button.clicked.connect(self._save_model_settings)
        model_row.addWidget(self.save_model_button)
        settings_box.addLayout(model_row)

        settings_note = CaptionLabel("所有已接入 AI 的任务共用这一个模型、地址和凭据。保存后同步到规划、诊断、咨询和文献提取；不自动换模型，在途任务保留启动时的设置。")
        settings_note.setWordWrap(True)
        settings_box.addWidget(settings_note)

        key_row = QHBoxLayout()
        self.key_input = LineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("OpenAI API Key（不会写入 config.json）")
        key_row.addWidget(self.key_input, 1)
        save_key = PrimaryPushButton("保存到 Windows 凭据")
        save_key.clicked.connect(self._save_key)
        self.test_key_button = PushButton("测试全部AI能力")
        self.test_key_button.clicked.connect(self._test_key)
        remove_key = PushButton("移除凭据")
        remove_key.clicked.connect(self._remove_key)
        key_row.addWidget(save_key)
        key_row.addWidget(self.test_key_button)
        key_row.addWidget(remove_key)
        settings_box.addLayout(key_row)
        self.key_status = CaptionLabel("")
        settings_box.addWidget(self.key_status)
        settings.setVisible(False)
        settings_toggle.toggled.connect(settings.setVisible)
        layout.addWidget(settings)

        conversation = CardWidget()
        conversation.setStyleSheet("CardWidget{background:#ffffff;border:1px solid #dfe5ec;border-radius:8px;}")
        conversation_box = QVBoxLayout(conversation)
        conversation_box.setContentsMargins(14, 11, 14, 12)
        conversation_box.setSpacing(9)
        toolbar = QHBoxLayout()
        toolbar.addWidget(StrongBodyLabel("分析协作"))
        toolbar.addStretch(1)
        reset_button = PushButton("清空会话")
        reset_button.clicked.connect(self._reset_chat)
        toolbar.addWidget(reset_button)
        conversation_box.addLayout(toolbar)

        prompt_chips = QHBoxLayout()
        prompt_chips.setSpacing(6)
        for label, question in [
            ("当前状态", "概括当前分析状态和已完成的证据阶段。"),
            ("阻塞原因", "当前分析卡在哪里？给出直接原因。"),
            ("下一证据", "下一步最应该补充哪项证据？"),
            ("环境检查", "检查当前软件环境和不可用模块。"),
        ]:
            chip = PushButton(label)
            chip.setFixedHeight(30)
            chip.clicked.connect(lambda _checked=False, text=question: self.prompt.setPlainText(text))
            prompt_chips.addWidget(chip)
        prompt_chips.addStretch(1)
        conversation_box.addLayout(prompt_chips)

        self.chat = QPlainTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setMinimumHeight(220)
        self.chat.setPlaceholderText("在这里询问当前分析状态、阻塞原因、下一步证据或软件环境。")
        self.chat.setStyleSheet(
            "QPlainTextEdit{background:#f8fafc;color:#101828;border:1px solid #dfe5ec;"
            "border-radius:8px;padding:10px;font-family:'Microsoft YaHei UI';font-size:13px;}"
        )
        conversation_box.addWidget(self.chat, 1)

        prompt_row = QHBoxLayout()
        self.prompt = QPlainTextEdit()
        self.prompt.setFixedHeight(68)
        self.prompt.setPlaceholderText("例如：当前分析为什么只能 screening_only？下一步先补什么证据？")
        self.prompt.setStyleSheet("QPlainTextEdit{background:#ffffff;border:1px solid #cfd7e3;border-radius:8px;padding:8px;}")
        self.send_button = PrimaryPushButton("发送")
        self.send_button.setFixedSize(88, 68)
        self.send_button.setProperty("preserveVisualHeight", True)
        self.send_button.clicked.connect(self._send)
        prompt_row.addWidget(self.prompt, 1)
        prompt_row.addWidget(self.send_button)
        conversation_box.addLayout(prompt_row)
        self.request_status = CaptionLabel("状态工具只读；分析动作必须经过确认并由本地控制器执行")
        self.request_status.setStyleSheet("color:#667085;")
        conversation_box.addWidget(self.request_status)
        self.module_status = CaptionLabel("模块能力尚未检查")
        self.module_status.setWordWrap(True)
        self.module_status.setStyleSheet("color:#344054;")
        conversation_box.addWidget(self.module_status)

        self.action_panel = CardWidget()
        self.action_panel.setStyleSheet("CardWidget{background:#fffbeb;border:1px solid #f0c36a;border-radius:8px;}")
        action_box = QHBoxLayout(self.action_panel)
        action_box.setContentsMargins(14, 11, 14, 11)
        action_copy = QVBoxLayout()
        self.action_title = StrongBodyLabel("等待 AI 提出受控动作")
        self.action_reason = CaptionLabel("AI 只能提出白名单动作；确认后仍由本地 Skill 脚本执行。")
        self.action_reason.setWordWrap(True)
        action_copy.addWidget(self.action_title)
        action_copy.addWidget(self.action_reason)
        action_box.addLayout(action_copy, 1)
        self.execute_button = PrimaryPushButton("确认执行")
        self.execute_button.setEnabled(False)
        self.execute_button.clicked.connect(self._confirm_action)
        self.correct_button = PushButton("纠正规划")
        self.correct_button.setEnabled(False)
        self.correct_button.clicked.connect(self._correct_action)
        action_box.addWidget(self.correct_button)
        action_box.addWidget(self.execute_button)
        conversation_box.addWidget(self.action_panel)
        layout.addWidget(conversation, 1)

    def _save_key(self) -> None:
        try:
            self.credential_store.save(self.key_input.text())
        except (ValueError, CredentialStoreError) as exc:
            self.key_status.setText(f"保存失败：{public_agent_error(exc)}")
            self.key_status.setStyleSheet("color:#b42318;")
            return
        self.key_input.clear()
        self._credential_state = "unverified"
        self._refresh_key_status()

    def _remove_key(self) -> None:
        try:
            self.credential_store.delete()
        except CredentialStoreError as exc:
            self.key_status.setText(f"移除失败：{public_agent_error(exc)}")
            self.key_status.setStyleSheet("color:#b42318;")
            return
        self._credential_state = "missing"
        self._refresh_key_status()

    def _refresh_key_status(self) -> None:
        try:
            status = self.credential_store.status()
        except CredentialStoreError as exc:
            self.key_status.setText(f"凭据检查失败：{public_agent_error(exc)}")
            self.key_status.setStyleSheet("color:#b42318;")
            return
        if status.configured:
            if self._credential_state == "verified":
                self.key_status.setText(f"连接已验证，来源：{status.source}。Key 不会显示或导出。")
                self.key_status.setStyleSheet("color:#047857;")
            elif self._credential_state == "invalid":
                self.key_status.setText("凭据无效或已撤销。请移除旧凭据并保存有效 Key。")
                self.key_status.setStyleSheet("color:#b42318;")
            else:
                self.key_status.setText(f"凭据已保存但尚未验证，来源：{status.source}。请点击“测试全部AI能力”。")
                self.key_status.setStyleSheet("color:#9a4b16;")
        else:
            self.key_status.setText("未配置。可保存到 Windows 凭据，或设置 OPENAI_API_KEY。")
            self.key_status.setStyleSheet("color:#9a4b16;")

    def _send(self) -> None:
        message = self.prompt.toPlainText().strip()
        if not message or (self._future and not self._future.done()):
            return
        if contains_openai_key(message):
            self.prompt.clear()
            self.chat.appendPlainText("系统：检测到疑似 API Key。聊天内容未发送；请只在上方凭据输入框中填写 Key。\n")
            self.request_status.setText("已阻止包含凭据的聊天消息。")
            return
        # Apply the current controls to this request, but do not write the
        # configuration file on every chat message.  Persistence is explicit.
        if not self._apply_model_settings(save=False):
            return
        self.chat.appendPlainText(f"你：{message}\n")
        self.prompt.clear()
        self.send_button.setEnabled(False)
        self.request_status.setText("AI Agent 正在读取脱敏状态并规划……")
        self._future = self.executor.submit(self.agent.ask, message, self.current_run_id())
        self._future.add_done_callback(self._future_done)

    def _apply_model_settings(self, *, save: bool = False) -> bool:
        try:
            if not self.model_input.currentText().strip():
                raise ValueError("请填写统一模型 ID，不能留空或自动替换成其他模型")
            updated = self.config.with_updates(
                ai_base_url=self.base_url_input.text().strip(),
                ai_model=self.model_input.currentText().strip(),
                ai_reasoning_effort=self.reasoning_input.currentText().strip(),
            )
            if updated != self.config and any(
                future is not None and not future.done()
                for future in (self._future, self._action_future, self._credential_future, self._models_future)
            ):
                self.key_status.setText("AI 请求仍在进行，请等本次请求结束后保存新设置。")
                return False
            if save:
                updated.save()
        except (ValueError, OSError) as exc:
            self.key_status.setText(f"设置无效：{public_agent_error(exc)}")
            self.key_status.setStyleSheet("color:#b42318;")
            return False
        planner_changed = (updated.ai_model, updated.ai_base_url, updated.ai_reasoning_effort) != (
            self.config.ai_model, self.config.ai_base_url, self.config.ai_reasoning_effort)
        self.config = updated
        self.base_url_input.setText(updated.ai_base_url)
        self.model_input.setText(updated.ai_model)
        if planner_changed:
            self._credential_state = "unverified"
        self.agent.config = self.config
        self.config_updated(self.config)
        return True

    def _save_model_settings(self) -> None:
        if not self._apply_model_settings(save=True):
            return
        self.key_status.setText("统一模型已保存，所有AI入口已同步；保存不等于能力验证，API Key 仍由系统凭据单独管理。")
        self.key_status.setStyleSheet("color:#047857;")

    def _refresh_models(self) -> None:
        try:
            status = self.credential_store.status()
        except CredentialStoreError as exc:
            self._fail_model_list(public_agent_error(exc))
            return
        if not status.configured:
            self._fail_model_list("请先保存 API Key。")
            return
        if self._models_future and not self._models_future.done():
            return
        if not self._apply_model_settings(save=True):
            return
        self.model_refresh_button.setEnabled(False)
        self.test_key_button.setEnabled(False)
        self.send_button.setEnabled(False)
        self.key_status.setText("正在从 API 服务读取可用模型……")
        self.key_status.setStyleSheet("color:#475467;")
        self._models_future = self.executor.submit(self.agent.list_models)
        self._models_future.add_done_callback(self._models_done)

    def _models_done(self, future: Future[ModelListResult]) -> None:
        try:
            self.signals.models_loaded.emit(future.result())
        except Exception as exc:  # noqa: BLE001 - model-list errors must be redacted before rendering.
            self.signals.models_failed.emit(public_agent_error(exc))

    def _finish_model_list(self, result: ModelListResult) -> None:
        previous = self.model_input.currentText().strip()
        self.model_input.clear()
        self.model_input.addItems(list(result.models))
        # Reading the catalog must not silently replace a manually chosen ID.
        selected = previous or result.models[0]
        if selected not in result.models:
            self.model_input.addItem(selected)
        self.model_input.setCurrentText(selected)
        self.key_status.setText(f"已读取 {len(result.models)} 个模型；当前选择：{selected}。")
        self.key_status.setStyleSheet("color:#047857;")
        self.model_refresh_button.setEnabled(True)
        self.test_key_button.setEnabled(True)
        self.send_button.setEnabled(True)

    def _fail_model_list(self, message: str) -> None:
        self.key_status.setText(f"模型读取失败：{public_agent_error(message)}")
        self.key_status.setStyleSheet("color:#b42318;")
        self.model_refresh_button.setEnabled(True)
        self.test_key_button.setEnabled(True)
        self.send_button.setEnabled(True)

    def _future_done(self, future: Future[AgentReply]) -> None:
        try:
            self.signals.finished.emit(future.result())
        except Exception as exc:  # noqa: BLE001 - render the bounded API failure in the UI.
            self.signals.failed.emit(public_agent_error(exc))

    def _finish_request(self, reply: AgentReply) -> None:
        self.chat.appendPlainText(f"Agent：{reply.text}\n")
        tools = "、".join(reply.tools_used) if reply.tools_used else "未调用本地工具"
        token_total = reply.usage.get("total_tokens", "-") if isinstance(reply.usage, dict) else "-"
        self.request_status.setText(f"模型：{reply.model}｜工具：{tools}｜tokens：{token_total}")
        self._pending_action = reply.proposed_action
        try:
            capability_report = module_capability_status(self.config, self.current_run_id())
            current_key = reply.proposed_action.planned_step if reply.proposed_action else capability_report.get("current_stage", "")
            current = next(
                (row for row in capability_report.get("modules", []) if row.get("stage") == current_key),
                {},
            )
            blocked_support = [
                str(row.get("key"))
                for row in capability_report.get("modules", [])
                if row.get("key") in {"blank_qc_evidence", "peakview_vendor_review"}
                and str(row.get("landing_status", "")).startswith("blocked_")
            ]
            support_text = "；受限支持：" + "、".join(blocked_support) if blocked_support else ""
            self.module_status.setText(
                f"模块判断：{current.get('title', current_key or '-')}｜"
                f"{current.get('readiness', '-')}｜路线 {current.get('recommended_route', '-')}"
                f"{support_text}"
            )
        except Exception as exc:  # noqa: BLE001 - capability failures must not hide the Agent answer.
            self.module_status.setText(f"模块能力报告失败：{public_agent_error(exc)}")
        if reply.proposed_action is not None:
            self.action_title.setText(reply.proposed_action.title)
            stage = STAGE_BY_KEY.get(reply.proposed_action.planned_step)
            stage_title = stage.title if stage else reply.proposed_action.planned_step
            scripts = "、".join(reply.proposed_action.target_scripts) or "由本地控制器确定"
            artifacts = "、".join(reply.proposed_action.expected_artifacts) or "由当前路线确定"
            self.action_reason.setText(
                f"{reply.proposed_action.reason}\n"
                f"证据缺口：{reply.proposed_action.evidence_gap}\n"
                f"下一步：{stage_title}｜脚本：{scripts}\n"
                f"预期产物：{artifacts}\n"
                f"目标模式：{reply.proposed_action.target_run_mode}。执行前需要你确认。"
            )
            self.execute_button.setEnabled(True)
            self.correct_button.setEnabled(True)
        else:
            self.action_title.setText("当前没有待执行动作")
            self.action_reason.setText("你可以要求 Agent 检查状态、继续分析或重试当前路线。")
            self.execute_button.setEnabled(False)
            self.correct_button.setEnabled(False)
        self.send_button.setEnabled(True)

    def _fail_request(self, message: str) -> None:
        safe_message = public_agent_error(message)
        self.chat.appendPlainText(f"系统：{safe_message}\n")
        if "API Key 无效" in safe_message:
            self._credential_state = "invalid"
            self._refresh_key_status()
        self.request_status.setText("请求失败；本地分析功能不受影响。")
        self.send_button.setEnabled(True)

    def _reset_chat(self) -> None:
        self.agent.reset()
        self.chat.clear()
        self._pending_action = None
        self.action_title.setText("等待 AI 提出受控动作")
        self.action_reason.setText("AI 只能提出白名单动作；确认后仍由本地 Skill 脚本执行。")
        self.module_status.setText("模块能力尚未检查")
        self.execute_button.setEnabled(False)
        self.correct_button.setEnabled(False)
        self.request_status.setText("会话已清空；本地分析记录未修改。")

    def _confirm_action(self) -> None:
        proposal = self._pending_action
        if proposal is None or (self._action_future and not self._action_future.done()):
            return
        answer = QMessageBox.question(
            self,
            "确认启动本地分析",
            f"{proposal.title}\n\n{proposal.reason}\n\n"
            f"下一证据步骤：{STAGE_BY_KEY.get(proposal.planned_step).title if proposal.planned_step in STAGE_BY_KEY else proposal.planned_step}\n"
            f"预期产物：{'、'.join(proposal.expected_artifacts)}\n\n"
            "软件会创建一个新的运行记录，不会让 AI 修改峰、评分或最终证据等级。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            try:
                record_planner_feedback(self.config, proposal, "rejected")
            except OSError:
                pass
            self._pending_action = None
            self.action_title.setText("规划已拒绝")
            self.action_reason.setText("本次动作不会执行；拒绝结果已写入本地 Planner 轨迹。")
            self.execute_button.setEnabled(False)
            self.correct_button.setEnabled(False)
            self.request_status.setText("你已拒绝该规划；反馈已加入本地 Planner 轨迹。")
            return
        self.execute_button.setEnabled(False)
        self.correct_button.setEnabled(False)
        self.send_button.setEnabled(False)
        self.request_status.setText("正在通过本地确定性控制器启动任务……")
        self._action_future = self.executor.submit(execute_agent_action, self.config, proposal)
        self._action_future.add_done_callback(self._action_done)

    def _correct_action(self) -> None:
        proposal = self._pending_action
        if proposal is None:
            return
        no_action_label = "不应执行任何动作"
        label_to_action = {title: action for action, title in ACTION_TITLES.items()}
        choices = [no_action_label, *label_to_action]
        choice, accepted = QInputDialog.getItem(
            self,
            "纠正 Planner",
            "正确处理方式",
            choices,
            0,
            False,
        )
        if not accepted:
            return
        note, accepted = QInputDialog.getText(self, "纠正原因", "为什么当前规划不正确")
        if not accepted:
            return
        try:
            if choice == no_action_label:
                record_planner_feedback(self.config, proposal, "rejected", note=note)
            else:
                record_planner_feedback(
                    self.config,
                    proposal,
                    "corrected",
                    correction_action=label_to_action[choice],
                    note=note,
                )
        except (OSError, ValueError) as exc:
            self.request_status.setText(f"纠正记录失败：{public_agent_error(exc)}")
            return
        self._pending_action = None
        self.action_title.setText("规划已纠正")
        self.action_reason.setText("专家纠正已写入本地 Planner 反馈轨迹；本次动作不会执行。")
        self.execute_button.setEnabled(False)
        self.correct_button.setEnabled(False)
        self.request_status.setText("纠正已记录，可继续要求 Agent 重新规划。")

    def _action_done(self, future: Future[AgentActionResult]) -> None:
        try:
            self.signals.action_finished.emit(future.result())
        except Exception as exc:  # noqa: BLE001 - show bounded execution failure in the UI.
            self.signals.action_failed.emit(public_agent_error(exc))

    def _finish_action(self, result: AgentActionResult) -> None:
        self.chat.appendPlainText(f"系统：已创建本地分析任务 {result.run_id}。\n")
        self.request_status.setText("任务已启动；科学结果仍以本地脚本产物和门控状态为准。")
        self._pending_action = None
        self.action_title.setText("动作已提交")
        self.action_reason.setText("已写入 AI 动作授权审计，正在总览页运行。")
        self.execute_button.setEnabled(False)
        self.correct_button.setEnabled(False)
        self.send_button.setEnabled(True)
        self.run_started(result.run_id)

    def _fail_action(self, message: str) -> None:
        self.chat.appendPlainText(f"系统：动作启动失败：{public_agent_error(message)}\n")
        self.request_status.setText("动作未执行；当前分析记录未被 AI 改写。")
        self.execute_button.setEnabled(self._pending_action is not None)
        self.correct_button.setEnabled(self._pending_action is not None)
        self.send_button.setEnabled(True)

    def _test_key(self) -> None:
        try:
            status = self.credential_store.status()
        except CredentialStoreError as exc:
            self._fail_credential_check(public_agent_error(exc))
            return
        if not status.configured:
            self._fail_credential_check("请先保存 OpenAI API Key。")
            return
        if self._credential_future and not self._credential_future.done():
            return
        if not self._apply_model_settings(save=True):
            return
        self.test_key_button.setEnabled(False)
        self.send_button.setEnabled(False)
        self.key_status.setText("正在验证同一模型的规划与结构化提取能力；仅发送固定测试文字，不发送样品或论文……")
        self.key_status.setStyleSheet("color:#475467;")
        self._credential_future = self.executor.submit(self._check_all_ai_capabilities)
        self._credential_future.add_done_callback(self._credential_done)

    def _check_all_ai_capabilities(self) -> ConnectionCheckResult:
        result = self.agent.check_connection()
        extractor = MiniLiteratureExtractor(self.config, credential_store=self.credential_store)
        extractor.probe()
        return result

    def _credential_done(self, future: Future[ConnectionCheckResult]) -> None:
        try:
            self.signals.credential_checked.emit(future.result())
        except Exception as exc:  # noqa: BLE001 - credential errors must be redacted before UI rendering.
            self.signals.credential_failed.emit(public_agent_error(exc))

    def _finish_credential_check(self, result: ConnectionCheckResult) -> None:
        self._credential_state = "verified"
        mode = "原生工具调用" if result.mode == "tool_calling" else "受控结构化 Planner"
        self.key_status.setText(f"统一模型验证通过：{result.model}（{mode} + 文献结构化提取）。Key 不会显示或导出。")
        self.key_status.setStyleSheet("color:#047857;")
        self.test_key_button.setEnabled(True)
        self.send_button.setEnabled(True)

    def _fail_credential_check(self, message: str) -> None:
        safe_message = public_agent_error(message)
        self._credential_state = "invalid" if "API Key 无效" in safe_message else "unverified"
        self.key_status.setText(safe_message)
        self.key_status.setStyleSheet("color:#b42318;")
        self.test_key_button.setEnabled(True)
        self.send_button.setEnabled(True)
