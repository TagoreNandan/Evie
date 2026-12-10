"""
Computer-control data models (docs/07_Computer_Control.md Sections 6-10).

Pure and platform-independent: no AppKit, PyObjC, Accessibility, subprocess, or network.
Every model rejects unknown fields (the project's ToolParams convention) and is frozen, so
a value handed between the session, resolver, gate and (later) the worker cannot change.

Deliberately absent:
- raw AX element references (they exist only inside the future worker process);
- CG window ids (bridging AX <-> CG window ids is unvalidated, EVIDENCE.md Section 4);
- the text to type (set_text carries offsets into the user's utterance; see provenance.py).
"""

import hashlib
import re
from enum import Enum
from typing import Any, Dict, FrozenSet, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- Enumerations ---

class Op(str, Enum):
    """Closed operation vocabulary for universal computer control."""
    # Canonical Application / Window Operations
    ACTIVATE_APP = "activate_app"
    FOCUS_WINDOW = "focus_window"
    CLOSE_WINDOW = "close_window"
    MINIMIZE_WINDOW = "minimize_window"
    QUIT_APP = "quit_app"

    # Canonical Accessible Element Operations
    CLICK_ELEMENT = "click_element"
    SET_TEXT = "set_text"
    SELECT_TEXT = "select_text"
    SELECT_ELEMENT = "select_element"
    SCROLL_ELEMENT = "scroll_element"
    SET_SLIDER_VALUE = "set_slider_value"
    SHOW_CONTEXT_MENU = "show_context_menu"

    # Canonical Pointer / Input Operations
    HOVER_ELEMENT = "hover_element"
    DRAG_ELEMENT = "drag_element"
    PRESS_SHORTCUT = "press_shortcut"
    COPY_SELECTION = "copy_selection"
    PASTE_CLIPBOARD = "paste_clipboard"

    # Canonical Web Operations
    NAVIGATE_URL = "navigate_url"

    # Backward compatibility operations
    FOCUS = "focus"
    PRESS = "press"
    SCROLL = "scroll"
    SELECT = "select"
    SELECT_TAB = "select_tab"
    MENU_ITEM_SELECT = "menu_item_select"
    WAIT_FOR_STATE = "wait_for_state"
    LAUNCH_APP = "launch_app"
    PRESS_KEY = "press_key"
    OPEN_URL = "open_url"
    SCROLL_INTO_VIEW = "scroll_into_view"
    NAVIGATE_BACK = "navigate_back"
    NAVIGATE_FORWARD = "navigate_forward"
    CLOSE_TAB = "close_tab"
    SWITCH_APP = "switch_app"
    SWITCH_WINDOW = "switch_window"
    SET_SLIDER = "set_slider"
    INCREMENT = "increment"
    DECREMENT = "decrement"
    NEW_WINDOW = "new_window"
    NEW_TAB = "new_tab"


class ActionStatus(str, Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    STALE = "STALE"
    NOT_VERIFIABLE = "NOT_VERIFIABLE"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"


class ExecutionStatus(str, Enum):
    NOT_EXECUTED = "NOT_EXECUTED"
    EXECUTED = "EXECUTED"
    ERROR = "ERROR"
    TIMEOUT = "TIMEOUT"


class VerificationStatus(str, Enum):
    VERIFIED = "VERIFIED"
    VERIFIED_NO_CHANGE = "VERIFIED_NO_CHANGE"
    CHANGED_UNSPECIFIED = "CHANGED_UNSPECIFIED"
    INCONCLUSIVE = "INCONCLUSIVE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    FORBIDDEN = "FORBIDDEN"


class GateOutcome(str, Enum):
    ALLOW = "ALLOW"
    ASK = "ASK"
    BLOCK = "BLOCK"


class SettleStatus(str, Enum):
    SETTLED = "settled"
    GROWING = "growing"
    SHRINKING = "shrinking"
    OSCILLATING = "oscillating"
    UNABLE_TO_DETERMINE = "unable_to_determine"


class EvieSelfStatus(str, Enum):
    """Whether the observed app/windows were checked against Evie's own UI/process."""
    EXCLUDED = "excluded"          # Evie's own UI/process was found and left out
    NOT_EXCLUDED = "not_excluded"  # every window was checked and none is Evie
    UNKNOWN = "unknown"            # a check could not be completed; do not treat as safe to control


class ResolutionMethod(str, Enum):
    IDENTIFIER = "identifier"
    EXACT = "exact"
    ORDINAL = "ordinal"
    SEMANTIC = "semantic"


class StateLayer(str, Enum):
    UI = "ui"
    DOCUMENT = "document"
    FILESYSTEM = "filesystem"


class Sensitivity(str, Enum):
    SECURE_FIELD = "secure_field"
    EVIE_SELF = "evie_self"
    SENSITIVE_APP = "sensitive_app"


# --- Helpers ---

SECURE_ROLES = frozenset({"AXSecureTextField"})
_WS = re.compile(r"\s+")
BUNDLE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9.\-_]{0,254}$"


_IDENTIFIER_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|[_-]")

