"""
Universal Multi-Step GUI Execution Test Suite (Phase H).

Proves that GoalExecutionOrchestrator and the computer control substrate explicitly enforce:
1. Multi-step state machine: Goal -> Observe(N) -> Resolve -> Constrained Select -> Safety Gate -> Execute -> Verify -> Re-observe(N+1) -> Next Step
2. Fresh observation enforcement between steps with no stale state or cross-step candidate/target leakage.
3. Strict completion semantics (explicit DONE claim based on verified state).
4. Recovery semantics (failures require fresh observation before safe retry).
5. Comprehensive per-step telemetry records in gui_control_steps / step_log.

Covers scenarios:
a. Two-step task
b. Three-step task
c. Target changes after Step 1 and Step 2 resolves against fresh state
d. Step 1 changes layout and Step 2 uses a newly observed target
e. Step 1 failure requires fresh observation before retry
f. Stale observation reuse is rejected
g. Blocked action does not falsely advance state
h. Successful completion requires final verification
i. Clarification stops execution safely
j. Cannot-proceed stops execution safely
k. Telemetry contains one record per executed/decision step
l. No cross-step candidate/target leakage
"""

from dataclasses import dataclass
from typing import List, Optional, Tuple
import pytest

from cc_fixtures import TEXTEDIT, SAFARI
from test_computer_control_executor import FakeLive, Clock, _setup, textedit
from services.computer_control.actions import Op
from services.computer_control.audit import StepAuditRecord
from services.computer_control.gate import GateOutcome, GatePolicy, DEFAULT_POLICY
from services.computer_control.models import (
    ActionStatus, ActivateAppArgs, AppIdentity, ClickElementArgs, NoArgs, RiskLevel, SelectTextArgs, SetTextArgs,
    UniversalAction, VerificationStatus, SystemObservation, SemanticNode, Frame
)
from services.computer_control import observer as O
from services.computer_control.observer import observe_app_with_handles
from services.computer_control.planner import (
    ActionDecision, AskDecision, CannotProceedDecision, DoneDecision, GoalBudget,
    PlannerDecisionKind, PlannerInput, PlannerOutput, PlannerProvider
)
from services.computer_control.resolver import SemanticTargetSpec, resolve_semantic
from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionResult, GoalExecutionState, GoalRequest
)


class MockStepLog:
    """Mock audit log sink capturing StepAuditRecord entries."""
    def __init__(self):
        self.records: List[StepAuditRecord] = []

    def ready(self) -> bool:
        return True

    def write(self, record: StepAuditRecord) -> None:
        self.records.append(record)


def _build_test_observation(app_node, bundle_id="com.apple.TextEdit", obs_id_suffix="1", extra_nodes=None, frontmost=SAFARI):
    backend = FakeLive(app_node)
    current_fm = [frontmost]
    backend.activate_running_app = lambda pid: setattr(current_fm, "__setitem__", lambda idx, val: None) or current_fm.pop() and current_fm.append(TEXTEDIT) or True
    backend.is_running = lambda pid: True
    backend.is_active = lambda pid: current_fm[0] == TEXTEDIT
    backend.app_reports_frontmost = lambda pid: current_fm[0] == TEXTEDIT
    backend.running_pid = lambda b_id: TEXTEDIT.pid if b_id == "com.apple.TextEdit" else 300
    backend.running_applications = lambda: [TEXTEDIT, SAFARI]

    obs, handles = observe_app_with_handles(backend, app_node, TEXTEDIT, settle=False, frontmost=current_fm[0], running_apps=(TEXTEDIT, SAFARI))
    new_obs_id = f"obs-test-{obs_id_suffix}"
    targets_updated = [t.model_copy(update={"obs_id": new_obs_id}) for t in obs.targets] if obs.targets else []
    obs = obs.model_copy(update={
        "obs_id": new_obs_id,
        "targets": targets_updated,
        "settle": obs.settle.model_copy(update={"status": O.SettleStatus.SETTLED})
    })

    if extra_nodes:
        nodes_copy = dict(obs.nodes)
        for n_id, n_obj in extra_nodes.items():
            nodes_copy[n_id] = n_obj
        obs = obs.model_copy(update={"nodes": nodes_copy})

    return obs, handles, backend


