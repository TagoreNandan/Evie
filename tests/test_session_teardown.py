"""
DECISIONS.md #52: a client disconnect during a whisper session hung the service's only thread in CoreAudio
(AudioOutputUnitStop), so it never accepted again and its five-slot backlog filled. Cleanup now runs off the accept
thread, the worker is stopped first, and a hung microphone stop is abandoned with MIC_STOP_TIMEOUT. Fakes only.
"""
import json
import os
import socket
import threading
import time
import uuid

from services.computer_control import voice_automation_service as vas
from services.stt import capture
from test_stt import FakeFeedback, FakeEngine
from services.stt import voice_input
from services.stt.ptt import PushToTalk

TOKEN = "t" * 64


class HangingVoice:
    """A voice input whose close() blocks like the live AudioOutputUnitStop hang, until released."""

    def __init__(self):
        self.release, self.closing = threading.Event(), threading.Event()

    def close(self):
        self.closing.set()
        self.release.wait(30)

    def key_down(self):
        pass

    def key_up(self):
        pass


class FakeWorker:
    def __init__(self, log=None):
        self.log = log if log is not None else []

    def stop(self):
        self.log.append("worker.stop")


class HangingStream:
    def __init__(self, callback):
        self.callback, self.release, self.started = callback, threading.Event(), False

    def start(self):
        self.started = True

    def stop(self):
        self.release.wait(30)

    def close(self):
        pass


def serve(monkeypatch):
    path = f"/tmp/evie-td-{uuid.uuid4().hex[:8]}.sock"
    monkeypatch.setattr(vas, "get_or_create_ipc_token", lambda: TOKEN)
    svc = vas.VoiceAutomationService(db_path=":memory:", socket_path=path)
    svc.start_runtime = lambda: None
    stop = threading.Event()
    thread = threading.Thread(target=svc.run_server, kwargs={"stop_event": stop}, daemon=True)
    thread.start()
    for _ in range(100):
        if os.path.exists(path):
            break
        time.sleep(0.02)
    return svc, path, stop, thread


def auth(path, timeout=3.0):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    c.connect(path)
    c.sendall(json.dumps({"op": "AUTH", "token": TOKEN}).encode() + b"\n")
    reply = json.loads(c.recv(4096).decode())
    return c, reply


# --- the accept loop never waits on a session's cleanup ---

def test_a_hung_cleanup_does_not_block_the_next_connection(monkeypatch):
    svc, path, stop, thread = serve(monkeypatch)
    hung, log = HangingVoice(), []
    try:
        first, reply = auth(path)
        assert reply["action_outcome"] == "AUTHENTICATED"
        svc.voice, svc.worker, svc.active_session_id = hung, FakeWorker(log), "old"     # a live whisper session
        first.close()                                                                   # main.py restarted
        assert hung.closing.wait(3), "the disconnect never started cleanup"
        second, reply = auth(path)                     # blocks (socket.timeout) if cleanup runs on the accept thread
        assert reply["action_outcome"] == "AUTHENTICATED"
        assert log == ["worker.stop"] and svc.voice is None and svc.worker is None and svc.active_session_id is None
        second.close()
    finally:
        hung.release.set()
        stop.set()
        thread.join(timeout=3)


def test_more_than_a_backlog_of_reconnects_all_get_answers_while_cleanup_hangs(monkeypatch):
    svc, path, stop, thread = serve(monkeypatch)
    hung = HangingVoice()
    try:
        svc.voice = hung
        c, _ = auth(path)
        c.close()
        for _ in range(7):                             # listen(5): the live hang refused the sixth
            c, reply = auth(path)
            assert reply["action_outcome"] == "AUTHENTICATED"
            c.close()
    finally:
        hung.release.set()
        stop.set()
        thread.join(timeout=3)


# --- the worker is always stopped ---

def test_the_worker_stops_even_while_the_voice_close_hangs():
    svc = vas.VoiceAutomationService(db_path=":memory:")
    hung, log = HangingVoice(), []
    svc.voice, svc.worker = hung, FakeWorker(log)
    svc._on_disconnect_async()
    assert hung.closing.wait(3) and log == ["worker.stop"]
    hung.release.set()


