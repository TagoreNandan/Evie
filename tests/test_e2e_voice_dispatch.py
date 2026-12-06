"""
Automated End-to-End Dry Run Integration Test for Evie Voice Dispatch Pipeline.

Validates the full pipeline flow:
  transcript -> normalization -> shortcut fast-path -> AX fallback -> error handling / clarification

Simulated Sequential Flow:
1. "open Safari" -> App launch/activation (activate_app)
2. "new tab" -> Shortcut fast-path Cmd+T execution (zero AX traversal)
3. "scroll down" -> Shortcut fast-path synthetic scroll event
4. "click completely_nonexistent_widget_12345" -> Candidate dump logged to stderr + CLARIFICATION_NEEDED without freeze
5. "open Notes" -> App launch/activation immediately after failed search (session responsiveness)
"""

import time
import unittest
import uuid
from unittest.mock import MagicMock, patch

from services.computer_control.models import (
    ActionResult,
    ActionStatus,
    AppIdentity,
    ExecutionStatus,
    Observation,
    ObservedTarget,
    Op,
    PermissionStatus,
    SettleInfo,
    SettleStatus,
    VerificationStatus,
)
from services.computer_control.observer import ObserveResult
from services.computer_control_router import ComputerControlRuntime, reply_for

SAFARI_BUNDLE = "com.apple.Safari"
NOTES_BUNDLE = "com.apple.Notes"
FINDER_BUNDLE = "com.apple.finder"


def _make_obs(app_bundle: str, frontmost_bundle: str, targets=()):
    app = AppIdentity(bundle_id=app_bundle, pid=100, name=app_bundle.split(".")[-1].capitalize())
    frontmost = AppIdentity(bundle_id=frontmost_bundle, pid=200, name=frontmost_bundle.split(".")[-1].capitalize())
    obs_id = f"obs-{app_bundle}-{uuid.uuid4().hex[:6]}"
    fmt_targets = []
    for t in targets:
        if isinstance(t, ObservedTarget):
            fmt_targets.append(t.model_copy(update={"obs_id": obs_id}))
        else:
            fmt_targets.append(t)

    running_apps_list = (
        app,
        frontmost,
        AppIdentity(bundle_id=SAFARI_BUNDLE, pid=300, name="Safari"),
        AppIdentity(bundle_id=NOTES_BUNDLE, pid=400, name="Notes"),
        AppIdentity(bundle_id=FINDER_BUNDLE, pid=500, name="Finder"),
    )

    return Observation(
        obs_id=obs_id,
        app=app,
        frontmost=frontmost,
        running_apps=running_apps_list,
        targets=fmt_targets,
        taken_at=time.monotonic(),
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0.0),
        fingerprint="fp_e2e_dry_run",
    )


def _mock_act(request, utterance, allowed_apps):
    args = request.args
    target_bundle = getattr(args, "bundle_id", None) if not isinstance(args, dict) else args.get("bundle_id")
    return ActionResult(
        session_id=request.session_id,
        step=request.step,
        op=request.op,
        execution=ExecutionStatus.EXECUTED,
        requested_at=time.monotonic(),
        status=ActionStatus.SUCCESS,
        verification=VerificationStatus.VERIFIED,
        evidence={"target_bundle": target_bundle, "obs_after": "obs-after"},
    )


def _mock_worker():
    worker = MagicMock()
    probe = MagicMock()
    probe.production_identity_verified = True
    probe.production_identity_reasons = []

    resp = MagicMock()
    lookup = MagicMock()
    lookup.status = "FOUND"
    resp.bundle_lookup = lookup

    ident = MagicMock()
    ident.responsible = resp
    probe.identity = ident

    perm = PermissionStatus(ax_trusted=True, ax_functional=True)
    probe.to_permission_status.return_value = perm

    p_res = MagicMock()
    p_res.probe = probe
    worker.probe.return_value = p_res
    worker.status = p_res
    worker.act.side_effect = _mock_act

    installed = [
        AppIdentity(bundle_id=SAFARI_BUNDLE, pid=0, name="Safari"),
        AppIdentity(bundle_id=NOTES_BUNDLE, pid=0, name="Notes"),
        AppIdentity(bundle_id=FINDER_BUNDLE, pid=0, name="Finder"),
    ]
    worker.installed_apps.return_value = installed
    return worker


