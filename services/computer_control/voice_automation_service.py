"""
Persistent Voice Automation Service (docs/07_Computer_Control.md Section 34).

Provides a local Unix domain socket (UDS) IPC service running inside the signed Evie
identity process. Exposes a closed IPC protocol (START, COMMAND, STOP) authenticated
via the OS keyring vault (`keyring_utils.py`).

Security Boundary:
- Runs as a persistent accessory process under signed Evie.app launcher mode `voice_automation_service`.
- Requires and verifies production identity (`assess_production_identity`) before executing commands.
- Local Unix domain socket at `~/.evie/voice_automation.sock` with restrictive `0o600` permissions.
- Authenticated via secret stored in OS keyring (`keyring_utils.py`), constant-time compared.
- Reject fail-closed on malformed, oversized, unauthenticated, or unexpected IPC messages.
- Never accepts raw code, shell commands, AppleScript, or selectors from IPC clients.

DECISIONS.md #52: when a client disconnects, the session is detached at once (no I/O) and its worker and microphone
are stopped on a separate thread, worker first, so a hang in either can never stop the accept loop from taking the
next connection, and nothing the microphone does can keep the worker alive.
"""

import json
import logging
import os
import secrets
import socket
import sys
import threading
import uuid
from typing import Any, Dict, Optional, Tuple

import keyring_utils
from services import computer_control_router
from services.computer_control_log import SqliteStepLog
from services.computer_control_router import ComputerControlRuntime, set_runtime
from services.computer_control.worker import ComputerControlWorker
from services.event_log import emit_event, get_event_log, reason_code
from services.stt import settings as voice_settings

logger = logging.getLogger(__name__)

KEYRING_SERVICE_NAME = keyring_utils.SERVICE_NAME
IPC_KEY_NAME = "voice_automation_ipc_token"
MAX_MESSAGE_BYTES = 65536


def get_default_socket_path() -> str:
    evie_dir = os.path.expanduser("~/.evie")
    os.makedirs(evie_dir, mode=0o700, exist_ok=True)
    return os.path.join(evie_dir, "voice_automation.sock")


def get_or_create_ipc_token() -> str:
    token = keyring_utils.get_credential(KEYRING_SERVICE_NAME, IPC_KEY_NAME)
    if not token:
        token = secrets.token_hex(32)
        keyring_utils.set_credential(KEYRING_SERVICE_NAME, IPC_KEY_NAME, token)
    return token


DEFAULT_DB_PATH = os.getenv("EVIE_DB_PATH", os.path.expanduser("~/.evie/evie.db"))


