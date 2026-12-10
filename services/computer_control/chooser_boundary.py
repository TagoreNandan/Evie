"""
Chooser boundary (docs/07_Computer_Control.md Section 13; CC-1a Step 7) - pure.

    utterance + fresh Observation
        -> ChooserInput (bounded summary; screen text is data)
        -> deterministic fast path            (always first)
        -> provider.choose(input)             (ONLY on NO_MATCH, and only if one is configured - none in CC-1a)
        -> strict validation                  (schema + chooser op allowlist + observation/obs_id + text span)
        -> deterministic hardening            (hardening.py: freshness, grammar precedence, ambiguity, exact text)
        -> ONE ChooserOutcome                 (ACTION / DONE / BLOCKED / ASK, or STOP)
        -> orchestrator/session, whose code-owned gate still decides

The boundary produces data only. It has no access to the worker, executor, AX, subprocesses, files
or network; a provider sees only the ChooserInput. Anything invalid fails closed to BLOCKED; anything
unrecognised with no provider fails closed to ASK.
"""

from typing import Any, List, Literal, Optional, Sequence, Tuple, Union

from pydantic import Field

from services.computer_control.chooser import (
    CHOOSER_OPS,
    AppRef,
    AskDecision,
    BlockedDecision,
    ChooserInput,
    ChooserProvider,
    ChooserValidation,
    DoneDecision,
    RecentAction,
    ValidatedAction,
    build_input,
    validate_decision,
)
from services.computer_control.fast_path import fast_path
from services.computer_control.hardening import Assessment, harden
from services.computer_control.models import Observation, Op, _Strict, normalize_voice_transcript

Decision = Union[ValidatedAction, DoneDecision, BlockedDecision, AskDecision]


class ChooserOutcome(_Strict):
    source: Literal["fast_path", "provider", "boundary"]
    stop: bool = False                                  # session-level cancellation (not an action)
    decision: Optional[Decision] = None
    rule: Optional[str] = Field(None, max_length=32)
    error: Optional[str] = Field(None, max_length=200)  # why an output was rejected (then decision is BLOCKED)
    assessment: Optional[Assessment] = None            # what hardening concluded about the chooser's own output
    findings: Tuple[str, ...] = ()

    def as_decision(self) -> Optional[dict]:
        """Raw form for ComputerControlSession.propose (which validates and gates again)."""
        if self.decision is None:
            return None
        if isinstance(self.decision, ValidatedAction):
            return self.decision.as_decision()
        return self.decision.model_dump(mode="json")


def _check_input(chooser_input: ChooserInput, observation: Observation) -> Optional[str]:
    if chooser_input.obs_id != observation.obs_id:
        return "INPUT_OBSERVATION_MISMATCH"
    return None


def validate_output(raw: Any, chooser_input: ChooserInput, observation: Observation,
                    require_obs_id: bool = True,
                    installed_apps: Sequence[AppRef] = ()) -> ChooserValidation:
    """Strict validation of ANY chooser output (fast path or provider). Never executes anything."""
    mismatch = _check_input(chooser_input, observation)
    if mismatch:
        return ChooserValidation(ok=False, error=mismatch)
    checked = validate_decision(raw, utterance=chooser_input.utterance, observation=observation, installed_apps=installed_apps)
    if not checked.ok or not isinstance(checked.decision, ValidatedAction):
        return checked
    action = checked.decision
    menu_command = action.op is Op.MENU_ITEM_SELECT and action.menu_index is not None     # DECISIONS.md #75b
    if action.op not in CHOOSER_OPS and not menu_command:
        return ChooserValidation(ok=False, error=f"UNSUPPORTED_OPERATION: {action.op.value}")
    if menu_command and (require_obs_id and action.obs_id is None):
        return ChooserValidation(ok=False, error="OBS_ID_REQUIRED_FOR_TARGET")
    if action.target_index is not None:
        if require_obs_id and action.obs_id is None:
            return ChooserValidation(ok=False, error="OBS_ID_REQUIRED_FOR_TARGET")
        if observation.targets[action.target_index].obs_id != observation.obs_id:
            return ChooserValidation(ok=False, error="TARGET_NOT_IN_OBSERVATION")
    return checked


