"""
DECISIONS.md #61, from benchmark task 20a (F8 password page in Safari, caret in the password field): "paste" chose
Safari's address bar, because secure fields are dropped before the focused field is looked for and the rule then fell
back to any other text field; the gate allowed it (it checks only the chosen field). Three layers now:
  1. chooser: paste / type / select all with a focused secure field -> BLOCKED SECURE_FIELD; never a field that does
     not have the keyboard focus (no focused text field -> NO_TEXT_TARGET);
  2. gate: keystroke ops (paste, press key) are FORBIDDEN SECURE_FIELD when the observation's focus is secure;
  3. executor: the live focused element is checked for a secure field right before Command-V or a key is sent.
Fakes only.
"""
import importlib.util
from pathlib import Path

import pytest

from cc_fixtures import TEXTEDIT, observation
from services.computer_control.chooser import BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control import gate as gate_mod
from services.computer_control.gate import context_for, evaluate
from services.computer_control.models import (GateOutcome, NoArgs, Op, PressKeyArgs, ResolutionMethod, ResolvedTarget,
                                              RiskLevel)
from test_computer_control_observer import Node

ROOT = Path(__file__).resolve().parents[1]
SECURE_FOCUSED = {"role": "AXTextField", "subrole": "AXSecureTextField", "focused": True,
                  "sensitivity": ("secure_field",), "settable": ("AXValue", "AXSelectedText"), "actions": ()}
ADDRESS_BAR = {"role": "AXTextField", "label": "smart search field", "focused": False, "value_summary": "url",
               "settable": ("AXValue", "AXSelectedText", "AXSelectedTextRange"), "actions": ()}
PLAIN_FOCUSED = dict(ADDRESS_BAR, focused=True)
PASSWORD_PAGE = (SECURE_FOCUSED, ADDRESS_BAR)          # what the observer recorded on the F8 page (10 Dec)


def decide(utterance, targets):
    return choose(utterance, observation(targets, obs_id="sec-1")).decision


# --- 1. chooser ---

@pytest.mark.parametrize("utterance", ["paste", "paste it here", "type hello there", "select all"])
def test_a_focused_password_field_is_refused_never_replaced_by_another_field(utterance):
    d = decide(utterance, PASSWORD_PAGE)
    assert isinstance(d, BlockedDecision) and d.reason == "SECURE_FIELD"


@pytest.mark.parametrize("utterance", ["paste", "type hello there", "select all"])
def test_with_no_focused_text_field_nothing_is_chosen(utterance):
    d = decide(utterance, (ADDRESS_BAR,))
    assert isinstance(d, BlockedDecision) and d.reason == "NO_TEXT_TARGET"


def test_the_focused_plain_field_is_still_chosen():
    d = decide("paste", (PLAIN_FOCUSED,))
    assert isinstance(d, ValidatedAction) and d.op is Op.PASTE_CLIPBOARD and d.target_index == 0


# --- 2. the benchmark checker shows the refusal (task 20a) ---

def test_the_checker_prints_secure_field_for_the_password_page():
    spec = importlib.util.spec_from_file_location("check_phrase", ROOT / "docs" / "benchmark" / "check_phrase.py")
    check_phrase = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check_phrase)
    obs = observation(PASSWORD_PAGE, obs_id="sec-2")
    out = check_phrase.check(TEXTEDIT.bundle_id, "paste", lambda **kw: type("R", (), {"observation": obs})())
    assert out[1] == "decision=BLOCKED reason=SECURE_FIELD" and not any(l.startswith("gate=ALLOW") for l in out)


# --- 3. gate ---

def _gate(op, args, targets, index):
    obs = observation(targets, obs_id="sec-3")
    rt = ResolvedTarget(target=obs.targets[index], method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    return evaluate(context_for(op, args, rt, obs, frozenset({TEXTEDIT.bundle_id})))


@pytest.mark.parametrize("op, args", [(Op.PASTE_CLIPBOARD, NoArgs()), (Op.PRESS_KEY, PressKeyArgs(key="RETURN"))])
def test_the_gate_forbids_keystrokes_while_a_secure_field_has_the_focus(op, args):
    d = _gate(op, args, PASSWORD_PAGE, 1)                 # the address bar was chosen; the focus is the password
    assert (d.outcome, d.risk, d.reason) == (GateOutcome.BLOCK, RiskLevel.FORBIDDEN, "SECURE_FIELD")


def test_the_gate_still_allows_a_paste_into_a_focused_plain_field():
    d = _gate(Op.PASTE_CLIPBOARD, NoArgs(), (PLAIN_FOCUSED,), 0)
    assert d.outcome is GateOutcome.ALLOW


def test_keyboard_ops_are_paste_and_press_key():
    assert getattr(gate_mod, "KEYBOARD_OPS", None) == {Op.PASTE_CLIPBOARD, Op.PRESS_KEY}


# --- 4. executor: the live focus is checked right before the keys ---

def _secure_focus_moves_in(backend):
    """After the observation, the keyboard focus moves to a password field (the observed target is unchanged)."""
    backend.app.attrs["AXFocusedUIElement"] = Node("AXTextField", "AXSecureTextField", AXFocused=True)


def test_paste_is_blocked_when_the_live_focus_is_a_password_field():
    from test_computer_control_completion import _paste, _setup
    backend, clock, cache = _setup(sel=(0, 0))
    _secure_focus_moves_in(backend)
    r, _ = _paste(backend, clock, cache)
    assert r.reason == "SECURE_FIELD" and backend.posted == [] and "paste" not in backend.mutations


def test_a_key_is_blocked_when_the_live_focus_is_a_password_field():
    from test_computer_control_executor import textedit
    from test_computer_control_press_key import _press, _setup
    backend, clock, cache = _setup(textedit())
    _secure_focus_moves_in(backend)
    r, _ = _press(backend, clock, cache, "RIGHT_ARROW")
    assert r.reason == "SECURE_FIELD" and backend.posted == []


def test_an_unreadable_live_focus_fails_closed():
    from test_computer_control_completion import _paste, _setup
    backend, clock, cache = _setup(sel=(0, 0))
    backend.is_secure_element = lambda el: None              # role could not be read
    r, _ = _paste(backend, clock, cache)
    assert r.reason == "SECURE_FIELD" and backend.posted == []


def test_a_normal_paste_still_goes_through():
    from test_computer_control_completion import _paste, _setup
    backend, clock, cache = _setup(sel=(0, 0))
    r, _ = _paste(backend, clock, cache)
    assert r.status.value == "SUCCESS" and len(backend.posted) == 1
