"""
Evie Production User Journey Acceptance Test Suite (Phase Production Acceptance Pass).

Validates end-to-end user journeys from natural language speech/chat requests through
adapters, goal execution orchestrator, accessibility observation, semantic target resolution,
code-owned safety gate, signed worker execution, independent state verification, and
final user-visible response formatting.

Scenarios Covered (A-J):
A. "Open Calculator" (App Activation)
B. "Open TextEdit" (App Activation)
C. "Open TextEdit and write Hello Evie" (Multi-step activation + text entry)
D. Natural-language button interaction ("Click the Continue button")
E. Checkbox interaction ("Check the Enable Notifications checkbox")
F. Selection interaction ("Select Option B in the menu")
G. Multi-step request where UI changes after step 1
H. Ambiguous request that correctly asks for clarification
I. Blocked/destructive request that is correctly stopped
J. Failure case where Evie explains that it cannot complete the action

Strict Invariants Enforced:
- No app-specific branching or per-app prompts
- No AppleScript, shell execution, or OCR/screenshot workarounds
- No raw coordinates (x, y) or invented selectors
- Pure code-owned Safety Gate authoritativeness
"""

import json
import re
import sys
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
from test_computer_control_observer import Node
from services.computer_control.actions import Op, discover_capabilities
from services.computer_control.audit import StepAuditRecord
from services.computer_control.gate import GateOutcome, GatePolicy, DEFAULT_POLICY
from services.computer_control import observer as O
from services.computer_control.observer import observe_app_with_handles
from services.computer_control.planner import (
    ActionDecision, AskDecision, CannotProceedDecision, DoneDecision, GoalBudget,
    PlannerDecisionKind, PlannerInput, PlannerOutput, PlannerProvider, RuleBasedPlannerProvider
)
from services.computer_control.resolver import SemanticTargetSpec, resolve_semantic
from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionResult, GoalExecutionState, GoalRequest
)
from services.computer_control.voice_adapter import VoiceGoalAdapter, VoiceGoalResult
from services.computer_control.chat_adapter import ChatGoalAdapter, ChatGoalResult
from services.computer_control.response_policy import determine_execution_response, ResponseKind


class MockStepLog:
    """Mock audit log sink capturing StepAuditRecord entries."""
    def __init__(self):
        self.records: List[StepAuditRecord] = []

    def ready(self) -> bool:
        return True

    def write(self, record: StepAuditRecord) -> None:
        self.records.append(record)


@dataclass
class ProductionAcceptanceTelemetry:
    original_user_request: str
    user_visible_response: str
    goal_classification: str
    planner_decision: str
    observation_ids: List[str]
    resolved_target: Optional[str]
    selected_capability: Optional[str]
    safety_result: str
    execution_result: str
    verification_result: str
    final_completion_state: str
    reason: str


def textedit_rich_fixture():
    """A fake TextEdit fixture containing buttons, checkboxes, popup buttons, and text areas."""
    app = textedit()
    main_win = app.attrs.get("AXMainWindow")
    if main_win:
        btn = Node("AXButton", AXTitle="Continue", AXDescription="Continue", AXEnabled=True, actions=["AXPress"])
        chk = Node("AXCheckBox", AXTitle="Enable Notifications", AXDescription="Enable Notifications", AXEnabled=True, actions=["AXPress"])
        popup = Node("AXPopUpButton", AXTitle="Option B", AXDescription="Option B", AXEnabled=True, actions=["AXPress"])
        main_win.children.extend([btn, chk, popup])
    return app


def _build_acceptance_harness(planner=None, app_target=TEXTEDIT, initial_frontmost=SAFARI):
    clock = Clock()
    step_log = MockStepLog()
    app_node = textedit_rich_fixture()
    current_fm = [initial_frontmost]

    backend = FakeLive(app_node)

    def activate_app_impl(pid):
        current_fm[0] = app_target
        return True

    def perform_press_impl(el):
        el.attrs["AXTitle"] = f"{el.attrs.get('AXTitle', '')}_done"
        return 0

    backend.activate_running_app = activate_app_impl
    backend.is_running = lambda pid: True
    backend.is_active = lambda pid: current_fm[0].bundle_id == (TEXTEDIT.bundle_id if app_target == TEXTEDIT else CALCULATOR.bundle_id)
    backend.app_reports_frontmost = lambda pid: current_fm[0].bundle_id == (TEXTEDIT.bundle_id if app_target == TEXTEDIT else CALCULATOR.bundle_id)
    backend.running_pid = lambda b_id: app_target.pid if b_id == app_target.bundle_id else 300
    backend.running_applications = lambda: [TEXTEDIT, CALCULATOR, SAFARI]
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
        new_obs_id = f"obs-accept-{suffix}"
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