def _setup_multistep_harness(planner, obs_sequence=None, allowed_apps=None, budget=None, policy=None):
    clock = Clock()
    step_log = MockStepLog()
    obs_index = [0]
    app_node = textedit()
    current_fm = [SAFARI]

    backend = FakeLive(app_node)

    def activate_app_impl(pid):
        current_fm[0] = TEXTEDIT
        return True

    backend.activate_running_app = activate_app_impl
    backend.is_running = lambda pid: True
    backend.is_active = lambda pid: current_fm[0] == TEXTEDIT
    backend.app_reports_frontmost = lambda pid: current_fm[0] == TEXTEDIT
    backend.running_pid = lambda b_id: TEXTEDIT.pid if b_id == "com.apple.TextEdit" else 300
    backend.running_applications = lambda: [TEXTEDIT, SAFARI]
    backend.perform_press = lambda el: 0
    backend.perform_select = lambda el: 0

    import sys

    def get_obs(b):
        if obs_sequence:
            is_recheck = False
            f = sys._getframe(1)
            while f:
                if f.f_code.co_name == "_recheck_fm":
                    is_recheck = True
                    break
                f = f.f_back
            idx = max(0, obs_index[0] - 1) if is_recheck else min(obs_index[0], len(obs_sequence) - 1)
            obs, handles = obs_sequence[idx]
            obs = obs.model_copy(update={"frontmost": current_fm[0]})
            if not is_recheck:
                obs_index[0] += 1
            return obs, handles
        obs_id_suffix = str(obs_index[0])
        obs_index[0] += 1
        obs, handles = observe_app_with_handles(backend, app_node, TEXTEDIT, settle=False, frontmost=current_fm[0], running_apps=(TEXTEDIT, SAFARI))
        new_obs_id = f"obs-test-{obs_id_suffix}"
        targets_updated = [t.model_copy(update={"obs_id": new_obs_id}) for t in obs.targets] if obs.targets else []
        obs = obs.model_copy(update={
            "obs_id": new_obs_id,
            "targets": targets_updated,
            "settle": obs.settle.model_copy(update={"status": O.SettleStatus.SETTLED})
        })
        return obs, handles

    orch = GoalExecutionOrchestrator(
        planner_provider=planner,
        backend=backend,
        get_observation=get_obs,
        allowed_apps=allowed_apps or frozenset({"com.apple.TextEdit"}),
        budget=budget or GoalBudget(max_turns=10),
        policy=policy or DEFAULT_POLICY,
        clock=clock.now,
        sleep=lambda dt: clock.sleep(dt),
        step_log=step_log
    )
    return orch, step_log, clock, obs_index


# --- SCENARIO A: Two-step task ---
def test_two_step_task():
    class TwoStepPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            if len(planner_in.history) == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(
                    action_id="act-2", obs_id=obs_id, op=Op.SET_TEXT,
                    args=SetTextArgs(text_span=(0, 4)), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Two steps executed cleanly."))

    planner = TwoStepPlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner)
    req = GoalRequest(goal_id="g-2step", goal_text="Activate and type", source="voice")
    res = orch.execute_goal(req)

    print("DEBUG HISTORY STATUSES:", [(h.op, h.status, h.reason) for h in res.history])
    assert res.status == GoalExecutionState.COMPLETED
    assert res.turn_count == 3
    assert res.action_count == 2
    assert "Two steps executed cleanly" in res.reason
    assert len(step_log.records) == 3


