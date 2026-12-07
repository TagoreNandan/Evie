"""
Whisper + push-to-talk in Evie (DECISIONS.md #29-#33). Fakes only: no microphone, no model, no hotkey.
The real-model regression run is marked `model` and excluded from the default suite.
"""
import ast
import json
import os
from pathlib import Path

import numpy as np
import pytest

from services.computer_control import voice_automation_service as vas
from services.stt import capture, config, guards, settings, voice_input
from services.stt.engine import WhisperEngine
from services.stt.ptt import Action, PushToTalk

ROOT = Path(__file__).resolve().parent.parent
SPIKE = ROOT / "spikes" / "stt"
TOKEN = "zqxjv-transcript-probe-5512"


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


def speech(seconds=1.0, quiet_s=0.5, seed=0):
    """Quiet noise, a loud burst, quiet noise: int16 at 16 kHz (what the trim sees)."""
    rng = np.random.default_rng(seed)
    quiet = lambda s: rng.normal(0, 30, int(s * config.SAMPLE_RATE))
    loud = rng.normal(0, 6000, int(seconds * config.SAMPLE_RATE))
    return np.clip(np.concatenate([quiet(quiet_s), loud, quiet(quiet_s)]), -32768, 32767).astype(np.int16)


# --- frozen config (ruling #21) ---

def test_config_is_the_frozen_ruling_21_config():
    frozen = json.loads((SPIKE / "frozen.json").read_text())
    assert (config.MODEL_SHA256, config.PROMPT_SHA256, config.USE_GPU, config.N_THREADS, config.LANGUAGE) == (
        frozen["model_sha256"], frozen["prompt_sha256"], frozen["use_gpu"], frozen["n_threads"], frozen["language"])
    assert config.MODEL_FILE == "ggml-small.bin" and ".en" not in config.MODEL_FILE
    assert (ROOT / "services/stt/prompt.txt").read_bytes() == (SPIKE / "prompt.txt").read_bytes()
    assert config.sha256(config.PROMPT_FILE) == config.PROMPT_SHA256
    from services.stt import trim
    t = frozen["trim"]
    assert (trim.FLOOR_PERCENTILE, trim.ABOVE_FLOOR_DB, trim.PRE_PAD, trim.POST_PAD) == (
        t["floor_percentile"], t["above_floor_db"], 16 * t["pre_pad_ms"], 16 * t["post_pad_ms"])


def test_decided_limits():
    assert (config.DECODE_TIMEOUT_S, config.MAX_UTTERANCE_S, config.MIN_UTTERANCE_S) == (2.0, 8.0, 0.2)


# --- guards (ruling #22) ---

@pytest.mark.parametrize("text, code", [
    ("Click one.", None), ("switch to Safari", None), ("type call mom, call mom", None),
    ("", "STT_NO_SPEECH"), ("   ", "STT_NO_SPEECH"), ("(microphone static)", "STT_NO_SPEECH"),
    ("[BLANK_AUDIO]", "STT_NO_SPEECH"), ("♪", "STT_NO_SPEECH"), ("...", "STT_NO_SPEECH"),
    ("Quit, note, quit.", "STT_REPEATED_VERB"), ("click click 1", "STT_REPEATED_VERB"),
])
def test_text_guards(text, code):
    assert guards.text_code(text) == code


def test_length_guards():
    sr = config.SAMPLE_RATE
    assert guards.audio_code(int(0.1 * sr)) == "STT_TOO_SHORT"
    assert guards.audio_code(int(1.0 * sr)) is None
    assert guards.audio_code(int(9.0 * sr)) == "STT_TOO_LONG"


# --- engine ---

class FakeModel:
    def __init__(self, text="Click one.", cost_s=0.3, clock=None, raises=None):
        self.text, self.cost_s, self.clock, self.raises, self.calls = text, cost_s, clock, raises, []

    def transcribe(self, audio, abort_callback=None):
        self.calls.append((len(audio), audio.dtype))
        if self.raises:
            raise self.raises
        self.clock.t += self.cost_s
        self.aborted = abort_callback()
        return [type("Seg", (), {"text": self.text})()]


