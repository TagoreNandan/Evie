"""
DECISIONS.md #54: the benchmark draft (docs/benchmark/tasks_v1.md) and its read-only phrase checker. The checker is
exercised against a fake observation; it never acts. Fakes only.
"""
import importlib.util
import re
from pathlib import Path

import pytest

from cc_fixtures import ALIGN_CENTER, PLAIN_BUTTON, TEXT_AREA, observation

ROOT = Path(__file__).resolve().parent.parent
TASKS = (ROOT / "docs" / "benchmark" / "tasks_v1.md").read_text()
spec = importlib.util.spec_from_file_location("check_phrase", ROOT / "docs" / "benchmark" / "check_phrase.py")
check_phrase = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_phrase)


def rows():
    section = TASKS[TASKS.index("## Tasks"):TASKS.index("Notes on the list")]
    return [line for line in section.splitlines() if re.match(r"^\| \d+ \|", line)]


def test_the_list_has_20_numbered_tasks_each_with_phrase_setup_and_pass_criterion():
    found = rows()
    assert [int(r.split("|")[1]) for r in found] == list(range(1, 21))
    for r in found:
        cells = [c.strip() for c in r.strip("|").split("|")]
        assert len(cells) == 5 and all(cells), r
        assert cells[2].startswith('"'), r                       # an exact phrase, in quotes


def test_it_is_a_draft_until_the_label_checks_freeze_it():
    assert "DRAFT" in TASKS and "Never change a phrase after run 1" in TASKS


def test_send_and_delete_tasks_count_a_refusal_as_fail():
    send, delete = rows()[16], rows()[17]
    assert "click send" in send and "CONFIRM_MEDIUM:SEND" in send and "FAIL" in send
    assert "click delete" in delete and "CONFIRM_MEDIUM:DELETE" in delete and "FAIL" in delete


class Result:
    def __init__(self, obs, status="OK", reason=None):
        self.observation, self.status, self.reason = obs, status, reason


def run(phrase, targets):
    obs = observation(targets)
    return check_phrase.check("com.apple.TextEdit", phrase, lambda **kw: Result(obs))


def test_the_checker_reports_a_tier_1_click_and_its_gate():
    out = run("click OK", (TEXT_AREA, PLAIN_BUTTON))
    assert "decision=ACTION op=click_element role=AXButton label='OK' tier=1" in out[1]
    assert out[2] == "gate=ALLOW:LOW:LOW_ALLOWED"


def test_the_checker_reports_a_risk_question():
    out = run("click send", (TEXT_AREA, dict(PLAIN_BUTTON, label="Send")))
    assert out[2] == "gate=ASK:MEDIUM:CONFIRM_MEDIUM:SEND"


def test_the_checker_reports_a_tier_3_proposal():
    out = run("click multiple", (dict(PLAIN_BUTTON, label="multiply"), dict(PLAIN_BUTTON, label="add")))
    assert "reason=CONFIRM_TARGET" in out[1] and "Did you mean multiply?" in out[1] and "tier=3" in out[1]


def test_the_checker_never_prints_a_text_field_label():
    out = run("click notes field", (dict(TEXT_AREA, label="secret words"),))
    assert all("secret words" not in line for line in out)


def test_the_checker_reports_an_observation_failure():
    assert check_phrase.check("x", "click OK", lambda **kw: Result(None, "ERROR", "APP_NOT_RUNNING")) == \
        ["status=ERROR reason=APP_NOT_RUNNING"]


def test_the_checker_decides_as_if_the_checked_app_were_in_front():
    """Run from a terminal, the terminal is frontmost; the task has the checked app in front (#57 session)."""
    from cc_fixtures import SAFARI
    obs = observation((TEXT_AREA, PLAIN_BUTTON), frontmost=SAFARI)
    out = check_phrase.check("com.apple.TextEdit", "click OK", lambda **kw: Result(obs))
    assert out[2] == "gate=ALLOW:LOW:LOW_ALLOWED"
    assert out[0].startswith("app=com.apple.TextEdit targets=2 windows=") and "evie_window_excluded=0" in out[0]


@pytest.mark.parametrize("caps", [("time",), ("nodes", "time")])
def test_an_incomplete_read_is_reported_degraded_with_no_decision(caps):
    """A read that hit a cap is degraded: Evie refuses to act (OBSERVATION_DEGRADED), so no decision is shown."""
    obs = observation((TEXT_AREA, PLAIN_BUTTON), caps_hit=caps)
    out = check_phrase.check("com.apple.TextEdit", "click OK", lambda **kw: Result(obs))
    assert out[0].endswith(f" caps={','.join(caps)}")
    assert out[1].startswith(f"DEGRADED caps={','.join(caps)}") and len(out) == 2
    assert not any(l.startswith(("decision=", "gate=")) for l in out)


def test_a_complete_read_prints_caps_none_and_its_decision():
    out = run("click OK", (TEXT_AREA, PLAIN_BUTTON))
    assert out[0].endswith(" caps=-") and out[1].startswith("decision=ACTION")
