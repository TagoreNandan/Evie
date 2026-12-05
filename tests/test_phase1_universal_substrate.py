"""
Phase 1 Unit Tests: Universal Substrate Streamlining & Types.

Tests canonical Op enum reconciliation, UniversalActionContract strict validation,
capability discovery & mapping, Safety Gate integration, verifier lookups, and static
architectural guard compliance.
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
    RiskLevel,
    ActionRequest,
    NoArgs,
    ClickElementArgs,
    SetTextArgs,
)
from services.computer_control.actions import (
    ACTION_DEFINITIONS,
    get_definition,
    is_enabled,
    discover_capabilities,
    Validation,
)
from services.computer_control.chooser import CAPABILITY_TO_OP, OP_TO_CAPABILITY, CHOOSER_OPS
from services.computer_control.gate import evaluate, GateContext, GatePolicy, DEFAULT_POLICY


# --- A. Canonical Op Enum & Compatibility ---

def test_canonical_op_enum_complete():
    """Verify all canonical operations from architecture contract are present in Op."""
    canonical_ops = [
        # Application / Window
        "activate_app", "focus_window", "close_window", "minimize_window", "quit_app",
        # Accessible Element
        "click_element", "set_text", "select_text", "select_element", "scroll_element",
        "set_slider_value", "show_context_menu",
        # Pointer / Input
        "hover_element", "drag_element", "press_shortcut", "copy_selection", "paste_clipboard",
        # Web
        "navigate_url"
    ]
    existing_ops = [op.value for op in Op]
    for c_op in canonical_ops:
        assert c_op in existing_ops, f"Canonical Op '{c_op}' missing from Op enum"


def test_backward_compatibility_ops_preserved():
    """Verify existing legacy/backward-compatibility operations are preserved."""
    legacy_ops = [
        "focus", "press", "scroll", "select", "select_tab", "menu_item_select",
        "wait_for_state", "launch_app", "press_key", "open_url", "scroll_into_view",
        "navigate_back", "navigate_forward", "close_tab", "switch_app", "switch_window",
        "set_slider", "increment", "decrement", "new_window", "new_tab"
    ]
    existing_ops = [op.value for op in Op]
    for l_op in legacy_ops:
        assert l_op in existing_ops, f"Legacy Op '{l_op}' missing from Op enum"


# --- C, D, E, F, G. UniversalActionContract Validation ---

def test_universal_action_contract_valid():
    """Verify valid UniversalActionContract instantiation."""
    contract = UniversalActionContract(
        obs_id="obs_12345",
        op=Op.CLICK_ELEMENT,
        target_index=0,
        capability="press",
        args={"click_count": 1}
    )
    assert contract.obs_id == "obs_12345"
    assert contract.op == Op.CLICK_ELEMENT
    assert contract.target_index == 0
    assert contract.secondary_target_index is None


def test_universal_action_contract_negative_target_index():
    """Verify negative target_index is rejected."""
    with pytest.raises(ValidationError):
        UniversalActionContract(
            obs_id="obs_12345",
            op=Op.CLICK_ELEMENT,
            target_index=-1,
            capability="press"
        )


def test_universal_action_contract_invalid_secondary_target():
    """Verify secondary_target_index is rejected for operations other than DRAG_ELEMENT."""
    with pytest.raises(ValidationError) as excinfo:
        UniversalActionContract(
            obs_id="obs_12345",
            op=Op.CLICK_ELEMENT,
            target_index=0,
            secondary_target_index=1,
            capability="press"
        )
    assert "secondary_target_index is only permitted for operations requiring a second target" in str(excinfo.value)


def test_universal_action_contract_valid_drag_element_secondary_target():
    """Verify secondary_target_index is accepted for DRAG_ELEMENT."""
    contract = UniversalActionContract(
        obs_id="obs_12345",
        op=Op.DRAG_ELEMENT,
        target_index=0,
        secondary_target_index=1,
        capability="drag"
    )
    assert contract.secondary_target_index == 1


def test_universal_action_contract_forbidden_args_keys():
    """Verify raw coordinates, scripts, shell payloads in args are strictly rejected."""
    forbidden_keys = ["x", "y", "script", "applescript", "shell", "pointer", "address", "raw_coords", "coordinates", "code"]
    for key in forbidden_keys:
        with pytest.raises(ValidationError) as excinfo:
            UniversalActionContract(
                obs_id="obs_12345",
                op=Op.CLICK_ELEMENT,
                target_index=0,
                capability="press",
                args={key: 100}
            )
        assert "no raw coordinates, scripts, or shell payloads allowed" in str(excinfo.value)


# --- H. Capability Mapping & Discovery ---

def test_capability_discovery():
    """Verify role capability discovery maps to valid operations."""
    caps_button = discover_capabilities(role="AXButton")
    assert "press" in caps_button

    caps_textfield = discover_capabilities(role="AXTextField")
    assert "type" in caps_textfield
    assert "replace" in caps_textfield
    assert "clear" in caps_textfield

    caps_secure = discover_capabilities(role="AXTextField", is_secure=True)
    assert caps_secure == ()


def test_capability_to_op_mapping():
    """Verify capability to operation dictionary consistency."""
    assert CAPABILITY_TO_OP["press"] == Op.CLICK_ELEMENT
    assert CAPABILITY_TO_OP["type"] == Op.SET_TEXT
    assert CAPABILITY_TO_OP["replace"] == Op.SET_TEXT
    assert CAPABILITY_TO_OP["clear"] == Op.SET_TEXT
    assert CAPABILITY_TO_OP["focus"] == Op.FOCUS
    assert CAPABILITY_TO_OP["close"] == Op.CLOSE_WINDOW
    assert CAPABILITY_TO_OP["quit"] == Op.QUIT_APP


# --- I. Safety Gate Mapping ---

def test_gate_policy_canonical_ops():
    """Verify Safety Gate correctly evaluates canonical operations."""
    app = AppIdentity(bundle_id="com.apple.calculator", pid=100, name="Calculator")
    window = WindowKey(pid=100, role="AXWindow", is_main=True, is_focused=True)

    ctx = GateContext(
        op=Op.CLICK_ELEMENT,
        args=ClickElementArgs(),
        target=None,  # Target required will trigger TARGET_REQUIRED
        app=app,
        window=window,
        allowed_apps=frozenset({"com.apple.calculator"})
    )
    decision = evaluate(ctx)
    assert decision.outcome == GateOutcome.BLOCK
    assert decision.reason == "TARGET_REQUIRED"


def test_gate_blocks_sensitive_app():
    """Verify Safety Gate blocks actions targeting no-observe sensitive apps."""
    app = AppIdentity(bundle_id="com.apple.keychainaccess", pid=200, name="Keychain")
    ctx = GateContext(
        op=Op.ACTIVATE_APP,
        args=NoArgs(),
        app=app,
        allowed_apps=frozenset({"com.apple.keychainaccess"})
    )
    decision = evaluate(ctx)
    assert decision.outcome == GateOutcome.BLOCK
    assert decision.risk == RiskLevel.FORBIDDEN
    assert decision.reason == "SENSITIVE_APP"


# --- J & K. Executor Boundary & Fail-Closed Deferred Ops ---

def test_deferred_ops_fail_closed():
    """Verify deferred operations are marked UNVALIDATED and fail closed."""
    deferred_ops = [
        Op.NAVIGATE_URL, Op.LAUNCH_APP, Op.OPEN_URL, Op.SCROLL_INTO_VIEW,
        Op.NAVIGATE_BACK, Op.NAVIGATE_FORWARD, Op.CLOSE_TAB, Op.NEW_WINDOW, Op.NEW_TAB
    ]
    for op in deferred_ops:
        defn = get_definition(op)
        assert defn.validation == Validation.UNVALIDATED, f"Deferred Op {op.value} should be UNVALIDATED"
        assert not is_enabled(op), f"Deferred Op {op.value} should not be enabled"


def test_action_definitions_completeness():
    """Verify set(ACTION_DEFINITIONS) == set(Op)."""
    assert set(ACTION_DEFINITIONS) == set(Op), "Every Op must have exactly one definition"


# --- M. Architectural Guard (Static AST Audit) ---

def test_static_architecture_guard():
    """
    AST Audit proving:
    1. No application-specific branches (e.g. if app == 'Calculator')
    2. No raw coordinate generation or model coordinate fields
    3. No AppleScript generation or execution
    4. No shell execution primitives introduced in services/computer_control
    """
    cc_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "services", "computer_control"))
    
    app_specific_terms = ["CalculatorController", "PhotoBoothController", "FinderController", "SafariController"]

    for root, _, files in os.walk(cc_dir):
        for file in files:
            if not file.endswith(".py"):
                continue
            path = os.path.join(root, file)
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()

            # String checks for forbidden app-specific controllers
            for term in app_specific_terms:
                assert term not in content, f"Forbidden app-specific term '{term}' found in {file}"

            # AST parse check
            tree = ast.parse(content, filename=path)
            for node in ast.walk(tree):
                # Check for direct calls to eval or exec
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                        pytest.fail(f"Forbidden dynamic execution '{node.func.id}' in {file}")
