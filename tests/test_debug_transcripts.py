"""
DECISIONS.md #28: opt-in transcript debugging. Off by default (nothing written anywhere); on only with
EVIE_DEBUG_TRANSCRIPTS=1, and then only to the 0600 debug file. Fakes only.
"""
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import services.debug_transcripts as debug
from cc_fixtures import FakeClock, observation
from services.computer_control.chooser_boundary import choose
from services.computer_control_log import SqliteStepLog
from services.computer_control_router import ComputerControlRuntime
from test_computer_control_audit import RouterWorker
from test_computer_control_session_integration import World

TOKEN = "zqxjv-debug-probe-7731"
ROOT = Path(__file__).resolve().parent.parent


def _lines():
    path = Path(debug.PATH)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _button(label):
    return {"role": "AXButton", "label": label, "enabled": True, "actions": ("AXPress",)}


def _run_router(utterance, tmp_path):
    world = World()
    world.clock = FakeClock()
    ComputerControlRuntime(RouterWorker(world), SqliteStepLog(str(tmp_path / "r.db")), clock=FakeClock()).run(utterance)


# --- off by default ---

def test_off_by_default_writes_nothing(tmp_path):
    assert not debug.enabled()
    debug.record("heard", text=TOKEN)
    choose(f"click {TOKEN}", observation((_button("OK"),)))
    _run_router(f"click {TOKEN}", tmp_path)
    client = TestClient(__import__("main").app)
    client.post("/voice/transcript", json={"transcript": TOKEN, "is_final": True})
    assert not Path(debug.PATH).exists()


@pytest.mark.parametrize("value", ["0", "true", "yes", ""])
def test_only_the_exact_value_1_turns_it_on(monkeypatch, value):
    monkeypatch.setenv(debug.ENV, value)
    debug.record("heard", text=TOKEN)
    assert not debug.enabled() and not Path(debug.PATH).exists()


# --- on: every stage, in a private file ---

@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(debug.ENV, "1")


def test_file_is_private(on):
    debug.record("heard", text=TOKEN)
    assert stat.S_IMODE(os.stat(debug.PATH).st_mode) == 0o600


def test_browser_finals_are_recorded_interims_are_not(on):
    client = TestClient(__import__("main").app)
    client.post("/voice/transcript", json={"transcript": "click", "is_final": False})
    client.post("/voice/transcript", json={"transcript": "click 1", "is_final": True})
    assert [(r["stage"], r["text"]) for r in _lines()] == [("heard", "click 1")]


def test_click_target_records_what_was_compared(on):
    choose("click one", observation((_button("1"), _button("OK"))))
    choose("click divided by", observation((_button("divide"),)))
    targets = {(r["said"], r["compared"], r["actionable_matches"]) for r in _lines() if r["stage"] == "click_target"}
    assert targets == {("one", "1", 1), ("divided by", "dividedby", 0)}     # compared = the spacing-free form matched


def test_a_bare_click_records_no_comparison(on):
    choose("click", observation((_button("OK"),)))
    assert [(r["said"], r["compared"]) for r in _lines() if r["stage"] == "click_target"] == [("", None)]


def test_router_records_normalized_command_and_result_codes(on, tmp_path):
    _run_router("click", tmp_path)
    stages = {r["stage"]: r for r in _lines()}
    assert stages["normalized"]["received"] == "click" and stages["normalized"]["rule"] == "click"
    assert stages["result"]["ask_reason"].endswith("UNRESOLVED_REFERENCE")


def test_result_record_holds_codes_not_free_text(on, tmp_path):
    _run_router(f"click {TOKEN}", tmp_path)
    result = [r for r in _lines() if r["stage"] == "result"][0]
    assert TOKEN not in json.dumps(result)


# --- never in the repo ---

def test_default_path_is_outside_the_repo():
    default = Path(os.path.expanduser("~/.evie/debug_transcripts.log"))
    assert str(default).endswith(".evie/debug_transcripts.log") and ROOT not in default.parents


def test_the_debug_log_is_gitignored():
    out = subprocess.run(["git", "check-ignore", "-q", "debug_transcripts.log"], cwd=ROOT)
    assert out.returncode == 0


def test_the_signed_launcher_passes_only_this_flag_and_only_as_1():
    src = (ROOT / "packaging/macos/EvieLauncher.swift").read_text(encoding="utf-8")
    # DECISIONS.md #71 (was: exactly one inherited variable): exactly these two, each passed only as "1".
    import re
    assert sorted(re.findall(r'ProcessInfo\.processInfo\.environment\["([A-Z_]+)"\] == "1"', src)) == \
        ["EVIE_DEBUG_TRANSCRIPTS", "EVIE_TRANSCRIPT_SESSION"]
    assert src.count('ProcessInfo.processInfo.environment[') == 2
    assert 'ProcessInfo.processInfo.environment["EVIE_DEBUG_TRANSCRIPTS"] == "1"' in src
    assert 'child.environment?["EVIE_DEBUG_TRANSCRIPTS"] = "1"' in src