def validate_provider_output(raw: Any, chooser_input: ChooserInput, observation: Observation,
                             installed_apps: Sequence[AppRef] = ()) -> ChooserValidation:
    """Provider outputs must name the observation any target index refers to."""
    return validate_output(raw, chooser_input, observation, require_obs_id=True, installed_apps=installed_apps)


def _blocked(source: str, error: str, rule: Optional[str] = None) -> ChooserOutcome:
    return ChooserOutcome(source=source, rule=rule, error=error[:200],
                          decision=BlockedDecision(reason=f"INVALID_CHOOSER_OUTPUT: {error}"[:200]))


def _hardened(source: str, chooser_input: ChooserInput, decision, rule: Optional[str] = None,
              installed_apps: Sequence[AppRef] = (), observation: Optional[Observation] = None) -> ChooserOutcome:
    h = harden(chooser_input, decision, installed_apps, observation=observation)
    if h.outcome == "REJECTED":
        out = _blocked(source, ",".join(h.findings) or "REJECTED", rule)
        return out.model_copy(update={"assessment": h.assessment, "findings": h.findings})
    return ChooserOutcome(source=source, decision=h.decision, rule=rule, assessment=h.assessment, findings=h.findings)


def _checked(source: str, raw: Any, chooser_input: ChooserInput, observation: Observation,
             rule: Optional[str], installed_apps: Sequence[AppRef] = ()) -> ChooserOutcome:
    checked = validate_output(raw, chooser_input, observation, installed_apps=installed_apps)
    if not checked.ok:
        return _blocked(source, checked.error or "INVALID", rule)
    return _hardened(source, chooser_input, checked.decision, rule, installed_apps, observation=observation)