_SYMBOL_SYNONYMS = {
    "+": "plus",
    "add": "plus",
    "-": "minus",
    "−": "minus",  # Unicode MINUS SIGN (U+2212)
    "–": "minus",  # EN DASH (U+2013)
    "—": "minus",  # EM DASH (U+2014)
    "subtract": "minus",
    "*": "multiply",
    "times": "multiply",
    "x": "multiply",
    "/": "divide",
    "division": "divide",
    "slash": "divide",
    "=": "equals",
    "equal": "equals",
}

_DIGIT_WORDS = {
    "zero": "0", "0": "0",
    "one": "1", "1": "1", "first": "1",
    "two": "2", "2": "2", "second": "2",
    "three": "3", "3": "3", "third": "3",
    "four": "4", "4": "4", "fourth": "4",
    "five": "5", "5": "5", "fifth": "5",
    "six": "6", "6": "6", "sixth": "6",
    "seven": "7", "7": "7", "seventh": "7",
    "eight": "8", "8": "8", "eighth": "8",
    "nine": "9", "9": "9", "ninth": "9",
}

_ACTION_VERBS = frozenset({"click", "press", "tap", "select", "choose", "push", "open", "toggle"})
_ARTICLES = frozenset({"the", "a", "an"})
_CONTROL_NOUNS = frozenset({
    "button", "icon", "link", "control", "symbol", "key", "item", "option",
    "tab", "menu", "window", "text", "field", "checkbox", "radio"
})


def identifier_words(identifier: Optional[str]) -> Optional[str]:
    """Extract readable words from an AXIdentifier (e.g. 'Add' -> 'add', 'AllClear' -> 'all clear')."""
    if not identifier or not isinstance(identifier, str):
        return None
    cleaned = _IDENTIFIER_SPLIT.sub(" ", identifier).strip()
    return normalize(cleaned)


def normalize_semantic_label(text: Optional[str]) -> Optional[str]:
    """Semantic label normalisation: case-fold, collapse whitespace, strip positional carrier words, and canonicalise symbol/digit equivalents."""
    norm = normalize(text)
    if not norm:
        return norm
    words = norm.split()

    # Positional carrier stripping for multi-word phrases:
    # 1. Strip leading action verb if phrase has > 1 words
    if len(words) > 1 and words[0] in _ACTION_VERBS:
        words = words[1:]

    # 2. Strip leading article if phrase has > 1 words
    if len(words) > 1 and words[0] in _ARTICLES:
        words = words[1:]

    # 3. Strip trailing control noun if phrase has > 1 words
    if len(words) > 1 and words[-1] in _CONTROL_NOUNS:
        words = words[:-1]

    mapped = [_SYMBOL_SYNONYMS.get(w, _DIGIT_WORDS.get(w, w)) for w in words]
    return " ".join(mapped)


def normalize_voice_transcript(transcript: Optional[str]) -> Tuple[str, str]:
    """
    Universal voice command transcript normaliser.
    Returns (raw_transcript, normalized_transcript).
    Corrects STT misrecognitions (e.g. 'place' -> 'plus', 'fresh' -> 'press') ONLY when the phrase is in a command/control context.
    Does NOT modify ordinary English sentences.
    """
    if not transcript or not isinstance(transcript, str):
        return "", ""
    if not transcript.strip():
        return "", ""
    raw = transcript

    lowered = raw.lower()

    # Phonetic verb mishearing check: "fresh" -> "press" at start of utterance before plausible UI targets/numbers/nouns
    is_fresh_command = bool(re.search(
        r"^\s*fresh\b(?:\s+(?:on\s+|the\s+)*(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten|plus|minus|times|divided|equals?|enter|escape|space|backspace|delete|tab)\b|\s+.*?\b(?:button|link|tab|icon|control|key|item|option)\b)",
        lowered
    ))

    working = raw
    if is_fresh_command:
        working = re.sub(r"^\s*fresh\b", "press", working, flags=re.I)

    lowered_working = working.lower()

    is_command_verb = bool(re.search(r"^\s*(?:click|press|tap|select|choose|push)\b", lowered_working))
    has_control_noun = bool(re.search(r"\b(?:button|link|tab|icon|control|key|item|option)\b", lowered_working))
    has_math_pattern = bool(re.search(r"\b(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine)\s+(?:place|plus|minus|times|divided)\b", lowered_working))

    in_command_context = is_command_verb or has_control_noun or has_math_pattern

    if not in_command_context:
        return raw, raw

    normalized = re.sub(r"\bplace\b", "plus", working, flags=re.I)
    return raw, normalized


# DECISIONS.md #70: typographic quotes compare equal to plain ones (Mail's "Don’t Save" vs whisper's "don't save")
_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201b": "'", "\u02bc": "'", "\u00b4": "'", "\u2032": "'",
                         "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"'})


def normalize(text: Optional[str]) -> Optional[str]:
    """Exact-match normalisation: case-fold, collapse whitespace, plain quotes (#70). No fuzzy matching."""
    if text is None:
        return None
    return _WS.sub(" ", text.translate(_QUOTES)).strip().casefold()


