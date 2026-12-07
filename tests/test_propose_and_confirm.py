"""
DECISIONS.md #50: propose-and-confirm (tier 3). A click on a number word or digit, a listed near-homophone, or a
name that matches nothing while one label is close never acts: Evie asks "Did you mean X?" and only a "yes" said
with push-to-talk clicks X, through the gate, verification and audit. Fakes only.
"""
import json
import sqlite3

import pytest

from cc_fixtures import FakeClock, observation
from services import computer_control_router as router
from services.computer_control import voice_automation_service as vas
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import Op
from services.computer_control_log import SqliteStepLog
from services.computer_control_router import CONFIRM_TTL_S, ComputerControlRuntime
from test_computer_control_audit import RouterWorker
from test_computer_control_session_integration import World


def button(label, **kw):
    return {"role": "AXButton", "label": label, "enabled": True, "actions": ("AXPress",), **kw}


PAD = tuple(button(label) for label in ("one", "two", "four", "five", "eight", "add", "multiply", "all clear", "OK"))


def decide(utterance, targets=PAD):
    return choose(utterance, observation(targets)).decision


def proposes(d, index, display):
    return isinstance(d, AskDecision) and d.reason == "CONFIRM_TARGET" and d.candidates == (index,) and \
        d.question == f"Did you mean {display}?"


# --- the proposal rules ---

@pytest.mark.parametrize("utterance, index, display", [
    ("click four", 2, "four"), ("click 4", 2, "four"), ("Click four.", 2, "four"), ("click one", 0, "one"),
    ("press eight", 4, "eight"), ("click on two", 1, "two"),
])
def test_a_number_click_proposes_that_number(utterance, index, display):
    assert proposes(decide(utterance), index, display)


@pytest.mark.parametrize("utterance, index, display", [
    ("click for", 2, "four"), ("click to", 1, "two"), ("click fire", 3, "five"), ("click fine", 3, "five"),
    ("click ate", 4, "eight"),
])
def test_a_listed_homophone_proposes_its_number(utterance, index, display):
    assert proposes(decide(utterance), index, display)


def test_a_control_actually_named_like_the_homophone_is_clicked_directly():
    d = decide("click for", PAD + (button("For"),))
    assert isinstance(d, ValidatedAction) and d.target_index == len(PAD)


def test_a_homophone_without_its_number_on_screen_is_not_found():
    d = decide("click for", (button("add"), button("OK")))
    assert isinstance(d, BlockedDecision) and d.reason == "CONTROL_NOT_FOUND"


@pytest.mark.parametrize("utterance, index, display", [
    ("click multiple", 6, "multiply"), ("click clear", 7, "all clear"),
])
def test_not_found_with_one_close_label_proposes_it(utterance, index, display):
    assert proposes(decide(utterance), index, display)


def test_two_equally_close_labels_propose_nothing():
    d = decide("click cat", (button("bat"), button("hat")))
    assert isinstance(d, BlockedDecision) and d.reason == "CONTROL_NOT_FOUND"


@pytest.mark.parametrize("utterance, index", [("click add", 5), ("click OK", 8), ("click multiply", 6),
                                              ("click all clear", 7)])
def test_an_exact_non_number_label_still_acts_at_once(utterance, index):
    d = decide(utterance)
    assert isinstance(d, ValidatedAction) and (d.op, d.target_index) == (Op.CLICK_ELEMENT, index)


@pytest.mark.parametrize("utterance", ["click banana", "click at", "click", "click that one"])
def test_nothing_close_still_refuses_or_asks_as_before(utterance):
    d = decide(utterance)
    assert not (isinstance(d, AskDecision) and d.reason == "CONFIRM_TARGET")


def test_only_the_listed_homophones():
    from services.computer_control.fast_path import HOMOPHONES
    assert HOMOPHONES == {"for": "4", "to": "2", "fire": "5", "fine": "5", "ate": "8"}


# --- the flow: propose, then only a push-to-talk yes acts ---

class Run:
    def __init__(self, tmp_path, targets=PAD):
        self.db = str(tmp_path / "r.db")
        self.world = World(targets=targets)
        self.clock = FakeClock()
        self.world.clock = FakeClock()
        self.worker = RouterWorker(self.world)
        self.runtime = ComputerControlRuntime(self.worker, SqliteStepLog(self.db), clock=self.clock)

    def say(self, utterance, source="ptt"):
        return self.runtime.run(utterance, source=source)

    def rows(self):
        with sqlite3.connect(self.db) as conn:
            return conn.execute("SELECT op, status, reason_code FROM computer_control_steps ORDER BY id").fetchall()


