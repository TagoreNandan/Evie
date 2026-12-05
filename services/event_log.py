"""
Production Diagnostic Event Log Service for Evie Assistant.

Bounded chronological event logging across voice lifecycle, computer control,
planner/resolver, safety gate, executor, verification, and dashboard state.
"""

import datetime
import threading
import uuid
from collections import deque
from contextvars import ContextVar
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

import redaction

_current_request_id: ContextVar[Optional[str]] = ContextVar("current_request_id", default=None)
_current_session_id: ContextVar[Optional[str]] = ContextVar("current_session_id", default=None)
_current_raw_command: ContextVar[Optional[str]] = ContextVar("current_raw_command", default=None)


def set_active_raw_command(cmd: str) -> None:
    try:
        if cmd and isinstance(cmd, str):
            _current_raw_command.set(cmd.strip())
    except Exception:
        pass


def get_active_raw_command() -> str:
    try:
        val = _current_raw_command.get()
        if val:
            return val
    except Exception:
        pass
    return ""

# 26 Required Diagnostic Event Types
ALL_EVENT_TYPES = (
    "COMMAND_RECEIVED",
    "TRANSCRIPT_RAW",
    "TRANSCRIPT_NORMALIZED",
    "GOAL_STARTED",
    "TARGET_CONTEXT",
    "OBSERVATION_STARTED",
    "OBSERVATION_COMPLETE",
    "RESOLUTION_STARTED",
    "RESOLUTION_RESULT",
    "ACTION_SELECTED",
    "SAFETY_GATE",
    "EXECUTION_STARTED",
    "EXECUTION_RESULT",
    "VERIFICATION_RESULT",
    "REOBSERVATION",
    "REPLAN",
    "COMMAND_COMPLETED",
    "COMMAND_FAILED",
    "COMMAND_BLOCKED",
    "COMMAND_NEEDS_CLARIFICATION",
    "TIMEOUT",
    "EXCEPTION",
    "SESSION_RESET",
    "VOICE_STATE_CHANGED",
    "RECOVERY_STARTED",
    "RECOVERY_COMPLETED",
)


class DiagnosticEvent(BaseModel):
    timestamp: str
    timestamp_ts: float
    request_id: str
    session_id: Optional[str] = None
    event_type: str
    status: str
    message: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class EventLogManager:
    """Thread-safe bounded in-memory diagnostic event log."""

    def __init__(self, max_capacity: int = 500):
        self._capacity = max_capacity
        self._events: deque[DiagnosticEvent] = deque(maxlen=max_capacity)
        self._lock = threading.Lock()
        self._fail_logging_for_test: bool = False  # simulated failure flag for safety tests

    def set_request_context(self, request_id: str, session_id: Optional[str] = None) -> None:
        try:
            _current_request_id.set(request_id)
            if session_id:
                _current_session_id.set(session_id)
        except Exception:
            pass

    def get_current_request_id(self) -> str:
        try:
            req_id = _current_request_id.get()
            if req_id:
                return req_id
        except Exception:
            pass
        return f"req-{uuid.uuid4().hex[:8]}"

    def get_current_session_id(self) -> Optional[str]:
        try:
            return _current_session_id.get()
        except Exception:
            return None

    def emit(
        self,
        event_type: str,
        message: str,
        *,
        request_id: Optional[str] = None,
        session_id: Optional[str] = None,
        status: str = "OK",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[DiagnosticEvent]:
        try:
            if self._fail_logging_for_test:
                raise RuntimeError("Simulated event logging failure")

            now = datetime.datetime.now(datetime.timezone.utc)
            ts_str = now.strftime("%H:%M:%S.%f")[:-3]
            ts_float = now.timestamp()

            req_id = request_id or self.get_current_request_id()
            sess_id = session_id or self.get_current_session_id()

            safe_meta: Dict[str, Any] = {}
            if metadata:
                try:
                    safe_meta = redaction.redact_dict_secrets(metadata)
                except Exception:
                    safe_meta = {}

            event = DiagnosticEvent(
                timestamp=ts_str,
                timestamp_ts=ts_float,
                request_id=req_id,
                session_id=sess_id,
                event_type=event_type,
                status=status,
                message=message,
                metadata=safe_meta,
            )

            with self._lock:
                self._events.append(event)
            return event
        except Exception:
            # Rule 8: Event logging MUST NEVER block or break command execution
            return None

    def get_events(
        self,
        limit: int = 100,
        request_id: Optional[str] = None,
        event_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        try:
            with self._lock:
                items = list(self._events)

            if request_id:
                items = [e for e in items if e.request_id == request_id]
            if event_type:
                items = [e for e in items if e.event_type == event_type]

            res = items[-limit:]
            return [e.model_dump() for e in res]
        except Exception:
            return []

    def clear(self) -> None:
        try:
            with self._lock:
                self._events.clear()
        except Exception:
            pass


_GLOBAL_EVENT_LOG = EventLogManager(max_capacity=500)


def emit_event(
    event_type: str,
    message: str,
    *,
    request_id: Optional[str] = None,
    session_id: Optional[str] = None,
    status: str = "OK",
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[DiagnosticEvent]:
    return _GLOBAL_EVENT_LOG.emit(
        event_type,
        message,
        request_id=request_id,
        session_id=session_id,
        status=status,
        metadata=metadata,
    )


def get_event_log() -> EventLogManager:
    return _GLOBAL_EVENT_LOG
