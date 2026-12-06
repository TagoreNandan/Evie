"""
PRD S8 / TRD 18: runtime logs carry codes, roles, rule IDs and timings - never transcripts or screen text.

Injects a unique transcript token and a unique on-screen label token, drives the real adapters, observer,
resolver, gate, executor, shortcut layer and worker crash path, then asserts neither token appears in
stdout, stderr, any logger record, or the diagnostic event log (messages and metadata).
"""

import json
import logging
import sys
import types
import uuid
from unittest.mock import patch

import pytest

import test_universal_e2e_user_journey as e2e
from services import shortcuts
from services.computer_control import worker as W
from services.computer_control.classifier import classify_intent_deterministic
from services.event_log import get_event_log, reason_code
from services.os_adapter import find_app_request
from test_computer_control_observer import Node

TRANSCRIPT_TOKEN = f"zqxtranscript{uuid.uuid4().hex[:10]}"
SCREEN_TOKEN = f"zqxlabel{uuid.uuid4().hex[:10]}"


@pytest.fixture
def captured(capsys, caplog):
    caplog.set_level(logging.DEBUG)
    get_event_log().clear()

    def collect() -> str:
        out, err = capsys.readouterr()
        records = "\n".join(f"{r.name} {r.getMessage()}" for r in caplog.records)
        events = json.dumps(get_event_log().get_events(limit=500), default=str)
        return "\n".join((out, err, records, events))
    yield collect
    get_event_log().clear()


def _assert_no_tokens(output: str) -> None:
    for token in (TRANSCRIPT_TOKEN, SCREEN_TOKEN):
        assert token not in output, f"content token leaked into runtime output: {token}"


_ORIGINAL_TEXTEDIT = e2e.textedit_with_button


def _textedit_with_secret_label():
    app = _ORIGINAL_TEXTEDIT()
    main_win = app.attrs.get("AXMainWindow")
    main_win.children.append(Node("AXButton", AXTitle=SCREEN_TOKEN, AXDescription=SCREEN_TOKEN,
                                  AXEnabled=True, actions=["AXPress"]))
    return app


def test_goal_pipeline_logs_no_transcript_or_screen_label(captured, monkeypatch):
    monkeypatch.setattr(e2e, "textedit_with_button", _textedit_with_secret_label)
    _, voice_adapter, chat_adapter, *_ = e2e._build_e2e_harness(app_target=e2e.TEXTEDIT,
                                                                initial_frontmost=e2e.TEXTEDIT)

    voice_adapter.process_voice_input(f"Type {TRANSCRIPT_TOKEN} into the text field")
    chat_adapter.process_chat_input("Click the Continue button")
    chat_adapter.process_chat_input(f"Click the {TRANSCRIPT_TOKEN} button")

    output = captured()
    assert "1 COMMAND_RECEIVED" in output and "3 OBSERVED" in output     # the pipeline really ran
    assert "SAFETY_GATE" in output
    _assert_no_tokens(output)


def test_exception_text_is_reduced_to_its_type(captured):
    orch, voice_adapter, *_ = e2e._build_e2e_harness(app_target=e2e.TEXTEDIT, initial_frontmost=e2e.TEXTEDIT)

    def failing_observation(backend):
        raise RuntimeError(f"AX failure near {SCREEN_TOKEN} while handling {TRANSCRIPT_TOKEN}")
    orch._get_observation = failing_observation

    voice_adapter.process_voice_input(f"Type {TRANSCRIPT_TOKEN} into the text field")

    output = captured()
    assert "AX observation exception: RuntimeError" in output
    assert "Command failed: OBSERVATION_FAILURE" in output
    _assert_no_tokens(output)


def test_classifiers_log_no_transcript(captured):
    classify_intent_deterministic(f"open {TRANSCRIPT_TOKEN}")
    find_app_request(f"open {TRANSCRIPT_TOKEN}")

    output = captured()
    assert "2 CLASSIFY" in output
    _assert_no_tokens(output)


