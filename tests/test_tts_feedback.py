"""
DECISIONS.md #51: spoken replies use an explicit voice (setting, default Samantha), a startup self-test catches an
empty voice (TTS_UNAVAILABLE -> a distinct question sound), SAY is logged without text, and the 15 s confirm window
starts when the question has finished playing. Fakes only: nothing is spoken or played.
"""
import json

import pytest

from services.computer_control import voice_automation_service as vas
from services.stt import feedback as fb_mod
from services.stt import settings, voice_input
from services.stt.feedback import SOUNDS, Feedback
from services.stt.ptt import PushToTalk
from services.computer_control_router import CONFIRM_TTL_S
from test_propose_and_confirm import Run
from test_stt import Clock, FakeEngine, FakeFeedback, FakeMic, service, start

SECRET = "Did you mean zqxjv-probe?"


class Proc:
    def __init__(self):
        self.waited = None

    def wait(self, timeout=None):
        self.waited = timeout


def feedback(render=lambda voice, phrase: 0.9, voice="Samantha"):
    spawned, lines = [], []

    def run(argv):
        spawned.append(list(argv))
        return Proc()
    return Feedback(run=run, voice=voice, emit=lines.append, render=render), spawned, lines


# --- 1. an explicit voice, from the settings ---

def test_say_uses_the_configured_voice_and_logs_only_SAY():
    f, spawned, lines = feedback()
    handle = f.say(SECRET)
    assert spawned == [["/usr/bin/say", "-v", "Samantha", SECRET]] and lines == ["SAY"] and handle is not None
    f2, spawned2, _ = feedback(voice="Daniel")
    f2.say("x")
    assert spawned2[0][:3] == ["/usr/bin/say", "-v", "Daniel"]


def test_the_default_voice_is_samantha():
    assert settings.VoiceSettings().tts_voice == "Samantha" == fb_mod.DEFAULT_VOICE


@pytest.mark.parametrize("content, voice, code", [
    ('{"speech_input": "whisper"}', "Samantha", None),
    ('{"speech_input": "whisper", "tts_voice": "Daniel"}', "Daniel", None),
    ('{"speech_input": "whisper", "tts_voice": "-o /tmp/x"}', "Samantha", "VOICE_SETTINGS_INVALID"),
    ('{"speech_input": "whisper", "tts_voice": "../evil"}', "Samantha", "VOICE_SETTINGS_INVALID"),
    ('{"speech_input": "whisper", "tts_voice": 7}', "Samantha", "VOICE_SETTINGS_INVALID"),
])
def test_tts_voice_setting(tmp_path, content, voice, code):
    path = tmp_path / "voice_settings.json"
    path.write_text(content)
    s = settings.load(str(path))
    assert (s.tts_voice, s.code) == (voice, code)


def test_the_service_builds_feedback_with_the_setting_and_the_window_callback(monkeypatch, tmp_path):
    made = {}

    class SpyFeedback(FakeFeedback):
        def __init__(self, voice):
            super().__init__()
            made["voice"] = voice
    monkeypatch.setattr(fb_mod, "Feedback", SpyFeedback)
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.engine = FakeEngine()
    from services.stt import capture
    monkeypatch.setattr(capture, "SessionMic", lambda: FakeMic())
    vi = vas._make_voice_input(svc, settings.VoiceSettings("whisper", "hold", None, "Daniel"))
    assert made["voice"] == "Daniel" and vi._on_question_spoken == svc.confirm_question_spoken


# --- 2. the startup self-test ---

def test_a_rendered_phrase_passes_the_self_test():
    f, _, lines = feedback(render=lambda voice, phrase: 0.955)
    assert f.self_test() and f.tts_ok and lines == ["TTS OK voice=Samantha ms=955"]


@pytest.mark.parametrize("render", [lambda v, p: 0.005, lambda v, p: 0.0, lambda v, p: (_ for _ in ()).throw(OSError())])
def test_an_empty_or_failed_render_is_tts_unavailable(render):
    f, _, lines = feedback(render=render)
    assert not f.self_test() and not f.tts_ok and lines[0].startswith("TTS TTS_UNAVAILABLE voice=Samantha")