def engine(model, clock, path_exists=True, digest=config.MODEL_SHA256, tmp_path=None):
    path = tmp_path / ("present" if path_exists else "absent") / "ggml-small.bin"
    path.parent.mkdir(exist_ok=True)
    if path_exists:
        path.write_bytes(b"x")
    e = WhisperEngine(model_factory=lambda p, prompt: model, clock=clock, model_path=str(path),
                      verify_hash=lambda p: digest)
    return e


def test_engine_refuses_until_loaded_and_on_a_bad_model(tmp_path):
    clock = Clock()
    assert engine(FakeModel(clock=clock), clock, tmp_path=tmp_path).transcribe(speech()).code == "STT_NOT_LOADED"
    assert engine(FakeModel(clock=clock), clock, path_exists=False, tmp_path=tmp_path).load() == "STT_MODEL_MISSING"
    assert engine(FakeModel(clock=clock), clock, digest="0" * 64, tmp_path=tmp_path).load() == \
        "STT_MODEL_HASH_MISMATCH"


def test_engine_transcribes_trimmed_float_audio(tmp_path):
    clock = Clock()
    model = FakeModel(clock=clock)
    e = engine(model, clock, tmp_path=tmp_path)
    assert e.load() is None
    r = e.transcribe(speech(seconds=1.0, quiet_s=2.0))
    assert (r.text, r.code, r.decode_ms) == ("Click one.", None, 300)
    n, dtype = model.calls[0]
    assert dtype == np.float32 and n < 2.0 * config.SAMPLE_RATE                     # trimmed from 5 s
    assert model.aborted is False


def test_engine_aborts_at_the_2_s_deadline_and_drops_the_text(tmp_path):
    clock = Clock()
    model = FakeModel(cost_s=3.7, clock=clock)                                       # the ruling #22 decode loop
    e = engine(model, clock, tmp_path=tmp_path)
    e.load()
    r = e.transcribe(speech())
    assert (r.text, r.code) == (None, "STT_TIMEOUT") and model.aborted is True


def test_engine_applies_text_and_length_guards(tmp_path):
    clock = Clock()
    e = engine(FakeModel(text="(microphone static)", clock=clock), clock, tmp_path=tmp_path)
    e.load()
    assert e.transcribe(speech()).code == "STT_NO_SPEECH"
    assert e.transcribe(np.zeros(1000, dtype=np.int16)).code == "STT_TOO_SHORT"
    e2 = engine(FakeModel(clock=clock, raises=RuntimeError("boom")), clock, tmp_path=tmp_path)
    e2.load()
    assert e2.transcribe(speech()).code == "STT_DECODE_FAILED:RuntimeError"


# --- push-to-talk modes (ruling #29) ---

def test_hold_starts_on_down_ends_on_up_and_ignores_key_repeat():
    p = PushToTalk("hold")
    assert p.key_down(0.0, busy=False) is Action.START
    assert p.key_down(0.2, busy=False) is Action.NONE
    assert p.key_up(1.0) is Action.END and not p.capturing


def test_toggle_starts_and_ends_on_presses_and_ignores_release():
    p = PushToTalk("toggle")
    assert p.key_down(0.0, busy=False) is Action.START
    assert p.key_up(0.1) is Action.NONE and p.capturing
    assert p.key_down(2.0, busy=False) is Action.END and not p.capturing


@pytest.mark.parametrize("mode", ["hold", "toggle"])
def test_both_modes_end_by_themselves_at_8_s(mode):
    p = PushToTalk(mode)
    p.key_down(10.0, busy=False)
    assert p.tick(17.9) is Action.NONE
    assert p.tick(18.0) is Action.END and not p.capturing
    assert p.key_up(18.5) is Action.NONE                                             # release after the cap


def test_a_press_while_busy_is_refused_and_dropped():
    p = PushToTalk("hold")
    assert p.key_down(0.0, busy=True) is Action.BUSY and not p.capturing
    assert p.key_up(0.5) is Action.NONE
    assert p.key_down(1.0, busy=False) is Action.START                              # nothing was queued