def title_hash(title: str) -> str:
    """Stable, non-reversible window-title key, so observations never need to store titles."""
    return hashlib.sha256((normalize(title) or "").encode("utf-8")).hexdigest()[:16]


# --- Identity ---

class AppIdentity(_Strict):
    bundle_id: str = Field(..., pattern=BUNDLE_ID_PATTERN)
    pid: int = Field(..., ge=0)
    name: Optional[str] = Field(None, max_length=200)


class WindowKey(_Strict):
    """
    Window identity per docs/07 Section 7: pid + AXDocument (or title) hash + role/subrole,
    plus main/focused flags. The flags are state, not identity (see identity()).
    """
    pid: int = Field(..., ge=0)
    document_hash: Optional[str] = Field(None, max_length=64)
    title_hash: Optional[str] = Field(None, max_length=64)
    role: str = Field(..., min_length=1, max_length=64)
    subrole: Optional[str] = Field(None, max_length=64)
    is_main: bool = False
    is_focused: bool = False

    def identity(self) -> Tuple[int, Optional[str], Optional[str], str, Optional[str]]:
        return (self.pid, self.document_hash, self.title_hash, self.role, self.subrole)


class Frame(_Strict):
    """Screen geometry. Metadata for ordering and staleness sanity only - never an action target."""
    x: float
    y: float
    width: float = Field(..., ge=0)
    height: float = Field(..., ge=0)


class SettleInfo(_Strict):
    status: SettleStatus
    elapsed_ms: int = Field(..., ge=0)


def classify_container(role: str, subrole: Optional[str] = None) -> Optional[str]:
    """
    Pure, application-independent universal container classification (Phase 2).
    Classifies structural UI elements into standard container types based strictly on AX role and subrole.
    Returns container_type string or None if the element is not a container.
    """
    if not role:
        return None

    if role == "AXWindow":
        if subrole in ("AXDialog", "AXSystemDialog"):
            return "dialog"
        return "window"

    if role == "AXSheet" or subrole == "AXDialog":
        return "dialog"

    if role in ("AXPopover", "AXHelpTag") or subrole == "AXPopover":
        return "popover"

    if role in ("AXTabGroup", "AXTabList") or subrole in ("AXTabGroup", "AXTabList"):
        return "tab_group"

    if role in ("AXMenuBar", "AXMenu", "AXMenuButton", "AXPopUpButton") or subrole == "AXMenu":
        return "menu"

    if role in ("AXToolbar", "AXToolBar"):
        return "toolbar"

    if role in ("AXScrollArea", "AXScrollView"):
        return "scroll_area"

    if role == "AXWebArea" or subrole == "AXWebArea":
        return "web_area"

    if role in ("AXGroup", "AXSplitGroup", "AXLayoutArea", "AXOutline", "AXTable", "AXList"):
        return "generic_container"

    return None


# --- Targets ---

class ObservedTarget(_Strict):
    """The only target form a chooser ever sees. Serialisable; no AX references."""
    index: int = Field(..., ge=0)
    obs_id: str = Field(..., min_length=1, max_length=64)
    role: str = Field(..., min_length=1, max_length=64)
    subrole: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=200)
    identifier: Optional[str] = Field(None, max_length=200)
    context: Tuple[str, ...] = Field(default=(), max_length=20)   # ancestor role path, root first
    enabled: Optional[bool] = None    # None = attribute unsupported (e.g. TextEdit's AXTextArea)
    focused: Optional[bool] = None
    selected: Optional[bool] = None
    value_summary: Optional[str] = Field(None, max_length=120)
    actions: Tuple[str, ...] = Field(default=(), max_length=20)
    capabilities: Tuple[str, ...] = Field(default=(), max_length=20)
    settable: Tuple[str, ...] = Field(default=(), max_length=20)  # settable AX attributes, e.g. AXSelectedText
    frame: Optional[Frame] = None
    sensitivity: FrozenSet[Sensitivity] = frozenset()
    window_index: Optional[int] = Field(None, ge=0)   # index into Observation.windows
    parent_index: Optional[int] = Field(None, ge=0)
    child_indices: Tuple[int, ...] = Field(default=(), max_length=500)
    container_type: Optional[str] = Field(None, max_length=64)
    on_screen: Optional[bool] = None
    menu_path: Tuple[str, ...] = Field(default=(), max_length=4)   # DECISIONS.md #75a: a menu item's titles, top first
    shortcut: Optional[str] = Field(None, max_length=16)          # #75a: display only (e.g. "⌘N"); never sent as keys

    @model_validator(mode="before")
    @classmethod
    def _flag_secure_roles(cls, data):
        if isinstance(data, dict) and (data.get("role") in SECURE_ROLES or data.get("subrole") in SECURE_ROLES):
            flags = set(data.get("sensitivity") or ())
            flags.add(Sensitivity.SECURE_FIELD)
            data = {**data, "sensitivity": frozenset(flags)}
        return data

    @model_validator(mode="after")
    def _no_secure_values(self):
        if Sensitivity.SECURE_FIELD in self.sensitivity and self.value_summary is not None:
            raise ValueError("secure-field targets must never carry a value summary")
        return self

    @property
    def is_secure(self) -> bool:
        return Sensitivity.SECURE_FIELD in self.sensitivity

    def stable_key(self) -> Tuple:
        """Identity independent of observation, index and geometry (used for repeat detection)."""
        return (self.role, self.subrole, normalize(self.label), self.identifier, self.context)


