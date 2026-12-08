"""
DECISIONS.md #53: in the 8 Dec live run Finder was in front for the first five commands, and the reply ("I couldn't
find that control") did not say where Evie looked. A not-found reply now names the app that was searched, the
CANDIDATES line logs its bundle id, and the live script starts with a step 0 that puts the target app in front.
Fakes only.
"""
import json
import re
from pathlib import Path

import pytest

from cc_fixtures import TEXTEDIT
from services import computer_control_router as router
from services.computer_control import voice_automation_service as vas
from services.computer_control.models import AppIdentity
from test_propose_and_confirm import PAD, Run

ROOT = Path(__file__).resolve().parent.parent


# --- 1. the not-found reply names the searched app ---

def test_a_click_that_finds_nothing_names_the_app_it_searched(tmp_path):
    out = Run(tmp_path).say("click banana")
    assert out["ask_reason"] == "CONTROL_NOT_FOUND" and out["searched_app"] == "TextEdit"
    assert router.reply_for(out) == "I couldn't find that control in TextEdit. Which button should I click?"


@pytest.mark.parametrize("code", ["CONTROL_NOT_FOUND", "TARGET_NOT_FOUND"])
def test_not_found_questions_name_the_app(code):
    assert router.question_for(code, "Finder") == "I couldn't find that control in Finder. Which button should I click?"


def test_without_an_app_name_the_question_is_unchanged():
    assert router.question_for("CONTROL_NOT_FOUND") == "I couldn't find that control. Which button should I click?"
    assert router.question_for("CONTROL_NOT_FOUND", None) == router.question_for("CONTROL_NOT_FOUND")


@pytest.mark.parametrize("code", ["UNRESOLVED_REFERENCE", "CONFIRM_TARGET", "UNKNOWN_APP", "NO_TEXT_TARGET"])
def test_other_questions_ignore_the_app(code):
    assert router.question_for(code, "Finder") == router.question_for(code)


def test_a_blocked_not_found_reply_names_the_app():
    summary = {"status": "SESSION_ENDED", "final_state": "BLOCKED", "stop_reason": "CHOOSER_BLOCKED:CONTROL_NOT_FOUND",
               "searched_app": "Finder"}
    assert router.reply_for(summary) == "I can't see a control with that name in Finder, so I did nothing."
    del summary["searched_app"]
    assert router.reply_for(summary) == "I can't see a control with that name, so I did nothing."


def test_the_service_speaks_the_app_in_its_not_found_question(monkeypatch):
    svc = vas.VoiceAutomationService(db_path=":memory:")
    svc.start_runtime = lambda: None
    svc.runtime = type("R", (), {"identity": lambda self: (True, [])})()
    monkeypatch.setattr("services.computer_control_router.handle", lambda t, source="ipc": {
        "status": "SESSION_ENDED", "final_state": "CLARIFICATION_NEEDED", "ask_reason": "CONTROL_NOT_FOUND",
        "stop_reason": "CHOOSER_ASK:CONTROL_NOT_FOUND", "searched_app": "Finder"})
    svc.handle_message(json.dumps({"op": "START", "session_id": "s"}).encode(), True)
    reply = svc.handle_message(json.dumps({"op": "COMMAND", "session_id": "s", "transcript": "click one"}).encode(),
                               True, source="ptt")[0]
    assert reply["status"] == "CLARIFICATION_NEEDED" and "in Finder" in reply["ask_reason"]


def test_a_found_click_does_not_mention_the_app(tmp_path):
    out = Run(tmp_path).say("click add")
    assert router.reply_for(out) == "Done."


# --- 2. the spoken name is the app's own name, cleaned and capped ---

@pytest.mark.parametrize("name, spoken", [
    ("Finder", "Finder"), ("Google Chrome", "Google Chrome"), ("  Text\tEdit \n", "Text Edit"),
    ("Evil\x00\x07App", "EvilApp"), ("A" * 200, "A" * 40), ("", None), ("\x00\x01", None), (None, None),
])
def test_spoken_app_name(name, spoken):
    app = AppIdentity(bundle_id="com.example.app", pid=1, name=name)
    assert router.spoken_app_name(app) == spoken


def test_an_app_without_a_name_falls_back_to_the_generic_reply():
    assert router.question_for("CONTROL_NOT_FOUND", router.spoken_app_name(object())) == \
        "I couldn't find that control. Which button should I click?"


# --- 3. CANDIDATES logs the bundle id, never the name ---

def test_candidates_logs_the_searched_bundle_id(tmp_path, capsys):
    Run(tmp_path).say("click banana")
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("3 CANDIDATES")]
    assert lines == [f"3 CANDIDATES targets={len(PAD)} app={TEXTEDIT.bundle_id}"]
    assert re.fullmatch(r"3 CANDIDATES targets=\d+ app=[A-Za-z0-9.-]+", lines[0])


def test_the_app_name_is_not_written_to_the_audit_table(tmp_path):
    run = Run(tmp_path)
    run.say("click banana")
    import sqlite3
    with sqlite3.connect(run.db) as conn:
        dump = "\n".join(map(str, conn.execute("SELECT * FROM computer_control_steps").fetchall()))
    assert "searched_app" not in dump


# --- 4. the live script starts with step 0 ---

def test_the_live_script_has_a_step_0_that_puts_the_target_app_in_front():
    script = (ROOT / "docs" / "live_scripts" / "propose_and_confirm.md").read_text()
    step0 = script.index("## Step 0")
    assert step0 < script.index("## The 10 steps")
    assert "com.apple.calculator" in script[step0:] and "app=com.apple.calculator" in script


def test_the_live_scorer_takes_a_bounded_range():
    scorer = (ROOT / "docs" / "live_scripts" / "score_propose_and_confirm.py").read_text()
    assert "BETWEEN ? AND ?" in scorer and "mode=ro" in scorer
