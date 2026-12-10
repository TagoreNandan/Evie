"""
DECISIONS.md #68, from the live check after benchmark run 3 (row 1538: after "open Notes", "click delete" in Finder
read Notes, 0 targets; a second "click" found Notes quit and wrote no row):
  - the router reads the app in front first; the remembered app (last "open ...") only when the front app is
    undetermined, and it is forgotten when a different app is in front;
  - a read that fails before any session writes one audit row (FAILED, OBSERVE_FAILED:<status>:<reason>);
  - click_element refuses when its app is not in front at act time (it did not before: checked 10 Dec).
Fakes only.
"""
import sqlite3

from services.computer_control.frontmost import FrontmostReading, cross_check
from services.computer_control.models import ClickElementArgs, Op
from services.computer_control.observer import ObserveResult
from cc_fixtures import SAFARI, TEXTEDIT
from test_propose_and_confirm import PAD, Run, button

NOTES = "com.apple.Notes"
UNRESOLVED = ObserveResult(status="UNAVAILABLE", reason="FRONTMOST_UNRESOLVED: INSUFFICIENT_SOURCES")


def record_observes(run, front=None, by_bundle=None):
    """Wrap the fake worker's observe: record kwargs; optionally replace the front or by-bundle result."""
    calls, observe = [], run.worker.observe

    def wrapped(**kw):
        calls.append({k: v for k, v in kw.items() if k in ("frontmost", "bundle_id") and v})
        if kw.get("frontmost") and front is not None:
            return front() if callable(front) else front
        if kw.get("bundle_id") and by_bundle is not None and kw["bundle_id"] != TEXTEDIT.bundle_id:
            return by_bundle
        return observe(**kw)
    run.worker.observe = wrapped
    return calls


def rows(run):
    with sqlite3.connect(run.db) as conn:
        return conn.execute("SELECT op, status, reason_code FROM computer_control_steps ORDER BY id").fetchall()


# --- 1. the front app wins over the remembered app ---

def test_after_open_notes_a_click_reads_the_app_in_front_and_forgets_notes(tmp_path):
    run = Run(tmp_path, targets=PAD + (button("Delete"),))
    run.runtime.target_bundle_id = NOTES                      # "open Notes" ended DONE earlier
    calls = record_observes(run)
    run.say("click delete")
    assert calls[0] == {"frontmost": True} and {"bundle_id": NOTES} not in calls
    assert run.runtime.target_bundle_id is None and run.worker.acts == []
    assert rows(run)[-1] == ("click_element", "BLOCKED", "CONFIRM_MEDIUM:DELETE")


# --- 2. undetermined front app: fall back to the remembered app ---

def test_an_undetermined_front_app_falls_back_to_the_remembered_app(tmp_path):
    run = Run(tmp_path)
    run.runtime.target_bundle_id = TEXTEDIT.bundle_id
    calls = record_observes(run, front=UNRESOLVED)
    run.say("click add")
    assert calls[:2] == [{"frontmost": True}, {"bundle_id": TEXTEDIT.bundle_id}]
    assert run.worker.acts == ["click_element"] and run.runtime.target_bundle_id == TEXTEDIT.bundle_id


def test_without_a_remembered_app_an_undetermined_front_fails_with_a_row(tmp_path):
    run = Run(tmp_path)
    record_observes(run, front=UNRESOLVED)
    out = run.say("click add")
    assert out["status"] == "OBSERVE_FAILED" and run.worker.acts == []
    assert rows(run) == [(None, "FAILED", "OBSERVE_FAILED:UNAVAILABLE:FRONTMOST_UNRESOLVED")]


# --- 3. the remembered app has quit: one row, then the next command reads the front app ---

def test_a_quit_remembered_app_writes_one_row_and_the_next_command_reads_the_front(tmp_path):
    run = Run(tmp_path)
    run.runtime.target_bundle_id = NOTES
    fronts = iter([UNRESOLVED, None])
    calls = record_observes(run, front=lambda: next(fronts) or run.world.observe(TEXTEDIT.bundle_id),
                            by_bundle=ObserveResult(status="UNAVAILABLE", reason="APP_NOT_RUNNING (nothing is launched)"))
    out = run.say("click add")
    assert out["status"] == "OBSERVE_FAILED" and run.runtime.target_bundle_id is None
    assert rows(run) == [(None, "FAILED", "OBSERVE_FAILED:UNAVAILABLE:APP_NOT_RUNNING")]
    run.say("click add")
    assert run.worker.acts == ["click_element"] and calls[2] == {"frontmost": True}


def test_a_front_read_that_fails_otherwise_does_not_fall_back(tmp_path):
    run = Run(tmp_path)
    run.runtime.target_bundle_id = NOTES
    calls = record_observes(run, front=ObserveResult(status="NOT_READY", reason="AX_NOT_TRUSTED"))
    out = run.say("click add")
    assert out["status"] == "OBSERVE_FAILED" and calls == [{"frontmost": True}]
    assert rows(run) == [(None, "FAILED", "OBSERVE_FAILED:NOT_READY:AX_NOT_TRUSTED")]


# --- 4. click_element refuses when its app is not in front at act time ---

def _click(frontmost):
    from test_computer_control_completion import _exec, _setup
    from test_computer_control_executor import _idx, _request
    backend, clock, cache = _setup()
    idx = _idx(cache.observation, "AXCheckBox", "align center")
    r, _ = _exec(backend, clock, cache, _request(cache, Op.CLICK_ELEMENT, idx, ClickElementArgs()), frontmost=frontmost)
    return r, backend


def test_a_click_is_refused_when_another_app_is_in_front():
    safari_front = cross_check([FrontmostReading(source="nsworkspace", app=SAFARI),
                                FrontmostReading(source="app_ax_frontmost", app=SAFARI)])
    r, backend = _click(safari_front)
    assert r.status.value == "BLOCKED" and r.reason == "TARGET_APP_NOT_FRONTMOST" and backend.mutations == []


def test_a_click_still_runs_when_its_app_is_in_front():
    textedit_front = cross_check([FrontmostReading(source="nsworkspace", app=TEXTEDIT),
                                  FrontmostReading(source="app_ax_frontmost", app=TEXTEDIT)])
    r, backend = _click(textedit_front)
    assert r.status.value == "SUCCESS" and backend.mutations == ["press"]
