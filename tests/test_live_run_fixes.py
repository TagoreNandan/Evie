"""
Fixes from the 2026-12-05 live run (rows 907-939) and the two AX dumps; one section per DECISIONS.md ruling.
Fakes only: no macOS, no real events.
"""
import inspect

import pytest

from cc_fixtures import CHROME, TERMINAL, TEXTEDIT, TEXT_AREA, FakeClock, observation
from services import computer_control_router as router
from services.computer_control import observer as O
from services.computer_control.chooser import AppRef, ValidatedAction, build_input, validate_decision
from services.computer_control.chooser_boundary import FastPathChooser
from services.computer_control.fast_path import fast_path
from services.computer_control.gate import context_for, evaluate
from services.computer_control.models import ClickElementArgs, Op, ResolutionMethod, ResolvedTarget
from services.computer_control.orchestrator import Orchestrator
from test_computer_control_audit import MemLog
from test_computer_control_completion import Live, SCOPE, _exec, _idx, _request
from test_computer_control_executor import Clock, textedit
from test_computer_control_observer import Node
from test_computer_control_session_integration import World, new_session

INSTALLED = [AppRef(bundle_id=b, name=n) for b, n in (
    ("com.apple.TextEdit", "TextEdit"), ("com.apple.PhotoBooth", "Photo Booth"), ("com.apple.Notes", "Notes"))]


def _decide(utterance, obs=None, installed=INSTALLED):
    intent = router.normalize_conversational_intent(utterance)[0]
    obs = obs or observation()
    fp = fast_path(build_input(intent, obs), installed, observation=obs)       # as chooser_boundary.choose calls it
    return intent, fp.rule, (fp.decision or {})


# --- 9. No phrase rewrites into other verbs ---

@pytest.mark.parametrize("utterance, kept", [
    ("press space", "press space"), ("take a picture", "take a picture"), ("close the window", "close the window"),
    ("select all", "select all"), ("press enter", "press enter"),
])
def test_normalizer_keeps_the_spoken_verb(utterance, kept):
    assert router.normalize_conversational_intent(utterance) == [kept]


def test_normalizer_still_maps_quit_aliases_but_not_close():
    assert router.normalize_conversational_intent("exit text edit") == ["quit text edit"]
    assert router.normalize_conversational_intent("close text edit") == ["close text edit"]


def test_take_a_picture_is_never_turned_into_a_guessed_click():
    intent, rule, d = _decide("take a picture")
    assert intent == "take a picture" and d.get("op") != "click_element"


# --- 15. The router's unused 40-candidate pre-filter is gone ---

def test_router_does_not_filter_or_mutate_the_pre_observation():
    src = inspect.getsource(router.ComputerControlRuntime._run_single_command)
    assert "filter_candidate_targets" not in src and "object.__setattr__" not in src


# --- 10. Key grammar: audited press_key, never the shortcut bypass ---

@pytest.mark.parametrize("utterance, key", [("press the right arrow", "RIGHT_ARROW"), ("left arrow", "LEFT_ARROW"),
                                            ("press left", "LEFT_ARROW")])
def test_validated_keys_become_press_key_on_the_focused_text_field(utterance, key):
    obs = observation()
    _, rule, d = _decide(utterance, obs)
    assert (rule, d["op"], d["args"]) == ("key", "press_key", {"key": key})
    assert obs.targets[d["target_index"]].role == "AXTextArea"
    checked = validate_decision(d, utterance=utterance, observation=obs)
    assert checked.ok and isinstance(checked.decision, ValidatedAction)


@pytest.mark.parametrize("utterance", ["backspace", "press backspace", "press up arrow", "down arrow",
                                       "press delete"])          # still refused after ruling #16
def test_unvalidated_keys_are_refused_and_audited(utterance):
    _, rule, d = _decide(utterance)
    assert (rule, d["status"], d["reason"]) == ("key", "BLOCKED", "KEY_NOT_VALIDATED")


def test_click_enter_stays_a_click_and_bare_delete_stays_destructive():
    assert _decide("click enter")[1] == "click"
    assert _decide("delete")[2]["reason"] == "DESTRUCTIVE_NOT_ENABLED"


def test_single_keys_left_the_shortcut_bypass():
    import importlib.util
    assert importlib.util.find_spec("services.shortcuts") is None                    # the bypass is gone (#40)
    assert router.classify("press enter").rule == "key"


