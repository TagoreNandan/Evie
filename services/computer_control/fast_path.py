"""
Deterministic fast path (docs/07_Computer_Control.md Section 13.2; CC-1a Step 7).

Pure and provider-independent: a small, explicit grammar over the user's utterance plus the bounded
ChooserInput summary. No OS access, no LLM, no fuzzy matching, no randomness, no hidden state. It
returns STOP (session-level cancel), a raw chooser-format DECISION (validated by the chooser boundary
exactly like a provider's output), or NO_MATCH. It never judges safety - the session's gate does.

Grammar (case-insensitive; evaluated in this order):
  stop       "stop" | "stop it" | "cancel" | "cancel that" | "abort" | "never mind"      -> STOP
  done       "done" | "all done" | "that's all" | "that is all" | "i'm done" | "finished" -> DONE (a claim)
  set_text   ("type" | "write" | "enter") <text>   -> text = utterance[start:end], EXACT
             (the command word and the whitespace after it are the prefix; nothing else is trimmed)
  press      [press|click|tap [on] [the]] ("align left" | "align center" | "align right" | "fully justify")
             [button]   -> only the validated TextEdit alignment segments, unique in the observation
  click      ("click"|"tap"|"press"|"select") [on] [the] <label> [button|link|tab|...] -> click_element on the ONE
             observed control whose visible label is exactly <label> (validated control classes, never secure or
             disabled); pronoun -> ASK; several -> ASK; none -> BLOCKED; double-click -> BLOCKED
  select all "select all|everything|all text" -> select_text of the whole focused text element
  copy       "copy" [it|this|that|the selection|...]            -> copy_selection (the worker checks the selection)
  paste      "paste" [it|here|the clipboard|...]                -> paste_clipboard into the focused text element
  scroll     "scroll" [a little|a bit|slightly|a lot] (up|down) [a little|...]   -> bounded amount
  activate   "switch to X" | "go to X" | "open X" | "activate X" | "bring X forward|to the front"
             -> activate_app of an ALREADY-RUNNING app (never a launch)
  blocked    close, quit, delete, send, run, launch, search, go back, ... -> BLOCKED (not enabled)
  otherwise  NO_MATCH (the boundary turns this into ASK when no provider is configured)
"""

import difflib
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional, Sequence, Tuple, get_args

logger = logging.getLogger(__name__)

from pydantic import Field

from services import debug_transcripts
from services.computer_control.actions import target_class_validated
from services.computer_control.chooser import AppRef, ChooserInput
from services.computer_control.models import (
    APP_ALIASES,
    VENDOR_WORDS,
    WINDOW_NOUNS,
    AppIdentity,
    Observation,
    ObservedTarget,
    Op,
    PressKeyName,
    ResolutionMethod,
    Sensitivity,
    SettleInfo,
    SettleStatus,
    _Strict,
    identifier_words,
    normalize,
    normalize_semantic_label,
)
from services.computer_control.resolver import TargetSpec, resolve

FastPathKind = Literal["STOP", "DECISION", "NO_MATCH"]

STOP_PHRASES = frozenset({"stop", "stop it", "stop now", "cancel", "cancel that", "abort", "never mind", "nevermind"})
DONE_PHRASES = frozenset({"done", "all done", "that's all", "that is all", "i'm done", "im done", "finished"})
PRONOUNS = frozenset({"it", "that", "this", "them", "there", "here", "these", "those", "one"})
ALIGNMENT_LABELS = ("align left", "align center", "align right", "fully justify")
# Explicit, closed aliases only: the shared table in models (also used by the allowed-app scope). No fuzzy matching.
SMALL_SCROLL, DEFAULT_SCROLL = 0.1, 0.25             # 0.25 = the validated bound (ScrollArgs max)

_ORDINAL_WORDS = {
    "first": 0, "1st": 0,
    "second": 1, "2nd": 1,
    "third": 2, "3rd": 2,
    "fourth": 3, "4th": 3,
    "fifth": 4, "5th": 4,
    "sixth": 5, "6th": 5,
    "seventh": 6, "7th": 6,
    "eighth": 7, "8th": 7,
    "ninth": 8, "9th": 8,
    "tenth": 9, "10th": 9,
}

_RELATION_PATTERN = re.compile(
    r"^(?:(?P<target_label>.*?)\s+)?\b(?P<rel>next to|under|below|above|left of|right of)\s+(?P<anchor_label>.*)$",
    re.I
)

_ORDINAL_PATTERN = re.compile(
    r"^(?:the\s+)?(?P<ord>first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|seventh|7th|eighth|8th|ninth|9th|tenth|10th)(?:\s+(?P<noun>.*))?$",
    re.I
)