class VoiceAutomationService:
    def __init__(self, db_path: str = DEFAULT_DB_PATH, socket_path: Optional[str] = None):
        self.db_path = db_path
        self.socket_path = socket_path or get_default_socket_path()
        self.worker: Optional[ComputerControlWorker] = None
        self.runtime: Optional[ComputerControlRuntime] = None
        self.active_session_id: Optional[str] = None
        # One command at a time from either input (browser IPC or push-to-talk); a press while it is held is BUSY.
        self._command_lock = threading.Lock()
        self.voice = None                                   # services.stt.voice_input.VoiceInput, whisper sessions only
        self.voice_factory = _make_voice_input
        self.engine = None                                  # DECISIONS.md #35: one whisper model per service process
        self.spawn_cleanup = lambda fn: threading.Thread(target=fn, daemon=True, name="session-cleanup").start()

    # --- push-to-talk voice input (DECISIONS.md #29-#33) ---

    def _open_voice(self) -> Dict[str, Any]:
        self._close_voice()
        settings = voice_settings.load()
        info: Dict[str, Any] = {"speech_input": settings.speech_input, "ptt_mode": settings.ptt_mode,
                                "settings_code": settings.code, "stt_status": None}
        if settings.speech_input == "whisper":
            voice = self.voice_factory(self, settings)
            code = voice.open()
            info["stt_status"] = code or "READY"
            self.voice = None if code else voice
        return info

    def _close_voice(self) -> None:
        voice, self.voice = self.voice, None
        if voice is not None:
            voice.close()

    def run_voice_command(self, text: str, session_id: Optional[str] = None, input_rms: Optional[float] = None,
                          input_median: Optional[float] = None) -> Dict[str, Any]:
        """A push-to-talk transcript takes exactly the browser's COMMAND path (identity, router, gate, audit).
        `session_id` is the session the voice input was opened for: a late utterance from a closed session never
        runs in the next one."""
        if self.active_session_id is None or (session_id is not None and session_id != self.active_session_id):
            return {"status": "ERROR", "error": "INVALID_SESSION"}
        raw = json.dumps({"op": "COMMAND", "session_id": self.active_session_id, "transcript": text,
                          "request_id": f"ptt-{uuid.uuid4().hex[:12]}",
                          **({"input_rms": float(input_rms)} if input_rms is not None else {}),
                          **({"input_median": float(input_median)} if input_median is not None else {})}).encode("utf-8")
        with self._command_lock:
            return self.handle_message(raw, True, source="ptt")[0]

    def confirm_question_spoken(self) -> None:
        """DECISIONS.md #51: push-to-talk finished playing "Did you mean X?"; start the answer window now."""
        runtime = self.runtime
        if runtime is not None and hasattr(runtime, "start_confirm_window"):
            runtime.start_confirm_window()

    def on_key_event(self, line: str) -> None:
        voice = self.voice
        if voice is None:
            return
        if line == "PTT_DOWN":
            voice.key_down()
        elif line == "PTT_UP":
            voice.key_up()

    def start_runtime(self) -> None:
        if self.worker is None:
            # act must outlast the executor's own bounds (cold-launch verification 10 s + settle + re-observation);
            # a shorter timeout abandons a running action and desynchronises the next reply.
            self.worker = ComputerControlWorker(start_timeout_s=15.0, probe_timeout_s=15.0, observe_timeout_s=15.0,
                                                act_timeout_s=15.0)
            self.worker.start()
            step_log = SqliteStepLog(self.db_path)
            self.runtime = ComputerControlRuntime(self.worker, step_log)
            set_runtime(self.runtime)

    def stop_runtime(self) -> None:
        self._stop_worker(self._detach_runtime())

    def _detach_runtime(self) -> Optional[ComputerControlWorker]:
        worker = self.worker
        if worker is not None:
            self.worker = None
            self.runtime = None
            set_runtime(None)
        return worker

    @staticmethod
    def _stop_worker(worker: Optional[ComputerControlWorker]) -> None:
        if worker is not None:
            try:
                worker.stop()                               # bounded by the worker's own stop timeouts
            except Exception:
                pass

    # --- session teardown (DECISIONS.md #52) ---

    def _detach_session(self) -> Tuple[Any, Optional[ComputerControlWorker]]:
        """Take the session's voice input and worker off the service without stopping them (no I/O, cannot hang)."""
        voice, self.voice = self.voice, None
        self.active_session_id = None
        return voice, self._detach_runtime()

    def _cleanup_session(self, voice: Any, worker: Optional[ComputerControlWorker]) -> None:
        """Stop a detached session: the worker first, so a hung microphone can never leave it running."""
        try:
            self._stop_worker(worker)
        finally:
            if voice is not None:
                try:
                    voice.close()                           # the microphone stop is itself bounded (capture.py)
                except Exception:
                    logger.warning("Voice input close failed")

    def handle_message(self, raw_data: bytes, authenticated: bool, source: str = "ipc") -> Tuple[Dict[str, Any], bool]:
        """
        A failure while handling ONE message is a bounded error reply on the same connection - never a reason to
        drop the connection, the session or the runtime. Only a dead worker is reported as a SESSION failure.
        """
        try:
            return self._handle_message(raw_data, authenticated, source)
        except Exception as e:
            try:
                req = json.loads(raw_data.decode("utf-8"))
                request_id = str(req.get("request_id") or "") if isinstance(req, dict) else ""
                session_id = str(req.get("session_id") or "") if isinstance(req, dict) else ""
            except Exception:
                request_id = session_id = ""
            logger.warning("Message handling failed: %s", type(e).__name__)
            if self._worker_failed():
                return {"status": "ERROR", "request_id": request_id, "session_id": session_id,
                        "error": "SESSION_FAILED", "session_failed": True}, authenticated
            return {"status": "ERROR", "request_id": request_id, "session_id": session_id,
                    "error": f"COMMAND_FAILED:{type(e).__name__}"[:120]}, authenticated

    def _worker_failed(self) -> bool:
        from services.computer_control.worker import WorkerState
        status = getattr(self.worker, "status", None) if self.worker is not None else None
        return status is not None and status.state in (WorkerState.FAILED, WorkerState.STOPPED)

    def _handle_message(self, raw_data: bytes, authenticated: bool, source: str = "ipc") -> Tuple[Dict[str, Any], bool]:
        if len(raw_data) > MAX_MESSAGE_BYTES:
            return {"status": "ERROR", "error": "OVERSIZED_MESSAGE"}, authenticated

        try:
            req = json.loads(raw_data.decode("utf-8"))
        except Exception:
            return {"status": "ERROR", "error": "MALFORMED_MESSAGE"}, authenticated

        if not isinstance(req, dict):
            return {"status": "ERROR", "error": "MALFORMED_MESSAGE"}, authenticated

        op = req.get("op")
        request_id = str(req.get("request_id") or "")
        session_id = str(req.get("session_id") or "")

        if not authenticated:
            if op == "AUTH":
                token = req.get("token")
                expected_token = get_or_create_ipc_token()
                if token and isinstance(token, str) and secrets.compare_digest(token, expected_token):
                    return {"status": "OK", "request_id": request_id, "action_outcome": "AUTHENTICATED"}, True
                return {"status": "UNAUTHENTICATED", "request_id": request_id, "error": "AUTHENTICATION_FAILED"}, False
            return {"status": "UNAUTHENTICATED", "request_id": request_id, "error": "AUTHENTICATION_REQUIRED"}, False

        # Authenticated operations
        if op == "START":
            if not session_id:
                return {"status": "ERROR", "request_id": request_id, "error": "SESSION_ID_REQUIRED"}, True
            self.active_session_id = session_id
            self.start_runtime()
            try:
                import native_ui
                native_ui.show_overlay("Evie Voice Listening...")
            except Exception:
                pass
            emit_event("SESSION_RESET", f"Voice automation session started: {session_id}", request_id=request_id, session_id=session_id)
            emit_event("VOICE_STATE_CHANGED", "Voice automation state changed: INACTIVE -> ACTIVE", request_id=request_id, session_id=session_id)
            voice_info = self._open_voice()
            ok, reasons = self.runtime.identity() if self.runtime else (False, ["NO_RUNTIME"])
            diag = {}
            try:
                probe = self.worker.status.probe if (self.worker and hasattr(self.worker, "status") and self.worker.status) else None
                if probe:
                    ident = probe.identity
                    resp = ident.responsible if ident else None
                    wrk = ident.worker if ident else None
                    diag = {
                        "responsible_bundle_id": str(resp.bundle_id) if resp and resp.bundle_id else None,
                        "responsible_executable": str(resp.executable) if resp and resp.executable else None,
                        "worker_executable": str(wrk.executable) if wrk and wrk.executable else None,
                        "signature_valid": bool(resp.signature.valid) if resp and resp.signature else False,
                        "worker_signature_valid": bool(wrk.signature.valid) if wrk and wrk.signature else False,
                        "team_id": str(resp.signature.team_id) if resp and resp.signature else None,
                        "accessibility_trust": str(probe.accessibility.status.value) if probe.accessibility and hasattr(probe.accessibility.status, "value") else str(probe.accessibility.status if probe.accessibility else None),
                        "functional_ax_read": str(probe.functional.status) if probe.functional else None,
                        "production_identity_verified": bool(ok),
                        "production_identity_reasons": [str(r) for r in reasons],
                    }
            except Exception as e:
                logger.warning("Error assembling diagnostics: %s", e)
            return {
                "status": "OK",
                "request_id": request_id,
                "session_id": session_id,
                "action_outcome": "SESSION_STARTED",
                "diagnostics": diag,
                **voice_info,
            }, True

        elif op == "COMMAND":
            if not session_id or session_id != self.active_session_id:
                return {"status": "ERROR", "request_id": request_id, "session_id": session_id, "error": "INVALID_SESSION"}, True
            if source != "ptt" and self.voice is not None:   # DECISIONS.md #34: whisper session = push-to-talk only
                print("1 COMMAND_REFUSED BROWSER_INPUT_DISABLED", flush=True)
                return {"status": "ERROR", "request_id": request_id, "session_id": session_id,
                        "error": "BROWSER_INPUT_DISABLED"}, True

            transcript = req.get("transcript")
            if not isinstance(transcript, str) or not transcript.strip() or len(transcript) > 2000:
                return {"status": "ERROR", "request_id": request_id, "session_id": session_id, "error": "INVALID_TRANSCRIPT"}, True

            try:
                import native_ui
                native_ui.update_transcript(transcript)
            except Exception:
                pass

            print("1 COMMAND_RECEIVED")
            get_event_log().set_request_context(request_id, session_id)
            emit_event("COMMAND_RECEIVED", "Voice IPC command received", request_id=request_id, session_id=session_id)

            if self.runtime:
                ok, reasons = self.runtime.identity()
                if not ok:
                    return {
                        "status": "ERROR",
                        "request_id": request_id,
                        "session_id": session_id,
                        "error": "IDENTITY_NOT_VERIFIED",
                        "reasons": list(reasons),
                    }, True

            target_b = getattr(self.runtime, "target_bundle_id", None) if self.runtime else None
            logger.info("VoiceAutomationService processing command (target_bundle_id=%r)", target_b)
            def _number(key):                                             # DECISIONS.md #70/#73: push-to-talk only
                v = req.get(key) if source == "ptt" else None
                return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
            levels = {k: v for k, v in (("input_rms", _number("input_rms")), ("input_median", _number("input_median")))
                      if v is not None}
            summary = computer_control_router.handle(transcript, source=source, **levels)   # "ptt" may confirm (#50)

            status = summary.get("status")
            final_state = summary.get("final_state")
            logger.info("VoiceAutomationService outcome: status=%s, final_state=%s, stop_reason=%s",
                        status, final_state, reason_code(summary.get("stop_reason")))

            stop_reason_str = str(summary.get("stop_reason") or "")
            ask_code = summary.get("ask_reason")
            is_unresolved = any(code in stop_reason_str for code in ("CONTROL_NOT_FOUND", "NO_TEXT_TARGET", "NO_SCROLLABLE_AREA", "TARGET_NOT_FOUND"))
            if not ask_code and is_unresolved:
                for code in ("CONTROL_NOT_FOUND", "NO_TEXT_TARGET", "NO_SCROLLABLE_AREA", "TARGET_NOT_FOUND"):
                    if code in stop_reason_str:
                        ask_code = code
                        break

            if final_state in ("ASKING", "CLARIFICATION_NEEDED") or is_unresolved:
                ask_reason = summary.get("confirm_question") or summary.get("spoken_question") or \
                    computer_control_router.question_for(ask_code or summary.get("ask_reason"),
                                                         summary.get("searched_app"))          # #53
                outcome_status = "CLARIFICATION_NEEDED" if (final_state == "CLARIFICATION_NEEDED" or is_unresolved) else "ASKING"
                emit_event("CLARIFICATION_NEEDED", f"Clarification requested: {reason_code(ask_code or summary.get('ask_reason'))}", request_id=request_id, session_id=session_id)
                try:
                    import native_ui
                    native_ui.update_transcript(ask_reason)
                    native_ui.schedule_auto_clear(3.0)
                except Exception:
                    pass
                return {
                    "status": outcome_status,
                    "request_id": request_id,
                    "session_id": session_id,
                    "ask_reason": ask_reason,
                    "confirm_pending": bool(summary.get("confirm_question")),     # DECISIONS.md #51
                    "action_outcome": outcome_status,
                    "summary": summary,
                }, True

            try:
                import native_ui
                native_ui.schedule_auto_clear(3.0)
            except Exception:
                pass

            if status == "SESSION_ENDED" and final_state in ("DONE_VERIFIED", "DONE_UNVERIFIED"):
                # DECISIONS.md #59: a success is normally the done sound only; after a silent post-action wait
                # (#58, DONE_VERIFIED_POST_ACTION_NOT_SETTLED) push-to-talk also speaks the reply ("Done.").
                post_action_wait = summary.get("stop_reason") == "DONE_VERIFIED_POST_ACTION_NOT_SETTLED"
                return {
                    "status": "OK",
                    "request_id": request_id,
                    "session_id": session_id,
                    "action_outcome": "EXECUTED",
                    **({"say": computer_control_router.reply_for(summary)} if post_action_wait else {}),
                    "summary": summary,
                }, True

            error_reply = computer_control_router.reply_for(summary)
            return {
                "status": "ERROR",
                "request_id": request_id,
                "session_id": session_id,
                "error": error_reply,
                "summary": summary,
            }, True

        elif op == "STOP":
            self._cleanup_session(*self._detach_session())
            emit_event("SESSION_RESET", f"Voice automation session stopped: {session_id}", request_id=request_id, session_id=session_id)
            emit_event("VOICE_STATE_CHANGED", "Voice automation state changed: ACTIVE -> INACTIVE", request_id=request_id, session_id=session_id)
            return {"status": "OK", "request_id": request_id, "session_id": session_id, "action_outcome": "SESSION_STOPPED"}, True

        else:
            return {"status": "ERROR", "request_id": request_id, "error": "UNKNOWN_OPERATION"}, True

    def on_disconnect(self) -> None:
        """Clean up active session state when client disconnects (synchronously; the server uses the async form)."""
        self._cleanup_session(*self._detach_session())

    def _on_disconnect_async(self) -> None:
        """Detach now, stop off the accept thread: the next client is accepted even if a stop hangs (#52)."""
        voice, worker = self._detach_session()
        if voice is not None or worker is not None:
            self.spawn_cleanup(lambda: self._cleanup_session(voice, worker))

    def run_server(self, stop_event=None) -> None:
        if os.path.exists(self.socket_path):
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass

        server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server_sock.bind(self.socket_path)
        os.chmod(self.socket_path, 0o600)
        server_sock.listen(5)
        server_sock.settimeout(1.0)

        logger.info("VoiceAutomationService listening on %s", self.socket_path)

        try:
            while stop_event is None or not stop_event.is_set():
                try:
                    conn, _ = server_sock.accept()
                except socket.timeout:
                    continue
                except Exception:
                    break

                with conn:
                    conn.settimeout(5.0)
                    authenticated = False
                    buffer = b""
                    while stop_event is None or not stop_event.is_set():
                        try:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            buffer += chunk
                            if b"\n" in buffer:
                                line, buffer = buffer.split(b"\n", 1)
                                with self._command_lock:
                                    resp, authenticated = self.handle_message(line, authenticated)
                                conn.sendall(json.dumps(resp).encode("utf-8") + b"\n")
                                if resp.get("status") == "UNAUTHENTICATED":
                                    break
                        except socket.timeout:
                            continue
                        except Exception:
                            break
                    self._on_disconnect_async()
        finally:
            try:
                server_sock.close()
            except Exception:
                pass
            if os.path.exists(self.socket_path):
                try:
                    os.unlink(self.socket_path)
                except OSError:
                    pass
            self.stop_runtime()


