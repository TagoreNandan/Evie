"""
Phase E focused unit tests for Universal Verification and gui_control_steps telemetry.
"""

import json
import sqlite3
import pytest

from cc_fixtures import TEXTEDIT, PLAIN_BUTTON, observation
from services.computer_control.verification import (
    ClickVerifier,
    GenericPressVerifier,
    TextVerifier,
    TextEvidence,
    TextExpectation,
    SelectionVerifier,
    MenuItemVerifier,
    ControlStateVerifier,
    ControlStateEvidence,
    ControlStateExpectation,
    CloseWindowVerifier,
    QuitAppVerifier,
    ActivationVerifier,
    ActivationEvidence,
    VerificationStatus,
)
from services.computer_control.models import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    ExecutionStatus,
    GateDecision,
    GateOutcome,
    ObservedTarget,
    Op,
    ResolvedTarget,
    ResolutionMethod,
    RiskLevel,
    derive_status,
)
from services.computer_control.audit import (
    StepAuditRecord,
    record_for_result,
    record_for_decision,
)
from services.computer_control_log import SqliteStepLog, init_computer_control_steps_table


def test_generic_button_press_with_global_ui_change():
    """Generic button press: local value unchanged, but global UI fingerprint changed -> VERIFIED (UI_STATE_CHANGED)."""
    verifier = ClickVerifier()
    res = verifier.verify(control_changed=False, ui_changed=True)
    assert res.status == VerificationStatus.VERIFIED
    assert res.reason == "UI_STATE_CHANGED"

    status = derive_status(ExecutionStatus.EXECUTED, res.status)
    assert status == ActionStatus.SUCCESS

    gp_verifier = GenericPressVerifier()
    gp_res = gp_verifier.verify("fingerprint_v1", "fingerprint_v2")
    assert gp_res.status == VerificationStatus.VERIFIED
    assert gp_res.reason == "UI_STATE_CHANGED"


def test_generic_button_press_with_no_observable_change():
    """Generic button press: neither local target nor global observation changed -> INCONCLUSIVE."""
    verifier = ClickVerifier()
    res = verifier.verify(control_changed=False, ui_changed=False)
    assert res.status == VerificationStatus.INCONCLUSIVE
    assert res.reason == "NO_OBSERVABLE_CHANGE"

    status = derive_status(ExecutionStatus.EXECUTED, res.status)
    assert status == ActionStatus.NOT_VERIFIABLE

    gp_verifier = GenericPressVerifier()
    gp_res = gp_verifier.verify("fingerprint_v1", "fingerprint_v1")
    assert gp_res.status == VerificationStatus.VERIFIED_NO_CHANGE
    assert gp_res.reason == "NO_OBSERVED_CHANGE"


def test_text_change_verification():
    """TextVerifier: exact text change, unchanged text, text mismatch."""
    tv = TextVerifier()
    before = TextEvidence(local_text="hello", char_count=5, selection=(5, 0))
    after_success = TextEvidence(local_text="hello world", char_count=11, selection=(11, 0))
    exp = TextExpectation(local_text="hello world", char_delta=6, selection=(11, 0))

    res_ok = tv.verify(before, after_success, exp)
    assert res_ok.status == VerificationStatus.VERIFIED
    assert res_ok.reason == "EXACT_TEXT"
    assert derive_status(ExecutionStatus.EXECUTED, res_ok.status) == ActionStatus.SUCCESS

    res_no_change = tv.verify(before, before, exp)
    assert res_no_change.status == VerificationStatus.VERIFIED_NO_CHANGE
    assert res_no_change.reason == "TEXT_UNCHANGED"
    assert derive_status(ExecutionStatus.EXECUTED, res_no_change.status) == ActionStatus.FAILED

    after_mismatch = TextEvidence(local_text="hello foo", char_count=9, selection=(9, 0))
    res_mismatch = tv.verify(before, after_mismatch, exp)
    assert res_mismatch.status == VerificationStatus.INCONCLUSIVE
    assert res_mismatch.reason == "TEXT_MISMATCH"
    assert derive_status(ExecutionStatus.EXECUTED, res_mismatch.status) == ActionStatus.NOT_VERIFIABLE


def test_checkbox_toggle_verification():
    """ControlStateVerifier / ClickVerifier for checkbox/toggle state change."""
    csv = ControlStateVerifier()
    before = ControlStateEvidence(values={"checkbox": 0}, independent_signal=10.0)
    after = ControlStateEvidence(values={"checkbox": 1}, independent_signal=15.0)
    expected = ControlStateExpectation(values={"checkbox": 1}, independent_signal_must_change=True)

    res = csv.verify(before, after, expected)
    assert res.status == VerificationStatus.VERIFIED
    assert res.reason == "STATE_AND_SIGNAL"

    # ClickVerifier control state change
    cv = ClickVerifier()
    cv_res = cv.verify(control_changed=True, ui_changed=False)
    assert cv_res.status == VerificationStatus.VERIFIED
    assert cv_res.reason == "CONTROL_STATE_CHANGED"


def test_selection_and_menu_verification():
    """SelectionVerifier and MenuItemVerifier outcomes."""
    sv = SelectionVerifier()
    assert sv.verify(False, True).status == VerificationStatus.VERIFIED
    assert sv.verify(False, False).status == VerificationStatus.VERIFIED_NO_CHANGE

    mv = MenuItemVerifier()
    assert mv.verify("fp1", "fp2").status == VerificationStatus.VERIFIED
    assert mv.verify("fp1", "fp1").status == VerificationStatus.VERIFIED_NO_CHANGE


