"""
DECISIONS.md #75a: the app's menu bar as data (read only when asked), menu items as their own targets, the executor's
menu path (AXPress on the item; refused if it changed, is disabled, or its app is not in front), and the gate's rules
for menu titles. Caps frozen from the #75a measurement: 60 items per menu, 500 in all, 600 ms. Fakes only. Written
before the implementation.
"""
import json

import pytest

from cc_fixtures import SAFARI, TEXTEDIT, observation
from services.computer_control import observer as O
from services.computer_control.executor import ObservationCache, execute_action
from services.computer_control.frontmost import FrontmostReading, cross_check
from services.computer_control.gate import GatePolicy, context_for, evaluate
from services.computer_control.models import (ActionRequest, ActionStatus as A, ClickElementArgs, GateDecision,
                                              GateOutcome, NoArgs, Observation, Op, ResolutionMethod, ResolvedTarget,
                                              RiskLevel)
from test_computer_control_executor import Clock, FakeLive
from test_computer_control_observer import BUTTON, Clock as AdvancingClock, FakeBackend, Node, _app, _window

FRONT = cross_check([FrontmostReading(source="nsworkspace", app=TEXTEDIT),
                     FrontmostReading(source="app_ax_frontmost", app=TEXTEDIT)])
SAFARI_FRONT = cross_check([FrontmostReading(source="nsworkspace", app=SAFARI),
                            FrontmostReading(source="app_ax_frontmost", app=SAFARI)])


def item(title, enabled=True, key=None, sub=None):
    attrs = {"AXTitle": title, "AXEnabled": enabled}
    if key:
        attrs.update(AXMenuItemCmdChar=key, AXMenuItemCmdModifiers=0)
    kids = [Node("AXMenu", children=sub)] if sub else []
    return Node("AXMenuItem", children=kids, actions=["AXPress"], **attrs)


def bar_item(title, *items):
    return Node("AXMenuBarItem", children=[Node("AXMenu", children=list(items))], AXTitle=title)


TITLES = ("Delete", "Move to Trash", "Remove Style", "Clear History…", "Revert To", "Empty Caches", "Empty Trash…",
          "Delete Immediately…", "Erase Junk Mail", "New Folder", "Show Path Bar")


def menu_app(extra=()):
    window = _window(BUTTON("OK"))
    bar = Node("AXMenuBar", children=[
        bar_item("Apple", item("Log Out")),                                     # index 0: never read as targets
        bar_item("File", item("New", key="N"), item(""), item("Save…", enabled=False)),
        bar_item("Edit", *[item(t) for t in TITLES], item("Find", sub=[item("Find…", key="F")])),
        *extra])
    app = _app(focused=window, main=window)
    app.attrs["AXMenuBar"] = bar
    return app


def observe(app, backend=None, **kw):
    backend = backend or FakeBackend()
    obs, handles = O.observe_app_with_handles(backend, app, TEXTEDIT, frontmost=TEXTEDIT, screens=((0, 0, 1440, 900),),
                                              policy=GatePolicy(), settle=False, **kw)
    return obs, handles, backend


# --- the read ---

def test_off_by_default_the_menu_bar_is_not_read():
    obs, _, backend = observe(menu_app())
    assert obs.menu_targets == () and obs.menu_bar_pruned is True and obs.menu_truncated is False
    assert not any(attr == "AXMenuBar" for _, attr in backend.reads)
    assert [t.label for t in obs.targets] == ["OK"]


def test_the_read_skips_the_apple_menu_and_separators_and_keeps_paths_and_shortcuts():
    obs, handles, _ = observe(menu_app(), include_menus=True)
    paths = [t.menu_path for t in obs.menu_targets]
    assert ("Apple", "Log Out") not in paths and ("File", "") not in paths
    assert ("File", "New") in paths and ("Edit", "Find", "Find…") in paths and ("Edit", "Find") in paths
    new = next(t for t in obs.menu_targets if t.menu_path == ("File", "New"))
    assert new.role == "AXMenuItem" and new.label == "New" and new.shortcut == "⌘N" and new.enabled is True
    assert next(t for t in obs.menu_targets if t.label == "Save…").enabled is False
    assert [t.index for t in obs.menu_targets] == list(range(len(obs.menu_targets)))
    assert len(handles.menu_targets) == len(obs.menu_targets)
    assert obs.menu_bar_pruned is False and obs.menu_truncated is False
    assert [t.label for t in obs.targets] == ["OK"]                     # window targets unchanged


def test_per_menu_cap_60():
    big = bar_item("View", *[item(f"Item {i}") for i in range(70)])
    obs, _, _ = observe(menu_app(extra=(big,)), include_menus=True)
    assert sum(t.menu_path[0] == "View" for t in obs.menu_targets) == 60 and obs.menu_truncated


def test_total_cap_500():
    menus = tuple(bar_item(f"M{m}", *[item(f"I{m}.{i}") for i in range(55)]) for m in range(10))
    obs, _, _ = observe(menu_app(extra=menus), include_menus=True)
    assert len(obs.menu_targets) == 500 and obs.menu_truncated


def test_time_budget_600_ms():
    clock = AdvancingClock()
    backend = FakeBackend(clock=clock)                                 # every read advances 10 ms
    menus = tuple(bar_item(f"M{m}", *[item(f"I{m}.{i}") for i in range(40)]) for m in range(5))
    obs, _, _ = observe(menu_app(extra=menus), backend=backend, include_menus=True, clock=clock)
    assert obs.menu_truncated and 0 < len(obs.menu_targets) < 200