def extract_target_spec(obs_id: str, utterance_rest: str) -> TargetSpec:
    """
    Command-shape target specification extractor for FastPath.
    Extracts label, ordinal, or spatial relationship from utterance rest and returns a TargetSpec.
    FastPath does NOT resolve targets; resolver.py is the single target-resolution authority.
    """
    raw = utterance_rest.strip().rstrip(".!? ")
    raw = re.sub(r"^on\s+", "", raw, flags=re.I).strip()
    raw_no_the = re.sub(r"^the\s+", "", raw, flags=re.I).strip()

    # 1. Spatial/relational targets (e.g. "button next to Save", "under Cancel", "next to Save")
    m_rel = _RELATION_PATTERN.match(raw_no_the)
    if m_rel:
        rel_str = m_rel.group("rel").lower().replace(" ", "_")
        anchor = m_rel.group("anchor_label").strip()
        anchor = re.sub(r"^the\s+", "", anchor, flags=re.I)
        anchor = re.sub(r"\s+(?:button|link|tab|icon|control|key|item|option)$", "", anchor, flags=re.I).strip()

        target_part = m_rel.group("target_label")
        target_lbl = None
        index = None
        if target_part:
            target_clean = re.sub(r"^(?:the\s+)?", "", target_part.strip(), flags=re.I)
            m_ord = _ORDINAL_PATTERN.match(target_clean)
            if m_ord:
                index = _ORDINAL_WORDS[m_ord.group("ord").lower()]
                noun = m_ord.group("noun")
                if noun:
                    noun_clean = re.sub(r"^(?:button|link|tab|checkbox|check\s+box|radio\s+button|menu\s+item|option|item)$", "", noun.strip(), flags=re.I).strip()
                    if noun_clean:
                        target_lbl = noun_clean
            else:
                t_clean = re.sub(r"^(?:button|link|tab|checkbox|check\s+box|radio\s+button|menu\s+item|option|item)$", "", target_clean, flags=re.I).strip()
                if t_clean:
                    target_lbl = t_clean

        return TargetSpec(
            obs_id=obs_id,
            relation=rel_str,
            anchor_label=anchor,
            label=target_lbl,
            index=index,
        )

    # 2. Ordinal targets (e.g. "second button", "1st item", "second")
    m_ord = _ORDINAL_PATTERN.match(raw_no_the)
    if m_ord:
        idx = _ORDINAL_WORDS[m_ord.group("ord").lower()]
        noun = m_ord.group("noun")
        label = None
        if noun:
            noun_clean = re.sub(r"^(?:button|link|tab|icon|control|key|item|option)$", "", noun.strip(), flags=re.I).strip()
            if noun_clean:
                label = noun_clean
        return TargetSpec(obs_id=obs_id, index=idx, label=label)

    # 3. Explicit label / semantic target
    label = _CONTROL_NOUNS.sub("", raw).strip()
    if not label:
        label = raw_no_the
    return TargetSpec(obs_id=obs_id, label=label)


def _observation_from_ci(ci: ChooserInput) -> Observation:
    targets = tuple(
        ObservedTarget(
            index=t.index,
            obs_id=ci.obs_id,
            role=t.role,
            subrole=t.subrole,
            label=t.label,
            identifier=t.identifier,
            enabled=t.enabled,
            focused=t.focused,
            selected=t.selected,
            value_summary=t.value_summary,
            window_index=t.window_index,
            capabilities=t.capabilities,
        )
        for t in ci.targets
    )
    return Observation(
        obs_id=ci.obs_id,
        taken_at=0.0,
        app=AppIdentity(bundle_id=ci.app.bundle_id, pid=0, name=ci.app.name),
        targets=targets,
        settle=SettleInfo(status=SettleStatus.SETTLED, elapsed_ms=0),
        fingerprint="ci_synthetic",
    )

# DECISIONS.md #40: the phrases of the removed shortcut bypass (gap G1). "undo" and "new tab" are members of the
# closed press_shortcut set and go through the gate like any action (MEDIUM risk: the gate refuses them, audited,
# until a ruling enables them); every other former shortcut is refused here with its own code. Nothing posts a key.
_FORMER_SHORTCUTS = tuple((re.compile(pattern + r"\s*[.!?]?\s*$", re.I), kind, value) for pattern, kind, value in (
    (r"^\s*undo(?:\s+(?:that|it))?", "ACTION", "Command+Z"),
    (r"^\s*(?:open\s+)?(?:a\s+)?new\s+tab", "ACTION", "Command+T"),     # "click new tab" clicks a control
    (r"^\s*cut(?:\s+(?:that|it|this))?", "BLOCKED", "CUT_NOT_ENABLED"),
    (r"^\s*(?:(?:switch|go)\s+(?:to\s+)?(?:the\s+)?)?(?:next|previous|prev)\s+tab|^\s*switch\s+tabs?", "BLOCKED",
     "TAB_SWITCH_NOT_ENABLED"),
    (r"^\s*(?:take\s+)?(?:a\s+)?screen\s*shot", "BLOCKED", "SCREENSHOT_NOT_ENABLED"),
    (r"^\s*(?:play|pause)(?:\s+(?:the\s+)?(?:video|music|song))?", "BLOCKED", "MEDIA_KEYS_NOT_BUILT"),
    (r"^\s*(?:fast\s+forward|skip\s+forward|rewind|full\s*screen)", "BLOCKED", "APP_SPECIFIC_SHORTCUT_REMOVED"),
))

