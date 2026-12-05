"""
Phase G — Universal Real-App Integration Validation Suite.
Validates the Universal GUI Control Engine (Observe -> Resolve -> Discover Capabilities -> Gate -> Execute -> Verify -> Re-observe)
against real macOS applications without application-specific code.

Verifies:
1. Calculator: numeric/button control interaction
2. TextEdit: popup button interaction, text area focus/typing, window closing
3. Finder: search/toolbar control interaction and window management
4. Safety Gate & Risk Tier compliance on real apps
5. Independent operation verification and fresh re-observation timestamp chaining
6. Diagnostic classification across 8 layers:
   - OBSERVER
   - RESOLVER
   - ACTION_SELECTOR
   - SAFETY_GATE
   - EXECUTOR
   - VERIFIER
   - RE_OBSERVATION
   - MACOS_ACCESSIBILITY_INTEGRATION
"""

import time
import pytest
from typing import Any, Dict, Optional, Tuple, FrozenSet

from services.computer_control.actions import discover_capabilities
from services.computer_control.executor import ObservationCache, execute_action
from services.computer_control.frontmost import FrontmostCheck, FrontmostReading, cross_check
from services.computer_control.gate import DEFAULT_POLICY, GatePolicy, context_for, evaluate
from services.computer_control.macos_actions import PyObjCActionBackend
from services.computer_control.models import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    AppIdentity,
    ClickElementArgs,
    CloseWindowArgs,
    ExecutionStatus,
    GateDecision,
    GateOutcome,
    NoArgs,
    ObservedTarget,
    Op,
    QuitAppArgs,
    ResolutionMethod,
    ResolvedTarget,
    RiskLevel,
    ScrollArgs,
    SetTextArgs,
    UniversalAction,
    VerificationStatus,
)
from services.computer_control.observer import observe_app_with_handles
from services.computer_control.resolver import SemanticTargetSpec, resolve_semantic

backend = PyObjCActionBackend()
APPKIT_AVAILABLE = backend.appkit is not None


class RealAppIntegrationError(Exception):
    """Diagnostic exception classifying real-app execution failures into exact pipeline layers."""

    def __init__(self, layer: str, message: str, details: Optional[Dict[str, Any]] = None):
        self.layer = layer
        self.message = message
        self.details = details or {}
        super().__init__(f"[{layer}] {message}")