# --- 11. Close goes to close_window; unknown apps get suggestions ---

@pytest.mark.parametrize("utterance", ["close the window", "close window", "close the document", "close this doc"])
def test_close_window_phrases_close_the_window_not_the_app(utterance):
    _, rule, d = _decide(utterance)
    assert (rule, d["op"]) == ("close_window", "close_window")


def test_close_tab_is_refused_not_turned_into_a_window_close():
    assert _decide("close the tab")[2]["reason"] == "TAB_CLOSE_NOT_ENABLED"


@pytest.mark.parametrize("utterance, suggestion", [("quit text editor", "TextEdit"), ("close notez", "Notes")])
def test_unknown_app_question_suggests_close_names(utterance, suggestion):
    _, _, d = _decide(utterance, observation(running=(CHROME,)))
    assert d["reason"] == "UNKNOWN_APP" and f"Did you mean {suggestion}?" in d["question"]


def test_open_with_one_close_installed_app_is_an_answerable_proposal():
    """DECISIONS.md #69 (was the "open photo boot" case above: an UNKNOWN_APP question with the same words): one close
    installed app is now a CONFIRM_APP proposal that a push-to-talk "yes" can accept."""
    _, _, d = _decide("open photo boot", observation(running=(CHROME,)))
    assert d["reason"] == "CONFIRM_APP" and d["question"] == "Did you mean Photo Booth?"


def test_unknown_app_without_a_close_name_asks_plainly():
    _, _, d = _decide("open zzqqxx", observation(running=(CHROME,)))
    assert d["question"] == "Which app do you mean by 'zzqqxx'?"


# --- 12. A focused sheet (the save prompt) is the actionable window ---

def _with_save_sheet():
    """TextEdit with a document window and a focused save sheet over it, as in the 2026-12-05 AX dump."""
    app = textedit()
    doc = app.attrs["AXMainWindow"]
    doc.children.append(Node("AXButton", AXTitle="Bold", AXEnabled=True, actions=["AXPress"]))
    buttons = [Node("AXButton", AXTitle=t, AXEnabled=True, actions=["AXPress"]) for t in ("Delete", "Cancel", "Save")]
    sheet = Node("AXSheet", children=buttons)
    app.attrs["AXFocusedWindow"] = sheet
    app.attrs["AXWindows"] = [sheet, doc]
    return app, doc, sheet


class SheetLive(Live):
    def __init__(self, app, doc, sheet, reads_focused_window=True, **kw):
        super().__init__(app, **kw)
        self.doc, self.sheet = doc, sheet
        if reads_focused_window:
            self.focused_window = lambda app_el: app_el.attrs.get("AXFocusedWindow")

    def perform_press(self, el):                              # any sheet button dismisses the sheet
        self.mutations.append("press")
        self.app.attrs["AXFocusedWindow"] = self.doc
        self.app.attrs["AXWindows"] = [self.doc]
        return 0


def _sheet_setup(**kw):
    app, doc, sheet = _with_save_sheet()
    backend = SheetLive(app, doc, sheet, **kw)
    clock = Clock()
    obs, handles = O.observe_app_with_handles(backend, app, TEXTEDIT, settle=False, frontmost=TEXTEDIT)
    obs = obs.model_copy(update={"settle": obs.settle.model_copy(update={"status": O.SettleStatus.SETTLED})})
    from services.computer_control.executor import ObservationCache
    return backend, clock, ObservationCache(obs, handles, clock())


def test_sheet_controls_are_the_only_click_candidates_while_the_sheet_is_focused():
    _, _, cache = _sheet_setup()
    obs = cache.observation
    assert [w.role for w in obs.windows][:1] == ["AXSheet"] and obs.windows[0].is_focused
    _, rule, d = _decide("click Cancel", obs)
    assert (rule, d["op"]) == ("click", "click_element")
    assert obs.windows[obs.targets[d["target_index"]].window_index].role == "AXSheet"
    assert _decide("click Bold", obs)[2]["reason"] == "CONTROL_NOT_FOUND"            # main window is behind the sheet