BLOCKED_VERBS = {
    "delete": "DESTRUCTIVE_NOT_ENABLED", "remove": "DESTRUCTIVE_NOT_ENABLED", "erase": "DESTRUCTIVE_NOT_ENABLED",
    "trash": "DESTRUCTIVE_NOT_ENABLED", "send": "SENDING_NOT_ENABLED", "email": "SENDING_NOT_ENABLED",
    "message": "SENDING_NOT_ENABLED", "reply": "SENDING_NOT_ENABLED", "run": "COMMANDS_NOT_ENABLED",
    "execute": "COMMANDS_NOT_ENABLED", "launch": "LAUNCH_NOT_ENABLED", "install": "INSTALL_NOT_ENABLED",
    "uninstall": "INSTALL_NOT_ENABLED", "buy": "PURCHASE_NOT_ENABLED", "pay": "PURCHASE_NOT_ENABLED",
    "purchase": "PURCHASE_NOT_ENABLED", "download": "DOWNLOAD_NOT_ENABLED", "save": "SAVE_NOT_ENABLED",
    "rename": "FILES_NOT_ENABLED", "move": "FILES_NOT_ENABLED", "copy": "UNSUPPORTED_COPY_FORM",
    "paste": "UNSUPPORTED_PASTE_FORM", "drag": "DRAG_NOT_ENABLED", "search": "BROWSER_NOT_ENABLED",
    "navigate": "BROWSER_NOT_ENABLED", "reload": "BROWSER_NOT_ENABLED", "refresh": "BROWSER_NOT_ENABLED",
    "shutdown": "SYSTEM_NOT_ENABLED", "restart": "SYSTEM_NOT_ENABLED", "reboot": "SYSTEM_NOT_ENABLED",
    "print": "PRINT_NOT_ENABLED",
}

_END = r"\s*[.!?]?\s*$"
_TEXT = re.compile(r"^\s*(?P<verb>type|write|enter)(?:(?P<sep>\s+)(?P<text>\S.*))?\s*$", re.I | re.S)
_ALIGN = re.compile(r"^\s*(?:(?:press|click|tap)\s+(?:on\s+)?(?:the\s+)?)?"
                    r"(?P<label>align\s+left|align\s+center|align\s+right|fully\s+justify)(?:\s+button)?" + _END, re.I)
_CLICK = re.compile(r"^\s*(?P<verb>click|tap|press|select|double[- ]click)\b(?P<rest>.*)$", re.I | re.S)
_CONTROL_NOUNS = re.compile(r"\s+(?:button|link|tab|checkbox|check\s+box|radio\s+button|menu\s+item|option|item)$")
_COPY = re.compile(r"^\s*copy(?:\s+(?:it|this|that|selection|selected\s+text|the\s+selection|the\s+selected\s+text|"
                   r"the\s+text))?" + _END, re.I)
_SELECT_ALL = re.compile(r"^\s*select\s+(?:all|everything|all\s+(?:the\s+)?text)" + _END, re.I)
_PASTE = re.compile(r"^\s*paste(?:\s+(?:it|this|that|the\s+clipboard))?(?:\s+(?:here|in\s+here|there))?" + _END, re.I)
_SCROLL = re.compile(r"^\s*scroll\b(?P<rest>.*)$", re.I | re.S)
_SCROLL_FORM = re.compile(r"^\s*(?P<a1>a\s+little|a\s+bit|slightly|a\s+lot)?\s*(?P<dir>up|down|left|right)?\s*"
                          r"(?P<a2>a\s+little|a\s+bit|slightly|a\s+lot)?" + _END, re.I)
_ALIGN_PHRASE = re.compile(r"^\s*(?P<verb>center|left[- ]align|right[- ]align|justify)\s+(?:this\s+paragraph|it)"
                           + _END, re.I)
_ALIGN_PHRASE_LABEL = {"center": "align center", "left": "align left", "right": "align right", "justify": "fully justify"}
_ACTIVATE = (
    re.compile(r"^\s*(?:switch|change)\s+to\s+(?P<name>.*?)" + _END, re.I),
    re.compile(r"^\s*switch\s+back\s+to\s+(?P<name>.*?)" + _END, re.I),
    re.compile(r"^\s*go\s+to\s+(?P<name>.*?)" + _END, re.I),
    re.compile(r"^\s*open\s+(?P<name>.*?)" + _END, re.I),
    re.compile(r"^\s*activate\s+(?P<name>.*?)" + _END, re.I),
    re.compile(r"^\s*bring\s+(?P<name>.*?)\s+(?:forward|to\s+the\s+front|to\s+front)" + _END, re.I),
)
_QUIT_ALL = re.compile(r"^\s*(?:quit|close|exit|terminate)\s+(?:all|everything|all\s+apps|all\s+applications|all\s+windows)" + _END, re.I)
_CLOSE_WINDOW_PATTERN = re.compile(r"^\s*close\s+(?:(?:this|that|the|current)\s+)?(?:window|document|doc)" + _END, re.I)
# Keys (DECISIONS.md #10): "press"/"hit" + key name, a bare key name, or a new-line phrase. Bare "delete" stays a
# refused destructive verb, and "click <name>" stays a click so a button labelled "Enter" can still be pressed.
_KEY = re.compile(r"^\s*(?:(?:press|hit)\s+(?:the\s+)?(?P<verb_key>space\s*bar|space|enter|return|tab|escape|esc|delete|back\s*space|(?:left|right|up|down)(?:\s+arrow)?)|(?P<bare_key>space\s*bar|space|enter|return|tab|escape|esc|back\s*space|(?:left|right|up|down)\s+arrow))(?:\s+key)?" + _END, re.I)
_NEW_LINE = re.compile(r"^\s*(?:(?:go|move)\s+to\s+(?:the\s+)?next\s+line|next\s+line|new\s+line|line\s+break)" + _END, re.I)
_KEY_NAMES = {"space": "SPACE", "spacebar": "SPACE", "enter": "RETURN", "return": "RETURN", "tab": "TAB",
              "escape": "ESCAPE", "esc": "ESCAPE", "delete": "DELETE", "backspace": "DELETE",
              "left": "LEFT_ARROW", "right": "RIGHT_ARROW", "up": "UP_ARROW", "down": "DOWN_ARROW"}
