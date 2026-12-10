"""
DECISIONS.md #60: right after an executor-VERIFIED action with no goal check, the look skips the settle wait and
uses a 1 s walk budget (it cut a silent 8.3 s in Mail, row 1386); `3 POST_ACTION_LOOK settle_ms=N caps=<codes>`
is logged. Only DONE is taken from that look; any other choice falls back to the normal settled look. Opening and
quitting apps (goal checks) are unchanged. Fakes only.
"""
import re
from dataclasses import replace

import pytest
from pydantic import ValidationError

import test_computer_control_session_integration as integ
from services import computer_control_router as router
from services.computer_control import orchestrator as orch
from services.computer_control import worker as W
from services.computer_control.chooser import BlockedDecision
from services.computer_control.chooser_boundary import ChooserOutcome, FastPathChooser
from services.computer_control.models import SettleStatus
from services.computer_control.observer import DEFAULT_LIMITS
from test_propose_and_confirm import PAD, Run, button
from test_post_action_and_ready import unsettled_after_an_action

SEND_PAD = PAD + (button("Send"),)


def record_observes(run):
    calls = []
    observe = run.worker.observe

    def wrapped(**kw):
        calls.append({k: kw.get(k) for k in ("settle", "read_budget_s")})
        return observe(**kw)
    run.worker.observe = wrapped
    return calls


def test_the_look_after_a_verified_click_skips_settling_with_a_1_s_budget(tmp_path):
    run = Run(tmp_path)
    calls = record_observes(run)
    run.say("click add")
    assert orch.POST_ACTION_READ_S == 1.0
    assert calls[-1] == {"settle": False, "read_budget_s": 1.0}
    assert all(c == {"settle": None, "read_budget_s": None} for c in calls[:-1])   # looks before the action
    assert run.worker.acts == ["click_element"]


def test_an_unsettled_window_after_send_is_done_on_the_quick_look(tmp_path, monkeypatch, capsys):
    run = Run(tmp_path, targets=SEND_PAD)
    unsettled_after_an_action(monkeypatch, run, quick_look=True)
    calls = record_observes(run)
    run.say("click send")
    out = run.say("yes")
    lines = capsys.readouterr().out.splitlines()
    assert out["final_state"] in ("DONE_VERIFIED", "DONE_UNVERIFIED") and router.reply_for(out) == "Done."
    assert calls[-1] == {"settle": False, "read_budget_s": 1.0} and run.worker.acts == ["click_element"]
    assert "3 POST_ACTION_NOT_SETTLED" not in lines
    assert not any(r[1] == "FAILED" for r in run.rows())


def test_the_quick_look_logs_settle_ms_and_caps(tmp_path, capsys):
    run = Run(tmp_path)
    run.say("click add")
    look = [l for l in capsys.readouterr().out.splitlines() if l.startswith("3 POST_ACTION_LOOK")]
    assert len(look) == 1 and re.fullmatch(r"3 POST_ACTION_LOOK settle_ms=\d+ caps=(-|[a-z,]+) targets=\d+", look[0])


def test_a_quick_look_that_hits_a_cap_ends_done_without_a_failed_row(tmp_path, monkeypatch, capsys):
    run = Run(tmp_path)
    original = integ.World.observe

    def observe(self, bundle_id):
        result = original(self, bundle_id)
        if run.worker.acts:
            o = result.observation
            result = result.model_copy(update={"observation": o.model_copy(update={"caps_hit": ("time",)})})
        return result
    monkeypatch.setattr(integ.World, "observe", observe)
    out = run.say("click add")
    assert out["final_state"] == "DONE_VERIFIED" and out["stop_reason"] == "DONE_VERIFIED_POST_ACTION_DEGRADED"
    assert [r[1] for r in run.rows()] == ["SUCCESS"]
    assert any(" caps=time " in l for l in capsys.readouterr().out.splitlines() if l.startswith("3 POST_ACTION_LOOK"))


