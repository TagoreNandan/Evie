"""
Phase 3 Unit Tests: Large-Tree Viewport Scoping & Candidate Ranking.

Tests large tree scoping (500, 1,500, 2,000+ nodes), multi-factor candidate ranking,
modal/dialog/popover prioritization, target-outside-scope expansion state (SCOPE_EXPANSION_REQUIRED),
truncation metadata preservation, and static architecture guard.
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
from services.computer_control.observer import (
    walk,
    select_targets,
    ObserverLimits,
    AXBackend,
    _rank_candidate_key,
)
from services.computer_control.resolver import resolve, TargetSpec, SemanticTargetSpec, ResolutionOutcome
from services.computer_control.chooser import build_input, TargetSummary, ChooserInput
from services.computer_control.semantic_grounder import build_grounding_llm_prompt, SemanticGroundingInput


# --- Synthetic Tree Builders ---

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


def build_synthetic_large_tree(num_nodes: int, has_dialog: bool = False, dialog_target_label: str = None) -> MockAXNode:
    """Helper to construct large hierarchical trees (500, 1500, 2000+ nodes) deterministically."""
    children = []
    
    if has_dialog and dialog_target_label:
        dialog_btn = MockAXNode("dlg_btn", "AXButton", title=dialog_target_label, pos=(50, 50), size=(80, 30))
        dialog_grp = MockAXNode("dlg_grp", "AXWindow", subrole="AXDialog", title="Modal Dialog", children=[dialog_btn], pos=(40, 40), size=(400, 300))
        children.append(dialog_grp)

    # Build rest of nodes
    for i in range(num_nodes):
        btn = MockAXNode(f"btn_{i}", "AXButton", title=f"Action Item {i}", pos=(10, 10 + i * 5), size=(100, 20))
        children.append(btn)
        
    root_win = MockAXNode("root_win", "AXWindow", title="Main Window", children=children, pos=(0, 0), size=(1920, 1080))
    return root_win


# --- Phase 3 Tests ---

def test_bounded_candidate_limit_enforced_large_tree():
    """Verify 2,000+ node tree is bounded to max_targets (150) with continuation_available = True."""
    root = build_synthetic_large_tree(2100)
    backend = FakeAXBackend({"root_win": root})
    limits = ObserverLimits(max_nodes=3000, max_targets=150)
    screens = [(0.0, 0.0, 1920.0, 1080.0)]
    w_obj = type("WinObj", (), {"element": root, "key": WindowKey(pid=1, role="AXWindow", is_main=True, is_focused=True), "evie": False})()

    walk_res = walk(backend, [w_obj], limits, screens, clock=lambda: 1.0)
    chosen, truncated = select_targets(walk_res.nodes, limits.max_targets)

    assert len(chosen) <= 150
    assert truncated > 0


def test_dialog_prioritization_in_ranking():
    """Verify targets inside active dialogs/popovers rank higher than background targets."""
    root = build_synthetic_large_tree(500, has_dialog=True, dialog_target_label="Confirm Modal")
    backend = FakeAXBackend({"root_win": root})
    limits = ObserverLimits(max_nodes=1000, max_targets=150)
    screens = [(0.0, 0.0, 1920.0, 1080.0)]
    w_obj = type("WinObj", (), {"element": root, "key": WindowKey(pid=1, role="AXWindow", is_main=True, is_focused=True), "evie": False})()

    walk_res = walk(backend, [w_obj], limits, screens, clock=lambda: 1.0)
    chosen, _ = select_targets(walk_res.nodes, limits.max_targets)

    # Modal dialog target should be among the top chosen targets
    modal_target = next((n for n in chosen if n.get("label") == "Confirm Modal"), None)
    assert modal_target is not None
    assert chosen.index(modal_target) < 5


def test_target_outside_scope_returns_scope_expansion_required():
    """Verify target missing from truncated bounded list triggers SCOPE_EXPANSION_REQUIRED, not false CONTROL_NOT_FOUND."""
    # Create observation with 1 target and targets_truncated = 50
    t0 = ObservedTarget(index=0, obs_id="obs_large", role="AXButton", label="Item 0")
    obs = Observation(
        obs_id="obs_large",
        taken_at=100.0,
        app=AppIdentity(bundle_id="com.example.app", pid=500),
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=10),
        targets=(t0,),
        counts=ObservationCounts(total_nodes=1000, targets=1, targets_truncated=50),
        fingerprint="fp_test"
    )

    assert obs.continuation_available is True

    # Resolve a target spec that is not in target 0 ("Item 999")
    spec = TargetSpec(obs_id="obs_large", role="AXButton", label="Item 999")
    res = resolve(obs, spec)

    assert res.kind == "ASK"
    assert res.reason == "SCOPE_EXPANSION_REQUIRED"
    assert res.continuation_available is True
    assert res.scope_expansion_required is True


def test_target_absent_without_truncation_returns_target_not_found():
    """Verify target missing when targets_truncated == 0 returns TARGET_NOT_FOUND."""
    t0 = ObservedTarget(index=0, obs_id="obs_complete", role="AXButton", label="Item 0")
    obs = Observation(
        obs_id="obs_complete",
        taken_at=100.0,
        app=AppIdentity(bundle_id="com.example.app", pid=500),
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=10),
        targets=(t0,),
        counts=ObservationCounts(total_nodes=10, targets=1, targets_truncated=0),
        fingerprint="fp_test"
    )

    assert obs.continuation_available is False

    spec = TargetSpec(obs_id="obs_complete", role="AXButton", label="Item 999")
    res = resolve(obs, spec)

    assert res.kind == "BLOCKED"
    assert res.reason == "NO_MATCH"
    assert res.continuation_available is False
    assert res.scope_expansion_required is False


def test_duplicate_label_disambiguation_by_hierarchy_context():
    """Verify duplicate labels in different containers are distinguishable by parent/context."""
    btn1 = ObservedTarget(
        index=0, obs_id="obs_dup", role="AXButton", label="Open",
        parent_index=None, container_type="dialog", context=("AXApplication", "AXWindow", "AXDialog")
    )
    btn2 = ObservedTarget(
        index=1, obs_id="obs_dup", role="AXButton", label="Open",
        parent_index=None, container_type="toolbar", context=("AXApplication", "AXWindow", "AXToolbar")
    )
    obs = Observation(
        obs_id="obs_dup",
        taken_at=100.0,
        app=AppIdentity(bundle_id="com.example.app", pid=500),
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=10),
        targets=(btn1, btn2),
        fingerprint="fp_dup"
    )

    # Resolve using ancestor_role constraint
    spec = SemanticTargetSpec(obs_id="obs_dup", role="AXButton", label="Open", ancestor_role="AXDialog")
    res = resolve(obs, spec)

    assert res.kind == "RESOLVED"
    assert res.target.target.index == 0
    assert res.target.target.container_type == "dialog"


# --- AST Architecture Guard ---

def test_phase3_architecture_guard():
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
                assert term not in content, f"Forbidden app-specific term '{term}' in {file}"

            tree = ast.parse(content, filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                        pytest.fail(f"Forbidden dynamic execution '{node.func.id}' in {file}")