class AXErrorRecord(_Strict):
    attribute: str = Field(..., min_length=1, max_length=64)   # attribute or operation, e.g. AXChildren, ActionNames
    role: Optional[str] = Field(None, max_length=64)            # role of the element, when known
    code: int                                                   # AXError code
    count: int = Field(..., ge=1)


class ObservationCounts(_Strict):
    """Kept separate on purpose (EVIDENCE.md Section 4): never collapse into one number."""
    total_nodes: int = Field(0, ge=0)
    actionable_nodes: int = Field(0, ge=0)
    on_screen_nodes: int = Field(0, ge=0)      # frame overlaps a display; NOT proof of visibility (Spaces)
    excluded_nodes: int = Field(0, ge=0)
    secure_nodes: int = Field(0, ge=0)
    ax_errors: int = Field(0, ge=0)
    windows: int = Field(0, ge=0)
    targets: int = Field(0, ge=0)
    targets_truncated: int = Field(0, ge=0)   # useful targets left out of the bounded target list
    large_collections: int = Field(0, ge=0)   # DECISIONS.md #63: tables/outlines/lists read by their visible rows


class SemanticNode(_Strict):
    """
    Canonical bounded semantic UI tree node for universal computer understanding.
    Preserves hierarchy, parent/child links, structural paths, safe value summaries,
    state (enabled/focused/selected), and redaction invariants.
    """
    node_id: str = Field(..., min_length=1, max_length=64)
    role: str = Field(..., min_length=1, max_length=64)
    subrole: Optional[str] = Field(None, max_length=64)
    label: Optional[str] = Field(None, max_length=200)
    safe_value_summary: Optional[str] = Field(None, max_length=120)
    identifier: Optional[str] = Field(None, max_length=200)
    enabled: Optional[bool] = None
    focused: Optional[bool] = None
    selected: Optional[bool] = None
    path: Tuple[str, ...] = Field(default=(), max_length=100)
    parent_id: Optional[str] = Field(None, max_length=64)
    child_ids: Tuple[str, ...] = Field(default=(), max_length=500)
    app_identity: Optional[AppIdentity] = None
    window_identity: Optional[WindowKey] = None
    actions: Tuple[str, ...] = Field(default=(), max_length=20)
    capabilities: Tuple[str, ...] = Field(default=(), max_length=20)
    settable: Tuple[str, ...] = Field(default=(), max_length=20)
    frame: Optional[Frame] = None
    sensitivity: FrozenSet[Sensitivity] = frozenset()
    window_index: Optional[int] = Field(None, ge=0)
    container_type: Optional[str] = Field(None, max_length=64)
    on_screen: Optional[bool] = None

    @property
    def value_summary(self) -> Optional[str]:
        return self.safe_value_summary

    @model_validator(mode="before")
    @classmethod
    def _flag_secure_roles(cls, data):
        if isinstance(data, dict) and (data.get("role") in SECURE_ROLES or data.get("subrole") in SECURE_ROLES):
            flags = set(data.get("sensitivity") or ())
            flags.add(Sensitivity.SECURE_FIELD)
            data = {**data, "sensitivity": frozenset(flags)}
        return data

    @model_validator(mode="after")
    def _no_secure_values(self):
        if Sensitivity.SECURE_FIELD in self.sensitivity and self.safe_value_summary is not None:
            raise ValueError("secure-field nodes must never carry a safe value summary")
        return self

    @property
    def is_secure(self) -> bool:
        return Sensitivity.SECURE_FIELD in self.sensitivity

    def stable_key(self) -> Tuple:
        return (self.role, self.subrole, normalize(self.label), self.identifier, self.path)


