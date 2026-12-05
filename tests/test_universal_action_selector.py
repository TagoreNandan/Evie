import pytest
from services.computer_control.chooser import (
    ActionDecision,
    ChooserInput,
    TargetSummary,
    validate_decision,
)
from services.computer_control.chooser_boundary import validate_output
from services.computer_control.models import (
    AppIdentity,
    Frame,
    Observation,
    ObservedTarget,
    Op,
    ResolutionMethod,
    ResolvedTarget,
    Sensitivity,
    SettleInfo,
    SettleStatus,
    WindowKey,
)

SETTLE_DEFAULT = SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=100)
WIN0 = WindowKey(pid=100, role="AXWindow", title_hash="th0")


def make_target(index: int, role: str, label: str, capabilities: tuple, enabled: bool = True, is_secure: bool = False) -> ObservedTarget:
    sensitivity = frozenset({Sensitivity.SECURE_FIELD}) if is_secure else frozenset()
    return ObservedTarget(
        index=index,
        obs_id="obs-d-1",
        role=role,
        label=label,
        enabled=enabled,
        sensitivity=sensitivity,
        capabilities=capabilities,
        actions=("AXPress",) if "press" in capabilities else (),
        window_index=0,
    )


def make_obs(*targets) -> Observation:
    return Observation(
        obs_id="obs-d-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=targets,
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )


def test_valid_target_index_and_valid_capability():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click Submit", observation=obs)
    assert res.ok is True
    assert res.decision.op is Op.CLICK_ELEMENT
    assert res.decision.target_index == 0


def test_out_of_range_target_index_rejected():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 99,
        "capability": "press",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click Submit", observation=obs)
    assert res.ok is False
    assert "TARGET_INDEX_OUT_OF_RANGE" in res.error


def test_negative_target_index_rejected():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": -1,
        "capability": "press",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click Submit", observation=obs)
    assert res.ok is False
    assert "TARGET_INDEX_NEGATIVE" in res.error or "SCHEMA" in res.error


def test_capability_not_advertised_rejected():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    # Button advertises only ("press",), so "scroll" must be rejected
    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "scroll",
        "args": {"direction": "down"},
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="scroll Submit", observation=obs)
    assert res.ok is False
    assert "CAPABILITY_NOT_ADVERTISED" in res.error


def test_empty_candidate_list_rejected():
    obs = make_obs()  # empty targets list

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click button", observation=obs)
    assert res.ok is False
    assert "EMPTY_CANDIDATE_LIST" in res.error or "TARGET_INDEX_OUT_OF_RANGE" in res.error


def test_invented_target_identifier_rejected():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "invented_identifier": "fake_id_123",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click button", observation=obs)
    assert res.ok is False
    assert "UNSAFE_ARGUMENT_REJECTED" in res.error or "SCHEMA" in res.error


def test_invented_coordinate_rejected():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "x": 150,
        "y": 250,
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click button", observation=obs)
    assert res.ok is False
    assert "UNSAFE_ARGUMENT_REJECTED" in res.error or "SCHEMA" in res.error


def test_invented_operation_rejected():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "run_arbitrary_shell_command",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="do stuff", observation=obs)
    assert res.ok is False
    assert "UNKNOWN_CAPABILITY" in res.error or "DISABLED_OPERATION" in res.error


def test_valid_text_content_accepted_for_text_capability():
    tf = make_target(0, "AXTextField", "Search", ("focus", "type", "replace", "select", "clear"))
    obs = make_obs(tf)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "type",
        "text_content": "hello world",
        "args": {"text_span": [0, 11]},
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="hello world", observation=obs)
    assert res.ok is True
    assert res.decision.op is Op.SET_TEXT


def test_non_text_capability_cannot_receive_text_content():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "text_content": "malicious payload",
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="click button", observation=obs)
    assert res.ok is False
    assert "TEXT_CONTENT_NOT_ALLOWED" in res.error


def test_protected_sensitive_target_blocked():
    from services.computer_control.gate import DEFAULT_POLICY, evaluate, context_for
    from services.computer_control.models import GateOutcome, SetTextArgs
    sec_tf = make_target(0, "AXSecureTextField", "Password", ("focus",), is_secure=True)
    obs = make_obs(sec_tf)

    # 1. Selector check: type capability is not advertised on secure field
    payload = {
        "status": "ACTION",
        "capability": "type",
        "target_index": 0,
        "args": {"text_span": [0, 4]},
        "obs_id": "obs-d-1",
    }
    res = validate_decision(payload, utterance="pass", observation=obs)
    assert res.ok is False
    assert "CAPABILITY_NOT_ADVERTISED" in res.error

    # 2. Gate check: code-owned safety gate requires speaker verification / confirmation for secure fields
    resolved = ResolvedTarget(target=sec_tf, method=ResolutionMethod.EXACT, obs_id="obs-d-1")
    gate_decision = evaluate(context_for(Op.SET_TEXT, SetTextArgs(text_span=(0, 4)), resolved, obs, frozenset({"com.test"})), DEFAULT_POLICY)
    assert gate_decision.outcome is GateOutcome.BLOCK


def test_disabled_target_blocked():
    from services.computer_control.resolver import TargetSpec, resolve
    dis_btn = make_target(0, "AXButton", "Submit", ("press",), enabled=False)
    obs = make_obs(dis_btn)

    res = resolve(obs, TargetSpec(obs_id="obs-d-1", index=0))
    assert res.kind == "BLOCKED"
    assert res.reason == "TARGET_DISABLED"


def test_stale_observation_blocked():
    btn = make_target(0, "AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    payload = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "obs_id": "obs-old-stale",
    }
    res = validate_decision(payload, utterance="click button", observation=obs)
    assert res.ok is False
    assert "WRONG_OBSERVATION" in res.error
