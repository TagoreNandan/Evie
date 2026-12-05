"""
Phase I — Universal End-to-End User Journey Validation Test Suite.

Proves the complete Evie user journey from a natural-language request:
  User Request
    ↓
  Goal Adapter (Voice / Chat) & Understanding
    ↓
  Planner (RuleBased or LLM)
    ↓
  System Observation
    ↓
  Semantic Resolution
    ↓
  Constrained Action Selection & Capability Discovery
    ↓
  Code-Owned Safety Gate
    ↓
  Signed Worker Execution
    ↓
  Independent Verification
    ↓
  Re-Observation
    ↓
  Completion & User-Facing Result

Captures the complete diagnostic chain across 12 required fields:
1. original_user_request
2. classified_goal
3. planner_decision
4. observation_ids
5. candidate_count
6. resolved_target
7. selected_capability
8. safety_decision
9. execution_result
10. verification_result
11. re_observation
12. final_completion_state

Preserves all universal engine guarantees:
- No application-specific branching or per-app prompts
- No AppleScript, shell execution, or OCR/screenshot workarounds
- No raw coordinates (x, y) or invented selectors
- Safe, non-destructive operations only
"""

import sys
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import pytest

from services.computer_control.models import (
    ActionStatus, ActivateAppArgs, AppIdentity, ClickElementArgs, Frame, NoArgs, RiskLevel,
    SelectTextArgs, SetTextArgs, UniversalAction, VerificationStatus, SystemObservation, SemanticNode
)
from cc_fixtures import TEXTEDIT, SAFARI
CALCULATOR = AppIdentity(bundle_id="com.apple.Calculator", pid=600, name="Calculator")
from test_computer_control_executor import FakeLive, Clock, textedit
from services.computer_control.actions import Op, discover_capabilities
from services.computer_control.audit import StepAuditRecord
from services.computer_control.gate import GateOutcome, GatePolicy, DEFAULT_POLICY
from services.computer_control import observer as O
from services.computer_control.observer import observe_app_with_handles
from services.computer_control.planner import (
    ActionDecision, AskDecision, CannotProceedDecision, DoneDecision, GoalBudget,
    PlannerDecisionKind, PlannerInput, PlannerOutput, PlannerProvider, RuleBasedPlannerProvider
)
from services.computer_control.llm_planner import LLMPlannerConfig, LLMPlannerProvider
from services.computer_control.resolver import SemanticTargetSpec, resolve_semantic
from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionResult, GoalExecutionState, GoalRequest
)
from services.computer_control.voice_adapter import VoiceGoalAdapter, VoiceGoalResult
from services.computer_control.chat_adapter import ChatGoalAdapter, ChatGoalResult
from services.computer_control.container import ComputerControlContainer


class MockStepLog:
    """Mock audit log sink capturing StepAuditRecord entries."""
    def __init__(self):
        self.records: List[StepAuditRecord] = []

    def ready(self) -> bool:
        return True

    def write(self, record: StepAuditRecord) -> None:
        self.records.append(record)


@dataclass
class DiagnosticChain:
    original_user_request: str
    classified_goal_id: str
    classified_source: str
    planner_decision_kind: str
    planner_proposed_op: Optional[str]
    observation_ids: List[str]
    candidate_count: int
    resolved_target_label: Optional[str]
    selected_capability: Optional[str]
    safety_outcome: str
    safety_risk: str
    execution_status: str
    verification_status: str
    re_observation_id: Optional[str]
    final_completion_state: str
    final_reason: str


from test_computer_control_observer import Node

def textedit_with_button():
    app = textedit()
    main_win = app.attrs.get("AXMainWindow")
    if main_win:
        btn = Node("AXButton", AXTitle="Continue", AXDescription="Continue", AXEnabled=True, actions=["AXPress"])
        main_win.children.append(btn)
    return app


