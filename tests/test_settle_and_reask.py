"""
DECISIONS.md #55, from the live F7 run in Mail (row 1375): (1) a risk question (#54) re-asks "Please say yes or no"
on a non-answer and keeps its window; answers may start with yes/no; (2) every observation logs elapsed_ms and
settled= (codes only); (3) a "working" sound after 2 s; (4) re-observing for a settled UI stops after 8 s in total;
(5) OBSERVATION_NOT_SETTLED writes an audit row. Fakes only.
"""
import re

import pytest

import test_computer_control_session_integration as integ
from services import computer_control_router as router
from services.computer_control import orchestrator as orch
from services.computer_control.models import SettleStatus
from services.computer_control_router import CONFIRM_TTL_S, confirmation_answer
from services.stt import voice_input
from services.stt.feedback import SOUNDS
from services.stt.ptt import PushToTalk
from test_propose_and_confirm import PAD, Run, button
from test_stt import FakeEngine, FakeFeedback, FakeMic

SEND_PAD = PAD + (button("Send"),)


# --- 1. a risk question re-asks on a non-answer; answers may start with yes/no ---

@pytest.mark.parametrize("said, answer", [
    ("yes", "yes"), ("yes please", "yes"), ("yes send it", "yes"), ("yeah go ahead", "yes"), ("yep do it", "yes"),
    ("no", "no"), ("no don't send", "no"), ("nope not now", "no"), ("cancel that", "no"), ("no thanks", "no"),
    ("yes don't send", None), ("yes wait", None), ("yes no", None), ("send it", None), ("click send", None),
    ("click yes", None), ("okay", None), ("", None), ("yesterday", None), ("nobody", None),
])
def test_leading_answers(said, answer):
    assert confirmation_answer(said, leading=True) == answer


def test_without_leading_only_the_exact_phrases_answer():
    assert confirmation_answer("yes send it", leading=False) is None
    assert confirmation_answer("yes please", leading=False) == "yes"


@pytest.mark.parametrize("heard", ["Send it.", "Click send.", "Click yes.", "Okay."])
def test_a_non_answer_to_a_risk_question_reasks_and_keeps_it(tmp_path, heard):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    pending = run.runtime.pending
    out = run.say(heard)
    assert out["status"] == "CONFIRMATION_REPEAT" and router.reply_for(out) == "Please say yes or no."
    assert run.runtime.pending == pending and run.worker.acts == [] and run.world.n == 2   # nothing observed
    run.say("yes")
    assert run.worker.acts == ["click_element"]


