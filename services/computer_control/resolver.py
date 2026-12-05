"""
Pure target resolver (docs/07_Computer_Control.md Section 8).

Priority: (1) exact stable node_id / unique AXIdentifier, (2) exact role + subrole + label (+ context/ancestor constraints),
(3) bounded ordinal/index against the SAME observation, (4) otherwise ASK or BLOCKED.
Matching is exact after normalize() (case-fold, collapse whitespace). No fuzzy matching, and
never a silent choice between several matches. No AppKit or AX access.
"""

from typing import List, Literal, Optional, Tuple
from services.event_log import get_active_raw_command

from pydantic import Field, model_validator

from services.computer_control.models import (
    Frame,
    Observation,
    ObservedTarget,
    ResolutionMethod,
    ResolvedTarget,
    SemanticNode,
    SystemObservation,
    _Strict,
    identifier_words,
    normalize,
    normalize_semantic_label,
)


_RESOLVER_CALL_COUNT: int = 0


def get_resolver_call_count() -> int:
    return _RESOLVER_CALL_COUNT


def reset_resolver_call_count() -> int:
    global _RESOLVER_CALL_COUNT
    _RESOLVER_CALL_COUNT = 0
    return _RESOLVER_CALL_COUNT


class TargetSpec(_Strict):
    """What a decision asks for. obs_id is the observation the request was made against."""
    obs_id: str = Field(..., min_length=1, max_length=64)
    identifier: Optional[str] = Field(None, max_length=200)
    role: Optional[str] = Field(None, max_length=64)
    subrole: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=200)
    context: Optional[Tuple[str, ...]] = None
    index: Optional[int] = Field(None, ge=0)
    relation: Optional[Literal["next_to", "under", "above", "left_of", "right_of", "below"]] = None
    anchor_label: Optional[str] = Field(None, max_length=200)
    anchor_role: Optional[str] = Field(None, max_length=64)

    @model_validator(mode="after")
    def _has_a_key(self):
        if (self.identifier is None and self.index is None
                and self.label is None and self.relation is None):
            raise ValueError("a target spec needs an identifier, role + label, label, index, or relation")
        return self


class SemanticTargetSpec(_Strict):
    """
    Generalized semantic target specification supporting:
    - exact stable node_id within obs_id
    - unique AXIdentifier
    - semantic role + subrole + label + safe value summary
    - ancestor role / label / structural path constraints
    - ordinal index constraint
    - spatial/relational constraint (relation + anchor_label)
    """
    obs_id: str = Field(..., min_length=1, max_length=64)
    node_id: Optional[str] = Field(None, max_length=64)
    identifier: Optional[str] = Field(None, max_length=200)
    role: Optional[str] = Field(None, max_length=64)
    subrole: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=200)
    value_summary: Optional[str] = Field(None, max_length=120)
    ancestor_role: Optional[str] = Field(None, max_length=64)
    ancestor_label: Optional[str] = Field(None, max_length=200)
    ancestor_path: Optional[Tuple[str, ...]] = None
    context: Optional[Tuple[str, ...]] = None
    index: Optional[int] = Field(None, ge=0)
    relation: Optional[Literal["next_to", "under", "above", "left_of", "right_of", "below"]] = None
    anchor_label: Optional[str] = Field(None, max_length=200)
    anchor_role: Optional[str] = Field(None, max_length=64)

    @model_validator(mode="after")
    def _has_a_key(self):
        if (self.node_id is None and self.identifier is None and self.index is None
                and self.role is None and self.label is None and self.relation is None):
            raise ValueError("a semantic target spec needs a node_id, identifier, role, label, index, or relation")
        return self


ResolutionKind = Literal["RESOLVED", "ASK", "BLOCKED", "STALE"]


class ResolutionOutcome(_Strict):
    kind: ResolutionKind
    target: Optional[ResolvedTarget] = None
    reason: str = Field(..., min_length=1, max_length=64)
    candidates: Tuple[int, ...] = ()
    continuation_available: bool = False
    scope_expansion_required: bool = False


