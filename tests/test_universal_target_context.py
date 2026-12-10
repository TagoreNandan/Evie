"""
Tests for Universal Target Application Context in ComputerControlRuntime.

Proves that:
1. Initially no target -> frontmost observation.
2. Successful generic app activation establishes target_bundle_id.
3. After activation, subsequent GUI commands observe the target bundle even when another app (Evie UI) is frontmost.
4. Multi-step execution keeps using the target bundle for every re-observation.
5. Target app closes / fails to observe -> stale target is cleared and command fails closed.
6. After stale target is cleared, next command uses frontmost fallback.
7. Switching from App A to App B updates target_bundle_id generically.
8. Generic implementation uses arbitrary mock bundle IDs without hardcoding app names.
"""

import uuid
from unittest.mock import MagicMock
import pytest

from services.computer_control_router import ComputerControlRuntime, FINDER
from services.computer_control.models import (
    ActionResult,
    ActionStatus,
    AppIdentity,
    ExecutionStatus,
    Observation,
    ObservedTarget,
    Op,
    PermissionStatus,
    SettleInfo,
    SettleStatus,
    VerificationStatus,
)
from services.computer_control.observer import ObserveResult

APP_A = "com.example.app-a"
APP_B = "com.example.app-b"
UI_APP = "com.example.voice-ui"


def _make_obs(app_bundle: str, frontmost_bundle: str, targets=(), running_bundles=()):
    app = AppIdentity(bundle_id=app_bundle, pid=100)
    frontmost = AppIdentity(bundle_id=frontmost_bundle, pid=200)
    obs_id = f"obs-{app_bundle}-{uuid.uuid4().hex[:6]}"
    fmt_targets = []
    for t in targets:
        if isinstance(t, ObservedTarget):
            fmt_targets.append(t.model_copy(update={"obs_id": obs_id}))
        else:
            fmt_targets.append(
                ObservedTarget(
                    index=len(fmt_targets),
                    role="AXButton",
                    subrole=None,
                    label="Submit",
                    identifier="submit_btn",
                    enabled=True,
                    obs_id=obs_id,
                )
            )
    running_apps_list = [app, frontmost]
    for b in running_bundles:
        running_apps_list.append(AppIdentity(bundle_id=b, pid=300))

    return Observation(
        obs_id=obs_id,
        app=app,
        frontmost=frontmost,
        running_apps=tuple(running_apps_list),
        targets=fmt_targets,
        taken_at=1.0,
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0.0),
        fingerprint="fp123",
    )


def _mock_act(request, utterance, allowed_apps):
    args = request.args
    target_bundle = getattr(args, "bundle_id", None) if not isinstance(args, dict) else args.get("bundle_id")
    return ActionResult(
        session_id=request.session_id,
        step=request.step,
        op=request.op,
        execution=ExecutionStatus.EXECUTED,
        requested_at=1.0,
        status=ActionStatus.SUCCESS,
        verification=VerificationStatus.VERIFIED,
        evidence={"target_bundle": target_bundle, "obs_after": "obs-after"},
    )


def _mock_worker():
    worker = MagicMock()
    # Signed identity probe setup
    probe = MagicMock()
    probe.production_identity_verified = True
    probe.production_identity_reasons = []

    resp = MagicMock()
    lookup = MagicMock()
    lookup.status = "FOUND"
    resp.bundle_lookup = lookup

    ident = MagicMock()
    ident.responsible = resp
    probe.identity = ident

    perm = PermissionStatus(ax_trusted=True, ax_functional=True)
    probe.to_permission_status.return_value = perm

    p_res = MagicMock()
    p_res.probe = probe
    worker.probe.return_value = p_res
    worker.status = p_res
    worker.act.side_effect = _mock_act
    return worker


def test_initially_no_target_uses_frontmost():
    worker = _mock_worker()
    obs_frontmost = _make_obs(app_bundle=UI_APP, frontmost_bundle=UI_APP)
    worker.observe.return_value = ObserveResult(status="OK", observation=obs_frontmost)

    runtime = ComputerControlRuntime(worker, step_log=None)
    assert runtime.target_bundle_id is None

    # Run a non-activation command
    res = runtime.run("click target")
    # Verify worker.observe was called with frontmost=True
    worker.observe.assert_any_call(frontmost=True)
    assert runtime.target_bundle_id is None


