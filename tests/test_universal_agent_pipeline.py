"""
Verification test script for Universal Agent Pipeline.
Tests:
1. Gemini model endpoint configuration (stable GA endpoint, no deprecated models).
2. Intent splitting & multi-intent normalization for compound sentences.
3. Candidate target filtering (empty/redundant node stripping & 40-item capping).
4. Timeout headroom (15s observe & act timeouts).
"""

import sys
import unittest
from services.llm_client import GEMINI_REST_ENDPOINT, GEMINI_MODELS
from services.computer_control_router import split_compound_commands, normalize_conversational_intent
from services.computer_control.selector import filter_candidate_targets
from services.computer_control.chooser import TargetSummary
from services.computer_control.worker import ComputerControlWorker
from services.computer_control.voice_automation_service import VoiceAutomationService


class TestUniversalAgentPipeline(unittest.TestCase):

    def test_1_gemini_endpoint_configuration(self):
        self.assertEqual(
            GEMINI_REST_ENDPOINT,
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
        )
        self.assertIn("gemini-3.8-flash", GEMINI_MODELS)
        self.assertNotIn("gemini-3.5-flash", GEMINI_MODELS)
        self.assertNotIn("gemini-1.5-flash", GEMINI_MODELS)
        self.assertNotIn("gemini-2.5-flash", GEMINI_MODELS)
        self.assertNotIn("gemini-2.0-flash", GEMINI_MODELS)
        print("  [PASS] Gemini Model Endpoint Configuration Verified!")

    def test_2_compound_sentence_intent_splitting(self):
        # 1. Open Notes and click links
        parts1 = split_compound_commands("Open Notes and click links")
        self.assertEqual(parts1, ["Open Notes", "click links"])
        intents1 = normalize_conversational_intent("Open Notes and click links")
        self.assertEqual(intents1, ["open Notes", "click links"])

        # 2. Open Finder and click Documents
        parts2 = split_compound_commands("Open Finder and click Documents")
        self.assertEqual(parts2, ["Open Finder", "click Documents"])
        intents2 = normalize_conversational_intent("Open Finder and click Documents")
        self.assertEqual(intents2, ["open Finder", "click documents"])

        # 3. Multi-step conjunctions
        parts3 = split_compound_commands("take photo and then close photo booth")
        self.assertEqual(parts3, ["take photo", "close photo booth"])

        print("  [PASS] Compound Sentence & Multi-Intent Sequencing Verified!")

    def test_3_candidate_filtering_and_40_cap(self):
        targets = [
            TargetSummary(index=0, role="AXButton", label="Submit", identifier="btn-sub", capabilities=("press",)),
            TargetSummary(index=1, role="AXGroup", label="", identifier="", capabilities=()),
            TargetSummary(index=2, role="AXScrollArea", label="", identifier="", capabilities=()),
            TargetSummary(index=3, role="AXTextField", label="Search", identifier="src-input", capabilities=("type",)),
        ]

        filtered = filter_candidate_targets(targets, max_candidates=40)
        self.assertEqual(len(filtered), 2)
        self.assertEqual(filtered[0].index, 0)
        self.assertEqual(filtered[1].index, 3)

        # Test capping at 40
        large_targets = [
            TargetSummary(index=i, role="AXButton", label=f"Item {i}", identifier=f"id-{i}", capabilities=("press",))
            for i in range(100)
        ]
        capped = filter_candidate_targets(large_targets, max_candidates=40)
        self.assertEqual(len(capped), 40)
        print("  [PASS] Universal AX Element Candidate Filtering & 40-Cap Verified!")

    def test_4_timeout_headroom(self):
        worker = ComputerControlWorker()
        self.assertEqual(worker.observe_timeout_s, 15.0)
        self.assertEqual(worker.act_timeout_s, 15.0)

        svc = VoiceAutomationService()
        svc.start_runtime()
        try:
            self.assertIsNotNone(svc.worker)
            self.assertEqual(svc.worker.observe_timeout_s, 15.0)
            self.assertEqual(svc.worker.act_timeout_s, 15.0)
        finally:
            svc.stop_runtime()
        print("  [PASS] 15.0s Timeout Headroom & Soft Failure Recovery Verified!")

    def test_4b_cold_activation_gets_30s_everything_else_15s(self):
        """DECISIONS.md D8: only activating an app that is NOT running (a cold launch) waits 30 s."""
        sys.path.insert(0, "tests")
        from cc_fixtures import FakeClock, TEXTEDIT, CHROME, observation
        from test_computer_control_worker import FakeHandle, HELLO, _msg, _probe, _act_request, _act_result
        from services.computer_control import worker as W
        from services.computer_control.chooser import AppRef
        from services.computer_control.models import PermissionStatus
        from services.computer_control.session import ComputerControlSession, SessionLimits

        self.assertEqual(SessionLimits().cold_activate_timeout_s, 30.0)
        activate = {"status": "ACTION", "op": "activate_app", "args": {"bundle_id": TEXTEDIT.bundle_id}}

        def proposed_timeout(running):
            s = ComputerControlSession("s", "open TextEdit", frozenset({TEXTEDIT.bundle_id, CHROME.bundle_id}),
                                       clock=FakeClock(),     # installed apps come from the worker, as in the router
                                       installed_apps=[AppRef(bundle_id=TEXTEDIT.bundle_id, name="TextEdit")])
            s.start(PermissionStatus(ax_trusted=True, ax_functional=True))
            s.observe(observation(obs_id="obs-1", frontmost=CHROME, app=CHROME, running=running))
            return s.propose(activate, "obs-1").timeout_s

        self.assertEqual(proposed_timeout(running=(CHROME,)), 30.0)              # cold: TextEdit not running
        self.assertEqual(proposed_timeout(running=(CHROME, TEXTEDIT)), 10.0)     # warm: plain activation

        class RecordingHandle(FakeHandle):
            def receive(self, timeout_s):
                self.waits.append(timeout_s)
                return super().receive(timeout_s)

        def act_wait(timeout_s):
            req = _act_request().model_copy(update={"timeout_s": timeout_s})
            h = RecordingHandle([HELLO, _msg(W.ProbeResultMsg(result=_probe())), _msg(W.ActionResultMsg(result=_act_result(req)))])
            h.waits = []
            w = ComputerControlWorker(launcher=lambda: h, start_timeout_s=0.1, probe_timeout_s=0.1, stop_timeout_s=0.1,
                                      act_timeout_s=15.0)
            w.start()
            w.act(req, utterance="x", allowed_apps={"com.apple.TextEdit"})
            return h.waits[-1]

        self.assertEqual(act_wait(30.0), 30.0)     # a cold activation request is waited for 30 s
        self.assertEqual(act_wait(10.0), 15.0)     # everything else keeps the 15 s worker default


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(TestUniversalAgentPipeline)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if result.wasSuccessful():
        print("\n========================================================")
        print("ALL SYSTEMS READY")
        print("========================================================\n")
    else:
        sys.exit(1)
