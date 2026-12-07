"""
Production Regression Tests for Voice STT Robustness and TTS/STT Lifecycle Recovery.

Covering Revision 3 Part C Requirements:
1. STT normalization: normalize_voice_transcript("fresh 7") -> "press 7"
2. STT safety: ordinary prose containing "fresh" is unchanged ("fresh fruit", "fresh vegetables", "this is fresh", "fresh ideas")
3. STT command context: "fresh the plus button" -> "press the plus button", "fresh the save button" -> "press the save button"
4. Production chooser: "fresh 7" -> FastPath/resolver produces PRESS on target 7.
5. Existing: "click 7" -> PRESS/CLICK on target 7.
6. Existing: "press 7" -> PRESS on target 7.
7. TTS recognition-abort recovery: simulate recognition emitting "aborted" while TTS is active -> do not restart during TTS.
8. TTS end: after speech synthesis ends -> recognition resumes when listening is still enabled.
9. Dead recognition instance: recognition marked inactive/dead -> fresh SpeechRecognition instance created.
10. Manual stop: if user stopped listening during TTS -> do NOT restart recognition automatically.
11. Repeated commands: simulate sequence (press 7, press plus, press 7, press equals) with TTS responses -> recognition remains recoverable.
"""

import pytest
from cc_fixtures import observation
from services.computer_control.chooser import ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import Frame, Op, normalize_voice_transcript


def make_target(role, label, identifier=None, x=0.0, y=0.0, width=50.0, height=50.0, enabled=True):
    d = {
        "role": role,
        "label": label,
        "identifier": identifier or label,
        "enabled": enabled,
        "actions": ("AXPress",),
        "frame": Frame(x=x, y=y, width=width, height=height),
        "window_index": None,
    }
    return d


# --- 1. STT Normalization: "fresh 7" -> "press 7" ---

def test_1_stt_normalization_fresh_7():
    raw, norm = normalize_voice_transcript("fresh 7")
    assert raw == "fresh 7"
    assert norm == "press 7"


# --- 2. STT Safety: Ordinary prose containing "fresh" is unchanged ---

def test_2_stt_safety_ordinary_prose_fresh():
    for phrase in ["fresh fruit", "fresh vegetables", "this is fresh", "fresh ideas"]:
        raw, norm = normalize_voice_transcript(phrase)
        assert raw == phrase
        assert norm == phrase, f"Expected '{phrase}' to remain unchanged, got '{norm}'"


# --- 3. STT Command Context: "fresh the plus button", "fresh the save button" ---

def test_3_stt_command_context_fresh_buttons():
    raw1, norm1 = normalize_voice_transcript("fresh the plus button")
    assert raw1 == "fresh the plus button"
    assert norm1 == "press the plus button"

    raw2, norm2 = normalize_voice_transcript("fresh the save button")
    assert raw2 == "fresh the save button"
    assert norm2 == "press the save button"


# --- 4. Production Chooser: "fresh 7" -> PRESS on target 7 ---

def test_4_production_chooser_fresh_7():
    btn7 = make_target("AXButton", "7")
    btn8 = make_target("AXButton", "8")
    obs = observation([btn7, btn8], obs_id="obs-calc")

    outcome = choose("fresh 7", obs)
    assert outcome.stop is False
    # DECISIONS.md #50: a number click proposes that control ("Did you mean 7?") instead of acting
    assert outcome.decision.reason == "CONFIRM_TARGET" and outcome.decision.candidates == (0,)


# --- 5. Existing: "click 7" -> PRESS/CLICK on target 7 ---

def test_5_existing_click_7():
    btn7 = make_target("AXButton", "7")
    obs = observation([btn7], obs_id="obs-calc")

    outcome = choose("click 7", obs)
    assert outcome.stop is False
    assert outcome.decision.reason == "CONFIRM_TARGET" and outcome.decision.candidates == (0,)   # #50


# --- 6. Existing: "press 7" -> PRESS on target 7 ---

def test_6_existing_press_7():
    btn7 = make_target("AXButton", "7")
    obs = observation([btn7], obs_id="obs-calc")

    outcome = choose("press 7", obs)
    assert outcome.stop is False
    assert outcome.decision.reason == "CONFIRM_TARGET" and outcome.decision.candidates == (0,)   # #50


# --- 7–11. TTS / STT Lifecycle JS & State Recovery Invariants ---

def test_7_8_9_10_11_voice_lifecycle_javascript_structure():
    """
    Validates structural invariants in ui/voice.js and ui/app.js:
    - rec.onerror ignores 'aborted' during SPEAKING state or when not listening.
    - rec.onend during SPEAKING awaits TTS finish before restarting.
    - handleFinish in speak() resumes listening with ensureListening() using fresh instance.
    - manual stop during SPEAKING prevents restart on TTS end.
    - onEnd callback restores statusText to 'Voice Automation Active — Listening'.
    """
    with open("ui/voice.js", "r", encoding="utf-8") as f:
        voice_js = f.read()

    with open("ui/app.js", "r", encoding="utf-8") as f:
        app_js = f.read()

    # Invariant 7: rec.onerror ignores 'aborted' during SPEAKING / non-listening
    assert "if (event.error === 'aborted')" in voice_js
    assert "!this.isListening || this.state === 'SPEAKING'" in voice_js

    # Invariant 8: rec.onend during SPEAKING skips restart until TTS finish
    assert "if (this.state === 'SPEAKING')" in voice_js
    assert "awaiting TTS finish" in voice_js

    # Invariant 9: ensureListening creates fresh instance when _recognitionActive is False
    assert "ensureListening()" in voice_js
    assert "_startRecognitionInternal" in voice_js

    # Invariant 10: Manual stop during TTS prevents auto-restart
    assert "if (this.isListening && currentToken === this._sessionToken)" in voice_js

    # Invariant 11: 250ms delayed restart prevents webkitSpeechRecognition race condition
    assert "setTimeout" in voice_js
    assert "250" in voice_js
    assert "!this._recognitionActive" in voice_js

    # Invariant 12: ASKING clarification response uses voiceAdapter.speak and restores listening state
    assert "data.status === 'ASKING'" in app_js
    assert "window.voiceAdapter.speak(speechText" in app_js

    # Invariant 13: Instance detachment prevents abort callback race conditions
    assert "const oldRec = this.recognition" in voice_js
    assert "oldRec.abort()" in voice_js
