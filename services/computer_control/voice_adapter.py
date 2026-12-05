"""
Voice Goal Adapter for Evie Computer Control (Phase 7A).

Thin input adapter connecting voice speech recognition / IPC to the authoritative
Unified GoalExecutionOrchestrator.

CONVERT VOICE TEXT -> GoalRequest(source="voice") -> GoalExecutionOrchestrator

This module performs NO keyword routing, NO direct OS calls, NO direct action execution,
NO LLM prompt generation, and NO Safety Gate bypasses.
"""

import re
import uuid
from typing import Any, Dict, Optional, Tuple

from pydantic import Field, model_validator

from services.event_log import emit_event, get_event_log, set_active_raw_command
from services.computer_control.models import _Strict, normalize_voice_transcript
from services.computer_control.planner import AskDecision
from services.computer_control.goal_orchestrator import (
    GoalExecutionOrchestrator, GoalExecutionResult, GoalExecutionState, GoalRequest
)


class VoiceGoalResult(_Strict):
    """Bounded result object returned by VoiceGoalAdapter."""
    goal_id: str = Field(..., max_length=64)
    status: str = Field(..., max_length=64)
    turn_count: int = Field(0, ge=0)
    clarification_count: int = Field(0, ge=0)
    reason: str = Field("", max_length=500)
    question: Optional[str] = Field(None, max_length=300)
    error: Optional[str] = Field(None, max_length=200)
    orchestrator_result: Optional[GoalExecutionResult] = None


class VoiceGoalAdapter:
    """
    Thin voice adapter that normalizes untrusted speech input and forwards it to the
    GoalExecutionOrchestrator as a normalized GoalRequest with source="voice".
    """

    def __init__(
        self,
        orchestrator: GoalExecutionOrchestrator,
        max_input_length: int = 500
    ):
        self._orchestrator = orchestrator
        self.max_input_length = max_input_length

    @property
    def orchestrator(self) -> GoalExecutionOrchestrator:
        return self._orchestrator

    def process_voice_input(
        self,
        voice_text: str,
        goal_id: Optional[str] = None,
        session_id: str = "default_session",
        metadata: Optional[Dict[str, Any]] = None
    ) -> VoiceGoalResult:
        """
        Validates untrusted voice text and submits it to GoalExecutionOrchestrator.
        """
        set_active_raw_command(voice_text)
        print("1 COMMAND_RECEIVED")
        if not voice_text or not isinstance(voice_text, str) or not voice_text.strip():
            return VoiceGoalResult(
                goal_id=goal_id or "",
                status="INVALID_INPUT",
                error="EMPTY_VOICE_INPUT",
                reason="Voice input text is empty or missing"
            )

        text_clean = " ".join(voice_text.strip().split())
        if len(text_clean) > self.max_input_length:
            return VoiceGoalResult(
                goal_id=goal_id or "",
                status="INVALID_INPUT",
                error="VOICE_INPUT_TOO_LONG",
                reason=f"Voice input exceeds maximum length of {self.max_input_length} characters"
            )

        gid = goal_id if (goal_id and goal_id.strip()) else f"voice-{uuid.uuid4().hex[:8]}"
        get_event_log().set_request_context(gid, session_id)

        raw_transcript, norm_transcript = normalize_voice_transcript(text_clean)
        emit_event("COMMAND_RECEIVED", f"Voice command received: {text_clean}", request_id=gid, session_id=session_id)
        emit_event("TRANSCRIPT_RAW", f"Raw transcript: {raw_transcript}", request_id=gid, session_id=session_id)
        emit_event("TRANSCRIPT_NORMALIZED", f"Normalized transcript: {norm_transcript}", request_id=gid, session_id=session_id)

        req_meta = dict(metadata) if metadata else {}
        req_meta["raw_transcript"] = raw_transcript
        if norm_transcript != raw_transcript:
            req_meta["normalized_transcript"] = norm_transcript

        # Construct normalized GoalRequest with source="voice"
        goal_req = GoalRequest(
            goal_id=gid,
            goal_text=norm_transcript,
            source="voice",
            session_id=session_id,
            metadata=req_meta
        )

        orch_res = self._orchestrator.execute_goal(goal_req)
        return self._format_result(orch_res)

    def resume_clarification(
        self,
        goal_id: str,
        user_response: str
    ) -> VoiceGoalResult:
        """
        Validates user clarification text and resumes goal execution via the orchestrator.
        """
        if not goal_id or not isinstance(goal_id, str) or not goal_id.strip():
            return VoiceGoalResult(
                goal_id="",
                status="INVALID_INPUT",
                error="MISSING_GOAL_ID",
                reason="Goal ID is required for clarification resume"
            )

        if not user_response or not isinstance(user_response, str) or not user_response.strip():
            return VoiceGoalResult(
                goal_id=goal_id,
                status="INVALID_INPUT",
                error="EMPTY_CLARIFICATION",
                reason="Clarification response text is empty"
            )

        text_clean = " ".join(user_response.strip().split())
        if len(text_clean) > self.max_input_length:
            return VoiceGoalResult(
                goal_id=goal_id,
                status="INVALID_INPUT",
                error="CLARIFICATION_TOO_LONG",
                reason=f"Clarification text exceeds maximum length of {self.max_input_length} characters"
            )

        orch_res = self._orchestrator.resume_with_clarification(goal_id, text_clean)
        return self._format_result(orch_res)

    def cancel_goal(self, goal_id: str) -> VoiceGoalResult:
        """
        Cancels an active goal via the orchestrator.
        """
        if not goal_id or not isinstance(goal_id, str) or not goal_id.strip():
            return VoiceGoalResult(
                goal_id="",
                status="INVALID_INPUT",
                error="MISSING_GOAL_ID",
                reason="Goal ID is required for cancellation"
            )

        orch_res = self._orchestrator.cancel_goal(goal_id)
        return self._format_result(orch_res)

    def _format_result(self, res: GoalExecutionResult) -> VoiceGoalResult:
        status_map = {
            GoalExecutionState.COMPLETED: "COMPLETED",
            GoalExecutionState.WAITING_FOR_USER: "ASK",
            GoalExecutionState.CANNOT_PROCEED: "CANNOT_PROCEED",
            GoalExecutionState.BLOCKED: "BLOCKED",
            GoalExecutionState.CANCELLED: "CANCELLED",
            GoalExecutionState.BUSY: "BUSY",
            GoalExecutionState.BUDGET_EXCEEDED: "BUDGET_EXCEEDED",
            GoalExecutionState.FAILED: "FAILED",
        }

        status_str = status_map.get(res.status, res.status.value)
        question_text = None

        if res.final_decision and isinstance(res.final_decision, AskDecision):
            question_text = res.final_decision.question

        return VoiceGoalResult(
            goal_id=res.goal_id,
            status=status_str,
            turn_count=res.turn_count,
            clarification_count=res.clarification_count,
            reason=res.reason,
            question=question_text,
            orchestrator_result=res
        )
