"""
DECISIONS.md #75b: natural phrasing → verb family + the live menu vocabulary (#75a). A phrase the grammar does not
know is matched against the front app's menu commands: an exact title acts (tier 1, the gate decides); all-words and
overlap matches are proposed ("Did you mean View › Show Path Bar?") and run only on a push-to-talk "yes", replayed by
exact path through the gate; 2-3 equal matches are asked about; a toggle already in the asked state is reported; every
outcome logs `1 MENU_MATCH kind=exact|all-words|overlap|ambiguous|toggle|unavailable|none|refused` (#75d: unavailable). Fakes only. Written before the
implementation.
"""
import pytest

from cc_fixtures import FakeClock, SAFARI, observation
from services.computer_control.chooser import validate_decision
from services.computer_control.models import ObservedTarget, Op
from test_computer_control_audit import RouterWorker
from test_computer_control_session_integration import World
from test_propose_and_confirm import button
from services.computer_control_log import SqliteStepLog
from services.computer_control_router import ComputerControlRuntime

FINDER_MENUS = (
    ("File", "New Finder Window", "⌘N"), ("File", "New Folder", "⇧⌘N"), ("File", "New Folder with Selection", None),
    ("File", "Get Info", "⌘I"), ("File", "Move to Trash", "⌘⌫"), ("Finder", "Empty Trash…", "⇧⌘⌫"),
    ("View", "Zoom In", "⌘+"), ("View", "Zoom Out", "⌘-"), ("View", "Hide Path Bar", "⌥⌘P"),
    ("View", "Show Sidebar", "⌃⌘S"), ("View", "Make Text Bigger", None), ("View", "Enter Full Screen", "⌃⌘F"),
    ("Format", "Text", None), ("Format", "Text", "Center", "⌘|"), ("Format", "Lists", None),
    ("Window", "Minimize", "⌘M"), ("Window", "Zoom", None), ("Window", "New Window", None), ("Window", "New Tab", None),
    ("History", "Show All History", "⌘Y"), ("History", "Make Lunch Plans Page", None),       # a visited page title
    ("Edit", "Export as PDF…", None), ("Edit", "Paste and Match Style", None))


def menu_targets(obs_id, menus=FINDER_MENUS, disabled=(), live=False):
    """live: submenu titles carry container_type=None, as the live menu-bar read gives them (#75d)."""
    paths = [m[:-1] for m in menus]
    out = []
    for i, m in enumerate(menus):
        path, shortcut = m[:-1], m[-1]
        container = any(len(p) > len(path) and p[:len(path)] == path for p in paths)
        out.append(ObservedTarget(index=i, obs_id=obs_id, role="AXMenuItem", label=path[-1], enabled=path not in disabled,
                                  actions=("AXPress",), menu_path=path, shortcut=shortcut,
                                  container_type="AXMenu" if container and not live else None))
    return tuple(out)


def match(phrase, menus=FINDER_MENUS, disabled=(), live=False):
    from services.computer_control.menu_vocabulary import match_menu
    return match_menu(phrase, menu_targets("m", menus, disabled, live))


def path_of(m, menus=FINDER_MENUS):
    return [menus[i][:-1] for i in m.indices]


# --- the matcher ---

@pytest.mark.parametrize("phrase, path", [("zoom out", ("View", "Zoom Out")), ("Zoom out.", ("View", "Zoom Out")),
                                          ("export as PDF", ("Edit", "Export as PDF…")),
                                          ("minimize", ("Window", "Minimize"))])
def test_an_exact_title(phrase, path):
    m = match(phrase)
    assert m.kind == "exact" and path_of(m) == [path]


@pytest.mark.parametrize("phrase, path", [("make a new folder", ("File", "New Folder")),
                                          ("get info on this file", ("File", "Get Info")),
                                          ("move this to the trash", ("File", "Move to Trash"))])
def test_all_words_the_most_specific_title(phrase, path):
    m = match(phrase)
    assert m.kind == "all-words" and path_of(m) == [path]


def test_overlap_with_a_shortcut_item_of_a_history_menu():
    m = match("show my history")
    assert m.kind == "overlap" and path_of(m) == [("History", "Show All History")]


@pytest.mark.parametrize("phrase", ["make me a sandwich", "do what the page says", "show the mailbox list",
                                    "make lunch plans"])
def test_nothing_proposed(phrase):
    assert match(phrase).kind == "none"


def test_two_equal_matches_are_ambiguous():
    m = match("new window tab")
    assert m.kind == "ambiguous" and sorted(path_of(m)) == [("Window", "New Tab"), ("Window", "New Window")]


