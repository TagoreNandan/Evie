"""
Universal Action Selector for Computer Control (Evie Phase 2).

Provides a constrained, bounded action selector fallback when FastPath lightweight
command-shape recognition returns NO_MATCH. Evaluates bounded observed targets against
user utterances without app-specific branching.
"""

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from services.computer_control.chooser import (
    ActionDecision,
    AskDecision,
    BlockedDecision,
    ChooserInput,
    ChooserProvider,
    TargetSummary,
)
from services.computer_control.models import normalize
from services.event_log import get_active_raw_command
import logging
import re

logger = logging.getLogger(__name__)


def build_llm_selector_prompt(utterance: str, targets: Sequence[Any]) -> str:
    """
    Formats the prompt for the semantic LLM selection layer:
    Inputs user transcript and enumerated candidate AX elements (index, role, label/title, identifier).
    Constrains output to a single integer index or NONE.
    Cleaned and stripped of redundant whitespace and bloated metadata.
    """
    dumps = []
    for t in targets:
        idx = getattr(t, "index", 0)
        raw_label = getattr(t, "label", None) or getattr(t, "title", None) or getattr(t, "identifier", None) or getattr(t, "role", "") or ""
        label = re.sub(r"\s+", " ", str(raw_label)).strip()
        line = f"[{idx}] {label}"
        dumps.append(line[:60])
    candidates_str = "\n".join(dumps)

    return f"""You are a universal UI element selector for macOS applications. Given the user request and the enumerated candidate UI elements, semantically reason which element best matches the user's intent.

User Request: "{utterance.strip()}"

Candidate Elements:
{candidates_str}

INSTRUCTIONS:
- Perform fuzzy semantic matching between the user's request and the candidate element titles, labels, or identifiers.
- Ignore minor variations in prepositions, articles (e.g., "a", "the", "an"), or action verb prefixes (e.g., "click", "select", "press", "hit", "tap").
- For example:
  - "a picture" or "take photo" matches a button titled "Take Photo".
  - "new tab" or "open tab" matches a button titled "New Tab" or identifier "add-tab-button".
  - "german university" matches a link titled "German University".

CONSTRAINTS:
- Output MUST be strictly either a single integer index (e.g., 5) of the matching element or the word NONE.
- Do NOT output coordinates, conversational text, markdown formatting, explanations, or JSON blocks.
- Output ONLY the single integer index or NONE."""


def filter_candidate_targets(targets: Sequence[Any], max_candidates: Optional[int] = 40) -> List[Any]:
    """
    Filters out redundant or empty nodes (elements where both title/label and identifier are empty,
    or non-interactive background roles) and optionally caps candidate list at max_candidates (default 40).
    """
    non_interactive_roles = {
        "AXGroup", "AXScrollArea", "AXLayoutArea", "AXSplitGroup", "AXUnknown",
        "AXWindow", "AXApplication", "AXList", "AXOutline", "AXGenericElement"
    }
    filtered = []
    for t in targets:
        if getattr(t, "enabled", True) is False:
            continue

        label = (getattr(t, "label", None) or getattr(t, "title", None) or "").strip()
        identifier = (getattr(t, "identifier", None) or "").strip()
        role = str(getattr(t, "role", ""))
        capabilities = getattr(t, "capabilities", ()) or getattr(t, "actions", ()) or ()
        value = getattr(t, "value_summary", None) or getattr(t, "value", None)

        # Filter out empty nodes without label, identifier, value, or capabilities
        if not label and not identifier and not value and not capabilities:
            continue

        # Filter out non-interactive background roles without actionable capabilities or title/id
        if role in non_interactive_roles and not capabilities and not label and not identifier:
            continue

        filtered.append(t)
        if max_candidates is not None and len(filtered) >= max_candidates:
            break

    return filtered


