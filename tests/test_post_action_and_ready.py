"""
DECISIONS.md #58, from the F7 live run (rows 1381-1382, 12:20-12:21): (1) a look after an executor-VERIFIED action
with no goal check that cannot settle ends DONE_VERIFIED ("Done.", `3 POST_ACTION_NOT_SETTLED`), with no FAILED
row; (2) the ready sound plays only after Evie's spoken reply has finished, and every key event logs
`PTT_DOWN action=<A>` / `PTT_UP action=<A>` (codes only). Fakes only.
"""
import re

import pytest

import test_computer_control_session_integration as integ
from services import computer_control_router as router
from services.computer_control.models import SettleStatus
from services.stt import voice_input
from services.stt.ptt import PushToTalk
from test_propose_and_confirm import PAD, Run, button
from test_stt import Clock, FakeEngine, FakeFeedback, FakeMic

SEND_PAD = PAD + (button("Send"),)


def no_quick_look(run):
    """#60 first takes one quick look (no settle wait); make it fail so the #58 fallback (a settled look that never
    settles) is what these tests exercise."""
    from services.computer_control.observer import ObserveResult
    observe = run.worker.observe

    def wrapped(**kw):
        if kw.get("settle") is False:
            return ObserveResult(status="ERROR", reason="TEST_NO_QUICK_LOOK")
        return observe(**kw)
    run.worker.observe = wrapped


def unsettled_after_an_action(monkeypatch, run, quick_look=False):
    """Every look after the first action is unsettled (Mail's viewer after Send closed the compose window)."""
    original = integ.World.observe

    def observe(self, bundle_id):
        result = original(self, bundle_id)
        if run.worker.acts:
            o = result.observation
            result = result.model_copy(update={"observation": o.model_copy(
                update={"settle": o.settle.model_copy(update={"status": SettleStatus.UNABLE_TO_DETERMINE})})})
        return result
    monkeypatch.setattr(integ.World, "observe", observe)
    if not quick_look:
        no_quick_look(run)


# --- 1. a verified action is not undone by an unsettled look after it ---

def test_a_confirmed_send_then_an_unsettled_window_is_done(tmp_path, monkeypatch, capsys):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_after_an_action(monkeypatch, run)
    run.say("click send")
    out = run.say("yes")
    assert run.worker.acts == ["click_element"]
    assert out["final_state"] == "DONE_VERIFIED" and out["stop_reason"] == "DONE_VERIFIED_POST_ACTION_NOT_SETTLED"
    assert router.reply_for(out) == "Done."
    assert "3 POST_ACTION_NOT_SETTLED" in capsys.readouterr().out.splitlines()


def test_no_failed_row_follows_the_verified_action(tmp_path, monkeypatch):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_after_an_action(monkeypatch, run)
    run.say("click send")
    run.say("yes")
    rows = run.rows()
    assert rows[-1][:2] == ("click_element", "SUCCESS")
    assert not any(r[1] == "FAILED" for r in rows) and not any(r[2] == "OBSERVATION_NOT_SETTLED" for r in rows)


def test_a_plain_click_then_an_unsettled_window_is_done(tmp_path, monkeypatch):
    run = Run(tmp_path)
    unsettled_after_an_action(monkeypatch, run)
    out = run.say("click add")
    assert run.worker.acts == ["click_element"] and out["final_state"] == "DONE_VERIFIED"
    assert router.reply_for(out) == "Done." and [r[1] for r in run.rows()] == ["SUCCESS"]


def test_nothing_is_acted_on_the_unsettled_look(tmp_path, monkeypatch):
    run = Run(tmp_path)
    unsettled_after_an_action(monkeypatch, run)
    run.say("click add")
    assert run.worker.acts == ["click_element"]


def test_an_unsettled_window_before_any_action_still_fails_with_a_row(tmp_path, monkeypatch, capsys):
    original = integ.World.observe

    def observe(self, bundle_id):
        result = original(self, bundle_id)
        if self.n >= 2:
            o = result.observation
            result = result.model_copy(update={"observation": o.model_copy(
                update={"settle": o.settle.model_copy(update={"status": SettleStatus.GROWING})})})
        return result
    monkeypatch.setattr(integ.World, "observe", observe)
    run = Run(tmp_path, targets=SEND_PAD)
    out = run.say("click send")
    assert out["stop_reason"] == "OBSERVATION_NOT_SETTLED" and run.rows() == [(None, "FAILED", "OBSERVATION_NOT_SETTLED")]
    assert "3 POST_ACTION_NOT_SETTLED" not in capsys.readouterr().out


def test_an_action_with_a_goal_check_still_fails_when_unsettled(tmp_path, monkeypatch):
    """The goal (e.g. an app frontmost) needs a settled look to be verified, so #58 does not apply."""
    run = Run(tmp_path)
    unsettled_after_an_action(monkeypatch, run)
    act = run.worker.act

    def act_with_goal(request, **kw):
        run.runtime.slot.current.goal_check = object()        # set before the action's flag is computed
        return act(request, **kw)
    run.worker.act = act_with_goal
    out = run.say("click add")
    assert out["stop_reason"] == "OBSERVATION_NOT_SETTLED"
    assert [r[1:] for r in run.rows()] == [("SUCCESS", None), ("FAILED", "OBSERVATION_NOT_SETTLED")]


# --- 2. key events are logged; ready waits for the spoken reply ---

