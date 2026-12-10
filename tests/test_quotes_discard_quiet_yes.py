"""
DECISIONS.md #70, from the #69 live check (rows 1549-1550: "Don’t Save" clicked in Mail's save sheet after a near-miss
question and a -45.0 dBFS "yes"; run 2 rows 1466-1467 the same pattern):
  1. typographic quotes (’ ‘ ‛ ʼ “ ” „) are normalised to ' and " in label matching (generic);
  2. discard-type buttons (Don't Save, Discard, Delete Draft; data list) are MEDIUM: Evie asks before clicking;
  3. a confirmation "yes" quieter than -40 dBFS RMS is not accepted: Evie re-asks once (`CONFIRM_TOO_QUIET`, codes
     only); a second quiet "yes" drops the question and runs nothing.
Fakes only. Written before the implementation.
"""
import re

import pytest

from cc_fixtures import observation
from services import computer_control_router as router
from services.computer_control.chooser import AskDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.gate import context_for, evaluate
from services.computer_control.models import (ClickElementArgs, GateOutcome, Op, ResolutionMethod, ResolvedTarget,
                                              RiskLevel, normalize, normalize_semantic_label)
from test_propose_and_confirm import PAD, Run, button

SHEET = (button("Don’t Save"), button("Cancel"), button("Save"))      # Mail's save sheet


# --- 1. typographic quotes ---

@pytest.mark.parametrize("typographic, plain", [("Don’t Save", "Don't Save"), ("Don‘t", "Don't"),
                                                ("itʼs", "it's"), ("“Quoted”", '"Quoted"'),
                                                ("„Low”", '"Low"')])
def test_typographic_quotes_normalise_to_plain(typographic, plain):
    assert normalize(typographic) == normalize(plain)
    assert normalize_semantic_label(typographic) == normalize_semantic_label(plain)


def test_click_dont_save_with_a_straight_apostrophe_is_an_exact_match():
    d = choose("click don't save", observation(SHEET, obs_id="q1")).decision
    assert isinstance(d, ValidatedAction) and d.op is Op.CLICK_ELEMENT and d.target_index == 0


# --- 2. discard-type buttons are MEDIUM ---