def test_shortcut_layer_logs_no_utterance(captured):
    with patch.object(shortcuts, "post_shortcut_event", return_value=True):
        result = shortcuts.try_handle_shortcut("Hey Evie, open new tab!")
        # DECISIONS.md #25 removed the only free-text matcher ("keep scrolling ..."): text never matches now
        assert shortcuts.try_handle_shortcut(f"keep scrolling down {TRANSCRIPT_TOKEN}") is None

    output = captured()
    assert result is not None and "SHORTCUT_EXECUTED" in output        # the logging path really ran
    assert "new_tab" in output and "open new tab" not in output.lower() and "hey evie" not in output.lower()
    _assert_no_tokens(output)


def test_socket_command_handler_logs_no_transcript(captured, monkeypatch):
    vault = {}
    monkeypatch.setattr("keyring_utils.get_credential", lambda service, key: vault.get(f"{service}:{key}"))
    monkeypatch.setattr("keyring_utils.set_credential", lambda service, key, value: vault.__setitem__(f"{service}:{key}", value))
    monkeypatch.setitem(sys.modules, "native_ui", types.SimpleNamespace(
        update_transcript=lambda text: None, schedule_auto_clear=lambda delay: None))

    from services.computer_control import voice_automation_service as V

    class StubRuntime:
        def identity(self):
            return True, []

        def reset_session(self):
            pass

    outcomes = iter([
        {"status": "SESSION_ENDED", "final_state": "DONE_VERIFIED"},
        {"status": "SESSION_ENDED", "final_state": "CLARIFICATION_NEEDED",
         "stop_reason": f"CONTROL_NOT_FOUND: no control labelled {SCREEN_TOKEN}"},
    ])
    monkeypatch.setattr("services.computer_control_router.handle", lambda transcript: next(outcomes))

    svc = V.VoiceAutomationService(db_path=":memory:")
    svc.start_runtime = lambda: None
    svc.runtime = StubRuntime()

    def send(message, auth=True):
        return svc.handle_message(json.dumps(message).encode("utf-8"), auth)

    _, auth = send({"op": "AUTH", "token": V.get_or_create_ipc_token()}, auth=False)
    assert auth is True
    assert send({"op": "START", "request_id": "r1", "session_id": "s1"})[0]["status"] == "OK"
    done, _ = send({"op": "COMMAND", "request_id": "r2", "session_id": "s1", "transcript": f"type {TRANSCRIPT_TOKEN}"})
    ask, _ = send({"op": "COMMAND", "request_id": "r3", "session_id": "s1", "transcript": f"click {TRANSCRIPT_TOKEN}"})
    assert done["action_outcome"] == "EXECUTED" and ask["action_outcome"] == "CLARIFICATION_NEEDED"

    output = captured()
    assert "Voice IPC command received" in output
    assert "Clarification requested: CONTROL_NOT_FOUND" in output
    _assert_no_tokens(output)


def test_worker_crash_does_not_replay_the_crash_log(captured, tmp_path):
    crash_log = tmp_path / "worker_crash.log"
    crash_log.write_text(f"[00] role='AXButton' | title/label={SCREEN_TOKEN!r}\n1 {TRANSCRIPT_TOKEN}\n")

    class BrokenStdin:
        def write(self, payload):
            raise BrokenPipeError()

        def flush(self):
            pass

    class DeadProc:
        stdin = BrokenStdin()

        def poll(self):
            return 1

    handle = W._PopenHandle.__new__(W._PopenHandle)
    handle.crash_log_path, handle.proc, handle.pid = str(crash_log), DeadProc(), 4242
    handle._log_file = crash_log.open("a", encoding="utf-8")       # as the real handle holds it

    try:
        with pytest.raises(W.WorkerExited) as exc:
            handle.send({"op": "observe"})
    finally:
        handle._log_file.close()

    output = captured() + "\n" + str(exc.value)
    assert "exit code 1" in output and "BrokenPipeError" in output
    _assert_no_tokens(output)


@pytest.mark.parametrize("reason, code", [
    ("OBSERVATION_FAILURE: failed to capture AX observation: label text", "OBSERVATION_FAILURE"),
    ("CHOOSER_ASK:UNRECOGNIZED_REQUEST", "CHOOSER_ASK:UNRECOGNIZED_REQUEST"),
    ("Typed hello into the field", "UNSPECIFIED"),
    ("", "UNSPECIFIED"),
    (None, "UNSPECIFIED"),
])
def test_reason_code_keeps_only_the_leading_code(reason, code):
    assert reason_code(reason) == code
