"""
DECISIONS.md #71: a one-off transcript session outside the benchmark. With EVIE_TRANSCRIPT_SESSION=1 (off by default),
each push-to-talk utterance appends "n<TAB>verb classes<TAB>raw transcript" to ~/evie_transcripts_tmp.txt (0600) and is
NOT run (no screen read, no action, no audit row, nothing in evie.db). `service.out` gets codes only. Fakes only.
Written before the implementation.
"""
import os
import re
import stat
from pathlib import Path

import pytest

from services.stt import voice_input
from services.stt.ptt import PushToTalk
from test_stt import Clock, FakeEngine, FakeFeedback, FakeMic

ROOT = Path(__file__).resolve().parents[1]


def session_module():
    from services.stt import transcript_session
    return transcript_session


@pytest.fixture
def tmp_file(tmp_path, monkeypatch):
    ts = session_module()
    path = tmp_path / "evie_transcripts_tmp.txt"
    monkeypatch.setattr(ts, "PATH", str(path))
    return path


def make(text, monkeypatch, on=True):
    if on:
        monkeypatch.setenv("EVIE_TRANSCRIPT_SESSION", "1")
    else:
        monkeypatch.delenv("EVIE_TRANSCRIPT_SESSION", raising=False)
    commands, lines = [], []
    vi = voice_input.VoiceInput(FakeEngine(text), FakeMic(), PushToTalk("hold"),
                                run_command=lambda t: commands.append(t) or {"status": "OK"}, is_busy=lambda: False,
                                feedback=FakeFeedback(), clock=Clock(), emit=lines.append, spawn=lambda fn: fn())
    vi.open()
    return vi, commands, lines


def test_off_by_default_nothing_is_written_and_the_command_runs(tmp_file, monkeypatch):
    vi, commands, _ = make("Click list views.", monkeypatch, on=False)
    vi.key_down(); vi.key_up()
    assert commands == ["Click list views."] and not tmp_file.exists()


def test_on_each_utterance_is_written_with_its_verb_and_not_run(tmp_file, monkeypatch):
    vi, commands, _ = make("Click list views.", monkeypatch)
    vi.key_down(); vi.key_up()
    vi.key_down(); vi.key_up()
    assert commands == []
    assert tmp_file.read_text(encoding="utf-8").splitlines() == ["1\tCLICK\tClick list views.",
                                                                 "2\tCLICK\tClick list views."]


def test_the_file_is_private(tmp_file, monkeypatch):
    vi, _, _ = make("Click gallery.", monkeypatch)
    vi.key_down(); vi.key_up()
    assert stat.S_IMODE(os.stat(tmp_file).st_mode) == 0o600


def test_a_compound_utterance_lists_every_verb_class(tmp_file, monkeypatch):
    vi, _, _ = make("Reload this page and click gallery.", monkeypatch)
    vi.key_down(); vi.key_up()
    assert tmp_file.read_text(encoding="utf-8").split("\t")[1] == "RELOAD,CLICK"


def test_dictation_is_written_not_typed(tmp_file, monkeypatch):
    vi, commands, lines = make("Type see you at lunch.", monkeypatch)
    vi.key_down(); vi.key_up()
    assert commands == [] and "TYPE" in tmp_file.read_text(encoding="utf-8")


def test_the_log_line_carries_codes_only(tmp_file, monkeypatch):
    vi, _, lines = make("Click zqxjv secret.", monkeypatch)
    vi.key_down(); vi.key_up()
    assert "TRANSCRIPT_SESSION n=1 verbs=CLICK" in lines
    assert not any("zqxjv" in l for l in lines)


def test_the_flag_must_be_exactly_1(tmp_file, monkeypatch):
    monkeypatch.setenv("EVIE_TRANSCRIPT_SESSION", "true")
    assert session_module().enabled() is False


def test_the_default_path_is_the_home_temp_file_never_the_database():
    ts = session_module()
    assert ts.DEFAULT_PATH == os.path.expanduser("~/evie_transcripts_tmp.txt") and "evie.db" not in ts.DEFAULT_PATH


def test_the_launcher_passes_the_flag_only_when_exactly_1():
    src = (ROOT / "packaging/macos/EvieLauncher.swift").read_text()
    assert 'ProcessInfo.processInfo.environment["EVIE_TRANSCRIPT_SESSION"] == "1"' in src
    assert 'child.environment?["EVIE_TRANSCRIPT_SESSION"] = "1"' in src