def test_any_choice_but_done_falls_back_to_a_settled_look(tmp_path, monkeypatch):
    run = Run(tmp_path)
    calls = record_observes(run)
    original = FastPathChooser.choose
    forced = []

    def choose(self, utterance, observation, **kw):
        if kw.get("step", 1) >= 2 and not forced:
            forced.append(1)
            return ChooserOutcome(source="fast_path", decision=BlockedDecision(reason="CONTROL_NOT_FOUND"))
        return original(self, utterance, observation, **kw)
    monkeypatch.setattr(FastPathChooser, "choose", choose)
    out = run.say("click add")
    assert forced == [1]
    assert calls[-2:] == [{"settle": False, "read_budget_s": 1.0}, {"settle": None, "read_budget_s": None}]
    assert run.worker.acts == ["click_element"] and router.reply_for(out) == "Done."


def test_nothing_is_ever_acted_on_the_quick_look(tmp_path, monkeypatch):
    run = Run(tmp_path)
    original = FastPathChooser.choose
    seen = []

    def choose(self, utterance, observation, **kw):
        outcome = original(self, utterance, observation, **kw)
        seen.append((kw.get("step"), observation.settle.status))
        return outcome
    monkeypatch.setattr(FastPathChooser, "choose", choose)
    unsettled_after_an_action(monkeypatch, run, quick_look=True)
    run.say("click add")
    assert run.worker.acts == ["click_element"]
    assert seen[-1] == (2, SettleStatus.UNABLE_TO_DETERMINE)


def test_an_action_with_a_goal_check_keeps_the_settled_look(tmp_path):
    run = Run(tmp_path)
    calls = record_observes(run)
    act = run.worker.act

    def act_with_goal(request, **kw):
        run.runtime.slot.current.goal_check = type("G", (), {"check": lambda self, obs: True})()
        return act(request, **kw)
    run.worker.act = act_with_goal
    run.say("click add")
    assert {"settle": False, "read_budget_s": 1.0} not in calls


def test_the_first_look_of_a_command_still_waits_to_settle(tmp_path):
    run = Run(tmp_path)
    calls = record_observes(run)
    run.say("click four")                                    # a proposal: no action, so no quick look
    assert all(c["settle"] is None for c in calls)


# --- the worker carries the budget to the observer ---

def test_the_observe_command_carries_the_read_budget():
    assert W.ObserveCommand(bundle_id="com.apple.mail", settle=False, read_budget_s=1.0).read_budget_s == 1.0
    assert W.ObserveCommand(bundle_id="com.apple.mail").read_budget_s is None


@pytest.mark.parametrize("bad", [0, -1, 4.5])
def test_the_read_budget_is_bounded(bad):
    with pytest.raises(ValidationError):
        W.ObserveCommand(bundle_id="com.apple.mail", read_budget_s=bad)


def test_the_worker_runtime_shortens_only_the_walk_budget(monkeypatch):
    from services.computer_control import macos_actions, macos_ax
    seen = []

    def fake_observe_request(**kw):
        seen.append(kw)
        from services.computer_control.observer import ObserveResult
        return ObserveResult(status="UNAVAILABLE", reason="TEST"), None
    monkeypatch.setattr(macos_ax, "observe_request", fake_observe_request)
    rt = macos_actions.WorkerRuntime.__new__(macos_actions.WorkerRuntime)
    rt.blocked, rt.backend, rt.policy, rt.cache, rt._scope_pid = False, object(), None, None, None
    rt.observe(bundle_id="com.apple.mail", settle=False, read_budget_s=1.0)
    rt.observe(bundle_id="com.apple.mail")
    assert seen[0]["limits"] == replace(DEFAULT_LIMITS, time_budget_s=1.0) and seen[0]["settle"] is False
    assert seen[1]["limits"] is DEFAULT_LIMITS and seen[1]["settle"] is True