def test_gate_allows_a_focused_sheet_and_still_blocks_destructive_labels():
    _, _, cache = _sheet_setup()
    obs = cache.observation

    def gate_for(label):
        t = obs.targets[_idx(obs, "AXButton", label)]
        rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
        return evaluate(context_for(Op.CLICK_ELEMENT, ClickElementArgs(), rt, obs, SCOPE))
    assert gate_for("Cancel").reason == "LOW_ALLOWED"
    assert gate_for("Delete").reason == "CONFIRM_MEDIUM:DELETE"                  # #54: asks, no longer refused
    unfocused = obs.model_copy(update={"windows": tuple(
        w.model_copy(update={"is_focused": False}) if w.role == "AXSheet" else w for w in obs.windows)})
    t = unfocused.targets[_idx(unfocused, "AXButton", "Cancel")]
    rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=unfocused.obs_id)
    assert evaluate(context_for(Op.CLICK_ELEMENT, ClickElementArgs(), rt, unfocused, SCOPE)).reason == "NOT_MAIN_WINDOW"


def test_executor_clicks_in_the_live_focused_sheet_and_verifies_by_the_sheet_closing():
    backend, clock, cache = _sheet_setup()
    req = _request(cache, Op.CLICK_ELEMENT, _idx(cache.observation, "AXButton", "Cancel"), ClickElementArgs())
    r, _ = _exec(backend, clock, cache, req)
    assert r.status.value == "SUCCESS" and backend.mutations == ["press"]
    assert r.evidence["window_sheet_before"] is True and r.evidence["target_window_changed"] is True


def test_executor_fails_closed_without_a_live_focused_window_reader():
    backend, clock, cache = _sheet_setup(reads_focused_window=False)
    req = _request(cache, Op.CLICK_ELEMENT, _idx(cache.observation, "AXButton", "Cancel"), ClickElementArgs())
    r, _ = _exec(backend, clock, cache, req)
    assert (r.status.value, r.reason) == ("BLOCKED", "NOT_MAIN_WINDOW_LIVE") and backend.mutations == []


# --- 13. AXHelp is the last label fallback (TRD 14.3) ---

def test_help_text_labels_an_otherwise_unlabelled_control_and_never_overrides_a_title():
    icon = Node("AXButton", AXHelp="Take Photo", AXEnabled=True, actions=["AXPress"])
    titled = Node("AXButton", AXTitle="Effects", AXHelp="Show effects", AXEnabled=True, actions=["AXPress"])
    app = textedit()
    app.attrs["AXMainWindow"].children.extend([icon, titled])
    backend = Live(app)
    obs, _ = O.observe_app_with_handles(backend, app, TEXTEDIT, settle=False, frontmost=TEXTEDIT)
    labels = {t.label for t in obs.targets if t.role == "AXButton"}
    assert {"Take Photo", "Effects"} <= labels and "Show effects" not in labels


# --- 14. Audit rows name the refused app and count candidates ---

def test_a_gate_refused_quit_records_the_named_app_and_the_candidate_count():
    world, log, seen = World(), MemLog(), []
    s = new_session("quit Terminal", world, clock=FakeClock())
    world.clock = world.clock or FakeClock()

    def observe(bundle_id):
        result = world.observe(bundle_id)
        seen.append(result.observation)
        return result
    Orchestrator(s, observe, world.act, step_log=log).run_command(FastPathChooser(), TEXTEDIT.bundle_id)
    row = log.rows[0]
    assert row.gate_decision == "DECISION:BLOCKED:HIGH:RESTRICTED_APP" and row.op == "quit_app"
    assert row.target_summary["app_bundle_id"] == TERMINAL.bundle_id          # the refused app, not the observed one
    assert row.candidate_count == len(seen[-1].targets) > 0 and row.obs_id == seen[-1].obs_id


# --- 16. SPACE, RETURN, TAB, ESCAPE: focused text area only, gated, verified by their own effect, audited ---

from cc_fixtures import window                                                          # noqa: E402
from services.computer_control.models import ActionStatus as A, PressKeyArgs           # noqa: E402
from services.computer_control.orchestrator import ActionIntent, Plan, TargetSelector  # noqa: E402
from test_computer_control_press_key import _gate, _press, _setup                       # noqa: E402

NEW_KEYS = {"press space": "SPACE", "press the space bar": "SPACE", "press enter": "RETURN",
            "hit the return key": "RETURN", "new line": "RETURN", "go to the next line": "RETURN",
            "press tab": "TAB", "tab": "TAB", "press escape": "ESCAPE", "escape": "ESCAPE"}


