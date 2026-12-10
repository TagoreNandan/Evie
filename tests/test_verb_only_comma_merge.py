"""
DECISIONS.md #72, from the #71 transcript session (10 Dec): whisper wrote "click reload this page" as "Click, reload this
page." (5 of 6) and once "So click, reload this page."; "click list views" as "list view" (5 of 5, one "Click, list,
view."); "click gallery" correctly 4 of 5 (one "Flip Gallery."). Rule: when a comma-separated part is only a command verb
(optionally after lead-in filler: "click", "so click"), it is merged with the next part (fillers dropped), unless the
next part starts with its own verb. Exact transcript strings from the session. Written before the implementation.
"""
import pytest

from cc_fixtures import observation
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import Op, normalize_voice_transcript
from services.computer_control_router import normalize_conversational_intent

B = lambda label, role="AXButton": {"role": role, "label": label, "enabled": True, "actions": ("AXPress",)}
WINDOW = (B("Reload this page"), B("icon view", "AXRadioButton"), B("list view", "AXRadioButton"),
          B("gallery view", "AXRadioButton"), B("OK"), B("Cancel"))


def decisions(said):
    subs = normalize_conversational_intent(said) or [said]
    obs = observation(WINDOW, obs_id="m1")
    return subs, [choose(normalize_voice_transcript(s)[1] or s, obs).decision for s in subs]


def clicked(d):
    return isinstance(d, ValidatedAction) and d.op is Op.CLICK_ELEMENT


@pytest.mark.parametrize("said", ["So click, reload this page.", "So, click, reload this page."])
def test_a_filler_then_verb_part_is_merged_with_the_next_part(said):
    subs, ds = decisions(said)
    assert subs == ["click reload this page"] and clicked(ds[0]) and ds[0].target_index == 0


@pytest.mark.parametrize("said", ["Click reload this page.", "Click, reload this page.", "Click, list view.",
                                  "Click list view."])
def test_session_strings_that_already_worked_still_click(said):
    subs, ds = decisions(said)
    assert len(subs) == 1 and clicked(ds[0])


@pytest.mark.parametrize("said", ["Click gallery.", "Click Gallery."])
def test_click_gallery_is_still_the_tier_3_proposal(said):
    _, ds = decisions(said)
    assert isinstance(ds[0], AskDecision) and ds[0].reason == "CONFIRM_TARGET"


def test_a_comma_inside_the_target_is_not_covered_by_72():
    """Pinned: "Click, list, view." (1 of 5 in the session) keeps failing; #72 only merges a verb-only part."""
    _, ds = decisions("Click, list, view.")
    assert isinstance(ds[0], BlockedDecision) and ds[0].reason == "CONTROL_NOT_FOUND"


def test_a_misheard_verb_is_not_a_command():
    _, ds = decisions("Flip Gallery.")
    assert not clicked(ds[0])


@pytest.mark.parametrize("said, subs", [("Click OK, then click Cancel.", ["click ok", "click cancel"]),
                                        ("Click OK and click Cancel.", ["click ok", "click cancel"]),
                                        ("Copy, paste.", ["copy paste"])])          # pinned: today's result
def test_other_comma_utterances_are_unchanged(said, subs):
    assert normalize_conversational_intent(said) == subs


def test_a_verb_only_part_followed_by_its_own_verb_is_not_merged():
    """The rule merges only when the next part does not start with a verb; otherwise nothing changes."""
    assert normalize_conversational_intent("So click, click OK.") == ["so click, click ok"]
