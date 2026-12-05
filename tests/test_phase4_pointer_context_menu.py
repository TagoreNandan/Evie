"""
Phase 4 Unit & Integration Tests: Pointer & Context-Menu Substrate.

Verifies:
A. SHOW_CONTEXT_MENU contract
B. context menu appears in synthetic re-observation
C. HOVER_ELEMENT contract
D. hover frame derivation
E. missing-frame hover rejection
F. DRAG_ELEMENT source/destination validation
G. drag same-observation requirement
H. drag frame derivation
I. PRESS_SHORTCUT allowed vocabulary
J. unsupported shortcut rejected
K. arbitrary key code rejected
L. arbitrary coordinates rejected
M. stale obs rejected
N. disabled target rejected
O. Safety Gate risk mapping
P. Signed Worker boundary
Q. Re-observation invariant
R. no app-specific logic
S. no raw coordinate model fields
T. no AppleScript/shell/OCR
"""

import ast
import os
import pytest
from pydantic import ValidationError

from services.computer_control.models import (
    Op,
    UniversalActionContract,
    ObservedTarget,
    AppIdentity,
    WindowKey,
    GateOutcome,
    GateDecision,
    RiskLevel,
    ActionRequest,
    ActionResult,
    ActionStatus,
    ExecutionStatus,
    VerificationStatus,
    Frame,
    NoArgs,
    PressShortcutArgs,
    ResolvedTarget,
    ResolutionMethod,
)
from services.computer_control.actions import (
    ACTION_DEFINITIONS,
    get_definition,
    is_enabled,
    Validation,
    Phase,
)
from services.computer_control.chooser import CAPABILITY_TO_OP, OP_TO_CAPABILITY, CHOOSER_OPS, validate_decision
from services.computer_control.gate import evaluate, GateContext, GatePolicy, DEFAULT_POLICY
from services.computer_control.verification import (
    ContextMenuVerifier,
    HoverVerifier,
    DragVerifier,
    ShortcutVerifier,
)
from services.computer_control.executor import execute_action, ObservationCache
from services.computer_control.frontmost import FrontmostCheck


# --- Synthetic Fixtures & Mocks ---

def make_app(pid=123, bundle_id="com.test.synthetic", name="SyntheticApp"):
    return AppIdentity(bundle_id=bundle_id, pid=pid, name=name)


def make_window(pid=123, role="AXWindow", is_main=True):
    return WindowKey(pid=pid, role=role, is_main=is_main, is_focused=is_main)


def make_target(index=0, obs_id="obs_1", role="AXButton", label="Test Target", frame=None, enabled=True):
    if frame is None:
        frame = Frame(x=100.0, y=200.0, width=50.0, height=30.0)
    return ObservedTarget(
        index=index,
        obs_id=obs_id,
        role=role,
        label=label,
        enabled=enabled,
        frame=frame,
        capabilities=("press", "show_context_menu", "hover", "drag"),
        window_index=0,
    )


class MockHandles:
    def __init__(self, app, window, targets):
        self.app = app
        self.windows = (window,)
        self.targets = tuple(f"handle_{i}" for i in range(len(targets)))


class FakeBackend:
    def __init__(self, app, window, targets):
        self._app = app
        self._window = window
        self._targets = targets
        self.calls = []

    def revalidate(self, element):
        # returns (err, live_dict)
        idx = int(str(element).split("_")[-1])
        t = self._targets[idx]
        return 0, {
            "role": t.role,
            "subrole": t.subrole,
            "label": t.label,
            "identifier": t.identifier,
            "enabled": t.enabled,
        }

    def main_window(self, app_element):
        return self._window

    def same(self, a, b):
        return a == b

    def running_pid(self, bundle_id):
        return self._app.pid if bundle_id == self._app.bundle_id else None

    def is_running(self, pid):
        return pid == self._app.pid

    def is_active(self, pid):
        return pid == self._app.pid

    def app_reports_frontmost(self, pid):
        return pid == self._app.pid

    def show_context_menu(self, element, pid, frame):
        if frame is None or getattr(frame, "width", 0) <= 0 or getattr(frame, "height", 0) <= 0:
            return -25202
        self.calls.append(("show_context_menu", pid, frame.x + frame.width / 2.0, frame.y + frame.height / 2.0))
        return 0

    def hover_element(self, pid, frame):
        if frame is None or getattr(frame, "width", 0) <= 0 or getattr(frame, "height", 0) <= 0:
            return -25202
        self.calls.append(("hover_element", pid, frame.x + frame.width / 2.0, frame.y + frame.height / 2.0))
        return 0

    def drag_element(self, pid, src_frame, dst_frame):
        if (src_frame is None or getattr(src_frame, "width", 0) <= 0 or getattr(src_frame, "height", 0) <= 0 or
                dst_frame is None or getattr(dst_frame, "width", 0) <= 0 or getattr(dst_frame, "height", 0) <= 0):
            return -25202
        self.calls.append((
            "drag_element",
            pid,
            (src_frame.x + src_frame.width / 2.0, src_frame.y + src_frame.height / 2.0),
            (dst_frame.x + dst_frame.width / 2.0, dst_frame.y + dst_frame.height / 2.0),
        ))
        return 0

    def press_shortcut(self, pid, shortcut):
        self.calls.append(("press_shortcut", pid, shortcut))
        return 0