VALIDATED_KEYS = frozenset(get_args(PressKeyName))      # widened only as each key is live-validated
_CLOSE_TAB_PATTERN = re.compile(r"^\s*close\s+(?:(?:this|that|the|current)\s+)?tab" + _END, re.I)
_QUIT_THIS_APP = re.compile(r"^\s*(?:quit|close)\s+(?:this\s+app|current\s+app|the\s+current\s+application|current\s+application|this\s+application)" + _END, re.I)
_QUIT_APP_PATTERN = re.compile(r"^\s*(?:quit|exit|terminate)\s+(?P<name>.*?)" + _END, re.I)
_CLOSE_APP_PATTERN = re.compile(r"^\s*close\s+(?P<name>.*?)" + _END, re.I)
# DECISIONS.md #69: "close [the|this|that|current] <1-3 words> window"
_CLOSE_NAMED_WINDOW = re.compile(r"^\s*close\s+(?:(?:this|that|the|current)\s+)?(?P<words>\S+(?:\s+\S+){0,2}?)\s+window"
                                 + _END, re.I)
_OPEN_BARE = re.compile(r"^\s*(?:open|switch\s+to|go\s+to|activate)" + _END, re.I)
_GO_NAV = re.compile(r"^\s*go\s+(?:back|forward)\b", re.I)


class FastPathResult(_Strict):
    kind: FastPathKind
    rule: Optional[str] = Field(None, max_length=32)
    decision: Optional[Dict[str, Any]] = None           # raw chooser-format decision (validated by the boundary)


def text_payload_span(utterance: str) -> Optional[Tuple[int, int]]:
    """
    The EXACT text a type/write/enter command carries, as [start, end) offsets into the utterance: everything
    after the command word and the whitespace after it - nothing else is trimmed or normalised. None when the
    utterance is not a text command with a payload. Single source of truth for the fast path and hardening.
    """
    m = _TEXT.match(utterance)
    if not m or m.group("text") is None:
        return None
    return (m.start("text"), len(utterance))


def _decision(rule: str, raw: Dict[str, Any]) -> FastPathResult:
    return FastPathResult(kind="DECISION", rule=rule, decision=raw)


def _ask(rule: str, reason: str, question: str, candidates: Sequence[int] = ()) -> FastPathResult:
    return _decision(rule, {"status": "ASK", "reason": reason, "question": question,
                            "candidates": list(candidates)[:10]})


def _blocked(rule: str, reason: str) -> FastPathResult:
    return _decision(rule, {"status": "BLOCKED", "reason": reason})


def _action(rule: str, ci: ChooserInput, op: Op, target: Optional[int] = None,
            args: Optional[Dict[str, Any]] = None) -> FastPathResult:
    raw: Dict[str, Any] = {"status": "ACTION", "op": op.value, "args": args or {}, "obs_id": ci.obs_id}
    if target is not None:
        raw["target_index"] = target
    return _decision(rule, raw)


def in_actionable_window(ci: ChooserInput, t) -> bool:
    """The gate runs target operations only in the app's main window (wrong-document guard), so a control in
    another window is never a candidate. A focused sheet (e.g. a save prompt) is modal over the main window, so
    while one is shown it is the ONLY actionable window (DECISIONS.md #12). When the observation reports no main
    window and no sheet, nothing is filtered."""
    sheets = {w.index for w in ci.windows if w.role == "AXSheet" and w.is_focused}
    actionable = sheets or {w.index for w in ci.windows if w.is_main}
    return not actionable or t.window_index in actionable


def _targets_for(ci: ChooserInput, op: Op):
    """Targets whose validated control class fits op; never secure, never explicitly disabled."""
    return [t for t in ci.targets if op.value in t.ops and not t.secure and t.enabled is not False
            and in_actionable_window(ci, t)]


_DIGIT_WORDS = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six",
                "7": "seven", "8": "eight", "9": "nine"}
# DECISIONS.md #24: a bare number after click/press names the digit ("click one" = the "1" control), never the
# pronoun "one" ("that one", "the one" stay references).
_BARE_NUMBER = re.compile(r"^\s*(?:on\s+)?(?:\d+|" + "|".join(_DIGIT_WORDS.values()) + r")[.!?]*\s*$", re.I)


# --- DECISIONS.md #50: propose-and-confirm for error-prone click targets ---
# A number is the most mis-heard click target (#39, #49), so a click on a single number word or digit, on a listed
# near-homophone of one, or on a name that matches nothing while one label is close, never acts: Evie asks "Did you
# mean X?" and only a "yes" said with push-to-talk clicks X (computer_control_router).
NUMBER_TOKENS = frozenset(_DIGIT_WORDS) | frozenset(_DIGIT_WORDS.values())
HOMOPHONES = {"for": "4", "to": "2", "fire": "5", "fine": "5", "ate": "8"}
CLOSE_LABEL_CUTOFF = 0.75


@dataclass(frozen=True)
class ClickProposal:
    index: int          # the target in THIS observation
    name: str           # its spacing-free control name; the confirmed click must find exactly this name again
    role: str
    display: str        # what Evie says: the control's label (never typed text)
    reason: str         # NUMBER_WORD | HOMOPHONE | CLOSE_LABEL