def extract_steps(utterance: str) -> List[str]:
    import re
    if not utterance:
        return []

    lowered = utterance.lower()
    # Check for explicit done / stop phrases first
    if lowered.strip() in ("done", "that's all", "i'm done.", "stop", "cancel that", "never mind"):
        return [utterance]

    # Type / write / enter / insert commands take the rest of the utterance as text payload
    if any(lowered.startswith(prefix) for prefix in ("type ", "write ", "enter ", "insert ", "put ")):
        return [utterance]

    # Switch app commands with 'and then' (e.g. 'switch to Finder and then Safari')
    if lowered.startswith("switch ") or lowered.startswith("switch to "):
        return [utterance]

    # DECISIONS.md #74: in a click/tap command a comma is a pause inside the target ("click tab, overview"), not a step
    # break, unless the next part starts with its own click verb. Digit/operator lists keep the split below.
    if "," in utterance and re.match(r"^\s*(?:click|tap|select|press)\b", lowered) and not \
            re.search(r";|\b(?:and\s+)?then\b", lowered):
        pieces = [p.strip() for p in re.split(r",\s*", utterance) if p.strip()]
        keys = {"plus", "add", "minus", "subtract", "multiply", "times", "divide", "slash", "equals", "equal", "zero",
                "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "+", "-", "*", "/", "="}
        if not all(all(w.lower() in keys or w.isdigit() for w in re.sub(r"^\s*(?:press|click|tap)\s+", "", p,
                                                                         flags=re.I).split()) for p in pieces):
            steps = [p.strip() for p in re.split(r",\s*(?=(?:click|tap|select|press)\b)", utterance, flags=re.I)]
            return [s for s in steps if s]

    # 1. Split on commas, semicolons, or 'then' / 'and then'
    if "," in utterance or ";" in utterance or re.search(r"\b(?:and\s+)?then\b", utterance, re.IGNORECASE):
        raw_parts = re.split(r",\s*|\s+(?:and\s+)?then\s+|;\s*", utterance, flags=re.IGNORECASE)
        parts = []
        for p in raw_parts:
            cleaned = re.sub(r"^\s*(?:and\s+)?(?:then\s+)?", "", p, flags=re.IGNORECASE)
            if cleaned.strip():
                parts.append(cleaned.strip())
        if len(parts) > 1:
            return parts

    # 2. Sequence of digit / operator tokens: e.g. "press 2 plus 2", "add 2 plus 2", "press 7 times 8"
    m = re.search(r"^\s*(?:press|click|tap|add)?\s*(.+)$", utterance, re.IGNORECASE)
    if m:
        rest = m.group(1).strip()
        tokens = rest.split()
        symbol_tokens = {"plus", "add", "+", "minus", "subtract", "-", "multiply", "times", "*", "x", "divide", "slash", "/", "equals", "=", "equal"}
        digit_words = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
        filler = {"the", "button", "control", "key", "item"}
        content_tokens = [t for t in tokens if t.lower() not in ("press", "click", "tap") and t.lower() not in filler]
        if len(content_tokens) >= 3 and all(t.lower() in symbol_tokens or t.lower() in digit_words or t.isdigit() for t in content_tokens):
            formatted = []
            for t in content_tokens:
                formatted.append(f"press {t}")
            if len(formatted) > 1:
                return formatted

    return [utterance]


def choose(utterance: str, observation: Observation, *, allowed_apps: Sequence[str] = (),
           recent: Sequence[RecentAction] = (), step: int = 1, budget_remaining: int = 0,
           provider: Optional[ChooserProvider] = None, installed_apps: Sequence[AppRef] = ()) -> ChooserOutcome:
    """Exactly one validated outcome for this utterance against THIS observation."""
    print("5 CHOOSE", flush=True)
    _, norm = normalize_voice_transcript(utterance)
    effective_utterance = norm if norm else utterance
    steps = extract_steps(effective_utterance)
    successful_steps = [r for r in recent if r.status == "SUCCESS"]
    if len(successful_steps) >= len(steps):
        chooser_input = build_input(effective_utterance, observation, recent, step, budget_remaining, allowed_apps)
        return _checked("fast_path", {"status": "DONE"}, chooser_input, observation, "multi_step_done")

    current_sub_utterance = steps[len(successful_steps)]
    chooser_input = build_input(current_sub_utterance, observation, recent, step, budget_remaining, allowed_apps)
    fast = fast_path(chooser_input, installed_apps, observation=observation)
    if fast.kind == "STOP":
        return ChooserOutcome(source="fast_path", stop=True, rule=fast.rule)
    if fast.kind == "DECISION":
        return _checked("fast_path", fast.decision, chooser_input, observation, fast.rule, installed_apps)
    if provider is None:
        from services.computer_control.selector import UniversalActionSelector
        provider = UniversalActionSelector()
    try:
        raw = provider.choose(chooser_input)
    except Exception as e:                                # a provider failure is never an action
        return _blocked("provider", f"PROVIDER_ERROR: {type(e).__name__}")
    checked = validate_provider_output(raw, chooser_input, observation)
    if not checked.ok:
        return _blocked("provider", checked.error or "INVALID")
    return _proposal_only(_hardened("provider", chooser_input, checked.decision, observation=observation),
                          chooser_input)


def _proposal_only(outcome: ChooserOutcome, chooser_input: ChooserInput) -> ChooserOutcome:
    """DECISIONS.md #76: a provider never acts. A click it picked becomes "Did you mean <label>?" (CONFIRM_TARGET, acted
    on only after a push-to-talk "yes", #50); any other action is refused (PROVIDER_PROPOSE_ONLY)."""
    d = outcome.decision
    if not isinstance(d, ValidatedAction):
        return outcome
    t = chooser_input.targets[d.target_index] if d.target_index is not None else None
    if d.op in (Op.CLICK_ELEMENT, Op.PRESS) and t is not None and t.label and Op.CLICK_ELEMENT.value in t.ops:
        ask = AskDecision(question=f"Did you mean {t.label}?", reason="CONFIRM_TARGET", candidates=(t.index,))
        return outcome.model_copy(update={"decision": ask})
    return outcome.model_copy(update={"decision": BlockedDecision(reason="PROVIDER_PROPOSE_ONLY")})


class FastPathChooser:
    """
    The session chooser in CC-1a Step 11: deterministic grammar + universal multi-step sequencing.
    """
    name = "fast_path"

    def choose(self, utterance: str, observation: Observation, *, recent: Sequence[RecentAction] = (),
               step: int = 1, allowed_apps: Sequence[str] = (), installed_apps: Sequence[AppRef] = ()) -> ChooserOutcome:
        return choose(utterance, observation, allowed_apps=allowed_apps, recent=recent, step=step, provider=None, installed_apps=installed_apps)