def _make_voice_input(service: "VoiceAutomationService", settings):
    from services.stt.capture import SessionMic
    from services.stt.engine import WhisperEngine
    from services.stt.feedback import Feedback
    from services.stt.panel import NativePanel
    from services.stt.ptt import PushToTalk
    from services.stt.voice_input import VoiceInput
    if service.engine is None:                              # DECISIONS.md #35: loaded once, kept across sessions
        service.engine = WhisperEngine()
    session_id = service.active_session_id
    vi = VoiceInput(service.engine, SessionMic(), PushToTalk(settings.ptt_mode),
                    lambda text: service.run_voice_command(text, session_id, input_rms=vi.last_rms,   # #70
                                                           input_median=vi.session_median()),        # #73
                    is_busy=service._command_lock.locked, feedback=Feedback(voice=settings.tts_voice),
                    on_question_spoken=service.confirm_question_spoken, panel=NativePanel())   # #56
    return vi


def read_key_events(service: "VoiceAutomationService", stream=None) -> None:
    """The signed launcher writes PTT_DOWN / PTT_UP lines to this process's stdin (a pipe only it holds)."""
    for raw in (stream or sys.stdin):
        service.on_key_event(raw.strip())


def main():
    service = VoiceAutomationService()
    if not sys.stdin.isatty():
        threading.Thread(target=read_key_events, args=(service,), daemon=True).start()
    service.run_server()


if __name__ == "__main__":
    main()