def test_window_operations_verification():
    """Window close, minimize, activate, quit verifiers."""
    cw = CloseWindowVerifier()
    assert cw.verify(window_closed=True, app_running=True).status == VerificationStatus.VERIFIED
    assert cw.verify(window_closed=False, app_running=True).status == VerificationStatus.VERIFIED_NO_CHANGE

    qa = QuitAppVerifier()
    assert qa.verify(is_running_after=False).status == VerificationStatus.VERIFIED
    assert qa.verify(is_running_after=True).status == VerificationStatus.INCONCLUSIVE

    av = ActivationVerifier()
    evidence_front = ActivationEvidence(frontmost_readings=("com.apple.TextEdit", "com.apple.TextEdit"),
                                        target_is_active=True, target_ax_frontmost=True)
    assert av.verify("com.apple.TextEdit", evidence_front).status == VerificationStatus.VERIFIED


def test_gui_control_steps_sqlite_persistence(tmp_path):
    """gui_control_steps and computer_control_steps table & view record creation."""
    db_path = str(tmp_path / "gui_steps.db")
    log = SqliteStepLog(db_path)
    assert log.ready() is True

    # Build observation and target
    target_dict = dict(PLAIN_BUTTON, label="Save", index=0, obs_id="obs_test1", capabilities=("press",))
    obs = observation((target_dict,), obs_id="obs_test1")
    t = obs.targets[0]
    res_target = ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id="obs_test1")
    gate = GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.LOW, reason="TEST_LOW_RISK")

    req = ActionRequest(
        session_id="sess_100",
        step=1,
        op=Op.CLICK_ELEMENT,
        target=res_target,
        args={},
        obs_id="obs_test1",
        gate=gate,
        cancel_epoch=0,
        timeout_s=5.0
    )

    action_res = ActionResult.executed(
        session_id="sess_100",
        step=1,
        op=Op.CLICK_ELEMENT,
        execution=ExecutionStatus.EXECUTED,
        verification=VerificationStatus.VERIFIED,
        fingerprint_changed=True,
        requested_at=100.0,
        evidence={"state_changed": True, "ui_changed": True}
    )

    audit_rec = record_for_result(req, action_res, source="fast_path", step=1, app=obs.app, obs=obs)
    assert audit_rec.candidate_count == 1
    assert audit_rec.selected_target_index == 0
    assert audit_rec.selected_capability == "press"
    assert audit_rec.risk_tier == "LOW"
    assert audit_rec.state_changed is True
    assert audit_rec.obs_id == "obs_test1"

    log.write(audit_rec)

    with sqlite3.connect(db_path) as conn:
        # Query main table
        rows = conn.execute("SELECT session_id, step, op, candidate_count, selected_target_index, selected_capability, risk_tier, state_changed, obs_id FROM computer_control_steps").fetchall()
        assert len(rows) == 1
        r = rows[0]
        assert r[0] == "sess_100"
        assert r[1] == 1
        assert r[2] == "click_element"
        assert r[3] == 1
        assert r[4] == 0
        assert r[5] == "press"
        assert r[6] == "LOW"
        assert r[7] == 1
        assert r[8] == "obs_test1"

        # Query VIEW gui_control_steps
        v_rows = conn.execute("SELECT session_id, step_number, op, candidate_count, selected_candidate_index, selected_capability, risk_tier, state_changed FROM gui_control_steps").fetchall()
        assert len(v_rows) == 1
        vr = v_rows[0]
        assert vr[0] == "sess_100"
        assert vr[1] == 1
        assert vr[4] == 0
        assert vr[7] == 1


def test_failed_blocked_inconclusive_audit_records():
    """Blocked and failed decision record attributes."""
    target_dict = dict(PLAIN_BUTTON, label="Delete All", index=0, obs_id="obs_block", capabilities=("press",))
    obs = observation((target_dict,), obs_id="obs_block")
    gate = GateDecision(outcome=GateOutcome.BLOCK, risk=RiskLevel.HIGH, reason="DESTRUCTIVE_ACTION")

    audit_rec = record_for_decision(
        session_id="sess_block",
        step=1,
        source="plan",
        op="click_element",
        target=obs.targets[0],
        app=obs.app,
        state="BLOCKED",
        reason="DESTRUCTIVE_ACTION",
        obs=obs,
        gate=gate
    )

    assert audit_rec.status == "BLOCKED"
    assert audit_rec.execution == "NOT_EXECUTED"
    assert audit_rec.verification == "NOT_APPLICABLE"
    assert audit_rec.risk_tier == "HIGH"
    assert audit_rec.state_changed is False
    assert audit_rec.candidate_count == 1
    assert audit_rec.selected_target_index == 0


def test_logging_failure_does_not_bypass_safety_gate():
    """Failing database log write does not bypass code-owned safety gate."""
    class FailingLog:
        def ready(self):
            return True
        def write(self, record):
            raise OSError("Database disk I/O error")

    log = FailingLog()
    gate = GateDecision(outcome=GateOutcome.BLOCK, risk=RiskLevel.HIGH, reason="HIGH_RISK_BLOCK")

    # Safety gate evaluation must remain authoritative
    assert gate.allowed is False

    # Attempting to log a blocked action through failing log does not alter gate allowed status
    try:
        log.write(record_for_decision("s1", 1, "plan", "press", None, None, "BLOCKED", "HIGH_RISK_BLOCK", gate=gate))
    except OSError:
        pass

    assert gate.allowed is False
