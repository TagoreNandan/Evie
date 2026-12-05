"""
Universal Semantic Target Grounder (Evie Phase 4).

Provides zero-shot semantic intent grounding to resolve natural-language requests against
bounded ObservedTarget candidates without application-specific branching, regex accumulators,
or hardcoded application rules.

Inputs: SemanticGroundingInput (utterance, target_spec, bounded candidates)
Outputs: SemanticGroundingOutput (status=RESOLVED|ASK|NO_MATCH, target_index, confidence, candidates, reason)
"""

import json
import math
import re
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple, Union
from pydantic import Field

from services.computer_control.models import ObservedTarget, _Strict, normalize


class CandidateGroundingSummary(_Strict):
    """Normalized candidate summary representation for semantic grounding."""
    index: int = Field(..., ge=0)
    role: str = Field("AXButton", max_length=64)
    subrole: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=200)
    identifier: Optional[str] = Field(None, max_length=200)
    capabilities: Tuple[str, ...] = ()
    enabled: Optional[bool] = True
    value_summary: Optional[str] = Field(None, max_length=120)
    parent_index: Optional[int] = Field(None, ge=0)
    child_indices: Tuple[int, ...] = ()
    container_type: Optional[str] = Field(None, max_length=64)
    on_screen: Optional[bool] = None


class SemanticGroundingInput(_Strict):
    """Structured input to the universal semantic grounder."""
    utterance: str = Field(..., min_length=1, max_length=2000)
    target_spec: Optional[Dict[str, Any]] = None
    candidates: Sequence[Union[CandidateGroundingSummary, ObservedTarget, Any]]


class SemanticGroundingOutput(_Strict):
    """Strictly constrained output from the universal semantic grounder."""
    status: Literal["RESOLVED", "ASK", "NO_MATCH"]
    target_index: Optional[int] = Field(None, ge=0)
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    candidates: Tuple[int, ...] = ()
    reason: Optional[str] = Field(None, max_length=120)


# Universal semantic concept synonym sets for domain-agnostic grounding
_UNIVERSAL_CONCEPT_GROUPS: Sequence[Tuple[str, ...]] = [
    ("add", "adds", "adding", "addition", "plus", "+", "sum", "append", "combine", "positive", "plusbutton"),
    ("subtract", "subtracts", "subtracting", "subtraction", "minus", "-", "−", "difference", "deduct", "remove", "negative", "minusbutton"),
    ("multiply", "multiplies", "multiplying", "multiplication", "times", "*", "x", "product"),
    ("divide", "divides", "dividing", "division", "slash", "/", "quotient"),
    ("equals", "equal", "equalling", "=", "result", "calculate", "enter"),
    ("photo", "photos", "picture", "pictures", "snapshot", "snapshots", "image", "images", "capture", "capturing", "camera", "shutter", "shoot", "snap", "take photo", "take picture"),
    ("delete", "deletes", "deleting", "remove", "removes", "removing", "clear", "clears", "backspace", "trash", "erase"),
    ("save", "saves", "saving", "store", "stores", "commit", "preserve", "keep"),
    ("cancel", "cancels", "cancelling", "dismiss", "abort", "close", "reject"),
]

# Flatten concepts into bi-directional lookup map
_CONCEPT_TOKEN_TO_GROUP: Dict[str, Tuple[str, ...]] = {}
for _group in _UNIVERSAL_CONCEPT_GROUPS:
    for _item in _group:
        _CONCEPT_TOKEN_TO_GROUP[_item] = _group


# Forbidden raw keys in LLM output payload
FORBIDDEN_GROUNDER_KEYS = {"x", "y", "coordinate", "coordinates", "script", "applescript", "shell", "pointer", "address"}


def build_grounding_llm_prompt(grounding_input: SemanticGroundingInput, valid_candidates: List[Any]) -> str:
    """Builds a strict, bounded JSON prompt for constrained LLM target grounding."""
    candidates_data = []
    for c in valid_candidates:
        c_dict = {
            "index": getattr(c, "index", 0),
            "role": str(getattr(c, "role", "AXButton")),
            "subrole": getattr(c, "subrole", None),
            "label": getattr(c, "label", None),
            "identifier": getattr(c, "identifier", None),
            "capabilities": list(getattr(c, "actions", ()) or getattr(c, "capabilities", ()) or ()),
            "enabled": getattr(c, "enabled", True) is not False,
            "parent_index": getattr(c, "parent_index", None),
            "child_indices": list(getattr(c, "child_indices", ()) or ()),
            "container_type": getattr(c, "container_type", None),
            "on_screen": getattr(c, "on_screen", None),
        }
        candidates_data.append(c_dict)

    payload = {
        "utterance": grounding_input.utterance,
        "target_spec": grounding_input.target_spec,
        "candidates": candidates_data,
    }

    prompt = f"""You are the universal semantic UI target grounder for Evie.
Given the USER UTTERANCE and the BOUNDED UI CANDIDATES list, identify which candidate index best matches the user's semantic intent.

STRICT RULES:
1. Return ONLY a single raw JSON object matching this schema:
{{
  "status": "RESOLVED" | "ASK" | "NO_MATCH",
  "target_index": integer | null,
  "confidence": number,
  "reason": string | null
}}
2. "target_index" MUST be one of the integer indices from the supplied candidates list.
3. If multiple candidates are equally plausible, return status "ASK".
4. If no candidate matches the user intent, return status "NO_MATCH".
5. DO NOT return coordinates, scripts, shell commands, or free-form text outside JSON.

INPUT CONTEXT:
{json.dumps(payload, indent=2)}

RESPONSE:
Return ONLY the single JSON object.
"""
    return prompt