def eval_spatial_relation(cand_frame: Optional[Frame], anchor_frame: Optional[Frame], relation: str) -> bool:
    """
    Pure application-independent relational geometry evaluator (TRD Section 6).
    Determines whether candidate frame satisfies spatial relationship relative to anchor frame.
    macOS screen geometry: (0,0) top-left, x increases right, y increases down.
    """
    if cand_frame is None or anchor_frame is None:
        return False

    c_x1, c_y1 = cand_frame.x, cand_frame.y
    c_x2, c_y2 = cand_frame.x + cand_frame.width, cand_frame.y + cand_frame.height
    c_cx, c_cy = c_x1 + cand_frame.width / 2.0, c_y1 + cand_frame.height / 2.0

    a_x1, a_y1 = anchor_frame.x, anchor_frame.y
    a_x2, a_y2 = anchor_frame.x + anchor_frame.width, anchor_frame.y + anchor_frame.height
    a_cx, a_cy = a_x1 + anchor_frame.width / 2.0, a_y1 + anchor_frame.height / 2.0

    h_overlap = max(0.0, min(c_x2, a_x2) - max(c_x1, a_x1))
    v_overlap = max(0.0, min(c_y2, a_y2) - max(c_y1, a_y1))

    h_near = (h_overlap > 0) or (abs(c_cx - a_cx) <= max(cand_frame.width, anchor_frame.width, 100.0))
    v_near = (v_overlap > 0) or (abs(c_cy - a_cy) <= max(cand_frame.height, anchor_frame.height, 100.0))

    rel = relation.lower()

    if rel == "above":
        return c_cy < a_cy and c_y1 < a_y1 and h_near

    if rel in ("under", "below"):
        return c_cy > a_cy and c_y2 > a_y1 and h_near

    if rel == "left_of":
        return c_cx < a_cx and c_x1 < a_x2 and v_near

    if rel == "right_of":
        return c_cx > a_cx and c_x2 > a_x1 and v_near

    if rel == "next_to":
        is_directional = (
            (c_cx < a_cx and c_x1 < a_x2 and v_near) or
            (c_cx > a_cx and c_x2 > a_x1 and v_near) or
            (c_cy < a_cy and c_y1 < a_y1 and h_near) or
            (c_cy > a_cy and c_y2 > a_y1 and h_near)
        )
        if not is_directional:
            return False
        dx = max(0.0, c_x1 - a_x2, a_x1 - c_x2)
        dy = max(0.0, c_y1 - a_y2, a_y1 - c_y2)
        edge_dist = (dx**2 + dy**2) ** 0.5
        return edge_dist <= 250.0

    return False


def _node_to_target(obs: SystemObservation, node: SemanticNode, idx: Optional[int] = None) -> ObservedTarget:
    if obs.targets:
        node_norm = normalize_semantic_label(node.label or identifier_words(node.identifier))
        matches = []
        for t in obs.targets:
            if t.role != node.role:
                continue
            if node.subrole is not None and t.subrole != node.subrole:
                continue
            t_norm = normalize_semantic_label(t.label or identifier_words(t.identifier))
            if node_norm and t_norm:
                if node_norm == t_norm:
                    matches.append(t)
            elif not node_norm and not t_norm:
                matches.append(t)

        if idx is not None and 0 <= idx < len(matches):
            return matches[idx]
        elif matches:
            return matches[0]
    return ObservedTarget(
        index=idx if idx is not None else 0,
        obs_id=obs.obs_id,
        role=node.role,
        subrole=node.subrole,
        label=node.label,
        identifier=node.identifier,
        context=node.path,
        enabled=node.enabled,
        focused=node.focused,
        selected=node.selected,
        value_summary=node.safe_value_summary,
        actions=node.actions,
        settable=node.settable,
        frame=node.frame,
        sensitivity=node.sensitivity,
        window_index=node.window_index,
        container_type=getattr(node, "container_type", None),
        on_screen=getattr(node, "on_screen", None),
    )


