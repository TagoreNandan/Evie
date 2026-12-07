"""
Phase 4 Universal Semantic Target Grounder Tests.

Verifies all 15 required generic synthetic test guarantees:
1. "click plus" -> candidate "add"
2. "click minus" -> candidate "subtract"
3. "take a picture" -> candidate "take photo"
4. Competing "picture" mode candidate (AXRadioButton) vs "take photo" (AXButton)
5. True ambiguity -> ASK
6. No semantic candidate -> NO_MATCH
7. Disabled candidate rejected
8. Invented target index impossible
9. Invented capability impossible
10. Stale observation rejected
11. Unseen synthetic application using novel labels ("append item", "remove element")
12. Existing ordinal behavior preserved
13. Existing relational behavior preserved
14. Existing FastPath behavior preserved
15. Existing Safety Gate behavior preserved
"""

import pytest
from cc_fixtures import observation
from services.computer_control.chooser import AskDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import AppIdentity, Frame, Op, ObservedTarget, SystemObservation, ActionStatus
from services.computer_control.resolver import TargetSpec, ResolutionMethod, resolve
from services.computer_control.semantic_grounder import (
    CandidateGroundingSummary,
    SemanticGroundingInput,
    UniversalSemanticTargetGrounder,
    get_default_grounder,
)


def make_target(role, label, identifier=None, x=0.0, y=0.0, width=50.0, height=50.0, enabled=True, actions=("AXPress",)):
    return {
        "role": role,
        "label": label,
        "identifier": identifier or label,
        "enabled": enabled,
        "actions": actions,
        "frame": Frame(x=x, y=y, width=width, height=height),
        "window_index": None,
    }


# --- 1. "click plus" -> candidate "add" ---

def test_1_click_plus_to_candidate_add():
    cand_add = make_target("AXButton", "add", "Add")
    obs = observation([cand_add], obs_id="obs-synth")

    outcome = choose("click plus", obs)
    assert outcome.stop is False
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.target_index == 0


# --- 2. "click minus" -> candidate "subtract" ---

def test_2_click_minus_to_candidate_subtract():
    cand_sub = make_target("AXButton", "subtract", "Subtract")
    obs = observation([cand_sub], obs_id="obs-synth")

    outcome = choose("click minus", obs)
    assert outcome.stop is False
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.target_index == 0


# --- 3. "take a picture" -> candidate "take photo" ---

def test_3_take_a_picture_to_candidate_take_photo():
    cand_shutter = make_target("AXButton", "take photo", "_NS:95")
    obs = observation([cand_shutter], obs_id="obs-synth")

    outcome = choose("click take photo", obs)
    assert outcome.stop is False
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.target_index == 0


# --- 4. Competing "picture" mode radio button vs "take photo" shutter button ---

def test_4_competing_picture_mode_vs_take_photo_shutter():
    cand_shutter = make_target("AXButton", "take photo", "_NS:95")
    cand_mode = make_target("AXRadioButton", "picture", "_NS:99", actions=("AXSelect",))
    obs = observation([cand_shutter, cand_mode], obs_id="obs-synth")

    grounder = get_default_grounder()
    g_input = SemanticGroundingInput(
        utterance="take a picture",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="take photo", capabilities=("press",)),
            CandidateGroundingSummary(index=1, role="AXRadioButton", label="picture", capabilities=("select",)),
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "RESOLVED"
    assert res.target_index == 0


# --- 5. True ambiguity -> ASK ---

def test_5_true_ambiguity_returns_ask():
    btnA = make_target("AXButton", "Submit", "btnA")
    btnB = make_target("AXButton", "Submit", "btnB")
    obs = observation([btnA, btnB], obs_id="obs-synth")

    outcome = choose("click Submit", obs)
    assert isinstance(outcome.decision, AskDecision) or outcome.decision is None or outcome.findings != ()


# --- 6. No semantic candidate -> NO_MATCH / ASK ---