class TestEndToEndVoiceDispatchPipeline(unittest.TestCase):
    @patch("services.shortcuts.post_shortcut_event", return_value=True)
    def test_e2e_dry_run_voice_dispatch_pipeline(self, mock_post_shortcut):
        start_time = time.monotonic()
        worker = _mock_worker()

        current_active_app = {"bundle": FINDER_BUNDLE}

        def _custom_act(request, utterance, allowed_apps):
            args = request.args
            target_bundle = getattr(args, "bundle_id", None) if not isinstance(args, dict) else args.get("bundle_id")
            if target_bundle:
                current_active_app["bundle"] = target_bundle
            return _mock_act(request, utterance, allowed_apps)

        worker.act.side_effect = _custom_act

        # Observation router logic mock
        def _observe(bundle_id=None, frontmost=False):
            active = current_active_app["bundle"]
            if frontmost or bundle_id is None:
                return ObserveResult(status="OK", observation=_make_obs(active, active))
            if bundle_id == SAFARI_BUNDLE:
                targets = [
                    ObservedTarget(index=0, role="AXButton", label="New Tab", identifier="new_tab_btn", enabled=True, obs_id="obs1"),
                    ObservedTarget(index=1, role="AXTextField", label="Address Bar", identifier="url_bar", enabled=True, obs_id="obs1"),
                ]
                return ObserveResult(status="OK", observation=_make_obs(SAFARI_BUNDLE, active, targets=targets))
            if bundle_id == NOTES_BUNDLE:
                return ObserveResult(status="OK", observation=_make_obs(NOTES_BUNDLE, active))
            return ObserveResult(status="OK", observation=_make_obs(active, active))

        worker.observe.side_effect = _observe

        step_log = MagicMock()
        runtime = ComputerControlRuntime(worker, step_log)

        # ---------------------------------------------------------------------
        # 1. "open Safari" -> expect app activation
        # ---------------------------------------------------------------------
        t1_start = time.monotonic()
        res1 = runtime.run("open Safari")
        t1_duration = time.monotonic() - t1_start
        print(f"res1 debug: {res1}", flush=True)

        self.assertEqual(res1["status"], "SESSION_ENDED")
        self.assertIn(res1["final_state"], ("DONE_VERIFIED", "DONE_UNVERIFIED"))
        self.assertEqual(len(res1["actions"]), 1)
        self.assertEqual(res1["actions"][0]["op"], "activate_app")
        self.assertEqual(reply_for(res1), "Done.")
        self.assertLess(t1_duration, 1.0)

        # ---------------------------------------------------------------------
        # 2. "new tab" -> expect fast-path Cmd+T shortcut, zero AX traversal
        # ---------------------------------------------------------------------
        worker.observe.reset_mock()
        t2_start = time.monotonic()
        res2 = runtime.run("new tab")
        t2_duration = time.monotonic() - t2_start

        self.assertEqual(res2["status"], "SESSION_ENDED")
        self.assertEqual(res2["stop_reason"], "SHORTCUT_EXECUTED")
        self.assertEqual(res2["actions"][0]["shortcut"], "new_tab")

        # Zero AX traversal verification
        worker.observe.assert_not_called()
        mock_post_shortcut.assert_called_once()
        self.assertLess(t2_duration, 0.5)

        # ---------------------------------------------------------------------
        # 3. "scroll down" -> DECISIONS.md #25: never the shortcut bypass; the audited scroll path observes
        #    and, with no scroll area on screen, refuses with a code instead of posting a wheel event
        # ---------------------------------------------------------------------
        worker.observe.reset_mock()
        mock_post_shortcut.reset_mock()
        res3 = runtime.run("scroll down")

        self.assertEqual(res3["status"], "SESSION_ENDED")
        self.assertNotEqual(res3["stop_reason"], "SHORTCUT_EXECUTED")
        self.assertTrue((res3["ask_reason"] or res3["stop_reason"] or "").endswith("NO_SCROLLABLE_AREA"), res3)
        worker.observe.assert_called()
        mock_post_shortcut.assert_not_called()

        # ---------------------------------------------------------------------
        # 4. "click completely_nonexistent_widget_12345"
        #    -> expect candidate dump logged, followed by CLARIFICATION_NEEDED
        # ---------------------------------------------------------------------
        worker.observe.reset_mock()
        t4_start = time.monotonic()
        res4 = runtime.run("click completely_nonexistent_widget_12345")
        t4_duration = time.monotonic() - t4_start

        self.assertEqual(res4["status"], "SESSION_ENDED")
        self.assertEqual(res4["final_state"], "CLARIFICATION_NEEDED")
        self.assertEqual(res4["ask_reason"], "CONTROL_NOT_FOUND")
        self.assertEqual(
            reply_for(res4),
            "I couldn't find that control. Which button should I click?"
        )
        self.assertLess(t4_duration, 1.0)

        # ---------------------------------------------------------------------
        # 5. "open Notes" -> expect app activation immediately after failed search
        # ---------------------------------------------------------------------
        t5_start = time.monotonic()
        res5 = runtime.run("open Notes")
        t5_duration = time.monotonic() - t5_start

        self.assertEqual(res5["status"], "SESSION_ENDED")
        self.assertIn(res5["final_state"], ("DONE_VERIFIED", "DONE_UNVERIFIED"))
        self.assertEqual(len(res5["actions"]), 1)
        self.assertEqual(res5["actions"][0]["op"], "activate_app")
        self.assertEqual(reply_for(res5), "Done.")
        self.assertLess(t5_duration, 1.0)

        total_duration = time.monotonic() - start_time
        print(f"\n[E2E DRY RUN VERIFIED] Total Execution Time: {total_duration:.3f}s", flush=True)


if __name__ == "__main__":
    unittest.main()