def test_proposal_then_push_to_talk_yes_clicks_through_the_gate_and_audit(tmp_path):
    run = Run(tmp_path)
    asked = run.say("click for")
    assert asked["ask_reason"] == "CONFIRM_TARGET" and asked["confirm_question"] == "Did you mean four?"
    assert run.worker.acts == [] and run.rows()[-1] == (None, "BLOCKED", "CHOOSER_ASK:CONFIRM_TARGET")
    done = run.say("Yes.")
    assert run.worker.acts == ["click_element"]
    assert done["actions"][0]["op"] == "click_element" and done["actions"][0]["gate"].startswith("ALLOW:")
    assert ("click_element", "SUCCESS", None) in run.rows()
    assert run.runtime.pending is None


@pytest.mark.parametrize("yes", ["yes", "Yes.", "yeah", "Yep!", "Yes, please."])
def test_yes_forms(tmp_path, yes):
    run = Run(tmp_path)
    run.say("click four")
    run.say(yes)
    assert run.worker.acts == ["click_element"]


def test_a_yes_from_the_browser_is_refused(tmp_path):
    run = Run(tmp_path)
    run.say("click four", source="ipc")
    out = run.say("yes", source="ipc")
    assert out["status"] == "CONFIRMATION_REFUSED" and out["stop_reason"] == "CONFIRM_REQUIRES_PUSH_TO_TALK"
    assert run.worker.acts == [] and run.runtime.pending is None
    assert run.say("yes")["status"] != "SESSION_ENDED" or run.worker.acts == []          # nothing left to confirm


@pytest.mark.parametrize("no", ["no", "No.", "nope", "cancel"])
def test_no_declines(tmp_path, no):
    run = Run(tmp_path)
    run.say("click four")
    assert run.say(no)["status"] == "CONFIRMATION_DECLINED" and run.worker.acts == []


def test_a_late_yes_does_nothing(tmp_path):
    run = Run(tmp_path)
    run.say("click four")
    run.clock.advance(CONFIRM_TTL_S + 0.1)
    assert run.say("yes")["status"] == "CONFIRMATION_EXPIRED" and run.worker.acts == []


def test_any_other_command_drops_the_proposal(tmp_path):
    run = Run(tmp_path)
    run.say("click four")
    run.say("click add")
    assert run.worker.acts == ["click_element"] and run.runtime.pending is None
    run.say("yes")
    assert run.worker.acts == ["click_element"]                                        # the "four" never clicked


def test_a_yes_with_nothing_proposed_does_not_act(tmp_path):
    run = Run(tmp_path)
    run.say("yes")
    assert run.worker.acts == []


def test_the_confirmed_control_must_still_be_there(tmp_path):
    run = Run(tmp_path)
    run.say("click four")
    run.world.targets = tuple(t for t in PAD if t["label"] != "four")
    out = run.say("yes")
    assert run.worker.acts == [] and "CONFIRMED_TARGET_GONE" in str(out.get("stop_reason"))
    assert run.rows()[-1][2].endswith("CONFIRMED_TARGET_GONE")


def test_a_number_on_its_own_never_acts_without_a_yes(tmp_path):
    run = Run(tmp_path)
    for utterance in ("click four", "click 4", "click for", "click fire", "click ate", "click to", "click multiple"):
        run.say(utterance)
    assert run.worker.acts == []


# --- the signed service passes the origin and speaks the question ---

def test_the_service_passes_push_to_talk_and_speaks_the_proposal(monkeypatch):
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.start_runtime = lambda: None
    svc.runtime = type("R", (), {"identity": lambda self: (True, [])})()
    seen = []

    def handle(transcript, source="ipc"):
        seen.append(source)
        return {"status": "SESSION_ENDED", "final_state": "ASKING", "ask_reason": "CONFIRM_TARGET",
                "confirm_question": "Did you mean four?"}
    monkeypatch.setattr("services.computer_control_router.handle", handle)
    svc.handle_message(json.dumps({"op": "START", "session_id": "s"}).encode(), True)
    reply = svc.handle_message(json.dumps({"op": "COMMAND", "session_id": "s", "transcript": "click for"}).encode(),
                               True, source="ptt")[0]
    assert seen == ["ptt"] and reply["status"] == "ASKING" and reply["ask_reason"] == "Did you mean four?"


@pytest.mark.parametrize("status, words", [("CONFIRMATION_DECLINED", "did nothing"),
                                           ("CONFIRMATION_REFUSED", "push-to-talk"),
                                           ("CONFIRMATION_EXPIRED", "expired")])
def test_confirmation_replies(status, words):
    assert words in router.reply_for({"status": status})
