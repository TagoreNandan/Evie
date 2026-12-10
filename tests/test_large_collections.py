"""
DECISIONS.md #63, from benchmark run 1 task 16 and the owner's measurement (Mail Inbox: AXSplitGroup 3,601 nodes,
8,671 ms, a 1,973-row AXTable hitting the 500-child cap): a table, outline or list with more than 200 children is read
through AXVisibleRows (plus its AXHeader) in both the full read and the settle fingerprint (role + visible count),
and counted in `counts.large_collections`. Without AXVisibleRows, today's behaviour (the children cap). Fakes only.
"""
from services.computer_control import observer as O
from services.computer_control.gate import GatePolicy
from services.computer_control.models import SettleStatus
from test_computer_control_observer import BUTTON, TEXTEDIT, Clock, FakeBackend, Node, _app, _observe, _window


def message_list(rows=1225, visible=20, with_visible_rows=True, header=None):
    all_rows = [Node("AXRow", children=[Node("AXCell", children=[Node("AXStaticText")])]) for _ in range(rows)]
    attrs = {"AXVisibleRows": all_rows[:visible], "AXRows": all_rows} if with_visible_rows else {}
    if header is not None:
        attrs["AXHeader"] = header
    table = Node("AXTable", children=all_rows + ([header] if header is not None else []), **attrs)
    return table, all_rows


def mail_window(table):
    toolbar = Node("AXToolbar", children=[BUTTON("New Message"), BUTTON("Reply"), BUTTON("Archive")])
    split = Node("AXSplitGroup", children=[Node("AXScrollArea", children=[table])])
    return _window(toolbar, split, title="Inbox")


def observe_settled(app_el, sleep=None):
    clock = Clock()
    return O.observe_app(FakeBackend(), app_el, TEXTEDIT, frontmost=TEXTEDIT, screens=((0, 0, 1440, 900),),
                         policy=GatePolicy(), settle=True, clock=clock, sleep=sleep or clock.advance)


# --- 1. a 1,225-row table with 20 visible rows: complete, settled, toolbar present ---

def test_a_huge_message_list_reads_completely_and_settles():
    table, _ = message_list()
    w = mail_window(table)
    obs = observe_settled(_app(focused=w, main=w, windows=[w]))
    assert obs.caps_hit == () and obs.settle.status is SettleStatus.SETTLED
    assert "New Message" in [t.label for t in obs.targets]
    assert obs.counts.large_collections == 1


def test_only_the_visible_rows_are_walked():
    table, rows = message_list(visible=20)
    w = mail_window(table)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.caps_hit == ()
    assert sum(1 for role, attr in backend.reads if role == "AXRow" and attr == "AXRole") <= 20
    assert obs.counts.total_nodes < 200


# --- 2. rows added between settle polls (a download) do not stop it settling ---

def test_a_growing_list_still_settles():
    table, _ = message_list()
    clock = Clock()

    def sleep(s):
        clock.advance(s)
        table.children.insert(0, Node("AXRow"))          # new mail arrives at the top while Evie waits
    w = mail_window(table)
    obs = O.observe_app(FakeBackend(), _app(focused=w, main=w, windows=[w]), TEXTEDIT, frontmost=TEXTEDIT,
                        screens=((0, 0, 1440, 900),), policy=GatePolicy(), settle=True, clock=clock, sleep=sleep)
    assert obs.settle.status is SettleStatus.SETTLED and obs.caps_hit == ()


def test_the_fingerprint_uses_the_visible_count_not_the_total():
    table, _ = message_list()
    w = mail_window(table)
    backend = FakeBackend()
    windows = O.discover_windows(backend, _app(focused=w, main=w, windows=[w]), TEXTEDIT.pid, O.DEFAULT_LIMITS,
                                 __import__("collections").Counter(), GatePolicy())
    before = O.skeleton(backend, windows, O.DEFAULT_LIMITS, Clock())
    table.children.extend(Node("AXRow") for _ in range(300))
    assert O.skeleton(backend, windows, O.DEFAULT_LIMITS, Clock()) == before


# --- 3. without AXVisibleRows: today's behaviour ---

def test_a_huge_list_without_visible_rows_still_hits_the_children_cap():
    table, _ = message_list(with_visible_rows=False)
    w = mail_window(table)
    obs, _ = _observe(_app(focused=w, main=w, windows=[w]))
    assert "children" in obs.caps_hit and obs.counts.large_collections == 0


# --- guards: the threshold and the header ---

def test_a_list_of_200_children_with_10_visible_reads_the_visible_rows():
    """#66 (was test_a_list_of_200_or_fewer_children_is_read_in_full under #63's >200 threshold): any collection with
    off-screen rows is read through its visible rows."""
    table, rows = message_list(rows=200, visible=10)
    w = mail_window(table)
    obs, backend = _observe(_app(focused=w, main=w, windows=[w]))
    assert obs.counts.large_collections == 1
    assert sum(1 for role, attr in backend.reads if role == "AXRow" and attr == "AXRole") == 10


def test_the_header_of_a_huge_table_is_kept():
    header = Node("AXGroup", children=[BUTTON("Date Received"), BUTTON("From")])
    table, _ = message_list(header=header)
    w = mail_window(table)
    obs, _ = _observe(_app(focused=w, main=w, windows=[w]))
    labels = [t.label for t in obs.targets]
    assert "Date Received" in labels and "From" in labels and obs.caps_hit == ()


def test_only_tables_outlines_and_lists_are_collections():
    group = Node("AXGroup", children=[Node("AXStaticText") for _ in range(600)], AXVisibleRows=[])
    w = _window(BUTTON("OK"), group)
    obs, _ = _observe(_app(focused=w, main=w, windows=[w]))
    assert "children" in obs.caps_hit and obs.counts.large_collections == 0