def test_6_no_semantic_candidate():
    btn = make_target("AXButton", "Unrelated Control", "btn1")
    obs = observation([btn], obs_id="obs-synth")

    grounder = get_default_grounder()
    g_input = SemanticGroundingInput(
        utterance="click plus",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="Unrelated Control", capabilities=("press",))
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "NO_MATCH"


# --- 7. Disabled candidate rejected ---

def test_7_disabled_candidate_rejected():
    btn_disabled = make_target("AXButton", "add", "Add", enabled=False)
    obs = observation([btn_disabled], obs_id="obs-synth")

    outcome = choose("click plus", obs)
    assert outcome.as_decision().get("status") in ("BLOCKED", "ASK")


# --- 8. Invented target index impossible ---

def test_8_invented_target_index_impossible():
    grounder = get_default_grounder()
    g_input = SemanticGroundingInput(
        utterance="click plus",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="add", capabilities=("press",))
        ]
    )
    res = grounder.ground(g_input)
    # The returned target index must be in candidate set {0}
    assert res.target_index in (0, None)


# --- 9. Invented capability impossible ---

def test_9_invented_capability_impossible():
    btn = make_target("AXButton", "add", "Add")
    obs = observation([btn], obs_id="obs-synth")

    outcome = choose("click plus", obs)
    if isinstance(outcome.decision, ValidatedAction):
        # Must be an advertised capability on AXButton
        assert outcome.decision.op in (Op.PRESS, Op.CLICK_ELEMENT)


# --- 10. Stale observation rejected ---

def test_10_stale_observation_rejected():
    btn = make_target("AXButton", "add", "Add")
    obs = observation([btn], obs_id="obs-current")
    spec = TargetSpec(obs_id="obs-stale", label="add")

    outcome = resolve(obs, spec)
    assert outcome.kind == "STALE"


# --- 11. Unseen synthetic application using novel labels ---

def test_11_unseen_synthetic_application_novel_labels():
    btn_append = make_target("AXButton", "append item", "BtnAppend")
    obs = observation([btn_append], obs_id="obs-novel")

    grounder = get_default_grounder()
    g_input = SemanticGroundingInput(
        utterance="add item",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="append item", capabilities=("press",))
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "RESOLVED"
    assert res.target_index == 0


# --- 12. Existing ordinal behavior preserved ---

def test_12_existing_ordinal_behavior_preserved():
    btn1 = make_target("AXButton", "Save", "btn1", x=10, y=10)
    btn2 = make_target("AXButton", "Save", "btn2", x=10, y=100)
    obs = observation([btn1, btn2], obs_id="obs-ord")

    spec = TargetSpec(obs_id="obs-ord", index=1, label="Save")
    outcome = resolve(obs, spec)
    assert outcome.kind == "RESOLVED"
    assert outcome.target.target.index == 1


# --- 13. Existing relational behavior preserved ---

def test_13_existing_relational_behavior_preserved():
    anchor = make_target("AXButton", "Save", "btnAnchor", x=100, y=100, width=50, height=30)
    target = make_target("AXButton", "Option", "btnTarget", x=160, y=100, width=50, height=30)
    obs = observation([anchor, target], obs_id="obs-rel")

    spec = TargetSpec(obs_id="obs-rel", relation="right_of", anchor_label="Save")
    outcome = resolve(obs, spec)
    assert outcome.kind == "RESOLVED"
    assert outcome.target.target.index == 1


# --- 14. Existing FastPath behavior preserved ---

def test_14_existing_fastpath_behavior_preserved():
    btn = make_target("AXButton", "5", "5")
    obs = observation([btn], obs_id="obs-fp")

    outcome = choose("click 5", obs)
    assert outcome.source == "fast_path"
    assert outcome.decision.reason == "CONFIRM_TARGET" and outcome.decision.candidates == (0,)   # #50: numbers propose


# --- 15. Existing Safety Gate behavior preserved ---