def make(reply=None, busy=lambda: False, mode="hold", events=None):
    events = [] if events is None else events
    fb = FakeFeedback()
    fb.sound = lambda name: events.append(("sound", name)) or fb.sounds.append(name)
    fb.wait = lambda handle, timeout=15.0: events.append(("waited", handle))
    vi = voice_input.VoiceInput(FakeEngine(text="click zqxjv"), FakeMic(), PushToTalk(mode),
                                run_command=lambda t: reply or {"status": "OK"}, is_busy=busy, feedback=fb,
                                clock=Clock(), emit=events.append, spawn=lambda fn: fn())
    vi._open = True
    return vi, fb, events


def keys(events):
    return [e for e in events if isinstance(e, str) and e.startswith("PTT_")]


def test_a_press_logs_down_start_and_up_end():
    vi, _, events = make()
    vi.key_down(); vi.key_up()
    assert keys(events) == ["PTT_DOWN action=START", "PTT_UP action=END"]


def test_a_busy_press_logs_busy_then_none():
    vi, fb, events = make(busy=lambda: True)
    vi.key_down(); vi.key_up()
    assert keys(events) == ["PTT_DOWN action=BUSY", "PTT_UP action=NONE"] and fb.sounds == ["busy"]


def test_key_repeat_while_holding_logs_none():
    vi, _, events = make()
    vi.key_down()
    vi.key_down()
    assert keys(events) == ["PTT_DOWN action=START", "PTT_DOWN action=NONE"]


def test_toggle_mode_logs_both_presses():
    vi, _, events = make(mode="toggle")
    vi.key_down(); vi.key_up(); vi.key_down(); vi.key_up()
    assert keys(events) == ["PTT_DOWN action=START", "PTT_UP action=NONE", "PTT_DOWN action=END", "PTT_UP action=NONE"]


def test_no_open_session_logs_no_key_events():
    vi, _, events = make()
    vi._open = False
    vi.key_down(); vi.key_up()
    assert keys(events) == []


def test_key_lines_are_codes_only():
    vi, _, events = make()
    vi.key_down(); vi.key_up()
    assert all(re.fullmatch(r"PTT_(DOWN|UP) action=(START|END|BUSY|NONE)", line) for line in keys(events))
    assert not any("zqxjv" in e for e in events if isinstance(e, str))


@pytest.mark.parametrize("reply", [{"status": "ERROR", "error": "Okay, I did nothing."},
                                   {"status": "CLARIFICATION_NEEDED", "ask_reason": "Which one do you mean?"}])
def test_ready_plays_only_after_the_spoken_reply_finishes(reply):
    vi, fb, events = make(reply=reply)
    vi.key_down(); vi.key_up()
    tail = [e for e in events if isinstance(e, tuple) and e[0] in ("waited", "sound") and e[1] != "end"][-2:]
    assert tail == [("waited", "handle-1"), ("sound", "ready")]


def test_a_silent_success_does_not_wait():
    vi, fb, events = make(reply={"status": "OK"})
    vi.key_down(); vi.key_up()
    assert not any(e[0] == "waited" for e in events if isinstance(e, tuple)) and fb.sounds[-2:] == ["done", "ready"]


def test_the_command_lock_is_free_while_the_reply_plays():
    vi, fb, events = make(reply={"status": "ERROR", "error": "Okay, I did nothing."})
    seen = []
    fb.wait = lambda handle, timeout=15.0: seen.append(vi._processing)
    vi.key_down(); vi.key_up()
    assert seen == [False]


def test_a_press_during_the_reply_is_taken_and_no_ready_sound_interrupts_it():
    vi, fb, events = make(reply={"status": "ERROR", "error": "Okay, I did nothing."})
    fb.wait = lambda handle, timeout=15.0: vi.key_down()   # the user presses while Evie is still speaking
    vi.key_down(); vi.key_up()
    assert keys(events)[-1] == "PTT_DOWN action=START" and vi.ptt.capturing
    assert fb.sounds.count("start") == 2 and "ready" not in fb.sounds


# --- DECISIONS.md #59: push-to-talk speaks "Done." after the #58 outcome (it played only the done sound) ---

def _service_reply(monkeypatch, summary):
    import json
    from test_stt import service, start
    svc, _ = service(monkeypatch)
    start(svc)
    monkeypatch.setattr("services.computer_control_router.handle", lambda t, source="ipc": summary)
    return svc.handle_message(json.dumps({"op": "COMMAND", "session_id": "sess", "transcript": "yes"}).encode(),
                              True, source="ptt")[0]


def test_the_service_asks_push_to_talk_to_say_done_after_a_post_action_wait(tmp_path, monkeypatch):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_after_an_action(monkeypatch, run)
    run.say("click send")
    summary = run.say("yes")                                 # the real runtime summary of the #58 outcome
    reply = _service_reply(monkeypatch, summary)
    assert reply["status"] == "OK" and reply["say"] == "Done."


def test_an_ordinary_success_is_still_the_done_sound_only(tmp_path, monkeypatch):
    run = Run(tmp_path)
    summary = run.say("click add")
    assert summary["final_state"] in ("DONE_VERIFIED", "DONE_UNVERIFIED")
    reply = _service_reply(monkeypatch, summary)
    assert reply["status"] == "OK" and "say" not in reply


def test_push_to_talk_speaks_the_services_say_then_ready():
    vi, fb, events = make(reply={"status": "OK", "say": "Done."})
    vi.key_down(); vi.key_up()
    assert fb.spoken == ["Done."] and fb.sounds[-2:] == ["done", "ready"]
    tail = [e for e in events if isinstance(e, tuple) and e[0] in ("waited", "sound") and e[1] != "end"][-3:]
    assert tail == [("sound", "done"), ("waited", "handle-1"), ("sound", "ready")]

