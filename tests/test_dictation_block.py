"""
DECISIONS.md #62, from benchmark run 1 (rows 1406, 1408: `set_text` SUCCESS under push-to-talk): the #33 block in
VoiceInput checks the raw transcript, but the router strips lead-ins first, so "please type ..." passed the block and
was typed. The block now also runs in the router on the normalised sub-commands (leading fillers skipped), before
anything runs. Every utterance logs `1 PARSED verb=<code>`. Fakes only.
"""
import re

import pytest

from services import computer_control_router as router
from test_propose_and_confirm import PAD, Run, button

LEAD_INS = [
    "Please type see you at lunch.", "Can you type see you at lunch?", "Could you type see you at lunch?",
    "Evie, type see you at lunch.", "I want to type see you at lunch.", "Okay, type see you at lunch.",
    "Okay type see you at lunch", "Now type see you at lunch.", "So type see you at lunch.",
    "Just type see you at lunch.", "Hey, type see you at lunch.", "Evie, please type see you at lunch.",
    "Okay, now type see you at lunch.", "Please write see you at lunch.", "Can you enter see you at lunch?",
    "Um, type see you at lunch.", "Alright, type see you at lunch.",
]


@pytest.mark.parametrize("said", LEAD_INS)
def test_every_lead_in_form_of_type_is_refused_under_push_to_talk(tmp_path, said, capsys):
    run = Run(tmp_path)
    out = run.say(said, source="ptt")
    assert out["status"] == "DICTATION_REFUSED" and run.worker.acts == []
    assert router.reply_for(out) == router.DICTATION_REFUSED_REPLY
    assert "1 REFUSED DICTATION_CONFIRMATION_NOT_BUILT" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("said", LEAD_INS[:6])
def test_nothing_is_observed_or_audited_for_a_refused_dictation(tmp_path, said):
    run = Run(tmp_path)
    run.say(said, source="ptt")
    assert run.world.n == 0 and run.rows() == []


def test_a_compound_utterance_with_dictation_runs_no_part_of_it(tmp_path):
    run = Run(tmp_path)
    assert len(router.parsed_commands("click add and type hello")) == 2
    out = run.say("click add and type hello", source="ptt")
    assert out["status"] == "DICTATION_REFUSED" and run.worker.acts == []


def test_the_refusal_says_what_voice_input_says():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "services/stt/voice_input.py").read_text()
    assert router.DICTATION_REFUSED_REPLY in src


@pytest.mark.parametrize("said", ["Please click add.", "Evie, click add.", "Can you click add?"])
def test_lead_ins_on_other_commands_still_run(tmp_path, said):
    run = Run(tmp_path)
    assert run.say(said, source="ptt").get("status") != "DICTATION_REFUSED"
    assert run.worker.acts == ["click_element"]


def test_okay_before_another_verb_is_unchanged_by_62(tmp_path):
    """Fillers are skipped only to classify; "okay copy" still is not a command, as before #62."""
    run = Run(tmp_path)
    assert run.say("Okay, copy.", source="ptt")["status"] == "NOT_A_COMMAND" and run.worker.acts == []


def test_the_browser_path_is_unchanged(tmp_path):
    run = Run(tmp_path)
    out = run.say("Please type see you at lunch.", source="ipc")
    assert out.get("status") != "DICTATION_REFUSED"


def test_a_non_answer_to_a_risk_question_still_reasks_and_types_nothing(tmp_path):
    run = Run(tmp_path, targets=PAD + (button("Send"),))
    run.say("click send")
    out = run.say("Please type hello.")
    assert out["status"] == "CONFIRMATION_REPEAT" and run.worker.acts == []
    run.say("yes")
    assert run.worker.acts == ["click_element"]


# --- 1 PARSED verb=<code> ---

@pytest.mark.parametrize("said, code", [
    ("click add", "CLICK"), ("Please type see you at lunch.", "TYPE"), ("Okay, type hello", "TYPE"), ("Copy.", "COPY"),
    ("paste", "PASTE"), ("scroll down", "SCROLL"), ("open Notes", "OPEN"), ("quit TextEdit", "QUIT"),
    ("Reload this page.", "RELOAD"), ("select all", "SELECT"), ("press enter", "PRESS"), ("yes", "YES"),
    ("coffee", "OTHER"),
])
def test_the_verb_class(said, code):
    assert [router.verb_class(c) for c in router.parsed_commands(said)][0] == code


def test_every_utterance_logs_parsed_codes_only(tmp_path, capsys):
    run = Run(tmp_path)
    for said in ("click add", "zqxjv blorp", "Please type zqxjv now"):
        run.say(said, source="ptt")
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("1 PARSED")]
    assert lines == ["1 PARSED verb=CLICK", "1 PARSED verb=OTHER", "1 PARSED verb=TYPE"]
    assert all(re.fullmatch(r"1 PARSED verb=[A-Z]+", l) for l in lines)


def test_answers_are_parsed_too(tmp_path, capsys):
    run = Run(tmp_path, targets=PAD + (button("Send"),))
    run.say("click send")
    capsys.readouterr()
    run.say("yes")
    assert "1 PARSED verb=YES" in capsys.readouterr().out.splitlines()
