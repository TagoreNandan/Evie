"""
Diagnostic Event Log Tests for Evie Assistant.

Tests all 12 required test cases for the event logging infrastructure:
1. Event ordering
2. Correlation / request IDs
3. Multiple commands remaining distinguishable
4. Successful command event sequence
5. Blocked command event sequence
6. Failed command event sequence
7. Timeout event sequence
8. Exception event sequence
9. Voice recovery event sequence
10. Session reset event sequence
11. Bounded retention limit (max 500)
12. Logging failure safety (logging exception does not break execution)
"""

import pytest
from services.event_log import EventLogManager, DiagnosticEvent, ALL_EVENT_TYPES, emit_event, get_event_log


@pytest.fixture(autouse=True)
def reset_global_event_log():
    mgr = get_event_log()
    mgr.clear()
    mgr._fail_logging_for_test = False
    yield
    mgr.clear()
    mgr._fail_logging_for_test = False


def test_all_26_event_types_defined():
    assert len(ALL_EVENT_TYPES) == 26
    required_types = {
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
    }
    assert required_types.issubset(set(ALL_EVENT_TYPES))


def test_event_ordering():
    mgr = EventLogManager(max_capacity=100)
    e1 = mgr.emit("COMMAND_RECEIVED", "Cmd 1", request_id="req-1")
    e2 = mgr.emit("GOAL_STARTED", "Goal 1", request_id="req-1")
    e3 = mgr.emit("COMMAND_COMPLETED", "Completed 1", request_id="req-1")

    events = mgr.get_events()
    assert len(events) == 3
    assert events[0]["event_type"] == "COMMAND_RECEIVED"
    assert events[1]["event_type"] == "GOAL_STARTED"
    assert events[2]["event_type"] == "COMMAND_COMPLETED"
    assert events[0]["timestamp_ts"] <= events[1]["timestamp_ts"] <= events[2]["timestamp_ts"]


def test_correlation_request_ids():
    mgr = EventLogManager(max_capacity=100)
    mgr.set_request_context("req-abc-123", "sess-xyz")

    mgr.emit("COMMAND_RECEIVED", "Voice command")
    mgr.emit("OBSERVATION_COMPLETE", "AX tree read")

    events = mgr.get_events()
    assert len(events) == 2
    for ev in events:
        assert ev["request_id"] == "req-abc-123"
        assert ev["session_id"] == "sess-xyz"


def test_multiple_commands_remaining_distinguishable():
    mgr = EventLogManager(max_capacity=100)

    mgr.emit("COMMAND_RECEIVED", "Cmd A", request_id="req-A")
    mgr.emit("GOAL_STARTED", "Goal A", request_id="req-A")
    mgr.emit("COMMAND_COMPLETED", "Done A", request_id="req-A")

    mgr.emit("COMMAND_RECEIVED", "Cmd B", request_id="req-B")
    mgr.emit("GOAL_STARTED", "Goal B", request_id="req-B")
    mgr.emit("COMMAND_FAILED", "Failed B", request_id="req-B")

    events_a = mgr.get_events(request_id="req-A")
    events_b = mgr.get_events(request_id="req-B")

    assert len(events_a) == 3
    assert len(events_b) == 3
    assert all(e["request_id"] == "req-A" for e in events_a)
    assert all(e["request_id"] == "req-B" for e in events_b)


def test_successful_command_trace():
    mgr = EventLogManager(max_capacity=100)
    req_id = "req-success-1"

    mgr.emit("COMMAND_RECEIVED", "click button", request_id=req_id)
    mgr.emit("TRANSCRIPT_NORMALIZED", "click button", request_id=req_id)
    mgr.emit("GOAL_STARTED", "Goal started: click button", request_id=req_id)
    mgr.emit("TARGET_CONTEXT", "Frontmost context: App", request_id=req_id)
    mgr.emit("OBSERVATION_STARTED", "Observing AX", request_id=req_id)
    mgr.emit("OBSERVATION_COMPLETE", "AX observed", request_id=req_id)
    mgr.emit("RESOLUTION_STARTED", "Resolving target", request_id=req_id)
    mgr.emit("RESOLUTION_RESULT", "Resolved button", request_id=req_id)
    mgr.emit("ACTION_SELECTED", "CLICK_ELEMENT", request_id=req_id)
    mgr.emit("SAFETY_GATE", "ALLOW", request_id=req_id)
    mgr.emit("EXECUTION_STARTED", "Executing click", request_id=req_id)
    mgr.emit("EXECUTION_RESULT", "SUCCESS", request_id=req_id)
    mgr.emit("VERIFICATION_RESULT", "VERIFIED", request_id=req_id)
    mgr.emit("COMMAND_COMPLETED", "Goal completed", request_id=req_id)

    events = mgr.get_events(request_id=req_id)
    event_types = [e["event_type"] for e in events]
    expected_order = [
        "COMMAND_RECEIVED",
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
        "COMMAND_COMPLETED",
    ]
    assert event_types == expected_order


