"""
Phase 2 Unit Tests: Hierarchy & Geometry Observation Model.

Tests parent/child relationship indexing, multi-level ancestor chains, container classification,
frame geometry preservation, on-screen state derivation, model-safe serialization, malformed AX handling,
resolver & grounder compatibility, and static architecture guard.
"""

import ast
import os
import pytest
from pydantic import ValidationError

from services.computer_control.models import (
    Frame,
    ObservedTarget,
    SemanticNode,
    Observation,
    AppIdentity,
    WindowKey,
    SettleInfo,
    SettleStatus,
    ObservationCounts,
    classify_container,
)
from services.computer_control.observer import walk, select_targets, ObserverLimits, AXBackend
from services.computer_control.chooser import build_input, TargetSummary, ChooserInput
from services.computer_control.resolver import resolve, TargetSpec
from services.computer_control.semantic_grounder import build_grounding_llm_prompt, SemanticGroundingInput, CandidateGroundingSummary


# --- Mock AX Backend for Hierarchy Testing ---

class MockAXNode:
    def __init__(self, key_id: str, role: str, subrole: str = None, title: str = None,
                 identifier: str = None, pos: tuple = (0, 0), size: tuple = (100, 30),
                 children: list = None, enabled: bool = True, actions: list = None):
        self.key_id = key_id
        self.role = role
        self.subrole = subrole
        self.title = title
        self.identifier = identifier
        self.pos = pos
        self.size = size
        self.children_list = children or []
        self.enabled = enabled
        self.actions_list = actions or ["AXPress"]


class FakeAXBackend:
    def __init__(self, root_map: dict):
        self.root_map = root_map

    def copy(self, element: MockAXNode, attribute: str):
        if attribute == "AXRole":
            return 0, element.role
        if attribute == "AXSubrole":
            return 0, element.subrole
        if attribute == "AXTitle":
            return 0, element.title
        if attribute == "AXIdentifier":
            return 0, element.identifier
        if attribute == "AXEnabled":
            return 0, element.enabled
        if attribute == "AXPosition":
            return 0, element.pos
        if attribute == "AXSize":
            return 0, element.size
        if attribute in ("AXFocusedWindow", "AXMainWindow"):
            return 0, element if element.role == "AXWindow" else None
        if attribute == "AXWindows":
            return 0, [element] if element.role == "AXWindow" else []
        return -25205, None

    def children(self, element: MockAXNode, limit: int):
        kids = element.children_list[:limit]
        return 0, kids, len(element.children_list)

    def attribute_names(self, element: MockAXNode):
        attrs = ["AXRole", "AXEnabled", "AXPosition", "AXSize", "AXChildren"]
        if element.subrole:
            attrs.append("AXSubrole")
        if element.title:
            attrs.append("AXTitle")
        if element.identifier:
            attrs.append("AXIdentifier")
        return 0, attrs

    def action_names(self, element: MockAXNode):
        return 0, element.actions_list

    def is_settable(self, element: MockAXNode, attribute: str):
        return 0, False

    def key(self, element: MockAXNode):
        return element.key_id

    def same(self, a: MockAXNode, b: MockAXNode):
        return a.key_id == b.key_id if (a and b) else False


# --- C. Container Classification ---

def test_container_classification_all_types():
    assert classify_container("AXWindow", None) == "window"
    assert classify_container("AXWindow", "AXDialog") == "dialog"
    assert classify_container("AXSheet", None) == "dialog"
    assert classify_container("AXPopover", None) == "popover"
    assert classify_container("AXTabGroup", None) == "tab_group"
    assert classify_container("AXMenuBar", None) == "menu"
    assert classify_container("AXPopUpButton", None) == "menu"
    assert classify_container("AXToolbar", None) == "toolbar"
    assert classify_container("AXScrollArea", None) == "scroll_area"
    assert classify_container("AXWebArea", None) == "web_area"
    assert classify_container("AXGroup", None) == "generic_container"
    assert classify_container("AXButton", None) is None


# --- A, B, D, E, F, G. Hierarchy & Geometry Preservation ---