def test_unknown_mode_is_refused():
    with pytest.raises(ValueError):
        PushToTalk("always_on")


# --- settings ---

def test_settings_default_to_the_browser_and_hold(tmp_path):
    assert settings.load(str(tmp_path / "missing.json")) == settings.VoiceSettings("browser", "hold", None)


@pytest.mark.parametrize("content, expected", [
    ('{"speech_input": "whisper", "ptt_mode": "toggle"}', ("whisper", "toggle", None)),
    ('{"speech_input": "whisper"}', ("whisper", "hold", None)),
    ('{"speech_input": "cloud"}', ("browser", "hold", "VOICE_SETTINGS_INVALID")),
    ('{"ptt_mode": "always_on"}', ("browser", "hold", "VOICE_SETTINGS_INVALID")),
    ('not json', ("browser", "hold", "VOICE_SETTINGS_UNREADABLE")),
    ('[1, 2]', ("browser", "hold", "VOICE_SETTINGS_INVALID")),
])
def test_settings_file(tmp_path, content, expected):
    path = tmp_path / "voice_settings.json"
    path.write_text(content)
    s = settings.load(str(path))
    assert (s.speech_input, s.ptt_mode, s.code) == expected


# --- session microphone (ruling #30) ---

class FakeStream:
    def __init__(self, callback, fail=False):
        self.callback, self.fail, self.started, self.closed = callback, fail, False, False

    def start(self):
        if self.fail:
            raise PermissionError("mic denied")
        self.started = True

    def stop(self):
        pass

    def close(self):
        self.closed = True


def frame(value):
    return np.full(capture.FRAME, value, dtype=np.int16).tobytes()


def test_mic_keeps_a_300_ms_pre_roll_and_captures_until_end():
    streams = []
    mic = capture.SessionMic(lambda cb: streams.append(FakeStream(cb)) or streams[-1])
    assert mic.open() is None and mic.is_open and streams[0].started
    for i in range(20):
        streams[0].callback(frame(i))                                                # 600 ms before the press
    mic.begin()
    streams[0].callback(frame(99))
    audio = mic.end()
    assert len(audio) == 11 * capture.FRAME                                          # 10 pre-roll frames + 1
    assert audio[0] == 10 and audio[-1] == 99
    mic.close()
    assert streams[0].closed and not mic.is_open


def test_mic_caps_an_utterance_at_8_s_plus_pre_roll():
    streams = []
    mic = capture.SessionMic(lambda cb: streams.append(FakeStream(cb)) or streams[-1])
    mic.open()
    mic.begin()
    for _ in range(capture.MAX_FRAMES + 50):
        streams[0].callback(frame(1))
    assert len(mic.end()) == capture.MAX_FRAMES * capture.FRAME


def test_mic_open_failure_is_a_code():
    mic = capture.SessionMic(lambda cb: FakeStream(cb, fail=True))
    assert mic.open() == "MIC_OPEN_FAILED:PermissionError" and not mic.is_open


# --- voice input: keys -> mic -> engine -> the command path ---

class FakeEngine:
    def __init__(self, text="Click one.", code=None, load_code=None):
        self.text, self.code, self.load_code, self.load_ms, self.seen = text, code, load_code, 5, []

    def load(self):
        return self.load_code

    def transcribe(self, audio):
        from services.stt.engine import SttResult
        self.seen.append(len(audio))
        return SttResult(None if self.code else self.text, self.code, 900, 400)


class FakeMic:
    def __init__(self, open_code=None):
        self.open_code, self.events = open_code, []

    def open(self):
        self.events.append("open")
        return self.open_code

    def close(self):
        self.events.append("close")

    def begin(self):
        self.events.append("begin")

    def end(self):
        self.events.append("end")
        return np.zeros(16000, dtype=np.int16)


