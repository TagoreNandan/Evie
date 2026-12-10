"""
DECISIONS.md #56: the on-screen transcript panel for push-to-talk. The service ran inside Evie.app without
native_ui.py, so every overlay call failed silently. Now the panel shows "Listening...", "Transcribing...", then the
words heard; it is bundled, never logs what it shows, and can never break a command. Fakes only (no AppKit window).
"""
import sys
import types
from pathlib import Path

import pytest

from services.stt import panel as P
from services.stt import voice_input
from services.stt.ptt import PushToTalk
from test_stt import Clock, FakeEngine, FakeFeedback, FakeMic

ROOT = Path(__file__).resolve().parents[1]


class FakePanel:
    def __init__(self):
        self.calls = []

    def idle(self, text):
        self.calls.append(("idle", text))

    def show(self, text):
        self.calls.append(("show", text))

    def clear_after(self, seconds):
        self.calls.append(("clear_after", seconds))

    def hide(self):
        self.calls.append(("hide",))


class BrokenPanel:
    def __getattr__(self, name):
        def boom(*args):
            raise RuntimeError("panel down")
        return boom


def make(text="Click send.", code=None, reply=None, mode="hold", panel=None, busy=lambda: False):
    commands, lines, fb = [], [], FakeFeedback()
    panel = panel if panel is not None else FakePanel()
    vi = voice_input.VoiceInput(
        FakeEngine(text, code), FakeMic(), PushToTalk(mode),
        run_command=lambda t: commands.append(t) or (reply or {"status": "OK"}), is_busy=busy,
        feedback=fb, clock=Clock(), emit=lines.append, spawn=lambda fn: fn(), panel=panel)
    vi._open = True
    return vi, panel, commands, fb, lines


# --- the push-to-talk sequence on screen ---

def test_a_press_shows_listening_then_transcribing_then_the_words():
    vi, panel, commands, _, _ = make()
    vi.key_down()
    assert panel.calls == [("show", P.LISTENING)]
    vi.key_up()
    assert panel.calls == [("show", P.LISTENING), ("show", P.TRANSCRIBING), ("show", "Click send."),
                           ("clear_after", P.CLEAR_AFTER_S)]
    assert commands == ["Click send."]


def test_the_words_are_shown_before_the_command_runs():
    seen = []
    vi, panel, _, _, _ = make()
    vi._run_command = lambda t: seen.append(list(panel.calls)) or {"status": "OK"}
    vi.key_down(); vi.key_up()
    assert seen[0][-1] == ("show", "Click send.")


def test_nothing_heard_shows_a_fixed_line_never_text():
    vi, panel, commands, fb, _ = make(code="STT_NO_SPEECH")
    vi.key_down(); vi.key_up()
    assert ("show", P.NOT_HEARD) in panel.calls and commands == [] and fb.sounds[-1] == "refused"
    assert panel.calls[-1] == ("clear_after", P.CLEAR_AFTER_S)


def test_a_question_is_spoken_and_the_panel_clears_after():
    vi, panel, _, fb, _ = make(reply={"status": "ASKING", "ask_reason": "Do you want me to click Send?",
                                      "confirm_pending": True})
    vi.key_down(); vi.key_up()
    assert fb.spoken == ["Do you want me to click Send?"] and panel.calls[-1] == ("clear_after", P.CLEAR_AFTER_S)


def test_dictation_shows_the_words_then_is_refused():
    vi, panel, commands, _, _ = make(text="Type hello there.")
    vi.key_down(); vi.key_up()
    assert ("show", "Type hello there.") in panel.calls and commands == []


def test_a_busy_press_does_not_touch_the_panel():
    vi, panel, _, fb, _ = make(busy=lambda: True)
    vi.key_down()
    assert panel.calls == [] and fb.sounds == ["busy"]


def test_key_events_with_no_open_session_do_not_touch_the_panel():
    vi, panel, _, _, _ = make()
    vi._open = False
    vi.key_down(); vi.key_up()
    assert panel.calls == []


def test_the_clear_runs_even_when_the_command_raises():
    vi, panel, _, _, _ = make()
    vi._run_command = lambda t: (_ for _ in ()).throw(RuntimeError("x"))
    vi.key_down()
    with pytest.raises(RuntimeError):
        vi.key_up()
    assert panel.calls[-1] == ("clear_after", P.CLEAR_AFTER_S)


# --- session lifetime ---

@pytest.mark.parametrize("mode, text", [("hold", "Hold Control+Option+E to talk"),
                                        ("toggle", "Press Control+Option+E to talk")])
def test_opening_a_session_shows_how_to_talk(mode, text):
    panel = FakePanel()
    vi = voice_input.VoiceInput(FakeEngine(), FakeMic(), PushToTalk(mode), run_command=lambda t: {},
                                is_busy=lambda: False, feedback=FakeFeedback(), emit=lambda l: None, panel=panel)
    assert vi.open() is None
    vi.close()
    assert panel.calls == [("idle", text), ("hide",)]


def test_a_session_that_fails_to_open_shows_nothing():
    panel = FakePanel()
    vi = voice_input.VoiceInput(FakeEngine(load_code="STT_MODEL_MISSING"), FakeMic(), PushToTalk("hold"),
                                run_command=lambda t: {}, is_busy=lambda: False, feedback=FakeFeedback(),
                                emit=lambda l: None, panel=panel)
    assert vi.open() == "STT_MODEL_MISSING" and panel.calls == []


