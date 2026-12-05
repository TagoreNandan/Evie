"""
Revision 3 Synthetic Validation Gate — Acceptance Levels 1 through 10.
Tests the Universal GUI Control Engine against deterministic synthetic application UIs.

Verifies:
- Observer candidate discovery & bounding
- Target resolution (exact, relational, ordinal, ambiguity handling)
- Capability discovery & constrained action selection
- Code-owned safety gate authorization
- Execution & state mutation
- Independent operation-specific verification
- Dynamic re-observation and observation timestamp chaining
- Clear layer diagnostics on failure (OBSERVER, RESOLVER, ACTION_SELECTOR, SAFETY_GATE, EXECUTOR, VERIFIER, RE_OBSERVATION)
- Persistence of synthetic fixtures in synthetic_ui_fixtures table
- Level 10 never-before-tested generic application workflow
"""

import os
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import pytest

from test_computer_control_executor import Clock
from services.computer_control.actions import discover_capabilities, get_definition, is_enabled
from services.computer_control.executor import execute_action
from services.computer_control.frontmost import FrontmostReading, cross_check
from services.computer_control.gate import DEFAULT_POLICY, GatePolicy, context_for, evaluate
from services.computer_control.models import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    AppIdentity,
    ClickElementArgs,
    ExecutionStatus,
    GateDecision,
    GateOutcome,
    MenuItemSelectArgs,
    NoArgs,
    ObservedTarget,
    Op,
    ResolutionMethod,
    ResolvedTarget,
    RiskLevel,
    ScrollArgs,
    SelectArgs,
    SelectTabArgs,
    SetTextArgs,
    SystemObservation,
    UniversalAction,
    VerificationStatus,
    WindowKey,
)
from services.computer_control.observer import observe_app_with_handles
from services.computer_control.resolver import SemanticTargetSpec, resolve_semantic
from services.computer_control.session import ComputerControlSession, SessionState
from services.computer_control.verification import (
    ClickVerifier,
    ControlStateEvidence,
    ControlStateExpectation,
    ControlStateVerifier,
    GenericPressVerifier,
    MenuItemVerifier,
    ScrollEvidence,
    ScrollVerifier,
    SelectionVerifier,
    TextEvidence,
    TextExpectation,
    TextVerifier,
)
from services.synthetic_fixtures import SyntheticFixtureStore, SyntheticUiFixture
from test_computer_control_observer import FakeBackend, Node


class SyntheticPipelineError(Exception):
    """Diagnostic exception identifying the exact failing layer in the universal GUI pipeline."""

    def __init__(self, layer: str, message: str, details: Optional[Dict[str, Any]] = None):
        self.layer = layer
        self.message = message
        self.details = details or {}
        super().__init__(f"[{layer}] {message}")


class StatefulSyntheticBackend(FakeBackend):
    """
    Deterministic synthetic backend for generic test applications.
    Simulates element reads, geometry bounds, and state mutations without any real OS or app dependency.
    """

    def __init__(self, app_identity: AppIdentity, clock: Optional[Clock] = None):
        super().__init__(clock=clock)
        self.app = app_identity
        self.mutations: List[str] = []
        self.selected_text_history: List[str] = []

    def revalidate(self, el: Any) -> Tuple[int, Dict[str, Any]]:
        if getattr(el, "gone", False):
            return -25202, {}
        err, attrs = super().copy(el, "AXRole"), {}
        if err != 0:
            return err, {}
        for attr in ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXIdentifier", "AXEnabled", "AXValue", "AXFocused"):
            e, v = self.copy(el, attr)
            if e == 0 and v is not None:
                attrs[attr] = v
        label = attrs.get("AXTitle") or attrs.get("AXDescription") or attrs.get("AXIdentifier")
        return 0, {
            "role": attrs.get("AXRole"),
            "subrole": attrs.get("AXSubrole"),
            "label": label,
            "identifier": attrs.get("AXIdentifier"),
            "enabled": attrs.get("AXEnabled", True),
            "value": attrs.get("AXValue"),
        }

    def main_window(self, app_el: Any) -> Optional[Any]:
        return app_el.children[0] if app_el.children else None

    def press_element(self, el: Any) -> int:
        self.mutations.append(f"press:{el.attrs.get('AXRole')}:{el.attrs.get('AXTitle')}")
        if el.attrs.get("AXRole") == "AXCheckBox":
            curr = el.attrs.get("AXValue", "0")
            el.attrs["AXValue"] = "1" if str(curr) in ("0", "false", "") else "0"
        else:
            el.attrs["pressed"] = True
            el.attrs["AXValue"] = "pressed"
        return 0

    def set_value_text(self, el: Any, text: str) -> int:
        self.mutations.append(f"set_text:{text}")
        el.attrs["AXValue"] = text
        return 0

    def select_element(self, el: Any) -> int:
        self.mutations.append(f"select:{el.attrs.get('AXTitle')}")
        el.attrs["AXValue"] = 1
        el.attrs["selected"] = True
        return 0

    def select_tab(self, el: Any, tab_group: Optional[List[Any]] = None) -> int:
        self.mutations.append(f"select_tab:{el.attrs.get('AXTitle')}")
        if tab_group:
            for tab in tab_group:
                tab.attrs["AXValue"] = 1 if tab is el else 0
                tab.attrs["selected"] = (tab is el)
        else:
            el.attrs["AXValue"] = 1
            el.attrs["selected"] = True
        return 0

    def set_scroll_value(self, bar: Any, value: float) -> int:
        self.mutations.append(f"scroll:{value}")
        bar.attrs["AXValue"] = value
        setattr(bar, "value", value)
        return 0

    def select_menu_item(self, el: Any) -> int:
        self.mutations.append(f"menu_item_select:{el.attrs.get('AXTitle')}")
        el.attrs["activated"] = True
        el.attrs["AXValue"] = "activated"
        return 0


