import pytest
from services.computer_control.models import (
    AppIdentity,
    Frame,
    ObservedTarget,
    ResolutionMethod,
    SemanticNode,
    SystemObservation,
    Observation,
    SettleInfo,
    SettleStatus,
    WindowKey,
)
from services.computer_control.resolver import (
    SemanticTargetSpec,
    TargetSpec,
    eval_spatial_relation,
    resolve,
    resolve_semantic,
)

SETTLE_DEFAULT = SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=100)
WIN0 = WindowKey(pid=100, role="AXWindow", title_hash="th0")
WIN1 = WindowKey(pid=100, role="AXWindow", title_hash="th1")


def make_target(index: int, role: str, label: str, frame: Frame, window_index: int = 0, enabled: bool = True, subrole: str = "") -> ObservedTarget:
    return ObservedTarget(
        index=index,
        obs_id="obs-rel-1",
        role=role,
        subrole=subrole if subrole else None,
        label=label,
        enabled=enabled,
        frame=frame,
        window_index=window_index,
        actions=("AXPress",) if role in ("AXButton", "AXCheckBox") else (),
    )


def make_node(node_id: str, role: str, label: str, frame: Frame, window_index: int = 0, enabled: bool = True, subrole: str = "") -> SemanticNode:
    return SemanticNode(
        node_id=node_id,
        role=role,
        subrole=subrole if subrole else None,
        label=label,
        enabled=enabled,
        frame=frame,
        window_index=window_index,
        actions=("AXPress",) if role in ("AXButton", "AXCheckBox") else (),
    )


def test_eval_spatial_relation_primitives():
    anchor = Frame(x=100, y=100, width=50, height=30)  # center (125, 115)

    above = Frame(x=100, y=50, width=50, height=30)    # center (125, 65)
    under = Frame(x=100, y=150, width=50, height=30)   # center (125, 165)
    left = Frame(x=20, y=100, width=50, height=30)     # center (45, 115)
    right = Frame(x=180, y=100, width=50, height=30)   # center (205, 115)

    assert eval_spatial_relation(above, anchor, "above") is True
    assert eval_spatial_relation(above, anchor, "under") is False

    assert eval_spatial_relation(under, anchor, "under") is True
    assert eval_spatial_relation(under, anchor, "below") is True
    assert eval_spatial_relation(under, anchor, "above") is False

    assert eval_spatial_relation(left, anchor, "left_of") is True
    assert eval_spatial_relation(left, anchor, "right_of") is False

    assert eval_spatial_relation(right, anchor, "right_of") is True
    assert eval_spatial_relation(right, anchor, "left_of") is False

    assert eval_spatial_relation(left, anchor, "next_to") is True
    assert eval_spatial_relation(right, anchor, "next_to") is True
    assert eval_spatial_relation(above, anchor, "next_to") is True
    assert eval_spatial_relation(under, anchor, "next_to") is True


def test_ordinal_visual_reading_order():
    t1 = make_target(0, "AXButton", "Submit", Frame(x=50, y=100, width=80, height=30))
    t2 = make_target(1, "AXButton", "Cancel", Frame(x=200, y=100, width=80, height=30))
    t3 = make_target(2, "AXButton", "Reset", Frame(x=50, y=200, width=80, height=30))

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(t1, t2, t3),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    # First button in visual reading order -> index 0 (Submit)
    res0 = resolve(obs, TargetSpec(obs_id="obs-rel-1", role="AXButton", index=0))
    assert res0.kind == "RESOLVED"
    assert res0.target.target.label == "Submit"

    # Second button in visual reading order -> index 1 (Cancel)
    res1 = resolve(obs, TargetSpec(obs_id="obs-rel-1", role="AXButton", index=1))
    assert res1.kind == "RESOLVED"
    assert res1.target.target.label == "Cancel"

    # Third button in visual reading order -> index 2 (Reset)
    res2 = resolve(obs, TargetSpec(obs_id="obs-rel-1", role="AXButton", index=2))
    assert res2.kind == "RESOLVED"
    assert res2.target.target.label == "Reset"


def test_button_next_to_save():
    save_btn = make_target(0, "AXButton", "Save", Frame(x=200, y=100, width=80, height=30))
    cancel_btn = make_target(1, "AXButton", "Cancel", Frame(x=290, y=100, width=80, height=30))

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(save_btn, cancel_btn),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec = TargetSpec(obs_id="obs-rel-1", role="AXButton", relation="next_to", anchor_label="Save")
    res = resolve(obs, spec)
    assert res.kind == "RESOLVED"
    assert res.target.target.label == "Cancel"