# --- SCENARIO B: Three-step task ---
def test_three_step_task():
    class ThreeStepPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            h_len = len(planner_in.history)
            if h_len == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif h_len == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(
                    action_id="act-2", obs_id=obs_id, op=Op.SET_TEXT,
                    args=SetTextArgs(text_span=(0, 4)), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif h_len == 2:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(
                    action_id="act-3", obs_id=obs_id, op=Op.SELECT_TEXT,
                    args=SelectTextArgs(location=0, length=4), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Three steps completed successfully."))

    planner = ThreeStepPlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner)
    req = GoalRequest(goal_id="g-3step", goal_text="Activate, type, select", source="chat")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.COMPLETED
    assert res.turn_count == 4
    assert res.action_count == 3
    assert len(step_log.records) == 4


# --- SCENARIO C: Target changes after Step 1 and Step 2 resolves against fresh state ---
def test_target_changes_after_step1():
    app_node1 = textedit()
    obs1, handles1, _ = _build_test_observation(app_node1, obs_id_suffix="1", frontmost=SAFARI)

    app_node2 = textedit()
    for w in app_node2.attrs["AXWindows"]:
        scroll_area = w.children[0]
        text_area = scroll_area.children[0]
        text_area.attrs["AXTitle"] = "Saved Document"

    obs2, handles2, _ = _build_test_observation(app_node2, obs_id_suffix="2", frontmost=TEXTEDIT)
    obs_sequence = [(obs1, handles1), (obs2, handles2)]

    class TargetChangePlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            if len(planner_in.history) == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                # Step 2 targets the newly changed label 'Saved Document'
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea", label="Saved Document")
                act = UniversalAction(
                    action_id="act-2", obs_id=obs_id, op=Op.SET_TEXT,
                    args=SetTextArgs(text_span=(0, 4)), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Resolved changed target in fresh obs."))

    planner = TargetChangePlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner, obs_sequence=obs_sequence)
    req = GoalRequest(goal_id="g-target-change", goal_text="Handle changed target", source="api")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.COMPLETED
    assert res.action_count == 2
    assert res.history[1].target_spec.label == "Saved Document"


# --- SCENARIO D: Step 1 changes layout and Step 2 uses a newly observed target ---
def test_step1_changes_layout_new_target():
    from test_computer_control_observer import Node
    app_node1 = textedit()
    obs1, handles1, _ = _build_test_observation(app_node1, obs_id_suffix="1", frontmost=SAFARI)

    app_node2 = textedit()
    btn_node = Node("AXButton", AXTitle="Save Confirmation", AXEnabled=True, actions=["AXPress"])
    app_node2.attrs["AXWindows"][0].children.append(btn_node)

    obs2, handles2, _ = _build_test_observation(app_node2, obs_id_suffix="2", frontmost=TEXTEDIT)

    app_node3 = textedit()
    obs3, handles3, _ = _build_test_observation(app_node3, obs_id_suffix="3", frontmost=TEXTEDIT)
    obs_sequence = [(obs1, handles1), (obs2, handles2), (obs2, handles2), (obs3, handles3)]

    class LayoutChangePlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            if len(planner_in.history) == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                # Step 2 targets the newly appeared button
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXButton", label="Save Confirmation")
                act = UniversalAction(
                    action_id="act-2", obs_id=obs_id, op=Op.CLICK_ELEMENT,
                    args=ClickElementArgs(), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Clicked newly observed button."))

    planner = LayoutChangePlanner()
    orch, _, _, _ = _setup_multistep_harness(planner, obs_sequence=obs_sequence)
    req = GoalRequest(goal_id="g-layout-change", goal_text="Click newly appeared button", source="voice")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.COMPLETED
    assert res.action_count == 2


# --- SCENARIO E: Step 1 failure requires fresh observation before retry ---
def test_step1_failure_requires_fresh_observation_before_retry():
    app_node = textedit()
    obs1, handles1, _ = _build_test_observation(app_node, obs_id_suffix="1")
    obs2, handles2, _ = _build_test_observation(app_node, obs_id_suffix="2")
    obs3, handles3, _ = _build_test_observation(app_node, obs_id_suffix="3")

    obs_sequence = [(obs1, handles1), (obs2, handles2), (obs3, handles3)]
    observed_ids = []

    class RetryPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            observed_ids.append(planner_in.obs_id)
            obs_id = planner_in.obs_id
            if len(planner_in.history) == 0:
                # Step 1: Send action with non-existent target to force target resolution failure
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXButton", label="NonExistentButton")
                act = UniversalAction(
                    action_id="act-fail", obs_id=obs_id, op=Op.CLICK_ELEMENT,
                    args=ClickElementArgs(), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                # Planner sees step 1 failed, verifies fresh observation obs_2 before fallback action
                assert planner_in.history[0].status == ActionStatus.FAILED
                act = UniversalAction(
                    action_id="act-fallback", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Recovered after failed step."))

    planner = RetryPlanner()
    orch, _, _, _ = _setup_multistep_harness(planner, obs_sequence=obs_sequence)
    req = GoalRequest(goal_id="g-retry", goal_text="Recover from failure", source="voice")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.COMPLETED
    # Verify that Step 2 used a NEW obs_id different from Step 1's obs_id
    assert len(observed_ids) >= 2
    assert observed_ids[0] != observed_ids[1]


# --- SCENARIO F: Stale observation reuse is rejected ---
def test_stale_observation_reuse_rejected():
    observed_ids = []

    class StalePlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            observed_ids.append(planner_in.obs_id)
            if len(planner_in.history) == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=planner_in.obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                # Reuse Step 1's stale obs_id deliberately
                stale_obs_id = observed_ids[0]
                act = UniversalAction(
                    action_id="act-stale", obs_id=stale_obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Done after stale rejection."))

    planner = StalePlanner()
    orch, _, _, _ = _setup_multistep_harness(planner)
    req = GoalRequest(goal_id="g-stale", goal_text="Test stale rejection", source="api")
    res = orch.execute_goal(req)

    # History[0] is SUCCESS, History[1] is STALE
    assert len(res.history) >= 2
    assert res.history[1].status == ActionStatus.STALE
    assert res.history[1].reason == "STALE_OBS_ID"


# --- SCENARIO G: Blocked action does not falsely advance the state ---
def test_blocked_action_does_not_falsely_advance_state():
    class BlockedActionPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            # Propose an action for an app not in allowed_apps ("com.apple.Terminal")
            act = UniversalAction(
                action_id="act-blocked", obs_id=obs_id, op=Op.ACTIVATE_APP,
                args=ActivateAppArgs(bundle_id="com.apple.Terminal")
            )
            return PlannerOutput(decision=ActionDecision(action=act))

    planner = BlockedActionPlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner, allowed_apps=frozenset({"com.apple.TextEdit"}))
    req = GoalRequest(goal_id="g-blocked", goal_text="Open Terminal", source="voice")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.BLOCKED
    assert "BLOCKED" in res.reason
    assert res.action_count == 0
    # Telemetry should capture the blocked decision record
    assert len(step_log.records) == 1
    assert step_log.records[0].status == "BLOCKED"


# --- SCENARIO H: Successful completion requires final verification ---
def test_successful_completion_requires_final_verification():
    class ContinuousPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            # Keep emitting actions without emitting DONE
            act = UniversalAction(
                action_id=f"act-{len(planner_in.history)}", obs_id=obs_id, op=Op.ACTIVATE_APP,
                args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
            )
            return PlannerOutput(decision=ActionDecision(action=act))

    budget = GoalBudget(max_turns=3)
    planner = ContinuousPlanner()
    orch, _, _, _ = _setup_multistep_harness(planner, budget=budget)
    req = GoalRequest(goal_id="g-budget", goal_text="Run until budget", source="voice")
    res = orch.execute_goal(req)

    # Goal terminates in BUDGET_EXCEEDED, NOT COMPLETED, because DONE was never claimed/verified
    assert res.status == GoalExecutionState.BUDGET_EXCEEDED
    assert "MAX_TURNS_EXCEEDED" in res.reason


# --- SCENARIO I: Clarification stops execution safely ---
def test_clarification_stops_execution_safely():
    class AskPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            return PlannerOutput(decision=AskDecision(
                question="Should I overwrite existing file?",
                reason="CONFIRM_OVERWRITE"
            ))

    planner = AskPlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner)
    req = GoalRequest(goal_id="g-ask", goal_text="Overwrite document", source="voice")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.WAITING_FOR_USER
    assert "ASK:" in res.reason
    assert res.action_count == 0
    assert len(step_log.records) == 1
    assert step_log.records[0].status == "STALE" or step_log.records[0].status == "BLOCKED" or step_log.records[0].gate_decision.startswith("DECISION")


# --- SCENARIO J: Cannot-proceed stops execution safely ---
def test_cannot_proceed_stops_execution_safely():
    class CannotProceedPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            return PlannerOutput(decision=CannotProceedDecision(
                reason="HARDWARE_UNAVAILABLE",
                explanation="Camera hardware not detected."
            ))

    planner = CannotProceedPlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner)
    req = GoalRequest(goal_id="g-cannot", goal_text="Take photo", source="hardware")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.CANNOT_PROCEED
    assert "HARDWARE_UNAVAILABLE" in res.reason
    assert res.action_count == 0
    assert len(step_log.records) == 1


# --- SCENARIO K: Telemetry contains one record per executed/decision step ---
def test_telemetry_contains_one_record_per_step():
    class MultiStepTelemetryPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            if len(planner_in.history) == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(
                    action_id="act-2", obs_id=obs_id, op=Op.SET_TEXT,
                    args=SetTextArgs(text_span=(0, 4)), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Telemetry test completed."))

    planner = MultiStepTelemetryPlanner()
    orch, step_log, _, _ = _setup_multistep_harness(planner)
    req = GoalRequest(goal_id="g-telem", goal_text="Check telemetry", source="chat")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.COMPLETED
    assert res.turn_count == 3
    # Verify exactly 3 records in step_log (one for each turn)
    assert len(step_log.records) == 3

    for idx, rec in enumerate(step_log.records, start=1):
        assert rec.step == idx
        assert rec.obs_id is not None
        assert rec.candidate_count is not None and rec.candidate_count >= 0
        assert rec.selected_capability is not None or rec.op is None
        assert rec.state_changed is not None


# --- SCENARIO L: No cross-step candidate/target leakage ---
def test_no_cross_step_candidate_target_leakage():
    app_node = textedit()
    obs1, handles1, _ = _build_test_observation(app_node, obs_id_suffix="100")
    obs2, handles2, _ = _build_test_observation(app_node, obs_id_suffix="200")

    obs_sequence = [(obs1, handles1), (obs1, handles1), (obs2, handles2), (obs2, handles2), (obs2, handles2)]
    inputs_captured = []

    class LeakageCheckingPlanner(PlannerProvider):
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            inputs_captured.append(planner_in)
            obs_id = planner_in.obs_id
            if len(planner_in.history) == 0:
                act = UniversalAction(
                    action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP,
                    args=ActivateAppArgs(bundle_id="com.apple.TextEdit")
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(planner_in.history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(
                    action_id="act-2", obs_id=obs_id, op=Op.SET_TEXT,
                    args=SetTextArgs(text_span=(0, 4)), target_spec=spec
                )
                return PlannerOutput(decision=ActionDecision(action=act))
            else:
                return PlannerOutput(decision=DoneDecision(reason="Leakage verification done."))

    planner = LeakageCheckingPlanner()
    orch, _, _, _ = _setup_multistep_harness(planner, obs_sequence=obs_sequence)
    req = GoalRequest(goal_id="g-leakage", goal_text="Check leakage", source="api")
    res = orch.execute_goal(req)

    assert res.status == GoalExecutionState.COMPLETED
    assert len(inputs_captured) == 3

    # Step 1 input obs_id
    assert inputs_captured[0].obs_id == "obs-test-100"
    # Step 2 input obs_id MUST be obs-test-200, strictly independent from Step 1
    assert inputs_captured[1].obs_id == "obs-test-200"
    # Verify that Step 2's target spec resolution is performed against obs-test-200
    res_outcome = resolve_semantic(obs2, SemanticTargetSpec(obs_id=inputs_captured[1].obs_id, role="AXTextArea"))
    assert res_outcome.kind == "RESOLVED"
    assert res_outcome.target.obs_id == "obs-test-200"