class Observation(_Strict):
    obs_id: str = Field(..., min_length=1, max_length=64)
    taken_at: float = Field(..., ge=0)          # seconds on the session's injected clock
    frontmost: Optional[AppIdentity] = None      # set ONLY when independent readings agree (frontmost.py)
    frontmost_sources: Tuple[str, ...] = Field(default=(), max_length=8)
    frontmost_diagnostic: Optional[str] = Field(None, max_length=200)
    app: AppIdentity                            # the observed application
    window: Optional[WindowKey] = None          # primary root window (focused, else main), None if the app has none
    windows: Tuple[WindowKey, ...] = Field(default=(), max_length=50)   # every observed root window
    targets: Tuple[ObservedTarget, ...] = Field(default=(), max_length=500)
    running_apps: Tuple[AppIdentity, ...] = Field(default=(), max_length=500)
    installed_apps: Tuple[AppIdentity, ...] = Field(default=(), max_length=1000)
    root_id: Optional[str] = Field(None, max_length=64)
    nodes: Dict[str, SemanticNode] = Field(default_factory=dict)
    settle: SettleInfo
    counts: Optional[ObservationCounts] = None
    excluded: Dict[str, int] = Field(default_factory=dict)   # counts by reason: secure, sensitive_app, evie_self, menu_bar
    ax_errors: Tuple[AXErrorRecord, ...] = Field(default=(), max_length=200)
    caps_hit: Tuple[str, ...] = ()               # depth / nodes / time / children: the tree is NOT complete
    menu_bar_pruned: bool = False
    # DECISIONS.md #75a: the app's menu bar, read only when asked; separate from `targets` (indexes 0..m-1 of their own)
    menu_targets: Tuple[ObservedTarget, ...] = Field(default=(), max_length=500)
    menu_truncated: bool = False
    evie_self: EvieSelfStatus = EvieSelfStatus.UNKNOWN
    restricted: Optional[str] = Field(None, max_length=64)   # set when the app may not be observed at all
    web_area_present: bool = False
    duration_ms: Optional[float] = Field(None, ge=0)
    fingerprint: str = Field(..., min_length=1, max_length=128)

    @property
    def timestamp(self) -> float:
        return self.taken_at

    @property
    def bounded_node_count(self) -> int:
        return len(self.nodes)

    @model_validator(mode="after")
    def _consistent_targets(self):
        for position, t in enumerate(self.targets):
            if t.obs_id != self.obs_id:
                raise ValueError(f"target {t.index} belongs to observation {t.obs_id}, not {self.obs_id}")
            if t.index != position:
                raise ValueError("target indexes must be 0..n-1 in observation order")
            if t.window_index is not None and t.window_index >= len(self.windows):
                raise ValueError(f"target {t.index} references window {t.window_index}, which was not observed")
        for position, t in enumerate(self.menu_targets):                   # DECISIONS.md #75a
            if t.obs_id != self.obs_id or t.index != position or not t.menu_path:
                raise ValueError("menu targets must belong to this observation, be indexed 0..m-1 and carry a path")
        return self

    @property
    def complete(self) -> bool:
        return not self.caps_hit and self.restricted is None

    def window_for(self, target: "ObservedTarget") -> Optional[WindowKey]:
        if target.window_index is not None and target.window_index < len(self.windows):
            return self.windows[target.window_index]
        return self.window

    @property
    def continuation_available(self) -> bool:


        
        """True when useful or actionable targets were truncated beyond the bounded candidate limit."""
        if self.counts is not None and getattr(self.counts, "targets_truncated", 0) > 0:
            return True
        return False

    @property
    def degraded(self) -> bool:
        return bool(self.caps_hit)


SystemObservation = Observation
UniversalObservation = Observation
UniversalSemanticNode = SemanticNode


class ResolvedTarget(_Strict):
    target: ObservedTarget
    method: ResolutionMethod
    obs_id: str = Field(..., min_length=1, max_length=64)

    @model_validator(mode="after")
    def _same_observation(self):
        if self.target.obs_id != self.obs_id:
            raise ValueError("resolved target must reference the observation it was resolved against")
        return self


# --- Operation arguments (closed, one model per operation) ---

# The ONE closed, code-owned app-alias table (CC-1b.1). Used by the fast-path app resolver AND the allowed-app
# scope, so a name the user said resolves identically in both. Only apps already running are ever matched.
APP_ALIASES = {"chrome": "com.google.Chrome"}
# DECISIONS.md #69: config data, not per-app code. A leading vendor word is dropped when the full name does not resolve
# ("Apple Mail" -> "Mail"); generic nouns a user may put before "window" ("close the compose window").
VENDOR_WORDS = frozenset({"apple", "microsoft", "google", "adobe"})
WINDOW_NOUNS = frozenset({"compose", "message", "new message", "draft", "email", "document", "doc"})


class NoArgs(_Strict):
    pass


class ActivateAppArgs(_Strict):
    bundle_id: str = Field(..., pattern=BUNDLE_ID_PATTERN)


TextMode = Literal["insert_at_cursor", "replace_selection", "replace_all"]


class SetTextArgs(_Strict):
    """Text comes only from offsets into the user's verbatim utterance - never free text."""
    text_span: Tuple[int, int]
    mode: TextMode = "insert_at_cursor"

    @field_validator("text_span")
    @classmethod
    def _ordered(cls, span):
        start, end = span
        if start < 0 or end < start:
            raise ValueError("text_span must satisfy 0 <= start <= end")
        return span


class SelectTextArgs(_Strict):
    location: int = Field(..., ge=0)
    length: int = Field(..., ge=0, le=100_000)


class ScrollArgs(_Strict):
    direction: Literal["up", "down"]
    amount: float = Field(0.25, gt=0, le=0.25)   # fraction of the scroll range (validated bound)