def test_the_reask_does_not_extend_the_window(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.clock.advance(10)
    run.say("send it")
    run.clock.advance(CONFIRM_TTL_S - 10 + 0.1)
    assert run.say("yes")["status"] == "CONFIRMATION_EXPIRED" and run.worker.acts == []


def test_a_non_answer_after_the_window_runs_as_a_command(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.clock.advance(CONFIRM_TTL_S + 1)
    run.say("click add")
    assert run.worker.acts == ["click_element"] and run.runtime.pending is None


@pytest.mark.parametrize("heard, acts", [("Yes, send it.", ["click_element"]), ("Yeah, go ahead.", ["click_element"]),
                                         ("No, don't send.", []), ("Yes, don't send.", [])])
def test_answers_that_start_with_yes_or_no(tmp_path, heard, acts):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.say(heard)
    assert run.worker.acts == acts


def test_a_leading_yes_from_the_browser_is_still_refused(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send", source="ipc")
    assert run.say("Yes, send it.", source="ipc")["status"] == "CONFIRMATION_REFUSED" and run.worker.acts == []


def test_a_target_proposal_keeps_the_50_rule(tmp_path):
    run = Run(tmp_path)
    run.say("click four")                              # #50 proposal, not a #54 risk question
    run.say("click add")                               # any other utterance drops it and runs
    assert run.runtime.pending is None and run.worker.acts == ["click_element"]
    run2 = Run(tmp_path)
    run2.say("click four")
    run2.say("yes, four")                              # leading answers are for risk questions only
    assert run2.worker.acts == [] and run2.runtime.pending is None


# --- 2. every observation is timed (codes only) ---

def test_every_observation_logs_elapsed_ms_and_settled(tmp_path, capsys):
    run = Run(tmp_path)
    run.say("click add")
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("3 OBSERVE_TIMING")]
    assert len(lines) == run.world.n >= 2
    for line in lines:
        assert re.fullmatch(r"3 OBSERVE_TIMING elapsed_ms=\d+ settled=yes settle=settled settle_ms=\d+ targets=\d+ "
                            r"app=[A-Za-z0-9.-]+ windows=\d+ caps=(-|[a-z,]+)", line), line   # #57: windows, caps


def test_a_failed_observation_logs_its_code(tmp_path, capsys):
    run = Run(tmp_path)
    run.world.fail_observe_at = 2
    run.say("click add")
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("3 OBSERVE_TIMING")]
    assert re.fullmatch(r"3 OBSERVE_TIMING elapsed_ms=\d+ status=ERROR reason=AX_TIMEOUT", lines[-1]), lines


def test_the_timing_line_never_carries_a_label(tmp_path, capsys):
    run = Run(tmp_path, targets=PAD + (button("zqxjv secret"),))
    run.say("click add")
    assert "zqxjv" not in capsys.readouterr().out


# --- 3. the working sound ---

class ManualTimer:
    made = []

    def __init__(self, seconds, fn):
        self.seconds, self.fn, self.started, self.cancelled = seconds, fn, False, False
        ManualTimer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


def make_input(run_command):
    ManualTimer.made = []
    fb, lines = FakeFeedback(), []
    vi = voice_input.VoiceInput(FakeEngine(text="click add"), FakeMic(), PushToTalk(), run_command=run_command,
                                is_busy=lambda: False, feedback=fb, emit=lines.append, spawn=lambda fn: fn(),
                                timer=ManualTimer)
    vi._open = True
    return vi, fb, lines


def test_a_command_still_running_after_2_s_plays_the_working_sound():
    def slow(text):
        ManualTimer.made[-1].fn()                      # the 2 s timer fires while the command runs
        return {"status": "OK"}
    vi, fb, lines = make_input(slow)
    vi.key_down(); vi.key_up()
    timer = ManualTimer.made[-1]
    assert timer.seconds == voice_input.WORKING_AFTER_S == 2.0 and timer.started and timer.cancelled
    assert fb.sounds == ["start", "end", "working", "done", "ready"] and "WORKING" in lines


def test_a_fast_command_plays_no_working_sound():
    vi, fb, _ = make_input(lambda text: {"status": "OK"})
    vi.key_down(); vi.key_up()
    assert "working" not in fb.sounds and ManualTimer.made[-1].cancelled


def test_the_timer_is_cancelled_when_the_command_raises():
    def boom(text):
        raise RuntimeError("x")
    vi, _, _ = make_input(boom)
    vi.key_down()
    with pytest.raises(RuntimeError):
        vi.key_up()
    assert ManualTimer.made[-1].cancelled


def test_the_working_sound_is_distinct():
    assert SOUNDS["working"] not in (v for k, v in SOUNDS.items() if k != "working")


# --- 4 and 5. the settle cap and the audit row ---

def unsettled_world(monkeypatch, run, seconds_per_observe=0.0):
    original = integ.World.observe

    def observe(self, bundle_id):
        result = original(self, bundle_id)
        run.clock.advance(seconds_per_observe)
        if self.n >= 2:                                # the router's first look is fine; the session's never settle
            o = result.observation
            result = result.model_copy(update={"observation": o.model_copy(
                update={"settle": o.settle.model_copy(update={"status": SettleStatus.GROWING})})})
        return result
    monkeypatch.setattr(integ.World, "observe", observe)


def test_settling_stops_after_8_s_in_total(tmp_path, monkeypatch):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_world(monkeypatch, run, seconds_per_observe=5.0)
    out = run.say("click send")
    assert orch.SETTLE_CAP_S == 8.0
    assert run.world.n == 1 + 2                        # router look + 2 session looks (0 s, 5 s; 10 s >= 8 s stops)
    assert out["stop_reason"] == "OBSERVATION_NOT_SETTLED" and run.worker.acts == []


def test_without_the_cap_three_attempts_are_made(tmp_path, monkeypatch):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_world(monkeypatch, run, seconds_per_observe=1.0)
    run.say("click send")
    assert run.world.n == 1 + orch.MAX_OBSERVE_ATTEMPTS


def test_observation_not_settled_writes_one_audit_row(tmp_path, monkeypatch):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_world(monkeypatch, run)
    run.say("click send")
    assert run.rows() == [(None, "FAILED", "OBSERVATION_NOT_SETTLED")]


def test_the_reply_for_an_unsettled_window_is_unchanged(tmp_path, monkeypatch):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_world(monkeypatch, run)
    assert router.reply_for(run.say("click send")) == "I didn't do that."
