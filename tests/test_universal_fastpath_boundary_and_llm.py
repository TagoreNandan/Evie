"""
Comprehensive test suite for Universal FastPath Decision Boundary, Universal Grounding, and Production LLM Transport.
"""

import json
import pytest
from typing import Any, Dict, List

from services.computer_control.chooser import AppRef, ChooserInput, TargetSummary
from services.computer_control.fast_path import fast_path
from services.computer_control.models import AppIdentity, Observation, ObservedTarget, Op, SettleInfo, SettleStatus
from services.computer_control.selector import UniversalActionSelector
from services.computer_control.semantic_grounder import (
    CandidateGroundingSummary,
    SemanticGroundingInput,
    UniversalSemanticTargetGrounder,
    build_grounding_llm_prompt,
    get_default_grounder,
    parse_grounding_llm_response,
    set_default_grounder,
)
from services.computer_control.container import initialize_production_container, get_container
from services.computer_control.llm_planner import LLMPlannerConfig, LLMTransportError


def make_ci(utterance: str, targets: List[TargetSummary], running_apps: List[AppRef] = None) -> ChooserInput:
    app = AppRef(bundle_id="com.apple.Calculator", name="Calculator")
    return ChooserInput(
        utterance=utterance,
        obs_id="obs_test_100",
        app=app,
        running_apps=tuple(running_apps or [app]),
        targets=tuple(targets),
        windows=(),
        step=1,
        budget_remaining=10,
    )


def make_obs(targets: List[ObservedTarget]) -> Observation:
    return Observation(
        obs_id="obs_test_100",
        taken_at=0.0,
        app=AppIdentity(bundle_id="com.apple.Calculator", pid=123, name="Calculator"),
        targets=tuple(targets),
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0),
        fingerprint="fp_test",
    )


# --- 1. FastPath Decision Boundary Tests ---

def test_fastpath_click_digit_direct_decision():
    target_0 = TargetSummary(index=0, role="AXButton", label="1", capabilities=("press",), ops=("click_element",), enabled=True)
    target_1 = TargetSummary(index=1, role="AXButton", label="2", capabilities=("press",), ops=("click_element",), enabled=True)
    ci = make_ci("click 2", [target_0, target_1])
    res = fast_path(ci)
    assert res.kind == "DECISION"
    # DECISIONS.md #50: a number click proposes the control ("Did you mean 2?"); only a push-to-talk yes clicks it
    assert (res.decision["status"], res.decision["reason"], res.decision["candidates"]) == ("ASK", "CONFIRM_TARGET", [1])


def test_fastpath_click_plus_resolves_offline_to_add():
    target_add = TargetSummary(
        index=0,
        role="AXButton",
        label="add",
        identifier="Add",
        capabilities=("press",),
        ops=("click_element",),
        enabled=True,
    )
    ci = make_ci("click plus", [target_add])
    res = fast_path(ci)
    assert res.kind == "DECISION"                         # DECISIONS.md #3: resolved offline, no model
    assert res.decision["op"] == "click_element" and res.decision["target_index"] == 0


def test_fastpath_click_minus_resolves_offline_to_subtract():
    target_sub = TargetSummary(
        index=0,
        role="AXButton",
        label="subtract",
        identifier="Subtract",
        capabilities=("press",),
        ops=("click_element",),
        enabled=True,
    )
    ci = make_ci("click minus", [target_sub])
    res = fast_path(ci)
    assert res.kind == "DECISION"                         # DECISIONS.md #3: resolved offline, no model
    assert res.decision["op"] == "click_element" and res.decision["target_index"] == 0


def test_fastpath_click_picture_resolves_offline_to_the_exact_label():
    target_radio = TargetSummary(
        index=0,
        role="AXRadioButton",
        label="picture",
        capabilities=("select",),
        ops=("click_element",),
        enabled=True,
    )
    target_shutter = TargetSummary(
        index=1,
        role="AXButton",
        label="take photo",
        identifier="_NS:95",
        capabilities=("press",),
        ops=("click_element",),
        enabled=True,
    )
    ci = make_ci("click a picture", [target_radio, target_shutter])
    res = fast_path(ci)
    assert res.kind == "DECISION"                         # DECISIONS.md #3: resolved offline, no model
    assert res.decision["op"] == "click_element" and res.decision["target_index"] == 0   # "picture", not "take photo"


def test_fastpath_capture_image_no_match():
    target_shutter = TargetSummary(
        index=1,
        role="AXButton",
        label="take photo",
        capabilities=("press",),
        ops=("click_element",),
        enabled=True,
    )
    ci = make_ci("capture an image", [target_shutter])
    res = fast_path(ci)
    assert res.kind == "NO_MATCH"


def test_fastpath_go_to_youtube_no_match():
    ci = make_ci("go to YouTube", [])
    res = fast_path(ci, installed_apps=[])
    assert res.kind == "NO_MATCH"


def test_fastpath_type_with_target_clause_no_match():
    field = TargetSummary(
        index=0,
        role="AXSearchField",
        label="Search",
        capabilities=("type",),
        ops=("set_text",),
        enabled=True,
    )
    ci = make_ci("type YouTube in search bar", [field])
    res = fast_path(ci)
    assert res.kind == "NO_MATCH"


# --- 2. Universal Pipeline Tests ---