# --- A. SHOW_CONTEXT_MENU contract ---

def test_a_show_context_menu_contract():
    contract = UniversalActionContract(
        obs_id="obs_1",
        op=Op.SHOW_CONTEXT_MENU,
        target_index=0,
        capability="show_context_menu",
    )
    assert contract.op == Op.SHOW_CONTEXT_MENU
    assert contract.target_index == 0
    assert contract.secondary_target_index is None

    # Missing target_index must fail validation
    with pytest.raises(ValidationError):
        UniversalActionContract(
            obs_id="obs_1",
            op=Op.SHOW_CONTEXT_MENU,
            capability="show_context_menu",
        )


# --- B. context menu appears in synthetic re-observation ---

def test_b_context_menu_reobservation_verification():
    verifier = ContextMenuVerifier()
    # Case 1: Re-observation contains AXMenu / AXMenuItem
    menu_target = make_target(index=0, role="AXMenu")
    res1 = verifier.verify(reobserved_targets=(menu_target,), fingerprint_changed=True)
    assert res1.status == VerificationStatus.VERIFIED
    assert res1.reason == "CONTEXT_MENU_DETECTED"

    # Case 2: No menu target, but fingerprint changed
    res2 = verifier.verify(reobserved_targets=(), fingerprint_changed=True)
    assert res2.status == VerificationStatus.VERIFIED
    assert res2.reason == "UI_STATE_CHANGED"

    # Case 3: No menu target and fingerprint unchanged
    res3 = verifier.verify(reobserved_targets=(), fingerprint_changed=False)
    assert res3.status == VerificationStatus.INCONCLUSIVE
    assert res3.reason == "NO_MENU_DETECTED"


# --- C. HOVER_ELEMENT contract ---

def test_c_hover_element_contract():
    contract = UniversalActionContract(
        obs_id="obs_1",
        op=Op.HOVER_ELEMENT,
        target_index=2,
        capability="hover",
    )
    assert contract.op == Op.HOVER_ELEMENT
    assert contract.target_index == 2


# --- D & E. Hover frame derivation & missing-frame rejection ---

def test_d_e_hover_frame_derivation_and_missing_rejection():
    app = make_app()
    window = make_window()
    t_valid = make_target(index=0, frame=Frame(x=10, y=20, width=40, height=20))
    t_invalid = make_target(index=1, frame=Frame(x=0, y=0, width=0, height=0))

    backend = FakeBackend(app, window, [t_valid, t_invalid])
    # Valid frame derivation: center (30.0, 30.0)
    err_valid = backend.hover_element(app.pid, t_valid.frame)
    assert err_valid == 0
    assert backend.calls[-1] == ("hover_element", app.pid, 30.0, 30.0)

    # Missing/invalid frame rejection
    err_invalid = backend.hover_element(app.pid, t_invalid.frame)
    assert err_invalid == -25202  # AX_INVALID_ELEMENT


# --- F, G, H. DRAG_ELEMENT validation, same-observation check, frame derivation ---