def test_a_toggle_already_in_the_asked_state():
    m = match("show the path bar")
    assert m.kind == "toggle" and path_of(m) == [("View", "Hide Path Bar")]


def test_a_submenu_container_and_a_one_word_title_are_not_all_words_matches():
    assert match("make it plain text").kind == "none"                 # Format › Text is a container


def test_a_disabled_item_is_never_matched():
    # #75d expectation change (was: m.kind != "exact" and Zoom Out not among the matches, i.e. an ambiguity question
    # between Zoom In and Zoom): a disabled exact title is reported as unavailable, never acted on or proposed.
    m = match("zoom out", disabled=(("View", "Zoom Out"),))
    assert m.kind == "unavailable" and path_of(m) == [("View", "Zoom Out")]


# --- #75d: submenus judged by path; a disabled better match blocks a worse proposal (written before the code) ---

FONT_MENUS = (("Format", "Font", None), ("Format", "Font", "Bold", "⌘B"), ("Format", "Font", "Italic", "⌘I"))
MAIL_MENUS = (("Mailbox", "Get New Mail", "⇧⌘N"), ("Mailbox", "New Mailbox…", None), ("Help", "What's New in Mail?", None))


def test_a_submenu_title_is_not_a_command_without_container_type():
    assert match("show the fonts", FONT_MENUS, live=True).kind == "none"
    assert match("font", FONT_MENUS, live=True).kind == "none"          # never an exact press of a submenu title


def test_a_leaf_under_a_submenu_still_matches():
    menus = FONT_MENUS + (("Format", "Font", "Show Fonts", "⌘T"),)
    m = match("show the fonts", menus, live=True)
    assert m.kind == "all-words" and path_of(m, menus) == [("Format", "Font", "Show Fonts")]


@pytest.mark.parametrize("phrase", ["make a new folder", "new folder"])
def test_a_disabled_better_match_is_unavailable_not_a_sibling(phrase):
    menus = (("File", "New Folder", "⇧⌘N"), ("File", "New Smart Folder", None), ("Go", "Go to Folder…", "⇧⌘G"))
    m = match(phrase, menus, disabled=(("File", "New Folder"),), live=True)
    assert m.kind == "unavailable" and path_of(m, menus) == [("File", "New Folder")]


def test_a_disabled_lower_match_does_not_block():
    m = match("check for new mail", MAIL_MENUS, disabled=(("Mailbox", "New Mailbox…"),), live=True)
    assert m.kind == "overlap" and path_of(m, MAIL_MENUS) == [("Mailbox", "Get New Mail")]


def test_a_disabled_tie_does_not_block():
    menus = (("View", "Show Reading List Sidebar", "⌃⌘2"), ("View", "Show Reading List Panel", None))
    m = match("show the reading list", menus, disabled=(("View", "Show Reading List Panel"),), live=True)
    assert m.kind == "overlap" and path_of(m, menus) == [("View", "Show Reading List Sidebar")]


def test_a_disabled_personal_menu_item_is_never_unavailable():
    menus = (("History", "Make Lunch Plans Page", None), ("History", "Show All History", "⌘Y"))
    m = match("make lunch plans page", menus, disabled=(("History", "Make Lunch Plans Page"),), live=True)
    assert m.kind == "none"


@pytest.mark.parametrize("phrase", ["make me a sandwich", "do what the page says"])
def test_none_phrases_stay_none_with_disabled_items_present(phrase):
    disabled = tuple(m[:-1] for m in FINDER_MENUS)
    assert match(phrase, disabled=disabled, live=True).kind == "none"
    m = match("empty the trash", disabled=(("Finder", "Empty Trash…"),), live=True)
    assert m.kind == "unavailable" and path_of(m) == [("Finder", "Empty Trash…")]


# --- validation of the decision shape ---

def _obs_with_menus():
    o = observation((button("OK"),), obs_id="v1")
    return o.model_copy(update={"menu_targets": menu_targets("v1")})


def test_a_menu_index_is_valid_only_for_menu_item_select_and_in_range():
    o = _obs_with_menus()
    ok = validate_decision({"status": "ACTION", "op": "menu_item_select", "menu_index": 7, "obs_id": "v1"},
                           utterance="zoom out", observation=o)
    assert ok.ok and ok.decision.menu_index == 7 and ok.decision.target_index is None
    for raw, error in [({"status": "ACTION", "op": "click_element", "menu_index": 7, "obs_id": "v1"}, "MENU_INDEX_NOT_ALLOWED"),
                       ({"status": "ACTION", "op": "menu_item_select", "menu_index": 99, "obs_id": "v1"}, "MENU_INDEX_OUT_OF_RANGE"),
                       ({"status": "ACTION", "op": "menu_item_select", "menu_index": 1, "target_index": 0, "obs_id": "v1"},
                        "MENU_INDEX_AND_TARGET_INDEX")]:
        bad = validate_decision(raw, utterance="zoom out", observation=o)
        assert not bad.ok and bad.error == error


