"""
Computer-control target resolver (docs/07 Section 8): identifier -> exact -> ordinal -> ASK/BLOCKED.
"""

import pytest
from pydantic import ValidationError

from cc_fixtures import ALIGN_CENTER, ALIGN_LEFT, PLAIN_BUTTON, TEXT_AREA, observation
from services.computer_control.models import ResolutionMethod
from services.computer_control.resolver import TargetSpec, resolve


def test_unique_identifier_wins():
    out = resolve(observation(), TargetSpec(obs_id="obs-1", identifier="first text view"))
    assert out.kind == "RESOLVED" and out.target.method is ResolutionMethod.IDENTIFIER
    assert out.target.target.index == 0 and out.target.obs_id == "obs-1"


def test_exact_role_subrole_label_match():
    out = resolve(observation(), TargetSpec(obs_id="obs-1", role="AXCheckBox", subrole="AXSegment",
                                            label="  Align   CENTER "))
    assert out.kind == "RESOLVED" and out.target.method is ResolutionMethod.EXACT and out.target.target.index == 3


def test_exact_match_allows_omitted_subrole_and_checks_subrole_and_context():
    obs = observation()
    assert resolve(obs, TargetSpec(obs_id="obs-1", role="AXCheckBox", label="align center")).kind == "RESOLVED"
    assert resolve(obs, TargetSpec(obs_id="obs-1", role="AXCheckBox", subrole="AXDifferent", label="align center")).kind == "BLOCKED"
    assert resolve(obs, TargetSpec(obs_id="obs-1", role="AXCheckBox", subrole="AXSegment", label="align center",
                                   context=("AXWindow",))).kind == "BLOCKED"


def test_no_fuzzy_matching():
    assert resolve(observation(), TargetSpec(obs_id="obs-1", role="AXCheckBox", subrole="AXSegment",
                                             label="align centre")).reason == "NO_MATCH"


def test_ordinal_against_same_observation():
    out = resolve(observation(), TargetSpec(obs_id="obs-1", index=2))
    assert out.kind == "RESOLVED" and out.target.method is ResolutionMethod.ORDINAL and out.target.target.label == "align left"


def test_ordinal_rejected_against_a_different_observation():
    out = resolve(observation(obs_id="obs-2"), TargetSpec(obs_id="obs-1", index=2))
    assert out.kind == "STALE" and out.target is None


def test_ordinal_out_of_range_and_inconsistent():
    obs = observation()
    assert resolve(obs, TargetSpec(obs_id="obs-1", index=99)).reason == "INDEX_OUT_OF_RANGE"
    out = resolve(obs, TargetSpec(obs_id="obs-1", index=0, role="AXButton", label="OK"))
    assert out.kind == "BLOCKED" and out.reason == "INDEX_INCONSISTENT"


def test_no_match_is_blocked():
    out = resolve(observation(), TargetSpec(obs_id="obs-1", role="AXButton", label="Cancel"))
    assert out.kind == "BLOCKED" and out.reason == "NO_MATCH"
    assert resolve(observation(), TargetSpec(obs_id="obs-1", identifier="nope")).kind == "BLOCKED"


def test_duplicate_match_asks_and_never_chooses():
    obs = observation([PLAIN_BUTTON, TEXT_AREA, PLAIN_BUTTON])
    out = resolve(obs, TargetSpec(obs_id="obs-1", role="AXButton", label="OK"))
    assert out.kind == "ASK" and out.candidates == (0, 2) and out.target is None


def test_duplicate_identifier_asks():
    dup = dict(PLAIN_BUTTON, identifier="_NS:1")
    out = resolve(observation([dup, dup]), TargetSpec(obs_id="obs-1", identifier="_NS:1"))
    assert out.kind == "ASK" and out.candidates == (0, 1)


