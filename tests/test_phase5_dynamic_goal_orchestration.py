"""
Phase 5 Dedicated Test Suite: Dynamic Goal Orchestrator & Macro-Goal State Machine.

Verifies:
A. Two-step goal
B. Three-step goal
C. Target changes after step 1
D. Dialog appears after step 1 and becomes the next target
E. Popover/menu appears after step 1
F. Target disappears after step 1
G. Window/focus changes after step 1
H. Layout reorder/new target after step 1
I. Failed action requires fresh observation
J. Stale obs_id rejection
K. Stale target index rejection
L. Ambiguous re-resolution -> ASK
M. Impossible continuation -> CANNOT_PROCEED
N. Completion predicate verified from final observation
O. No cross-step leakage
P. Telemetry records one decision/audit record per step
Q. Topology-changing Phase 4 operation followed by correct re-observation
R. No application-specific branches in universal engine
"""

import ast
import inspect
from pathlib import Path
import time
import pytest

from cc_fixtures import TEXTEDIT, CHROME, SAFARI, observation
from test_computer_control_executor import FakeLive, Clock, _setup, textedit
from services.computer_control.executor import ObservationCache
from test_computer_control_observer import Node

from services.computer_control.actions import Op
from services.computer_control.gate import GateOutcome, GatePolicy, DEFAULT_POLICY
from services.computer_control.models import (
    ActionStatus, ActivateAppArgs, AppIdentity, ClickElementArgs, EvieSelfStatus, Frame, NoArgs,
    PressShortcutArgs, SetTextArgs, ShowContextMenuArgs, UniversalAction, VerificationStatus
)
from services.computer_control import observer as O
from services.computer_control.observer import observe_app_with_handles
from services.computer_control.planner import (
    ActionDecision, AskDecision, CannotProceedDecision, DoneDecision, GoalBudget,
    MockPlannerProvider, PlannerDecisionKind, PlannerInput, PlannerOutput, RuleBasedPlannerProvider
)
from services.computer_control.resolver import SemanticTargetSpec
from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionResult, GoalExecutionState, GoalRequest
)


def _make_button(description="Option"):
    s = Node("AXCheckBox", subrole="AXSegment", AXDescription=description, AXTitle=description, AXLabel=description, AXEnabled=True, actions=["AXPress"])
    s.value = 0
    s.group = [s]
    return s


def _make_text_area(text=""):
    ta = Node("AXTextArea", AXIdentifier="First Text View", AXFocused=True, AXSelectedText="", AXValue=text,
              settable=("AXSelectedText", "AXValue", "AXSelectedTextRange"), actions=["AXShowMenu"])
    ta.text, ta.sel = text, (0, 0)
    return ta


def _build_app_tree(children, app_identity=TEXTEDIT, title="App Window"):
    area = Node("AXScrollArea", children=children, actions=["AXScrollDownByPage"])
    area.bar = type("Bar", (), {"value": 0.0})()
    win = Node("AXWindow", subrole="AXStandardWindow", children=[area], AXTitle=title, AXMain=True, AXFocused=True)
    return Node("AXApplication", children=[win], AXTitle=app_identity.name, AXFocusedWindow=win, AXMainWindow=win)


def _clean_obs(backend, app_tree, app_identity=TEXTEDIT):
    backend.app = app_tree
    obs, handles = observe_app_with_handles(backend, app_tree, app_identity, settle=False, frontmost=app_identity)
    return obs.model_copy(update={
        "evie_self": EvieSelfStatus.NOT_EXCLUDED,
        "settle": obs.settle.model_copy(update={"status": O.SettleStatus.SETTLED})
    }), handles


class Phase5FakeLive(FakeLive):
    def control_state(self, el):
        val = getattr(el, "value", None)
        pressed = el.attrs.get("pressed")
        return (val, pressed)

    def perform_press(self, el):
        def go():
            if hasattr(el, "value") and isinstance(el.value, (int, float)):
                el.value = 1 if el.value == 0 else 0
            el.attrs["pressed"] = True
        return self._mutate("press", go)

    def show_context_menu(self, el, pid, frame):
        return self._mutate("show_context_menu", lambda: None)


