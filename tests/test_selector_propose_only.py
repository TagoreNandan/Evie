"""
DECISIONS.md #76, from the v3 baseline (#75 step 2): the fallback provider (UniversalActionSelector →
semantic_grounder) clicked word-overlap matches at tier 1 ("go to the next week" → "Week", "new calendar" →
"Calendar"). Rule: a provider decision is only ever a proposal ("Did you mean <label>?", CONFIRM_TARGET, acted on only
after a push-to-talk "yes", #50); a provider action that cannot be replayed as one click is refused
(PROVIDER_PROPOSE_ONLY). The fast path is unchanged. Fakes only. Written before the implementation.
"""
import pytest

from cc_fixtures import observation
from services.computer_control import chooser_boundary, hardening
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import FastPathChooser, choose
from services.computer_control.fast_path import FastPathResult
from services.computer_control.models import Op
from test_propose_and_confirm import Run, button

R = lambda label: {"role": "AXRadioButton", "label": label, "enabled": True, "actions": ("AXPress",)}
CALENDAR = (R("Day"), R("Week"), R("Month"), R("Year"), button("Calendar"), button("Today"))
FIELD = {"role": "AXTextField", "label": "Search", "enabled": True, "actions": ()}


def proposes(d, index, label):
    return isinstance(d, AskDecision) and d.reason == "CONFIRM_TARGET" and d.candidates == (index,) and \
        d.question == f"Did you mean {label}?"


@pytest.mark.parametrize("said, index, label", [("go to the next week", 1, "Week"), ("new calendar", 4, "Calendar"),
                                                ("show my calendars list", 4, "Calendar"),
                                                ("show the whole month", 2, "Month")])
def test_the_selector_proposes_instead_of_clicking(said, index, label):
    out = choose(said, observation(CALENDAR, obs_id="c1"))
    assert out.source == "provider" and proposes(out.decision, index, label)


def test_the_session_chooser_proposes_too():
    out = FastPathChooser().choose("go to the next week", observation(CALENDAR, obs_id="c2"))
    assert proposes(out.decision, 1, "Week")


class _Typing:
    def choose(self, ci):
        return {"status": "ACTION", "target_index": 0, "capability": "type", "args": {"text_span": [5, 10]},
                "text_content": "hello", "obs_id": ci.obs_id}


def test_a_provider_action_that_is_not_one_click_is_refused():
    out = choose("put hello there", observation((FIELD,), obs_id="t1"), provider=_Typing())
    assert isinstance(out.decision, BlockedDecision) and out.decision.reason == "PROVIDER_PROPOSE_ONLY"


@pytest.mark.parametrize("said, index", [("click Week", 1), ("click calendar", 4)])
def test_the_fast_path_still_clicks_an_exact_label(said, index):
    out = choose(said, observation(CALENDAR, obs_id="c3"))
    assert out.source == "fast_path" and isinstance(out.decision, ValidatedAction) and \
        out.decision.op is Op.CLICK_ELEMENT and out.decision.target_index == index


# --- through the router: the proposal is remembered and confirmed like #50's ---

@pytest.fixture
def selector_reached(monkeypatch):
    """The fast path declines one phrase in the session (as a step the grammar does not know), so the provider runs."""
    real = chooser_boundary.fast_path

    def fp(ci, installed_apps=(), observation=None):
        if observation is not None and "next week" in (ci.utterance or ""):
            return FastPathResult(kind="NO_MATCH")
        return real(ci, installed_apps, observation=observation)
    monkeypatch.setattr(chooser_boundary, "fast_path", fp)
    monkeypatch.setattr(hardening, "fast_path", fp)


def test_router_remembers_the_selector_proposal_and_yes_clicks_it(tmp_path, selector_reached):
    run = Run(tmp_path, targets=CALENDAR)
    asked = run.say("click next week")
    assert asked["ask_reason"] == "CONFIRM_TARGET" and asked["confirm_question"] == "Did you mean Week?"
    assert run.worker.acts == []
    run.say("yes")
    assert run.worker.acts == ["click_element"]


def test_router_no_declines_the_selector_proposal(tmp_path, selector_reached):
    run = Run(tmp_path, targets=CALENDAR)
    run.say("click next week")
    assert run.say("no")["status"] == "CONFIRMATION_DECLINED" and run.worker.acts == []