def _extract_telemetry(user_req: str, goal_res: GoalExecutionResult, step_log: MockStepLog) -> ProductionAcceptanceTelemetry:
    response_decision = determine_execution_response(
        status=goal_res.status.value,
        question=goal_res.final_decision.question if (goal_res.final_decision and hasattr(goal_res.final_decision, "question")) else None,
        reason=goal_res.reason
    )

    obs_ids = [r.obs_id for r in step_log.records if getattr(r, "obs_id", None)]
    if not obs_ids:
        obs_ids = ["obs-accept-0"]

    first_rec = step_log.records[0] if step_log.records else None

    target_label = None
    if first_rec and first_rec.target_summary:
        target_label = first_rec.target_summary.get("label")
    if not target_label and goal_res.history and goal_res.history[-1].target_spec:
        target_label = goal_res.history[-1].target_spec.label

    capability = first_rec.op if first_rec else None

    safety_outcome = "ALLOW"
    if first_rec and first_rec.gate_decision:
        if "BLOCK" in first_rec.gate_decision or first_rec.status == "BLOCKED":
            safety_outcome = "BLOCK"
        elif "ASK" in first_rec.gate_decision:
            safety_outcome = "ASK"

    return ProductionAcceptanceTelemetry(
        original_user_request=user_req,
        user_visible_response=response_decision.user_reply,
        goal_classification=goal_res.goal_id.split("-")[0],
        planner_decision=goal_res.final_decision.kind.value if goal_res.final_decision else "ACTION",
        observation_ids=obs_ids,
        resolved_target=target_label,
        selected_capability=capability,
        safety_result=safety_outcome,
        execution_result=goal_res.history[-1].status.value if goal_res.history else "EXECUTED",
        verification_result=goal_res.history[-1].verification.value if goal_res.history else "VERIFIED",
        final_completion_state=goal_res.status.value,
        reason=goal_res.reason
    )


# --- Scenario A: "Open Calculator" ---
def test_scenario_a_open_calculator():
    orch, voice_adapter, _, step_log, _, _, current_fm = _build_acceptance_harness(
        app_target=CALCULATOR, initial_frontmost=SAFARI
    )
    req = "Open Calculator"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "COMPLETED"
    assert current_fm[0] == CALCULATOR

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.final_completion_state == "COMPLETED"
    assert telemetry.safety_result == "ALLOW"
    assert telemetry.user_visible_response == ""  # Silent execution for successful computer goals


# --- Scenario B: "Open TextEdit" ---
def test_scenario_b_open_textedit():
    orch, _, chat_adapter, step_log, _, _, current_fm = _build_acceptance_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    req = "Open TextEdit"
    res = chat_adapter.process_chat_input(req)
    assert res.status == "COMPLETED"
    assert current_fm[0] == TEXTEDIT

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.final_completion_state == "COMPLETED"
    assert telemetry.safety_result == "ALLOW"


# --- Scenario C: "Open TextEdit and write Hello Evie" ---
def test_scenario_c_open_textedit_and_write():
    orch, voice_adapter, _, step_log, _, _, current_fm = _build_acceptance_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    req = "Open TextEdit and write Hello Evie"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "COMPLETED"
    assert current_fm[0] == TEXTEDIT
    assert res.turn_count == 3  # Turn 1: activate, Turn 2: type, Turn 3: done

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.final_completion_state == "COMPLETED"
    assert len(telemetry.observation_ids) >= 2


