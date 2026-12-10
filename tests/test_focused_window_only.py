"""
DECISIONS.md #57, from the live #55 re-run in Mail (rows 1376-1378): the observer walked every Mail window, so a
downloading viewer behind the compose window filled the 150-target cap and used the 4 s settle and walk budgets.
Now: (1) one root, AXFocusedWindow, else AXMainWindow, else the first AXWindows entry; the settle check uses the
same window; (2) OBSERVE_TIMING adds windows=N caps=<codes>; (3) `1 CONFIRM_ANSWER <code>` for every answer to a
pending question. Fakes only.
"""
import re

import pytest

from services.computer_control import observer as O
from services.computer_control.gate import GatePolicy
from services.computer_control.models import SettleStatus
from services.computer_control_router import CONFIRM_TTL_S
from test_computer_control_observer import BUTTON, TEXTEDIT, Clock, FakeBackend, Node, _app, _observe, _window
from test_propose_and_confirm import PAD, Run, button

SEND_PAD = PAD + (button("Send"),)


def compose():
    fields = [Node("AXTextField", AXTitle=f"f{i}", AXValue="", settable=("AXValue",)) for i in range(3)]
    return _window(BUTTON("Send"), BUTTON("Attach"), *fields, title="Compose")


def viewer(rows=400):
    table = Node("AXTable", children=[Node("AXRow", children=[Node("AXCell", children=[BUTTON(f"m{i}")])])
                                      for i in range(rows)])
    return _window(table, title="Inbox")


# --- 1. one root ---

def test_a_compose_window_in_front_is_observed_without_the_viewer_behind_it():
    c, v = compose(), viewer()
    obs, backend = _observe(_app(focused=c, main=c, windows=[v, c]))
    assert len(obs.windows) == 1 and obs.window.is_focused
    assert obs.caps_hit == () and len(obs.targets) < 150
    assert "Send" in [t.label for t in obs.targets]
    assert not any(role in ("AXTable", "AXRow", "AXCell") for role, _ in backend.reads)


def test_the_same_app_with_the_viewer_focused_observes_the_viewer():
    c, v = compose(), viewer(rows=20)
    obs, _ = _observe(_app(focused=v, main=v, windows=[v, c]))
    assert len(obs.windows) == 1 and "Send" not in [t.label for t in obs.targets]


def test_main_is_used_only_when_nothing_is_focused():
    c, v = compose(), viewer(rows=5)
    obs, backend = _observe(_app(main=c, windows=[v, c]))
    assert [t.label for t in obs.targets if t.label == "Send"] == ["Send"] and len(obs.windows) == 1
    assert ("AXApplication", "AXWindows") not in backend.reads


def test_the_first_listed_window_is_used_only_when_there_is_no_focused_or_main_window():
    c, v = compose(), viewer(rows=5)
    obs, backend = _observe(_app(windows=[c, v]))
    assert len(obs.windows) == 1 and "Send" in [t.label for t in obs.targets]
    assert ("AXApplication", "AXWindows") in backend.reads


def test_no_window_at_all_observes_nothing():
    obs, _ = _observe(_app())
    assert obs.windows == () and obs.targets == ()


def test_an_unreadable_focused_window_falls_back_to_main():
    c = compose()
    app = _app(main=c, windows=[viewer(rows=5), c])
    app.errors = {"AXFocusedWindow": -25204}
    obs, _ = _observe(app)
    assert len(obs.windows) == 1 and "Send" in [t.label for t in obs.targets]


# --- the settle check uses the same window ---

def test_settling_never_walks_a_background_window():
    c, v = compose(), viewer()
    clock = Clock()
    backend = FakeBackend()
    obs = O.observe_app(backend, _app(focused=c, main=c, windows=[v, c]), TEXTEDIT, frontmost=TEXTEDIT,
                        screens=((0, 0, 1440, 900),), policy=GatePolicy(), settle=True, clock=clock,
                        sleep=clock.advance)
    assert obs.settle.status is SettleStatus.SETTLED
    assert not any(role in ("AXTable", "AXRow", "AXCell") for role, _ in backend.reads)