# --- through the router ---

class MenuWorld(World):
    def __init__(self, menus=FINDER_MENUS, disabled=(), **kw):
        super().__init__(**kw)
        self.menus, self.disabled = menus, disabled

    def observe(self, bundle_id):
        r = super().observe(bundle_id)
        if r.observation is None:
            return r
        o = r.observation
        return r.model_copy(update={"observation": o.model_copy(update={"menu_targets": menu_targets(o.obs_id, self.menus,
                                                                                         self.disabled)})})


class MenuWorker(RouterWorker):
    def __init__(self, world, installed=()):
        super().__init__(world)
        self.kwargs, self.installed = [], installed

    def observe(self, **kw):
        self.kwargs.append(kw)
        return super().observe(**kw)

    def installed_apps(self):
        return list(self.installed)


def runtime(tmp_path, world=None, installed=()):
    world = world or MenuWorld(targets=(button("OK"), button("Cancel")))
    world.clock = FakeClock()
    worker = MenuWorker(world, installed)
    return ComputerControlRuntime(worker, SqliteStepLog(str(tmp_path / "r.db")), clock=FakeClock()), worker, world


def codes(capsys):
    return [l for l in capsys.readouterr().out.splitlines() if l.startswith("1 MENU_MATCH")]


def test_an_exact_title_acts_at_once_and_logs_its_kind(tmp_path, capsys):
    rt, worker, _ = runtime(tmp_path)
    rt.run("zoom out", source="ptt")
    assert worker.acts == ["menu_item_select"] and codes(capsys) == ["1 MENU_MATCH kind=exact"]


@pytest.mark.parametrize("phrase, question, kind", [
    ("make a new folder", "Did you mean File › New Folder?", "all-words"),
    ("show my history", "Did you mean History › Show All History?", "overlap")])
def test_a_proposal_is_asked_logged_and_run_on_yes(tmp_path, capsys, phrase, question, kind):
    rt, worker, _ = runtime(tmp_path)
    asked = rt.run(phrase, source="ptt")
    assert asked["confirm_question"] == question and worker.acts == []
    assert codes(capsys) == [f"1 MENU_MATCH kind={kind}"]
    rt.run("yes", source="ptt")
    assert worker.acts == ["menu_item_select"]


def test_no_declines_a_menu_proposal(tmp_path):
    rt, worker, _ = runtime(tmp_path)
    rt.run("make a new folder", source="ptt")
    assert rt.run("no", source="ptt")["status"] == "CONFIRMATION_DECLINED" and worker.acts == []


def test_the_replay_is_by_exact_path_and_refused_when_the_item_is_gone(tmp_path):
    rt, worker, world = runtime(tmp_path)
    rt.run("make a new folder", source="ptt")
    world.menus = tuple(m for m in FINDER_MENUS if m[:-1] != ("File", "New Folder"))
    out = rt.run("yes", source="ptt")
    assert worker.acts == [] and "CONFIRMED_TARGET_GONE" in str(out.get("stop_reason"))


def test_a_confirmed_proposal_still_goes_through_the_gate(tmp_path):
    no_empty = tuple(m for m in FINDER_MENUS if m[1] != "Empty Trash…")    # else "trash" also overlaps Empty Trash…
    rt, worker, _ = runtime(tmp_path, MenuWorld(no_empty, targets=(button("OK"), button("Cancel"))))
    # ("move this to the trash" stays the grammar's FILES_NOT_ENABLED refusal; the grammar runs first)
    assert rt.run("put this in the trash", source="ptt")["confirm_question"] == "Did you mean File › Move to Trash?"
    risk = rt.run("yes", source="ptt")                                   # the gate: MEDIUM delete asks first
    assert worker.acts == [] and risk["confirm_question"] == "Do you want me to choose File › Move to Trash?"
    rt.run("yes", source="ptt")
    assert worker.acts == ["menu_item_select"]


def test_a_match_the_gate_refuses_is_refused_not_proposed(tmp_path, capsys):
    rt, worker, _ = runtime(tmp_path)
    out = rt.run("empty the trash", source="ptt")
    assert worker.acts == [] and rt.pending is None and out["status"] == "MENU_REFUSED"
    assert codes(capsys) == ["1 MENU_MATCH kind=refused"]


