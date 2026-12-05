"""
Phase F focused unit tests for Dynamic Re-observation and observation timestamp chaining.
"""

import pytest
from cc_fixtures import TEXTEDIT, PLAIN_BUTTON, observation, FakeClock
from services.computer_control.models import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ExecutionStatus,
    GateDecision,
    GateOutcome,
    Op,
    PermissionStatus,
    ResolutionMethod,
    ResolvedTarget,
    RiskLevel,
    VerificationStatus,
)
from services.computer_control.session import (
    ComputerControlSession,
    SessionError,
    SessionLimits,
    SessionState,
)
from services.computer_control.orchestrator import (
    Orchestrator,
    Plan,
    ActionIntent,
    TargetSelector,
)


def _setup_session(clock=None):
    clock = clock or FakeClock()
    s = ComputerControlSession(
        session_id="sess_f_test",
        utterance="click Save button",
        allowed_apps=frozenset({TEXTEDIT.bundle_id}),
        clock=clock,
        limits=SessionLimits(max_actions=5),
    )
    perm = PermissionStatus(ax_trusted=True, ax_functional=True)
    assert s.start(perm) == SessionState.OBSERVING
    return s, clock


def test_fresh_observation_accepted():
    """Fresh observation with new obs_id and valid timestamp is accepted."""
    s, clock = _setup_session()
    obs1 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_1"),), obs_id="obs_1", taken_at=clock.now())
    state = s.observe(obs1)
    assert state == SessionState.CHOOSING
    assert s.observation.obs_id == "obs_1"


def test_same_obs_id_reused_after_action_rejected():
    """Same obs_id cannot be reused for a decision after an action has been executed."""
    s, clock = _setup_session()
    obs1 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_1"),), obs_id="obs_1", taken_at=100.0)
    assert s.observe(obs1) == SessionState.CHOOSING

    # Propose decision on obs_1
    raw_dec = {"status": "ACTION", "op": "click_element", "target_index": 0}
    req = s.propose(raw_dec, "obs_1")
    assert req is not None
    assert s.authorize(req) is True

    # Record action result (action executed)
    res = ActionResult.executed(
        session_id=s.session_id,
        step=1,
        op=Op.CLICK_ELEMENT,
        execution=ExecutionStatus.EXECUTED,
        verification=VerificationStatus.VERIFIED,
        fingerprint_changed=True,
        requested_at=100.0,
        executed_end=101.0,
    )
    s.record_result(res)
    assert s.state == SessionState.OBSERVING

    # Attempting to propose again on obs_1 without re-observing MUST fail with SessionError (not in CHOOSING state)
    with pytest.raises(SessionError):
        s.propose(raw_dec, "obs_1")

    # Attempting to re-observe with the same obs_1 MUST be rejected by session.observe
    state_reuse = s.observe(obs1)
    assert state_reuse == SessionState.OBSERVING
    assert s.history[-1].reason == "SAME_OBS_ID_REUSED"


def test_observation_predating_last_action_rejected():
    """An observation whose taken_at timestamp predates the last executed action is rejected."""
    s, clock = _setup_session()
    obs1 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_1"),), obs_id="obs_1", taken_at=100.0)
    s.observe(obs1)

    req = s.propose({"status": "ACTION", "op": "click_element", "target_index": 0}, "obs_1")
    s.authorize(req)

    res = ActionResult.executed(
        session_id=s.session_id,
        step=1,
        op=Op.CLICK_ELEMENT,
        execution=ExecutionStatus.EXECUTED,
        verification=VerificationStatus.VERIFIED,
        fingerprint_changed=True,
        requested_at=100.0,
        executed_end=105.0,
    )
    s.record_result(res)

    # Observation with timestamp 102.0 (predates last action end 105.0)
    obs_predated = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_old"),), obs_id="obs_old", taken_at=102.0)
    state = s.observe(obs_predated)
    assert state == SessionState.OBSERVING
    assert s.history[-1].reason == "OBSERVATION_PREDATES_LAST_ACTION"


def test_failed_action_requires_fresh_observation():
    """Even if an action fails, a fresh observation is still required before another decision."""
    s, clock = _setup_session()
    obs1 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_1"),), obs_id="obs_1", taken_at=100.0)
    s.observe(obs1)

    req = s.propose({"status": "ACTION", "op": "click_element", "target_index": 0}, "obs_1")
    s.authorize(req)

    # Record failed execution result
    res_failed = ActionResult.executed(
        session_id=s.session_id,
        step=1,
        op=Op.CLICK_ELEMENT,
        execution=ExecutionStatus.EXECUTED,
        verification=VerificationStatus.VERIFIED_NO_CHANGE,
        fingerprint_changed=False,
        requested_at=100.0,
        executed_end=101.0,
    )
    assert res_failed.status == ActionStatus.FAILED
    s.record_result(res_failed)

    # Calling propose on obs_1 without a fresh observe must raise SessionError
    with pytest.raises(SessionError):
        s.propose({"status": "ACTION", "op": "click_element", "target_index": 0}, "obs_1")

    # Fresh observation obs2 accepted
    obs2 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_2"),), obs_id="obs_2", taken_at=102.0)
    assert s.observe(obs2) == SessionState.CHOOSING


def test_blocked_action_does_not_advance_observation_chain():
    """A blocked action (NOT_EXECUTED) does not mark Evie as having acted, so observation remains valid."""
    s, clock = _setup_session()
    obs1 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_1"),), obs_id="obs_1", taken_at=100.0)
    s.observe(obs1)

    # Propose decision that gets blocked
    raw_dec = {"status": "BLOCKED", "reason": "SAFETY_BLOCK"}
    req = s.propose(raw_dec, "obs_1")
    assert req is None
    assert s.state == SessionState.BLOCKED
    assert s.last_action_obs_id is None


def test_multistep_execution_observation_chain():
    """Multi-step execution requires distinct fresh observations for each step in sequence."""
    s, clock = _setup_session()

    # Step 1
    obs1 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_step1"),), obs_id="obs_step1", taken_at=100.0)
    assert s.observe(obs1) == SessionState.CHOOSING

    req1 = s.propose({"status": "ACTION", "op": "click_element", "target_index": 0}, "obs_step1")
    s.authorize(req1)
    res1 = ActionResult.executed(
        session_id=s.session_id,
        step=1,
        op=Op.CLICK_ELEMENT,
        execution=ExecutionStatus.EXECUTED,
        verification=VerificationStatus.VERIFIED,
        fingerprint_changed=True,
        requested_at=100.0,
        executed_end=101.0,
    )
    s.record_result(res1)

    # Attempt Step 2 with stale obs_step1 without re-observing -> SessionError
    with pytest.raises(SessionError):
        s.propose({"status": "ACTION", "op": "click_element", "target_index": 0}, "obs_step1")

    # Step 2 with fresh obs_step2 -> succeeds
    obs2 = observation((dict(PLAIN_BUTTON, index=0, obs_id="obs_step2"),), obs_id="obs_step2", taken_at=102.0)
    assert s.observe(obs2) == SessionState.CHOOSING

    req2 = s.propose({"status": "ACTION", "op": "click_element", "target_index": 0}, "obs_step2")
    assert req2 is not None
    assert req2.step == 2
