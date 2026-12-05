"""
Phase 2 Integration Tests: Constrained Action Selector Fallback.

Proves the real production boundary flow:
utterance -> FastPath -> fallback boundary -> UniversalActionSelector -> structured validation -> Safety Gate boundary.
"""

import pytest
from cc_fixtures import observation, window
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction, build_input
from services.computer_control.chooser_boundary import choose, validate_provider_output
from services.computer_control.gate import DEFAULT_POLICY, context_for, evaluate
from services.computer_control.models import (
    AppIdentity,
    Frame,
    GateOutcome,
    Observation,
    ObservedTarget,
    Op,
    ResolutionMethod,
    ResolvedTarget,
    Sensitivity,
    SettleInfo,
    SettleStatus,
)
from services.computer_control.resolver import TargetSpec, resolve
from services.computer_control.selector import UniversalActionSelector

SETTLE_DEFAULT = SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=100)


class FakeProvider:
    def __init__(self, raw):
        self.raw = raw

    def choose(self, chooser_input):
        return self.raw


def make_target_dict(
    role: str,
    label: str,
    capabilities: tuple = ("press",),
    enabled: bool = True,
    is_secure: bool = False,
    identifier: str = None,
) -> dict:
    d = {
        "role": role,
        "label": label,
        "identifier": identifier or label,
        "enabled": enabled,
        "capabilities": capabilities,
        "actions": ("AXPress",),
        "frame": Frame(x=0.0, y=0.0, width=50.0, height=50.0),
        "window_index": None,
    }
    if is_secure:
        d["sensitivity"] = frozenset({Sensitivity.SECURE_FIELD})
    return d


def make_obs(*targets_dict, obs_id: str = "obs-fallback-1", bundle_id: str = "com.synthetic.unseenapp") -> Observation:
    app_id = AppIdentity(bundle_id=bundle_id, pid=100)
    return observation(
        targets=targets_dict,
        obs_id=obs_id,
        frontmost=app_id,
        app=app_id,
        running=(app_id,),
    )


# 1. Known FastPath command: "click the minus button"
def test_1_known_fastpath_command():
    btn_minus = make_target_dict("AXButton", "-", ("press",), identifier="Subtract")
    obs = make_obs(btn_minus)
    outcome = choose("click the minus button", obs)
    assert outcome.source in ("fast_path", "provider")
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.op is Op.CLICK_ELEMENT
    assert outcome.decision.target_index == 0


# 2. Known FastPath semantic synonym: "press the subtract button"
def test_2_known_fastpath_semantic_synonym():
    btn_sub = make_target_dict("AXButton", "-", ("press",), identifier="Subtract")
    obs = make_obs(btn_sub)
    outcome = choose("press the subtract button", obs)
    assert outcome.source == "fast_path"
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.op is Op.CLICK_ELEMENT
    assert outcome.decision.target_index == 0


# 3. Novel natural-language equivalent that FastPath does not parse: "use the control that adds these numbers"
def test_3_novel_natural_language_fallback():
    btn_plus = make_target_dict("AXButton", "+", ("press",), identifier="Add")
    obs = make_obs(btn_plus)

    outcome = choose("use the control that adds these numbers", obs)
    assert outcome.source == "provider"
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.op is Op.CLICK_ELEMENT
    assert outcome.decision.target_index == 0


# 4. Novel request for a text field: "put Hello Evie into the message box"
def test_4_novel_request_text_field():
    tf = make_target_dict("AXTextField", "message box", ("focus", "type", "replace", "clear"))
    obs = make_obs(tf)

    outcome = choose("put Hello Evie into the message box", obs)
    assert outcome.source == "provider"
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.op is Op.SET_TEXT
    assert outcome.decision.target_index == 0

    start, end = outcome.decision.args.text_span
    assert "put Hello Evie into the message box"[start:end] == "Hello Evie"


