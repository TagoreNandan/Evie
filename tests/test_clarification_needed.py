"""
Unit and Integration Tests for CLARIFICATION_NEEDED Graceful Confidence Gates.
"""

import time
import unittest
from unittest.mock import MagicMock

from services.computer_control.chooser import AppRef, ChooserInput, TargetSummary
from services.computer_control.fast_path import fast_path
from services.computer_control.models import SettleStatus
from services.computer_control.session import ComputerControlSession, SessionState
from services.computer_control_router import question_for, reply_for


class _Clock:
    def now(self) -> float:
        return time.monotonic()


class TestClarificationNeeded(unittest.TestCase):
    def test_question_for_clarification_reasons(self):
        self.assertEqual(
            question_for("CONTROL_NOT_FOUND"),
            "I couldn't find that control. Which button should I click?"
        )
        self.assertEqual(
            question_for("NO_TEXT_TARGET"),
            "I couldn't find a text field. Where should I type?"
        )
        self.assertEqual(
            question_for("NO_SCROLLABLE_AREA"),
            "I couldn't find a scrollable area. Which section should I scroll?"
        )

    def test_reply_for_clarification_needed_state(self):
        summary = {
            "status": "SESSION_ENDED",
            "final_state": "CLARIFICATION_NEEDED",
            "ask_reason": "CONTROL_NOT_FOUND",
        }
        self.assertEqual(
            reply_for(summary),
            "I couldn't find that control. Which button should I click?"
        )

    def _mock_observation(self, obs_id="obs1"):
        mock_obs = MagicMock()
        mock_obs.obs_id = obs_id
        mock_obs.taken_at = 1.0
        mock_obs.settle = MagicMock()
        mock_obs.settle.status = SettleStatus.SETTLED
        mock_obs.degraded = False
        mock_obs.frontmost = None
        mock_obs.window = None
        return mock_obs

    def test_session_transitions_to_clarification_needed_on_control_not_found(self):
        ci = ChooserInput(
            obs_id="obs1",
            utterance="click NonExistentButton",
            app=AppRef(bundle_id="com.apple.TextEdit", name="TextEdit"),
            targets=(
                TargetSummary(index=0, role="AXButton", label="Cancel", ops=("click_element",)),
                TargetSummary(index=1, role="AXButton", label="Save", ops=("click_element",)),
            ),
            step=1,
            budget_remaining=10
        )
        res = fast_path(ci)
        self.assertEqual(res.kind, "DECISION")
        self.assertEqual(res.decision["status"], "BLOCKED")
        self.assertEqual(res.decision["reason"], "CONTROL_NOT_FOUND")

        session = ComputerControlSession(
            session_id="s1",
            utterance="click NonExistentButton",
            allowed_apps=frozenset({"com.apple.TextEdit"}),
            clock=_Clock()
        )
        permission = MagicMock(ok=True)
        session.start(permission)

        mock_obs = self._mock_observation("obs1")
        session.observe(mock_obs)

        session.propose(res.decision, "obs1")
        self.assertEqual(session.state, SessionState.CLARIFICATION_NEEDED)
        self.assertEqual(session.ask_reason, "CONTROL_NOT_FOUND")
        self.assertEqual(session.question, "I couldn't find that control. Which button should I click?")

    def test_session_transitions_to_clarification_needed_on_no_text_target(self):
        ci = ChooserInput(
            obs_id="obs1",
            utterance="type Hello World",
            app=AppRef(bundle_id="com.apple.TextEdit", name="TextEdit"),
            targets=(
                TargetSummary(index=0, role="AXButton", label="Cancel", ops=("click_element",)),
            ),
            step=1,
            budget_remaining=10
        )
        res = fast_path(ci)
        self.assertEqual(res.kind, "DECISION")
        self.assertEqual(res.decision["status"], "BLOCKED")
        self.assertEqual(res.decision["reason"], "NO_TEXT_TARGET")

        session = ComputerControlSession(
            session_id="s2",
            utterance="type Hello World",
            allowed_apps=frozenset({"com.apple.TextEdit"}),
            clock=_Clock()
        )
        permission = MagicMock(ok=True)
        session.start(permission)

        mock_obs = self._mock_observation("obs1")
        session.observe(mock_obs)

        session.propose(res.decision, "obs1")
        self.assertEqual(session.state, SessionState.CLARIFICATION_NEEDED)
        self.assertEqual(session.ask_reason, "NO_TEXT_TARGET")
        self.assertEqual(session.question, "I couldn't find a text field. Where should I type?")

    def test_session_transitions_to_clarification_needed_on_no_scrollable_area(self):
        ci = ChooserInput(
            obs_id="obs1",
            utterance="scroll down",
            app=AppRef(bundle_id="com.apple.TextEdit", name="TextEdit"),
            targets=(
                TargetSummary(index=0, role="AXButton", label="Cancel", ops=("click_element",)),
            ),
            step=1,
            budget_remaining=10
        )
        res = fast_path(ci)
        self.assertEqual(res.kind, "DECISION")
        self.assertEqual(res.decision["status"], "BLOCKED")
        self.assertEqual(res.decision["reason"], "NO_SCROLLABLE_AREA")

        session = ComputerControlSession(
            session_id="s3",
            utterance="scroll down",
            allowed_apps=frozenset({"com.apple.TextEdit"}),
            clock=_Clock()
        )
        permission = MagicMock(ok=True)
        session.start(permission)

        mock_obs = self._mock_observation("obs1")
        session.observe(mock_obs)

        session.propose(res.decision, "obs1")
        self.assertEqual(session.state, SessionState.CLARIFICATION_NEEDED)
        self.assertEqual(session.ask_reason, "NO_SCROLLABLE_AREA")
        self.assertEqual(session.question, "I couldn't find a scrollable area. Which section should I scroll?")

    def test_safety_gate_disabled_control_remains_blocked(self):
        ci = ChooserInput(
            obs_id="obs1",
            utterance="click DisabledBtn",
            app=AppRef(bundle_id="com.apple.TextEdit", name="TextEdit"),
            targets=(
                TargetSummary(index=0, role="AXButton", label="DisabledBtn", enabled=False, ops=("click_element",)),
            ),
            step=1,
            budget_remaining=10
        )
        res = fast_path(ci)
        self.assertEqual(res.kind, "DECISION")
        self.assertEqual(res.decision["status"], "BLOCKED")
        self.assertEqual(res.decision["reason"], "CONTROL_DISABLED")

        session = ComputerControlSession(
            session_id="s4",
            utterance="click DisabledBtn",
            allowed_apps=frozenset({"com.apple.TextEdit"}),
            clock=_Clock()
        )
        permission = MagicMock(ok=True)
        session.start(permission)

        mock_obs = self._mock_observation("obs1")
        session.observe(mock_obs)

        session.propose(res.decision, "obs1")
        self.assertEqual(session.state, SessionState.BLOCKED)


if __name__ == "__main__":
    unittest.main()
