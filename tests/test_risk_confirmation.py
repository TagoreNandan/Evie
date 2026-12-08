"""
DECISIONS.md #54 (F7): a MEDIUM-risk click (a send or delete label, or any click in a settings app) asks "Do you want
me to click X?" through the #50 confirm window and runs only on a push-to-talk "yes", through the gate (in the
service AND in the worker), verification and audit. HIGH-risk labels, restricted apps and password fields stay
refused. Mail is no longer a restricted app. Fakes only.
"""
import json

import pytest
from pydantic import ValidationError

from cc_fixtures import ALIGN_CENTER, PLAIN_BUTTON, TEXTEDIT, observation
from services.computer_control import gate as G
from services.computer_control import voice_automation_service as vas
from services.computer_control.gate import GateContext, context_for, evaluate
from services.computer_control.models import (
    ActionRequest, ActionStatus as A, AppIdentity, ClickElementArgs, GateDecision, GateOutcome, NoArgs, Op,
    ResolutionMethod, ResolvedTarget, RiskLevel, SetTextArgs,
)
from services.computer_control_router import CONFIRM_TTL_S
from test_propose_and_confirm import PAD, Run, button

MAIL = AppIdentity(bundle_id="com.apple.mail", pid=610, name="Mail")
SETTINGS = AppIdentity(bundle_id="com.apple.systempreferences", pid=611, name="System Settings")
MESSAGES = AppIdentity(bundle_id="com.apple.MobileSMS", pid=612, name="Messages")
TERMINAL = AppIdentity(bundle_id="com.apple.Terminal", pid=613, name="Terminal")


def gate(label, op=Op.CLICK_ELEMENT, app=TEXTEDIT, confirmed=False, args=None, **extra):
    obs = observation([dict(ALIGN_CENTER, label=label, **extra)], app=app, frontmost=app)
    t = ResolvedTarget(target=obs.targets[0], method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    ctx = context_for(op, args or (ClickElementArgs() if op is Op.CLICK_ELEMENT else NoArgs()), t, obs,
                      frozenset({app.bundle_id}))
    return evaluate(ctx, confirmed=confirmed)


def triple(d):
    return d.outcome, d.risk, d.reason


# --- 1. the gate: what is MEDIUM (asks), what stays refused ---

@pytest.mark.parametrize("label, kind", [("Send", "SEND"), ("Delete", "DELETE"), ("Move to Trash", "DELETE"),
                                         ("Remove", "DELETE"), ("Send Message", "SEND")])
def test_send_and_delete_clicks_ask(label, kind):
    assert triple(gate(label)) == (GateOutcome.ASK, RiskLevel.MEDIUM, f"CONFIRM_MEDIUM:{kind}")
    assert triple(gate(label, op=Op.PRESS)) == (GateOutcome.ASK, RiskLevel.MEDIUM, f"CONFIRM_MEDIUM:{kind}")


@pytest.mark.parametrize("label, kind", [("Send", "SEND"), ("Delete", "DELETE")])
def test_a_confirmed_medium_click_is_allowed(label, kind):
    assert triple(gate(label, confirmed=True)) == (GateOutcome.ALLOW, RiskLevel.MEDIUM, f"CONFIRMED:{kind}")


@pytest.mark.parametrize("label", ["Buy now", "Pay", "Sign In", "Install", "Erase", "Empty Trash",
                                   "Delete Immediately", "Delete permanently", "Send and pay"])
def test_high_risk_labels_stay_refused_even_when_confirmed(label):
    for confirmed in (False, True):
        assert triple(gate(label, confirmed=confirmed)) == (GateOutcome.BLOCK, RiskLevel.HIGH, "DESTRUCTIVE_LABEL")


@pytest.mark.parametrize("op", [Op.SELECT_ELEMENT, Op.MENU_ITEM_SELECT])
def test_send_or_delete_on_a_non_click_op_is_not_confirmable(op):
    obs = observation([dict(ALIGN_CENTER, label="Delete")])
    t = ResolvedTarget(target=obs.targets[0], method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    ctx = GateContext(op=op, args=NoArgs(), target=t, app=TEXTEDIT, window=obs.window,
                      allowed_apps=frozenset({TEXTEDIT.bundle_id}))
    assert evaluate(ctx, confirmed=True).outcome is GateOutcome.BLOCK


def test_a_password_field_stays_forbidden_even_when_confirmed():
    for confirmed in (False, True):
        assert triple(gate("Send", confirmed=confirmed, sensitivity=("secure_field",), value_summary=None)) == \
            (GateOutcome.BLOCK, RiskLevel.FORBIDDEN, "SECURE_FIELD")


def test_confirmed_changes_nothing_for_a_low_click():
    assert triple(gate("OK", confirmed=True)) == (GateOutcome.ALLOW, RiskLevel.LOW, "LOW_ALLOWED")


def test_postpone_is_not_post_and_sender_is_not_send():
    assert gate("Postpone").reason == "LOW_ALLOWED" and gate("Sender").reason == "LOW_ALLOWED"


# --- 2. apps: Mail allowed, settings confirmable, restricted apps still refused ---

def test_mail_is_no_longer_restricted_and_its_send_asks():
    assert "com.apple.mail" not in G.RESTRICTED_BUNDLES
    assert triple(gate("New Message", app=MAIL)) == (GateOutcome.ALLOW, RiskLevel.LOW, "LOW_ALLOWED")
    assert gate("Send", app=MAIL).reason == "CONFIRM_MEDIUM:SEND"


@pytest.mark.parametrize("app", [MESSAGES, TERMINAL])
def test_restricted_apps_stay_refused(app):
    for label in ("Send", "OK"):
        for confirmed in (False, True):
            assert triple(gate(label, app=app, confirmed=confirmed)) == \
                (GateOutcome.BLOCK, RiskLevel.HIGH, "RESTRICTED_APP")


def test_a_click_in_system_settings_is_a_confirmable_settings_change():
    assert triple(gate("Wi-Fi", app=SETTINGS)) == (GateOutcome.ASK, RiskLevel.MEDIUM, "CONFIRM_MEDIUM:SETTINGS")
    assert gate("Wi-Fi", app=SETTINGS, confirmed=True).reason == "CONFIRMED:SETTINGS"


def test_other_edits_in_system_settings_stay_refused():
    obs = observation([dict(ALIGN_CENTER, label="Wi-Fi")], app=SETTINGS, frontmost=SETTINGS)
    t = ResolvedTarget(target=obs.targets[0], method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    ctx = GateContext(op=Op.SELECT_ELEMENT, args=NoArgs(), target=t, app=SETTINGS, window=obs.window,
                      allowed_apps=frozenset({SETTINGS.bundle_id}))
    assert triple(evaluate(ctx, confirmed=True)) == (GateOutcome.BLOCK, RiskLevel.HIGH, "RESTRICTED_APP")


# --- 3. the models: a MEDIUM allow exists only as a confirmed action ---

def test_gate_decision_allows_medium_only_when_confirmed():
    GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.MEDIUM, reason="CONFIRMED:SEND")
    with pytest.raises(ValidationError):
        GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.MEDIUM, reason="MEDIUM_ALLOWED")
    with pytest.raises(ValidationError):
        GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.HIGH, reason="CONFIRMED:SEND")


