"""
DECISIONS.md #78: a menu press is verified by the item's own menu state (title, checkmark, enabled; read on the same
element) and by the window tree (the window set; the focused window's fingerprint), re-read on a short bounded
schedule that stops at the first signal. No signal is NOT_VERIFIABLE (MENU_NO_SIGNAL), never FAILED, and the item is
pressed exactly once. An AX error on the press is still FAILED. Fakes only. Written before the implementation.
"""
import pytest

from cc_fixtures import TEXTEDIT
from services.computer_control import observer as O
from services.computer_control.executor import ObservationCache, execute_action
from services.computer_control.models import ActionStatus as A, ExecutionStatus as E
from test_computer_control_executor import Clock
from test_computer_control_observer import BUTTON, Node, _app, _window
from test_menu_bar_read import FRONT, MenuLive, bar_item, item, menu_request


class EffectLive(MenuLive):
    """The press applies `effect` (or, with `late`, the `late`-th re-observation does); re-observations counted."""

    def __init__(self, app, fail=None):
        super().__init__(app, fail=fail)
        self.effect, self.late, self.reobserves = None, 0, 0

    def perform_press(self, el):
        return self._mutate("menu_press", lambda: self.effect() if self.effect and not self.late else None)


def _settled(pair):
    o, h = pair
    return o.model_copy(update={"settle": o.settle.model_copy(update={"status": O.SettleStatus.SETTLED})}), h


def press(title, effect=None, late=0, fail=None, buttons=1, after=None):
    """after: rewrites each re-observation (#80: a truncated read)."""
    window = _window(*[BUTTON("OK" if i == 0 else f"File {i}") for i in range(buttons)])
    bar = Node("AXMenuBar", children=[bar_item("Apple", item("Log Out")),
                                      bar_item("View", item("Show Path Bar"), item("Wrap to Page"), item("Bold"),
                                               item("Get New Mail"))])
    app = _app(focused=window, main=window)
    app.attrs["AXMenuBar"] = bar
    backend = EffectLive(app, fail=fail)
    clock = Clock()

    def read():
        return _settled(O.observe_app_with_handles(backend, app, TEXTEDIT, settle=False, frontmost=TEXTEDIT,
                                                   include_menus=True))
    obs, handles = read()
    element = handles.menu_targets[next(t.index for t in obs.menu_targets if t.label == title)]
    if effect:
        backend.effect, backend.late = (lambda: effect(app, window, element)), late

    def reobserve(pid=None):
        backend.reobserves += 1
        if effect and late and backend.reobserves == late:
            effect(app, window, element)
        o, h = read()
        return (after(o), h) if after else (o, h)
    result, _ = execute_action(menu_request(obs, title), utterance="x", allowed_apps=frozenset({TEXTEDIT.bundle_id}),
                               cache=ObservationCache(obs, handles, clock()), backend=backend, frontmost=FRONT,
                               reobserve=reobserve, clock=clock, sleep=clock.sleep, now=lambda: 1_790_000_000.0)
    return result, backend


def verified(result, reason):
    return result.status is A.SUCCESS and result.evidence.get("verifier") == reason


def test_menu_press_title_flip_verifies():
    result, _ = press("Show Path Bar", lambda app, w, el: el.attrs.update(AXTitle="Hide Path Bar"))
    assert verified(result, "MENU_TITLE_CHANGED")


def test_menu_press_checkmark_change_verifies():
    result, _ = press("Bold", lambda app, w, el: el.attrs.update(AXMenuItemMarkChar="✓"))
    assert verified(result, "MENU_MARK_CHANGED")


def test_menu_press_enabled_change_verifies():
    result, _ = press("Wrap to Page", lambda app, w, el: el.attrs.update(AXEnabled=False))
    assert verified(result, "MENU_ENABLED_CHANGED")


def test_menu_press_window_fingerprint_change_verifies():
    result, _ = press("Bold", lambda app, w, el: w.children.append(BUTTON("Path")))
    assert verified(result, "WINDOW_CHANGED")


def test_menu_press_window_set_change_verifies():
    def new_window(app, w, el):
        other = _window(BUTTON("Done"), title="Applications", doc=None)
        app.attrs.update(AXFocusedWindow=other, AXMainWindow=other)
    result, _ = press("Bold", new_window)
    assert verified(result, "WINDOW_SET_CHANGED")


def test_menu_press_without_signal_is_not_verifiable_not_failed():
    result, backend = press("Get New Mail")
    assert result.status is A.NOT_VERIFIABLE and result.reason == "MENU_NO_SIGNAL"
    assert result.execution is E.EXECUTED and backend.mutations == ["menu_press"]
    assert backend.reobserves == 3                                       # the whole bounded schedule, then stop


def test_menu_press_late_signal_is_found_and_reads_stop():
    result, backend = press("Bold", lambda app, w, el: w.children.append(BUTTON("Late")), late=2)
    assert verified(result, "WINDOW_CHANGED") and backend.reobserves == 2 and backend.mutations == ["menu_press"]


def test_menu_item_unreadable_after_press_is_not_verified_by_that_alone():
    result, _ = press("Wrap to Page", lambda app, w, el: setattr(el, "gone", True))
    assert result.status is A.NOT_VERIFIABLE and result.reason == "MENU_NO_SIGNAL"


def test_menu_press_ax_error_still_fails():
    result, backend = press("Bold", fail={"menu_press": -25200})
    assert result.status is A.FAILED and result.execution is E.ERROR and backend.mutations == ["menu_press"]


# --- #80: a truncated after-read is not a window signal; menu-state signals still count (written before the code) ---

def truncated(keep, caps=("time",)):
    """The live Finder shape (#78 check): 150 targets before, 100-119 after with the time cap hit."""
    return lambda o: o.model_copy(update={"targets": o.targets[:keep], "caps_hit": caps})


@pytest.mark.parametrize("keep", [100, 119])
def test_live_finder_truncated_read_is_not_a_window_signal(keep):
    result, backend = press("Get New Mail", buttons=150, after=truncated(keep))
    assert result.status is A.NOT_VERIFIABLE and result.reason == "MENU_NO_SIGNAL_TRUNCATED"
    assert backend.mutations == ["menu_press"]


def test_a_time_cap_alone_makes_the_read_truncated():
    result, _ = press("Bold", lambda app, w, el: w.children.append(BUTTON("Path")), buttons=20,
                      after=lambda o: o.model_copy(update={"caps_hit": ("time",)}))
    assert result.status is A.NOT_VERIFIABLE and result.reason == "MENU_NO_SIGNAL_TRUNCATED"


def test_far_fewer_targets_without_a_cap_is_truncated():
    result, _ = press("Get New Mail", buttons=150, after=truncated(110, caps=()))
    assert result.status is A.NOT_VERIFIABLE and result.reason == "MENU_NO_SIGNAL_TRUNCATED"


def test_a_menu_state_signal_still_verifies_on_a_truncated_read():
    result, _ = press("Show Path Bar", lambda app, w, el: el.attrs.update(AXTitle="Hide Path Bar"), buttons=150,
                      after=truncated(110))
    assert verified(result, "MENU_TITLE_CHANGED")


def test_a_complete_read_with_a_few_targets_fewer_still_verifies_a_window_change():
    result, _ = press("Bold", lambda app, w, el: w.children.pop(), buttons=150)     # 150 -> 149, no cap
    assert verified(result, "WINDOW_CHANGED")