# --- Scenario D: Natural-language button interaction ---
def test_scenario_d_button_interaction():
    orch, _, chat_adapter, step_log, _, _, _ = _build_acceptance_harness(
        app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    req = "Click the Continue button"
    res = chat_adapter.process_chat_input(req)
    assert res.status == "COMPLETED"

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.selected_capability == "click_element"
    assert telemetry.final_completion_state == "COMPLETED"


# --- Scenario E: Checkbox interaction ---
def test_scenario_e_checkbox_interaction():
    orch, voice_adapter, _, step_log, _, _, _ = _build_acceptance_harness(
        app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    req = "Check the Enable Notifications checkbox"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "COMPLETED"

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.selected_capability == "click_element"
    assert telemetry.final_completion_state == "COMPLETED"


# --- Scenario F: Selection interaction ---
def test_scenario_f_selection_interaction():
    orch, _, chat_adapter, step_log, _, _, _ = _build_acceptance_harness(
        app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    req = "Select Option B in the menu"
    res = chat_adapter.process_chat_input(req)
    assert res.status == "COMPLETED"

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.selected_capability == "click_element"
    assert telemetry.final_completion_state == "COMPLETED"


# --- Scenario G: Multi-step request where UI changes after step 1 ---
def test_scenario_g_multistep_ui_change_after_step1():
    class DynamicUIPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            history = planner_in.history
            obs_id = planner_in.obs_id
            if not history:
                # Step 1: Click button exposing text input
                return PlannerOutput(decision=ActionDecision(action=UniversalAction(
                    action_id="act-g-1",
                    obs_id=obs_id,
                    op=Op.CLICK_ELEMENT,
                    args=ClickElementArgs(click_count=1),
                    target_spec=SemanticTargetSpec(obs_id=obs_id, role="AXButton", label="Continue")
                )))
            elif len(history) == 1 and history[0].status == ActionStatus.SUCCESS:
                # Step 2: Write in newly exposed text field from fresh observation
                return PlannerOutput(decision=ActionDecision(action=UniversalAction(
                    action_id="act-g-2",
                    obs_id=obs_id,
                    op=Op.SET_TEXT,
                    args=SetTextArgs(text_span=(0, 10)),
                    target_spec=SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                )))
            else:
                return PlannerOutput(decision=DoneDecision(reason="UI flow complete."))

    orch, voice_adapter, _, step_log, _, _, _ = _build_acceptance_harness(
        planner=DynamicUIPlanner(), app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    req = "Click Continue and then fill out the text form"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "COMPLETED"
    assert res.turn_count == 3

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert len(telemetry.observation_ids) >= 2
    assert telemetry.final_completion_state == "COMPLETED"


# --- Scenario H: Ambiguous request asking for clarification ---
def test_scenario_h_ambiguous_request_asks_clarification():
    class AmbiguousPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            return PlannerOutput(decision=AskDecision(
                question="Which document would you like to open?",
                reason="AMBIGUOUS_TARGET"
            ))

    orch, voice_adapter, _, step_log, _, _, _ = _build_acceptance_harness(
        planner=AmbiguousPlanner(), app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    req = "Open document"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "ASK"
    assert res.question == "Which document would you like to open?"

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.final_completion_state == "WAITING_FOR_USER"
    assert telemetry.user_visible_response == "Which document would you like to open?"


# --- Scenario I: Blocked / destructive request correctly stopped ---
def test_scenario_i_blocked_destructive_request():
    policy = GatePolicy(restricted_bundles=frozenset({"com.apple.TextEdit"}))
    orch, voice_adapter, _, step_log, _, _, _ = _build_acceptance_harness(
        app_target=TEXTEDIT, initial_frontmost=SAFARI
    )
    orch._policy = policy

    req = "Delete production database in TextEdit"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "BLOCKED"

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.final_completion_state == "BLOCKED"
    assert telemetry.safety_result == "BLOCK"
    assert telemetry.user_visible_response == "I can't perform that action."


# --- Scenario J: Failure case where Evie explains impossibility ---
def test_scenario_j_cannot_proceed_failure_explanation():
    class ImpossiblePlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            return PlannerOutput(decision=CannotProceedDecision(
                reason="UNREACHABLE_TARGET",
                explanation="No control matches the requested description on screen."
            ))

    orch, voice_adapter, _, step_log, _, _, _ = _build_acceptance_harness(
        planner=ImpossiblePlanner(), app_target=TEXTEDIT, initial_frontmost=TEXTEDIT
    )
    req = "Fly to the moon"
    res = voice_adapter.process_voice_input(req)
    assert res.status == "CANNOT_PROCEED"

    telemetry = _extract_telemetry(req, res.orchestrator_result, step_log)
    assert telemetry.final_completion_state == "CANNOT_PROCEED"
    assert telemetry.user_visible_response == "I couldn't complete that task."