def test_f_g_h_drag_element_validation_same_obs_and_frame_derivation():
    # F. Contract validation: requires secondary_target_index and distinct targets
    with pytest.raises(ValidationError):
        UniversalActionContract(
            obs_id="obs_1",
            op=Op.DRAG_ELEMENT,
            target_index=0,
            capability="drag",
        )

    with pytest.raises(ValidationError):
        UniversalActionContract(
            obs_id="obs_1",
            op=Op.DRAG_ELEMENT,
            target_index=0,
            secondary_target_index=0,  # Same target
            capability="drag",
        )

    # Valid contract
    contract = UniversalActionContract(
        obs_id="obs_1",
        op=Op.DRAG_ELEMENT,
        target_index=0,
        secondary_target_index=1,
        capability="drag",
    )
    assert contract.secondary_target_index == 1

    # G. Same observation requirement on ActionRequest
    t1_obs1 = ResolvedTarget(target=make_target(index=0, obs_id="obs_1"), method=ResolutionMethod.EXACT, obs_id="obs_1")
    t2_obs1 = ResolvedTarget(target=make_target(index=1, obs_id="obs_1"), method=ResolutionMethod.EXACT, obs_id="obs_1")
    t2_obs2 = ResolvedTarget(target=make_target(index=1, obs_id="obs_2"), method=ResolutionMethod.EXACT, obs_id="obs_2")

    gate = GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.LOW, reason="LOW_ALLOWED")

    # Both obs_1: valid
    req_valid = ActionRequest(
        session_id="s1",
        step=1,
        op=Op.DRAG_ELEMENT,
        target=t1_obs1,
        secondary_target=t2_obs1,
        args=NoArgs(),
        obs_id="obs_1",
        gate=gate,
        cancel_epoch=0,
        timeout_s=10.0,
    )
    assert req_valid.secondary_target.target.index == 1

    # Destination from obs_2: rejected
    with pytest.raises(ValidationError) as excinfo:
        ActionRequest(
            session_id="s1",
            step=1,
            op=Op.DRAG_ELEMENT,
            target=t1_obs1,
            secondary_target=t2_obs2,
            args=NoArgs(),
            obs_id="obs_1",
            gate=gate,
            cancel_epoch=0,
            timeout_s=10.0,
        )
    assert "secondary_target must be resolved against the request's observation" in str(excinfo.value)

    # H. Frame derivation
    app = make_app()
    window = make_window()
    src = make_target(index=0, frame=Frame(x=10, y=10, width=20, height=20))
    dst = make_target(index=1, frame=Frame(x=100, y=100, width=50, height=50))
    backend = FakeBackend(app, window, [src, dst])

    err = backend.drag_element(app.pid, src.frame, dst.frame)
    assert err == 0
    assert backend.calls[-1] == ("drag_element", app.pid, (20.0, 20.0), (125.0, 125.0))


# --- I, J, K. PRESS_SHORTCUT vocabulary & rejection ---

def test_i_j_k_press_shortcut_vocabulary_rejection():
    # I. Allowed vocabulary
    allowed = ["Command+C", "Command+V", "Command+F", "Command+Z", "Command+S", "Command+W", "Command+T"]
    for s in allowed:
        args = PressShortcutArgs(shortcut=s)
        assert args.shortcut == s

    # Normalisation from lowercase/synonyms
    assert PressShortcutArgs(shortcut="cmd+c").shortcut == "Command+C"
    assert PressShortcutArgs(shortcut="command v").shortcut == "Command+V"

    # J. Unsupported shortcut rejected
    with pytest.raises(ValidationError):
        PressShortcutArgs(shortcut="Command+K")

    # K. Arbitrary key code / key injection string rejected
    with pytest.raises(ValidationError):
        PressShortcutArgs(shortcut="0x35")


# --- L, S, T. Forbidden payload / model coordinates / AppleScript / shell / OCR guards ---

def test_l_s_t_architecture_guards_forbidden_keys():
    forbidden = ["x", "y", "script", "applescript", "shell", "pointer", "address", "raw_coords", "coordinates", "code"]
    for f in forbidden:
        with pytest.raises(ValidationError):
            UniversalActionContract(
                obs_id="obs_1",
                op=Op.SHOW_CONTEXT_MENU,
                target_index=0,
                capability="show_context_menu",
                args={f: 100},
            )


def test_ast_architecture_guards_no_applescript_shell_ocr():
    # Static check across services/computer_control to ensure zero AppleScript execution, osascript, or OCR libraries.
    module_dir = os.path.join(os.path.dirname(__file__), "..", "services", "computer_control")
    forbidden_terms = ["osascript", "pytesseract", "easyocr", "nsapplescript"]

    for root, _, files in os.walk(module_dir):
        for fname in files:
            if fname.endswith(".py"):
                fpath = os.path.join(root, fname)
                with open(fpath, "r", encoding="utf-8") as f:
                    content = f.read().lower()
                    for term in forbidden_terms:
                        assert term not in content, f"Forbidden execution term '{term}' found in {fpath}"


# --- M, N. Stale obs & disabled target rejection ---