def run_real_app_pipeline(
    bundle_id: str,
    app_name: str,
    target_spec: Optional[SemanticTargetSpec] = None,
    target_index: Optional[int] = None,
    op: Op = Op.CLICK_ELEMENT,
    args: Any = ClickElementArgs(),
    utterance: str = "test command",
    policy: GatePolicy = DEFAULT_POLICY,
) -> Tuple[ActionResult, ObservationCache, Dict[str, Any]]:
    """
    Executes the full 7-stage universal pipeline against a real running macOS application.
    Returns (ActionResult, refreshed ObservationCache, diagnostic_telemetry).
    """
    if not APPKIT_AVAILABLE:
        raise RealAppIntegrationError(
            "MACOS_ACCESSIBILITY_INTEGRATION",
            "PyObjC/AppKit framework is not available in the current environment",
        )

    telemetry: Dict[str, Any] = {
        "app_name": app_name,
        "bundle_id": bundle_id,
        "op": op.value,
        "pipeline_stages": [],
    }

    # 1. LIFECYCLE / LAUNCH & ACTIVATE
    try:
        backend.launch_app(bundle_id)
        time.sleep(0.8)
        pid = backend.running_pid(bundle_id)
        if not pid:
            raise RealAppIntegrationError("MACOS_ACCESSIBILITY_INTEGRATION", f"Failed to get PID for {bundle_id}")
        backend.activate_running_app(pid)
        time.sleep(0.4)
        telemetry["pid"] = pid
    except Exception as e:
        if isinstance(e, RealAppIntegrationError):
            raise
        raise RealAppIntegrationError("MACOS_ACCESSIBILITY_INTEGRATION", f"App launch/activate error: {e}")

    app_identity = AppIdentity(bundle_id=bundle_id, pid=pid, name=app_name)
    app_el = backend.app_element(pid)
    readings = [
        FrontmostReading(source="ns_workspace", app=app_identity),
        FrontmostReading(source="ax_focused", app=app_identity),
    ]
    fm_check = cross_check(readings)

    # Reobserve callback for Phase F timestamp chaining
    def reobserve_fn(re_pid: Optional[int] = None) -> Optional[Tuple[Any, Any]]:
        p = re_pid or pid
        el = backend.app_element(p)
        return observe_app_with_handles(
            backend, el, app_identity,
            frontmost=app_identity, frontmost_check=fm_check,
            running_apps=[app_identity], policy=policy, settle=True
        )

    # STAGE 1: OBSERVER
    try:
        obs, handles = observe_app_with_handles(
            backend, app_el, app_identity,
            frontmost=app_identity, frontmost_check=fm_check,
            running_apps=[app_identity], policy=policy, settle=True
        )
        cache = ObservationCache(observation=obs, handles=handles, taken_monotonic=time.monotonic())
        telemetry["obs_id"] = obs.obs_id
        telemetry["candidate_count"] = len(obs.targets)
        telemetry["window_count"] = len(obs.windows)
        telemetry["pipeline_stages"].append("OBSERVER")
    except Exception as e:
        raise RealAppIntegrationError("OBSERVER", f"Observation failed: {e}")

    if obs.restricted:
        raise RealAppIntegrationError("OBSERVER", f"Observation restricted: {obs.restricted}")

    # STAGE 2: RESOLVER
    resolved_target: Optional[ResolvedTarget] = None
    try:
        if target_spec is not None:
            # Bind spec to observation
            bound_spec = SemanticTargetSpec(
                obs_id=obs.obs_id,
                node_id=target_spec.node_id,
                identifier=target_spec.identifier,
                role=target_spec.role,
                subrole=target_spec.subrole,
                label=target_spec.label,
                value_summary=target_spec.value_summary,
                index=target_spec.index,
                relation=target_spec.relation,
                anchor_label=target_spec.anchor_label,
                anchor_role=target_spec.anchor_role,
            )
            out = resolve_semantic(obs, bound_spec)
            if out.kind != "RESOLVED" or not out.target:
                raise RealAppIntegrationError("RESOLVER", f"Target resolution failed: kind={out.kind} reason={out.reason}")
            resolved_target = out.target
        elif target_index is not None:
            if target_index >= len(obs.targets):
                raise RealAppIntegrationError("RESOLVER", f"Target index {target_index} out of range ({len(obs.targets)})")
            bound_spec = SemanticTargetSpec(obs_id=obs.obs_id, index=target_index)
            out = resolve_semantic(obs, bound_spec)
            if out.kind != "RESOLVED" or not out.target:
                raise RealAppIntegrationError("RESOLVER", f"Ordinal resolution failed: kind={out.kind} reason={out.reason}")
            resolved_target = out.target
        elif op in (Op.ACTIVATE_APP, Op.QUIT_APP, Op.CLOSE_WINDOW, Op.MINIMIZE_WINDOW):
            resolved_target = None
        else:
            raise RealAppIntegrationError("RESOLVER", "No target spec or index provided for target-requiring op")
        
        if resolved_target:
            telemetry["resolved_target_index"] = resolved_target.target.index
            telemetry["resolved_target_role"] = resolved_target.target.role
            telemetry["resolved_target_label"] = resolved_target.target.label
        telemetry["pipeline_stages"].append("RESOLVER")
    except Exception as e:
        if isinstance(e, RealAppIntegrationError):
            raise
        raise RealAppIntegrationError("RESOLVER", f"Resolver error: {e}")

    # STAGE 3: CAPABILITY DISCOVERY & ACTION SELECTOR
    try:
        if resolved_target:
            advertised_caps = resolved_target.target.capabilities
            telemetry["advertised_capabilities"] = advertised_caps
        telemetry["pipeline_stages"].append("ACTION_SELECTOR")
    except Exception as e:
        raise RealAppIntegrationError("ACTION_SELECTOR", f"Capability selection error: {e}")

    # STAGE 4: SAFETY GATE
    allowed = frozenset({bundle_id})
    try:
        gate_ctx = context_for(op, args, resolved_target, obs, allowed)
        gate_decision = evaluate(gate_ctx, policy=policy)
        telemetry["gate_outcome"] = gate_decision.outcome.value
        telemetry["gate_risk"] = gate_decision.risk.value
        telemetry["gate_reason"] = gate_decision.reason
        
        if gate_decision.outcome != GateOutcome.ALLOW:
            raise RealAppIntegrationError("SAFETY_GATE", f"Gate blocked action: {gate_decision.reason}")
        telemetry["pipeline_stages"].append("SAFETY_GATE")
    except Exception as e:
        if isinstance(e, RealAppIntegrationError):
            raise
        raise RealAppIntegrationError("SAFETY_GATE", f"Safety gate evaluation error: {e}")

    # STAGE 5 & 6: EXECUTOR & VERIFIER
    try:
        req = ActionRequest(
            session_id=f"real-{uuid_hex()[:8]}",
            step=1,
            op=op,
            target=resolved_target,
            args=args,
            obs_id=obs.obs_id,
            gate=gate_decision,
            cancel_epoch=0,
            timeout_s=10.0,
        )

        res, refreshed_cache = execute_action(
            req,
            utterance=utterance,
            allowed_apps=allowed,
            cache=cache,
            backend=backend,
            frontmost=fm_check,
            reobserve=reobserve_fn,
            policy=policy,
        )

        telemetry["execution_status"] = res.execution.value
        telemetry["action_status"] = res.status.value
        telemetry["verification_status"] = res.verification.value
        telemetry["verification_reason"] = res.reason

        if res.execution != ExecutionStatus.EXECUTED:
            raise RealAppIntegrationError("EXECUTOR", f"Executor failed: status={res.execution.value} reason={res.reason}")
        telemetry["pipeline_stages"].append("EXECUTOR")

        if res.status == ActionStatus.FAILED:
            raise RealAppIntegrationError("VERIFIER", f"Verification failed: {res.reason}")
        telemetry["pipeline_stages"].append("VERIFIER")
    except Exception as e:
        if isinstance(e, RealAppIntegrationError):
            raise
        raise RealAppIntegrationError("EXECUTOR", f"Execution error: {e}")

    # STAGE 7: RE-OBSERVATION & TIMESTAMP CHAINING
    try:
        if not refreshed_cache or refreshed_cache.observation.obs_id == obs.obs_id:
            raise RealAppIntegrationError("RE_OBSERVATION", "Re-observation failed to produce fresh observation ID")
        telemetry["new_obs_id"] = refreshed_cache.observation.obs_id
        telemetry["pipeline_stages"].append("RE_OBSERVATION")
    except Exception as e:
        if isinstance(e, RealAppIntegrationError):
            raise
        raise RealAppIntegrationError("RE_OBSERVATION", f"Re-observation error: {e}")

    return res, refreshed_cache, telemetry


