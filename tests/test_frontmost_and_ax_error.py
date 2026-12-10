"""
DECISIONS.md #64, from benchmark run 1:
  (1) rows 1431 (Notes paste `TARGET_APP_NOT_FRONTMOST`), 1400 (Mail activation `READINGS_DISAGREE`) and 1430
      (`USER_TAKEOVER` after opening Notes) left no record of which frontmost readings said what. Every such result now
      carries the readings as codes and the router prints `3 FRONTMOST ...`; activation verification keeps polling
      while the target app itself still reports AXFrontmost = False (a busy app's own reading lags).
  (2) row 1424: Finder's "gallery view" button returns kAXErrorActionUnsupported (-25205) from AXPress yet switches
      the view (reproduced 3/3, 10 Dec). A click that returns -25205 is judged by the normal state verification.
Fakes only.
"""
import re
import types

import pytest

from services.computer_control import frontmost as fm
from services.computer_control.frontmost import FrontmostReading, cross_check
from services.computer_control.models import ActionStatus as A, VerificationStatus as V
from cc_fixtures import SAFARI, TEXTEDIT

NOTES = TEXTEDIT.model_copy(update={"bundle_id": "com.apple.Notes", "name": "Notes", "pid": 4242})


# --- (1) readings as codes ---

def test_readings_code_names_each_source_and_its_answer():
    check = cross_check([FrontmostReading(source="nsworkspace", app=NOTES),
                         FrontmostReading(source="ax_focused_application", error="AX_ERROR:-25204"),
                         FrontmostReading(source="app_ax_frontmost", error="NO_CANDIDATE_REPORTS_FRONTMOST")])
    code = fm.readings_code(check)
    assert code == ("INSUFFICIENT_SOURCES nsworkspace=com.apple.Notes,ax_focused_application=AX_ERROR:-25204,"
                    "app_ax_frontmost=NO_CANDIDATE_REPORTS_FRONTMOST")


def test_readings_code_for_a_disagreement_and_an_agreement():
    disagree = cross_check([FrontmostReading(source="nsworkspace", app=NOTES),
                            FrontmostReading(source="ax_focused_application", app=SAFARI)])
    assert fm.readings_code(disagree) == "DISAGREE nsworkspace=com.apple.Notes,ax_focused_application=com.apple.Safari"
    agreed = cross_check([FrontmostReading(source="nsworkspace", app=SAFARI),
                          FrontmostReading(source="app_ax_frontmost", app=SAFARI)])
    assert fm.readings_code(agreed).startswith("AGREED ")


def test_readings_code_is_codes_only():
    check = cross_check([FrontmostReading(source="nsworkspace", error="weird text with spaces & <tags>")])
    assert re.fullmatch(r"[A-Z_]+ [A-Za-z0-9._:,=-]+", fm.readings_code(check))


def test_a_blocked_action_carries_its_readings():
    from test_computer_control_completion import _exec, _setup
    from test_computer_control_executor import _idx, _request
    from services.computer_control.models import NoArgs, Op
    backend, clock, cache = _setup(sel=(0, 0))
    insufficient = cross_check([FrontmostReading(source="nsworkspace", app=TEXTEDIT),
                                FrontmostReading(source="ax_focused_application", error="AX_ERROR:-25204")])
    req = _request(cache, Op.PASTE_CLIPBOARD, _idx(cache.observation, "AXTextArea"), NoArgs())
    r, _ = _exec(backend, clock, cache, req, frontmost=insufficient)
    assert r.reason.startswith("FRONTMOST_UNRESOLVED") and backend.posted == []
    assert r.evidence["frontmost_sources"].startswith("INSUFFICIENT_SOURCES nsworkspace=com.apple.TextEdit")


@pytest.mark.parametrize("reason", ["TARGET_APP_NOT_FRONTMOST", "READINGS_DISAGREE", "FRONTMOST_UNRESOLVED: DISAGREE"])
def test_the_router_prints_the_readings_for_a_frontmost_failure(tmp_path, capsys, reason):
    from test_propose_and_confirm import Run
    run = Run(tmp_path)
    result = types.SimpleNamespace(status=A.BLOCKED, reason=reason, evidence={
        "frontmost_sources": "AGREED nsworkspace=com.apple.Terminal,app_ax_frontmost=com.apple.Terminal",
        "frontmost_after_sources": None})
    run.runtime.worker.act = lambda *a, **k: result
    assert run.runtime._act(None, "paste", ()) is result
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("3 FRONTMOST"))
    assert "at_act=AGREED|nsworkspace=com.apple.Terminal,app_ax_frontmost=com.apple.Terminal" in line
    assert line.endswith(" after=-")