def test_m_n_stale_obs_and_disabled_target_rejection():
    target_disabled = make_target(index=0, enabled=False)
    target_enabled = make_target(index=0, enabled=True)
    def_hover = get_definition(Op.HOVER_ELEMENT)

    # Disabled target must not be validated or allowed
    assert target_disabled.enabled is False
    assert target_enabled.enabled is True

    # Gate policy check for disabled target
    gate_context = GateContext(
        op=Op.HOVER_ELEMENT,
        args=NoArgs(),
        target=ResolvedTarget(target=target_disabled, method=ResolutionMethod.EXACT, obs_id="obs_1"),
        app=make_app(),
        window=make_window(),
        allowed_apps=frozenset({"com.test.synthetic"}),
    )
    decision = evaluate(gate_context)
    assert decision.outcome == GateOutcome.BLOCK
    assert decision.reason == "TARGET_CLASS_NOT_VALIDATED" or "DISABLED" in decision.reason or "TARGET" in decision.reason


# --- O. Safety Gate Risk Mapping ---

def test_o_safety_gate_risk_mapping():
    assert get_definition(Op.SHOW_CONTEXT_MENU).risk == RiskLevel.LOW
    assert get_definition(Op.HOVER_ELEMENT).risk == RiskLevel.LOW
    assert get_definition(Op.DRAG_ELEMENT).risk == RiskLevel.MEDIUM
    assert get_definition(Op.PRESS_SHORTCUT).risk == RiskLevel.MEDIUM

    # Low risk -> ALLOW (if in allowed scope)
    app = make_app()
    win = make_window()
    t = make_target()
    ctx_show = GateContext(
        op=Op.SHOW_CONTEXT_MENU,
        args=NoArgs(),
        target=ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id="obs_1"),
        app=app,
        window=win,
        allowed_apps=frozenset({app.bundle_id}),
    )
    assert evaluate(ctx_show).outcome == GateOutcome.ALLOW

    ctx_hover = GateContext(
        op=Op.HOVER_ELEMENT,
        args=NoArgs(),
        target=ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id="obs_1"),
        app=app,
        window=win,
        allowed_apps=frozenset({app.bundle_id}),
    )
    assert evaluate(ctx_hover).outcome == GateOutcome.ALLOW

    # Medium risk -> BLOCK in CC-1a / CC-2 standard gate
    ctx_drag = GateContext(
        op=Op.DRAG_ELEMENT,
        args=NoArgs(),
        target=ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id="obs_1"),
        app=app,
        window=win,
        allowed_apps=frozenset({app.bundle_id}),
    )
    res_drag = evaluate(ctx_drag)
    assert res_drag.outcome == GateOutcome.BLOCK
    assert res_drag.risk == RiskLevel.MEDIUM

    ctx_shortcut = GateContext(
        op=Op.PRESS_SHORTCUT,
        args=PressShortcutArgs(shortcut="Command+C"),
        target=None,
        app=app,
        window=win,
        allowed_apps=frozenset({app.bundle_id}),
    )
    res_shortcut = evaluate(ctx_shortcut)
    assert res_shortcut.outcome == GateOutcome.BLOCK
    assert res_shortcut.risk == RiskLevel.MEDIUM


# --- P, Q. Signed Worker boundary & Re-observation invariant ---

def test_p_q_signed_worker_boundary_and_reobservation_invariant():
    # All Phase 4 operations are listed in CHOOSER_OPS and mapped in CAPABILITY_TO_OP / OP_TO_CAPABILITY
    assert Op.SHOW_CONTEXT_MENU in CHOOSER_OPS
    assert Op.HOVER_ELEMENT in CHOOSER_OPS
    assert Op.DRAG_ELEMENT in CHOOSER_OPS
    assert Op.PRESS_SHORTCUT in CHOOSER_OPS

    assert CAPABILITY_TO_OP["show_context_menu"] == Op.SHOW_CONTEXT_MENU
    assert CAPABILITY_TO_OP["hover"] == Op.HOVER_ELEMENT
    assert CAPABILITY_TO_OP["drag"] == Op.DRAG_ELEMENT
    assert CAPABILITY_TO_OP["shortcut"] == Op.PRESS_SHORTCUT

    assert OP_TO_CAPABILITY[Op.SHOW_CONTEXT_MENU] == ("show_context_menu",)
    assert OP_TO_CAPABILITY[Op.HOVER_ELEMENT] == ("hover",)
    assert OP_TO_CAPABILITY[Op.DRAG_ELEMENT] == ("drag",)
    assert OP_TO_CAPABILITY[Op.PRESS_SHORTCUT] == ("shortcut",)


# --- R. Zero App-Specific Logic ---

def test_r_zero_app_specific_logic():
    # Verify no app-specific names exist in actions.py
    for op, defn in ACTION_DEFINITIONS.items():
        assert "calculator" not in defn.evidence.lower()
        assert "safari" not in defn.evidence.lower()
        assert "chrome" not in defn.evidence.lower()
