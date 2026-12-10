"""
DECISIONS.md #69, from benchmark run 3 (rows 1504-1511) and task 19 (runs 2, 3):
  A. a misheard app name with exactly one close app (>= 0.75, ahead of the runner-up) gets "Did you mean <App>?"
     (`CHOOSER_ASK:CONFIRM_APP`); only a push-to-talk "yes" runs the original verb for that app, and the gate still
     decides. Candidates: running + installed apps for open/switch/activate; **running apps only for quit** (owner's
     change). Never for "close". A leading vendor word is dropped when the name does not resolve.
  B. "close [the|this|that|current] <1-3 words> window" closes the front window when the words are a generic window
     noun or the front app; a different running app is `BLOCKED WINDOW_NOT_IN_FRONT`.
Fakes only. Written before the implementation; each fails on the code before #69.
"""
import pytest

import test_computer_control_session_integration as integ
from cc_fixtures import SAFARI, TEXTEDIT, observation
from services.computer_control.chooser import AppRef, AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import AppIdentity, Op
from test_propose_and_confirm import Run

MAIL = AppIdentity(bundle_id="com.apple.mail", pid=711, name="Mail")
MESSAGES = AppIdentity(bundle_id="com.apple.MobileSMS", pid=712, name="Messages")
MALL = AppIdentity(bundle_id="com.example.mall", pid=713, name="Mall")
CALCULATOR = AppRef(bundle_id="com.apple.calculator", name="Calculator")
CHROME_INSTALLED = AppRef(bundle_id="com.google.Chrome", name="Google Chrome")


def decide(utterance, running=(TEXTEDIT, SAFARI, MAIL), installed=(), front=TEXTEDIT):
    obs = observation(app=front, frontmost=front, running=running, obs_id="n-1")
    return choose(utterance, obs, installed_apps=tuple(installed)).decision


def run_with(tmp_path, monkeypatch, *apps):
    for a in apps:
        monkeypatch.setitem(integ.BY_ID, a.bundle_id, a)
    run = Run(tmp_path)
    run.world.running = integ.RUNNING + tuple(apps)
    acted = []
    act = run.worker.act

    def recording(request, **kw):
        acted.append((request.op.value, getattr(request.args, "bundle_id", None)))
        return act(request, **kw)
    run.worker.act = recording
    return run, acted


# --- A1: "quit Male" → "Did you mean Mail?" → yes quits Mail ---

def test_a1_quit_male_proposes_mail_and_yes_quits_it(tmp_path, monkeypatch):
    run, acted = run_with(tmp_path, monkeypatch, MAIL)
    asked = run.say("quit Male")
    assert asked.get("confirm_question") == "Did you mean Mail?" and acted == []
    assert run.rows()[-1] == (None, "BLOCKED", "CHOOSER_ASK:CONFIRM_APP")
    run.say("yes")
    assert acted == [("quit_app", "com.apple.mail")]


def test_a1_no_runs_nothing(tmp_path, monkeypatch):
    run, acted = run_with(tmp_path, monkeypatch, MAIL)
    run.say("quit Male")
    assert run.say("no")["status"] == "CONFIRMATION_DECLINED" and acted == []


def test_a1_another_command_drops_the_proposal(tmp_path, monkeypatch):
    run, acted = run_with(tmp_path, monkeypatch, MAIL)
    assert run.say("quit Male").get("confirm_question") == "Did you mean Mail?"
    run.say("click add")
    assert run.runtime.pending is None and ("quit_app", "com.apple.mail") not in acted


def test_a1_a_browser_yes_is_refused(tmp_path, monkeypatch):
    run, acted = run_with(tmp_path, monkeypatch, MAIL)
    run.say("quit Male", source="ipc")
    assert run.say("yes", source="ipc")["status"] == "CONFIRMATION_REFUSED" and acted == []


# --- A2: "open Message" → yes → the gate still refuses Messages ---

def test_a2_open_message_proposes_messages_and_the_gate_still_refuses(tmp_path, monkeypatch):
    run, acted = run_with(tmp_path, monkeypatch, MESSAGES)
    assert run.say("open Message").get("confirm_question") == "Did you mean Messages?"
    run.say("yes")
    assert acted == [] and run.rows()[-1] == ("activate_app", "BLOCKED", "HIGH:RESTRICTED_APP")


# --- A3-A7 at the chooser ---

def test_a3_a_name_too_far_from_any_app_is_unchanged():
    d = decide("quit Mel")                                   # mel vs mail 0.571
    assert isinstance(d, AskDecision) and d.reason == "UNKNOWN_APP"


def test_a4_two_equally_close_apps_give_no_proposal():
    d = decide("quit Male", running=(TEXTEDIT, MAIL, MALL))   # mail 0.75, mall 0.75
    assert isinstance(d, AskDecision) and d.reason == "UNKNOWN_APP"


@pytest.mark.parametrize("utterance", ["close the email", "close email", "close Male"])
def test_a5_close_never_proposes_quitting_an_app(utterance):
    d = decide(utterance)
    assert not (isinstance(d, AskDecision) and d.reason == "CONFIRM_APP")
    assert not (isinstance(d, ValidatedAction) and d.op is Op.QUIT_APP)


def test_a6_a_vendor_word_is_dropped_when_the_name_does_not_resolve():
    d = decide("quit Apple Mail")
    assert isinstance(d, ValidatedAction) and d.op is Op.QUIT_APP and d.args.bundle_id == "com.apple.mail"
    d2 = decide("open Google Chrome", installed=(CHROME_INSTALLED,))
    assert isinstance(d2, ValidatedAction) and d2.op is Op.ACTIVATE_APP and d2.args.bundle_id == "com.google.Chrome"


def test_a7_the_rule_is_generic():
    d = decide("open Calculater", installed=(CALCULATOR,))
    assert isinstance(d, AskDecision) and d.reason == "CONFIRM_APP" and d.question == "Did you mean Calculator?"


def test_quit_candidates_are_running_apps_only():
    d = decide("quit Calculater", installed=(CALCULATOR,))     # installed, not running
    assert isinstance(d, AskDecision) and d.reason == "UNKNOWN_APP"
    d2 = decide("open Calculater", installed=(CALCULATOR,))
    assert isinstance(d2, AskDecision) and d2.reason == "CONFIRM_APP"


# --- B: "close <x> window" ---

@pytest.mark.parametrize("utterance", ["close mail window", "close the mail window", "close the compose window",
                                       "close this draft window", "close the message window"])
def test_b1_b2_close_a_named_or_generic_window_closes_the_front_window(utterance):
    d = decide(utterance, front=MAIL)
    assert isinstance(d, ValidatedAction) and d.op is Op.CLOSE_WINDOW


def test_b3_a_window_of_another_app_is_not_closed():
    d = decide("close Safari window", front=MAIL)
    assert isinstance(d, BlockedDecision) and d.reason == "WINDOW_NOT_IN_FRONT"


@pytest.mark.parametrize("utterance, op", [("close window", Op.CLOSE_WINDOW), ("close this window", Op.CLOSE_WINDOW),
                                           ("close mail", Op.QUIT_APP)])
def test_b4_existing_close_forms_are_unchanged(utterance, op):
    d = decide(utterance, front=MAIL)
    assert isinstance(d, ValidatedAction) and d.op is op
