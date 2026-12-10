"""
DECISIONS.md #74 and #73, from benchmark run 5 and the #71 session. Written before the implementation.

#74: within a click/tap command, commas, periods and hyphens between target words are dropped before matching
("Click tab, overview." -> "tab overview"); a following part that starts with its own click verb still splits;
"Copy, paste." is unchanged.

#73: a confirmation "yes" is re-asked when quieter than -50 dBFS, or, once the session has at least 3 earlier spoken
utterances, more than 9 dB below their median. `1 CONFIRM_TOO_QUIET rms_dbfs=<x> delta_db=<y>`.
"""
import re

import pytest

from cc_fixtures import observation
from services.computer_control.chooser import ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import Op, normalize_voice_transcript
from services.computer_control_router import normalize_conversational_intent
from test_propose_and_confirm import PAD, Run, button

B = lambda label, role="AXButton": {"role": role, "label": label, "enabled": True, "actions": ("AXPress",)}
WINDOW = (B("Share"), B("Tab Overview"), B("list view", "AXRadioButton"), B("gallery view", "AXRadioButton"),
          B("OK"), B("Cancel"), B("Wi-Fi"), B("1.5x"))


def decide(said):
    subs = normalize_conversational_intent(said) or [said]
    obs = observation(WINDOW, obs_id="p1")
    return subs, [choose(normalize_voice_transcript(s)[1] or s, obs).decision for s in subs]


def clicks(d, label):
    return isinstance(d, ValidatedAction) and d.op is Op.CLICK_ELEMENT and WINDOW[d.target_index]["label"] == label


# --- #74 ---

@pytest.mark.parametrize("said, label", [("Click tab, overview.", "Tab Overview"), ("Click, tab, overview.", "Tab Overview"),
                                         ("Click, list, view.", "list view"), ("Click tab-overview.", "Tab Overview"),
                                         ("Click tab. Overview.", "Tab Overview"), ("Tap list, view.", "list view")])
def test_punctuation_between_target_words_is_dropped(said, label):
    subs, ds = decide(said)
    assert len(subs) == 1 and clicks(ds[0], label)


def test_copy_paste_is_unchanged():
    assert normalize_conversational_intent("Copy, paste.") == ["copy paste"]


def test_a_part_starting_with_its_own_click_verb_still_splits():
    subs, ds = decide("Click OK, click Cancel.")
    assert subs == ["click ok", "click cancel"] and clicks(ds[0], "OK") and clicks(ds[1], "Cancel")


@pytest.mark.parametrize("said, label", [("Click Wi-Fi.", "Wi-Fi"), ("Click wi fi.", "Wi-Fi"), ("Click 1.5x.", "1.5x")])
def test_hyphenated_and_numeric_labels_still_match_exactly(said, label):
    _, ds = decide(said)
    assert clicks(ds[0], label)


# --- #73 ---

def ask_send(tmp_path):
    run = Run(tmp_path, targets=PAD + (button("Send"),))
    run.say("click send")
    return run


@pytest.mark.parametrize("rms, median", [(-42.7, -38.0), (-41.0, -38.0), (-43.5, -40.1)])
def test_run_5s_three_yeses_are_accepted(tmp_path, rms, median):
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt", input_rms=rms, input_median=median)
    assert run.worker.acts == ["click_element"]


def test_row_1550s_yes_is_re_asked(tmp_path, capsys):
    run = ask_send(tmp_path)
    out = run.runtime.run("yes", source="ptt", input_rms=-45.0, input_median=-33.6)
    assert out["status"] == "CONFIRMATION_TOO_QUIET" and run.worker.acts == []
    assert "1 CONFIRM_TOO_QUIET rms_dbfs=-45.0 delta_db=-11.4" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("rms, acts", [(-45.0, ["click_element"]), (-49.9, ["click_element"]), (-50.1, [])])
def test_without_a_session_median_only_the_minus_50_floor_applies(tmp_path, rms, acts):
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt", input_rms=rms)
    assert run.worker.acts == acts


@pytest.mark.parametrize("rms, acts", [(-42.9, ["click_element"]), (-43.1, [])])
def test_the_relative_margin_is_9_db(tmp_path, rms, acts):
    run = ask_send(tmp_path)
    run.runtime.run("yes", source="ptt", input_rms=rms, input_median=-34.0)
    assert run.worker.acts == acts


def test_a_quiet_no_is_unchanged(tmp_path):
    run = ask_send(tmp_path)
    assert run.runtime.run("no", source="ptt", input_rms=-60.0, input_median=-33.0)["status"] == "CONFIRMATION_DECLINED"


# --- #73: the session median in VoiceInput ---

class LevelsMic:
    def __init__(self, levels):
        self.levels = list(levels)

    def open(self):
        return None

    def close(self):
        pass

    def begin(self):
        pass

    def end(self):
        import numpy as np
        from test_stt_level import tone
        return tone(round(32767 * 10 ** (self.levels.pop(0) / 20) * (2 ** 0.5)))


class SeqEngine:
    load_ms = 5

    def __init__(self, codes):
        self.codes = list(codes)

    def load(self):
        return None

    def transcribe(self, audio):
        from services.stt.engine import SttResult
        code = self.codes.pop(0)
        return SttResult(None if code else "click send", code, 900, 400)


def test_voice_input_sends_the_median_of_earlier_spoken_utterances_only():
    from services.stt import voice_input
    from services.stt.ptt import PushToTalk
    from test_stt import Clock, FakeFeedback
    seen = []
    vi = voice_input.VoiceInput(SeqEngine([None, "STT_NO_SPEECH", None, None, None]),
                                LevelsMic([-33.0, -55.0, -34.0, -35.0, -45.0]), PushToTalk("hold"),
                                run_command=lambda t: seen.append(vi.session_median()) or {"status": "OK"},
                                is_busy=lambda: False, feedback=FakeFeedback(), clock=Clock(), emit=lambda l: None,
                                spawn=lambda fn: fn())
    vi.open()
    for _ in range(5):
        vi.key_down(); vi.key_up()
    assert seen[:3] == [None, None, None]                 # fewer than 3 earlier spoken utterances (no-speech excluded)
    assert seen[3] is not None and abs(seen[3] - (-34.0)) <= 0.3


def test_the_service_passes_the_median_to_the_router(monkeypatch):
    from test_stt import service, start
    svc, _ = service(monkeypatch)
    start(svc)
    got = {}
    monkeypatch.setattr("services.computer_control_router.handle",
                        lambda t, source="ipc", input_rms=None, input_median=None:
                        got.update(rms=input_rms, median=input_median) or
                        {"status": "SESSION_ENDED", "final_state": "DONE_VERIFIED"})
    svc.run_voice_command("yes", "sess", input_rms=-45.0, input_median=-33.6)
    assert got == {"rms": -45.0, "median": -33.6}