# Step 15C arrows + DECISIONS.md #16 (SPACE, RETURN, TAB, ESCAPE). The ONLY keys: no modifiers, no text, no
# DELETE/BACKSPACE (destructive). Each key goes only to the focused text area and is verified by its own effect.
PressKeyName = Literal["RIGHT_ARROW", "LEFT_ARROW", "SPACE", "RETURN", "TAB", "ESCAPE"]


class PressKeyArgs(_Strict):
    """One bounded caret key. Unknown fields (keycodes, modifiers, strings) are rejected by _Strict."""
    key: PressKeyName


class ClickElementArgs(_Strict):
    click_count: int = Field(1, ge=1, le=2)


class SelectArgs(_Strict):
    value: Optional[str] = Field(None, max_length=200)


class SelectTabArgs(_Strict):
    tab_index: Optional[int] = Field(None, ge=0)


WaitStateCondition = Literal[
    "frontmost", "window_appeared", "control_appeared", "control_enabled",
    "selected_changed", "value_changed", "settled"
]


class WaitForStateArgs(_Strict):
    condition: WaitStateCondition
    expected_value: Optional[str] = Field(None, max_length=200)
    timeout_s: float = Field(5.0, gt=0, le=30.0)


FocusElementArgs = NoArgs
MenuItemSelectArgs = NoArgs
CopySelectionArgs = NoArgs
PasteClipboardArgs = NoArgs


class QuitAppArgs(_Strict):
    bundle_id: Optional[str] = Field(None, pattern=BUNDLE_ID_PATTERN)


class CloseWindowArgs(_Strict):
    pass


class SetSliderArgs(_Strict):
    value: float = Field(..., ge=-1000000.0, le=1000000.0)


IncrementArgs = NoArgs
DecrementArgs = NoArgs
MinimizeWindowArgs = NoArgs
ShowContextMenuArgs = NoArgs
HoverElementArgs = NoArgs
DragElementArgs = NoArgs

ShortcutName = Literal[
    "Command+C", "Command+V", "Command+F", "Command+Z",
    "Command+S", "Command+W", "Command+T"
]


class NavigateUrlArgs(_Strict):
    url: str = Field(..., min_length=1, max_length=2048)


class PressShortcutArgs(_Strict):
    shortcut: ShortcutName


    @field_validator("shortcut", mode="before")
    @classmethod
    def _normalize_shortcut(cls, value: Any) -> str:
        if not isinstance(value, str):
            return value
        v = value.strip()
        v_low = v.lower().replace(" ", "")
        mapping = {
            "command+c": "Command+C", "cmd+c": "Command+C", "commandc": "Command+C", "cmdc": "Command+C",
            "command+v": "Command+V", "cmd+v": "Command+V", "commandv": "Command+V", "cmdv": "Command+V",
            "command+f": "Command+F", "cmd+f": "Command+F", "commandf": "Command+F", "cmdf": "Command+F",
            "command+z": "Command+Z", "cmd+z": "Command+Z", "commandz": "Command+Z", "cmdz": "Command+Z",
            "command+s": "Command+S", "cmd+s": "Command+S", "commands": "Command+S", "cmds": "Command+S",
            "command+w": "Command+W", "cmd+w": "Command+W", "commandw": "Command+W", "cmdw": "Command+W",
            "command+t": "Command+T", "cmd+t": "Command+T", "commandt": "Command+T", "cmdt": "Command+T",
        }
        return mapping.get(v_low, v)


SwitchAppArgs = ActivateAppArgs
SwitchWindowArgs = NoArgs

CAPABILITY_MATRIX: Dict[str, Op] = {
    "activate application": Op.ACTIVATE_APP,
    "focus application": Op.FOCUS,
    "close window": Op.CLOSE_WINDOW,
    "quit application": Op.QUIT_APP,
    "switch application": Op.SWITCH_APP,
    "switch window": Op.SWITCH_WINDOW,
    "minimize window": Op.MINIMIZE_WINDOW,
    "set slider": Op.SET_SLIDER,
    "increment": Op.INCREMENT,
    "decrement": Op.DECREMENT,
}


OpArgs = Union[
    NoArgs, ActivateAppArgs, SetTextArgs, SelectTextArgs, ScrollArgs, PressKeyArgs,
    ClickElementArgs, SelectArgs, SelectTabArgs, WaitForStateArgs, QuitAppArgs, CloseWindowArgs,
    SetSliderArgs, PressShortcutArgs
]


class UniversalAction(_Strict):
    """
    General-purpose computer interaction contract built on semantic target resolution.
    Attributable to an observation ID and resolved semantically before execution.
    """
    action_id: str = Field(..., min_length=1, max_length=64)
    obs_id: str = Field(..., min_length=1, max_length=64)
    op: Op
    args: OpArgs = Field(default_factory=NoArgs)
    target_spec: Optional[Any] = None
    created_at: float = Field(0.0, ge=0)


FORBIDDEN_CONTRACT_KEYS: FrozenSet[str] = frozenset({
    "x", "y", "script", "applescript", "shell", "pointer", "address",
    "raw_coords", "coordinates", "code"
})