class FakeFeedback:
    def __init__(self, tts_ok=True):
        self.sounds, self.spoken, self.waited, self.tts_ok, self.tested = [], [], [], tts_ok, 0

    def self_test(self):
        self.tested += 1
        return self.tts_ok

    def sound(self, name):
        self.sounds.append(name)

    def say(self, text, question=False):
        self.spoken.append(text)
        return f"handle-{len(self.spoken)}"

    def wait(self, handle, timeout=15.0):
        self.waited.append(handle)


def make_input(text="Click one.", code=None, reply=None, mode="hold", busy=lambda: False, clock=None):
    commands, lines = [], []
    feedback = FakeFeedback()
    vi = voice_input.VoiceInput(
        FakeEngine(text, code), FakeMic(), PushToTalk(mode),
        run_command=lambda t: commands.append(t) or (reply or {"status": "OK"}), is_busy=busy,
        feedback=feedback, clock=clock or Clock(), emit=lines.append, spawn=lambda fn: fn())
    vi._open = True
    return vi, commands, feedback, lines


def test_a_held_utterance_runs_through_the_command_path():
    vi, commands, fb, lines = make_input()
    vi.key_down()
    vi.key_up()
    assert commands == ["Click one."] and fb.sounds == ["start", "end", "done", "ready"]
    assert vi.mic.events == ["begin", "end"] and not vi.busy()


def test_questions_and_errors_are_spoken_from_evies_reply():
    vi, _, fb, _ = make_input(reply={"status": "CLARIFICATION_NEEDED", "ask_reason": "Which control?"})
    vi.key_down(); vi.key_up()
    vi2, _, fb2, _ = make_input(reply={"status": "ERROR", "error": "That command failed."})
    vi2.key_down(); vi2.key_up()
    assert fb.spoken == ["Which control?"] and fb2.spoken == ["That command failed."]


def test_a_refused_transcript_never_reaches_the_router():
    vi, commands, fb, lines = make_input(code="STT_NO_SPEECH")
    vi.key_down(); vi.key_up()
    assert commands == [] and fb.sounds[-1] == "refused" and lines[-1].startswith("STT STT_NO_SPEECH")


@pytest.mark.parametrize("text", ["type call mom tonight", "Type the meeting moved to Friday.", "write hello"])
def test_dictation_is_refused_until_read_back_exists(text):
    vi, commands, fb, lines = make_input(text=text)
    vi.key_down(); vi.key_up()
    assert commands == [] and "STT_REFUSED DICTATION_CONFIRMATION_NOT_BUILT" in lines
    assert fb.spoken and "confirmation" in fb.spoken[0]


def test_a_press_during_a_running_command_is_busy_and_dropped():
    vi, commands, fb, lines = make_input(busy=lambda: True)
    vi.key_down(); vi.key_up()
    assert commands == [] and fb.sounds == ["busy"] and "STT_BUSY" in lines


def test_toggle_ends_at_8_s_without_a_second_press():
    clock = Clock()
    vi, commands, fb, _ = make_input(mode="toggle", clock=clock)
    vi.key_down()
    clock.t = 8.0
    vi.tick()
    assert commands == ["Click one."]


def test_key_events_are_ignored_when_no_session_is_open():
    vi, commands, fb, _ = make_input()
    vi._open = False
    vi.key_down(); vi.key_up()
    assert commands == [] and fb.sounds == []


def test_status_lines_carry_codes_and_numbers_never_the_transcript():
    vi, commands, fb, lines = make_input(text=f"click {TOKEN}")
    vi.key_down(); vi.key_up()
    assert commands == [f"click {TOKEN}"]
    assert lines and all(TOKEN not in line for line in lines)
    assert lines[-1].startswith("STT OK audio_ms=900 decode_ms=400 peak_rss_mb=")


def test_open_reports_load_and_memory_and_closes_the_mic_on_failure():
    lines = []
    vi = voice_input.VoiceInput(FakeEngine(load_code="STT_MODEL_MISSING"), FakeMic(), PushToTalk(),
                                run_command=lambda t: {}, is_busy=lambda: False, emit=lines.append,
                                feedback=FakeFeedback())
    assert vi.open() == "STT_MODEL_MISSING" and vi.mic.events == ["close"]
    assert lines[0].startswith("STT_SESSION STT_MODEL_MISSING mode=hold load_ms=5 peak_rss_mb=")