def llm_select_target_index(
    utterance: str,
    targets: Sequence[Any],
    llm_transport: Optional[Callable[[str], str]] = None
) -> Optional[int]:
    """
    Semantic LLM UI target selection layer.
    Strips generic action verb prefixes (e.g., 'click', 'select', 'press', 'hit', 'tap') from the utterance.
    Applies query-aware keyword ranking to prioritize relevant AX elements (even deep web targets) before
    capping at 40 candidates to avoid 503 API overloads.
    Passes cleaned request and prioritized candidates to the LLM with 10s execution timeout protection.
    Parses strictly constrained LLM response: single integer index or NONE.
    """
    if not targets:
        return None

    valid_indices = {getattr(t, "index", i) for i, t in enumerate(targets)}

    # Strip generic action verb prefixes (e.g., 'click', 'select', 'press', 'hit', 'tap')
    clean_target = re.sub(r"^\s*(?:click|select|press|hit|tap)\s+(?:on\s+)?", "", utterance, flags=re.I).strip()
    target_query = clean_target if clean_target else utterance

    # 1. Filter out redundant/empty background nodes without capping prematurely
    all_filtered = filter_candidate_targets(targets, max_candidates=None)
    if not all_filtered:
        all_filtered = list(targets)

    # 2. Query-Aware Candidate Ranking Heuristic
    stopwords = {"a", "an", "the", "on", "in", "to", "at", "for", "of", "with", "and"}
    keywords = [w.lower() for w in re.findall(r"\w+", target_query) if w.lower() not in stopwords]

    def rank_score(t: Any) -> int:
        if not keywords:
            return 0
        label = (getattr(t, "label", None) or getattr(t, "title", None) or "").lower()
        identifier = (getattr(t, "identifier", None) or "").lower()
        text = f"{label} {identifier}"
        score = 0
        for kw in keywords:
            if kw in text:
                score += 1
        return score

    # Sort descending by keyword rank score (stable sort preserves original order among equal ranks)
    ranked_targets = sorted(all_filtered, key=rank_score, reverse=True)

    # 3. Cap candidate list at 40 items maximum
    filtered_targets = ranked_targets[:40]

    prompt = build_llm_selector_prompt(target_query, filtered_targets)

    raw_response = None
    if llm_transport is not None:
        try:
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(llm_transport, prompt)
                raw_response = future.result(timeout=10.0)
        except concurrent.futures.TimeoutError:
            logger.warning("LLM target selection transport timed out after 10s; falling back to local grounder.")
        except Exception as e:
            logger.warning("LLM target selection transport failed: %s", e)

    if not raw_response:
        # Fallback to local semantic grounder / concept reasoning
        from services.computer_control.semantic_grounder import SemanticGroundingInput, get_default_grounder
        g_input = SemanticGroundingInput(
            utterance=target_query,
            target_spec={"utterance": target_query},
            candidates=filtered_targets
        )
        g_output = get_default_grounder().ground(g_input)
        if g_output.status == "RESOLVED" and g_output.target_index in valid_indices:
            return g_output.target_index
        return None

    # Parse strict integer index or NONE
    text = raw_response.strip()
    text = re.sub(r"^```(?:text|json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text).strip()

    if text.upper() == "NONE":
        return None

    m = re.search(r"^\s*(\d+)\s*$", text)
    if m:
        idx = int(m.group(1))
        if idx in valid_indices:
            return idx

    return None


class UniversalActionSelector(ChooserProvider):
    """
    Constrained universal action selector fallback.
    Receives only bounded ChooserInput. Chooses exactly ONE advertised target + capability,
    returns ASK for ambiguous targets, or BLOCKED/CANNOT_PROCEED if no candidate fits.
    """

    def __init__(self, llm_provider: Optional[ChooserProvider] = None, llm_transport: Optional[Callable[[str], str]] = None):
        self.llm_provider = llm_provider
        if llm_transport is None:
            try:
                from services.llm_client import call_llm
                llm_transport = call_llm
            except Exception:
                pass
        self.llm_transport = llm_transport

    def choose(self, chooser_input: ChooserInput) -> Any:
        print(f"5 {get_active_raw_command() or chooser_input.utterance}", flush=True)
        if self.llm_provider is not None:
            try:
                res = self.llm_provider.choose(chooser_input)
                if res is not None:
                    return res
            except Exception:
                pass

        return self.select_candidate(chooser_input)

    def select_candidate(self, chooser_input: ChooserInput) -> Union[Dict[str, Any], AskDecision, BlockedDecision]:
        utterance = chooser_input.utterance.strip()
        norm_utt = normalize(utterance)
        targets = [t for t in chooser_input.targets if t.enabled is not False]

        if not targets:
            return BlockedDecision(reason="CANNOT_PROCEED")

        # 1. Unsupported Action Request Check
        unsupported_action_words = {
            "hover", "right-click", "right click", "drag", "double-click",
            "double click", "triple click"
        }
        for u_word in unsupported_action_words:
            if u_word in norm_utt:
                return BlockedDecision(reason="CANNOT_PROCEED")

        # 2. Text Typing / Insertion Intent
        text_payload, text_span = self._extract_text_payload(utterance)
        if text_payload and text_span:
            text_targets = [
                t for t in targets
                if t.role in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox")
                or "type" in t.capabilities or "replace" in t.capabilities
            ]
            if len(text_targets) == 1:
                t = text_targets[0]
                cap = "type" if "type" in t.capabilities else ("replace" if "replace" in t.capabilities else "type")
                return {
                    "status": "ACTION",
                    "target_index": t.index,
                    "capability": cap,
                    "args": {"text_span": list(text_span)},
                    "text_content": text_payload,
                    "obs_id": chooser_input.obs_id,
                }
            elif len(text_targets) > 1:
                matched = [
                    t for t in text_targets
                    if (t.label and normalize(t.label) in norm_utt)
                    or (t.identifier and normalize(t.identifier) in norm_utt)
                ]
                if len(matched) == 1:
                    t = matched[0]
                    cap = "type" if "type" in t.capabilities else "type"
                    return {
                        "status": "ACTION",
                        "target_index": t.index,
                        "capability": cap,
                        "args": {"text_span": list(text_span)},
                        "text_content": text_payload,
                        "obs_id": chooser_input.obs_id,
                    }
                elif len(matched) > 1 or len(text_targets) > 1:
                    cands = tuple(t.index for t in (matched or text_targets))
                    return AskDecision(question="Which text field would you like to use?", reason="AMBIGUOUS_TARGET", candidates=cands)

        # 3. Actionable Controls Semantic LLM Selection
        chosen_idx = llm_select_target_index(utterance, targets, llm_transport=getattr(self, 'llm_transport', None))
        if chosen_idx is not None:
            target_map = {getattr(t, "index", i): t for i, t in enumerate(targets)}
            best_target = target_map.get(chosen_idx)
            if best_target:
                best_cap = None
                for cap in getattr(best_target, "capabilities", ()) or getattr(best_target, "actions", ()):
                    c_low = cap.lower()
                    if c_low in ("press", "toggle", "type", "replace", "select", "scroll", "close", "minimize"):
                        best_cap = cap
                        break
                if not best_cap and getattr(best_target, "capabilities", None):
                    best_cap = best_target.capabilities[0]
                best_cap = best_cap or "press"

                return {
                    "status": "ACTION",
                    "target_index": best_target.index,
                    "capability": best_cap,
                    "obs_id": chooser_input.obs_id,
                }

        return AskDecision(
            question="I can't find a control matching your request. What would you like me to do?",
            reason="UNRECOGNIZED_REQUEST"
        )

    def _extract_text_payload(self, utterance: str) -> Tuple[Optional[str], Optional[Tuple[int, int]]]:
        import re
        patterns = [
            r"^\s*(?:put|type|write|enter|insert)\s+[\"']?(.*?)[\"']?\s+(?:into|in|to)\s+(?:the\s+)?.*$",
            r"^\s*(?:put|type|write|enter|insert)\s+[\"']?(.*?)[\"']?\s*$",
        ]
        for pat in patterns:
            m = re.match(pat, utterance, re.IGNORECASE)
            if m:
                text = m.group(1).strip()
                if text:
                    start = utterance.find(text)
                    if start != -1:
                        end = start + len(text)
                        return text, (start, end)
        return None, None

    def _score_target(self, target: TargetSummary, norm_utt: str, orig_utt: str) -> Tuple[int, Optional[str]]:
        score = 0
        label_norm = normalize(target.label or "")
        ident_norm = normalize(target.identifier or "")

        concepts = {
            ("add", "plus", "+", "adds", "adding"): ["+", "add", "plus"],
            ("subtract", "minus", "-", "subtracts", "subtracting"): ["-", "subtract", "minus"],
            ("multiply", "times", "*", "x", "multiplies", "multiplying"): ["*", "x", "multiply", "times"],
            ("divide", "slash", "/", "divides", "dividing"): ["/", "divide", "slash"],
            ("equal", "equals", "result", "="): ["=", "equal", "equals"],
            ("clear", "reset", "c", "ac"): ["c", "ac", "clear"],
        }

        matched_concept = False
        for trigger_words, target_equivalents in concepts.items():
            if any(w in norm_utt for w in trigger_words):
                if any(eq == label_norm or eq == ident_norm for eq in target_equivalents):
                    score += 50
                    matched_concept = True

        if not matched_concept and label_norm and label_norm in norm_utt:
            score += 30
        if not matched_concept and ident_norm and ident_norm in norm_utt:
            score += 20

        if score == 0:
            return 0, None

        best_cap = None
        for cap in target.capabilities:
            c_low = cap.lower()
            if c_low in ("press", "toggle", "type", "replace", "select", "scroll", "close", "minimize"):
                best_cap = cap
                break

        if not best_cap and target.capabilities:
            best_cap = target.capabilities[0]

        return score, best_cap

    def _apply_ordinal_filter(
        self, matches: List[Tuple[int, TargetSummary, str]], norm_utt: str
    ) -> List[Tuple[int, TargetSummary, str]]:
        ordinals = [
            ("first", 0), ("1st", 0),
            ("second", 1), ("2nd", 1),
            ("third", 2), ("3rd", 2),
            ("fourth", 3), ("4th", 3),
        ]
        for ord_word, idx in ordinals:
            if ord_word in norm_utt:
                if idx < len(matches):
                    return [matches[idx]]
        return matches