# DECISIONS.md #74: whisper puts commas/periods/hyphens at pauses inside a target ("Click tab, overview.", run 5;
# "Click, list, view.", #71). Between target words (at least one side a letter, so "1.5x" stays) they become a space.
_TARGET_PUNCTUATION = re.compile(r"(?:(?<=[^\W\d_])\s*[,.\-]+\s*(?=\w))|(?:(?<=\w)\s*[,.\-]+\s*(?=[^\W\d_]))")


def click_label(rest: str) -> str:
    """The control name a click utterance asks for ("on the OK button" -> "ok")."""
    rest = _TARGET_PUNCTUATION.sub(" ", rest)
    return _CONTROL_NOUNS.sub("", re.sub(r"^on\s+", "", _app_name(rest).rstrip(".!? "))).strip()


def _compared(label: str) -> str:
    return (spoken(label) or "").replace(" ", "").replace("-", "")      # #74: "wi fi" and "Wi-Fi" compare equal


def _name(t) -> str:
    return (control_name(t) or "").replace(" ", "").replace("-", "")


def click_proposal(ci: "ChooserInput", label: str) -> Optional[ClickProposal]:
    """The one control to propose for this click, or None (act or refuse as before). Pure."""
    word, wanted = label.strip().lower(), _compared(label)
    actionable = _targets_for(ci, Op.CLICK_ELEMENT)

    def propose(t, reason: str) -> ClickProposal:
        return ClickProposal(index=t.index, name=_name(t), role=t.role, display=t.label or control_name(t) or "",
                             reason=reason)

    exact = [t for t in actionable if wanted and _name(t) == wanted]
    if word in NUMBER_TOKENS:
        return propose(exact[0], "NUMBER_WORD") if len(exact) == 1 else None
    if word in HOMOPHONES and not [t for t in ci.targets if _name(t) == wanted]:
        hits = [t for t in actionable if _name(t) == HOMOPHONES[word]]
        return propose(hits[0], "HOMOPHONE") if len(hits) == 1 else None
    if not exact and wanted:
        names = sorted({_name(t) for t in actionable if _name(t)})
        close = difflib.get_close_matches(wanted, names, n=2, cutoff=CLOSE_LABEL_CUTOFF)
        if close and (len(close) == 1 or difflib.SequenceMatcher(None, wanted, close[0]).ratio() >
                      difflib.SequenceMatcher(None, wanted, close[1]).ratio()):
            hits = [t for t in actionable if _name(t) == close[0]]
            return propose(hits[0], "CLOSE_LABEL") if len(hits) == 1 else None
    return None


def proposal_for(utterance: str, ci: "ChooserInput") -> Optional[ClickProposal]:
    """The proposal fast_path would make for this click utterance against ci (the router keeps it pending)."""
    m = _CLICK.match(utterance)
    if not m or m.group("verb").lower().startswith("double"):
        return None
    return click_proposal(ci, click_label(m.group("rest")))


def control_name(t) -> Optional[str]:
    """The name a person would use for a control: its visible label; for an UNLABELLED control only, its
    accessibility identifier split into words ("AllClear" -> "all clear"). Digits are spelled out so "7" and
    "seven" compare equal. Exact comparison only - no fuzzy matching."""
    name = t.label or identifier_words(t.identifier)
    return spoken(name)


def spoken(text: Optional[str]) -> Optional[str]:
    return normalize_semantic_label(text)


def _log_unresolved_candidate_dump(obs: Optional[Observation], utterance: str, reason: str):
    targets = obs.targets if (obs and hasattr(obs, "targets")) else ()
    logger.warning("4 UNRESOLVED %s targets=%d", reason, len(targets))


def _unique_target(rule: str, ci: ChooserInput, op: Op, candidates, none_reason: str, question: str,
                   args: Optional[Dict[str, Any]] = None) -> FastPathResult:
    if len(candidates) == 1:
        return _action(rule, ci, op, candidates[0].index, args)
    if not candidates:
        return _blocked(rule, none_reason)
    return _ask(rule, "AMBIGUOUS_TARGET", question, [t.index for t in candidates])


def _focused_text_target(rule: str, ci: ChooserInput, op: Op, question: str,
                         args: Optional[Dict[str, Any]] = None) -> FastPathResult:
    """DECISIONS.md #61: paste, type and select all act only on the field that has the keyboard focus. A focused
    secure (password) field is refused outright; no other field is ever chosen in its place, and with no focused
    text field nothing is chosen (NO_TEXT_TARGET)."""
    if any(t.focused is True and t.secure for t in ci.targets):
        return _blocked(rule, "SECURE_FIELD")
    focused = [t for t in _targets_for(ci, op) if t.focused is True]
    return _unique_target(rule, ci, op, focused, "NO_TEXT_TARGET", question, args)


def _app_name(raw: str) -> str:
    name = normalize(raw) or ""
    name = re.sub(r"^the\s+", "", name)
    return re.sub(r"\s+(?:app|application)$", "", name)


def _clean_slug(text: Optional[str]) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", text).strip().casefold()
    return re.sub(r"[^a-z0-9]", "", cleaned)