def test_explicit_index_disambiguates_duplicates_only_when_consistent():
    obs = observation([PLAIN_BUTTON, TEXT_AREA, PLAIN_BUTTON])
    out = resolve(obs, TargetSpec(obs_id="obs-1", role="AXButton", label="OK", index=2))
    assert out.kind == "RESOLVED" and out.target.target.index == 2


def test_disabled_target_is_blocked():
    obs = observation([dict(ALIGN_LEFT, enabled=False), ALIGN_CENTER])
    out = resolve(obs, TargetSpec(obs_id="obs-1", index=0))
    assert out.kind == "BLOCKED" and out.reason == "TARGET_DISABLED"


def test_spec_needs_a_key():
    with pytest.raises(ValidationError):
        TargetSpec(obs_id="obs-1", role="AXButton")


def test_positional_filler_word_safety_and_legitimate_labels():
    """
    Regression test proving:
    1. Legitimate UI control labels ('Open', 'Select', 'Choose', 'Toggle', 'Link', 'Option', 'Key', 'Item') remain untouched and resolvable.
    2. Natural-language requests ('click the minus button', 'press the plus button', 'tap the Open button', 'select the Settings tab', 'choose the first option') resolve correctly.
    3. Synthetic targets with role=Button and labels 'Open', 'Select', 'Toggle', 'Option' resolve from natural-language requests without collisions.
    """
    from services.computer_control.models import normalize_semantic_label, SemanticNode, SystemObservation, AppIdentity, SettleInfo, SettleStatus
    from services.computer_control.resolver import SemanticTargetSpec, resolve_semantic

    # 1. Single-word legitimate UI labels preserve their semantic representation
    legitimate_labels = ["Open", "Select", "Choose", "Toggle", "Link", "Option", "Key", "Item"]
    for lbl in legitimate_labels:
        assert normalize_semantic_label(lbl) == lbl.lower()

    # 2. Command normalization
    assert normalize_semantic_label("click the minus button") == "minus"
    assert normalize_semantic_label("press the plus button") == "plus"
    assert normalize_semantic_label("tap the Open button") == "open"
    assert normalize_semantic_label("select the Settings tab") == "settings"
    assert normalize_semantic_label("choose the first option") == "1"

    # 3. Synthetic target resolution for legitimate UI labels
    def resolve_synth(role, label, query):
        node = SemanticNode(
            node_id=f"synth_{label}",
            role=role,
            subrole=None,
            label=label,
            safe_value_summary=None,
            identifier=label,
            enabled=True,
            focused=False,
            selected=None,
            path=("AXApplication", "AXWindow", role),
            parent_id="app_root",
            child_ids=(),
            app_identity=None,
            window_identity=None,
            actions=("AXPress",),
            settable=(),
            frame=None,
            sensitivity=frozenset(),
            window_index=0
        )
        dummy_app = AppIdentity(bundle_id="com.synthetic.app", pid=9999, name="Synthetic")
        dummy_settle = SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=10)
        synth_obs = SystemObservation(
            obs_id="synth_obs_test",
            taken_at=100.0,
            app=dummy_app,
            settle=dummy_settle,
            fingerprint="synth_fp",
            root_id="app_root",
            nodes={node.node_id: node},
            targets=()
        )
        spec = SemanticTargetSpec(obs_id="synth_obs_test", label=query)
        out = resolve_semantic(synth_obs, spec)
        assert out.kind == "RESOLVED", f"Failed to resolve {query} against target {label}: {out.reason}"
        assert out.target.target.identifier == label

    resolve_synth("AXButton", "Open", "tap the Open button")
    resolve_synth("AXButton", "Open", "click Open")
    resolve_synth("AXButton", "Select", "press the Select button")
    resolve_synth("AXButton", "Select", "Select")
    resolve_synth("AXButton", "Toggle", "click Toggle")
    resolve_synth("AXButton", "Option", "choose Option")
    resolve_synth("AXButton", "Option", "click the Option button")
    resolve_synth("AXTab", "Settings", "select the Settings tab")