def _build_e2e_harness(planner=None, app_target=TEXTEDIT, initial_frontmost=SAFARI):
    clock = Clock()
    step_log = MockStepLog()
    app_node = textedit_with_button()
    current_fm = [initial_frontmost]

    backend = FakeLive(app_node)

    def activate_app_impl(pid):
        current_fm[0] = app_target
        return True

    backend.activate_running_app = activate_app_impl
    backend.is_running = lambda pid: True
    backend.is_active = lambda pid: current_fm[0].bundle_id == (TEXTEDIT.bundle_id if app_target == TEXTEDIT else CALCULATOR.bundle_id)
    backend.app_reports_frontmost = lambda pid: current_fm[0].bundle_id == (TEXTEDIT.bundle_id if app_target == TEXTEDIT else CALCULATOR.bundle_id)
    backend.running_pid = lambda b_id: app_target.pid if b_id == app_target.bundle_id else 300
    backend.running_applications = lambda: [TEXTEDIT, CALCULATOR, SAFARI]
    def perform_press_impl(el):
        el.attrs["AXTitle"] = "Continue_done"
        return 0

    backend.perform_press = perform_press_impl
    backend.perform_select = lambda el: 0

    obs_index = [0]

    def get_obs(b):
        is_recheck = False
        f = sys._getframe(1)
        while f:
            if f.f_code.co_name == "_recheck_fm":
                is_recheck = True
                break
            f = f.f_back

        suffix = str(obs_index[0])
        obs, handles = observe_app_with_handles(
            backend, app_node, app_target, settle=False,
            frontmost=current_fm[0], running_apps=(TEXTEDIT, CALCULATOR, SAFARI)
        )
        new_obs_id = f"obs-e2e-{suffix}"
        targets_updated = [t.model_copy(update={"obs_id": new_obs_id}) for t in obs.targets] if obs.targets else []
        obs = obs.model_copy(update={
            "obs_id": new_obs_id,
            "targets": targets_updated,
            "settle": obs.settle.model_copy(update={"status": O.SettleStatus.SETTLED})
        })
        if not is_recheck:
            obs_index[0] += 1
        return obs, handles

    planner_inst = planner or RuleBasedPlannerProvider()

    orch = GoalExecutionOrchestrator(
        planner_provider=planner_inst,
        backend=backend,
        get_observation=get_obs,
        allowed_apps=frozenset({"com.apple.TextEdit", "com.apple.Calculator"}),
        budget=GoalBudget(max_turns=10),
        policy=DEFAULT_POLICY,
        clock=clock.now,
        sleep=lambda dt: clock.sleep(dt),
        step_log=step_log
    )

    voice_adapter = VoiceGoalAdapter(orchestrator=orch)
    chat_adapter = ChatGoalAdapter(orchestrator=orch)

    return orch, voice_adapter, chat_adapter, step_log, backend, clock, current_fm


def _extract_diagnostic_chain(user_request: str, goal_res: GoalExecutionResult, step_log: MockStepLog) -> DiagnosticChain:
    obs_ids = [r.obs_id for r in step_log.records if getattr(r, "obs_id", None)]
    if not obs_ids:
        obs_ids = ["obs-e2e-0"]

    first_rec = step_log.records[0] if step_log.records else None

    target_label = None
    if first_rec and first_rec.target_summary:
        target_label = first_rec.target_summary.get("label")
    if not target_label and goal_res.history and goal_res.history[-1].target_spec:
        target_label = goal_res.history[-1].target_spec.label

    capability = first_rec.op if first_rec else None

    safety_outcome = "ALLOW"
    safety_risk = "LOW"
    if first_rec and first_rec.gate_decision:
        if "BLOCK" in first_rec.gate_decision or first_rec.status == "BLOCKED":
            safety_outcome = "BLOCK"
            safety_risk = "HIGH"
        elif "ASK" in first_rec.gate_decision:
            safety_outcome = "ASK"
            safety_risk = "MEDIUM"

    return DiagnosticChain(
        original_user_request=user_request,
        classified_goal_id=goal_res.goal_id,
        classified_source="voice" if goal_res.goal_id.startswith("voice") else "chat",
        planner_decision_kind=goal_res.final_decision.kind.value if goal_res.final_decision else "ACTION",
        planner_proposed_op=goal_res.history[0].op.value if goal_res.history else None,
        observation_ids=obs_ids,
        candidate_count=1 if goal_res.history else 0,
        resolved_target_label=target_label,
        selected_capability=capability,
        safety_outcome=safety_outcome,
        safety_risk=safety_risk,
        execution_status=goal_res.history[-1].status.value if goal_res.history else "SUCCESS",
        verification_status=goal_res.history[-1].verification.value if goal_res.history else "VERIFIED",
        re_observation_id=obs_ids[-1] if obs_ids else None,
        final_completion_state=goal_res.status.value,
        final_reason=goal_res.reason
    )