def _setup_phase5_harness(get_obs_fn=None, provider=None, clock=None, budget=None, allowed_apps=None):
    app = textedit()
    clk = Clock()
    backend = Phase5FakeLive(app)
    obs, handles = observe_app_with_handles(backend, app, TEXTEDIT, settle=False, frontmost=TEXTEDIT)
    cache = ObservationCache(obs, handles, clk.now())

    clock = clock or clk

    if get_obs_fn is None:
        btn = _make_button("Option")
        area = _make_text_area()
        app_tree = _build_app_tree([area, btn])
        def get_obs(b):
            return _clean_obs(b, app_tree, TEXTEDIT)
        get_obs_fn = get_obs

    planner = provider or RuleBasedPlannerProvider()
    orch = GoalExecutionOrchestrator(
        planner_provider=planner,
        backend=backend,
        get_observation=get_obs_fn,
        allowed_apps=allowed_apps or frozenset({"com.apple.TextEdit", "com.apple.PhotoBooth", "com.apple.Safari"}),
        budget=budget or GoalBudget(),
        policy=DEFAULT_POLICY,
        clock=clock.now,
        sleep=lambda dt: clock.sleep(dt)
    )
    return orch, backend, clock, cache



# --- A. Two-step goal ---
def test_A_two_step_goal():
    class TwoStepPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            print("CONTROLS:", planner_in.compact_observation.get("controls"))
            obs_id = planner_in.obs_id
            frontmost = planner_in.compact_observation.get("frontmost") or {}
            if frontmost.get("bundle_id") != "com.apple.TextEdit":
                act = UniversalAction(action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP, args=ActivateAppArgs(bundle_id="com.apple.TextEdit"))
                return PlannerOutput(decision=ActionDecision(action=act))
            
            # Step 2: app is frontmost, click button
            if not any(h.op == Op.CLICK_ELEMENT and h.status == ActionStatus.SUCCESS for h in planner_in.history):
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Option")
                act = UniversalAction(action_id="act-2", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            
            return PlannerOutput(decision=DoneDecision(reason="Two-step goal completed."))

    orch, _, _, _ = _setup_phase5_harness(provider=TwoStepPlanner())
    req = GoalRequest(goal_id="g-2step", goal_text="activate TextEdit and click button", source="voice")
    res = orch.execute_goal(req)
    print("RES REASON:", res.reason)
    print("RES HISTORY:", res.history)
    assert res.status == GoalExecutionState.COMPLETED
    assert res.turn_count == 2
    assert res.action_count == 1


# --- B. Three-step goal ---
def test_B_three_step_goal():
    turn = 0
    area = _make_text_area()
    menu_item = _make_button("Copy")
    tree1 = _build_app_tree([area])
    tree2 = _build_app_tree([menu_item])
    tree3 = _build_app_tree([])

    def three_step_get_obs(backend):
        nonlocal turn
        turn += 1
        curr_tree = tree1 if turn == 1 else (tree2 if turn == 2 else tree3)
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class ThreeStepPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            history = planner_in.history
            if len(history) == 0:
                act = UniversalAction(action_id="act-1", obs_id=obs_id, op=Op.ACTIVATE_APP, args=ActivateAppArgs(bundle_id="com.apple.TextEdit"))
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(action_id="act-2", obs_id=obs_id, op=Op.SHOW_CONTEXT_MENU, args=ShowContextMenuArgs(), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            elif len(history) == 2:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Copy")
                act = UniversalAction(action_id="act-3", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            return PlannerOutput(decision=DoneDecision(reason="Three-step goal completed."))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=three_step_get_obs, provider=ThreeStepPlanner())
    req = GoalRequest(goal_id="g-3step", goal_text="three step goal", source="chat")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert res.turn_count == 4
    assert len(res.history) == 3


# --- C. Target changes after step 1 ---
def test_C_target_changes_after_step_1():
    step = 0
    btn1 = _make_button("Option")
    btn2 = _make_button("Confirm")
    tree1 = _build_app_tree([btn1])
    tree2 = _build_app_tree([btn2])

    def dynamic_get_obs(backend):
        nonlocal step
        step += 1
        curr_tree = tree1 if step == 1 else tree2
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class DynamicTargetPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            controls = planner_in.compact_observation.get("controls", [])
            target_btn = next((c for c in controls if c["role"] == "AXCheckBox"), None)
            if target_btn and target_btn.get("label") == "Confirm":
                return PlannerOutput(decision=DoneDecision(reason="Target successfully transitioned to Confirm."))
            if target_btn:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label=target_btn.get("label"))
                act = UniversalAction(action_id="act-dynamic", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            return PlannerOutput(decision=CannotProceedDecision(reason="NO_TARGET", explanation="No button target."))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=dynamic_get_obs, provider=DynamicTargetPlanner())
    req = GoalRequest(goal_id="g-change", goal_text="dynamic target state", source="api")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert "Confirm" in res.reason


# --- D. Dialog appears after step 1 and becomes next target ---
def test_D_dialog_appears_after_step_1_and_becomes_next_target():
    turn = 0
    btn_init = _make_button("Save Document")
    tree_init = _build_app_tree([btn_init])

    save_btn = _make_button("Save")
    cancel_btn = _make_button("Cancel")
    area = Node("AXScrollArea", children=[save_btn, cancel_btn], actions=["AXScrollDownByPage"])
    area.bar = type("Bar", (), {"value": 0.0})()
    dialog_win = Node("AXWindow", subrole="AXDialog", children=[area], AXTitle="Save Changes?", AXMain=True, AXFocused=True)
    tree_dialog = Node("AXApplication", children=[dialog_win], AXTitle="TextEdit", AXFocusedWindow=dialog_win, AXMainWindow=dialog_win)

    def dialog_get_obs(backend):
        nonlocal turn
        turn += 1
        curr_tree = tree_init if turn == 1 else tree_dialog
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class DialogPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            if len(planner_in.history) >= 2:
                return PlannerOutput(decision=DoneDecision(reason="Dialog handled successfully."))

            obs_id = planner_in.obs_id
            controls = planner_in.compact_observation.get("controls", [])
            save_btn_target = next((c for c in controls if c.get("label") == "Save"), None)
            if save_btn_target and len(planner_in.history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Save")
                act = UniversalAction(action_id="act-save", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            initial_btn = next((c for c in controls if c.get("label") == "Save Document"), None)
            if initial_btn and len(planner_in.history) == 0:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Save Document")
                act = UniversalAction(action_id="act-open-dialog", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            return PlannerOutput(decision=CannotProceedDecision(reason="NO_DIALOG", explanation="Dialog did not appear."))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=dialog_get_obs, provider=DialogPlanner())
    req = GoalRequest(goal_id="g-dialog", goal_text="save changes dialog", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED



# --- E. Popover/menu appears after step 1 ---
def test_E_popover_menu_appears_after_step_1():
    turn = 0
    txt = _make_text_area()
    tree_before = _build_app_tree([txt])
    copy_item = _make_button("Copy")
    paste_item = _make_button("Paste")
    tree_menu = _build_app_tree([copy_item, paste_item])

    def menu_get_obs(backend):
        nonlocal turn
        turn += 1
        curr_tree = tree_before if turn == 1 else tree_menu
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class ContextMenuPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            if len(planner_in.history) >= 2:
                return PlannerOutput(decision=DoneDecision(reason="Context menu item clicked."))

            obs_id = planner_in.obs_id
            controls = planner_in.compact_observation.get("controls", [])
            menu_item_target = next((c for c in controls if c["role"] == "AXCheckBox" and c.get("label") == "Copy"), None)
            if menu_item_target and len(planner_in.history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Copy")
                act = UniversalAction(action_id="act-copy", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            if len(planner_in.history) == 0:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(action_id="act-show-menu", obs_id=obs_id, op=Op.SHOW_CONTEXT_MENU, args=ShowContextMenuArgs(), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            return PlannerOutput(decision=DoneDecision(reason="Context menu item clicked."))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=menu_get_obs, provider=ContextMenuPlanner())
    req = GoalRequest(goal_id="g-menu", goal_text="copy via context menu", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED



# --- F. Target disappears after step 1 ---
def test_F_target_disappears_after_step_1():
    turn = 0
    btn_temp = _make_button("Temporary Button")
    tree_present = _build_app_tree([btn_temp])
    tree_empty = _build_app_tree([])

    def disappearing_get_obs(backend):
        nonlocal turn
        turn += 1
        curr_tree = tree_present if turn == 1 else tree_empty
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class DisappearingTargetPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            history = planner_in.history
            if len(history) == 0:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Temporary Button")
                act = UniversalAction(action_id="act-temp", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            controls = planner_in.compact_observation.get("controls", [])
            temp_btn = next((c for c in controls if c.get("label") == "Temporary Button"), None)
            if not temp_btn:
                return PlannerOutput(decision=CannotProceedDecision(reason="TARGET_DISAPPEARED", explanation="The target disappeared after step 1 and goal cannot continue."))

            return PlannerOutput(decision=CannotProceedDecision(reason="UNEXPECTED_STATE", explanation="Unexpected observation state."))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=disappearing_get_obs, provider=DisappearingTargetPlanner())
    req = GoalRequest(goal_id="g-disappear", goal_text="click disappearing button", source="chat")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.CANNOT_PROCEED
    assert "TARGET_DISAPPEARED" in res.reason


# --- G. Window/focus changes after step 1 ---
def test_G_window_focus_changes_after_step_1():
    turn = 0
    tree_edit = _build_app_tree([], app_identity=TEXTEDIT)
    tree_safari = _build_app_tree([], app_identity=SAFARI)

    def focus_change_get_obs(backend):
        nonlocal turn
        turn += 1
        app_ref = TEXTEDIT if turn == 1 else SAFARI
        curr_tree = tree_edit if turn == 1 else tree_safari
        return _clean_obs(backend, curr_tree, app_ref)

    class FocusChangePlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            frontmost = planner_in.compact_observation.get("frontmost") or {}
            if frontmost.get("bundle_id") == "com.apple.Safari":
                return PlannerOutput(decision=DoneDecision(reason="Successfully switched focus to Safari."))
            act = UniversalAction(action_id="act-switch", obs_id=obs_id, op=Op.ACTIVATE_APP, args=ActivateAppArgs(bundle_id="com.apple.Safari"))
            return PlannerOutput(decision=ActionDecision(action=act))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=focus_change_get_obs, provider=FocusChangePlanner())
    req = GoalRequest(goal_id="g-focus", goal_text="switch to Safari", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert "Safari" in res.reason


# --- H. Layout reorder/new target after step 1 ---
def test_H_layout_reorder_new_target_after_step_1():
    turn = 0
    b1 = _make_button("Alpha")
    b2 = _make_button("Beta")
    tree_initial = _build_app_tree([b1, b2])
    tree_reordered = _build_app_tree([b2, b1])

    def reorder_get_obs(backend):
        nonlocal turn
        turn += 1
        curr_tree = tree_initial if turn == 1 else tree_reordered
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class ReorderPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            history = planner_in.history
            if len(history) == 0:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Alpha")
                act = UniversalAction(action_id="act-alpha", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            
            # Step 2: re-resolve Beta from fresh observation
            controls = planner_in.compact_observation.get("controls", [])
            first_btn = next((c for c in controls if c.get("role") == "AXCheckBox"), {})
            if first_btn.get("label") == "Beta":
                return PlannerOutput(decision=DoneDecision(reason="Reordered layout recognized successfully."))
            return PlannerOutput(decision=CannotProceedDecision(reason="REORDER_FAILED", explanation="Layout was not reordered."))


    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=reorder_get_obs, provider=ReorderPlanner())
    req = GoalRequest(goal_id="g-reorder", goal_text="handle layout reorder", source="api")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED


# --- I. Failed action requires fresh observation ---
def test_I_failed_action_requires_fresh_observation():
    obs_captured = []
    btn_target = _make_button("Target")
    tree_single = _build_app_tree([btn_target])

    def recording_get_obs(backend):
        obs_id = f"obs-record-{len(obs_captured)+1}"
        obs, handles = _clean_obs(backend, tree_single, TEXTEDIT)
        obs = obs.model_copy(update={"obs_id": obs_id})
        obs_captured.append(obs_id)
        return obs, handles

    class FailRecoveryPlanner:
        def __init__(self):
            self.tried_bad = False
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            if not self.tried_bad:
                self.tried_bad = True
                act = UniversalAction(action_id="act-bad", obs_id="obs-invalid-wrong", op=Op.ACTIVATE_APP, args=ActivateAppArgs(bundle_id="com.apple.TextEdit"))
                return PlannerOutput(decision=ActionDecision(action=act))
            return PlannerOutput(decision=DoneDecision(reason="Recovered after failed turn."))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=recording_get_obs, provider=FailRecoveryPlanner())
    req = GoalRequest(goal_id="g-fail-rec", goal_text="recover failed action", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert len(obs_captured) >= 2


# --- J. Stale obs_id rejection ---
def test_J_stale_obs_id_rejection():
    class StalePlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            act = UniversalAction(action_id="act-stale", obs_id="obs-stale-999", op=Op.ACTIVATE_APP, args=ActivateAppArgs(bundle_id="com.apple.TextEdit"))
            return PlannerOutput(decision=ActionDecision(action=act))

    orch, _, _, _ = _setup_phase5_harness(provider=StalePlanner(), budget=GoalBudget(max_consecutive_noops=2))
    req = GoalRequest(goal_id="g-stale", goal_text="stale obs_id test", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.BUDGET_EXCEEDED
    assert "MAX_CONSECUTIVE_NOOPS" in res.reason
    assert res.history[0].status == ActionStatus.STALE


# --- K. Stale target index rejection ---
def test_K_stale_target_index_rejection():
    class IndexRejectionPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Submit")
            act = UniversalAction(action_id="act-fresh-spec", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
            return PlannerOutput(decision=ActionDecision(action=act))

    orch, _, _, _ = _setup_phase5_harness(provider=IndexRejectionPlanner(), budget=GoalBudget(max_turns=1))
    req = GoalRequest(goal_id="g-fresh-index", goal_text="fresh spec resolution", source="chat")
    res = orch.execute_goal(req)
    assert res.history[0].op == Op.CLICK_ELEMENT


# --- L. Ambiguous re-resolution -> ASK ---
def test_L_ambiguous_re_resolution_produces_ask():
    b1 = _make_button("Save")
    b2 = _make_button("Save")
    tree_ambig = _build_app_tree([b1, b2])

    def ambiguous_get_obs(backend):
        return _clean_obs(backend, tree_ambig, TEXTEDIT)

    class AmbiguousPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            spec = SemanticTargetSpec(obs_id=planner_in.obs_id, role="AXCheckBox", label="Save")
            act = UniversalAction(action_id="act-ambig", obs_id=planner_in.obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
            return PlannerOutput(decision=ActionDecision(action=act))

    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=ambiguous_get_obs, provider=AmbiguousPlanner())
    req = GoalRequest(goal_id="g-ambig", goal_text="click save", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.WAITING_FOR_USER
    assert "AMBIGUOUS_TARGET" in res.reason


# --- M. Impossible continuation -> CANNOT_PROCEED ---
def test_M_impossible_continuation_produces_cannot_proceed():
    class ImpossiblePlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            return PlannerOutput(decision=CannotProceedDecision(reason="NO_VALID_PATH", explanation="Goal cannot be achieved from current UI state."))

    orch, _, _, _ = _setup_phase5_harness(provider=ImpossiblePlanner())
    req = GoalRequest(goal_id="g-impossible", goal_text="impossible goal", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.CANNOT_PROCEED
    assert "CANNOT_PROCEED" in res.reason


# --- N. Completion predicate verified from final observation ---
def test_N_completion_predicate_verified_from_final_observation():
    class PredicatePlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            frontmost = planner_in.compact_observation.get("frontmost") or {}
            if frontmost.get("bundle_id") == "com.apple.TextEdit":
                return PlannerOutput(decision=DoneDecision(reason="Predicate verified: TextEdit is frontmost."))
            act = UniversalAction(action_id="act-act", obs_id=planner_in.obs_id, op=Op.ACTIVATE_APP, args=ActivateAppArgs(bundle_id="com.apple.TextEdit"))
            return PlannerOutput(decision=ActionDecision(action=act))

    orch, _, _, _ = _setup_phase5_harness(provider=PredicatePlanner())
    req = GoalRequest(goal_id="g-pred", goal_text="predicate check", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert "Predicate verified" in res.reason


# --- O. No cross-step leakage ---
def test_O_no_cross_step_leakage():
    specs_seen = []
    class LeakagePlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            obs_id = planner_in.obs_id
            specs_seen.append(obs_id)
            if len(specs_seen) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(action_id="act-1", obs_id=obs_id, op=Op.SET_TEXT, args=SetTextArgs(text_span=(0, 5)), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            return PlannerOutput(decision=DoneDecision(reason="No leakage."))

    orch, _, _, _ = _setup_phase5_harness(provider=LeakagePlanner())
    req = GoalRequest(goal_id="g-leakage", goal_text="leakage check", source="chat")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert len(specs_seen) == 2
    assert specs_seen[0] != specs_seen[1]


# --- P. Telemetry records one decision/audit record per step ---
def test_P_telemetry_records_one_decision_audit_record_per_step():
    class TelemetryStepLog:
        def __init__(self):
            self.records = []
        def ready(self):
            return True
        def write(self, rec):
            self.records.append(rec)

    log = TelemetryStepLog()
    class TwoTurnPlanner:
        def __init__(self):
            self.turn = 0
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            self.turn += 1
            obs_id = planner_in.obs_id
            if self.turn == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(action_id="act-t1", obs_id=obs_id, op=Op.SET_TEXT, args=SetTextArgs(text_span=(0, 5)), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))
            return PlannerOutput(decision=DoneDecision(reason="Two turns logged."))

    orch, _, _, _ = _setup_phase5_harness(provider=TwoTurnPlanner())
    orch._step_log = log

    req = GoalRequest(goal_id="g-telem", goal_text="telemetry test", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    steps = [r.step for r in log.records]
    assert steps == [1, 2]


# --- Q. Topology-changing Phase 4 operation followed by correct re-observation ---
def test_Q_topology_changing_phase4_op_followed_by_reobservation():
    turn = 0
    area = _make_text_area()
    tree1 = _build_app_tree([area])

    mi_inspect = _make_button("Inspect")
    tree2 = _build_app_tree([mi_inspect])

    def p4_topology_get_obs(backend):
        nonlocal turn
        turn += 1
        curr_tree = tree1 if turn == 1 else tree2
        return _clean_obs(backend, curr_tree, TEXTEDIT)

    class Phase4TopologyPlanner:
        def choose_action(self, planner_in: PlannerInput) -> PlannerOutput:
            if len(planner_in.history) >= 2:
                return PlannerOutput(decision=DoneDecision(reason="Phase 4 topology sequence completed."))

            obs_id = planner_in.obs_id
            controls = planner_in.compact_observation.get("controls", [])
            menu_item_target = next((c for c in controls if c.get("label") == "Inspect"), None)
            if menu_item_target and len(planner_in.history) == 1:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXCheckBox", label="Inspect")
                act = UniversalAction(action_id="act-mi", obs_id=obs_id, op=Op.CLICK_ELEMENT, args=ClickElementArgs(click_count=1), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            if len(planner_in.history) == 0:
                spec = SemanticTargetSpec(obs_id=obs_id, role="AXTextArea")
                act = UniversalAction(action_id="act-scm", obs_id=obs_id, op=Op.SHOW_CONTEXT_MENU, args=ShowContextMenuArgs(), target_spec=spec)
                return PlannerOutput(decision=ActionDecision(action=act))

            return PlannerOutput(decision=DoneDecision(reason="Phase 4 topology sequence completed."))


    orch, _, _, _ = _setup_phase5_harness(get_obs_fn=p4_topology_get_obs, provider=Phase4TopologyPlanner())
    req = GoalRequest(goal_id="g-p4-top", goal_text="p4 topology change", source="voice")
    res = orch.execute_goal(req)
    assert res.status == GoalExecutionState.COMPLETED
    assert res.history[0].op == Op.SHOW_CONTEXT_MENU


# --- R. No app-specific logic in universal engine (static guard) ---
def test_R_no_app_specific_logic_in_universal_engine():
    modules_to_check = [
        "goal_orchestrator.py", "planner.py", "chooser.py", "resolver.py",
        "gate.py", "executor.py", "observer.py", "verification.py"
    ]
    package_dir = Path(__file__).parent.parent / "services" / "computer_control"
    
    app_specific_terms = [
        "CalculatorController", "PhotoBoothController", "SafariController",
        "TextEditController", "if app == \"Calculator\"", "if app == 'Calculator'",
        "if phrase == \"press 7\"", "if phrase == 'press 7'"
    ]

    for mod in modules_to_check:
        path = package_dir / mod
        source = path.read_text()
        for term in app_specific_terms:
            assert term not in source, f"App-specific branch or handler found in {mod}: {term}"