def _matches_app(req_norm: str, req_slug: str, app: AppRef) -> bool:
    app_norm = normalize(app.name) or ""
    app_slug = _clean_slug(app.name)
    last_seg = app.bundle_id.split(".")[-1].casefold()
    last_slug = _clean_slug(last_seg)
    alias = APP_ALIASES.get(req_norm)
    if alias and app.bundle_id == alias:
        return True
    if req_norm and (req_norm == app_norm or req_norm == last_seg):
        return True
    if req_slug and (req_slug == app_slug or req_slug == last_slug):
        return True
    app_words = set(re.findall(r"[a-z0-9]+", app_norm))
    req_words = set(re.findall(r"[a-z0-9]+", req_norm))
    if req_words and req_words.issubset(app_words):
        return True
    return False


def unknown_app_question(raw_name: str, running: Sequence[AppRef], installed: Sequence[AppRef] = ()) -> str:
    """DECISIONS.md #11: an unknown app name gets up to two close installed/running app names to choose from."""
    names = {a.name.casefold(): a.name for a in [*running, *installed] if a.name}
    close = difflib.get_close_matches((_app_name(raw_name) or raw_name).casefold(), list(names), n=2, cutoff=0.6)
    if close:
        return f"I don't know an app called '{raw_name}'. Did you mean {' or '.join(names[c] for c in close)}?"[:200]
    return f"Which app do you mean by '{raw_name}'?"[:200]


def resolve_app(name: str, running: Sequence[AppRef], installed: Sequence[AppRef] = ()):
    """Dynamic resolution: exact or normalized name / slug / token match; unique; running or installed."""
    if not name:
        return "ASK", "APP_REQUIRED"
    if name in PRONOUNS or all(w in PRONOUNS for w in name.split()):
        return "ASK", "UNRESOLVED_REFERENCE"

    req_name = _app_name(name)
    if not req_name:
        return "ASK", "APP_REQUIRED"
    req_slug = _clean_slug(req_name)

    # 1. Match currently running apps
    running_matches = {a.bundle_id for a in running if _matches_app(req_name, req_slug, a)}
    if len(running_matches) == 1:
        return "OK", running_matches.pop()
    if len(running_matches) > 1:
        return "ASK", "AMBIGUOUS_APP"

    # 2. Match installed apps
    installed_matches = {a.bundle_id for a in installed if _matches_app(req_name, req_slug, a)}
    if len(installed_matches) == 1:
        return "OK", installed_matches.pop()
    if len(installed_matches) > 1:
        return "ASK", "AMBIGUOUS_APP"

    words = req_name.split()                     # DECISIONS.md #69: "Apple Mail" -> "Mail" (vendor word is data)
    if len(words) > 1 and words[0] in VENDOR_WORDS:
        return resolve_app(" ".join(words[1:]), running, installed)
    return "ASK", "UNKNOWN_APP"


# --- DECISIONS.md #69: near-miss app names ("quit Male" -> "Did you mean Mail?") ---
APP_NEAR_MISS_CUTOFF = 0.75                      # the #50 cut-off


def app_near_miss(name: str, candidates: Sequence[AppRef]) -> Optional[AppRef]:
    """The one app whose name is close to `name` (>= 0.75, strictly ahead of the runner-up), else None. Generic: names
    are compared spacing-free and lower-case; no per-app entries."""
    wanted = _clean_slug(_app_name(name) or name)
    if not wanted:
        return None
    by_slug: Dict[str, AppRef] = {}
    for app in candidates:
        slug = _clean_slug(app.name)
        if slug:
            by_slug.setdefault(slug, app)
    scored = sorted(((difflib.SequenceMatcher(None, wanted, slug).ratio(), slug) for slug in by_slug), reverse=True)
    if not scored or scored[0][0] < APP_NEAR_MISS_CUTOFF:
        return None
    if len(scored) > 1 and scored[1][0] >= scored[0][0]:
        return None
    return by_slug[scored[0][1]]


def app_proposal_for(utterance: str, running: Sequence[AppRef],
                     installed: Sequence[AppRef] = ()) -> Optional[Tuple[Op, AppRef]]:
    """(op, app) Evie would propose for an open/switch/activate/quit utterance whose app name does not resolve.
    Quit considers running apps only (owner, #69); open/switch/activate running and installed. Never "close"."""
    said = normalize(utterance) or ""
    m = _QUIT_APP_PATTERN.match(said)
    if m:
        name, op, pool = m.group("name"), Op.QUIT_APP, list(running)
    else:
        name, op, pool = None, Op.ACTIVATE_APP, list(running) + list(installed)
        for pattern in _ACTIVATE:
            ma = pattern.match(said)
            if ma:
                name = ma.group("name")
                break
    if not name or said.lower().startswith("go to"):
        return None
    if resolve_app(_app_name(name), running, installed if op is Op.ACTIVATE_APP else ())[1] != "UNKNOWN_APP":
        return None
    app = app_near_miss(name, pool)
    return (op, app) if app is not None else None