def parse_grounding_llm_response(
    response_text: str,
    valid_indices: set[int],
    valid_candidates: List[Any],
) -> SemanticGroundingOutput:
    """Strictly parses and validates raw model output. Fails closed to NO_MATCH on any invalidity."""
    text = response_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    try:
        data = json.loads(text)
    except Exception:
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason="LLM_MALFORMED_JSON")

    if not isinstance(data, dict):
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason="LLM_INVALID_STRUCTURE")

    # Forbidden raw keys check
    def _has_forbidden(obj: Any) -> bool:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if str(k).lower() in FORBIDDEN_GROUNDER_KEYS:
                    return True
                if _has_forbidden(v):
                    return True
        elif isinstance(obj, list):
            for item in obj:
                if _has_forbidden(item):
                    return True
        return False

    if _has_forbidden(data):
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason="LLM_FORBIDDEN_KEYS")

    status = str(data.get("status") or "").upper()
    if status not in ("RESOLVED", "ASK", "NO_MATCH"):
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason="LLM_INVALID_STATUS")

    if status == "ASK":
        raw_cands = data.get("candidates")
        cands_tuple = ()
        if isinstance(raw_cands, list):
            cands_tuple = tuple(i for i in raw_cands if isinstance(i, int) and i in valid_indices)
        if not cands_tuple:
            cands_tuple = tuple(sorted(valid_indices))
        return SemanticGroundingOutput(
            status="ASK",
            confidence=float(data.get("confidence") or 0.5),
            candidates=cands_tuple,
            reason=str(data.get("reason") or "LLM_AMBIGUOUS_TARGET"),
        )

    if status == "NO_MATCH":
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason=str(data.get("reason") or "LLM_NO_MATCH"))

    # status == "RESOLVED"
    raw_idx = data.get("target_index")
    if raw_idx is None or not isinstance(raw_idx, int) or raw_idx not in valid_indices:
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason="LLM_INVALID_TARGET_INDEX")

    # Validate target candidate is enabled
    cand = next((c for c in valid_candidates if getattr(c, "index", None) == raw_idx), None)
    if not cand or getattr(cand, "enabled", True) is False:
        return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason="LLM_TARGET_DISABLED")

    conf = float(data.get("confidence") or 0.85)
    conf = max(0.0, min(1.0, conf))

    return SemanticGroundingOutput(
        status="RESOLVED",
        target_index=raw_idx,
        confidence=conf,
        reason=str(data.get("reason") or "llm_semantic_grounding"),
    )