def test_a_growing_background_window_no_longer_stops_settling():
    c, v = compose(), viewer(rows=5)
    table = v.children[0] if hasattr(v, "children") else None
    clock = Clock()

    def sleep(s):
        clock.advance(s)
        if table is not None:                          # the download keeps adding rows behind the compose window
            table.children.append(Node("AXRow"))
    obs = O.observe_app(FakeBackend(), _app(focused=c, main=c, windows=[v, c]), TEXTEDIT, frontmost=TEXTEDIT,
                        screens=((0, 0, 1440, 900),), policy=GatePolicy(), settle=True, clock=clock, sleep=sleep)
    assert obs.settle.status is SettleStatus.SETTLED


# --- 2. the timing line ---

TIMING = re.compile(r"3 OBSERVE_TIMING elapsed_ms=\d+ settled=(yes|no) settle=[a-z_]+ settle_ms=\d+ targets=\d+ "
                    r"app=[A-Za-z0-9.-]+ windows=(\d+) caps=(-|[a-z]+(,[a-z]+)*)")


def test_every_timing_line_has_windows_and_caps(tmp_path, capsys):
    run = Run(tmp_path)
    run.say("click add")
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("3 OBSERVE_TIMING")]
    assert lines and all(TIMING.fullmatch(l) for l in lines), lines


def test_caps_hit_are_listed_by_code(tmp_path, capsys, monkeypatch):
    import test_computer_control_session_integration as integ
    original = integ.World.observe

    def observe(self, bundle_id):
        result = original(self, bundle_id)
        o = result.observation
        return result.model_copy(update={"observation": o.model_copy(update={"caps_hit": ("nodes", "time")})})
    monkeypatch.setattr(integ.World, "observe", observe)
    run = Run(tmp_path)
    run.say("click add")
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("3 OBSERVE_TIMING"))
    assert line.endswith(" caps=nodes,time")


# --- 3. CONFIRM_ANSWER ---

def answers(capsys):
    return [l for l in capsys.readouterr().out.splitlines() if l.startswith("1 CONFIRM_ANSWER")]


@pytest.mark.parametrize("said, code", [("Yes.", "yes"), ("Yes, send it.", "yes"), ("No.", "no"),
                                        ("No, don't send.", "no"), ("Send it.", "repeat"), ("Click add.", "repeat")])
def test_each_answer_to_a_risk_question_logs_one_code(tmp_path, capsys, said, code):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    capsys.readouterr()
    run.say(said)
    assert answers(capsys) == [f"1 CONFIRM_ANSWER {code}"]


def test_an_answer_after_the_window_logs_expired(tmp_path, capsys):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.clock.advance(CONFIRM_TTL_S + 1)
    capsys.readouterr()
    run.say("Yes.")
    assert answers(capsys) == ["1 CONFIRM_ANSWER expired"] and run.worker.acts == []


def test_another_command_after_a_proposal_logs_dropped(tmp_path, capsys):
    run = Run(tmp_path)
    run.say("click four")                              # #50 proposal
    capsys.readouterr()
    run.say("click add")
    assert answers(capsys) == ["1 CONFIRM_ANSWER dropped"]


def test_a_browser_yes_logs_refused(tmp_path, capsys):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send", source="ipc")
    capsys.readouterr()
    run.say("Yes.", source="ipc")
    assert answers(capsys) == ["1 CONFIRM_ANSWER refused"]


def test_no_pending_question_logs_no_answer(tmp_path, capsys):
    run = Run(tmp_path)
    run.say("click add")
    run.say("Yes.")
    assert answers(capsys) == []


def test_the_answer_line_never_carries_the_words(tmp_path, capsys):
    run = Run(tmp_path, targets=SEND_PAD)
    run.say("click send")
    run.say("zqxjv maybe")
    out = capsys.readouterr().out
    assert "zqxjv" not in out and "1 CONFIRM_ANSWER repeat" in out