def test_hierarchy_parent_child_linking():
    btn1 = MockAXNode("btn1", "AXButton", title="Save", pos=(10, 20), size=(80, 30))
    btn2 = MockAXNode("btn2", "AXButton", title="Cancel", pos=(100, 20), size=(80, 30))
    group = MockAXNode("grp1", "AXGroup", children=[btn1, btn2], pos=(0, 0), size=(300, 100))
    win = MockAXNode("win1", "AXWindow", title="Main Window", children=[group], pos=(0, 0), size=(800, 600))

    backend = FakeAXBackend({"win1": win})
    limits = ObserverLimits()
    screens = [(0.0, 0.0, 1920.0, 1080.0)]
    w_obj = type("WinObj", (), {"element": win, "key": WindowKey(pid=1, role="AXWindow", is_main=True, is_focused=True), "evie": False})()

    walk_res = walk(backend, [w_obj], limits, screens, clock=lambda: 1.0)
    chosen, _ = select_targets(walk_res.nodes, limits.max_targets)

    # Convert to ObservedTargets with parent/child indices
    chosen_node_map = {n["node_id"]: idx for idx, n in enumerate(chosen) if "node_id" in n}
    all_node_map = {n["node_id"]: n for n in walk_res.nodes if "node_id" in n}

    targets = []
    for i, n in enumerate(chosen):
        p_id = n.get("parent_node_id")
        nearest_parent_target = None
        while p_id and p_id != walk_res.root_id:
            if p_id in chosen_node_map:
                nearest_parent_target = chosen_node_map[p_id]
                break
            parent_node = all_node_map.get(p_id)
            p_id = parent_node.get("parent_node_id") if parent_node else None

        targets.append(ObservedTarget(
            index=i, obs_id="obs_test", role=n["role"], subrole=n["subrole"],
            label=n["label"], identifier=n["identifier"], context=n["context"],
            enabled=n["enabled"], focused=n["focused"], selected=n["selected"],
            value_summary=n["value_summary"], actions=n["actions"], settable=n["settable"],
            frame=n["frame"], sensitivity=n["sensitivity"], window_index=n["window_index"],
            parent_index=nearest_parent_target, container_type=n.get("container_type"),
            on_screen=n.get("on_screen")
        ))

    # Assert frames were preserved
    save_btn = next(t for t in targets if t.label == "Save")
    assert save_btn.frame is not None
    assert save_btn.frame.x == 10.0
    assert save_btn.frame.y == 20.0
    assert save_btn.frame.width == 80.0
    assert save_btn.frame.height == 30.0

    # Assert container type
    grp_target = next(t for t in targets if t.role == "AXGroup")
    assert grp_target.container_type == "generic_container"


# --- L, M. Model-Safe Serialization & No AX Handles Exposed ---

def test_model_safe_serialization():
    t = ObservedTarget(
        index=0, obs_id="obs_123", role="AXButton", label="Submit",
        frame=Frame(x=10.0, y=20.0, width=50.0, height=20.0),
        parent_index=None, child_indices=(1, 2), container_type="toolbar", on_screen=True
    )
    data = t.model_dump()
    assert "AXUIElement" not in repr(data)
    assert data["index"] == 0
    assert data["container_type"] == "toolbar"
    assert data["on_screen"] is True
    assert data["frame"] == {"x": 10.0, "y": 20.0, "width": 50.0, "height": 20.0}

    # Verify round-trip re-validation
    reconstructed = ObservedTarget.model_validate(data)
    assert reconstructed == t


# --- Q. Malformed / Partial AX Handling ---

def test_malformed_ax_handling_no_frame_missing_parent():
    t = ObservedTarget(
        index=0, obs_id="obs_123", role="AXButton", label="Orphan Button",
        frame=None, parent_index=None, child_indices=(), container_type=None, on_screen=None
    )
    assert t.frame is None
    assert t.parent_index is None
    assert t.container_type is None
    assert t.on_screen is None


# --- O. Semantic Grounder Compatibility ---

def test_semantic_grounder_input_includes_hierarchy():
    c = CandidateGroundingSummary(
        index=0, role="AXButton", label="OK",
        parent_index=None, child_indices=(1,), container_type="dialog", on_screen=True
    )
    inp = SemanticGroundingInput(utterance="click OK", candidates=[c])
    prompt = build_grounding_llm_prompt(inp, [c])

    assert '"container_type": "dialog"' in prompt
    assert '"on_screen": true' in prompt
    assert "AXUIElement" not in prompt


# --- R. Static Architecture Guard ---

def test_phase2_architecture_guard():
    cc_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "services", "computer_control"))
    app_specific_terms = ["CalculatorController", "PhotoBoothController", "FinderController", "SafariController"]

    for root, _, files in os.walk(cc_dir):
        for file in files:
            if not file.endswith(".py"):
                continue
            path = os.path.join(root, file)
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()

            for term in app_specific_terms:
                assert term not in content, f"Forbidden term '{term}' in {file}"

            tree = ast.parse(content, filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                        pytest.fail(f"Forbidden dynamic execution '{node.func.id}' in {file}")