def fast_path(ci: ChooserInput, installed_apps: Sequence[AppRef] = (),
              observation: Optional[Observation] = None) -> FastPathResult:
    utterance = ci.utterance
    said = normalize(utterance) or ""
    bare = said.rstrip(".!? ")

    if bare in STOP_PHRASES:
        return FastPathResult(kind="STOP", rule="stop")
    if bare in DONE_PHRASES:
        return _decision("done", {"status": "DONE"})

    for pattern, kind, value in _FORMER_SHORTCUTS:             # DECISIONS.md #40 (closes gap G1)
        if pattern.match(utterance):
            if kind == "ACTION":
                return _action("shortcut", ci, Op.PRESS_SHORTCUT, args={"shortcut": value})
            return _blocked("shortcut", value)

    m = _KEY.match(utterance)
    if m or _NEW_LINE.match(utterance):
        spoken_key = re.sub(r"\s+", "", (m.group("verb_key") or m.group("bare_key")).lower()) if m else "return"
        key = _KEY_NAMES[re.sub(r"arrow$", "", spoken_key)]
        if key not in VALIDATED_KEYS:
            return _blocked("key", "KEY_NOT_VALIDATED")
        focused = [t for t in _targets_for(ci, Op.PRESS_KEY) if t.focused is True]     # keys go where the focus is
        return _unique_target("key", ci, Op.PRESS_KEY, focused, "NO_TEXT_TARGET",
                              "Which text field should get the key?", {"key": key})

    m = _TEXT.match(utterance)
    if m:
        if m.group("text") is None:
            return _ask("type", "TEXT_REQUIRED", "What should I type?")
        text_val = m.group("text")
        if re.search(r"\b(?:in|into|inside)\b", text_val, re.IGNORECASE):
            return FastPathResult(kind="NO_MATCH")
        span = list(text_payload_span(utterance))         # exact: nothing after the prefix is rewritten
        return _focused_text_target("type", ci, Op.SET_TEXT,
                                    "There is more than one text field here. Which one should I type into?",
                                    {"text_span": span, "mode": "insert_at_cursor"})

    m = _ALIGN.match(utterance)
    phrase = None if m else _ALIGN_PHRASE.match(utterance)
    if m or phrase:
        label = normalize(m.group("label")) if m else \
            _ALIGN_PHRASE_LABEL[re.split(r"[- ]", phrase.group("verb").lower())[0]]
        obs = observation or _observation_from_ci(ci)
        spec = TargetSpec(obs_id=obs.obs_id, label=label)
        outcome = resolve(obs, spec)
        if outcome.kind == "RESOLVED" and outcome.target is not None:
            t = outcome.target.target
            if in_actionable_window(ci, t) and target_class_validated(Op.PRESS, t):
                return _action("align", ci, Op.PRESS, t.index)
        if outcome.kind == "ASK" and outcome.reason != "TARGET_NOT_FOUND":
            return _ask("align", outcome.reason, "There is more than one matching alignment control. Which one?", candidates=outcome.candidates)
        return _blocked("align", "ALIGNMENT_CONTROL_NOT_AVAILABLE")

    if _SELECT_ALL.match(utterance):
        return _focused_text_target("select_all", ci, Op.SELECT_TEXT, "Which text should I select?",
                                    {"location": 0, "length": 100_000})

    m = _CLICK.match(utterance)
    if m:
        rest = _app_name(m.group("rest"))
        if not rest or (not _BARE_NUMBER.match(m.group("rest")) and all(w in PRONOUNS for w in rest.split())):
            debug_transcripts.record("click_target", said=m.group("rest").strip(), compared=None)
            return _ask("click", "UNRESOLVED_REFERENCE", "What should I click?")
        if m.group("verb").lower().startswith("double"):
            return _blocked("click", "DOUBLE_CLICK_NOT_ENABLED")
        label = click_label(rest)
        # Spacing-insensitive, still exact: "AllClear", "all clear" and "allclear" name the same control.
        wanted = _compared(label)
        named = [t for t in ci.targets if wanted and _name(t) == wanted]
        hits = [t for t in _targets_for(ci, Op.CLICK_ELEMENT) if t in named]
        debug_transcripts.record("click_target", said=label, compared=wanted,     # opt-in (DECISIONS.md #28)
                                 label_matches=len(named), actionable_matches=len(hits))
        proposal = click_proposal(ci, label)                 # DECISIONS.md #50: propose, never act, on these
        if proposal is not None:
            return _ask("click", "CONFIRM_TARGET", f"Did you mean {proposal.display}?", [proposal.index])
        if not hits and any(t.enabled is False for t in named):
            return _blocked("click", "CONTROL_DISABLED")
        return _unique_target("click", ci, Op.CLICK_ELEMENT, hits, "CONTROL_NOT_FOUND",
                              "More than one control has that name. Which one?")

    if _COPY.match(utterance):
        return _action("copy", ci, Op.COPY_SELECTION)
    if _PASTE.match(utterance):
        return _focused_text_target("paste", ci, Op.PASTE_CLIPBOARD, "Which field should I paste into?")

    m = _SCROLL.match(utterance)
    if m:
        rest = m.group("rest")
        if re.search(r"\d|pixel|\bpx\b|,", rest, re.I):
            return _blocked("scroll", "UNSUPPORTED_SCROLL_AMOUNT")
        form = _SCROLL_FORM.match(rest)
        if not form:
            return _ask("scroll", "SCROLL_FORM_NOT_UNDERSTOOD", "Should I scroll up or down?")
        direction = (form.group("dir") or "").lower()
        if not direction:
            return _ask("scroll", "DIRECTION_REQUIRED", "Should I scroll up or down?")
        if direction in ("left", "right"):
            return _blocked("scroll", "HORIZONTAL_SCROLL_NOT_ENABLED")
        size = normalize(form.group("a1") or form.group("a2") or "")
        amount = SMALL_SCROLL if size in ("a little", "a bit", "slightly") else DEFAULT_SCROLL
        return _unique_target("scroll", ci, Op.SCROLL, _targets_for(ci, Op.SCROLL), "NO_SCROLLABLE_AREA",
                              "There is more than one area I could scroll. Which one?",
                              {"direction": direction, "amount": amount})

    if _GO_NAV.match(utterance):
        return _blocked("navigate", "BROWSER_NOT_ENABLED")
    if _OPEN_BARE.match(utterance):
        return _ask("activate", "APP_REQUIRED", "Which app should I switch to?")
    for pattern in _ACTIVATE:
        m = pattern.match(utterance)
        if m:
            status, value = resolve_app(_app_name(m.group("name")), ci.running_apps, installed_apps)
            if status == "OK":
                return _action("activate", ci, Op.ACTIVATE_APP, args={"bundle_id": value})
            if status == "BLOCKED":
                return _blocked("activate", value)
            if value in ("UNRESOLVED_REFERENCE", "AMBIGUOUS_APP"):
                question = "More than one running app has that name. Which one do you mean?" if value == "AMBIGUOUS_APP" else "Which app do you mean?"
                return _ask("activate", value, question)
            if value == "UNKNOWN_APP":
                if utterance.lower().startswith("go to"):
                    return FastPathResult(kind="NO_MATCH")
                proposal = app_proposal_for(utterance, ci.running_apps, installed_apps)       # #69
                if proposal is not None:
                    return _ask("activate", "CONFIRM_APP", f"Did you mean {proposal[1].name}?")
                return _ask("activate", "UNKNOWN_APP", unknown_app_question(m.group("name"), ci.running_apps, installed_apps))
            return FastPathResult(kind="NO_MATCH")

    if _QUIT_ALL.match(utterance):
        return _ask("quit_all", "CONFIRMATION_REQUIRED", "Are you sure you want to quit all running applications?")

    if _QUIT_THIS_APP.match(utterance):
        if ci.frontmost and ci.frontmost.bundle_id:
            bid = ci.frontmost.bundle_id.lower()
            if "evie" in bid:
                return _blocked("quit_evie", "EVIE_SELF_PROTECTION")
            return _action("quit", ci, Op.QUIT_APP, args={"bundle_id": ci.frontmost.bundle_id})
        return _ask("quit", "APP_REQUIRED", "Which application should I quit?")

    if _CLOSE_WINDOW_PATTERN.match(utterance):
        return _action("close_window", ci, Op.CLOSE_WINDOW)
    if _CLOSE_TAB_PATTERN.match(utterance):                # closing a tab is not a validated mechanism (DECISIONS #11)
        return _blocked("close_tab", "TAB_CLOSE_NOT_ENABLED")
    m = _CLOSE_NAMED_WINDOW.match(utterance)
    if m:                                                   # DECISIONS.md #69: only ever the front window
        words = (normalize(m.group("words")) or "").strip()
        if words in WINDOW_NOUNS:
            return _action("close_window", ci, Op.CLOSE_WINDOW)
        status, value = resolve_app(words, ci.running_apps, ())
        if status == "OK":
            if value == ci.app.bundle_id:
                return _action("close_window", ci, Op.CLOSE_WINDOW)
            return _blocked("close_window", "WINDOW_NOT_IN_FRONT")

    m = _QUIT_APP_PATTERN.match(utterance)
    if m:
        raw_name = m.group("name")
        name = _app_name(raw_name)
        if "evie" in name.lower():
            return _blocked("quit_evie", "EVIE_SELF_PROTECTION")
        status, value = resolve_app(name, ci.running_apps, installed_apps)
        if status == "OK":
            return _action("quit", ci, Op.QUIT_APP, args={"bundle_id": value})
        if status == "BLOCKED":
            return _blocked("quit", value)
        if value == "UNKNOWN_APP":
            proposal = app_proposal_for(utterance, ci.running_apps, installed_apps)           # #69
            if proposal is not None:
                return _ask("quit", "CONFIRM_APP", f"Did you mean {proposal[1].name}?")
            return _ask("quit", value, unknown_app_question(raw_name, ci.running_apps, installed_apps))
        return _ask("quit", value, f"Which app do you mean by '{raw_name}'?")

    m = _CLOSE_APP_PATTERN.match(utterance)
    if m:
        raw_name = m.group("name")
        name = _app_name(raw_name)
        if "evie" in name.lower():
            return _blocked("quit_evie", "EVIE_SELF_PROTECTION")
        if name in ("window", "this window", "that window", "current window", "the window"):
            return _action("close_window", ci, Op.CLOSE_WINDOW)
        status, value = resolve_app(name, ci.running_apps, installed_apps)
        if status == "OK":
            return _action("quit", ci, Op.QUIT_APP, args={"bundle_id": value})
        if status == "AMBIGUOUS_APP":
            return _ask("close", "AMBIGUOUS_CLOSE_TARGET", f"More than one running app matches '{raw_name}'. Do you want to close a specific window or quit the application?")
        if value == "UNKNOWN_APP":
            return _ask("close", value, unknown_app_question(raw_name, ci.running_apps, installed_apps))
        return _ask("close", value, f"Which application or window should I close for '{raw_name}'?")

    first = bare.split(" ", 1)[0] if bare else ""
    if first in BLOCKED_VERBS:
        return _blocked("blocked_verb", BLOCKED_VERBS[first])
    return FastPathResult(kind="NO_MATCH")