# 5. Ambiguous candidates: two identical buttons -> selector must ASK
def test_5_ambiguous_candidates_asks():
    btn1 = make_target_dict("AXButton", "Submit", ("press",))
    btn2 = make_target_dict("AXButton", "Submit", ("press",))
    obs = make_obs(btn1, btn2)

    outcome = choose("perform special action on Submit", obs)
    assert isinstance(outcome.decision, AskDecision)
    assert outcome.decision.reason == "AMBIGUOUS_TARGET"
    assert outcome.decision.candidates == (0, 1)


# 6. Unavailable capability: request requires unsupported action -> CANNOT_PROCEED
def test_6_unavailable_capability_cannot_proceed():
    btn = make_target_dict("AXButton", "Submit", ("press",))
    obs = make_obs(btn)

    outcome = choose("hover over the Submit button", obs)
    assert isinstance(outcome.decision, BlockedDecision)
    assert "CANNOT_PROCEED" in outcome.decision.reason


# 7. Invented target: selector returns target_index outside observation -> rejected
def test_7_invented_target_index_rejected():
    btn = make_target_dict("AXButton", "Submit", ("press",))
    obs = make_obs(btn)
    ci = build_input("perform custom action on Submit", obs)

    raw = {
        "status": "ACTION",
        "target_index": 99,
        "capability": "press",
        "obs_id": obs.obs_id,
    }
    checked = validate_provider_output(raw, chooser_input=ci, observation=obs)
    assert not checked.ok
    assert "TARGET_INDEX_OUT_OF_RANGE" in checked.error

    outcome = choose("perform custom action on Submit", obs, provider=FakeProvider(raw))
    assert outcome.source == "provider"
    assert outcome.error and "TARGET_INDEX_OUT_OF_RANGE" in outcome.error


# 8. Invented capability: selector returns capability not advertised -> rejected
def test_8_invented_capability_rejected():
    btn = make_target_dict("AXButton", "Submit", ("press",))
    obs = make_obs(btn)
    ci = build_input("perform custom action on Submit", obs)

    raw = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "scroll",
        "args": {"direction": "down"},
        "obs_id": obs.obs_id,
    }
    checked = validate_provider_output(raw, chooser_input=ci, observation=obs)
    assert not checked.ok
    assert "CAPABILITY_NOT_ADVERTISED" in checked.error

    outcome = choose("perform custom action on Submit", obs, provider=FakeProvider(raw))
    assert outcome.source == "provider"
    assert outcome.error and "CAPABILITY_NOT_ADVERTISED" in outcome.error


# 9. Stale observation: selector output uses old obs_id -> rejected
def test_9_stale_observation_rejected():
    btn = make_target_dict("AXButton", "Submit", ("press",))
    obs = make_obs(btn)
    ci = build_input("perform custom action on Submit", obs)

    raw = {
        "status": "ACTION",
        "target_index": 0,
        "capability": "press",
        "obs_id": "obs-stale-old",
    }
    checked = validate_provider_output(raw, chooser_input=ci, observation=obs)
    assert not checked.ok
    assert "WRONG_OBSERVATION" in checked.error

    outcome = choose("perform custom action on Submit", obs, provider=FakeProvider(raw))
    assert outcome.source == "provider"
    assert outcome.error and "WRONG_OBSERVATION" in outcome.error


# 10. Zero app-specific logic: same selector behavior on synthetic unseen-app fixture
def test_10_zero_app_specific_logic_unseen_app():
    btn_dict = make_target_dict("AXButton", "+", ("press",), identifier="PlusButton")
    obs = make_obs(btn_dict, obs_id="obs-unseen-1", bundle_id="com.company.UnseenAppFixture")

    outcome = choose("use the control that adds these numbers", obs)
    assert outcome.source == "provider"
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.op is Op.CLICK_ELEMENT
    assert outcome.decision.target_index == 0

    # Verify safety gate passes on validated target
    target_obj = obs.targets[0]
    resolved = ResolvedTarget(target=target_obj, method=ResolutionMethod.EXACT, obs_id="obs-unseen-1")
    gate_ctx = context_for(Op.CLICK_ELEMENT, outcome.decision.args, resolved, obs, frozenset({"com.company.UnseenAppFixture"}))
    gate = evaluate(gate_ctx, DEFAULT_POLICY)
    assert gate.outcome is GateOutcome.ALLOW