# --- the signed service ---

class FakeVoice:
    def __init__(self, code=None):
        self.code, self.events = code, []

    def open(self):
        self.events.append("open")
        return self.code

    def close(self):
        self.events.append("close")

    def key_down(self):
        self.events.append("down")

    def key_up(self):
        self.events.append("up")


def service(monkeypatch, speech_input="whisper", voice_code=None):
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.start_runtime = lambda: None
    svc.runtime = type("R", (), {"identity": lambda self: (True, [])})()
    monkeypatch.setattr(vas.voice_settings, "load", lambda: settings.VoiceSettings(speech_input, "toggle"))
    made = []
    svc.voice_factory = lambda s, cfg: made.append(FakeVoice(voice_code)) or made[-1]
    return svc, made


def start(svc, sid="sess"):
    return svc.handle_message(json.dumps({"op": "START", "request_id": "r", "session_id": sid}).encode(), True)[0]


def test_a_whisper_session_opens_voice_input_for_the_session_only(monkeypatch):
    svc, made = service(monkeypatch)
    reply = start(svc)
    assert (reply["speech_input"], reply["ptt_mode"], reply["stt_status"]) == ("whisper", "toggle", "READY")
    svc.on_key_event("PTT_DOWN"); svc.on_key_event("PTT_UP"); svc.on_key_event("SOMETHING_ELSE")
    svc.handle_message(json.dumps({"op": "STOP", "session_id": "sess"}).encode(), True)
    assert made[0].events == ["open", "down", "up", "close"] and svc.voice is None
    svc.on_key_event("PTT_DOWN")                                                     # no session: ignored
    assert made[0].events[-1] == "close"


def test_a_browser_session_opens_no_microphone(monkeypatch):
    svc, made = service(monkeypatch, speech_input="browser")
    reply = start(svc)
    assert reply["speech_input"] == "browser" and reply["stt_status"] is None and made == []


def test_a_failed_voice_open_is_reported_and_not_kept(monkeypatch):
    svc, made = service(monkeypatch, voice_code="MIC_OPEN_FAILED:PermissionError")
    assert start(svc)["stt_status"] == "MIC_OPEN_FAILED:PermissionError" and svc.voice is None


def test_disconnect_closes_the_microphone(monkeypatch):
    svc, made = service(monkeypatch)
    start(svc)
    svc.on_disconnect()
    assert made[0].events[-1] == "close" and svc.voice is None


def test_a_spoken_command_takes_the_browser_command_path_under_the_lock(monkeypatch):
    svc, _ = service(monkeypatch)
    start(svc, "sess-9")
    seen = {}

    def handle(raw, authenticated, source="ipc"):
        seen.update(json.loads(raw), locked=svc._command_lock.locked(), authenticated=authenticated, source=source)
        return {"status": "OK"}, True
    monkeypatch.setattr(svc, "handle_message", handle)
    assert svc.run_voice_command("click one") == {"status": "OK"}
    assert (seen["op"], seen["session_id"], seen["transcript"], seen["locked"], seen["source"]) == (
        "COMMAND", "sess-9", "click one", True, "ptt")


def test_no_session_no_command(monkeypatch):
    svc, _ = service(monkeypatch)
    assert svc.run_voice_command("click one")["error"] == "INVALID_SESSION"


def test_key_events_are_read_line_by_line_from_stdin(monkeypatch):
    svc, made = service(monkeypatch)
    start(svc)
    vas.read_key_events(svc, ["PTT_DOWN\n", "PTT_UP\n", "garbage\n"])
    assert made[0].events == ["open", "down", "up"]


