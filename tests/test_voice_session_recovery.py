import pytest
from unittest.mock import MagicMock

from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionState, GoalRequest
)
from services.computer_control.planner import (
    PlannerProvider, PlannerInput, PlannerOutput, CannotProceedDecision, DoneDecision, ActionDecision
)
from services.computer_control.models import UniversalAction, Op, ClickElementArgs
from services.computer_control.resolver import SemanticTargetSpec


class FailingPlannerProvider(PlannerProvider):
    def __init__(self):
        self.call_count = 0

    def choose_action(self, planner_input: PlannerInput) -> PlannerOutput:
        self.call_count += 1
        if self.call_count == 1:
            raise RuntimeError("Simulated timeout/failure during decision")
        return PlannerOutput(decision=DoneDecision(reason="Recovery command succeeded"))


def test_voice_session_timeout_and_recovery():
    """
    Focused regression test proving:
    1. Voice command starts
    2. Command times out/fails
    3. Session returns to usable state (state resets to IDLE)
    4. Next voice command is accepted successfully!
    """
    provider = FailingPlannerProvider()
    mock_backend = MagicMock()
    
    # Simple mock observation returning 1 root node
    mock_obs = MagicMock()
    mock_obs.obs_id = "obs_recovery_1"
    mock_obs.nodes = {}
    mock_obs.targets = ()
    from services.computer_control.models import AppIdentity
    mock_app = AppIdentity(bundle_id="com.apple.calculator", pid=123, name="Calculator")
    mock_obs.app = mock_app
    mock_obs.frontmost = mock_app
    mock_obs.window = None

    get_obs = lambda backend: (mock_obs, {})

    orchestrator = GoalExecutionOrchestrator(
        planner_provider=provider,
        backend=mock_backend,
        get_observation=get_obs,
        allowed_apps=frozenset({"com.apple.calculator"}),
    )

    # 1 & 2: First command fails/times out
    req1 = GoalRequest(goal_id="g1", goal_text="click invalid button", source="voice")
    res1 = orchestrator.execute_goal(req1)

    assert res1.status == GoalExecutionState.FAILED
    assert "PLANNER_EXCEPTION" in res1.reason

    # 3: Verify orchestrator state is cleanly reset to IDLE and not locked as BUSY
    assert orchestrator.state == GoalExecutionState.IDLE
    assert orchestrator.active_request is None

    # 4: Next voice command is submitted and completes successfully
    req2 = GoalRequest(goal_id="g2", goal_text="click valid button", source="voice")
    res2 = orchestrator.execute_goal(req2)

    assert res2.status == GoalExecutionState.COMPLETED
    assert res2.reason == "DONE: Recovery command succeeded"
    assert orchestrator.state == GoalExecutionState.IDLE