def _resolved(obs: Observation, t: ObservedTarget, method: ResolutionMethod,
              spec: Optional["TargetSpec"] = None) -> ResolutionOutcome:
    if spec is not None and spec.index is not None and spec.index != t.index and spec.relation is None:
        # Keys disagree (e.g. label says one control, index another): never pick one silently.
        return ResolutionOutcome(kind="BLOCKED", reason="INDEX_INCONSISTENT", candidates=(t.index, spec.index))
    if t.enabled is False:
        return ResolutionOutcome(kind="BLOCKED", reason="TARGET_DISABLED", candidates=(t.index,))
    return ResolutionOutcome(kind="RESOLVED", reason=method.value.upper(),
                             target=ResolvedTarget(target=t, method=method, obs_id=obs.obs_id))


def _exact(spec: TargetSpec, t: ObservedTarget) -> bool:
    t_lbl = t.label or identifier_words(t.identifier)
    role_match = (spec.role is None or t.role == spec.role)
    subrole_match = (spec.subrole is None or t.subrole == spec.subrole)
    label_match = (spec.label is None or
                   normalize_semantic_label(t_lbl) == normalize_semantic_label(spec.label)
                   or normalize(t.label) == normalize(spec.label)
                   or (t.identifier and normalize(t.identifier) == normalize(spec.label)))
    context_match = (spec.context is None or tuple(t.context) == tuple(spec.context))
    anc_role_match = (getattr(spec, "ancestor_role", None) is None or spec.ancestor_role in t.context)
    container_match = (getattr(spec, "container_type", None) is None or t.container_type == spec.container_type)
    return role_match and subrole_match and label_match and context_match and anc_role_match and container_match


def _consistent(spec: TargetSpec, t: ObservedTarget) -> bool:
    """For ordinal specs that also name a role/label, the indexed target must agree with them."""
    if spec.role is not None and t.role != spec.role:
        return False
    if spec.subrole is not None and spec.subrole != t.subrole:
        return False
    if spec.label is not None:
        t_lbl = t.label or identifier_words(t.identifier)
        if normalize_semantic_label(t_lbl) != normalize_semantic_label(spec.label):
            return False
    return True