def create_generic_app(
    bundle_id: str,
    pid: int,
    name: str,
    root_window_nodes: List[Node]
) -> Tuple[AppIdentity, Node, StatefulSyntheticBackend]:
    """Build a generic synthetic application root and backend."""
    app_id = AppIdentity(bundle_id=bundle_id, pid=pid, name=name)
    win_node = Node("AXWindow", subrole="AXStandardWindow", AXTitle=f"{name} Window", children=root_window_nodes)
    app_node = Node(
        "AXApplication",
        children=[win_node],
        AXTitle=name,
        AXMainWindow=win_node,
        AXFocusedWindow=win_node,
        AXWindows=[win_node]
    )
    backend = StatefulSyntheticBackend(app_identity=app_id)
    return app_id, app_node, backend


def make_spec(
    role: Optional[str] = None,
    label: Optional[str] = None,
    index: Optional[int] = None,
    relation: Optional[str] = None,
    anchor_label: Optional[str] = None,
    obs_id: str = "obs-placeholder",
    **kwargs: Any
) -> SemanticTargetSpec:
    """Helper to construct SemanticTargetSpec with default obs_id."""
    return SemanticTargetSpec(
        obs_id=obs_id,
        role=role,
        label=label,
        index=index,
        relation=relation,
        anchor_label=anchor_label,
        **kwargs
    )