def test_without_a_panel_voice_input_still_works():
    commands = []
    vi = voice_input.VoiceInput(FakeEngine(), FakeMic(), PushToTalk("hold"),
                                run_command=lambda t: commands.append(t) or {"status": "OK"}, is_busy=lambda: False,
                                feedback=FakeFeedback(), clock=Clock(), emit=lambda l: None, spawn=lambda fn: fn())
    vi._open = True
    vi.key_down(); vi.key_up()
    assert commands == ["Click one."] and isinstance(vi.panel, P.NullPanel)


def test_the_service_gives_push_to_talk_the_native_panel(monkeypatch):
    from services.computer_control import voice_automation_service as vas
    from services.stt import settings as voice_settings
    service = types.SimpleNamespace(engine=object(), active_session_id="s1", run_voice_command=None,
                                    _command_lock=types.SimpleNamespace(locked=lambda: False),
                                    confirm_question_spoken=lambda: None)
    monkeypatch.setattr("services.stt.capture.SessionMic", lambda: FakeMic())
    vi = vas._make_voice_input(service, voice_settings.VoiceSettings(speech_input="whisper", ptt_mode="hold"))
    assert isinstance(vi.panel, P.NativePanel)


# --- a broken panel never breaks a command, and logs a code only ---

def test_a_panel_that_raises_never_breaks_the_command():
    vi, _, commands, fb, _ = make(panel=P.NativePanel(emit=lambda l: None, loader=BrokenPanel))
    vi.key_down(); vi.key_up()
    assert commands == ["Click send."] and fb.sounds == ["start", "end", "done", "ready"]


def test_an_unimportable_panel_logs_one_code_and_goes_quiet():
    lines, tries = [], []

    def loader():
        tries.append(1)
        raise ModuleNotFoundError("No module named 'native_ui'")
    panel = P.NativePanel(emit=lines.append, loader=loader)
    for text in ("Listening...", "secret words zqx", "more"):
        panel.show(text)
    panel.hide()
    assert lines == ["PANEL_UNAVAILABLE ModuleNotFoundError"] and tries == [1]


def test_the_shown_text_is_never_logged(capsys):
    shown = []
    ui = types.SimpleNamespace(update_transcript=shown.append, set_idle=shown.append,
                               schedule_auto_clear=lambda s: None, hide_overlay=lambda: None)
    vi, _, _, _, lines = make(text="Click zqxjv secret.", panel=P.NativePanel(emit=print, loader=lambda: ui))
    vi.key_down(); vi.key_up()
    assert "Click zqxjv secret." in shown
    assert not any("zqxjv" in l for l in lines) and "zqxjv" not in capsys.readouterr().out


def test_the_native_panel_forwards_each_call():
    calls = []
    ui = types.SimpleNamespace(update_transcript=lambda t: calls.append(("update_transcript", t)),
                               set_idle=lambda t: calls.append(("set_idle", t)),
                               schedule_auto_clear=lambda s: calls.append(("schedule_auto_clear", s)),
                               hide_overlay=lambda: calls.append(("hide_overlay",)))
    panel = P.NativePanel(emit=lambda l: None, loader=lambda: ui)
    panel.idle("a"); panel.show("b"); panel.clear_after(3.0); panel.hide()
    assert calls == [("set_idle", "a"), ("update_transcript", "b"), ("schedule_auto_clear", 3.0), ("hide_overlay",)]


def test_the_native_panel_imports_native_ui_lazily(monkeypatch):
    fake = types.SimpleNamespace(update_transcript=lambda t: None)
    monkeypatch.setitem(sys.modules, "native_ui", fake)
    panel = P.NativePanel(emit=lambda l: None)
    assert panel._ui is None
    panel.show("x")
    assert panel._ui is fake


# --- native_ui and the bundle ---

def test_native_ui_set_idle_queues_an_idle_message(monkeypatch):
    import native_ui
    sent = []
    monkeypatch.setattr(native_ui, "_ensure_process_running", lambda: None)
    monkeypatch.setattr(native_ui, "_OVERLAY_QUEUE", types.SimpleNamespace(put=sent.append))
    native_ui.set_idle("Hold Control+Option+E to talk")
    assert sent == [{"action": "IDLE", "text": "Hold Control+Option+E to talk"}]


def test_native_ui_resets_to_the_idle_text_and_survives_a_skipped_init():
    src = (ROOT / "native_ui.py").read_text()
    assert 'elif action == "IDLE":' in src
    assert 'label.setStringValue_(getattr(self, "idle", IDLE_TEXT))' in src
    assert 'label.setStringValue_("Evie Voice Listening...")' not in src


def test_the_app_bundle_includes_native_ui():
    src = (ROOT / "packaging/macos/build_evie_app.sh").read_text()
    line = next(l for l in src.splitlines() if l.startswith("for m in ") and "keyring_utils" in l)
    assert "native_ui" in line.rstrip("; do").split()
    assert 'cp "$REPO/$m.py" "$STAGE/Contents/Resources/python/"' in src


def test_native_ui_is_a_top_level_module_the_bundle_can_import():
    assert (ROOT / "native_ui.py").is_file()
    assert P.NativePanel._import.__code__.co_names.count("native_ui") >= 1