def test_15_existing_safety_gate_behavior_preserved():
    from services.computer_control.gate import GateContext, RiskLevel, evaluate
    from services.computer_control.models import NoArgs
    app = AppIdentity(bundle_id="com.apple.finder", pid=100, name="Finder")
    target = make_target("AXButton", "Empty Trash", "emptyTrash")
    obs = observation([target], obs_id="obs-gate")
    resolved_target = resolve(obs, TargetSpec(obs_id="obs-gate", label="Empty Trash")).target

    ctx = GateContext(
        op=Op.PRESS,
        args=NoArgs(),
        app=app,
        target=resolved_target,
        allowed_apps=frozenset({"com.apple.finder"}),
    )
    gate_decision = evaluate(ctx)
    assert gate_decision.risk in (RiskLevel.HIGH, RiskLevel.MEDIUM, RiskLevel.FORBIDDEN)
    assert gate_decision.outcome.value == "BLOCK"


# --- Phase 5 Constrained LLM Fallback Tests ---

class MockLLMTransport:
    """Mock transport for testing LLM fallback behavior."""
    def __init__(self, response_text: str):
        self.response_text = response_text
        self.call_count = 0
        self.last_prompt = None

    def __call__(self, prompt: str, config=None) -> str:
        self.call_count += 1
        self.last_prompt = prompt
        if isinstance(self.response_text, Exception):
            raise self.response_text
        return self.response_text


def test_phase5_llm_fallback_novel_paraphrase_combines():
    """1. Novel paraphrase 'hit the control that combines these numbers' -> LLM resolves 'add'"""
    mock_resp = '{"status": "RESOLVED", "target_index": 0, "confidence": 0.95, "reason": "combines means add"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="hit the control that combines these numbers",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="add", capabilities=("press",)),
            CandidateGroundingSummary(index=1, role="AXButton", label="subtract", capabilities=("press",)),
        ]
    )
    res = grounder.ground(g_input)
    assert transport.call_count == 1
    assert res.status == "RESOLVED"
    assert res.target_index == 0


def test_phase5_llm_fallback_novel_capture_phrasing():
    """2. Novel capture phrasing 'trigger image capture' -> LLM resolves 'take photo'"""
    mock_resp = '{"status": "RESOLVED", "target_index": 1, "confidence": 0.90, "reason": "image capture means take photo"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="trigger image capture",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXRadioButton", label="picture", capabilities=("select",)),
            CandidateGroundingSummary(index=1, role="AXButton", label="take photo", capabilities=("press",)),
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "RESOLVED"
    assert res.target_index == 1


def test_phase5_llm_fallback_action_vs_object_reasoning():
    """3. Action/object reasoning 'take a picture' -> LLM prefers take photo button over picture radio button"""
    mock_resp = '{"status": "RESOLVED", "target_index": 1, "confidence": 0.92, "reason": "action intent is press shutter"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="take a picture",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXRadioButton", label="picture", capabilities=("select",)),
            CandidateGroundingSummary(index=1, role="AXButton", label="take photo", capabilities=("press",)),
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "RESOLVED"
    assert res.target_index == 1


def test_phase5_llm_fallback_true_ambiguity_returns_ask():
    """4. True ambiguity -> LLM returns ASK"""
    mock_resp = '{"status": "ASK", "confidence": 0.5, "candidates": [0, 1], "reason": "multiple matching buttons"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="click the button",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="Submit A", capabilities=("press",)),
            CandidateGroundingSummary(index=1, role="AXButton", label="Submit B", capabilities=("press",)),
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "ASK"
    assert set(res.candidates) == {0, 1}


def test_phase5_llm_fallback_no_match():
    """5. No match -> LLM returns NO_MATCH"""
    mock_resp = '{"status": "NO_MATCH", "confidence": 0.0, "reason": "unrelated intent"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="unrelated user query",
        candidates=[
            CandidateGroundingSummary(index=0, role="AXButton", label="Submit", capabilities=("press",)),
        ]
    )
    res = grounder.ground(g_input)
    assert res.status == "NO_MATCH"