@pytest.mark.parametrize("utterance, key", NEW_KEYS.items())
def test_new_keys_become_press_key_on_the_focused_text_area(utterance, key):
    obs = observation()
    _, rule, d = _decide(utterance, obs)
    assert (rule, d["op"], d["args"]) == ("key", "press_key", {"key": key})
    assert obs.targets[d["target_index"]].role == "AXTextArea" and obs.targets[d["target_index"]].focused
    assert validate_decision(d, utterance=utterance, observation=obs).ok


def test_a_key_needs_a_focused_text_area():
    unfocused = observation([dict(TEXT_AREA, focused=False)])
    assert _decide("press enter", unfocused)[2]["status"] != "ACTION"                  # nothing focused: no key
    assert _gate({"focused": False}, key="RETURN").reason == "TEXT_AREA_NOT_FOCUSED"
    assert _gate(key="RETURN").reason == "LOW_ALLOWED"
    assert _gate({"role": "AXButton", "label": "OK"}, key="SPACE").reason == "TARGET_CLASS_NOT_VALIDATED"


@pytest.mark.parametrize("key, char", [("SPACE", " "), ("RETURN", "\n"), ("TAB", "\t")])
def test_inserting_keys_are_verified_by_exactly_one_character_at_the_caret(key, char):
    backend, clock, cache = _setup(textedit(), caret=3)
    before = backend.app.attrs["AXFocusedUIElement"].text
    r, _ = _press(backend, clock, cache, key)
    assert (r.status, r.verification.value, r.mechanism) == (A.SUCCESS, "VERIFIED", "cg.post_to_pid_key")
    assert backend.app.attrs["AXFocusedUIElement"].text == before[:3] + char + before[3:]
    assert r.evidence["exact_text"] is True and r.evidence["range_after"] == "4,0"
    assert backend.posted == [(TEXTEDIT.pid, key)]


@pytest.mark.parametrize("kw", [{"insert": "x"}, {"deliver": False}])
def test_a_wrong_or_missing_character_is_never_success(kw):
    backend, clock, cache = _setup(textedit(), caret=3, **kw)
    r, _ = _press(backend, clock, cache, "RETURN")
    assert r.status is not A.SUCCESS and r.verification.value != "VERIFIED" and len(backend.posted) == 1


def test_escape_is_posted_once_and_never_claimed_verified():
    backend, clock, cache = _setup(textedit(), caret=3)
    r, _ = _press(backend, clock, cache, "ESCAPE")
    assert r.status is A.NOT_VERIFIABLE and r.reason == "NO_OBSERVABLE_KEY_EFFECT"
    assert backend.posted == [(TEXTEDIT.pid, "ESCAPE")]


def test_a_key_never_replaces_a_selection():
    backend, clock, cache = _setup(textedit())
    backend.app.attrs["AXFocusedUIElement"].sel = (0, 2)
    r, _ = _press(backend, clock, cache, "SPACE")
    assert (r.status, r.reason) == (A.BLOCKED, "SELECTION_NOT_EMPTY") and backend.posted == []


def test_delete_and_backspace_stay_refused_everywhere():
    from pydantic import ValidationError
    for key in ("DELETE", "BACKSPACE"):
        with pytest.raises(ValidationError):
            PressKeyArgs(key=key)
    assert _decide("press delete")[2]["reason"] == "KEY_NOT_VALIDATED"
    assert _decide("backspace")[2]["reason"] == "KEY_NOT_VALIDATED"


def test_a_return_key_action_is_audited_with_its_key():
    plan = Plan(utterance="press enter", final_observe_bundle=TEXTEDIT.bundle_id, intents=(ActionIntent(
        op=Op.PRESS_KEY, observe_bundle=TEXTEDIT.bundle_id, target=TargetSelector(role="AXTextArea"),
        args={"key": "RETURN"}),))
    world, log = World(), MemLog()
    s = new_session("press enter", world, clock=FakeClock())
    world.clock = world.clock or FakeClock()
    Orchestrator(s, world.observe, world.act, step_log=log).run(plan)
    assert log.rows[0].op == "press_key" and log.rows[0].target_summary["key"] == "RETURN"
