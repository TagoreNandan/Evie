"""
DECISIONS.md #67, from benchmark runs 1 and 2 (task 4's first attempt missed in every session; whisper decodes each
utterance independently, so the open question is the audio): every push-to-talk utterance logs
`STT_LEVEL n=<utterance in session> rms_dbfs=<x> peak_dbfs=<y> audio_ms=<z>` before decoding. Numbers only.
"""
import re

import numpy as np
import pytest

from services.stt import voice_input
from services.stt.ptt import PushToTalk
from services.stt.voice_input import LEVEL_FLOOR_DBFS, input_level
from test_stt import Clock, FakeEngine, FakeFeedback

LINE = re.compile(r"STT_LEVEL n=\d+ rms_dbfs=-?\d+\.\d peak_dbfs=-?\d+\.\d audio_ms=\d+")


class LevelMic:
    """Returns the given int16 audio on each end()."""

    def __init__(self, audio):
        self.audio = audio

    def open(self):
        return None

    def close(self):
        pass

    def begin(self):
        pass

    def end(self):
        return self.audio


def tone(amplitude, seconds=1.0):
    t = np.arange(int(16000 * seconds))
    return (amplitude * np.sin(2 * np.pi * 440 * t / 16000)).astype(np.int16)


# --- the level itself ---

@pytest.mark.parametrize("amplitude, rms, peak", [(16384, -9.0, -6.0), (32767, -3.0, 0.0), (1638, -29.0, -26.0)])
def test_a_sine_tone_reads_its_known_level(amplitude, rms, peak):
    r, p = input_level(tone(amplitude))
    assert abs(r - rms) <= 0.2 and abs(p - peak) <= 0.2


def test_silence_and_no_audio_read_the_floor_not_minus_infinity():
    assert input_level(np.zeros(16000, dtype=np.int16)) == (LEVEL_FLOOR_DBFS, LEVEL_FLOOR_DBFS)
    assert input_level(np.zeros(0, dtype=np.int16)) == (LEVEL_FLOOR_DBFS, LEVEL_FLOOR_DBFS)


def test_values_are_rounded_to_a_tenth_of_a_db():
    r, p = input_level(tone(12345))
    assert r == round(r, 1) and p == round(p, 1)


# --- the log line ---

def make(audio, text="click tab overview", code=None):
    lines = []
    vi = voice_input.VoiceInput(FakeEngine(text, code), LevelMic(audio), PushToTalk("hold"),
                                run_command=lambda t: {"status": "OK"}, is_busy=lambda: False,
                                feedback=FakeFeedback(), clock=Clock(), emit=lines.append, spawn=lambda fn: fn())
    return vi, lines


def levels(lines):
    return [l for l in lines if l.startswith("STT_LEVEL")]


def test_every_utterance_logs_one_level_line_before_decoding():
    vi, lines = make(tone(16384, seconds=1.5))
    assert vi.open() is None
    vi.key_down(); vi.key_up()
    vi.close()
    lv = levels(lines)
    assert len(lv) == 1 and LINE.fullmatch(lv[0]), lv
    assert lv[0] == "STT_LEVEL n=1 rms_dbfs=-9.0 peak_dbfs=-6.0 audio_ms=1500"
    assert lines.index(lv[0]) < next(i for i, l in enumerate(lines) if l.startswith("STT OK"))


def test_n_counts_utterances_within_a_session_and_restarts_with_the_next():
    vi, lines = make(tone(1638))
    vi.open()
    for _ in range(3):
        vi.key_down(); vi.key_up()
    vi.close()
    vi.open()
    vi.key_down(); vi.key_up()
    assert [re.search(r"n=(\d+)", l).group(1) for l in levels(lines)] == ["1", "2", "3", "1"]


def test_a_refused_or_failed_decode_still_logs_its_level():
    vi, lines = make(tone(1638), code="STT_NO_SPEECH")
    vi.open()
    vi.key_down(); vi.key_up()
    assert len(levels(lines)) == 1


def test_the_level_line_carries_no_words():
    vi, lines = make(tone(16384), text="click zqxjv secret")
    vi.open()
    vi.key_down(); vi.key_up()
    assert not any("zqxjv" in l for l in levels(lines)) and LINE.fullmatch(levels(lines)[0])
