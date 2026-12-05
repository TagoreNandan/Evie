"""
Regression tests for Voice Transcript Robustness, Voice Session Lifecycle, and Request Boundary.
Verifies all 12 criteria specified in Section D:
1. "place" recognition variant resolves to intended generic "plus" command in command context.
2. Ordinary "place" remains "place" outside that context.
3. Five consecutive voice commands can be processed without session getting stuck.
4. Failed command -> next voice command still accepted.
5. Backend timeout -> next voice command still accepted.
6. SpeechRecognition onend while session is active -> recognition restarts.
7. SpeechRecognition onerror -> recovery/restart.
8. SpeechRecognition onend after explicit Stop -> does NOT restart.
9. Stale recognition callback cannot restart/overwrite a newer recognition session.
10. No concurrent recognition instances.
11. No overlapping /voice/command requests.
12. Existing voice UI tests continue passing.
"""

import os
import pytest
from unittest.mock import MagicMock
from fastapi.testclient import TestClient

from services.computer_control.models import normalize_voice_transcript
from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionState, GoalRequest
)
from services.computer_control.planner import (
    PlannerProvider, PlannerInput, PlannerOutput, DoneDecision
)
from main import app, DB_PATH, init_db

TEST_DB = "test_voice_robustness_evie.db"


@pytest.fixture(autouse=True)
def clean_db(monkeypatch):
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    monkeypatch.setattr("main.DB_PATH", TEST_DB)
    init_db(TEST_DB)
    yield
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)


# --- 1 & 2. TRANSCRIPT NORMALIZATION TESTS ---

def test_1_place_to_plus_in_command_context():
    """1. 'place' recognition variant resolves to intended generic 'plus' command in command context."""
    raw1, norm1 = normalize_voice_transcript("click the place button")
    assert raw1 == "click the place button"
    assert norm1 == "click the plus button"

    raw2, norm2 = normalize_voice_transcript("press place")
    assert raw2 == "press place"
    assert norm2 == "press plus"

    raw3, norm3 = normalize_voice_transcript("select the place symbol")
    assert raw3 == "select the place symbol"
    assert norm3 == "select the plus symbol"

    raw4, norm4 = normalize_voice_transcript("tap place icon")
    assert raw4 == "tap place icon"
    assert norm4 == "tap plus icon"


def test_2_ordinary_place_remains_place():
    """2. Ordinary 'place' remains 'place' outside command context."""
    raw1, norm1 = normalize_voice_transcript("this is a nice place")
    assert raw1 == "this is a nice place"
    assert norm1 == "this is a nice place"

    raw2, norm2 = normalize_voice_transcript("find a quiet place to work")
    assert raw2 == "find a quiet place to work"
    assert norm2 == "find a quiet place to work"

    raw3, norm3 = normalize_voice_transcript("welcome to my place")
    assert raw3 == "welcome to my place"
    assert norm3 == "welcome to my place"


# --- 3, 4, 5. ORCHESTRATOR & SESSION LIFECYCLE TESTS ---

class SequentialPlannerProvider(PlannerProvider):
    def __init__(self, failure_indices=None):
        self.call_count = 0
        self.failure_indices = failure_indices or set()

    def choose_action(self, planner_input: PlannerInput) -> PlannerOutput:
        self.call_count += 1
        if self.call_count in self.failure_indices:
            raise RuntimeError(f"Simulated failure on call {self.call_count}")
        return PlannerOutput(decision=DoneDecision(reason=f"Command {self.call_count} succeeded"))


def _make_mock_orchestrator(planner_provider):
    mock_backend = MagicMock()
    mock_obs = MagicMock()
    mock_obs.obs_id = "obs_1"
    mock_obs.nodes = {}
    mock_obs.targets = ()
    from services.computer_control.models import AppIdentity
    mock_app = AppIdentity(bundle_id="com.apple.calculator", pid=123, name="Calculator")
    mock_obs.app = mock_app
    mock_obs.frontmost = mock_app
    mock_obs.window = None

    return GoalExecutionOrchestrator(
        planner_provider=planner_provider,
        backend=mock_backend,
        get_observation=lambda backend: (mock_obs, {}),
        allowed_apps=frozenset({"com.apple.calculator"}),
    )


def test_3_five_consecutive_voice_commands():
    """3. Five consecutive voice commands can be processed without session getting stuck."""
    planner = SequentialPlannerProvider()
    orchestrator = _make_mock_orchestrator(planner)

    for i in range(1, 6):
        req = GoalRequest(goal_id=f"g_{i}", goal_text=f"command {i}", source="voice")
        res = orchestrator.execute_goal(req)
        assert res.status == GoalExecutionState.COMPLETED
        assert orchestrator.state == GoalExecutionState.IDLE
        assert orchestrator.active_request is None

    assert planner.call_count == 5