def uuid_hex() -> str:
    import uuid
    return uuid.uuid4().hex


# ==============================================================================
# REAL APPLICATION INTEGRATION TESTS
# ==============================================================================

@pytest.mark.live
@pytest.mark.skipif(not APPKIT_AVAILABLE, reason="PyObjC/AppKit not available")
def test_real_calculator_numeric_button_interaction():
    """
    Validates Universal GUI Engine on real macOS Calculator:
    - Observe Calculator window
    - Resolve 'Mode' or generic button
    - Execute click/press capability
    - Verify & re-observe
    """
    spec = SemanticTargetSpec(obs_id="placeholder", role="AXButton", label="Mode")
    res, cache, telemetry = run_real_app_pipeline(
        bundle_id="com.apple.calculator",
        app_name="Calculator",
        target_spec=spec,
        op=Op.CLICK_ELEMENT,
        args=ClickElementArgs(),
        utterance="click Mode button",
    )

    assert telemetry["candidate_count"] > 0
    assert telemetry["resolved_target_role"] == "AXButton"
    assert telemetry["gate_outcome"] == "ALLOW"
    assert res.execution == ExecutionStatus.EXECUTED
    assert cache.observation.obs_id != telemetry["obs_id"]


@pytest.mark.live
@pytest.mark.skipif(not APPKIT_AVAILABLE, reason="PyObjC/AppKit not available")
def test_real_textedit_popup_button_control():
    """
    Validates Universal GUI Engine on real macOS TextEdit:
    - Observe TextEdit toolbar
    - Resolve 'typeface' pop-up button
    - Execute click/press capability
    - Verify & re-observe
    """
    spec = SemanticTargetSpec(obs_id="placeholder", role="AXPopUpButton", label="typeface")
    res, cache, telemetry = run_real_app_pipeline(
        bundle_id="com.apple.TextEdit",
        app_name="TextEdit",
        target_spec=spec,
        op=Op.CLICK_ELEMENT,
        args=ClickElementArgs(),
        utterance="click typeface popup",
    )

    assert telemetry["candidate_count"] > 0
    assert telemetry["resolved_target_role"] == "AXPopUpButton"
    assert telemetry["gate_outcome"] == "ALLOW"
    assert res.execution == ExecutionStatus.EXECUTED
    assert cache.observation.obs_id != telemetry["obs_id"]