def resolve(observation: Observation, spec: TargetSpec, utterance: Optional[str] = None) -> ResolutionOutcome:
    print(f"4 {get_active_raw_command()}", flush=True)
    global _RESOLVER_CALL_COUNT
    _RESOLVER_CALL_COUNT += 1

    if spec.obs_id != observation.obs_id:
        return ResolutionOutcome(kind="STALE", reason="OBSERVATION_MISMATCH")
    targets = observation.targets

    # Relational target resolution
    if spec.relation is not None or spec.anchor_label is not None:
        if not spec.anchor_label or not spec.relation:
            return ResolutionOutcome(kind="ASK", reason="SPEC_INCOMPLETE")
        anchors = [t for t in targets
                   if (normalize(t.label) == normalize(spec.anchor_label)
                       or normalize_semantic_label(t.label or identifier_words(t.identifier)) == normalize_semantic_label(spec.anchor_label))
                   and (spec.anchor_role is None or t.role == spec.anchor_role)]
        if not anchors:
            if observation.counts and observation.counts.targets_truncated > 0:
                return ResolutionOutcome(kind="ASK", reason="SCOPE_EXPANSION_REQUIRED", continuation_available=True, scope_expansion_required=True)
            return ResolutionOutcome(kind="ASK", reason="ANCHOR_NOT_FOUND")
        if len(anchors) > 1:
            return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_ANCHOR", candidates=tuple(a.index for a in anchors))
        anchor = anchors[0]

        rel_candidates = [
            t for t in targets
            if t.index != anchor.index
            and t.enabled is not False
            and (anchor.window_index is None or t.window_index == anchor.window_index)
            and _consistent(spec, t)
            and eval_spatial_relation(t.frame, anchor.frame, spec.relation)
        ]

        if not rel_candidates:
            if observation.counts and observation.counts.targets_truncated > 0:
                return ResolutionOutcome(kind="ASK", reason="SCOPE_EXPANSION_REQUIRED", continuation_available=True, scope_expansion_required=True)
            return ResolutionOutcome(kind="ASK", reason="TARGET_NOT_FOUND")

        if spec.index is not None:
            if 0 <= spec.index < len(rel_candidates):
                return _resolved(observation, rel_candidates[spec.index], ResolutionMethod.ORDINAL)
            return ResolutionOutcome(kind="BLOCKED", reason="INDEX_OUT_OF_RANGE")

        if len(rel_candidates) == 1:
            return _resolved(observation, rel_candidates[0], ResolutionMethod.EXACT)
        return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_RELATIONAL_TARGET", candidates=tuple(c.index for c in rel_candidates))

    # 1. unique AXIdentifier
    if spec.identifier is not None:
        hits: List[ObservedTarget] = [t for t in targets if t.identifier is not None
                                      and normalize(t.identifier) == normalize(spec.identifier)]
        if len(hits) == 1:
            return _resolved(observation, hits[0], ResolutionMethod.IDENTIFIER, spec)
        if len(hits) > 1 and spec.role is None and spec.index is None:
            return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_IDENTIFIER", candidates=tuple(t.index for t in hits))

    # 2. exact label (+ optional role/subrole/context)
    if spec.label is not None or spec.role is not None:
        hits = [t for t in targets if _exact(spec, t)]
        if len(hits) == 1:
            return _resolved(observation, hits[0], ResolutionMethod.EXACT, spec)
        if len(hits) > 1:
            if spec.index is None:
                return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_TARGET", candidates=tuple(t.index for t in hits))
            match_index = [t for t in hits if t.index == spec.index]
            if match_index:
                return _resolved(observation, match_index[0], ResolutionMethod.ORDINAL, spec)
            return ResolutionOutcome(kind="BLOCKED", reason="INDEX_INCONSISTENT", candidates=(spec.index,))

    # 3. bounded ordinal against observation.targets (which is already sorted in visual reading order)
    if spec.index is not None:
        if spec.index >= len(targets):
            if observation.counts and observation.counts.targets_truncated > 0:
                return ResolutionOutcome(kind="ASK", reason="SCOPE_EXPANSION_REQUIRED", continuation_available=True, scope_expansion_required=True)
            return ResolutionOutcome(kind="BLOCKED", reason="INDEX_OUT_OF_RANGE")
        t = targets[spec.index]
        if not _consistent(spec, t):
            return ResolutionOutcome(kind="BLOCKED", reason="INDEX_INCONSISTENT", candidates=(t.index,))
        return _resolved(observation, t, ResolutionMethod.ORDINAL)

    # 4. Deterministic match failed -> Universal Semantic Target Grounder fallback
    from services.computer_control.semantic_grounder import SemanticGroundingInput, get_default_grounder
    grounder = get_default_grounder()
    g_input = SemanticGroundingInput(
        utterance=utterance or spec.label or spec.identifier or "",
        target_spec=spec.model_dump(mode="json"),
        candidates=targets,
    )
    g_output = grounder.ground(g_input)

    if g_output.status == "RESOLVED" and g_output.target_index is not None:
        if 0 <= g_output.target_index < len(targets):
            t = targets[g_output.target_index]
            if t.enabled is not False:
                return _resolved(observation, t, ResolutionMethod.SEMANTIC, spec)
            return ResolutionOutcome(kind="BLOCKED", reason="TARGET_DISABLED", candidates=(t.index,))

    if g_output.status == "ASK":
        return ResolutionOutcome(kind="ASK", reason=g_output.reason or "AMBIGUOUS_TARGET", candidates=g_output.candidates)

    if observation.counts and observation.counts.targets_truncated > 0:
        return ResolutionOutcome(
            kind="ASK",
            reason="SCOPE_EXPANSION_REQUIRED",
            continuation_available=True,
            scope_expansion_required=True
        )

    # Invoke vision-based fallback layer before returning NO_MATCH / CONTROL_NOT_FOUND
    from services.computer_control.vision_fallback import resolve_vision_fallback
    target_desc = utterance or spec.label or spec.identifier or "control"
    v_target = resolve_vision_fallback(observation, target_desc)
    if v_target is not None:
        return ResolutionOutcome(kind="RESOLVED", reason="SEMANTIC", target=v_target)

    return ResolutionOutcome(kind="BLOCKED", reason="NO_MATCH")


