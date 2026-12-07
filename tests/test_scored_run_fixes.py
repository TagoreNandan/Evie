"""
Fixes accepted after the scored whisper run (DECISIONS.md #39): #41 verb punctuation, #42 prompt v2 freeze,
#43 "to" as the digit 2, #44 Escape with a selection, #45 held-out set 3 and its scorer, #46 October scripts gone.
Fakes only.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from cc_fixtures import TEXT_AREA, observation
from services import computer_control_router as router
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import ActionStatus as A, Op
from services.stt import config
from test_computer_control_executor import textedit
from test_computer_control_press_key import _press, _setup

ROOT = Path(__file__).resolve().parent.parent
SPIKE = ROOT / "spikes" / "stt"
compact = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())


# --- 41. punctuation straight after the verb is dropped ---

@pytest.mark.parametrize("heard, normalized", [
    ("Open, calculator.", "open calculator"), ("Quit, calculator.", "quit calculator"),
    ("Quit, text edit.", "quit text edit"), ("Click, press.", "click press"), ("Open. Notes", "open notes"),
    ("Switch to, Finder.", "switch to finder"), ("Go back to, Safari", "go back to safari"),
    ("Hey Evie, open, notes", "open notes"), ("click one.", "click one"),
])
def test_punctuation_after_the_verb_is_dropped(heard, normalized):
    assert router.normalize_transcript(heard) == normalized


def test_punctuation_later_in_the_sentence_is_kept():
    assert router.normalize_transcript("type hello, world") == "type hello, world"
    assert router.normalize_transcript("Type, call mom, then dad.") == "type call mom, then dad"


@pytest.mark.parametrize("heard, rule", [("Open, calculator.", "activate"), ("Quit, calculator.", "quit"),
                                         ("Switch to, Finder.", "activate")])
def test_whisper_comma_forms_now_route_as_commands(heard, rule):
    intent = router.normalize_conversational_intent(heard)[0]
    assert router.classify(intent).rule == rule


# --- 47. prompt v1 restored (v2 of #42 retired) ---

V1_SHA256 = "5195707fb05fbc1620246f30d058bbcaa5e57d1413fe2b846661c7d162022e29"            # the ruling #21 freeze
V2_SHA256 = "5fbfcf066b6e70be4aa415ef98e0a181583f66b2fc360001151803a4859640e2"            # retired by #47


def test_the_v1_prompt_is_frozen_in_both_places():
    frozen = json.loads((SPIKE / "frozen.json").read_text())
    assert frozen["ruling"] == 47 and frozen["prompt_sha256"] == config.PROMPT_SHA256 == V1_SHA256
    assert (SPIKE / "prompt.txt").read_bytes() == (ROOT / "services/stt/prompt.txt").read_bytes()
    assert config.sha256(config.PROMPT_FILE) == V1_SHA256 != V2_SHA256
    assert frozen["model_sha256"] == config.MODEL_SHA256                              # model unchanged from #21


def test_the_spike_generator_writes_v1_again():
    src = (SPIKE / "make_prompt.py").read_text()
    assert 'VERBS = "Open, switch to, quit, close, click, press, type' in src and "COMMANDS = (" not in src


# --- 43. "to" is the digit 2 only when nothing is named "to" and a 2/two control exists ---

def _button(label):
    return {"role": "AXButton", "label": label, "enabled": True, "actions": ("AXPress",)}


def test_click_to_proposes_two_when_no_control_is_named_to():
    # #43 found the 2/two control; #50 makes "to" a proposal ("Did you mean two?") instead of a click
    d = choose("click to", observation((_button("one"), _button("two")))).decision
    assert isinstance(d, AskDecision) and d.reason == "CONFIRM_TARGET" and d.candidates == (1,)
    d = choose("click to", observation((_button("1"), _button("2")))).decision
    assert isinstance(d, AskDecision) and d.candidates == (1,)


def test_a_control_named_to_wins():
    d = choose("click to", observation((_button("two"), _button("To")))).decision
    assert isinstance(d, ValidatedAction) and d.target_index == 1


def test_no_two_control_means_not_found():
    d = choose("click to", observation((_button("one"), _button("OK")))).decision
    assert isinstance(d, BlockedDecision) and d.reason == "CONTROL_NOT_FOUND"


@pytest.mark.parametrize("utterance", ["click too", "switch to", "click to the left"])
def test_only_a_bare_to_after_click_is_mapped(utterance):
    d = choose(utterance, observation((_button("two"),))).decision
    assert not (isinstance(d, ValidatedAction) and d.op is Op.CLICK_ELEMENT and d.target_index == 0)


# --- 44. Escape may be pressed with a selection; other keys still may not ---

def test_escape_is_pressed_with_a_selection_and_never_claims_verified():
    backend, clock, cache = _setup(textedit())
    backend.app.attrs["AXFocusedUIElement"].sel = (0, 2)
    r, _ = _press(backend, clock, cache, "ESCAPE")
    assert r.status is A.NOT_VERIFIABLE and r.reason == "NO_OBSERVABLE_KEY_EFFECT"
    assert len(backend.posted) == 1 and backend.posted[0][1] == "ESCAPE"


@pytest.mark.parametrize("key", ["SPACE", "RETURN", "TAB", "RIGHT_ARROW", "LEFT_ARROW"])
def test_every_other_key_still_refuses_a_selection(key):
    backend, clock, cache = _setup(textedit())
    backend.app.attrs["AXFocusedUIElement"].sel = (0, 2)
    r, _ = _press(backend, clock, cache, key)
    assert (r.status, r.reason) == (A.BLOCKED, "SELECTION_NOT_EMPTY") and backend.posted == []


# --- 45. held-out set 3 and its scorer ---

def test_held_out_set_3_is_20_new_phrases():
    new = json.loads((SPIKE / "phrases3.json").read_text())["command"]
    assert len(new) == len({compact(p) for p in new}) == 20
    earlier = {compact(p) for p in json.loads((SPIKE / "phrases.json").read_text())}
    p2 = json.loads((SPIKE / "phrases2.json").read_text())
    earlier |= {compact(p) for p in p2["command"] + p2["dictation"]}
    earlier |= {compact(p) for p in ("open Calculator", "click one", "click two", "click plus", "click three",
                                     "click equals", "click all clear", "click seven", "click times", "click eight",
                                     "click percent", "switch to Finder", "open TextEdit", "press enter",
                                     "press tab", "press space", "select all", "press escape", "quit TextEdit",
                                     "quit Calculator")}                                     # the #39 run
    prompt = {compact(s) for s in (ROOT / "services/stt/prompt.txt").read_text().split(".")}
    assert not [p for p in new if compact(p) in earlier | prompt]
    assert not any(p.lower().startswith(("type ", "write ")) for p in new)              # no dictation (#33)


@pytest.fixture
def scorer():
    sys.path.insert(0, str(SPIKE))
    try:
        spec = importlib.util.spec_from_file_location("score_run", SPIKE / "score_run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.path.remove(str(SPIKE))


def test_scorer_pairs_the_kth_engine_line_with_the_kth_phrase(scorer):
    out = ["STT_SESSION READY mode=hold load_ms=1 peak_rss_mb=1", "STT_BUSY",
           "STT OK audio_ms=900 decode_ms=800 peak_rss_mb=1", "1 COMMAND_RECEIVED",
           "STT STT_TIMEOUT audio_ms=1500 decode_ms=2010 peak_rss_mb=1",
           "STT OK audio_ms=900 decode_ms=950 peak_rss_mb=1", "STT_REFUSED DICTATION_CONFIRMATION_NOT_BUILT"]
    attempts = scorer.engine_lines(out)
    assert [a["code"] for a in attempts] == ["OK", "STT_TIMEOUT", "OK"]
    result = scorer.score(["click four", "click add", "click 8"], attempts, ["Click four.", "Click eight."])
    assert [r["correct"] for r in result["rows"]] == [True, False, False]                # "eight" != "8"
    assert result["median_decode_ms"] == 875 and result["correct"] == 1 and not result["passes"]


def test_scorer_bar(scorer):
    attempts = [{"code": "OK", "audio_ms": 1, "decode_ms": 900}] * 20
    phrases = [f"click {n}" for n in range(20)]
    assert scorer.score(phrases, attempts, list(phrases))["passes"]
    heard = list(phrases)
    heard[0] = heard[1] = heard[2] = "wrong"
    assert not scorer.score(phrases, attempts, heard)["passes"]                          # 17/20
    slow = [{"code": "OK", "audio_ms": 1, "decode_ms": 1000}] * 20
    assert not scorer.score(phrases, slow, list(phrases))["passes"]                      # median must be < 1 s


# --- 46. the October verify scripts are gone ---

@pytest.mark.parametrize("name", ["verify_bottleneck_fixes.py", "verify_all_pipeline_upgrades.py",
                                  "verify_native_and_splitter.py"])
def test_broken_october_scripts_are_deleted(name):
    assert not (ROOT / name).exists()


# --- 48. the scorer aligns attempts by content and order, never by position ---

# The set 3 run (2026-12-06, audit rows 1270-1308): the 28 engine attempts exactly as service.out printed them
# (code, audio_ms, decode_ms). The transcripts were deleted with the debug log, so these TEXTS are a reconstruction
# consistent with each attempt's audit outcome (CONTROL_NOT_FOUND, UNKNOWN_APP, KEY_NOT_VALIDATED, two dialog clicks
# after the list); the structure - a first-attempt timeout, retries, extras - is the run's.
SET3_ATTEMPTS = [("STT_TIMEOUT", 2090, 2003), ("OK", 1730, 1033), ("OK", 1550, 1145), ("OK", 1850, 955),
                 ("OK", 1670, 902), ("OK", 1890, 1123), ("OK", 1670, 889), ("OK", 1460, 897), ("OK", 1850, 1079),
                 ("OK", 1460, 920), ("OK", 1460, 928), ("OK", 1550, 903), ("OK", 1580, 928), ("OK", 1800, 891),
                 ("OK", 1520, 873), ("OK", 1820, 914), ("OK", 1490, 1092), ("OK", 1850, 908), ("OK", 1520, 984),
                 ("OK", 1790, 898), ("OK", 2040, 900), ("OK", 1730, 960), ("OK", 1880, 1076), ("OK", 1550, 933),
                 ("OK", 1610, 910), ("OK", 1880, 911), ("OK", 1520, 862), ("OK", 2180, 1085)]
SET3_HEARD = ["Go to calculator.", "Click for.", "Click for.", "Click for.", "Click four.", "Click at.",
              "Click fight.", "Click multiply.", "Quick six.", "Click minus.", "Click nine.", "Click divide.",
              "Click zero.", "Click decimal.", "Close calculator.", "Switch to text it.", "Switch to TextEdit.",
              "Press return.", "Press left arrow.", "Press right arrow.", "Press down arrow.", "Press down arrow.",
              "Go to finder.", "Go to TextEdit.", "Close TextEdit.", "Click don't save.", "Click don't save."]
# phrase index (1-based) each attempt belongs to; 0 = an extra after the list
SET3_OWNERS = [1, 1, 2, 2, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 13, 14, 15, 16, 17, 17, 18, 19, 20, 0, 0]


def _set3(scorer):
    phrases3 = json.loads((SPIKE / "phrases3.json").read_text())["command"]
    attempts = [{"code": c, "audio_ms": a, "decode_ms": d} for c, a, d in SET3_ATTEMPTS]
    return phrases3, attempts


def test_set3_attempts_align_by_content_and_order(scorer):
    phrases3, attempts = _set3(scorer)
    texts = iter(SET3_HEARD)
    owners = scorer.align(phrases3, [next(texts) if a["code"] == "OK" else None for a in attempts])
    assert [j + 1 if j < len(phrases3) else 0 for j in owners] == SET3_OWNERS


def test_set3_first_attempt_score_counts_retries_and_timeouts_as_misses(scorer):
    phrases3, attempts = _set3(scorer)
    result = scorer.score(phrases3, attempts, SET3_HEARD)
    misses = [r["n"] for r in result["rows"] if not r["correct"]]
    assert misses == [1, 2, 3, 4, 6, 13]                       # 1: timeout; 2-4, 6, 13: first transcript wrong
    assert result["rows"][0]["code"] == "STT_TIMEOUT" and result["rows"][0]["attempts"] == 2
    assert result["rows"][1]["attempts"] == 4 and result["rows"][16]["correct"]       # down arrow heard right
    assert (result["correct"], result["retries"], len(result["extras"])) == (14, 6, 2)
    assert not result["passes"]


def test_positional_pairing_would_have_scored_this_run_wrongly(scorer):
    phrases3, attempts = _set3(scorer)
    texts = iter(SET3_HEARD)
    positional = [next(texts) if a["code"] == "OK" else None for a in attempts][:20]
    wrong = sum(t is None or compact(t) != compact(p) for t, p in zip(positional, phrases3))
    assert wrong >= 15                                         # the misaligned report; the aligned score is 14/20


def test_a_clean_run_aligns_one_to_one(scorer):
    phrases = ["click four", "click add", "press return"]
    assert scorer.align(phrases, ["Click four.", "Click add.", "Press return."]) == [0, 1, 2]


def test_a_refusal_is_the_miss_of_the_phrase_it_interrupts(scorer):
    phrases = ["click four", "click add", "press return"]
    attempts = [{"code": "OK", "audio_ms": 1, "decode_ms": 900}, {"code": "STT_NO_SPEECH", "audio_ms": 1,
                "decode_ms": 900}, {"code": "OK", "audio_ms": 1, "decode_ms": 900}]
    result = scorer.score(phrases, attempts, ["Click four.", "Press return."])
    assert [r["code"] for r in result["rows"]] == ["OK", "STT_NO_SPEECH", "OK"] and result["correct"] == 2


def test_a_phrase_never_attempted_is_reported(scorer):
    result = scorer.score(["click four", "click add", "press return"],
                          [{"code": "OK", "audio_ms": 1, "decode_ms": 900}] * 2, ["Click four.", "Press return."])
    assert [r["code"] for r in result["rows"]] == ["OK", "NO_ATTEMPT", "OK"]
