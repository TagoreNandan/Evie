"""
Fixes from the 2026-12-06 freeze-retest run (rows 1006-1083); one section per DECISIONS.md ruling.
Fakes only: no macOS, no real events.
"""
import inspect
import sqlite3

import pytest

from cc_fixtures import TEXT_AREA, FakeClock, observation
from services import shortcuts
from services.computer_control.audit import StepAuditRecord, record_for_decision
from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.models import ActionResult, ActionStatus as A, ExecutionStatus as E, Op
from services.computer_control.models import VerificationStatus as V
from services.computer_control_log import SqliteStepLog, init_computer_control_steps_table
from services.computer_control_router import ComputerControlRuntime
from test_computer_control_audit import RouterWorker
from test_computer_control_session_integration import World


def _button(label):
    return {"role": "AXButton", "label": label, "enabled": True, "actions": ("AXPress",)}


KEYPAD = tuple(_button(label) for label in ("1", "2", "7", "OK"))


def _pick(utterance, targets=KEYPAD):
    return choose(utterance, observation(targets)).decision


# --- 24. A bare number after click/press is the digit, not the pronoun "one" ---

@pytest.mark.parametrize("utterance, index", [
    ("click one", 0), ("click 1", 0), ("press one", 0), ("click on one", 0), ("Click one.", 0),
    ("click two", 1), ("press 2", 1), ("click seven", 2),
])
def test_a_bare_number_clicks_that_digit(utterance, index):
    d = _pick(utterance)
    assert isinstance(d, ValidatedAction) and (d.op, d.target_index) == (Op.CLICK_ELEMENT, index)


@pytest.mark.parametrize("utterance", ["click that one", "click the one", "click this one", "click it", "click"])
def test_pronoun_references_still_ask(utterance):
    d = _pick(utterance)
    assert isinstance(d, AskDecision) and d.reason == "UNRESOLVED_REFERENCE"


def test_a_number_with_no_such_control_is_not_found_not_a_pronoun():
    d = _pick("click one", targets=(_button("OK"),))
    assert isinstance(d, BlockedDecision) and d.reason == "CONTROL_NOT_FOUND"


def test_no_app_specific_number_aliases():
    from services.computer_control import fast_path
    assert "calculator" not in inspect.getsource(fast_path).lower()


# --- 25. Scroll is gated, verified and audited; the shortcut bypass no longer scrolls ---

SCROLL_PHRASES = ("scroll", "scroll down", "scroll up", "scroll down a bit", "scroll up a little", "keep scrolling",
                  "keep scrolling up", "continuous scroll", "continuous scrolling")


@pytest.mark.parametrize("utterance", SCROLL_PHRASES)
def test_no_scroll_phrase_is_a_shortcut(utterance):
    assert shortcuts.match_shortcut(utterance) is None
    assert shortcuts.try_handle_shortcut(utterance) is None


def test_the_shortcut_layer_cannot_post_scroll_or_move_the_pointer():
    source = inspect.getsource(shortcuts)
    for banned in ("ScrollWheelEvent", "kCGEventMouseMoved", "CGEventCreateMouseEvent", "ScrollShortcutSpec"):
        assert banned not in source
    assert not any("scroll" in phrase for phrase in shortcuts.SHORTCUT_LOOKUP)


def test_any_utterance_mentioning_continuous_is_no_longer_a_scroll():
    assert shortcuts.try_handle_shortcut("make the beep continuous") is None


def test_scroll_down_reaches_the_worker_as_an_audited_gated_scroll(tmp_path):
    db = str(tmp_path / "r.db")
    world = World()
    world.clock = FakeClock()
    worker = RouterWorker(world)
    summary = ComputerControlRuntime(worker, SqliteStepLog(db), clock=FakeClock()).run("scroll down")
    assert worker.acts == ["scroll"]
    assert summary["actions"][0]["op"] == "scroll" and summary["actions"][0]["gate"].startswith("ALLOW:")
    with sqlite3.connect(db) as conn:
        op, gate = conn.execute("SELECT op, gate_decision FROM computer_control_steps ORDER BY id LIMIT 1").fetchone()
    assert op == "scroll" and gate.startswith("ALLOW:")