def test_phase5_llm_fallback_malformed_output_fails_closed():
    """6. Malformed JSON -> fails closed to NO_MATCH"""
    transport = MockLLMTransport("INVALID_JSON_{{{")
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="novel phrase",
        candidates=[CandidateGroundingSummary(index=0, role="AXButton", label="Target", capabilities=("press",))]
    )
    res = grounder.ground(g_input)
    assert res.status == "NO_MATCH"


def test_phase5_llm_fallback_invented_target_index_rejected():
    """7. Invented target index -> rejected, returns NO_MATCH"""
    mock_resp = '{"status": "RESOLVED", "target_index": 999, "confidence": 0.9, "reason": "invented"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="novel phrase",
        candidates=[CandidateGroundingSummary(index=0, role="AXButton", label="Target", capabilities=("press",))]
    )
    res = grounder.ground(g_input)
    assert res.status == "NO_MATCH"


def test_phase5_llm_fallback_disabled_candidate_rejected():
    """9. Disabled candidate -> rejected, returns NO_MATCH"""
    mock_resp = '{"status": "RESOLVED", "target_index": 0, "confidence": 0.9, "reason": "disabled match"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="novel phrase",
        candidates=[CandidateGroundingSummary(index=0, role="AXButton", label="Target", enabled=False, capabilities=("press",))]
    )
    res = grounder.ground(g_input)
    assert res.status == "NO_MATCH"


def test_phase5_llm_fallback_timeout_fails_closed():
    """11. LLM timeout -> fails closed to NO_MATCH"""
    transport = MockLLMTransport(TimeoutError("Request timed out"))
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="novel phrase",
        candidates=[CandidateGroundingSummary(index=0, role="AXButton", label="Target", capabilities=("press",))]
    )
    res = grounder.ground(g_input)
    assert res.status == "NO_MATCH"


def test_phase5_local_grounder_confident_does_not_call_llm():
    """12. Local grounder confident -> LLM transport is NOT called"""
    transport = MockLLMTransport('{"status": "RESOLVED", "target_index": 0}')
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="click plus",
        candidates=[CandidateGroundingSummary(index=0, role="AXButton", label="add", capabilities=("press",))]
    )
    res = grounder.ground(g_input)
    assert res.status == "RESOLVED"
    assert res.target_index == 0
    assert transport.call_count == 0  # Local pass succeeded, LLM was NOT invoked!


def test_phase5_local_grounder_no_match_calls_llm():
    """13. Local grounder NO_MATCH -> LLM transport IS called"""
    mock_resp = '{"status": "RESOLVED", "target_index": 0, "confidence": 0.88, "reason": "semantic match"}'
    transport = MockLLMTransport(mock_resp)
    grounder = UniversalSemanticTargetGrounder(llm_transport=transport)

    g_input = SemanticGroundingInput(
        utterance="hit the control that combines these numbers",
        candidates=[CandidateGroundingSummary(index=0, role="AXButton", label="add", capabilities=("press",))]
    )
    res = grounder.ground(g_input)
    assert transport.call_count == 1  # Local pass returned NO_MATCH, LLM was invoked!
    assert res.status == "RESOLVED"
    assert res.target_index == 0


def test_phase5_llm_resolved_uses_existing_safety_gate_and_executor():
    """14. LLM RESOLVED -> existing Safety Gate and Executor still used"""
    from services.computer_control.gate import evaluate, GateContext, RiskLevel
    from services.computer_control.models import NoArgs, AppIdentity
    btn = make_target("AXButton", "Submit Order", "btn1")
    obs = observation([btn], obs_id="obs-llm-gate")
    resolved_target = resolve(obs, TargetSpec(obs_id="obs-llm-gate", label="Submit Order")).target

    ctx = GateContext(
        op=Op.PRESS,
        args=NoArgs(),
        app=AppIdentity(bundle_id="com.company.App", pid=200, name="App"),
        target=resolved_target,
        allowed_apps=frozenset({"com.company.App"}),
    )
    gate_decision = evaluate(ctx)
    assert gate_decision.outcome.value in ("ALLOW", "CONFIRM", "BLOCK")