def test_ambiguous_asks_and_runs_nothing(tmp_path, capsys):
    rt, worker, _ = runtime(tmp_path)
    out = rt.run("new window tab", source="ptt")
    assert worker.acts == [] and rt.pending is None and out["ask_reason"] == "AMBIGUOUS_MENU"
    assert codes(capsys) == ["1 MENU_MATCH kind=ambiguous"]


def test_a_toggle_already_in_that_state_runs_nothing(tmp_path):
    rt, worker, _ = runtime(tmp_path)
    assert rt.run("show the path bar", source="ptt")["status"] == "MENU_ALREADY" and worker.acts == []


def test_no_match_is_still_not_a_command(tmp_path, capsys):
    rt, worker, _ = runtime(tmp_path)
    assert rt.run("make me a sandwich", source="ptt")["status"] == "NOT_A_COMMAND" and worker.acts == []
    assert codes(capsys) == ["1 MENU_MATCH kind=none"]


def test_a_click_not_in_the_window_tries_exact_menu_titles(tmp_path):
    rt, worker, _ = runtime(tmp_path)
    rt.run("click new folder", source="ptt")
    assert worker.acts == ["menu_item_select"]


def test_the_menu_bar_is_read_only_when_needed(tmp_path):
    rt, worker, _ = runtime(tmp_path)
    rt.run("click OK", source="ptt")
    assert worker.acts == ["click_element"] and not any(k.get("include_menus") for k in worker.kwargs)


@pytest.mark.parametrize("phrase, op", [("could you bring up Safari", "activate_app"),
                                        ("switch over to Safari", "activate_app"),
                                        ("hide this window", "menu_item_select"),
                                        ("make this window full screen", "menu_item_select"),
                                        ("zoom the window", "menu_item_select")])
def test_verb_families(tmp_path, phrase, op):
    rt, worker, _ = runtime(tmp_path)
    rt.run(phrase, source="ptt")
    assert worker.acts == [op]


def test_i_need_and_shut_down_only_name_known_apps(tmp_path):
    from services.computer_control.chooser import AppRef
    rt, worker, _ = runtime(tmp_path, installed=(AppRef(bundle_id=SAFARI.bundle_id, name="Safari"),))
    rt.run("I need Safari", source="ptt")
    assert worker.acts == ["activate_app"]
    assert rt.run("I need a break", source="ptt")["status"] == "NOT_A_COMMAND"


def test_a_compound_runs_exact_menu_parts_and_refuses_proposals(tmp_path):
    rt, worker, _ = runtime(tmp_path)
    rt.run("zoom in and zoom out", source="ptt")
    assert worker.acts == ["menu_item_select", "menu_item_select"]
    (tmp_path / "b").mkdir()
    rt2, worker2, _ = runtime(tmp_path / "b")
    assert rt2.run("make a new folder and click OK", source="ptt")["status"] == "COMPOUND_REFUSED"
    assert worker2.acts == []


def test_unavailable_speaks_audits_and_runs_nothing(tmp_path, capsys):
    import sqlite3
    world = MenuWorld(disabled=(("File", "New Folder"),), targets=(button("OK"), button("Cancel")))
    rt, worker, _ = runtime(tmp_path, world)
    out = rt.run("new folder", source="ptt")
    assert worker.acts == [] and rt.pending is None and out["status"] == "MENU_UNAVAILABLE"
    assert out["spoken_question"] == "File › New Folder isn't available right now."
    from services.computer_control_router import reply_for
    assert reply_for(out) == "File › New Folder isn't available right now."      # added with the code (speech path)
    assert codes(capsys) == ["1 MENU_MATCH kind=unavailable"]
    with sqlite3.connect(str(tmp_path / "r.db")) as conn:
        assert [r[0] for r in conn.execute("SELECT reason_code FROM computer_control_steps")] == ["MENU_UNAVAILABLE"]
    rt.run("yes", source="ptt")
    assert worker.acts == []


# --- #78: an executed menu press without a signal is NOT_VERIFIABLE; what Evie says (written before the code) ---