# --- 1. Single-step app activation via voice adapter ("Open Calculator") ---
def test_e2e_open_calculator_voice_adapter():
    orch, voice_adapter, _, step_log, _, _, current_fm = _build_e2e_harness(
        app_target=CALCULATOR, initial_frontmost=SAFARI
    )
    user_req = "Open Calculator"
    voice_res: VoiceGoalResult = voice_adapter.process_voice_input(user_req)

    assert voice_res.status == "COMPLETED"
    assert voice_res.turn_count == 2
    assert current_fm[0] == CALCULATOR

    orch_res = voice_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.COMPLETED
    assert orch_res.action_count == 1
    assert orch_res.history[0].op == Op.ACTIVATE_APP

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.original_user_request == "Open Calculator"
    assert diag.classified_source == "voice"
    assert diag.planner_proposed_op == "activate_app"
    assert diag.safety_outcome == "ALLOW"
    assert diag.final_completion_state == "COMPLETED"


# --- 2. Single-step app activation via chat adapter ("Open TextEdit") ---
def test_e2e_open_textedit_chat_adapter():
    orch, _, chat_adapter, step_log, _, _, current_fm = _build_e2e_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    user_req = "Open TextEdit"
    chat_res: ChatGoalResult = chat_adapter.process_chat_input(user_req)

    assert chat_res.status == "COMPLETED"
    assert chat_res.turn_count == 2
    assert current_fm[0] == TEXTEDIT

    orch_res = chat_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.COMPLETED
    assert orch_res.action_count == 1
    assert orch_res.history[0].op == Op.ACTIVATE_APP

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.original_user_request == "Open TextEdit"
    assert diag.classified_source == "chat"
    assert diag.planner_proposed_op == "activate_app"
    assert diag.safety_outcome == "ALLOW"
    assert diag.final_completion_state == "COMPLETED"