def test_blocked_command_trace():
    mgr = EventLogManager(max_capacity=100)
    req_id = "req-blocked-1"

    mgr.emit("COMMAND_RECEIVED", "delete system files", request_id=req_id)
    mgr.emit("GOAL_STARTED", "Goal started", request_id=req_id)
    mgr.emit("OBSERVATION_COMPLETE", "AX tree", request_id=req_id)
    mgr.emit("ACTION_SELECTED", "DELETE_FILE", request_id=req_id)
    mgr.emit("SAFETY_GATE", "Gate DENY - Operation prohibited", status="DENY", request_id=req_id)
    mgr.emit("COMMAND_BLOCKED", "Command blocked: Gate DENY", status="BLOCKED", request_id=req_id)

    events = mgr.get_events(request_id=req_id)
    assert events[-1]["event_type"] == "COMMAND_BLOCKED"
    assert events[-1]["status"] == "BLOCKED"


def test_failed_command_trace():
    mgr = EventLogManager(max_capacity=100)
    req_id = "req-fail-1"

    mgr.emit("COMMAND_RECEIVED", "click non-existent button", request_id=req_id)
    mgr.emit("GOAL_STARTED", "Goal started", request_id=req_id)
    mgr.emit("OBSERVATION_COMPLETE", "AX observed", request_id=req_id)
    mgr.emit("RESOLUTION_RESULT", "Target not found", status="FAILED", request_id=req_id)
    mgr.emit("COMMAND_FAILED", "Command failed: target not found", status="FAILED", request_id=req_id)

    events = mgr.get_events(request_id=req_id)
    assert events[-1]["event_type"] == "COMMAND_FAILED"
    assert events[-1]["status"] == "FAILED"


def test_timeout_trace():
    mgr = EventLogManager(max_capacity=100)
    req_id = "req-timeout-1"

    mgr.emit("COMMAND_RECEIVED", "long operation", request_id=req_id)
    mgr.emit("GOAL_STARTED", "Goal started", request_id=req_id)
    mgr.emit("OBSERVATION_STARTED", "Observing", request_id=req_id)
    mgr.emit("TIMEOUT", "Wall clock timeout exceeded", status="TIMEOUT", request_id=req_id)

    events = mgr.get_events(request_id=req_id)
    types = [e["event_type"] for e in events]
    assert "TIMEOUT" in types


def test_exception_trace():
    mgr = EventLogManager(max_capacity=100)
    req_id = "req-exc-1"

    mgr.emit("COMMAND_RECEIVED", "problematic command", request_id=req_id)
    mgr.emit("EXCEPTION", "AX observation failed with error", status="ERROR", request_id=req_id)
    mgr.emit("COMMAND_FAILED", "Command failed with exception", status="FAILED", request_id=req_id)

    events = mgr.get_events(request_id=req_id)
    types = [e["event_type"] for e in events]
    assert "EXCEPTION" in types
    assert "COMMAND_FAILED" in types


def test_voice_recovery_trace():
    mgr = EventLogManager(max_capacity=100)
    req_id = "req-voice-rec-1"

    mgr.emit("COMMAND_RECEIVED", "voice command", request_id=req_id)
    mgr.emit("RECOVERY_STARTED", "Worker process died, recovering runtime", request_id=req_id)
    mgr.emit("VOICE_STATE_CHANGED", "PROCESSING -> RECOVERING", request_id=req_id)
    mgr.emit("RECOVERY_COMPLETED", "Runtime recovery complete", request_id=req_id)

    events = mgr.get_events(request_id=req_id)
    types = [e["event_type"] for e in events]
    assert types == ["COMMAND_RECEIVED", "RECOVERY_STARTED", "VOICE_STATE_CHANGED", "RECOVERY_COMPLETED"]


def test_session_reset_trace():
    mgr = EventLogManager(max_capacity=100)
    mgr.emit("SESSION_RESET", "Session sess-1 reset", session_id="sess-1")
    mgr.emit("VOICE_STATE_CHANGED", "ACTIVE -> INACTIVE", session_id="sess-1")

    events = mgr.get_events()
    types = [e["event_type"] for e in events]
    assert "SESSION_RESET" in types
    assert "VOICE_STATE_CHANGED" in types


def test_bounded_retention():
    mgr = EventLogManager(max_capacity=10)
    for i in range(25):
        mgr.emit("COMMAND_RECEIVED", f"Message {i}", request_id=f"req-{i}")

    events = mgr.get_events(limit=100)
    assert len(events) == 10
    # oldest 15 items should have been dropped; item 15..24 remain
    assert events[0]["request_id"] == "req-15"
    assert events[-1]["request_id"] == "req-24"


def test_logging_failure_does_not_break_execution():
    mgr = EventLogManager(max_capacity=100)
    mgr._fail_logging_for_test = True

    # Rule 8: If logging fails, emit returns None and does not raise exception
    res = mgr.emit("COMMAND_RECEIVED", "Test message")
    assert res is None

    # Global helper emit_event must also be resilient
    _GLOBAL_LOG = get_event_log()
    _GLOBAL_LOG._fail_logging_for_test = True
    result = emit_event("COMMAND_RECEIVED", "Will fail silently")
    assert result is None
    _GLOBAL_LOG._fail_logging_for_test = False