def _request(gate_decision, risk_confirmed):
    obs = observation([dict(PLAIN_BUTTON, label="Send")])
    t = ResolvedTarget(target=obs.targets[0], method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    return ActionRequest(session_id="s", step=1, op=Op.CLICK_ELEMENT, args=ClickElementArgs(), target=t,
                         obs_id=obs.obs_id, gate=gate_decision, cancel_epoch=0, timeout_s=10,
                         risk_confirmed=risk_confirmed)


def test_an_action_request_carries_risk_confirmed_exactly_with_a_confirmed_gate():
    medium = GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.MEDIUM, reason="CONFIRMED:SEND")
    low = GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.LOW, reason="LOW_ALLOWED")
    assert _request(medium, True).risk_confirmed
    for g, flag in ((medium, False), (low, True)):
        with pytest.raises(ValidationError):
            _request(g, flag)


# --- 4. the worker's own gate (executor) ---

def _executor_setup():
    from test_computer_control_completion import _setup
    from test_computer_control_executor import textedit
    app = textedit()
    for seg in app.attrs["AXMainWindow"].segments:
        if seg.attrs.get("AXDescription") == "align center":
            seg.attrs["AXDescription"] = "Delete"
    return _setup(app=app)


def _executor_request(cache, gate_decision, risk_confirmed):
    from test_computer_control_executor import _idx
    idx = _idx(cache.observation, "AXCheckBox", "Delete")
    t = cache.observation.targets[idx]
    return ActionRequest(session_id="s", step=1, op=Op.CLICK_ELEMENT, args=ClickElementArgs(),
                         obs_id=cache.observation.obs_id, gate=gate_decision, cancel_epoch=0, timeout_s=10,
                         target=ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=t.obs_id),
                         risk_confirmed=risk_confirmed)


def test_the_worker_refuses_an_unconfirmed_medium_click_whatever_the_request_claims():
    from test_computer_control_completion import _exec
    backend, clock, cache = _executor_setup()
    claim = GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.LOW, reason="LOW_ALLOWED")
    r, _ = _exec(backend, clock, cache, _executor_request(cache, claim, False))
    assert r.status is A.BLOCKED and r.reason == "ASK:CONFIRM_MEDIUM:DELETE" and backend.mutations == []