class UniversalActionContract(_Strict):
    """
    Canonical immutable internal contract for universal computer interaction.
    Model outputs must NEVER instantiate or execute this contract directly;
    the chooser boundary validates model output into this contract before gate checks.
    """
    obs_id: str = Field(..., min_length=1, max_length=64)
    op: Op
    target_index: Optional[int] = Field(None, ge=0)
    secondary_target_index: Optional[int] = Field(None, ge=0)
    capability: str = Field(..., min_length=1, max_length=64)
    text_payload: Optional[str] = Field(None, max_length=10000)
    args: Dict[str, Any] = Field(default_factory=dict)
    required_bundle_id: Optional[str] = Field(None, pattern=BUNDLE_ID_PATTERN)
    required_focused_target: Optional[str] = Field(None, max_length=200)
    required_window_index: Optional[int] = Field(None, ge=0)
    expected_status_change: Optional[str] = Field(None, max_length=200)

    @model_validator(mode="after")
    def _validate_contract(self) -> "UniversalActionContract":
        if self.op is Op.DRAG_ELEMENT:
            if self.target_index is None:
                raise ValueError("DRAG_ELEMENT requires target_index")
            if self.secondary_target_index is None:
                raise ValueError("DRAG_ELEMENT requires secondary_target_index")
            if self.target_index == self.secondary_target_index:
                raise ValueError("DRAG_ELEMENT requires distinct target_index and secondary_target_index")
        elif self.secondary_target_index is not None:
            raise ValueError(
                "secondary_target_index is only permitted for operations requiring a second target (DRAG_ELEMENT)"
            )

        if self.op in (Op.SHOW_CONTEXT_MENU, Op.HOVER_ELEMENT, Op.CLICK_ELEMENT, Op.SET_TEXT, Op.SELECT_TEXT, Op.SELECT_ELEMENT, Op.SCROLL_ELEMENT, Op.SET_SLIDER_VALUE) and self.target_index is None:
            raise ValueError(f"{self.op.value} requires target_index")

        for key in self.args:
            if key.lower() in FORBIDDEN_CONTRACT_KEYS:
                raise ValueError(
                    f"args contains forbidden field '{key}': no raw coordinates, scripts, or shell payloads allowed"
                )
        return self


# --- Gate, request, result ---

class GateDecision(_Strict):
    outcome: GateOutcome
    risk: RiskLevel
    reason: str = Field(..., min_length=1, max_length=64)

    @property
    def allowed(self) -> bool:
        return self.outcome is GateOutcome.ALLOW

    @model_validator(mode="after")
    def _only_low_is_allowed(self):
        # DECISIONS.md #54: MEDIUM is allowed only as a confirmed action ("CONFIRMED:<kind>"); HIGH never.
        confirmed_medium = self.risk is RiskLevel.MEDIUM and self.reason.startswith("CONFIRMED:")
        if self.outcome is GateOutcome.ALLOW and self.risk is not RiskLevel.LOW and not confirmed_medium:
            raise ValueError("only LOW risk, or a confirmed MEDIUM action, can be allowed")
        return self


# Must exceed the 1 s AX messaging timeout plus the ~3 s settle bound (docs/07 Section 6).
MIN_ACTION_TIMEOUT_S = 4.0


class ActionRequest(_Strict):
    """An approved action, as it will cross the IPC boundary to the worker."""
    session_id: str = Field(..., min_length=1, max_length=64)
    step: int = Field(..., ge=1)
    op: Op
    target: Optional[ResolvedTarget] = None
    secondary_target: Optional[ResolvedTarget] = None
    args: OpArgs
    obs_id: str = Field(..., min_length=1, max_length=64)
    gate: GateDecision
    cancel_epoch: int = Field(..., ge=0)
    timeout_s: float = Field(..., gt=MIN_ACTION_TIMEOUT_S, le=60)
    risk_confirmed: bool = False          # DECISIONS.md #54: the user said "yes" to this MEDIUM action

    @model_validator(mode="after")
    def _confirmed_iff_medium(self):
        if self.risk_confirmed != (self.gate.allowed and self.gate.risk is RiskLevel.MEDIUM):
            raise ValueError("risk_confirmed must accompany exactly a confirmed MEDIUM gate decision")
        return self

    @model_validator(mode="before")
    @classmethod
    def _args_by_op(cls, data):
        # Across the IPC boundary args arrive as a plain dict, and several argument models share a shape
        # (e.g. {"bundle_id"} is both ActivateAppArgs and QuitAppArgs): parse them with THE op's own schema
        # instead of the first union member that happens to fit.
        if isinstance(data, dict) and isinstance(data.get("args"), dict) and data.get("op") is not None:
            from services.computer_control.actions import get_definition
            try:
                model = get_definition(Op(data["op"])).params_model
            except ValueError:
                return data
            if model is not None:
                data = {**data, "args": model.model_validate(data["args"])}
        return data

    @model_validator(mode="after")
    def _consistent(self):
        from services.computer_control.actions import get_definition
        definition = get_definition(self.op)
        if definition.params_model is None or not isinstance(self.args, definition.params_model):
            raise ValueError(f"arguments do not match the schema for {self.op.value}")
        if definition.requires_target and self.target is None:
            raise ValueError(f"{self.op.value} requires a resolved target")
        if not definition.requires_target and self.target is not None:
            raise ValueError(f"{self.op.value} does not take a target")
        if self.target is not None and self.target.obs_id != self.obs_id:
            raise ValueError("target must be resolved against the request's observation")
        if self.op is Op.DRAG_ELEMENT:
            if self.secondary_target is None:
                raise ValueError("DRAG_ELEMENT requires secondary_target")
            if self.secondary_target.obs_id != self.obs_id:
                raise ValueError("secondary_target must be resolved against the request's observation")
            if self.target is not None and self.target.target.index == self.secondary_target.target.index:
                raise ValueError("DRAG_ELEMENT requires distinct target and secondary_target")
        elif self.secondary_target is not None:
            raise ValueError("secondary_target is only permitted for DRAG_ELEMENT")
        if not self.gate.allowed:
            raise ValueError("an ActionRequest exists only for gate-approved actions")
        return self