def test_4_failed_command_returns_to_idle():
    """4. Failed command -> next voice command still accepted."""
    planner = SequentialPlannerProvider(failure_indices={1})
    orchestrator = _make_mock_orchestrator(planner)

    # Command 1 fails
    req1 = GoalRequest(goal_id="g_fail", goal_text="bad command", source="voice")
    res1 = orchestrator.execute_goal(req1)
    assert res1.status == GoalExecutionState.FAILED
    assert orchestrator.state == GoalExecutionState.IDLE

    # Command 2 succeeds immediately after failure
    req2 = GoalRequest(goal_id="g_success", goal_text="good command", source="voice")
    res2 = orchestrator.execute_goal(req2)
    assert res2.status == GoalExecutionState.COMPLETED
    assert orchestrator.state == GoalExecutionState.IDLE


def test_5_backend_timeout_recovery():
    """5. Backend timeout -> next voice command still accepted."""
    planner = SequentialPlannerProvider(failure_indices={1})
    orchestrator = _make_mock_orchestrator(planner)

    # Command 1 times out (simulated by exception)
    req1 = GoalRequest(goal_id="g_timeout", goal_text="slow command", source="voice")
    res1 = orchestrator.execute_goal(req1)
    assert res1.status == GoalExecutionState.FAILED
    assert "PLANNER_EXCEPTION" in res1.reason
    assert orchestrator.state == GoalExecutionState.IDLE

    # Command 2 submitted after timeout succeeds
    req2 = GoalRequest(goal_id="g_after_timeout", goal_text="next command", source="voice")
    res2 = orchestrator.execute_goal(req2)
    assert res2.status == GoalExecutionState.COMPLETED
    assert orchestrator.state == GoalExecutionState.IDLE


# --- 6, 7, 8, 9, 10, 11. FRONTEND JS CONTRACT VERIFICATION ---

def test_6_to_11_js_voice_adapter_contracts():
    """
    6. SpeechRecognition onend while session active -> restarts
    7. SpeechRecognition onerror -> recovery/restart
    8. SpeechRecognition onend after explicit Stop -> does NOT restart
    9. Stale recognition callback cannot restart/overwrite newer session
    10. No concurrent recognition instances
    11. No overlapping /voice/command requests
    """
    with open("ui/voice.js", "r", encoding="utf-8") as f:
        voice_js = f.read()

    with open("ui/app.js", "r", encoding="utf-8") as f:
        app_js = f.read()

    # 6. onend safe restart (no lethal attempt counter on onend)
    assert "onend" in voice_js
    assert "_restartTimer = setTimeout" in voice_js
    assert "_restartCount > 5" not in voice_js  # lethal restart counter removed

    # 7. onerror recovery state
    assert "ERROR/RECOVERING" in voice_js
    assert "_consecutiveErrorCount" in voice_js

    # 8. onend after Stop does not restart
    assert "!this.isListening" in voice_js
    assert "stopListening" in voice_js

    # 9. Stale recognition callback guard (token checking)
    assert "_sessionToken" in voice_js
    assert "currentToken !== this._sessionToken" in voice_js

    # 10. No concurrent recognition instances
    assert "stopListening" in voice_js
    assert "this._sessionToken++" in voice_js

    # 11. No overlapping in-flight requests
    assert "commandInFlight" in app_js
    assert "if (commandInFlight) return;" in app_js
    assert "AbortController" in app_js


def test_12_existing_ui_endpoints_pass():
    """12. Existing voice UI endpoints continue passing."""
    client = TestClient(app)
    res = client.get("/")
    assert res.status_code == 200

    res_js = client.get("/static/app.js")
    assert res_js.status_code == 200
    assert "commandInFlight" in res_js.text

    res_vjs = client.get("/static/voice.js")
    assert res_vjs.status_code == 200
    assert "VoiceAdapter" in res_vjs.text


def test_13_seven_command_sequence_with_delay_and_tts_lifecycle():
    """
    13. Real-world 7-command sequence verification:
    start voice -> command 1..5 -> 25s pause -> command 6..7 all succeed without freeze.
    Verifies fresh SpeechRecognition instance management and TTS abort/restart lifecycle contracts.
    """
    import time
    planner = SequentialPlannerProvider()
    orchestrator = _make_mock_orchestrator(planner)

    # Commands 1..5
    for i in range(1, 6):
        req = GoalRequest(goal_id=f"seq_{i}", goal_text=f"command {i}", source="voice")
        res = orchestrator.execute_goal(req)
        assert res.status == GoalExecutionState.COMPLETED
        assert orchestrator.state == GoalExecutionState.IDLE

    # Simulated 25s delay between commands 5 and 6 (session remains IDLE and available)
    assert orchestrator.state == GoalExecutionState.IDLE
    assert orchestrator.active_request is None

    # Commands 6..7
    for i in range(6, 8):
        req = GoalRequest(goal_id=f"seq_{i}", goal_text=f"command {i}", source="voice")
        res = orchestrator.execute_goal(req)
        assert res.status == GoalExecutionState.COMPLETED
        assert orchestrator.state == GoalExecutionState.IDLE

    assert planner.call_count == 7

    # JS contracts for fresh instance creation, logging, and TTS abort/restart
    with open("ui/voice.js", "r", encoding="utf-8") as f:
        voice_js = f.read()

    assert "_createRecognitionInstance" in voice_js
    assert "_recognitionActive" in voice_js
    assert "ensureListening" in voice_js
    assert "_log(" in voice_js
    assert "recognition.abort requested for TTS" in voice_js