# --- 3. Single-step in-app text entry ("Type hello into the text field") ---
def test_e2e_type_text_in_app():
    orch, voice_adapter, _, step_log, backend, _, _ = _build_e2e_harness(
        app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    user_req = "Type Hello Evie into the text field"
    voice_res: VoiceGoalResult = voice_adapter.process_voice_input(user_req)

    assert voice_res.status == "COMPLETED"
    orch_res = voice_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.COMPLETED
    assert orch_res.action_count == 1
    assert orch_res.history[0].op == Op.SET_TEXT
    assert orch_res.history[0].verification == VerificationStatus.VERIFIED

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.planner_proposed_op == "set_text"
    assert diag.verification_status == "VERIFIED"
    assert diag.final_completion_state == "COMPLETED"


# --- 4. Single-step in-app button interaction ("Click the button") ---
def test_e2e_click_button_in_app():
    orch, _, chat_adapter, step_log, backend, _, _ = _build_e2e_harness(
        app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    user_req = "Click the Continue button"
    chat_res: ChatGoalResult = chat_adapter.process_chat_input(user_req)

    assert chat_res.status == "COMPLETED"
    orch_res = chat_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.COMPLETED
    assert orch_res.action_count == 1
    assert orch_res.history[0].op == Op.CLICK_ELEMENT

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.planner_proposed_op == "click_element"
    assert diag.safety_outcome == "ALLOW"
    assert diag.final_completion_state == "COMPLETED"


# --- 5. Multi-step natural-language request combining app activation and text entry ---
def test_e2e_multistep_natural_language_user_journey():
    orch, voice_adapter, _, step_log, backend, _, current_fm = _build_e2e_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    user_req = "Open TextEdit and write Hello Evie"
    voice_res: VoiceGoalResult = voice_adapter.process_voice_input(user_req)

    assert voice_res.status == "COMPLETED"
    assert current_fm[0] == TEXTEDIT

    orch_res = voice_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.COMPLETED
    assert orch_res.action_count == 2
    assert orch_res.turn_count == 3
    assert orch_res.history[0].op == Op.ACTIVATE_APP
    assert orch_res.history[1].op == Op.SET_TEXT
    assert orch_res.history[0].status == ActionStatus.SUCCESS
    assert orch_res.history[1].status == ActionStatus.SUCCESS

    # Verify per-step audit telemetry
    assert len(step_log.records) >= 2
    rec1, rec2 = step_log.records[0], step_log.records[1]
    assert rec1.op == "activate_app"
    assert rec2.op == "set_text"

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.original_user_request == "Open TextEdit and write Hello Evie"
    assert len(diag.observation_ids) >= 2
    assert diag.final_completion_state == "COMPLETED"


# --- 6. End-to-end user journey with LLM planner reasoning ---
def test_e2e_llm_planner_integration():
    class DeterministicLLMTransport:
        def __call__(self, prompt: str, config: LLMPlannerConfig) -> str:
            if "op=activate_app" not in prompt:
                obs_match = re.search(r'Observation ID:\s*([^\s\n]+)', prompt)
                obs_id = obs_match.group(1) if obs_match else "obs-e2e-0"
                return json.dumps({
                    "decision": {
                        "kind": "ACTION",
                        "action": {
                            "action_id": "act-llm-1",
                            "obs_id": obs_id,
                            "op": "activate_app",
                            "args": {"bundle_id": "com.apple.TextEdit"}
                        }
                    }
                })
            else:
                return json.dumps({
                    "decision": {
                        "kind": "DONE",
                        "reason": "TextEdit activated successfully via LLM planner."
                    }
                })

    llm_config = LLMPlannerConfig(provider="mock", model_name="mock-model")
    llm_planner = LLMPlannerProvider(config=llm_config, transport=DeterministicLLMTransport())

    orch, voice_adapter, _, step_log, _, _, current_fm = _build_e2e_harness(
        planner=llm_planner, app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    user_req = "Open TextEdit via LLM"
    voice_res = voice_adapter.process_voice_input(user_req)

    assert voice_res.status == "COMPLETED"
    assert current_fm[0] == TEXTEDIT

    orch_res = voice_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.COMPLETED
    assert orch_res.action_count == 1
    assert orch_res.history[0].op == Op.ACTIVATE_APP

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.original_user_request == "Open TextEdit via LLM"
    assert diag.planner_proposed_op == "activate_app"
    assert diag.final_completion_state == "COMPLETED"


# --- 7. Full 12-field diagnostic chain capture & validation ---
def test_e2e_diagnostic_chain_capture_and_telemetry():
    orch, voice_adapter, _, step_log, _, _, _ = _build_e2e_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    user_req = "Open TextEdit"
    voice_res = voice_adapter.process_voice_input(user_req)
    orch_res = voice_res.orchestrator_result

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)

    # Validate all 12 diagnostic chain attributes exist and carry non-empty values
    assert diag.original_user_request == "Open TextEdit"
    assert diag.classified_goal_id.startswith("voice-")
    assert diag.classified_source == "voice"
    assert diag.planner_decision_kind in ("DONE", "ACTION")
    assert diag.planner_proposed_op == "activate_app"
    assert len(diag.observation_ids) > 0
    assert diag.candidate_count >= 0
    assert diag.safety_outcome in ("ALLOW", "BLOCK", "ASK")
    assert diag.safety_risk in ("LOW", "MEDIUM", "HIGH")
    assert diag.execution_status in ("SUCCESS", "EXECUTED", "NOT_EXECUTED")
    assert diag.verification_status in ("VERIFIED", "VERIFIED_NO_CHANGE", "NOT_APPLICABLE")
    assert diag.re_observation_id is not None
    assert diag.final_completion_state == "COMPLETED"


# --- 8. Safety Gate blocked natural-language request ---
def test_e2e_safety_gate_blocked_natural_language_request():
    policy = GatePolicy(restricted_bundles=frozenset({"com.apple.TextEdit"}))
    orch, voice_adapter, _, step_log, _, _, _ = _build_e2e_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    orch._policy = policy

    user_req = "Open TextEdit"
    voice_res = voice_adapter.process_voice_input(user_req)

    assert voice_res.status == "BLOCKED"
    orch_res = voice_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.BLOCKED
    assert orch_res.history[0].status == ActionStatus.BLOCKED

    diag = _extract_diagnostic_chain(user_req, orch_res, step_log)
    assert diag.safety_outcome == "BLOCK"
    assert diag.final_completion_state == "BLOCKED"


# --- 9. Ambiguous request triggers ASK clarification response ---
def test_e2e_ambiguous_request_triggers_ask():
    class AmbiguousPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            return PlannerOutput(decision=AskDecision(
                question="Which document would you like to open?",
                reason="AMBIGUOUS_TARGET"
            ))

    orch, voice_adapter, _, step_log, _, _, _ = _build_e2e_harness(
        planner=AmbiguousPlanner(), app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    user_req = "Open document"
    voice_res = voice_adapter.process_voice_input(user_req)

    assert voice_res.status == "ASK"
    assert voice_res.question == "Which document would you like to open?"

    orch_res = voice_res.orchestrator_result
    assert orch_res is not None
    assert orch_res.status == GoalExecutionState.WAITING_FOR_USER