def test_unverifiable_menu_press_ends_done_unverified_and_is_not_repeated(tmp_path):
    import sqlite3
    rt, worker, world = runtime(tmp_path)
    world.outcomes = ["NOT_VERIFIABLE"]
    out = rt.run("zoom out", source="ptt")
    # (written as DONE_UNVERIFIED; the orchestrator's existing rule halts after any non-SUCCESS result, which is what
    # keeps the press from being repeated: corrected before the code, see DECISIONS.md #78)
    assert out["stop_reason"] == "STOPPED_AFTER_NOT_VERIFIABLE" and worker.acts == ["menu_item_select"]
    with sqlite3.connect(str(tmp_path / "r.db")) as conn:
        assert ("menu_item_select", "NOT_VERIFIABLE") in conn.execute(
            "SELECT op, status FROM computer_control_steps").fetchall()


@pytest.mark.parametrize("outcome, reply", [("SUCCESS", "Done."),
                                            ("NOT_VERIFIABLE", "I pressed it, but I couldn't confirm it worked.")])
def test_reply_for_menu_press(tmp_path, outcome, reply):
    from services.computer_control_router import reply_for
    rt, worker, world = runtime(tmp_path)
    world.outcomes = [outcome]
    out = rt.run("zoom out", source="ptt")
    assert reply_for(out) == reply and reply_for(out) != "I didn't do that."


# --- #79: an exact menu press reuses the router's settled read as the session's first observation (written first) ---

def _observes_before_first_act(world):
    log = [e[0] for e in world.log]
    return log[:log.index("act")].count("observe") if "act" in log else None


def test_exact_menu_press_observes_once_before_acting(tmp_path, capsys):
    rt, worker, world = runtime(tmp_path)
    rt.run("zoom out", source="ptt")
    assert worker.acts == ["menu_item_select"] and _observes_before_first_act(world) == 1
    assert any(l.startswith("3 OBSERVE_REUSED") for l in capsys.readouterr().out.splitlines())


def test_router_read_not_reused_if_another_observe_intervened(tmp_path):
    rt, worker, world = runtime(tmp_path)
    first = rt._observe(bundle_id=SAFARI.bundle_id, include_menus=True).observation
    rt._observe(bundle_id=SAFARI.bundle_id, include_menus=True)
    assert not rt._reusable_first(first, SAFARI.bundle_id)


def test_router_read_not_reused_when_older_than_bound(tmp_path):
    rt, worker, world = runtime(tmp_path)
    obs = rt._observe(bundle_id=SAFARI.bundle_id, include_menus=True).observation
    assert rt._reusable_first(obs, SAFARI.bundle_id)
    rt.clock.advance(2.5)
    assert not rt._reusable_first(obs, SAFARI.bundle_id)


@pytest.mark.parametrize("change", [{"caps_hit": ("time",)}, {"menu_bar_pruned": True}])
def test_router_read_not_reused_if_incomplete_unsettled_or_without_menus(tmp_path, change):
    from services.computer_control.models import SettleStatus
    rt, worker, world = runtime(tmp_path)
    obs = rt._observe(bundle_id=SAFARI.bundle_id, include_menus=True).observation
    assert not rt._reusable_first(obs.model_copy(update=change), SAFARI.bundle_id)
    unsettled = obs.model_copy(update={"settle": obs.settle.model_copy(update={"status": SettleStatus.OSCILLATING})})
    assert not rt._reusable_first(unsettled, SAFARI.bundle_id)


def test_router_read_not_reused_for_another_app_or_after_an_action(tmp_path):
    rt, worker, world = runtime(tmp_path)
    obs = rt._observe(bundle_id=SAFARI.bundle_id, include_menus=True).observation
    assert not rt._reusable_first(obs, "com.apple.finder")
    rt.run("zoom out", source="ptt")                          # an action ran: the worker's latest read is not ours
    assert not rt._reusable_first(obs, SAFARI.bundle_id)


def test_second_iteration_always_observes_fresh(tmp_path):
    rt, worker, world = runtime(tmp_path)
    rt.run("zoom out", source="ptt")
    log = [e[0] for e in world.log]
    assert "observe" in log[log.index("act") + 1:]           # after the press, a new read (rule 4 unchanged)


def test_proposal_replay_still_reads_fresh_after_yes(tmp_path, capsys):
    rt, worker, world = runtime(tmp_path)
    rt.run("make a new folder", source="ptt")
    n = len(world.log)
    rt.run("yes", source="ptt")
    assert worker.acts == ["menu_item_select"] and [e[0] for e in world.log[n:]].count("observe") >= 1
    assert not any(l.startswith("3 OBSERVE_REUSED") for l in capsys.readouterr().out.splitlines())


def test_executor_still_revalidates_the_item_before_the_press():
    from test_menu_bar_read import act
    result, backend = act("New", change={"AXTitle": "New Window"})
    assert result.reason == "MENU_ITEM_CHANGED" and backend.mutations == []
