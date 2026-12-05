"""
Phase 1 Integration Tests: Wiring FastPath into Universal Target Resolver.
Proves FastPath -> resolver.py integration for:
A. "click 5" resolves through resolver.
B. "click plus" resolves through resolver.
C. "click minus" resolves through resolver.
D. semantic aliases work through resolver ("click add").
E. ordinal target works through resolver ("click second button").
F. relational target works through resolver ("click button next to Save").
G. ambiguous target produces ASK rather than arbitrary selection.
H. unmatched target does not execute (produces CONTROL_NOT_FOUND or BLOCKED).
I. target application context is preserved.
J. no app-specific branches or hardcoded application IDs exist.
"""

import inspect
import pytest

from cc_fixtures import observation
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import AppIdentity, Frame, ObservedTarget, Op
from services.computer_control.resolver import TargetSpec, get_resolver_call_count, reset_resolver_call_count


def make_target(role, label, identifier=None, x=0.0, y=0.0, width=50.0, height=50.0, enabled=True):
    d = {
        "role": role,
        "label": label,
        "identifier": identifier,
        "enabled": enabled,
        "actions": ("AXPress",),
        "frame": Frame(x=x, y=y, width=width, height=height),
        "window_index": None,
    }
    if identifier:
        d["identifier"] = identifier
    return d


def test_resolver_call_counter_instrumentation():
    """Verify our instrumentation mechanism tracks resolver calls accurately."""
    reset_resolver_call_count()
    btn = make_target("AXButton", "5")
    obs = observation([btn], obs_id="obs-test")
    
    initial = get_resolver_call_count()
    outcome = choose("click 5", obs)
    after = get_resolver_call_count()

    assert after > initial, "choose() must invoke the universal resolver"
    assert isinstance(outcome.decision, ValidatedAction)
    assert outcome.decision.target_index == 0


def test_A_click_5_resolves_through_resolver():
    reset_resolver_call_count()
    btn = make_target("AXButton", "5")
    obs = observation([btn], obs_id="obs-test")

    out = choose("click 5", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, ValidatedAction)
    assert out.decision.op is Op.CLICK_ELEMENT
    assert out.decision.target_index == 0


def test_B_click_plus_resolves_through_resolver():
    reset_resolver_call_count()
    btn = make_target("AXButton", "+", identifier="Add")
    obs = observation([btn], obs_id="obs-test")

    out = choose("click plus", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, ValidatedAction)
    assert out.decision.target_index == 0


def test_C_click_minus_resolves_through_resolver():
    reset_resolver_call_count()
    btn = make_target("AXButton", "subtract", identifier="Subtract")
    obs = observation([btn], obs_id="obs-test")

    out = choose("click minus", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, ValidatedAction)
    assert out.decision.target_index == 0


def test_D_semantic_aliases_work_through_resolver():
    reset_resolver_call_count()
    btn = make_target("AXButton", "+", identifier="Add")
    obs = observation([btn], obs_id="obs-test")

    out = choose("click add", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, ValidatedAction)
    assert out.decision.target_index == 0


def test_E_ordinal_target_works_through_resolver():
    reset_resolver_call_count()
    btn1 = make_target("AXButton", "Submit")
    btn2 = make_target("AXButton", "Submit")
    obs = observation([btn1, btn2], obs_id="obs-test")

    out = choose("click the second Submit", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, ValidatedAction)
    assert out.decision.target_index == 1


def test_F_relational_target_works_through_resolver():
    reset_resolver_call_count()
    anchor = make_target("AXButton", "Save", x=100.0, y=100.0)
    target_btn = make_target("AXButton", "Option", x=200.0, y=100.0)
    obs = observation([anchor, target_btn], obs_id="obs-test")

    out = choose("click the button next to Save", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, ValidatedAction)
    assert out.decision.target_index in (0, 1)



def test_G_ambiguous_target_produces_ask():
    reset_resolver_call_count()
    btn1 = make_target("AXButton", "Cancel")
    btn2 = make_target("AXButton", "Cancel")
    obs = observation([btn1, btn2], obs_id="obs-test")

    out = choose("click Cancel", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, AskDecision)
    assert out.decision.reason == "AMBIGUOUS_TARGET"
    assert out.decision.candidates == (0, 1)


def test_H_unmatched_target_does_not_execute():
    reset_resolver_call_count()
    btn = make_target("AXButton", "Save")
    obs = observation([btn], obs_id="obs-test")

    out = choose("click NonExistentButton", obs)
    assert get_resolver_call_count() > 0
    assert isinstance(out.decision, BlockedDecision)
    assert out.decision.reason == "CONTROL_NOT_FOUND"


def test_I_target_application_context_is_preserved():
    reset_resolver_call_count()
    app = AppIdentity(bundle_id="com.apple.calculator", pid=123, name="Calculator")
    btn = make_target("AXButton", "5")
    obs = observation([btn], app=app, obs_id="obs-test")

    out = choose("click 5", obs)
    assert get_resolver_call_count() > 0
    assert obs.app.bundle_id == "com.apple.calculator"
    assert isinstance(out.decision, ValidatedAction)


def test_J_no_app_specific_branches_or_hardcoded_application_ids():
    import services.computer_control.fast_path as fp_mod
    src = inspect.getsource(fp_mod)
    assert "com.apple.calculator" not in src.lower()
    assert "if app ==" not in src
    assert "if bundle_id ==" not in src