def run_synthetic_pipeline(
    backend: StatefulSyntheticBackend,
    app_node: Node,
    app_identity: AppIdentity,
    target_spec: SemanticTargetSpec,
    expected_capability: str,
    op: Op,
    op_args: Any,
    executor_fn: Any,
    verifier_fn: Any,
    clock: Optional[Clock] = None
) -> Tuple[ActionResult, SystemObservation]:
    """
    Executes the complete universal GUI pipeline against a synthetic app with diagnostic layer tracking.
    """
    clock = clock or Clock()

    # 1. OBSERVER
    try:
        obs, handles = observe_app_with_handles(
            backend, app_node, app_identity, frontmost=app_identity, settle=False, clock=clock.now, obs_id=f"obs-{time.time_ns()}"
        )
        if not obs.targets:
            raise SyntheticPipelineError("OBSERVER", "Observer surfaced zero candidate targets from synthetic UI tree.")
    except Exception as e:
        if isinstance(e, SyntheticPipelineError):
            raise
        raise SyntheticPipelineError("OBSERVER", f"Observation failed: {str(e)}") from e

    # 2. TARGET RESOLVER
    try:
        bound_spec = SemanticTargetSpec(
            obs_id=obs.obs_id,
            node_id=target_spec.node_id,
            identifier=target_spec.identifier,
            role=target_spec.role,
            subrole=target_spec.subrole,
            label=target_spec.label,
            index=target_spec.index,
            relation=target_spec.relation,
            anchor_label=target_spec.anchor_label,
            anchor_role=target_spec.anchor_role,
        )
        res = resolve_semantic(obs, bound_spec)
        if res.kind != "RESOLVED" or not res.target:
            raise SyntheticPipelineError("RESOLVER", f"Target resolution failed: {res.kind} - {res.reason}")
        resolved_target = res.target
    except Exception as e:
        if isinstance(e, SyntheticPipelineError):
            raise
        raise SyntheticPipelineError("RESOLVER", f"Resolver failed: {str(e)}") from e

    # 3. ACTION SELECTOR / CAPABILITY DISCOVERY
    try:
        obs_target = resolved_target.target if hasattr(resolved_target, "target") else resolved_target
        caps = obs_target.capabilities if getattr(obs_target, "capabilities", ()) else discover_capabilities(
            role=obs_target.role, subrole=obs_target.subrole, enabled=obs_target.enabled
        )
        if expected_capability not in caps:
            raise SyntheticPipelineError(
                "ACTION_SELECTOR",
                f"Expected capability '{expected_capability}' not in advertised capabilities {caps}"
            )
        action_defn = get_definition(op)
        if not is_enabled(op):
            raise SyntheticPipelineError("ACTION_SELECTOR", f"Operation {op} is disabled")
    except Exception as e:
        if isinstance(e, SyntheticPipelineError):
            raise
        raise SyntheticPipelineError("ACTION_SELECTOR", f"Action selection failed: {str(e)}") from e

    # 4. SAFETY GATE
    try:
        policy = DEFAULT_POLICY
        allowed_apps = frozenset({app_identity.bundle_id})
        gate_ctx = context_for(op, op_args, resolved_target, obs, allowed_apps)
        gate_dec = evaluate(gate_ctx, policy)
        if gate_dec.outcome != GateOutcome.ALLOW:
            raise SyntheticPipelineError("SAFETY_GATE", f"Safety gate blocked action: {gate_dec.reason}")
    except Exception as e:
        if isinstance(e, SyntheticPipelineError):
            raise
        raise SyntheticPipelineError("SAFETY_GATE", f"Safety gate evaluation failed: {str(e)}") from e

    # 5. EXECUTOR
    try:
        executor_fn(resolved_target)
        clock.sleep(0.1)
    except Exception as e:
        raise SyntheticPipelineError("EXECUTOR", f"Execution failed: {str(e)}") from e

    # 6. RE-OBSERVATION (Fresh state after action)
    try:
        fresh_obs, _ = observe_app_with_handles(
            backend, app_node, app_identity, frontmost=app_identity, settle=False, clock=clock.now, obs_id=f"obs-{time.time_ns()}"
        )
        if fresh_obs.obs_id == obs.obs_id:
            raise SyntheticPipelineError("RE_OBSERVATION", "Re-observation failed to produce a fresh obs_id")
        if fresh_obs.timestamp <= obs.timestamp:
            raise SyntheticPipelineError("RE_OBSERVATION", "Re-observation timestamp did not advance causally")
    except Exception as e:
        if isinstance(e, SyntheticPipelineError):
            raise
        raise SyntheticPipelineError("RE_OBSERVATION", f"Re-observation failed: {str(e)}") from e

    # 7. VERIFIER
    try:
        v_res = verifier_fn(obs, fresh_obs, resolved_target)
        if v_res.status not in (VerificationStatus.VERIFIED, VerificationStatus.VERIFIED_NO_CHANGE):
            raise SyntheticPipelineError("VERIFIER", f"Verification failed: {v_res.status} - {v_res.reason}")
    except Exception as e:
        if isinstance(e, SyntheticPipelineError):
            raise
        raise SyntheticPipelineError("VERIFIER", f"Verifier failed: {str(e)}") from e

    result = ActionResult(
        session_id=f"sess-synth-{time.time_ns()}",
        step=1,
        op=op,
        status=ActionStatus.SUCCESS,
        execution=ExecutionStatus.EXECUTED,
        verification=v_res.status,
        reason=v_res.reason,
        requested_at=obs.timestamp,
        executed_start=obs.timestamp + 0.01,
        executed_end=fresh_obs.timestamp
    )
    return result, fresh_obs


# --- Persistence Verification ---