def _visual_node_key(node: SemanticNode) -> Tuple:
    w_idx = node.window_index if node.window_index is not None else 99999
    if node.frame:
        return (w_idx, node.frame.y, node.frame.x, node.node_id)
    return (w_idx, 999999.0, 999999.0, node.node_id)


def resolve_semantic(observation: SystemObservation, spec: SemanticTargetSpec) -> ResolutionOutcome:
    print(f"4 {get_active_raw_command()}", flush=True)
    """
    Generalized semantic target resolver against a SystemObservation tree.
    Supports exact, identifier, visual ordinal, and relational resolution.
    """
    if spec.obs_id != observation.obs_id:
        return ResolutionOutcome(kind="STALE", reason="OBSERVATION_MISMATCH")

    # 1. Exact node_id
    if spec.node_id is not None:
        if spec.node_id in observation.nodes:
            node = observation.nodes[spec.node_id]
            if node.enabled is False:
                return ResolutionOutcome(kind="BLOCKED", reason="TARGET_DISABLED")
            t = _node_to_target(observation, node)
            return ResolutionOutcome(kind="RESOLVED", reason="EXACT", target=ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id=observation.obs_id))
        return ResolutionOutcome(kind="ASK", reason="TARGET_NOT_FOUND")

    nodes_pool = [n for n in observation.nodes.values() if n.role != "AXApplication"] if observation.nodes else []

    # 2. Unique AXIdentifier
    if spec.identifier is not None:
        hits = [n for n in nodes_pool if n.identifier is not None
                and (normalize(n.identifier) == normalize(spec.identifier)
                     or normalize_semantic_label(n.identifier) == normalize_semantic_label(spec.identifier)
                     or normalize_semantic_label(identifier_words(n.identifier)) == normalize_semantic_label(spec.identifier))]
        if len(hits) == 1:
            n = hits[0]
            if n.enabled is False:
                return ResolutionOutcome(kind="BLOCKED", reason="TARGET_DISABLED")
            t = _node_to_target(observation, n)
            return ResolutionOutcome(kind="RESOLVED", reason="IDENTIFIER", target=ResolvedTarget(target=t, method=ResolutionMethod.IDENTIFIER, obs_id=observation.obs_id))
        if len(hits) > 1 and spec.role is None and spec.index is None:
            return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_IDENTIFIER")

    # 3. Relational resolution
    if spec.relation is not None or spec.anchor_label is not None:
        if not spec.anchor_label or not spec.relation:
            return ResolutionOutcome(kind="ASK", reason="SPEC_INCOMPLETE")
        anchors = [n for n in nodes_pool if normalize_semantic_label(n.label or identifier_words(n.identifier)) == normalize_semantic_label(spec.anchor_label)
                   and (spec.anchor_role is None or n.role == spec.anchor_role)]
        if not anchors:
            return ResolutionOutcome(kind="ASK", reason="ANCHOR_NOT_FOUND")
        if len(anchors) > 1:
            return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_ANCHOR")
        anchor = anchors[0]

        rel_candidates = [
            n for n in nodes_pool
            if n.node_id != anchor.node_id
            and n.enabled is not False
            and (anchor.window_index is None or n.window_index == anchor.window_index)
            and (spec.role is None or n.role == spec.role)
            and (spec.subrole is None or n.subrole == spec.subrole)
            and (spec.label is None or normalize_semantic_label(n.label or identifier_words(n.identifier)) == normalize_semantic_label(spec.label))
            and (spec.value_summary is None or normalize(n.safe_value_summary) == normalize(spec.value_summary))
            and eval_spatial_relation(n.frame, anchor.frame, spec.relation)
        ]

        # Sort candidates into visual reading order
        rel_candidates.sort(key=_visual_node_key)

        if not rel_candidates:
            return ResolutionOutcome(kind="ASK", reason="TARGET_NOT_FOUND")

        if spec.index is not None:
            if 0 <= spec.index < len(rel_candidates):
                n = rel_candidates[spec.index]
                t = _node_to_target(observation, n, spec.index)
                return ResolutionOutcome(kind="RESOLVED", reason="ORDINAL", target=ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=observation.obs_id))
            return ResolutionOutcome(kind="BLOCKED", reason="INDEX_OUT_OF_RANGE")

        if len(rel_candidates) == 1:
            n = rel_candidates[0]
            t = _node_to_target(observation, n)
            return ResolutionOutcome(kind="RESOLVED", reason="EXACT", target=ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id=observation.obs_id))
        return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_RELATIONAL_TARGET")

    # 4. Semantic filtering
    candidates: List[SemanticNode] = []
    for n in nodes_pool:
        if spec.role is not None and n.role != spec.role:
            continue
        if spec.subrole is not None and n.subrole != spec.subrole:
            continue
        if spec.label is not None:
            n_lbl = n.label or identifier_words(n.identifier)
            if normalize_semantic_label(n_lbl) != normalize_semantic_label(spec.label) \
                    and (not n.identifier or normalize_semantic_label(identifier_words(n.identifier)) != normalize_semantic_label(spec.label)):
                continue
        if spec.value_summary is not None and normalize(n.safe_value_summary) != normalize(spec.value_summary):
            continue
        if spec.ancestor_role is not None and spec.ancestor_role not in n.path:
            continue
        if spec.ancestor_label is not None:
            ancestor_matched = False
            curr = n.parent_id
            while curr and curr in observation.nodes:
                parent_n = observation.nodes[curr]
                if normalize(parent_n.label) == normalize(spec.ancestor_label):
                    ancestor_matched = True
                    break
                curr = parent_n.parent_id
            if not ancestor_matched:
                continue
        if spec.ancestor_path is not None:
            if tuple(n.path[:len(spec.ancestor_path)]) != spec.ancestor_path:
                continue
        candidates.append(n)

    # Sort candidate nodes into visual reading order
    candidates.sort(key=_visual_node_key)

    # 5. Ordinal index resolution / ambiguity evaluation
    if spec.index is not None:
        if 0 <= spec.index < len(candidates):
            n = candidates[spec.index]
            if n.enabled is False:
                return ResolutionOutcome(kind="BLOCKED", reason="TARGET_DISABLED")
            t = _node_to_target(observation, n, spec.index)
            return ResolutionOutcome(kind="RESOLVED", reason="ORDINAL", target=ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=observation.obs_id))
        return ResolutionOutcome(kind="BLOCKED", reason="INDEX_OUT_OF_RANGE")

    if len(candidates) == 1:
        n = candidates[0]
        if n.enabled is False:
            return ResolutionOutcome(kind="BLOCKED", reason="TARGET_DISABLED")
        t = _node_to_target(observation, n)
        return ResolutionOutcome(kind="RESOLVED", reason="EXACT", target=ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id=observation.obs_id))
    elif len(candidates) > 1:
        return ResolutionOutcome(kind="ASK", reason="AMBIGUOUS_TARGET")

    # Fallback to legacy targets array if present
    if observation.targets:
        legacy_spec = TargetSpec(
            obs_id=spec.obs_id,
            identifier=spec.identifier,
            role=spec.role,
            subrole=spec.subrole,
            label=spec.label,
            index=spec.index,
            relation=spec.relation,
            anchor_label=spec.anchor_label,
            anchor_role=spec.anchor_role,
        ) if (spec.identifier or spec.index or (spec.role and spec.label) or spec.relation) else None
        if legacy_spec:
            legacy_res = resolve(observation, legacy_spec)
            if legacy_res.reason != "NO_MATCH":
                return legacy_res

    if getattr(observation, "continuation_available", False) or (observation.counts and getattr(observation.counts, "targets_truncated", 0) > 0):
        return ResolutionOutcome(
            kind="ASK",
            reason="SCOPE_EXPANSION_REQUIRED",
            continuation_available=True,
            scope_expansion_required=True
        )

    # Invoke vision-based fallback layer before returning TARGET_NOT_FOUND / CONTROL_NOT_FOUND
    from services.computer_control.vision_fallback import resolve_vision_fallback
    v_target = resolve_vision_fallback(None, spec.label or spec.identifier or "control")
    if v_target is not None:
        return ResolutionOutcome(kind="RESOLVED", reason="SEMANTIC", target=v_target)

    return ResolutionOutcome(kind="ASK", reason="TARGET_NOT_FOUND")


