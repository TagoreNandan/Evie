"""
DECISIONS.md #40: gap G1 is closed. The keyboard-shortcut bypass is deleted; every former shortcut phrase is either
routed through the gate (with verification and an audit row) or refused with a code (also audited). Fakes only.
"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from cc_fixtures import TEXT_AREA, FakeClock, observation
from services import computer_control_router as router
from services.computer_control.chooser import BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import Op
from services.computer_control_log import SqliteStepLog
from services.computer_control_router import ComputerControlRuntime, normalize_transcript
from test_computer_control_audit import RouterWorker
from test_computer_control_session_integration import World

ROOT = Path(__file__).resolve().parent.parent


def decide(utterance):
    return choose(utterance, observation((dict(TEXT_AREA, focused=True),))).decision


# --- the bypass is gone ---

def test_the_shortcut_module_is_deleted():
    assert importlib.util.find_spec("services.shortcuts") is None


def test_no_runtime_code_posts_keyboard_events_outside_the_audited_backend():
    """Only the executor's backend (reached through gate, executor and audit) may create keyboard events.
    services/cc_live_validation holds owner-run probes started as their own launcher modes, never by the runtime."""
    posting = []
    runtime = [p for p in (ROOT / "services").rglob("*.py") if "cc_live_validation" not in p.parts]
    for path in runtime + [ROOT / "main.py"]:
        if "CGEventCreateKeyboardEvent" in path.read_text(errors="ignore"):
            posting.append(path.relative_to(ROOT).as_posix())
    assert posting == ["services/computer_control/macos_actions.py"]


def test_the_router_has_no_shortcut_result():
    src = (ROOT / "services/computer_control_router.py").read_text()
    assert "SHORTCUT_EXECUTED" not in src and "try_handle_shortcut" not in src and "match_shortcut" not in src


# --- every former shortcut phrase ---

@pytest.mark.parametrize("utterance, op, args", [
    ("undo", Op.PRESS_SHORTCUT, {"shortcut": "Command+Z"}),
    ("undo that", Op.PRESS_SHORTCUT, {"shortcut": "Command+Z"}),
    ("new tab", Op.PRESS_SHORTCUT, {"shortcut": "Command+T"}),
    ("open new tab", Op.PRESS_SHORTCUT, {"shortcut": "Command+T"}),
    ("open a new tab", Op.PRESS_SHORTCUT, {"shortcut": "Command+T"}),
    ("copy", Op.COPY_SELECTION, {}),
    ("copy that", Op.COPY_SELECTION, {}),
    ("copy selection", Op.COPY_SELECTION, {}),
    ("paste", Op.PASTE_CLIPBOARD, {}),
    ("paste that", Op.PASTE_CLIPBOARD, {}),
    ("select all", Op.SELECT_TEXT, {"location": 0, "length": 100_000}),
    ("select all text", Op.SELECT_TEXT, {"location": 0, "length": 100_000}),
])
def test_routed_phrases_become_gated_actions(utterance, op, args):
    d = decide(utterance)
    assert isinstance(d, ValidatedAction) and d.op is op and d.args.model_dump() == args


@pytest.mark.parametrize("utterance, reason", [
    ("cut", "CUT_NOT_ENABLED"), ("cut that", "CUT_NOT_ENABLED"),
    ("next tab", "TAB_SWITCH_NOT_ENABLED"), ("switch tab", "TAB_SWITCH_NOT_ENABLED"),
    ("switch to next tab", "TAB_SWITCH_NOT_ENABLED"), ("go to next tab", "TAB_SWITCH_NOT_ENABLED"),
    ("previous tab", "TAB_SWITCH_NOT_ENABLED"), ("prev tab", "TAB_SWITCH_NOT_ENABLED"),
    ("switch to previous tab", "TAB_SWITCH_NOT_ENABLED"),
    ("screenshot", "SCREENSHOT_NOT_ENABLED"), ("take screenshot", "SCREENSHOT_NOT_ENABLED"),
    ("take a screenshot", "SCREENSHOT_NOT_ENABLED"),
    ("play", "MEDIA_KEYS_NOT_BUILT"), ("pause", "MEDIA_KEYS_NOT_BUILT"), ("play video", "MEDIA_KEYS_NOT_BUILT"),
    ("pause video", "MEDIA_KEYS_NOT_BUILT"),
    ("fast forward", "APP_SPECIFIC_SHORTCUT_REMOVED"), ("skip forward", "APP_SPECIFIC_SHORTCUT_REMOVED"),
    ("rewind", "APP_SPECIFIC_SHORTCUT_REMOVED"), ("full screen", "APP_SPECIFIC_SHORTCUT_REMOVED"),
    ("fullscreen", "APP_SPECIFIC_SHORTCUT_REMOVED"),
    ("close tab", "TAB_CLOSE_NOT_ENABLED"), ("close this tab", "TAB_CLOSE_NOT_ENABLED"),
    ("go back", "BROWSER_NOT_ENABLED"),
])
def test_refused_phrases_carry_a_code(utterance, reason):
    d = decide(utterance)
    assert isinstance(d, BlockedDecision) and d.reason == reason


def test_click_new_tab_clicks_a_control_instead_of_pressing_a_key():
    assert router.classify("click new tab").rule == "click"


def test_former_shortcut_words_inside_other_commands_are_untouched():
    assert decide("open TextEdit").op is Op.ACTIVATE_APP
    assert decide("press enter").op is Op.PRESS_KEY
    assert router.classify("type undo the last change").rule == "type"


# --- end to end: through the gate, audited, nothing posted unless allowed ---

def run(utterance, tmp_path):
    db = str(tmp_path / "r.db")
    world = World()
    world.clock = FakeClock()
    worker = RouterWorker(world)
    summary = ComputerControlRuntime(worker, SqliteStepLog(db), clock=FakeClock()).run(utterance)
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT op, status, gate_decision, reason_code FROM computer_control_steps "
                            "ORDER BY id").fetchall()
    return summary, worker.acts, rows


@pytest.mark.parametrize("utterance, shortcut", [("undo", "Command+Z"), ("new tab", "Command+T")])
def test_closed_set_shortcuts_go_through_the_gate_which_refuses_medium_risk(utterance, shortcut, tmp_path):
    summary, acts, rows = run(utterance, tmp_path)
    assert acts == []                                                                 # nothing reached the worker
    assert rows and rows[0][0] == "press_shortcut" and rows[0][1] == "BLOCKED"
    assert rows[0][2].endswith(":MEDIUM:MEDIUM_BLOCKED") and rows[0][3].endswith("MEDIUM_BLOCKED")


@pytest.mark.parametrize("utterance, code", [("cut", "CUT_NOT_ENABLED"), ("play", "MEDIA_KEYS_NOT_BUILT"),
                                             ("take a screenshot", "SCREENSHOT_NOT_ENABLED")])
def test_refused_former_shortcuts_leave_an_audit_row(utterance, code, tmp_path):
    summary, acts, rows = run(utterance, tmp_path)
    assert acts == [] and rows and rows[0][1] == "BLOCKED" and rows[0][3].endswith(code)


def test_copy_reaches_the_worker_through_an_allowed_gate_and_is_audited(tmp_path):
    summary, acts, rows = run("copy", tmp_path)
    assert acts == ["copy_selection"] and rows[0][:3] == ("copy_selection", "SUCCESS", "ALLOW:LOW:LOW_ALLOWED")


# --- normalization moved from the deleted module into the router, unchanged ---

@pytest.mark.parametrize("raw, normalized", [
    ("  NEW TAB! ", "new tab"), ("Copy That???", "copy that"), ("SELECTION...", "selection"),
    ("please open new tab", "open new tab"), ("can you close tab", "close tab"),
    ("could you please select all", "select all"), ("evie take screenshot", "take screenshot"),
    ("hey evie scroll up a bit", "scroll up a bit"), ("i want to undo that", "undo that"),
    ("paste that please", "paste that"), ("can you copy that please", "copy that"),
    ("scroll   down   a   bit", "scroll down a bit"),
])
def test_transcript_normalization_is_unchanged(raw, normalized):
    assert normalize_transcript(raw) == normalized


def test_the_runtime_never_imports_the_live_validation_probes():
    for path in [ROOT / "main.py", ROOT / "services/computer_control_router.py",
                 *(ROOT / "services/computer_control").glob("*.py"), *(ROOT / "services/stt").glob("*.py")]:
        assert "cc_live_validation" not in path.read_text(), path.name