def test_universal_pipeline_click_plus():
    grounder = UniversalSemanticTargetGrounder(llm_transport=None)
    candidates = [
        CandidateGroundingSummary(index=10, role="AXButton", label="add", identifier="Add", capabilities=("press",)),
        CandidateGroundingSummary(index=11, role="AXButton", label="subtract", identifier="Subtract", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="click plus", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "RESOLVED"
    assert out.target_index == 10


def test_universal_pipeline_click_minus():
    grounder = UniversalSemanticTargetGrounder(llm_transport=None)
    candidates = [
        CandidateGroundingSummary(index=10, role="AXButton", label="add", identifier="Add", capabilities=("press",)),
        CandidateGroundingSummary(index=11, role="AXButton", label="subtract", identifier="Subtract", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="click minus", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "RESOLVED"
    assert out.target_index == 11


def test_universal_pipeline_click_picture_favors_shutter_button():
    grounder = UniversalSemanticTargetGrounder(llm_transport=None)
    candidates = [
        CandidateGroundingSummary(index=0, role="AXRadioButton", label="picture", capabilities=("select",)),
        CandidateGroundingSummary(index=1, role="AXButton", label="take photo", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="click a picture", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "RESOLVED"
    assert out.target_index == 1


def test_universal_pipeline_capture_image():
    grounder = UniversalSemanticTargetGrounder(llm_transport=None)
    candidates = [
        CandidateGroundingSummary(index=1, role="AXButton", label="take photo", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="capture an image", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "RESOLVED"
    assert out.target_index == 1


def test_universal_pipeline_type_payload_separated():
    selector = UniversalActionSelector()
    field = TargetSummary(
        index=3,
        role="AXSearchField",
        label="search bar",
        capabilities=("type",),
        ops=("set_text",),
        enabled=True,
    )
    ci = make_ci("type YouTube in search bar", [field])
    decision = selector.select_candidate(ci)
    assert decision["status"] == "ACTION"
    assert decision["target_index"] == 3
    assert decision["text_content"] == "YouTube"
    assert decision["args"]["text_span"] == [5, 12]


def test_invented_target_rejected():
    grounder = UniversalSemanticTargetGrounder(llm_transport=None)
    candidates = [
        CandidateGroundingSummary(index=0, role="AXButton", label="Save", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="click fly to the moon", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status in ("NO_MATCH", "ASK")


# --- 3. LLM Production Wiring Tests ---

def test_configured_llm_transport_called_on_low_confidence():
    called = []

    def mock_transport(prompt: str, config: Any) -> str:
        called.append(prompt)
        return json.dumps({
            "status": "RESOLVED",
            "target_index": 5,
            "confidence": 0.9,
            "reason": "llm_grounded"
        })

    config = LLMPlannerConfig(api_key="test_key")
    grounder = UniversalSemanticTargetGrounder(llm_transport=mock_transport, config=config)

    candidates = [
        CandidateGroundingSummary(index=5, role="AXButton", label="Quantum Accelerator", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="engage quantum shift", candidates=candidates)
    out = grounder.ground(inp)

    assert len(called) == 1
    assert out.status == "RESOLVED"
    assert out.target_index == 5


def test_local_success_does_not_call_llm():
    called = []

    def mock_transport(prompt: str, config: Any) -> str:
        called.append(prompt)
        return json.dumps({"status": "NO_MATCH"})

    grounder = UniversalSemanticTargetGrounder(llm_transport=mock_transport)
    candidates = [
        CandidateGroundingSummary(index=1, role="AXButton", label="add", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="click plus", candidates=candidates)
    out = grounder.ground(inp)

    assert len(called) == 0  # Resolved locally via concept vectors!
    assert out.status == "RESOLVED"
    assert out.target_index == 1


def test_llm_malformed_response_fails_closed():
    def mock_transport(prompt: str, config: Any) -> str:
        return "Not valid JSON response"

    grounder = UniversalSemanticTargetGrounder(llm_transport=mock_transport)
    candidates = [
        CandidateGroundingSummary(index=5, role="AXButton", label="Unknown Widget", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="activate widget", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "NO_MATCH"
    assert out.reason == "LLM_MALFORMED_JSON"


def test_llm_invalid_target_index_rejected():
    def mock_transport(prompt: str, config: Any) -> str:
        return json.dumps({
            "status": "RESOLVED",
            "target_index": 999,  # Out of range!
            "confidence": 0.9,
        })

    grounder = UniversalSemanticTargetGrounder(llm_transport=mock_transport)
    candidates = [
        CandidateGroundingSummary(index=1, role="AXButton", label="Widget", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="do action", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "NO_MATCH"
    assert out.reason == "LLM_INVALID_TARGET_INDEX"


def test_llm_forbidden_coordinate_or_script_keys_rejected():
    def mock_transport(prompt: str, config: Any) -> str:
        return json.dumps({
            "status": "RESOLVED",
            "target_index": 1,
            "coordinates": {"x": 100, "y": 200},
            "script": "tell application Finder to activate",
        })

    grounder = UniversalSemanticTargetGrounder(llm_transport=mock_transport)
    candidates = [
        CandidateGroundingSummary(index=1, role="AXButton", label="Widget", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="do action", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "NO_MATCH"
    assert out.reason == "LLM_FORBIDDEN_KEYS"


def test_missing_api_key_fails_closed():
    def failing_transport(prompt: str, config: Any) -> str:
        raise LLMTransportError("LLM_NOT_CONFIGURED")

    grounder = UniversalSemanticTargetGrounder(llm_transport=failing_transport)
    candidates = [
        CandidateGroundingSummary(index=1, role="AXButton", label="Widget", capabilities=("press",)),
    ]
    inp = SemanticGroundingInput(utterance="unknown action", candidates=candidates)
    out = grounder.ground(inp)
    assert out.status == "NO_MATCH"
    assert out.reason.startswith("LLM_FALLBACK_FAILED")


def test_production_container_wiring():
    config = LLMPlannerConfig(api_key="test_prod_key")
    container = initialize_production_container(llm_config=config)
    assert get_container() is container
    grounder = get_default_grounder()
    assert grounder.llm_transport is not None
    assert grounder.config.api_key == "test_prod_key"