def test_main_py_passes_the_voice_fields_to_the_page(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    class Client:
        def start(self, session_id):
            return {"status": "OK", "speech_input": "whisper", "ptt_mode": "hold", "stt_status": "READY",
                    "settings_code": None, "diagnostics": {"secret": "not passed"}}
    monkeypatch.setattr(main, "get_voice_automation_client", lambda: Client())
    data = TestClient(main.app).post("/voice/automation/start", json={"session_id": "s"}).json()
    assert {k: data[k] for k in ("speech_input", "ptt_mode", "stt_status")} == {
        "speech_input": "whisper", "ptt_mode": "hold", "stt_status": "READY"} and "diagnostics" not in data


# --- packaging and boundaries ---

def test_the_launcher_sends_only_ptt_lines_from_a_registered_hotkey():
    src = (ROOT / "packaging/macos/EvieLauncher.swift").read_text()
    assert "RegisterEventHotKey(UInt32(kVK_ANSI_E), UInt32(controlKey | optionKey)" in src
    assert 'sendPTT("PTT_DOWN")' in src and 'sendPTT("PTT_UP")' in src and src.count("sendPTT(\"") == 2
    assert 'if mode == "voice_automation_service" {' in src and "child.standardInput = pipe" in src
    assert "signal(SIGPIPE, SIG_IGN)" in src
    assert "CGEvent.tapCreate" not in src and "kVK_" in src                         # no event tap, no other keys


def test_the_bundle_declares_microphone_use():
    assert "<key>NSMicrophoneUsageDescription</key>" in (ROOT / "packaging/macos/build_evie_app.sh").read_text()


def test_the_page_does_not_start_browser_speech_for_a_whisper_session():
    app = (ROOT / "ui/app.js").read_text()
    branch = app[app.index("automationStart.speech_input === 'whisper'"):]
    branch = branch[:branch.index("\n  }\n")]
    assert "return;" in branch and "startListening" not in branch
    section = app[app.index("async function toggleVoiceAutomation()"):]
    assert section.index("automationStart.speech_input === 'whisper'") < \
        section.index("window.voiceAdapter.startListening(")


def test_speech_code_never_touches_the_network():
    banned = {"socket", "requests", "urllib", "http", "httpx", "aiohttp"}
    for path in (ROOT / "services/stt").glob("*.py"):
        tree = ast.parse(path.read_text())
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not names & banned, path.name


def test_the_model_is_loaded_by_path_never_by_name():
    src = (ROOT / "services/stt/engine.py").read_text()
    assert "Model(path," in src and "download_model" not in src and "models_dir=" not in src


# --- real model, real clips (explicit: python -m pytest -m model) ---

@pytest.mark.model
def test_the_frozen_engine_transcribes_every_held_out_clip():
    """Prompt v2 (#42) changes transcripts, so ruling #22's text is no longer the expectation; the frozen engine must
    load by hash and decode every clip without a failure code."""
    clips = SPIKE / "out/clips_set2"
    model = os.path.expanduser("~/.evie/models/whisper/ggml-small.bin")   # the real one (conftest redirects config)
    if not (clips.exists() and os.path.exists(model)):
        pytest.skip("local held-out clips or model not present")
    import soundfile as sf
    e = WhisperEngine(model_path=model)
    assert e.load() is None
    codes = []
    for path in sorted(clips.glob("*.wav")):
        audio, _ = sf.read(path, dtype="int16")
        codes.append(e.transcribe(audio).code)
    assert len(codes) == 26 and not [c for c in codes if c and c.startswith("STT_DECODE_FAILED")]


# --- ruling #34 (restored: dropped by mistake in fec122c): a whisper session refuses browser commands ---

def command(svc, sid="sess", text="click one", **kw):
    return svc.handle_message(json.dumps({"op": "COMMAND", "session_id": sid, "transcript": text}).encode(), True,
                              **kw)[0]


def test_browser_commands_are_refused_during_a_whisper_session(monkeypatch, capsys):
    svc, _ = service(monkeypatch)
    start(svc)
    ran = []
    monkeypatch.setattr("services.computer_control_router.handle", lambda t, source="ipc": ran.append(t) or {})
    reply = command(svc)
    assert (reply["status"], reply["error"]) == ("ERROR", "BROWSER_INPUT_DISABLED") and ran == []
    out = capsys.readouterr().out
    assert "1 COMMAND_REFUSED BROWSER_INPUT_DISABLED" in out and "COMMAND_RECEIVED" not in out


def test_push_to_talk_commands_still_run_during_a_whisper_session(monkeypatch):
    svc, _ = service(monkeypatch)
    start(svc)
    monkeypatch.setattr("services.computer_control_router.handle",
                        lambda t, source="ipc": {"status": "SESSION_ENDED", "final_state": "DONE_VERIFIED"})
    assert command(svc, source="ptt")["status"] == "OK"
    assert svc.run_voice_command("click one")["status"] == "OK"


def test_browser_commands_run_in_a_browser_session(monkeypatch):
    svc, _ = service(monkeypatch, speech_input="browser")
    start(svc)
    monkeypatch.setattr("services.computer_control_router.handle",
                        lambda t, source="ipc": {"status": "SESSION_ENDED", "final_state": "DONE_VERIFIED"})
    assert command(svc)["status"] == "OK"


def test_a_refused_browser_command_is_still_logged_by_main_py(monkeypatch):
    """Ruling #37 relies on it: any browser command during a whisper run leaves a voice_command_log row."""
    from fastapi.testclient import TestClient
    import main
    from services import voice_pipeline

    class Client:
        def command(self, session_id, transcript, allow_autostart=False):
            return {"status": "ERROR", "error": "BROWSER_INPUT_DISABLED"}
    logged = []
    monkeypatch.setattr(main, "get_voice_automation_client", lambda: Client())
    monkeypatch.setattr(voice_pipeline, "log_voice_command", lambda *a, **k: logged.append(a))
    data = TestClient(main.app).post("/voice/automation", json={"session_id": "s", "transcript": "click one"}).json()
    assert data["status"] == "ERROR" and "push-to-talk" in data["reply"] and len(logged) == 1


# --- ruling #35: the model loads once per service process ---

def test_the_model_loads_once_across_sessions(monkeypatch, tmp_path):
    from services.stt import engine as engine_mod
    model_path = tmp_path / "ggml-small.bin"
    model_path.write_bytes(b"x")
    built = []
    real = engine_mod.WhisperEngine
    monkeypatch.setattr(engine_mod, "WhisperEngine", lambda: real(
        model_factory=lambda p, prompt: built.append(p) or object(), model_path=str(model_path),
        verify_hash=lambda p: config.MODEL_SHA256))
    monkeypatch.setattr(capture, "SessionMic", lambda: FakeMic())
    from services.stt import feedback as feedback_mod                         # no real `say` in tests (#51)
    monkeypatch.setattr(feedback_mod, "Feedback", lambda voice: FakeFeedback())
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.start_runtime = lambda: None
    svc.runtime = type("R", (), {"identity": lambda self: (True, [])})()
    monkeypatch.setattr(vas.voice_settings, "load", lambda: settings.VoiceSettings("whisper", "hold"))
    first = start(svc, "a")
    engine_after_first = svc.engine
    svc.handle_message(json.dumps({"op": "STOP", "session_id": "a"}).encode(), True)
    second = start(svc, "b")
    svc.voice.close()
    assert first["stt_status"] == second["stt_status"] == "READY"
    assert len(built) == 1 and svc.engine is engine_after_first


# --- ruling #36: a ready sound when the lock frees ---

def test_ready_plays_only_after_a_command_ran_and_the_lock_is_free():
    vi, _, fb, _ = make_input(code="STT_NO_SPEECH")
    vi.key_down(); vi.key_up()
    assert "ready" not in fb.sounds                                                   # no command, no lock taken
    still_busy = {"v": False}
    vi2, _, fb2, _ = make_input(busy=lambda: still_busy["v"])
    vi2.key_down()
    still_busy["v"] = True                                                            # another command holds the lock
    vi2.key_up()
    assert fb2.sounds == ["start", "end", "done"]


def test_ready_comes_after_the_spoken_reply():
    vi, _, fb, _ = make_input(reply={"status": "CLARIFICATION_NEEDED", "ask_reason": "Which control?"})
    vi.key_down(); vi.key_up()
    assert fb.spoken == ["Which control?"] and fb.sounds[-1] == "ready" and not vi.busy()
