"""
DECISIONS.md #65, from benchmark run 2 (aborted at task 4: every Safari look `caps=children`, 129 targets, refused with
no audit row). Diagnosis: not a #63 regression (the pre-#63 observer gives the same result on the same window). The
focused tab was Safari's Start Page, whose section lists (AXList/AXSectionList) report 69 and 23 children but return
only 20 each, which is the children cap. Here:
  - a regression guard that a 200-paragraph web area (F2's long.html) reads completely, no cap, not a collection;
  - the short-returning list stays a children cap (unchanged, pinned);
  - an OBSERVATION_DEGRADED refusal now writes one audit row (BLOCKED, OBSERVATION_DEGRADED).
Fakes only.
"""
import test_computer_control_session_integration as integ
from services.computer_control import observer as O
from test_computer_control_observer import BUTTON, FakeBackend, Node, _app, _observe, _window
from test_propose_and_confirm import Run


def long_page(paragraphs=200):
    web = Node("AXWebArea", children=[Node("AXHeading", AXTitle="EvieBench long page")] +
               [Node("AXGroup", children=[Node("AXStaticText")]) for _ in range(paragraphs)])
    toolbar = Node("AXToolbar", children=[BUTTON("Tab Overview"), BUTTON("Reload this page"), BUTTON("show sidebar")])
    return _window(toolbar, Node("AXSplitGroup", children=[Node("AXScrollArea", children=[web])]), title="F2")


# --- the 200-paragraph web area (F2) reads completely ---

def test_a_200_paragraph_web_area_has_no_cap_and_is_not_a_collection():
    w = long_page()
    obs, _ = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.caps_hit == () and obs.counts.large_collections == 0
    assert {"Tab Overview", "Reload this page", "show sidebar"} <= {t.label for t in obs.targets}


def test_a_web_area_is_never_read_through_visible_rows():
    web = Node("AXWebArea", children=[Node("AXStaticText") for _ in range(450)], AXVisibleRows=[])
    w = _window(BUTTON("OK"), web)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.caps_hit == () and obs.counts.large_collections == 0
    assert not any(attr == "AXVisibleRows" for _, attr in backend.reads)


def test_a_non_list_element_keeps_the_500_child_limit():
    group = Node("AXGroup", children=[Node("AXStaticText") for _ in range(501)])
    w = _window(BUTTON("OK"), group)
    obs, _ = _observe(_app(focused=w, main=w, windows=[w]))
    assert "children" in obs.caps_hit


# --- a list that returns fewer children than it reports (Safari's Start Page) stays a children cap ---

class ShortListBackend(FakeBackend):
    """AXChildren of an AXList returns only the first 20 elements whatever the count says (Safari's section lists)."""

    def children(self, el, limit):
        err, kids, total = super().children(el, limit)
        if el.attrs.get("AXRole") == "AXList":
            return err, kids[:20], total
        return err, kids, total


def test_a_list_that_returns_fewer_children_than_it_reports_is_still_capped():
    section = Node("AXList", subrole="AXSectionList", children=[BUTTON(f"fav {i}") for i in range(69)])
    w = _window(Node("AXScrollArea", children=[section]))
    backend = ShortListBackend()
    obs = O.observe_app(backend, _app(focused=w, main=w, windows=[w]), integ.TEXTEDIT, settle=False)
    assert "children" in obs.caps_hit and obs.counts.large_collections == 0


# --- an OBSERVATION_DEGRADED refusal writes one audit row ---

def degraded_after_first_look(monkeypatch):
    original = integ.World.observe

    def observe(self, bundle_id):
        result = original(self, bundle_id)
        o = result.observation
        return result.model_copy(update={"observation": o.model_copy(update={"caps_hit": ("children",)})})
    monkeypatch.setattr(integ.World, "observe", observe)


def test_an_incomplete_read_refusal_is_audited(tmp_path, monkeypatch):
    degraded_after_first_look(monkeypatch)
    run = Run(tmp_path)
    out = run.say("click add")
    assert out["stop_reason"] == "OBSERVATION_DEGRADED" and run.worker.acts == []
    assert run.rows() == [(None, "BLOCKED", "OBSERVATION_DEGRADED")]


def test_the_reply_for_an_incomplete_read_is_unchanged(tmp_path, monkeypatch):
    from services import computer_control_router as router
    degraded_after_first_look(monkeypatch)
    run = Run(tmp_path)
    assert router.reply_for(run.say("click add")) == "I couldn't read that window completely, so I did nothing."