def _gate(label):
    obs = observation((button(label),), obs_id="g1")
    rt = ResolvedTarget(target=obs.targets[0], method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    return evaluate(context_for(Op.CLICK_ELEMENT, ClickElementArgs(), rt, obs, frozenset({obs.app.bundle_id})))


@pytest.mark.parametrize("label, kind", [("Don’t Save", "DISCARD"), ("Don't Save", "DISCARD"),
                                         ("Discard", "DISCARD"), ("Discard Changes", "DISCARD"),
                                         ("Delete Draft", "DELETE")])
def test_discard_type_buttons_ask_first(label, kind):
    d = _gate(label)
    assert (d.outcome, d.risk, d.reason) == (GateOutcome.ASK, RiskLevel.MEDIUM, f"CONFIRM_MEDIUM:{kind}")


@pytest.mark.parametrize("label", ["Save", "Cancel", "Save Draft"])
def test_saving_and_cancelling_stay_low(label):
    assert _gate(label).outcome is GateOutcome.ALLOW


def test_mail_save_sheet_dont_save_asks_then_yes_clicks(tmp_path):
    run = Run(tmp_path, targets=SHEET)
    out = run.say("click don't save")
    assert out.get("confirm_question") == "Do you want me to click Don’t Save?" and run.worker.acts == []
    assert run.rows()[-1] == ("click_element", "BLOCKED", "CONFIRM_MEDIUM:DISCARD")
    run.say("yes")
    assert run.worker.acts == ["click_element"]


def test_mail_save_sheet_dont_save_then_no_does_nothing(tmp_path):
    run = Run(tmp_path, targets=SHEET)
    assert run.say("click don't save").get("confirm_question") == "Do you want me to click Don\u2019t Save?"
    assert run.say("no")["status"] == "CONFIRMATION_DECLINED" and run.worker.acts == []


# --- 3. a quiet "yes" is not accepted ---

def ask_send(tmp_path):
    run = Run(tmp_path, targets=PAD + (button("Send"),))
    run.say("click send")
    return run


def test_a_quiet_yes_is_re_asked_and_nothing_runs(tmp_path, capsys):
    run = ask_send(tmp_path)
    pending = run.runtime.pending
    out = run.runtime.run("yes", source="ptt", input_rms=-45.0, input_median=-33.6)    # #73: 11.4 dB below
    kept = run.runtime.pending
    assert out["status"] == "CONFIRMATION_TOO_QUIET" and run.worker.acts == []
    assert kept is not None and kept.quiet_reasked and (kept.app, kept.name, kept.expires_at) == \
        (pending.app, pending.name, pending.expires_at)                    # same question, same window
    assert router.reply_for(out) == "I didn't hear that clearly. Please say yes or no."
    assert "1 CONFIRM_TOO_QUIET rms_dbfs=-45.0 delta_db=-11.4" in capsys.readouterr().out.splitlines()


def test_after_a_quiet_yes_a_clear_yes_clicks(tmp_path):
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt", input_rms=-45.0, input_median=-33.6)
    run.runtime.run("yes", source="ptt", input_rms=-30.0, input_median=-33.6)
    assert run.worker.acts == ["click_element"]


def test_a_second_quiet_yes_drops_the_question(tmp_path):
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt", input_rms=-45.0, input_median=-33.6)
    out = run.runtime.run("yes", source="ptt", input_rms=-44.0, input_median=-33.6)
    assert out["status"] == "CONFIRMATION_TOO_QUIET_DROPPED" and run.runtime.pending is None and run.worker.acts == []
    assert "did nothing" in router.reply_for(out)


@pytest.mark.parametrize("rms, acts", [(-40.0, ["click_element"]), (-40.1, ["click_element"])])
def test_the_threshold_is_minus_40_dbfs(tmp_path, rms, acts):
    """#73 replaced #70's fixed -40 dBFS (was: -40.1 re-asked): with no session median only the -50 floor applies."""
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt", input_rms=rms)
    assert run.worker.acts == acts


def test_a_quiet_no_is_accepted(tmp_path):
    run = ask_send(tmp_path)
    assert run.runtime.run("no", source="ptt", input_rms=-45.0)["status"] == "CONFIRMATION_DECLINED"


def test_an_unknown_level_is_unchanged(tmp_path):
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt")
    assert run.worker.acts == ["click_element"]


# --- plumbing: the level reaches the router ---

def test_voice_input_records_the_utterance_level():
    from services.stt import voice_input
    from services.stt.ptt import PushToTalk
    from test_stt import Clock, FakeEngine, FakeFeedback
    from test_stt_level import LevelMic, tone
    seen = []
    vi = voice_input.VoiceInput(FakeEngine("yes"), LevelMic(tone(1638)), PushToTalk("hold"),
                                run_command=lambda t: seen.append(vi.last_rms) or {"status": "OK"},
                                is_busy=lambda: False, feedback=FakeFeedback(), clock=Clock(), emit=lambda l: None,
                                spawn=lambda fn: fn())
    vi.open()
    vi.key_down(); vi.key_up()
    assert seen and abs(seen[0] - (-29.0)) <= 0.2


def test_the_service_passes_the_level_to_the_router(monkeypatch):
    import json
    from test_stt import service, start
    svc, _ = service(monkeypatch)
    start(svc)
    got = {}
    monkeypatch.setattr("services.computer_control_router.handle",
                        lambda t, source="ipc", input_rms=None: got.update(source=source, rms=input_rms) or
                        {"status": "SESSION_ENDED", "final_state": "DONE_VERIFIED"})
    svc.run_voice_command("yes", "sess", input_rms=-45.0)
    assert got == {"source": "ptt", "rms": -45.0}