def test_unavailable_speech_plays_the_question_sound_instead_of_silence():
    f, spawned, lines = feedback(render=lambda v, p: 0.005)
    f.self_test()
    f.say(SECRET, question=True)
    f.say("That did not work.")
    assert spawned == [["/usr/bin/afplay", SOUNDS["question"]], ["/usr/bin/afplay", SOUNDS["refused"]]]
    assert lines[1:] == ["SAY_SKIPPED TTS_UNAVAILABLE"] * 2
    assert SOUNDS["question"] not in (SOUNDS[k] for k in SOUNDS if k != "question")    # distinct


def test_the_session_runs_the_self_test_when_it_opens():
    fake = FakeFeedback()
    vi = voice_input.VoiceInput(FakeEngine(), FakeMic(), PushToTalk(), run_command=lambda t: {},
                                is_busy=lambda: False, feedback=fake, emit=lambda line: None)
    vi.open()
    vi.close()
    assert fake.tested == 1


# --- 3. SAY carries no text ---

def test_status_lines_never_carry_the_spoken_text():
    f, _, lines = feedback()
    f.self_test()
    f.say(SECRET, question=True)
    assert all("zqxjv" not in line for line in lines) and "SAY" in lines


# --- 4. the confirm window starts when playback ends ---

def make(reply, events):
    fake = FakeFeedback()
    fake.wait = lambda handle, timeout=15.0: events.append(("waited", handle))
    vi = voice_input.VoiceInput(FakeEngine(text="click for"), FakeMic(), PushToTalk(), run_command=lambda t: reply,
                                is_busy=lambda: False, feedback=fake, clock=Clock(), emit=events.append,
                                spawn=lambda fn: fn(), on_question_spoken=lambda: events.append("window"))
    vi._open = True
    return vi, fake


def test_a_confirm_question_waits_for_playback_then_starts_the_window():
    events = []
    vi, fake = make({"status": "ASKING", "ask_reason": "Did you mean four?", "confirm_pending": True}, events)
    vi.key_down(); vi.key_up()
    assert fake.spoken == ["Did you mean four?"]
    tail = [e for e in events if e in ("SAY_END", "window") or isinstance(e, tuple)]
    assert tail == [("waited", "handle-1"), "SAY_END", "window"]


def test_other_questions_do_not_start_a_window():
    """#58 (was test_other_questions_do_not_wait_or_start_a_window): other questions still start no window and no
    SAY_END, but the ready sound now waits for them to finish playing (one wait, after the command lock is freed)."""
    events = []
    vi, fake = make({"status": "ASKING", "ask_reason": "Which one do you mean?"}, events)
    vi.key_down(); vi.key_up()
    assert "window" not in events and "SAY_END" not in events
    assert [e for e in events if isinstance(e, tuple)] == [("waited", "handle-1")]
    assert fake.sounds[-1] == "ready" and not vi._processing


def test_the_service_flags_confirm_questions_and_starts_the_window(monkeypatch):
    svc, _ = service(monkeypatch)
    start(svc)
    monkeypatch.setattr("services.computer_control_router.handle", lambda t, source="ipc": {
        "status": "SESSION_ENDED", "final_state": "ASKING", "ask_reason": "CONFIRM_TARGET",
        "confirm_question": "Did you mean four?"})
    reply = svc.handle_message(json.dumps({"op": "COMMAND", "session_id": "sess", "transcript": "click for"}).encode(),
                               True, source="ptt")[0]
    assert reply["confirm_pending"] is True
    called = []
    svc.runtime = type("R", (), {"start_confirm_window": lambda self: called.append(1)})()
    svc.confirm_question_spoken()
    assert called == [1]


def test_the_window_counts_from_the_end_of_playback(tmp_path):
    run = Run(tmp_path)
    run.say("click four")
    run.clock.advance(CONFIRM_TTL_S - 1)              # a long question plays ...
    run.runtime.start_confirm_window()                # ... and ends: the 15 s start now
    run.clock.advance(CONFIRM_TTL_S - 1)
    run.say("yes")
    assert run.worker.acts == ["click_element"]


def test_without_the_playback_signal_the_window_counts_from_the_question(tmp_path):
    run = Run(tmp_path)
    run.say("click four")
    run.clock.advance(CONFIRM_TTL_S + 0.1)
    assert run.say("yes")["status"] == "CONFIRMATION_EXPIRED" and run.worker.acts == []


def test_starting_a_window_with_nothing_pending_is_harmless(tmp_path):
    run = Run(tmp_path)
    run.runtime.start_confirm_window()
    assert run.runtime.pending is None
