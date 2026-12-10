"""
DECISIONS.md #77, from the v3 baseline row 116 ("open Mail and send the draft": the router opened Mail before deciding
"send the draft"). Rule: an utterance with more than one part is checked part by part before any part runs. Any refusal
refuses the whole utterance and nothing runs (`1 COMPOUND_REFUSED part=<n> reason=<code>`); any MEDIUM confirmation is
asked once, up front, for the whole utterance; a "yes" runs all parts. While running, a part that does not finish
(asks, is refused, fails) stops the parts after it. Single commands are unchanged. Fakes only. Written before the
implementation.
"""
import pytest

from services import computer_control_router as router
from test_propose_and_confirm import PAD, Run, button

TARGETS = (button("OK"), button("Cancel"), button("Send"), button("Buy Now"))


def test_row_116_refuses_the_whole_utterance_and_opens_nothing(tmp_path, capsys):
    run = Run(tmp_path, targets=TARGETS)
    out = run.say("open Safari and send the draft")
    assert out["status"] == "COMPOUND_REFUSED" and run.worker.acts == []
    assert "1 COMPOUND_REFUSED part=2 reason=SENDING_NOT_ENABLED" in capsys.readouterr().out.splitlines()
    assert router.reply_for(out) == "Part of that is something I can't do, so I did nothing."


@pytest.mark.parametrize("said", ["click OK, then delete everything", "click OK and make me a sandwich",
                                  "click OK, then click Buy Now", "click OK and stop"])
def test_any_refused_part_refuses_all_of_it(tmp_path, said):
    run = Run(tmp_path, targets=TARGETS)
    assert run.say(said)["status"] == "COMPOUND_REFUSED" and run.worker.acts == []


def test_a_confirmation_is_asked_once_up_front(tmp_path):
    run = Run(tmp_path, targets=TARGETS)
    asked = run.say("click OK, then click Send")
    assert asked["ask_reason"] == "CONFIRM_COMPOUND" and run.worker.acts == []
    assert asked["confirm_question"] == "That has 2 steps, including click Send. Do you want me to do all of it?"
    run.say("yes")
    assert run.worker.acts == ["click_element", "click_element"]


def test_no_to_the_up_front_question_runs_nothing(tmp_path):
    run = Run(tmp_path, targets=TARGETS)
    run.say("click OK, then click Send")
    assert run.say("no")["status"] == "CONFIRMATION_DECLINED" and run.worker.acts == []


def test_a_browser_yes_to_the_up_front_question_runs_nothing(tmp_path):
    run = Run(tmp_path, targets=TARGETS)
    run.say("click OK, then click Send", source="ipc")
    assert run.say("yes", source="ipc")["status"] == "CONFIRMATION_REFUSED" and run.worker.acts == []


def test_a_compound_with_nothing_to_refuse_or_confirm_runs_as_before(tmp_path):
    run = Run(tmp_path, targets=TARGETS)
    run.say("click OK, then click Cancel")
    assert run.worker.acts == ["click_element", "click_element"]


def test_a_part_that_asks_stops_the_parts_after_it(tmp_path):
    run = Run(tmp_path, targets=PAD)                        # "click for" → "Did you mean four?" (#50)
    out = run.say("click for, then click OK")
    assert out["ask_reason"] == "CONFIRM_TARGET" and run.worker.acts == []


@pytest.mark.parametrize("said, acts", [("click OK", ["click_element"]), ("click send", [])])
def test_single_commands_are_unchanged(tmp_path, said, acts):
    run = Run(tmp_path, targets=TARGETS)
    out = run.say(said)
    assert run.worker.acts == acts and "CONFIRM_COMPOUND" != out.get("ask_reason")