def test_a_success_prints_no_frontmost_line(tmp_path, capsys):
    from test_propose_and_confirm import Run
    run = Run(tmp_path)
    run.say("click add")
    assert not any(l.startswith("3 FRONTMOST") for l in capsys.readouterr().out.splitlines())


# --- (1) activation waits while the target still says it is not frontmost ---

class LaggingSelfReport:
    """The target's own AXFrontmost answers False for the first `lag` reads, then True (a busy app catching up)."""

    def __init__(self, platform, lag):
        self.platform, self.lag, self.reads = platform, lag, 0

    def __call__(self, pid):
        self.reads += 1
        if pid == self.platform.front.pid and self.reads <= self.lag:
            return False
        return self.platform.front.pid == pid


def test_activation_waits_for_a_lagging_own_frontmost_reading():
    from test_computer_control_activation import FakePlatform, _request, _run
    p = FakePlatform()
    p.app_reports_frontmost = LaggingSelfReport(p, lag=3)
    result, _ = _run(p, _request(TEXTEDIT.bundle_id))
    assert result.status is A.SUCCESS and result.verification is V.VERIFIED
    assert result.evidence["frontmost_after_sources"].startswith("AGREED ")


def test_activation_still_reports_disagreement_when_the_lag_outlasts_the_limit():
    from test_computer_control_activation import FakePlatform, _request, _run
    p = FakePlatform()
    p.app_reports_frontmost = LaggingSelfReport(p, lag=10_000)
    result, _ = _run(p, _request(TEXTEDIT.bundle_id))
    assert result.status is not A.SUCCESS and result.reason == "READINGS_DISAGREE"


def test_an_app_without_its_own_reading_is_not_held_to_the_limit():
    from test_computer_control_activation import Clock, FakePlatform, _request, _run
    from services.computer_control.executor import ACTIVATION_VERIFY_MAX_S
    p = FakePlatform()
    p.app_reports_frontmost = lambda pid: None
    clock = Clock()
    start = clock.now()
    result, _ = _run(p, _request(TEXTEDIT.bundle_id), clock=clock)
    assert result.status is A.SUCCESS and clock.now() - start < ACTIVATION_VERIFY_MAX_S


# --- (2) AXPress reports -25205 but performs the click ---

def _click_returning(err, press_effect=True):
    from test_computer_control_completion import _click, _setup
    backend, clock, cache = _setup(press_effect=press_effect)
    press = backend.perform_press

    def perform_press(el):
        press(el)
        return err
    backend.perform_press = perform_press
    return _click(backend, clock, cache), backend


def test_a_click_that_reports_action_unsupported_but_changes_the_ui_is_success():
    (r, _), backend = _click_returning(-25205)
    assert r.status is A.SUCCESS and r.verification is V.VERIFIED and r.ax_error == -25205
    assert r.evidence["ax_error_reported"] == -25205 and backend.mutations == ["press"]


def test_a_click_that_reports_action_unsupported_and_changes_nothing_is_still_an_ax_error():
    (r, _), backend = _click_returning(-25205, press_effect=False)
    assert r.status is A.FAILED and r.reason == "AX_ERROR:-25205" and backend.mutations == ["press"]


@pytest.mark.parametrize("err", [-25204, -25200, -25202])
def test_other_ax_errors_still_fail_without_judging_the_state(err):
    (r, _), _ = _click_returning(err)
    assert r.status is A.FAILED and r.reason == f"AX_ERROR:{err}" and "ax_error_reported" not in r.evidence


def test_the_press_op_keeps_failing_on_action_unsupported():
    from test_computer_control_completion import _setup
    from test_computer_control_executor import _idx, _request, _run
    from services.computer_control.models import NoArgs, Op
    backend, clock, cache = _setup()
    backend.press_alignment_segment = lambda seg: (backend.mutations.append("press"), -25205)[1]
    center = _idx(cache.observation, "AXCheckBox", "align center")
    r, _ = _run(backend, clock, cache, _request(cache, Op.PRESS, center, NoArgs()))
    assert r.reason == "AX_ERROR:-25205"