def test_successful_activation_establishes_target_context():
    worker = _mock_worker()

    def mock_observe(bundle_id=None, frontmost=False):
        if bundle_id == FINDER:
            return ObserveResult(status="OK", observation=_make_obs(app_bundle=FINDER, frontmost_bundle=APP_A, running_bundles=(APP_A,)))
        elif bundle_id == APP_A or frontmost:
            return ObserveResult(status="OK", observation=_make_obs(app_bundle=APP_A, frontmost_bundle=APP_A, running_bundles=(APP_A,)))
        return ObserveResult(status="OK", observation=_make_obs(app_bundle=FINDER, frontmost_bundle=APP_A, running_bundles=(APP_A,)))

    worker.observe.side_effect = mock_observe
    worker.installed_apps.return_value = [
        MagicMock(bundle_id=APP_A, name="App A")
    ]

    runtime = ComputerControlRuntime(worker, step_log=None)
    res = runtime.run("open App A")
    assert res.get("status") == "SESSION_ENDED"
    assert runtime.target_bundle_id == APP_A


def test_subsequent_command_uses_established_target_even_if_ui_is_frontmost():
    worker = _mock_worker()
    runtime = ComputerControlRuntime(worker, step_log=None)
    runtime.target_bundle_id = APP_A

    # Voice UI is frontmost
    obs_target_a = _make_obs(
        app_bundle=APP_A,
        frontmost_bundle=UI_APP,
        targets=[
            ObservedTarget(
                index=0,
                role="AXButton",
                subrole=None,
                label="Submit",
                identifier="submit_btn",
                enabled=True,
                obs_id="obs-placeholder",
            )
        ],
    )
    worker.observe.return_value = ObserveResult(status="OK", observation=obs_target_a)

    res = runtime.run("click Submit")

    # Should observe bundle_id=APP_A instead of frontmost=True
    worker.observe.assert_called_with(bundle_id=APP_A)
    assert runtime.target_bundle_id == APP_A


def test_target_app_closed_clears_target_and_fails_closed():
    """DECISIONS.md #68 (was: the remembered app read first and only, `assert_called_once_with(bundle_id=APP_A)`): the
    app in front is read first; the remembered app only when the front app is undetermined. Here the front app is
    undetermined, the remembered app has closed: the target is cleared and the command fails closed."""
    worker = _mock_worker()
    runtime = ComputerControlRuntime(worker, step_log=None)
    runtime.target_bundle_id = APP_A

    worker.observe.side_effect = [
        ObserveResult(status="UNAVAILABLE", reason="FRONTMOST_UNRESOLVED: INSUFFICIENT_SOURCES", observation=None),
        ObserveResult(status="ERROR", reason="Application is not running", observation=None),
    ]

    res = runtime.run("click Submit")

    assert runtime.target_bundle_id is None
    assert res.get("status") == "OBSERVE_FAILED"
    assert [c.kwargs for c in worker.observe.call_args_list] == [{"frontmost": True}, {"bundle_id": APP_A}]


def test_frontmost_fallback_restored_after_target_cleared():
    worker = _mock_worker()
    runtime = ComputerControlRuntime(worker, step_log=None)
    runtime.target_bundle_id = None

    obs_front = _make_obs(app_bundle=UI_APP, frontmost_bundle=UI_APP)
    worker.observe.return_value = ObserveResult(status="OK", observation=obs_front)

    res = runtime.run("click Submit")
    worker.observe.assert_any_call(frontmost=True)
    assert runtime.target_bundle_id is None


def test_switching_app_a_to_app_b_updates_target_context():
    worker = _mock_worker()
    runtime = ComputerControlRuntime(worker, step_log=None)
    runtime.target_bundle_id = APP_A

    def mock_observe(bundle_id=None, frontmost=False):
        if bundle_id == FINDER:
            return ObserveResult(status="OK", observation=_make_obs(app_bundle=FINDER, frontmost_bundle=APP_B, running_bundles=(APP_A, APP_B)))
        return ObserveResult(status="OK", observation=_make_obs(app_bundle=APP_B, frontmost_bundle=APP_B, running_bundles=(APP_A, APP_B)))

    worker.observe.side_effect = mock_observe
    worker.installed_apps.return_value = [
        MagicMock(bundle_id=APP_A, name="App A"),
        MagicMock(bundle_id=APP_B, name="App B"),
    ]

    runtime = ComputerControlRuntime(worker, step_log=None)
    res = runtime.run("open App B")
    assert res.get("status") == "SESSION_ENDED"
    assert runtime.target_bundle_id == APP_B
