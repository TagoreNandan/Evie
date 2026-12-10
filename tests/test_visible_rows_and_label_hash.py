"""
DECISIONS.md #66, from benchmark run 2 (tasks 14, 15: every Notes read hit the 4 s walk budget, `caps=time`; Notes'
list is an AXTable of 44 rows with 12 visible, 344 of the window's 426 nodes): any table, outline or list with fewer
visible rows than rows is read through AXVisibleRows (replaces #63's >200 threshold); same fallback and settle
fingerprint. Also: every audited target carries a short label hash, so rows are identifiable even when the label is
withheld. Fakes only.
"""
import re

from services.computer_control import audit
from services.computer_control.observer import collection_children
from test_computer_control_observer import BUTTON, FakeBackend, Node, _app, _observe, _window


def notes_list(rows=44, visible=12, with_visible_rows=True, rows_attr=True):
    all_rows = [Node("AXRow", children=[Node("AXCell", children=[Node("AXStaticText"), Node("AXStaticText"),
                                                                  Node("AXImage")])]) for _ in range(rows)]
    attrs = {"AXVisibleRows": all_rows[:visible]} if with_visible_rows else {}
    if rows_attr:
        attrs["AXRows"] = all_rows
    columns = [Node("AXColumn")]
    return Node("AXTable", children=all_rows + columns, **attrs), all_rows


def notes_window(table):
    toolbar = Node("AXToolbar", children=[BUTTON("New Note"), BUTTON("Delete"), BUTTON("Format")])
    return _window(toolbar, Node("AXSplitGroup", children=[Node("AXScrollArea", children=[table])]), title="Notes")


def row_reads(backend):
    return sum(1 for role, attr in backend.reads if role == "AXRow" and attr == "AXRole")


# --- the three approved tests ---

def test_a_44_row_table_with_12_visible_reads_only_those():
    table, _ = notes_list()
    w = notes_window(table)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.caps_hit == () and obs.counts.large_collections == 1 and row_reads(backend) == 12
    assert {"New Note", "Delete", "Format"} <= {t.label for t in obs.targets}


def test_a_fully_visible_table_is_read_completely():
    table, _ = notes_list(rows=5, visible=5)
    w = notes_window(table)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.counts.large_collections == 0 and row_reads(backend) == 5
    assert "AXColumn" in {role for role, _ in backend.reads}           # read as before: columns too


def test_without_axrows_a_fully_visible_table_is_not_mistaken_for_partial():
    """Fallback row count: the AXRow children (a column is a child but not a row)."""
    table, _ = notes_list(rows=5, visible=5, rows_attr=False)
    w = notes_window(table)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.counts.large_collections == 0 and "AXColumn" in {role for role, _ in backend.reads}


def test_without_visible_rows_the_read_is_unchanged():
    table, _ = notes_list(with_visible_rows=False)
    w = notes_window(table)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.counts.large_collections == 0 and row_reads(backend) == 44


# --- how "all rows" is counted ---

class CountingBackend(FakeBackend):
    def __init__(self):
        super().__init__()
        self.counted = []

    def attribute_count(self, el, attr):
        self.counted.append(attr)
        return 0, len(el.attrs.get(attr, []))


def test_the_row_count_uses_the_axrows_count_when_available():
    table, _ = notes_list(rows=44, visible=12, rows_attr=True)
    backend = CountingBackend()
    err, kids, total, visible = collection_children(backend, table, "AXTable", 500)
    assert visible == 12 and len(kids) == 12 and backend.counted == ["AXRows"]


def test_columns_do_not_make_a_fully_visible_table_look_partial():
    table, _ = notes_list(rows=5, visible=5, rows_attr=True)       # 5 rows + 1 column = 6 children, 5 visible
    err, kids, total, visible = collection_children(CountingBackend(), table, "AXTable", 500)
    assert visible is None and total == 6


# --- label hash on every audited target ---

def _target(**kw):
    from cc_fixtures import observation
    return observation((dict({"role": "AXButton", "label": "Don’t Save", "enabled": True, "actions": ("AXPress",)},
                             **kw),)).targets[0]


def test_every_target_with_a_label_gets_a_short_hash():
    s = audit.target_summary(_target(), None)
    assert s["role"] == "AXButton" and re.fullmatch(r"[0-9a-f]{10}", s["label_hash"])
    assert s["label_hash"] == audit.target_summary(_target(), None)["label_hash"]       # stable


def test_withheld_labels_still_get_a_hash_and_no_text():
    field = _target(role="AXTextField", label="Search mail", actions=())
    s = audit.target_summary(field, None)
    assert "label" not in s and re.fullmatch(r"[0-9a-f]{10}", s["label_hash"])
    secure = _target(role="AXTextField", subrole="AXSecureTextField", label="Password", actions=(),
                     sensitivity=("secure_field",), value_summary=None)
    s2 = audit.target_summary(secure, None)
    assert "label" not in s2 and s2["secure"] is True and len(s2["label_hash"]) == 10


def test_different_labels_get_different_hashes():
    assert audit.label_hash(_target()) != audit.label_hash(_target(label="Save"))
    assert audit.label_hash(_target(label=None)) is None


def test_a_click_row_records_role_risk_and_label_hash(tmp_path):
    import json, sqlite3
    from test_propose_and_confirm import Run
    run = Run(tmp_path)
    run.say("click add")
    with sqlite3.connect(run.db) as conn:
        op, risk, summary = conn.execute("SELECT op, risk_tier, target_summary FROM computer_control_steps "
                                         "WHERE op = 'click_element'").fetchone()
    s = json.loads(summary)
    assert risk == "LOW" and s["role"] and re.fullmatch(r"[0-9a-f]{10}", s["label_hash"])