def test_the_observation_round_trips_with_menu_targets():
    obs, _, _ = observe(menu_app(), include_menus=True)
    again = Observation.model_validate_json(obs.model_dump_json())
    assert again.menu_targets == obs.menu_targets


# --- the gate: menu titles and clicks ---

EXPECTED = {"Delete": ("ASK", "CONFIRM_MEDIUM:DELETE"), "Move to Trash": ("ASK", "CONFIRM_MEDIUM:DELETE"),
            "Remove Style": ("ASK", "CONFIRM_MEDIUM:DELETE"), "Clear History…": ("ASK", "CONFIRM_MEDIUM:CLEAR"),
            "Revert To": ("ASK", "CONFIRM_MEDIUM:REVERT"), "Empty Caches": ("ASK", "CONFIRM_MEDIUM:CLEAR"),
            "Empty Trash…": ("BLOCK", "DESTRUCTIVE_LABEL"), "Delete Immediately…": ("BLOCK", "DESTRUCTIVE_LABEL"),
            "Erase Junk Mail": ("BLOCK", "DESTRUCTIVE_LABEL"), "New Folder": ("ALLOW", "LOW_ALLOWED"),
            "Show Path Bar": ("ALLOW", "LOW_ALLOWED")}


@pytest.mark.parametrize("title", TITLES)
def test_menu_titles_through_the_gate(title):
    obs, _, _ = observe(menu_app(), include_menus=True)
    t = next(x for x in obs.menu_targets if x.label == title)
    rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id)
    g = evaluate(context_for(Op.MENU_ITEM_SELECT, NoArgs(), rt, obs, frozenset({TEXTEDIT.bundle_id})))
    assert (g.outcome.value, g.reason) == EXPECTED[title]


@pytest.mark.parametrize("title", TITLES)
def test_the_same_titles_as_clicked_buttons(title):
    obs = observation(({"role": "AXButton", "label": title, "enabled": True, "actions": ("AXPress",)},), obs_id="g")
    rt = ResolvedTarget(target=obs.targets[0], method=ResolutionMethod.ORDINAL, obs_id="g")
    g = evaluate(context_for(Op.CLICK_ELEMENT, ClickElementArgs(), rt, obs, frozenset({obs.app.bundle_id})))
    assert (g.outcome.value, g.reason) == EXPECTED[title]


# --- the executor ---

class MenuLive(FakeLive):
    def perform_press(self, el):
        return self._mutate("menu_press", lambda: None)


def menu_request(obs, title, gate=None):
    t = next(x for x in obs.menu_targets if x.label == title)
    return ActionRequest(session_id="s", step=1, op=Op.MENU_ITEM_SELECT, args=NoArgs(), obs_id=obs.obs_id,
                         gate=gate or GateDecision(outcome=GateOutcome.ALLOW, risk=RiskLevel.LOW, reason="LOW_ALLOWED"),
                         target=ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=t.obs_id),
                         cancel_epoch=0, timeout_s=10)


def act(title, frontmost=FRONT, change=None):
    app = menu_app()
    backend = MenuLive(app)
    clock = Clock()
    obs, handles = O.observe_app_with_handles(backend, app, TEXTEDIT, settle=False, frontmost=TEXTEDIT,
                                              include_menus=True)
    obs = obs.model_copy(update={"settle": obs.settle.model_copy(update={"status": O.SettleStatus.SETTLED})})
    if change:
        element = handles.menu_targets[next(t.index for t in obs.menu_targets if t.label == title)]
        element.attrs.update(change)

    def reobserve(pid=None):
        o, h = O.observe_app_with_handles(backend, app, TEXTEDIT, settle=False, frontmost=TEXTEDIT, include_menus=True)
        return o.model_copy(update={"settle": o.settle.model_copy(update={"status": O.SettleStatus.SETTLED})}), h
    result, _ = execute_action(menu_request(obs, title), utterance="new", allowed_apps=frozenset({TEXTEDIT.bundle_id}),
                               cache=ObservationCache(obs, handles, clock()), backend=backend, frontmost=frontmost,
                               reobserve=reobserve, clock=clock, sleep=clock.sleep, now=lambda: 1_790_000_000.0)
    return result, backend


def test_a_menu_item_is_pressed_on_its_own_element():
    result, backend = act("New")
    assert backend.mutations == ["menu_press"] and result.status not in (A.BLOCKED, A.STALE)


@pytest.mark.parametrize("change, reason", [({"AXEnabled": False}, "CONTROL_DISABLED"),
                                            ({"AXTitle": "New Window"}, "MENU_ITEM_CHANGED")])
def test_a_changed_or_disabled_item_is_refused_untouched(change, reason):
    result, backend = act("New", change=change)
    assert result.reason == reason and backend.mutations == []


def test_a_menu_item_of_an_app_not_in_front_is_refused():
    result, backend = act("New", frontmost=SAFARI_FRONT)
    assert result.reason == "TARGET_APP_NOT_FRONTMOST" and backend.mutations == []


def test_a_medium_menu_item_is_not_pressed_without_a_confirmation():
    result, backend = act("Delete")
    assert result.reason == "ASK:CONFIRM_MEDIUM:DELETE" and backend.mutations == []