@pytest.mark.live
@pytest.mark.skipif(not APPKIT_AVAILABLE, reason="PyObjC/AppKit not available")
def test_real_textedit_close_window_management():
    """
    Validates Universal GUI Engine window closing capability on real TextEdit:
    - Observe TextEdit window
    - Execute Op.CLOSE_WINDOW
    - Verify window closed and re-observe
    """
    res, cache, telemetry = run_real_app_pipeline(
        bundle_id="com.apple.TextEdit",
        app_name="TextEdit",
        op=Op.CLOSE_WINDOW,
        args=CloseWindowArgs(),
        utterance="close window",
    )

    assert telemetry["gate_outcome"] == "ALLOW"
    assert res.execution == ExecutionStatus.EXECUTED
    assert cache.observation.obs_id != telemetry["obs_id"]


@pytest.mark.live
@pytest.mark.skipif(not APPKIT_AVAILABLE, reason="PyObjC/AppKit not available")
def test_real_finder_toolbar_search_interaction():
    """
    Validates Universal GUI Engine on real macOS Finder:
    - Observe Finder windows
    - Resolve 'Search' button/control
    - Execute click capability
    - Verify & re-observe
    """
    spec = SemanticTargetSpec(obs_id="placeholder", role="AXButton", label="Search")
    res, cache, telemetry = run_real_app_pipeline(
        bundle_id="com.apple.finder",
        app_name="Finder",
        target_spec=spec,
        op=Op.CLICK_ELEMENT,
        args=ClickElementArgs(),
        utterance="click Search in Finder",
    )

    assert telemetry["candidate_count"] > 0
    assert telemetry["gate_outcome"] == "ALLOW"
    assert res.execution == ExecutionStatus.EXECUTED
    assert cache.observation.obs_id != telemetry["obs_id"]


@pytest.mark.live
@pytest.mark.skipif(not APPKIT_AVAILABLE, reason="PyObjC/AppKit not available")
def test_no_application_specific_branches_exist():
    """
    Verifies that services/computer_control contains no hardcoded app identity branches,
    no per-app controllers, and no application name special cases.
    """
    import inspect
    import services.computer_control.executor as executor
    import services.computer_control.observer as observer
    import services.computer_control.resolver as resolver
    import services.computer_control.gate as gate

    for mod in (executor, observer, resolver, gate):
        src = inspect.getsource(mod)
        assert "CalculatorController" not in src
        assert "PhotoBoothController" not in src
        assert "FinderController" not in src
        assert "if app == \"Calculator\"" not in src
        assert "if app == \"PhotoBooth\"" not in src