def test_checkbox_under_notifications():
    header = make_target(0, "AXStaticText", "Notifications", Frame(x=50, y=50, width=200, height=30))
    chk = make_target(1, "AXCheckBox", "Enable Alerts", Frame(x=50, y=100, width=150, height=25))

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(header, chk),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec = TargetSpec(obs_id="obs-rel-1", role="AXCheckBox", relation="under", anchor_label="Notifications")
    res = resolve(obs, spec)
    assert res.kind == "RESOLVED"
    assert res.target.target.label == "Enable Alerts"


def test_ambiguous_relational_match_returns_ask():
    save_btn = make_target(0, "AXButton", "Save", Frame(x=200, y=100, width=80, height=30))
    btn_left = make_target(1, "AXButton", "Option A", Frame(x=100, y=100, width=80, height=30))
    btn_right = make_target(2, "AXButton", "Option B", Frame(x=300, y=100, width=80, height=30))

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(save_btn, btn_left, btn_right),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec = TargetSpec(obs_id="obs-rel-1", role="AXButton", relation="next_to", anchor_label="Save")
    res = resolve(obs, spec)
    assert res.kind == "ASK"
    assert res.reason == "AMBIGUOUS_RELATIONAL_TARGET"
    assert set(res.candidates) == {1, 2}


def test_no_relational_match_returns_ask():
    save_btn = make_target(0, "AXButton", "Save", Frame(x=200, y=100, width=80, height=30))
    far_btn = make_target(1, "AXButton", "FarAway", Frame(x=900, y=900, width=80, height=30))

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(save_btn, far_btn),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec = TargetSpec(obs_id="obs-rel-1", role="AXButton", relation="next_to", anchor_label="Save")
    res = resolve(obs, spec)
    assert res.kind == "ASK"
    assert res.reason == "TARGET_NOT_FOUND"


def test_multiple_windows_remain_isolated():
    save_win0 = make_target(0, "AXButton", "Save", Frame(x=200, y=100, width=80, height=30), window_index=0)
    cancel_win1 = make_target(1, "AXButton", "Cancel", Frame(x=290, y=100, width=80, height=30), window_index=1)

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0, WIN1),
        targets=(save_win0, cancel_win1),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec = TargetSpec(obs_id="obs-rel-1", role="AXButton", relation="next_to", anchor_label="Save")
    res = resolve(obs, spec)
    assert res.kind == "ASK"
    assert res.reason == "TARGET_NOT_FOUND"


def test_disabled_candidates_remain_excluded():
    save_btn = make_target(0, "AXButton", "Save", Frame(x=200, y=100, width=80, height=30))
    disabled_btn = make_target(1, "AXButton", "DisabledBtn", Frame(x=290, y=100, width=80, height=30), enabled=False)

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(save_btn, disabled_btn),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec = TargetSpec(obs_id="obs-rel-1", role="AXButton", relation="next_to", anchor_label="Save")
    res = resolve(obs, spec)
    assert res.kind == "ASK"
    assert res.reason == "TARGET_NOT_FOUND"


def test_existing_exact_label_identifier_resolution_still_works():
    t1_with_id = ObservedTarget(
        index=0,
        obs_id="obs-rel-1",
        role="AXButton",
        label="Submit",
        identifier="btn_submit_main",
        enabled=True,
        frame=Frame(x=50, y=100, width=80, height=30),
        window_index=0,
    )

    obs = Observation(
        obs_id="obs-rel-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        windows=(WIN0,),
        targets=(t1_with_id,),
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    # Exact identifier
    res_id = resolve(obs, TargetSpec(obs_id="obs-rel-1", identifier="btn_submit_main"))
    assert res_id.kind == "RESOLVED"
    assert res_id.target.method is ResolutionMethod.IDENTIFIER

    # Exact role + label
    res_exact = resolve(obs, TargetSpec(obs_id="obs-rel-1", role="AXButton", label="Submit"))
    assert res_exact.kind == "RESOLVED"
    assert res_exact.target.method is ResolutionMethod.EXACT


def test_semantic_tree_relational_and_visual_ordinal_resolution():
    n_save = make_node("node-1", "AXButton", "Save", Frame(x=100, y=100, width=80, height=30))
    n_opt1 = make_node("node-2", "AXCheckBox", "Opt 1", Frame(x=100, y=150, width=80, height=30))
    n_opt2 = make_node("node-3", "AXCheckBox", "Opt 2", Frame(x=100, y=200, width=80, height=30))

    obs = SystemObservation(
        obs_id="sys-obs-1",
        taken_at=1.0,
        app=AppIdentity(bundle_id="com.test", pid=100),
        nodes={"node-1": n_save, "node-2": n_opt1, "node-3": n_opt2},
        settle=SETTLE_DEFAULT,
        fingerprint="fp1",
    )

    spec_second = SemanticTargetSpec(obs_id="sys-obs-1", role="AXCheckBox", relation="under", anchor_label="Save", index=1)
    res = resolve_semantic(obs, spec_second)
    assert res.kind == "RESOLVED"
    assert res.target.target.label == "Opt 2"