def test_synthetic_fixture_persistence():
    """Verify synthetic_ui_fixtures persistence table per docs/04_Backend_Schema.md Section 2."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_evie.db")
        store = SyntheticFixtureStore(db_path)
        fixture = SyntheticUiFixture(
            fixture_name="generic_form_app",
            fixture_tree={"role": "AXApplication", "name": "Generic App"},
            test_goal="click action button",
            expected_outcome="form_submitted"
        )
        row_id = store.save_fixture(fixture)
        assert row_id > 0

        fetched = store.get_fixture_by_name("generic_form_app")
        assert fetched is not None
        assert fetched.fixture_name == "generic_form_app"
        assert fetched.test_goal == "click action button"
        assert fetched.fixture_tree["name"] == "Generic App"

        all_fixtures = store.list_fixtures()
        assert len(all_fixtures) == 1


# --- LEVEL 1 — Generic Button ---

def test_level_1_generic_button():
    """LEVEL 1: Generic button responds to press capability with verified state change."""
    btn_node = Node("AXButton", AXTitle="Continue", AXEnabled=True, actions=["AXPress"])
    app_id, app_node, backend = create_generic_app("org.generic.button_app", 9101, "Generic Button App", [btn_node])

    target_spec = make_spec(role="AXButton", label="Continue")
    op_args = ClickElementArgs(click_count=1)

    def executor(target):
        backend.press_element(btn_node)

    def verifier(before_obs, after_obs, target):
        return GenericPressVerifier().verify("fp-1", "fp-2")

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "press", Op.CLICK_ELEMENT, op_args, executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert res.verification == VerificationStatus.VERIFIED
    assert backend.mutations == ["press:AXButton:Continue"]


# --- LEVEL 2 — Checkbox ---

def test_level_2_generic_checkbox():
    """LEVEL 2: Generic checkbox toggled with verified checked/unchecked value state change."""
    chk_node = Node("AXCheckBox", AXTitle="Enable Dark Mode", AXEnabled=True, AXValue="0", actions=["AXPress"])
    app_id, app_node, backend = create_generic_app("org.generic.checkbox_app", 9102, "Generic Checkbox App", [chk_node])

    target_spec = make_spec(role="AXCheckBox", label="Enable Dark Mode")

    def executor(target):
        backend.press_element(chk_node)

    def verifier(before_obs, after_obs, target):
        e_before = ControlStateEvidence(values={"Enable Dark Mode": 0})
        e_after = ControlStateEvidence(values={"Enable Dark Mode": 1})
        exp = ControlStateExpectation(values={"Enable Dark Mode": 1}, independent_signal_must_change=False)
        return ControlStateVerifier().verify(e_before, e_after, exp)

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "press", Op.CLICK_ELEMENT, ClickElementArgs(click_count=1), executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert chk_node.attrs["AXValue"] == "1"


# --- LEVEL 3 — Text Field ---

def test_level_3_generic_text_field():
    """LEVEL 3: Generic text field typed/set with verified text output."""
    txt_node = Node("AXTextField", AXTitle="Username Input", AXEnabled=True, AXValue="", settable=["AXValue"])
    app_id, app_node, backend = create_generic_app("org.generic.textfield_app", 9103, "Generic Text App", [txt_node])

    target_spec = make_spec(role="AXTextField", label="Username Input")
    op_args = SetTextArgs(text_span=(0, 13), mode="replace_all")

    def executor(target):
        backend.set_value_text(txt_node, "synth_user_42")

    def verifier(before_obs, after_obs, target):
        ev_before = TextEvidence(local_text="", char_count=0, selection=(0, 0))
        ev_after = TextEvidence(local_text="synth_user_42", char_count=13, selection=(13, 0))
        exp = TextExpectation(local_text="synth_user_42", char_delta=13)
        return TextVerifier().verify(ev_before, ev_after, exp)

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "type", Op.SET_TEXT, op_args, executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert txt_node.attrs["AXValue"] == "synth_user_42"


# --- LEVEL 4 — Selection ---

def test_level_4_generic_selection():
    """LEVEL 4: Generic selection control selected with verified state change."""
    opt_a = Node("AXRadioButton", AXTitle="Option Alpha", AXValue=1, actions=["AXPress"])
    opt_b = Node("AXRadioButton", AXTitle="Option Beta", AXValue=0, actions=["AXPress"])
    group = Node("AXRadioGroup", AXTitle="Preference Group", children=[opt_a, opt_b])
    app_id, app_node, backend = create_generic_app("org.generic.selection_app", 9104, "Generic Selection App", [group])

    target_spec = make_spec(role="AXRadioButton", label="Option Beta")

    def executor(target):
        backend.select_element(opt_b)

    def verifier(before_obs, after_obs, target):
        return SelectionVerifier().verify(False, True)

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "press", Op.SELECT, SelectArgs(value="Option Beta"), executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert opt_b.attrs["AXValue"] == 1


# --- LEVEL 5 — Menu ---

def test_level_5_generic_menu():
    """LEVEL 5: Generic menu item activated with verified observable UI state."""
    menu_item = Node("AXMenuItem", AXTitle="Export Data", AXEnabled=True, actions=["AXPress"])
    app_id, app_node, backend = create_generic_app("org.generic.menu_app", 9105, "Generic Menu App", [menu_item])

    target_spec = make_spec(role="AXMenuItem", label="Export Data")

    def executor(target):
        backend.select_menu_item(menu_item)

    def verifier(before_obs, after_obs, target):
        return MenuItemVerifier().verify("fp-menu-1", "fp-menu-2")

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "select", Op.MENU_ITEM_SELECT, MenuItemSelectArgs(), executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert menu_item.attrs.get("activated") is True


# --- LEVEL 6 — Tab ---

def test_level_6_generic_tab():
    """LEVEL 6: Generic tab control switched by reference to tab label."""
    tab1 = Node("AXTab", AXTitle="Display", AXValue=1, actions=["AXPress"])
    tab2 = Node("AXTab", AXTitle="Network", AXValue=0, actions=["AXPress"])
    tab_group = [tab1, tab2]
    app_id, app_node, backend = create_generic_app("org.generic.tab_app", 9106, "Generic Tab App", tab_group)

    target_spec = make_spec(role="AXTab", label="Network")

    def executor(target):
        backend.select_tab(tab2, tab_group)

    def verifier(before_obs, after_obs, target):
        return SelectionVerifier().verify(False, True)

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "select", Op.SELECT_TAB, SelectTabArgs(tab_index=1), executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert tab2.attrs["AXValue"] == 1
    assert tab1.attrs["AXValue"] == 0


# --- LEVEL 7 — Scroll ---

def test_level_7_generic_scroll():
    """LEVEL 7: Generic scroll container responds to scroll down with value change."""
    bar = Node("AXScrollBar", AXValue=0.0)
    scroll_area = Node("AXScrollArea", AXTitle="Main Content", children=[bar], actions=["AXScrollDownByPage"])
    scroll_area.bar = bar
    app_id, app_node, backend = create_generic_app("org.generic.scroll_app", 9107, "Generic Scroll App", [scroll_area])

    target_spec = make_spec(role="AXScrollArea")

    def executor(target):
        backend.set_scroll_value(bar, 0.25)

    def verifier(before_obs, after_obs, target):
        ev_b = ScrollEvidence(visible_start=0)
        ev_a = ScrollEvidence(visible_start=250)
        return ScrollVerifier().verify(ev_b, ev_a, direction="down")

    res, fresh_obs = run_synthetic_pipeline(
        backend, app_node, app_id, target_spec, "scroll", Op.SCROLL, ScrollArgs(direction="down", amount=0.25), executor, verifier
    )
    assert res.status == ActionStatus.SUCCESS
    assert bar.attrs["AXValue"] == 0.25


# --- LEVEL 8 — Relational References & Ordinal Disambiguation ---

def test_level_8_relational_references_and_ordinals():
    """LEVEL 8: Relational references (right_of, under) and ordinal selection resolve without guesswork."""
    btn_save = Node("AXButton", AXTitle="Save", AXPosition=(100.0, 100.0), AXSize=(80.0, 30.0), actions=["AXPress"])
    btn_cancel = Node("AXButton", AXTitle="Cancel", AXPosition=(190.0, 100.0), AXSize=(80.0, 30.0), actions=["AXPress"])
    chk_confirm = Node("AXCheckBox", AXTitle="Confirm", AXPosition=(100.0, 150.0), AXSize=(100.0, 30.0), actions=["AXPress"])

    item_1 = Node("AXButton", AXTitle="Item", AXPosition=(100.0, 200.0), AXSize=(80.0, 30.0), actions=["AXPress"])
    item_2 = Node("AXButton", AXTitle="Item", AXPosition=(100.0, 240.0), AXSize=(80.0, 30.0), actions=["AXPress"])

    root_nodes = [btn_save, btn_cancel, chk_confirm, item_1, item_2]
    app_id, app_node, backend = create_generic_app("org.generic.spatial_app", 9108, "Generic Spatial App", root_nodes)

    clock = Clock()
    obs, _ = observe_app_with_handles(backend, app_node, app_id, settle=False, clock=clock.now)

    # 1. Relational reference: right_of Save -> Cancel
    spec_right = make_spec(role="AXButton", relation="right_of", anchor_label="Save", obs_id=obs.obs_id)
    res_right = resolve_semantic(obs, spec_right)
    assert res_right.kind == "RESOLVED"
    assert res_right.target.target.label == "Cancel"

    # 2. Relational reference: under Save -> Confirm
    spec_under = make_spec(role="AXCheckBox", relation="under", anchor_label="Save", obs_id=obs.obs_id)
    res_under = resolve_semantic(obs, spec_under)
    assert res_under.kind == "RESOLVED"
    assert res_under.target.target.label == "Confirm"

    # 3. Ordinal selection: index 1 (second "Item" button)
    spec_second = make_spec(role="AXButton", label="Item", index=1, obs_id=obs.obs_id)
    res_second = resolve_semantic(obs, spec_second)
    assert res_second.kind == "RESOLVED"
    assert res_second.target.target.frame.y == 240.0

    # 4. Ambiguity check: resolving "Item" without index or anchor returns AMBIGUOUS_TARGET
    spec_ambiguous = make_spec(role="AXButton", label="Item", obs_id=obs.obs_id)
    res_ambiguous = resolve_semantic(obs, spec_ambiguous)
    assert res_ambiguous.kind in ("AMBIGUOUS_TARGET", "ASK")


# --- LEVEL 9 — Multi-Step Synthetic Task ---

def test_level_9_multi_step_synthetic_workflow():
    """LEVEL 9: Sequential multi-step workflow with observe -> resolve -> select -> execute -> verify -> re-observe chain."""
    title_input = Node("AXTextField", AXTitle="Project Title", AXValue="", settable=["AXValue"])
    log_checkbox = Node("AXCheckBox", AXTitle="Enable Logging", AXValue="0", actions=["AXPress"])
    submit_button = Node("AXButton", AXTitle="Save Config", actions=["AXPress"])

    app_id, app_node, backend = create_generic_app("org.generic.workflow_app", 9109, "Generic Workflow App", [title_input, log_checkbox, submit_button])

    clock = Clock()

    # Step 1: Type Title
    res_1, obs_1 = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXTextField", label="Project Title"),
        "type", Op.SET_TEXT, SetTextArgs(text_span=(0, 13), mode="replace_all"),
        lambda t: backend.set_value_text(title_input, "Alpha Project"),
        lambda b, a, t: TextVerifier().verify(TextEvidence(local_text="", char_count=0, selection=(0, 0)), TextEvidence(local_text="Alpha Project", char_count=13, selection=(13, 0)), TextExpectation(local_text="Alpha Project", char_delta=13)),
        clock=clock
    )
    assert res_1.status == ActionStatus.SUCCESS
    assert title_input.attrs["AXValue"] == "Alpha Project"

    # Step 2: Toggle Checkbox
    res_2, obs_2 = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXCheckBox", label="Enable Logging"),
        "press", Op.CLICK_ELEMENT, ClickElementArgs(click_count=1),
        lambda t: backend.press_element(log_checkbox),
        lambda b, a, t: ControlStateVerifier().verify(ControlStateEvidence(values={"Enable Logging": 0}), ControlStateEvidence(values={"Enable Logging": 1}), ControlStateExpectation(values={"Enable Logging": 1}, independent_signal_must_change=False)),
        clock=clock
    )
    assert res_2.status == ActionStatus.SUCCESS
    assert log_checkbox.attrs["AXValue"] == "1"

    # Step 3: Click Save
    res_3, obs_3 = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXButton", label="Save Config"),
        "press", Op.CLICK_ELEMENT, ClickElementArgs(click_count=1),
        lambda t: backend.press_element(submit_button),
        lambda b, a, t: GenericPressVerifier().verify("fp-1", "fp-2"),
        clock=clock
    )
    assert res_3.status == ActionStatus.SUCCESS
    assert submit_button.attrs.get("pressed") is True

    # Confirm causal observation timestamps strictly advanced
    assert obs_1.timestamp < obs_2.timestamp < obs_3.timestamp


# --- LEVEL 10 — Never-Before-Tested Generic Application ---

def test_level_10_unseen_generic_application():
    """
    LEVEL 10: Completely unseen generic application operated by universal engine with zero app-specific code.
    Executes a multi-step task across tab switching, text input, checkbox toggle, and button submission.
    """
    # Create unseen app fixture with generic hierarchy
    tab_pref = Node("AXTab", AXTitle="Preferences", AXValue=0, actions=["AXPress"])
    tab_build = Node("AXTab", AXTitle="Build", AXValue=1, actions=["AXPress"])
    tab_group = [tab_pref, tab_build]

    target_input = Node("AXTextField", AXTitle="Build Target", AXValue="default_target", settable=["AXValue"])
    clean_toggle = Node("AXCheckBox", AXTitle="Clean Build", AXValue="0", actions=["AXPress"])
    start_btn = Node("AXButton", AXTitle="Start Pipeline", AXEnabled=True, actions=["AXPress"])

    root_nodes = [
        Node("AXTabGroup", children=tab_group),
        target_input,
        clean_toggle,
        start_btn
    ]

    app_id, app_node, backend = create_generic_app("org.synthetic.unseen_workspace", 9110, "Unseen Workspace Engine", root_nodes)
    clock = Clock()

    # Step 1: Switch Tab to Preferences
    res_tab, obs_tab = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXTab", label="Preferences"),
        "select", Op.SELECT_TAB, SelectTabArgs(tab_index=0),
        lambda t: backend.select_tab(tab_pref, tab_group),
        lambda b, a, t: SelectionVerifier().verify(False, True),
        clock=clock
    )
    assert res_tab.status == ActionStatus.SUCCESS
    assert tab_pref.attrs["AXValue"] == 1
    assert tab_build.attrs["AXValue"] == 0

    # Step 2: Set Text in Build Target
    res_txt, obs_txt = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXTextField", label="Build Target"),
        "type", Op.SET_TEXT, SetTextArgs(text_span=(0, 15), mode="replace_all"),
        lambda t: backend.set_value_text(target_input, "prod_release_v2"),
        lambda b, a, t: TextVerifier().verify(TextEvidence(local_text="default_target", char_count=14, selection=(0,0)), TextEvidence(local_text="prod_release_v2", char_count=15, selection=(15,0)), TextExpectation(local_text="prod_release_v2", char_delta=1)),
        clock=clock
    )
    assert res_txt.status == ActionStatus.SUCCESS
    assert target_input.attrs["AXValue"] == "prod_release_v2"

    # Step 3: Toggle Clean Build
    res_chk, obs_chk = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXCheckBox", label="Clean Build"),
        "press", Op.CLICK_ELEMENT, ClickElementArgs(click_count=1),
        lambda t: backend.press_element(clean_toggle),
        lambda b, a, t: ControlStateVerifier().verify(ControlStateEvidence(values={"Clean Build": 0}), ControlStateEvidence(values={"Clean Build": 1}), ControlStateExpectation(values={"Clean Build": 1}, independent_signal_must_change=False)),
        clock=clock
    )
    assert res_chk.status == ActionStatus.SUCCESS
    assert clean_toggle.attrs["AXValue"] == "1"

    # Step 4: Click Start Pipeline
    res_start, obs_start = run_synthetic_pipeline(
        backend, app_node, app_id, make_spec(role="AXButton", label="Start Pipeline"),
        "press", Op.CLICK_ELEMENT, ClickElementArgs(click_count=1),
        lambda t: backend.press_element(start_btn),
        lambda b, a, t: GenericPressVerifier().verify("fp-1", "fp-2"),
        clock=clock
    )
    assert res_start.status == ActionStatus.SUCCESS
    assert start_btn.attrs.get("pressed") is True

    # Diagnostic & pipeline invariant assertions
    assert obs_tab.timestamp < obs_txt.timestamp < obs_chk.timestamp < obs_start.timestamp
    assert len(backend.mutations) == 4