EvidenceValue = Union[str, int, float, bool, None]

_NOT_EXECUTED_STATUSES = {ActionStatus.BLOCKED, ActionStatus.STALE, ActionStatus.CANCELLED}


def derive_status(execution: ExecutionStatus, verification: VerificationStatus) -> ActionStatus:
    """
    Map an executed attempt to its status. An API-level success (EXECUTED) never becomes
    SUCCESS on its own: only operation-specific verification (VERIFIED) does.
    """
    if execution is ExecutionStatus.NOT_EXECUTED:
        raise ValueError("NOT_EXECUTED attempts are BLOCKED, STALE or CANCELLED; set status explicitly")
    if execution is ExecutionStatus.ERROR:
        return ActionStatus.FAILED
    if execution is ExecutionStatus.TIMEOUT:
        return ActionStatus.TIMEOUT
    if verification is VerificationStatus.VERIFIED:
        return ActionStatus.SUCCESS
    if verification is VerificationStatus.VERIFIED_NO_CHANGE:
        return ActionStatus.FAILED
    return ActionStatus.NOT_VERIFIABLE   # CHANGED_UNSPECIFIED, INCONCLUSIVE, or no verifier


class ActionResult(_Strict):
    session_id: str = Field(..., min_length=1, max_length=64)
    step: int = Field(..., ge=1)
    op: Op
    status: ActionStatus
    execution: ExecutionStatus
    verification: VerificationStatus
    mechanism: Optional[str] = Field(None, max_length=64)
    requested_at: float = Field(..., ge=0)
    executed_start: Optional[float] = Field(None, ge=0)
    executed_end: Optional[float] = Field(None, ge=0)
    verified_at: Optional[float] = Field(None, ge=0)
    latency_ms: Optional[float] = Field(None, ge=0)
    ax_error: Optional[int] = None
    evidence: Dict[str, EvidenceValue] = Field(default_factory=dict, max_length=20)
    state_layers: FrozenSet[StateLayer] = frozenset()
    retry_permitted: bool = False
    noop: bool = False
    reason: Optional[str] = Field(None, max_length=200)

    @model_validator(mode="after")
    def _status_is_consistent(self):
        s, e, v = self.status, self.execution, self.verification
        if s in _NOT_EXECUTED_STATUSES:
            if e is not ExecutionStatus.NOT_EXECUTED:
                raise ValueError(f"{s.value} means nothing was executed")
        elif e is ExecutionStatus.NOT_EXECUTED:
            raise ValueError(f"{s.value} requires an execution attempt")
        elif s is not derive_status(e, v):
            raise ValueError(f"status {s.value} is inconsistent with execution {e.value} / verification {v.value}")
        if self.retry_permitted and s is not ActionStatus.STALE:
            raise ValueError("only STALE results may be retried (through a fresh observation and choice)")
        if self.noop and s not in (ActionStatus.FAILED, ActionStatus.TIMEOUT, ActionStatus.NOT_VERIFIABLE):
            raise ValueError("only FAILED, TIMEOUT or NOT_VERIFIABLE results can be no-ops")
        return self

    @classmethod
    def executed(cls, *, execution: ExecutionStatus, verification: VerificationStatus,
                 fingerprint_changed: bool, **fields) -> "ActionResult":
        """Build the result of an executed attempt; status and no-op flag are derived, never asserted."""
        status = derive_status(execution, verification)
        noop = status in (ActionStatus.FAILED, ActionStatus.TIMEOUT) or (
            status is ActionStatus.NOT_VERIFIABLE and not fingerprint_changed)
        return cls(status=status, execution=execution, verification=verification, noop=noop, **fields)


class PermissionStatus(_Strict):
    """What the worker's PermissionProbe reports (docs/07 Section 14). Both flags must be true."""
    ax_trusted: bool
    ax_functional: bool
    worker_pid: Optional[int] = Field(None, ge=0)
    responsible_bundle: Optional[str] = Field(None, max_length=255)

    @property
    def ok(self) -> bool:
        return self.ax_trusted and self.ax_functional