def test_the_worker_runs_a_confirmed_medium_click():
    from test_computer_control_completion import _exec
    backend, clock, cache = _executor_setup()
    ok = GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.MEDIUM, reason="CONFIRMED:DELETE")
    r, _ = _exec(backend, clock, cache, _executor_request(cache, ok, True))
    assert backend.mutations == ["press"] and r.evidence["gate"] == "ALLOW:MEDIUM:CONFIRMED:DELETE"


# --- 5. the flow: ask, then only a push-to-talk yes acts ---

SEND_PAD = PAD + (button("Send"), button("Delete"), button("Buy now"))


def test_a_send_click_asks_and_does_nothing(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    out = run.say("click send")
    assert out["final_state"] == "ASKING" and out["ask_reason"] == "CONFIRM_MEDIUM:SEND"
    assert out["confirm_question"] == "Do you want me to click Send?"
    assert run.worker.acts == [] and run.runtime.pending.risk_confirm
    assert run.rows()[-1][1] == "BLOCKED" and run.rows()[-1][2] == "CONFIRM_MEDIUM:SEND"


def test_a_push_to_talk_yes_runs_it_through_the_gate_and_audit(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click delete")
    done = run.say("yes")
    assert run.worker.acts == ["click_element"] and done["actions"][0]["gate"] == "ALLOW:MEDIUM:CONFIRMED:DELETE"
    assert ("click_element", "SUCCESS", None) in run.rows() and run.runtime.pending is None


@pytest.mark.parametrize("answer, status", [("no", "CONFIRMATION_DECLINED"), ("cancel", "CONFIRMATION_DECLINED")])
def test_no_declines(tmp_path, answer, status):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    assert run.say(answer)["status"] == status and run.worker.acts == []


def test_a_late_yes_does_nothing(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.clock.advance(CONFIRM_TTL_S + 0.1)
    assert run.say("yes")["status"] == "CONFIRMATION_EXPIRED" and run.worker.acts == []


def test_a_browser_yes_is_refused(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send", source="ipc")
    assert run.say("yes", source="ipc")["status"] == "CONFIRMATION_REFUSED" and run.worker.acts == []


def test_another_command_drops_the_question(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.say("click add")
    run.say("yes")
    assert run.worker.acts == ["click_element"]                       # only "add"; send never clicked


def test_the_confirmed_control_must_still_be_there(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.world.targets = PAD
    assert "CONFIRMED_TARGET_GONE" in str(run.say("yes").get("stop_reason")) and run.worker.acts == []


def test_a_high_risk_click_is_refused_with_no_question(tmp_path):
    run = Run(tmp_path, targets=SEND_PAD)
    out = run.say("click buy now")
    assert out.get("confirm_question") is None and run.runtime.pending is None and run.worker.acts == []
    assert "DESTRUCTIVE_LABEL" in str(out["stop_reason"])


def test_a_proposal_for_a_send_control_asks_twice(tmp_path):
    run = Run(tmp_path, targets=PAD + (button("Send"),))
    first = run.say("click sand")                                     # #50: close label -> "Did you mean Send?"
    assert first["confirm_question"] == "Did you mean Send?"
    second = run.say("yes")                                           # the identity is confirmed, the risk is not
    assert second["confirm_question"] == "Do you want me to click Send?" and run.worker.acts == []
    run.say("yes")
    assert run.worker.acts == ["click_element"]


# --- 6. the service speaks the question and opens the window after playback ---

def test_the_service_flags_the_risk_question_for_the_confirm_window(monkeypatch):
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.start_runtime = lambda: None
    svc.runtime = type("R", (), {"identity": lambda self: (True, [])})()
    monkeypatch.setattr("services.computer_control_router.handle", lambda t, source="ipc": {
        "status": "SESSION_ENDED", "final_state": "ASKING", "ask_reason": "CONFIRM_MEDIUM:SEND",
        "confirm_question": "Do you want me to click Send?"})
    svc.handle_message(json.dumps({"op": "START", "session_id": "s"}).encode(), True)
    reply = svc.handle_message(json.dumps({"op": "COMMAND", "session_id": "s", "transcript": "click send"}).encode(),
                               True, source="ptt")[0]
    assert reply["ask_reason"] == "Do you want me to click Send?" and reply["confirm_pending"] is True


def test_an_unlabelled_risk_question_falls_back():
    from services.computer_control_router import risk_question
    t = observation([dict(PLAIN_BUTTON, label=None, identifier="DeleteButton")]).targets[0]
    assert risk_question(t) == "Do you want me to click delete?"            # the identifier's words, as #24 names it
    assert risk_question(observation([dict(PLAIN_BUTTON, label="  Send\x00 ")]).targets[0]) == \
        "Do you want me to click Send?"