def test_the_worker_stops_when_the_voice_close_raises():
    svc = vas.VoiceAutomationService(db_path=":memory:")
    log = []

    class Broken(HangingVoice):
        def close(self):
            raise RuntimeError("PortAudio")
    svc.voice, svc.worker = Broken(), FakeWorker(log)
    svc.on_disconnect()
    assert log == ["worker.stop"] and svc.worker is None and svc.voice is None


def test_stop_also_stops_the_worker_and_the_voice():
    svc = vas.VoiceAutomationService(db_path=":memory:")
    log = []

    class Voice(HangingVoice):
        def close(self):
            log.append("voice.close")
    svc.voice, svc.worker, svc.active_session_id = Voice(), FakeWorker(log), "s"
    reply = svc.handle_message(json.dumps({"op": "STOP", "session_id": "s"}).encode(), True)[0]
    assert reply["action_outcome"] == "SESSION_STOPPED" and log == ["worker.stop", "voice.close"]
    assert svc.active_session_id is None


def test_a_disconnect_with_no_session_spawns_nothing():
    svc = vas.VoiceAutomationService(db_path=":memory:")
    spawned = []
    svc.spawn_cleanup = spawned.append
    svc._on_disconnect_async()
    assert spawned == []


# --- the microphone stop is bounded ---

def test_a_hung_microphone_stop_is_abandoned_with_mic_stop_timeout():
    lines, streams = [], []
    mic = capture.SessionMic(lambda cb: streams.append(HangingStream(cb)) or streams[-1], stop_timeout_s=0.2,
                             emit=lines.append)
    assert mic.open() is None
    began = time.monotonic()
    assert mic.close() == "MIC_STOP_TIMEOUT"
    assert time.monotonic() - began < 1.5 and lines == ["MIC_STOP_TIMEOUT after_ms=200"] and not mic.is_open
    streams[0].release.set()


def test_a_normal_microphone_stop_logs_nothing():
    lines = []

    class Stream(HangingStream):
        def stop(self):
            pass
    mic = capture.SessionMic(lambda cb: Stream(cb), emit=lines.append)
    mic.open()
    assert mic.close() is None and lines == []


def test_the_default_stop_timeout_is_2_s():
    assert capture.STOP_TIMEOUT_S == 2.0


def test_a_voice_session_with_a_hung_microphone_closes_within_the_timeout():
    lines, streams = [], []
    mic = capture.SessionMic(lambda cb: streams.append(HangingStream(cb)) or streams[-1], stop_timeout_s=0.2,
                             emit=lines.append)
    vi = voice_input.VoiceInput(FakeEngine(), mic, PushToTalk(), run_command=lambda t: {}, is_busy=lambda: False,
                                feedback=FakeFeedback(), emit=lines.append)
    vi.open()
    began = time.monotonic()
    vi.close()
    assert time.monotonic() - began < 1.5 and "MIC_STOP_TIMEOUT after_ms=200" in lines
    streams[0].release.set()


# --- a late utterance from a closed session never runs in the next one ---

def test_push_to_talk_is_bound_to_the_session_it_was_opened_for(monkeypatch):
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.engine = FakeEngine()
    monkeypatch.setattr(capture, "SessionMic", lambda: object())
    from services.stt import settings
    svc.active_session_id = "old"
    vi = vas._make_voice_input(svc, settings.VoiceSettings("whisper", "hold"))
    ran = []

    def handle(raw, authenticated, source="ipc"):
        ran.append(json.loads(raw))
        return {"status": "OK"}, True
    monkeypatch.setattr(svc, "handle_message", handle)
    svc.active_session_id = "new"                                                    # a new client started a session
    assert vi._run_command("click one")["error"] == "INVALID_SESSION" and ran == []
    svc.active_session_id = "old"
    assert vi._run_command("click one") == {"status": "OK"} and ran[0]["session_id"] == "old"