class UniversalSemanticTargetGrounder:
    """
    Universal semantic target grounder.
    Maps natural-language intent to candidate ObservedTarget records based on semantic
    concept equivalence, capability alignment, and structural context.
    Provides local-first fast-path grounding with a constrained LLM fallback.
    """

    def __init__(
        self,
        llm_transport: Optional[Callable[..., str]] = None,
        config: Optional[Any] = None,
    ):
        self.llm_transport = llm_transport
        self.config = config

    def ground(self, grounding_input: SemanticGroundingInput) -> SemanticGroundingOutput:
        utterance = grounding_input.utterance.strip()
        norm_utt = normalize(utterance) or ""

        # Filter actionable candidates (enabled is not False)
        valid_candidates = []
        for c in grounding_input.candidates:
            enabled = getattr(c, "enabled", True)
            if enabled is not False:
                valid_candidates.append(c)

        if not valid_candidates:
            return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0)

        valid_indices = {getattr(c, "index", 0) for c in valid_candidates}

        # 1. Evaluate local semantic confidence for each candidate
        scored: List[Tuple[float, Any, str]] = []
        for cand in valid_candidates:
            score, reason = self._score_candidate(cand, norm_utt, utterance, grounding_input.target_spec)
            if score > 0.0:
                scored.append((score, cand, reason))

        if scored:
            scored.sort(key=lambda s: s[0], reverse=True)
            top_score, top_cand, top_reason = scored[0]
            top_index = getattr(top_cand, "index", 0)

            if top_index in valid_indices:
                competing = [s for s in scored if s[0] >= top_score - 0.12]
                if len(competing) > 1 and top_score >= 0.50:
                    cands = tuple(getattr(s[1], "index", 0) for s in competing)
                    return SemanticGroundingOutput(
                        status="ASK",
                        confidence=top_score,
                        candidates=cands,
                        reason="AMBIGUOUS_TARGET",
                    )

                if top_score >= 0.50:
                    return SemanticGroundingOutput(
                        status="RESOLVED",
                        target_index=top_index,
                        confidence=top_score,
                        reason=top_reason,
                    )

        # 2. Local grounder NO_MATCH / low confidence -> Constrained LLM Fallback if transport provided
        if self.llm_transport is not None:
            try:
                prompt = build_grounding_llm_prompt(grounding_input, valid_candidates)
                try:
                    raw_response = self.llm_transport(prompt, self.config)
                except TypeError:
                    raw_response = self.llm_transport(prompt)
                return parse_grounding_llm_response(raw_response, valid_indices, valid_candidates)
            except Exception as e:
                return SemanticGroundingOutput(status="NO_MATCH", confidence=0.0, reason=f"LLM_FALLBACK_FAILED:{type(e).__name__}")

        return SemanticGroundingOutput(
            status="NO_MATCH",
            confidence=0.0,
        )

    def _score_candidate(
        self,
        cand: Any,
        norm_utt: str,
        orig_utt: str,
        spec_dict: Optional[Dict[str, Any]] = None,
    ) -> Tuple[float, str]:
        role = str(getattr(cand, "role", "") or "")
        label = str(getattr(cand, "label", "") or "")
        ident = str(getattr(cand, "identifier", "") or "")
        actions = tuple(getattr(cand, "actions", ()) or getattr(cand, "capabilities", ()) or ())

        norm_label = normalize(label) or ""
        norm_ident = normalize(ident) or ""

        prompt_words = set(re.findall(r"[a-z0-9+*\/=−-]+", norm_utt))
        cand_words = set(re.findall(r"[a-z0-9+*\/=−-]+", norm_label)) | set(re.findall(r"[a-z0-9+*\/=−-]+", norm_ident))

        score = 0.0
        reason = "semantic_match"

        # A. Concept equivalence matching across tokens and full strings
        matched_concept = False
        tokens_to_check = prompt_words | {norm_utt}
        for token in tokens_to_check:
            if token in _CONCEPT_TOKEN_TO_GROUP:
                group = set(_CONCEPT_TOKEN_TO_GROUP[token])
                if any(syn in cand_words or syn == norm_label or syn == norm_ident for syn in group):
                    score += 0.85
                    matched_concept = True
                    reason = f"concept_synonym:{token}"
                    break

        # B. Direct label/identifier substring match
        if not matched_concept:
            if norm_label and norm_label in norm_utt:
                score += 0.65
                reason = "exact_label_substring"
            elif norm_ident and norm_ident in norm_utt:
                score += 0.55
                reason = "exact_ident_substring"

        # C. Intent verb & Role/Capability Alignment
        is_trigger_action = any(v in norm_utt for v in ("click", "press", "tap", "take", "shoot", "trigger", "push", "use", "capture", "choose", "select", "open"))
        has_press_cap = any("press" in str(a).lower() or "click" in str(a).lower() for a in actions) or role == "AXButton"
        is_radio = role in ("AXRadioButton", "AXCheckBox")

        if is_trigger_action:
            if has_press_cap and not is_radio:
                score += 0.15
            elif is_radio:
                score -= 0.40  # Penalty for radio button / selection mode selector when trigger verb is used

        # Enforce strict TargetSpec role/subrole/context constraints if provided
        if spec_dict:
            spec_role = spec_dict.get("role")
            spec_subrole = spec_dict.get("subrole")
            spec_context = spec_dict.get("context")
            if spec_role and role != spec_role:
                return 0.0, "role_mismatch"
            if spec_subrole and getattr(cand, "subrole", None) != spec_subrole:
                return 0.0, "subrole_mismatch"
            if spec_context is not None and tuple(getattr(cand, "context", ()) or ()) != tuple(spec_context):
                return 0.0, "context_mismatch"

            spec_label = normalize(str(spec_dict.get("label") or ""))
            if spec_label:
                if norm_label == spec_label or norm_ident == spec_label:
                    score += 0.20
                elif any(syn in cand_words for token in [spec_label] if token in _CONCEPT_TOKEN_TO_GROUP for syn in _CONCEPT_TOKEN_TO_GROUP[token]):
                    score += 0.20

        return max(0.0, min(1.0, score)), reason


_DEFAULT_GROUNDER: Optional[UniversalSemanticTargetGrounder] = None


def get_default_grounder() -> UniversalSemanticTargetGrounder:
    global _DEFAULT_GROUNDER
    if _DEFAULT_GROUNDER is None:
        from services.computer_control.llm_planner import LLMPlannerConfig, default_httpx_transport
        _DEFAULT_GROUNDER = UniversalSemanticTargetGrounder(
            llm_transport=default_httpx_transport,
            config=LLMPlannerConfig()
        )
    return _DEFAULT_GROUNDER


def set_default_grounder(grounder: Optional[UniversalSemanticTargetGrounder]) -> None:
    global _DEFAULT_GROUNDER
    _DEFAULT_GROUNDER = grounder