def test_scroll_without_a_scroll_area_is_refused_with_a_code():
    d = choose("scroll down", observation((TEXT_AREA,))).decision
    assert isinstance(d, BlockedDecision) and d.reason == "NO_SCROLLABLE_AREA"


# --- 26. Every BLOCKED row carries a reason code (row 1078) ---

class LaunchRefused(World):
    """The worker refuses after the gate allowed it, with a code followed by free text (as executor reasons are)."""

    def act(self, request, utterance, allowed_apps):
        self.log.append(("act", request.op.value, request.obs_id))
        return ActionResult(session_id=request.session_id, step=request.step, op=request.op, status=A.BLOCKED,
                            execution=E.NOT_EXECUTED, verification=V.NOT_APPLICABLE, requested_at=1.0,
                            reason="APP_NOT_RUNNING_OR_UNKNOWN (nothing is launched)")


def _blocked_rows(world, utterance, tmp_path):
    db = str(tmp_path / "r.db")
    world.clock = FakeClock()
    ComputerControlRuntime(RouterWorker(world), SqliteStepLog(db), clock=FakeClock()).run(utterance)
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT gate_decision, reason_code FROM computer_control_steps "
                            "WHERE status = 'BLOCKED'").fetchall()


def test_a_worker_block_after_an_allowed_gate_keeps_its_reason(tmp_path):
    """Row 1078: gate ALLOW, worker BLOCKED. The worker's reason used to be dropped; now it is the row's code."""
    rows = _blocked_rows(World(outcomes=["BLOCKED"]), "type hello", tmp_path)
    assert rows == [(rows[0][0], "WORKER_BLOCKED")] and rows[0][0].startswith("ALLOW:")


def test_a_worker_reason_is_stored_as_its_leading_code_only(tmp_path):
    rows = _blocked_rows(LaunchRefused(), "type hello", tmp_path)
    assert [code for _, code in rows] == ["APP_NOT_RUNNING_OR_UNKNOWN"]


def test_decision_rows_carry_their_reason_code():
    record = record_for_decision("s", 1, "fast_path", None, None, None, "ASKING", "CHOOSER_ASK:UNKNOWN_APP")
    assert (record.status, record.reason_code) == ("BLOCKED", "CHOOSER_ASK:UNKNOWN_APP")


@pytest.mark.parametrize("code", [None, "UNSPECIFIED"])
def test_a_blocked_record_without_a_code_is_rejected(code):
    with pytest.raises(ValueError):
        StepAuditRecord(session_id="s", step=1, decision_source="fast_path", gate_decision="ALLOW:LOW:LOW_ALLOWED",
                        status="BLOCKED", reason_code=code)


def test_free_text_after_a_code_is_never_stored():
    record = record_for_decision("s", 1, "fast_path", None, None, None, "ASKING",
                                 "FRONTMOST_UNRESOLVED: my secret document title")
    assert record.reason_code == "FRONTMOST_UNRESOLVED"


def test_existing_tables_gain_the_reason_code_column(tmp_path):
    db = str(tmp_path / "old.db")
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE computer_control_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT "
                     "NOT NULL, step INTEGER NOT NULL, op TEXT, decision_source TEXT NOT NULL, target_summary TEXT, "
                     "gate_decision TEXT NOT NULL, status TEXT NOT NULL, execution TEXT, verification TEXT, "
                     "mechanism TEXT, ax_error INTEGER, latency_ms REAL, state_layers TEXT, tokens_in INTEGER, "
                     "tokens_out INTEGER, cost_usd REAL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    init_computer_control_steps_table(db)
    with sqlite3.connect(db) as conn:
        assert "reason_code" in {row[1] for row in conn.execute("PRAGMA table_info(computer_control_steps)")}
