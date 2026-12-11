"""
Router entry point for computer control (docs/07 Sections 15-16 and 37; CC-1a Step 17).

    typed/voice message -> tool_router (deterministic keyword planner) -> tool `computer_control`
    -> ComputerControlRuntime.run(verbatim utterance) -> session -> fast path -> gate -> worker

- Reached ONLY through the deterministic keyword route with the user's verbatim message (set_text provenance);
  the LLM planner can neither see nor call this tool.
- Needs a host-provided runtime (the worker + the computer_control_steps audit log). Without one the tool is
  UNAVAILABLE; it never starts a worker by itself.
- Requires signed Evie identity (production_identity_verified with bundle lookup FOUND) before a session starts
  AND before every dispatch. Otherwise nothing runs.
- "stop" cancels the one active session (ActiveSessionSlot); it never starts one.
"""

import logging
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

from dataclasses import dataclass, replace

from services.computer_control.chooser import AppRef, AskDecision, BlockedDecision, ChooserInput, ValidatedAction, build_input
from services.computer_control.chooser_boundary import ChooserOutcome, FastPathChooser, _checked, validate_output
from services.computer_control.fast_path import (_TEXT, FastPathResult, _name, _targets_for, app_proposal_for,
                                                 click_label, control_name, fast_path, proposal_for)
from services.computer_control.gate import CONFIRM_PREFIX, context_for, derive_allowed_apps, evaluate
from services.computer_control.models import (ActionStatus, GateOutcome, NoArgs, Op, ResolutionMethod, ResolvedTarget,
                                              normalize, normalize_voice_transcript)
from services.computer_control.orchestrator import POST_ACTION_READ_S, Orchestrator
from services.computer_control.session import ActiveSessionSlot, ComputerControlSession, SessionConflict
from services import debug_transcripts
from services.event_log import reason_code

FINDER = "com.apple.finder"
TOOL_NAME = "computer_control"
# Non-sensitive verification facts only (never text, labels or values)
SUMMARY_EVIDENCE = ("verifier", "visible_before", "visible_after", "range_before", "range_after", "frontmost_after",
                    "exact_text", "target_bundle")


def split_compound_commands(utterance: str) -> List[str]:
    """Splits a compound sentence transcript into sequential sub-commands based on conjunctions."""
    if not utterance or not utterance.strip():
        return []
    pattern = r"\s+(?:and\s+then|after\s+that|then|and|also|plus|;|,)\s+"
    parts = re.split(pattern, utterance.strip(), flags=re.IGNORECASE)
    # DECISIONS.md #74: a comma before a part that starts with its own click verb splits ("Click OK, click Cancel.")
    split = [q for p in parts for q in re.split(r",\s*(?=(?:click|tap|select|press)\b)", p, flags=re.IGNORECASE)]
    parts = []
    for q in split:                                         # a filler-only piece ("So,") rejoins the next part (#72)
        if parts and all(w in _LEAD_FILLERS for w in re.findall(r"[a-z']+", parts[-1].lower())):
            parts[-1] = f"{parts[-1]}, {q}"
        else:
            parts.append(q)
    commands = []
    for p in parts:
        clean_p = p.strip()
        clean_p = re.sub(r"^[^\w\s]+|[^\w\s]+$", "", clean_p).strip()
        if clean_p:
            commands.append(clean_p)
    return commands if commands else [utterance.strip()]


# DECISIONS.md #72: whisper wrote "So click, reload this page." for "click reload this page" (#71 session). A part that
# is only a command verb after lead-in filler is merged with the next part (fillers dropped), unless the next part starts
# with its own click verb ("so click, click OK": nothing changes). A target may start with any word ("reload this page").
# A bare "click, ..." is already handled by #41 below.
_MERGE_VERBS = ("click", "tap", "select", "press", "open", "switch", "activate", "launch", "quit", "close", "exit",
                "scroll", "copy", "paste", "type", "write", "enter", "reload", "refresh")
_CLICK_VERBS = ("click", "tap", "select", "press")
_FILLER_THEN_VERB = re.compile(r"^((?:[a-z']+\s*[,;:.!?-]*\s+)+?)(" + "|".join(_MERGE_VERBS) + r")\s*[,;:.!?-]+\s*(\S.*)$")


def _merge_verb_only_part(t: str) -> str:
    m = _FILLER_THEN_VERB.match(t)
    if not m:
        return t
    fillers = re.findall(r"[a-z']+", m.group(1))
    if not fillers or any(w not in _LEAD_FILLERS for w in fillers):
        return t
    rest = m.group(3)
    if (rest.split() or [""])[0].strip(",;:.!?-") in _CLICK_VERBS:
        return t
    return f"{m.group(2)} {rest}"


_VERB_PUNCTUATION = re.compile(r"^((?:switch|change|go)(?:\s+back)?\s+to|[a-z]+)\s*[,;:.!?-]+\s*")


def normalize_transcript(text: str) -> str:
    """
    Normalize incoming transcript before matching:
    - Lowercase
    - Strip trailing/leading punctuation
    - Strip conversational fillers ("please", "can you", "evie", "hey evie", "could you", "i want to", "let's", "go ahead and")
    - Strip conversational suffixes ("for me", "for us", "please")
    - Collapse extra whitespace
    """
    if not text:
        return ""
    t = text.lower().strip()
    # Strip leading/trailing punctuation except alphanumeric and space
    t = re.sub(r"^[^\w\s]+|[^\w\s]+$", "", t).strip()

    prefixes = [
        r"^\s*(?:hey|hi|hello|okay|ok)?\s*evie\b\s*,?\s*",
        r"^\s*(?:can|could|would)\s+you\s+(?:please\s*)?(?:go\s+ahead\s+and\s+)?",
        r"^\s*(?:i\s+want\s+(?:you\s+)?to\s+)",
        r"^\s*(?:let's|lets)\s+",
        r"^\s*(?:can|could)\s+we\s+(?:please\s*)?",
        r"^\s*please\s+",
    ]
    changed = True
    while changed:
        changed = False
        for p in prefixes:
            new_t = re.sub(p, "", t, flags=re.IGNORECASE).strip()
            new_t = re.sub(r"^[^\w\s]+", "", new_t).strip()
            if new_t and new_t != t:
                t = new_t
                changed = True

    t = _merge_verb_only_part(t)                           # DECISIONS.md #72

    # DECISIONS.md #41: punctuation straight after the leading verb is dropped ("Open, calculator." -> "open
    # calculator"); whisper writes it, and it is never part of a command. Nothing later in the sentence changes.
    t = _VERB_PUNCTUATION.sub(r"\1 ", t).strip()

    # Strip trailing conversational suffixes
    t = re.sub(r"\s+(?:for\s+me|for\s+us|please|right\s+now|real\s+quick)$", "", t, flags=re.IGNORECASE).strip()
    # Collapse multiple spaces
    t = re.sub(r"\s+", " ", t)
    return t


# --- DECISIONS.md #62: the push-to-talk dictation block runs on what the router will actually run ---
DICTATION_REFUSED_REPLY = "Typing by voice needs a read-back confirmation, which is not built yet."
# Lead-in words the conversational normaliser leaves in place ("okay type ...", "now type ..."); skipped only to
# classify an utterance, never to change what is run.
_LEAD_FILLERS = frozenset({"okay", "ok", "now", "so", "and", "then", "just", "hey", "um", "uh", "alright", "right",
                           "well", "also", "please", "evie"})
_VERB_CLASSES = {
    "click": "CLICK", "tap": "CLICK", "double": "CLICK", "double-click": "CLICK", "select": "SELECT", "press": "PRESS",
    "type": "TYPE", "write": "TYPE", "enter": "TYPE", "copy": "COPY", "paste": "PASTE", "scroll": "SCROLL",
    "open": "OPEN", "switch": "OPEN", "go": "OPEN", "activate": "OPEN", "bring": "OPEN", "change": "OPEN",
    "launch": "OPEN", "quit": "QUIT", "close": "QUIT", "exit": "QUIT", "kill": "QUIT", "quick": "QUIT",
    "reload": "RELOAD", "refresh": "RELOAD", "stop": "STOP", "cancel": "STOP", "yes": "YES", "yeah": "YES",
    "yep": "YES", "no": "NO", "nope": "NO", "search": "SEARCH", "undo": "UNDO", "redo": "UNDO",
}


def _skip_fillers(text: str) -> str:
    words = text.split()
    i = 0
    while i < len(words) and re.sub(r"[^a-z]", "", words[i].lower()) in _LEAD_FILLERS:
        i += 1
    return " ".join(words[i:])


def parsed_commands(utterance: str) -> List[str]:
    """Each sub-command as the command path normalises it (conversational intent, then voice transcript), with
    leading filler words skipped. For classification only."""
    subs = normalize_conversational_intent(utterance) or [utterance]
    return [_skip_fillers(normalize_voice_transcript(s)[1] or s) for s in subs]


def is_dictation_command(command: str) -> bool:
    m = _TEXT.match(command)
    return bool(m and m.group("text"))


# DECISIONS.md #64: action results whose reason is about which app is in front; their readings are logged as codes
_FRONTMOST_REASONS = frozenset({"READINGS_DISAGREE", "TARGET_APP_NOT_ACTIVE", "FRONTMOST_SOURCES_DISAGREE",
                                "TARGET_APP_NOT_FRONTMOST"})


def _codes(value) -> str:
    return re.sub(r"[^A-Za-z0-9._:,=|-]", "", str(value).replace(" ", "|"))[:300] if value else "-"


def verb_class(command: str) -> str:
    """A closed verb-class code for `1 PARSED` (never the words)."""
    first = re.sub(r"[^a-z-]", "", (command.split() or [""])[0].lower())
    return _VERB_CLASSES.get(first, "OTHER") if first else "NONE"


def normalize_conversational_intent(utterance: str) -> List[str]:
    """Conversational NLP intent router: extracts intent from continuous natural speech and handles compound sentences."""
    parts = split_compound_commands(utterance)
    normalized_intents = []

    for part in parts:
        norm = normalize_transcript(part)
        # Fix merged clicks: "clickbank" -> "click bank", "clickyoutube" -> "click youtube"
        norm = re.sub(r"\bclick([a-zA-Z]+)\b", r"click \1", norm, flags=re.I)

        # DECISIONS.md #9: no phrase rewrites into other verbs. "press space" stays a key press, "select all" stays
        # select-all, and "take a picture" is not turned into a click on a guessed label; the fast path's own
        # grammar decides what each verb means.

        # Direct Navigation intent: "go to youtube", "go to my hmt", "visit wikipedia"
        m_nav = re.search(r"\b(?:go\s+to|navigate\s+to|visit)\s+(?P<site>.*?)$", norm, re.I)
        if m_nav and m_nav.group("site"):
            site = m_nav.group("site").strip()
            if site and site.lower() not in ("the", "a", "an", "next line"):
                normalized_intents.append(f"go to {site}")
                continue

        # Quit alias intent: "quick photos", "exit safari", "kill calculator". "close ..." is NOT a quit: it may name
        # a window, document or tab, so the fast path's close grammar decides (DECISIONS.md #9).
        m_quit = re.search(r"\b(?:quick|exit|kill|quit)\s+(?:the\s+)?(?P<app>.*?)(?:\s+app|\s+application)?$", norm, re.I)
        if m_quit and m_quit.group("app"):
            app_name = m_quit.group("app").strip()
            if app_name and app_name not in ("up", "the", "a", "an"):
                app_lower = app_name.lower()
                if app_lower in ("note", "notes"):
                    app_name = "Notes"
                elif app_lower in ("find out", "find", "finder"):
                    app_name = "Finder"
                elif app_lower in ("photo", "photos"):
                    app_name = "Photos"
                normalized_intents.append(f"quit {app_name}")
                continue

        # Conversational app intent: "open up the notes app for me", "launch safari" -> "open notes", "open safari"
        m_open = re.search(r"\b(?:open\s+up|launch|start|open)\s+(?:the\s+)?(?P<app>.*?)(?:\s+app|\s+application)?$", norm, re.I)
        if m_open and m_open.group("app"):
            app_name = m_open.group("app").strip()
            if app_name and app_name not in ("up", "the"):
                app_lower = app_name.lower()
                if app_lower in ("note", "notes"):
                    app_name = "Notes"
                elif app_lower in ("find out", "find", "finder"):
                    app_name = "Finder"
                elif app_lower in ("photo", "photos"):
                    app_name = "Photos"
                normalized_intents.append(f"open {app_name}")
                continue

        # Web Search intent: "search for cat pictures", "search python docs", "google weather"
        m_search = re.search(r"\b(?:search\s+for|search|google)\s+(?P<query>.*?)$", norm, re.I)
        if m_search and m_search.group("query"):
            query = m_search.group("query").strip()
            if query and query.lower() not in ("for", "the", "a", "an"):
                normalized_intents.append(f"search {query}")
                continue

        # Scroll intent: "can you scroll down a bit", "scroll" -> "scroll down"
        if "scroll" in norm:
            if "up" in norm:
                normalized_intents.append("scroll up")
                continue
            if "down" in norm:
                normalized_intents.append("scroll down")
                continue
            normalized_intents.append("scroll")
            continue

        normalized_intents.append(norm if norm else part)

    return normalized_intents


def classify(utterance: str, installed_apps: Sequence[AppRef] = ()) -> Optional[FastPathResult]:
    """Conversational NLP classifier: extracts intent and routes to FastPath/AX pipeline."""
    intents = normalize_conversational_intent(utterance)
    for norm_intent in intents:
        _, norm_text = normalize_voice_transcript(norm_intent)
        ci = ChooserInput(obs_id="text-only", utterance=norm_text[:2000] or " ",
                          app=AppRef(bundle_id="com.evie-assistant.none"), step=1, budget_remaining=0)
        result = fast_path(ci, installed_apps=installed_apps)
        if result.kind != "NO_MATCH":
            return result
    return None


# Router capture policy (conservative, docs/07 Section 37): the router hands a message to computer control only
# when it is unambiguously a computer-control command. "open ..." stays with open_app / findings phrasing, and
# "write ..." / "enter ..." are common chat requests ("write a summary"), so only "type ..." reaches set_text.
_NOT_CAPTURED = re.compile(r"^\s*(open|write|enter)\b", re.I)


# Unambiguous command verbs: routed to computer control BEFORE intent parsing (so "type hello" is not a greeting).
_STRONG = re.compile(r"^\s*(type|scroll|click|tap|press|align|fully\s+justify|switch\s+to|switch\s+back\s+to|"
                     r"change\s+to|activate|bring|center|left[- ]align|right[- ]align|justify)\b", re.I)


def is_computer_control_command(utterance: str) -> bool:
    if not utterance or not utterance.strip() or _NOT_CAPTURED.match(utterance):
        return False
    return classify(utterance) is not None


def is_strong_computer_control_command(utterance: str) -> bool:
    return is_computer_control_command(utterance) and bool(_STRONG.match(utterance))


def reply_for(summary: Dict[str, Any]) -> str:
    """A short, content-free reply: never echoes typed text or screen content."""
    status = summary.get("status")
    reason = str(summary.get("reason") or summary.get("stop_reason") or "")
    if "TIMEOUT" in reason or "TIMEOUT" in str(status):
        return "TIMEOUT: Command execution timed out."
    if any(a.get("op") == "menu_item_select" and a.get("status") == "NOT_VERIFIABLE"         # DECISIONS.md #78
           for a in summary.get("actions") or () if isinstance(a, dict)):
        return "I pressed it, but I couldn't confirm it worked."
    if status == "MENU_UNAVAILABLE" and summary.get("spoken_question"):       # #75d: names the disabled menu item
        return summary["spoken_question"]
    if status != "SESSION_ENDED":
        return {"STOPPED": "Stopped.", "NOTHING_TO_STOP": "Nothing is running.", "BUSY": "Another task is running.",
                "CONFIRMATION_DECLINED": "Okay, I did nothing.",                       # DECISIONS.md #50
                "CONFIRMATION_REFUSED": "Say yes with push-to-talk to confirm. I did nothing.",
                "CONFIRMATION_EXPIRED": "That question expired, so I did nothing.",
                "CONFIRMATION_REPEAT": "Please say yes or no.",                        # DECISIONS.md #55
                "CONFIRMATION_TOO_QUIET": "I didn't hear that clearly. Please say yes or no.",   # #70
                "CONFIRMATION_TOO_QUIET_DROPPED": "I still didn't hear a clear yes, so I did nothing.",
                "DICTATION_REFUSED": DICTATION_REFUSED_REPLY,                          # DECISIONS.md #62
                "COMPOUND_REFUSED": "Part of that is something I can't do, so I did nothing.",   # #77
                "MENU_ALREADY": "It's already like that, so I did nothing.",                       # #75b
                "MENU_REFUSED": "I won't do that one, so I did nothing.",
                "MENU_UNAVAILABLE": "That isn't available right now, so I did nothing.",          # #75d
                "IDENTITY_NOT_VERIFIED": "Computer control isn't available in this runtime.",
                "UNAVAILABLE": "Computer control isn't available here.",
                "OBSERVE_FAILED": "I couldn't read the screen, so I did nothing."}.get(status, "I did nothing.")
    state = summary.get("final_state")
    if state == "DONE_VERIFIED" or (state == "DONE_UNVERIFIED" and summary.get("actions")):
        return "Done."
    if state in ("ASKING", "CLARIFICATION_NEEDED"):
        return summary.get("spoken_question") or summary.get("confirm_question") or \
            question_for(summary.get("ask_reason"), summary.get("searched_app"))           # #75b
    if state == "CANCELLED":
        return "Stopped."
    reason = summary.get("stop_reason") or ""
    app = summary.get("searched_app")
    if app and "CONTROL_NOT_FOUND" in reason:                   # DECISIONS.md #53
        return f"I can't see a control with that name in {app}, so I did nothing."
    for code, text in _BLOCKED_REPLIES:
        if code in reason:
            return text
    return "I didn't do that."


_ASK_QUESTIONS = {
    "CONFIRM_TARGET": "Did you mean that control? Say yes with push-to-talk.",
    "UNRESOLVED_REFERENCE": "Which one do you mean?",
    "AMBIGUOUS_TARGET": "More than one control matches. Which one do you mean?",
    "AMBIGUOUS_APP": "More than one app has that name. Which one do you mean?",
    "AMBIGUOUS_CLOSE_TARGET": "Should I close the window or quit the app?",
    "APP_REQUIRED": "Which app do you mean?",
    "UNKNOWN_APP": "I don't know that app. Which app do you mean?",
    "TEXT_REQUIRED": "What should I type?",
    "DIRECTION_REQUIRED": "Should I scroll up or down?",
    "SCROLL_FORM_NOT_UNDERSTOOD": "Should I scroll up or down?",
    "USER_TAKEOVER": "The active app changed. Should I continue?",
    "CONFIRMATION_REQUIRED": "Are you sure?",
    "CONTROL_NOT_FOUND": "I couldn't find that control. Which button should I click?",
    "TARGET_NOT_FOUND": "I couldn't find that control. Which button should I click?",
    "NO_TEXT_TARGET": "I couldn't find a text field. Where should I type?",
    "NO_SCROLLABLE_AREA": "I couldn't find a scrollable area. Which section should I scroll?",
}


# DECISIONS.md #53: a "not found" reply names the app that was searched, so a wrong app in front is audible.
_NOT_FOUND_IN_APP = {
    "CONTROL_NOT_FOUND": "I couldn't find that control in {app}. Which button should I click?",
    "TARGET_NOT_FOUND": "I couldn't find that control in {app}. Which button should I click?",
}
_APP_NAME_MAX = 40


def _spoken_text(text: Any, cap: int) -> Optional[str]:
    """Text for a spoken reply only (never logged): printable characters, whitespace collapsed, capped."""
    if not isinstance(text, str):
        return None
    text = "".join(" " if ch.isspace() else ch for ch in text if ch.isprintable() or ch.isspace())
    return " ".join(text.split())[:cap].strip() or None


def spoken_app_name(app) -> Optional[str]:
    """The observed app's display name for a spoken reply (the app's own name, never a control label or screen
    text): printable characters only, collapsed and capped. None when the app reports no name."""
    return _spoken_text(getattr(app, "name", None), _APP_NAME_MAX)


def risk_question(target) -> str:
    """DECISIONS.md #54: "Do you want me to click Send?" for a MEDIUM action. The label is the control's own (as
    #50's "Did you mean X?"), spoken and never logged."""
    if getattr(target, "menu_path", ()):                     # DECISIONS.md #75b: a menu command is chosen, not clicked
        return f"Do you want me to choose {_spoken_text(' › '.join(target.menu_path), 120)}?"
    label = _spoken_text(target.label or control_name(target), 60)
    return f"Do you want me to click {label}?" if label else "Do you want me to click that button?"


def question_for(ask_reason: Optional[str], app: Optional[str] = None) -> str:
    """A spoken clarification for an ASK reason code (content-free apart from the searched app's name, #53)."""
    if (ask_reason or "").startswith(CONFIRM_PREFIX):                   # #54; the label-bearing form is preferred
        return "Do you want me to do that? Say yes with push-to-talk."
    if app and (ask_reason or "") in _NOT_FOUND_IN_APP:
        return _NOT_FOUND_IN_APP[ask_reason].format(app=app)
    return _ASK_QUESTIONS.get(ask_reason or "", "I need more detail before I do that.")


# Content-free explanations keyed by reason codes (never screen text, labels or typed text).
_BLOCKED_REPLIES = (
    ("ALREADY_FRONTMOST", "That app is already in front."),
    ("CONTROL_NOT_FOUND", "I can't see a control with that name, so I did nothing."),
    ("CONTROL_DISABLED", "That control is disabled, so I did nothing."),
    ("DESTRUCTIVE_LABEL", "That looks destructive, so I won't click it."),
    ("NO_TEXT_SELECTED", "Nothing is selected, so there was nothing to copy."),
    ("CLIPBOARD_CONCEALED", "The clipboard holds a protected item, so I won't paste it."),
    ("CLIPBOARD_HAS_NO_TEXT", "The clipboard has no text to paste."),
    ("SECURE_FIELD", "I don't act on password fields."),
    ("EVIE_SELF", "I won't act on myself."),
    ("OBSERVATION_DEGRADED", "I couldn't read that window completely, so I did nothing."),
    ("NOT_MAIN_WINDOW", "That isn't in the main window, so I did nothing."),
    ("USER_TAKEOVER", "The active app changed, so I stopped."),
)


class _Clock:
    def now(self) -> float:
        return time.monotonic()


# --- DECISIONS.md #50: propose-and-confirm ---
CONFIRM_TTL_S = 15.0
REUSE_MAX_AGE_S = 2.0           # DECISIONS.md #79: the router's read may start a session for this long
YES_PHRASES = frozenset({"yes", "yeah", "yep", "yes please"})
NO_PHRASES = frozenset({"no", "nope", "no thanks", "cancel"})
# DECISIONS.md #55: for a risk question (#54) an answer may START with yes/no ("yes, send it", "no, don't"); a yes
# with a negation after it ("yes, don't send") is not a yes. Anything else re-asks and keeps the question.
_YES_WORDS, _NO_WORDS = frozenset({"yes", "yeah", "yep"}), frozenset({"no", "nope", "cancel"})
_NEGATIONS = frozenset({"no", "nope", "not", "don't", "dont", "cancel", "stop", "wait"})


# DECISIONS.md #73 (replaces #70's fixed -40 dBFS, which rejected run 5's genuine yeses): a "yes" is re-asked when it is
# quieter than CONFIRM_FLOOR_DBFS, or more than CONFIRM_MAX_DROP_DB below the median of the session's earlier spoken
# utterances (sent only once there are at least 3).
CONFIRM_FLOOR_DBFS = -50.0
CONFIRM_MAX_DROP_DB = 9.0


def confirmation_answer(said: str, leading: bool) -> Optional[str]:
    """"yes" / "no" / None for a normalized utterance; `leading` also accepts answers that start with yes/no."""
    if said in YES_PHRASES:
        return "yes"
    if said in NO_PHRASES:
        return "no"
    if not leading:
        return None
    words = re.findall(r"[a-z']+", said.lower())
    if words and words[0] in _NO_WORDS:
        return "no"
    if words and words[0] in _YES_WORDS and not _NEGATIONS.intersection(words[1:]):
        return "yes"
    return None


def _confirm_answer(code: str) -> None:
    """DECISIONS.md #57: how an utterance answered a pending question, as a code (never the words)."""
    print(f"1 CONFIRM_ANSWER {code}", flush=True)


def _provider_proposal(cmd_text: str, obs):
    """DECISIONS.md #76: the target the provider proposed for this utterance in this observation (deterministic)."""
    from services.computer_control.chooser_boundary import choose
    out = choose(cmd_text, obs)
    d = out.decision
    if out.source != "provider" or not isinstance(d, AskDecision) or d.reason != "CONFIRM_TARGET" or not d.candidates:
        return None
    return next((t for t in obs.targets if t.index == d.candidates[0]), None)


# DECISIONS.md #75b: verb families (data, generic). Rewrites to phrasings the grammar or the menu vocabulary know.
# "<verb> <App>" forms rewrite only when the words name a known app (so "I need a break" is not "open a break").
_APP_VERBS = re.compile(r"^(?:(?:could|can|would) you\s+)?(?:please\s+)?(?P<verb>bring up|pull up|switch over to|"
                        r"i need|i want|shut down)\s+(?P<app>.+?)\s*(?:,?\s*please)?$", re.I)
_UNCONDITIONAL_APP_VERBS = ("bring up", "pull up", "switch over to")
_WINDOW_FAMILY = ((re.compile(r"^go\s+(down|up)(?:\s+a\s+(?:bit|little))?(?:\s+more)?$", re.I), r"scroll \1"),)
# Window phrasings whose canonical form is a standard menu title: matched against the menus directly (never back
# through the grammar, where "enter ..." means typing).
MENU_FAMILY = ((re.compile(r"^(?:minimi[sz]e|hide)\s+(?:this|the)\s+window$", re.I), "minimize"),
               (re.compile(r"^make\s+(?:this|the)\s+window\s+full\s*screen$", re.I), "enter full screen"),
               (re.compile(r"^zoom\s+(?:this|the)\s+window$", re.I), "zoom"))


def menu_family(command: str) -> Optional[str]:
    """DECISIONS.md #75b: the menu title a window phrasing means ("hide this window" → "minimize"), else None."""
    text = re.sub(r"\s+", " ", (command or "").strip().rstrip(".!?")).strip()
    return next((canonical for pattern, canonical in MENU_FAMILY if pattern.match(text)), None)


def verb_family(command: str, app_names: Sequence[str] = ()) -> Optional[str]:
    """DECISIONS.md #75b: the canonical phrasing for a known verb family, else None."""
    text = re.sub(r"\s+", " ", (command or "").strip().rstrip(".!?")).strip()
    m = _APP_VERBS.match(text)
    if m:
        verb, app = m.group("verb").lower(), m.group("app").strip()
        known = normalize(app) in {normalize(n) for n in app_names if n}
        if verb in _UNCONDITIONAL_APP_VERBS or known:
            return f"{'quit' if verb == 'shut down' else 'open'} {app}"
        return None
    for pattern, canonical in _WINDOW_FAMILY:
        if pattern.match(text):
            return pattern.sub(canonical, text)
    return None


class _MenuChooser:
    """DECISIONS.md #75b: chooses exactly the menu command with this path in a FRESH read (with menus), then DONE.
    The decision is validated against that read; the gate, verification and audit apply downstream as for any action."""

    def __init__(self, path: Tuple[str, ...]):
        self.path = tuple(path)

    def choose(self, u, o, recent=(), step=1, allowed_apps=()):
        from services.computer_control.menu_vocabulary import find_by_path
        ci = build_input(u, o, recent, step, 0, allowed_apps)
        if any(r.status == "SUCCESS" for r in recent):
            return _checked("fast_path", {"status": "DONE"}, ci, o, "menu")
        t = find_by_path(o.menu_targets, self.path)
        if t is None:
            return _checked("fast_path", {"status": "BLOCKED", "reason": "CONFIRMED_TARGET_GONE"}, ci, o, "menu")
        checked = validate_output({"status": "ACTION", "op": Op.MENU_ITEM_SELECT.value, "args": {},
                                   "obs_id": ci.obs_id, "menu_index": t.index}, ci, o)
        if not checked.ok:
            return _checked("fast_path", {"status": "BLOCKED", "reason": "CONFIRMED_TARGET_INVALID"}, ci, o, "menu")
        return ChooserOutcome(source="fast_path", decision=checked.decision, rule="menu")


# DECISIONS.md #77: grammar refusals that do not depend on the screen, and chooser outcomes left to run time in a
# compound pre-check (a later part's control may appear only after an earlier part runs).
_TEXT_REFUSAL = re.compile(r"(?:_NOT_ENABLED|_NOT_BUILT|_REMOVED)$|^DESTRUCTIVE|^SECURE")
_LEFT_TO_RUN_TIME = frozenset({"CONTROL_NOT_FOUND", "NO_TEXT_TARGET", "NO_SCROLLABLE_AREA", "TARGET_NOT_FOUND",
                               "CONTROL_DISABLED", "UNRESOLVED_REFERENCE"})
_CLICK_COMMAND = re.compile(r"^\s*(?:click|select|press|tap)\s+(?:on\s+)?\S", re.I)
_CLICK_COMMAND_TARGET = re.compile(r"^\s*(?:click|select|press|tap)\s+(?:on\s+)?(?P<target>.+)$", re.I)   # #75b


def _finished(res: Any) -> bool:
    """#77: a part that ended without finishing (asked, refused, failed) stops the parts after it."""
    return isinstance(res, dict) and res.get("status") == "SESSION_ENDED" and \
        res.get("final_state") in ("DONE_VERIFIED", "DONE_UNVERIFIED") and not res.get("ask_reason")


@dataclass(frozen=True)
class PendingClick:
    """A click Evie proposed ("Did you mean four?", #50) or a MEDIUM action it asked about ("Do you want me to click
    Send?", #54), made only on a push-to-talk "yes" before expires_at."""
    app: str            # bundle id of the app it was proposed in
    name: str           # spacing-free control name; the confirmed click must find exactly one actionable match
    role: str
    display: str
    reason: str
    expires_at: float
    op: Op = Op.CLICK_ELEMENT
    risk_confirm: bool = False      # #54: the yes approves the MEDIUM risk (the gate then allows that one action)
    quiet_reasked: bool = False     # #70: a too-quiet "yes" has already been re-asked once
    parts: Tuple[str, ...] = ()     # #77: a compound utterance asked about up front; a yes runs all of it
    confirm_parts: Tuple[int, ...] = ()     # #77: the parts whose MEDIUM risk that yes approves
    menu_path: Tuple[str, ...] = ()         # #75b: a menu command, replayed by exactly this path


class _ConfirmedChooser:
    """Chooses exactly the confirmed control in a FRESH observation, then DONE; anything else is BLOCKED.
    The one deliberate exception to hardening's grammar precedence (a grammar ASK outranks an ACTION): the grammar's
    ASK here IS the proposal the user just confirmed with push-to-talk. The decision is still validated against the
    fresh observation, and the gate, verification and audit apply downstream as for any action."""

    def __init__(self, pending: PendingClick):
        self.pending = pending

    def choose(self, u, o, recent=(), step=1, allowed_apps=()):
        ci = build_input(u, o, recent, step, 0, allowed_apps)
        if any(r.status == "SUCCESS" for r in recent):
            return _checked("fast_path", {"status": "DONE"}, ci, o, "confirmed")
        hits = [t for t in _targets_for(ci, self.pending.op)
                if _name(t) == self.pending.name and t.role == self.pending.role]
        if len(hits) != 1:
            return _checked("fast_path", {"status": "BLOCKED", "reason": "CONFIRMED_TARGET_GONE"}, ci, o, "confirmed")
        raw = {"status": "ACTION", "op": self.pending.op.value, "args": {}, "obs_id": ci.obs_id,
               "target_index": hits[0].index}
        checked = validate_output(raw, ci, o)
        if not checked.ok:
            return _checked("fast_path", {"status": "BLOCKED", "reason": "CONFIRMED_TARGET_INVALID"}, ci, o, "confirmed")
        return ChooserOutcome(source="fast_path", decision=checked.decision, rule="confirmed")


class ComputerControlRuntime:
    """Host-provided runtime: the worker (running under the HOST process identity) and the audit log."""

    def __init__(self, worker, step_log, *, checkpoint: Optional[Callable[[str, ComputerControlSession], None]] = None,
                 clock=None):
        self.worker, self.step_log, self.extra_checkpoint = worker, step_log, checkpoint
        self.clock = clock or _Clock()
        self.slot = ActiveSessionSlot()
        self.history: List[Dict[str, Any]] = []
        self.target_bundle_id: Optional[str] = None
        self.pending: Optional[PendingClick] = None            # DECISIONS.md #50
        self._latest_read: Optional[Tuple[str, float]] = None  # #79: the worker's latest read (obs_id, when), if ours

    def identity(self) -> Tuple[bool, List[str]]:
        status = self.worker.probe()
        p = status.probe
        resp = p.identity.responsible if p else None
        found = bool(resp and resp.bundle_lookup and resp.bundle_lookup.status == "FOUND")
        ok = bool(p and p.production_identity_verified and found)
        return ok, (list(p.production_identity_reasons) if p else ["NO_PROBE"]) + ([] if found else ["LOOKUP_NOT_FOUND"])

    def reset_session(self) -> None:
        """Immediately resets active session state and releases the session slot lock."""
        self.slot.reset()

    def run(self, utterance: str, source: str = "ipc", input_rms: Optional[float] = None,
            input_median: Optional[float] = None) -> Dict[str, Any]:
        """source: "ptt" for push-to-talk (the signed service's own microphone), anything else for IPC clients."""
        started = time.monotonic()
        parsed = parsed_commands(utterance)
        for command in parsed:                          # DECISIONS.md #62: verb class only, never the words
            print(f"1 PARSED verb={verb_class(command)}", flush=True)
        confirmation = self._confirmation(utterance, source, input_rms, input_median)
        if confirmation is not None:
            return self._done(confirmation, started)
        # DECISIONS.md #62 (#33): push-to-talk never types. VoiceInput checks the raw transcript; this checks what the
        # router would run ("please type ...", "Evie, type ...", "okay type ..."), before any part of it runs.
        if source == "ptt" and any(is_dictation_command(c) for c in parsed):
            print("1 REFUSED DICTATION_CONFIRMATION_NOT_BUILT", flush=True)
            return self._done({"status": "DICTATION_REFUSED", "stop_reason": "DICTATION_CONFIRMATION_NOT_BUILT"},
                              started)
        try:
            from native_ui import update_transcript
            update_transcript(utterance)
        except Exception:
            pass

        sub_commands = normalize_conversational_intent(utterance)
        if not sub_commands:
            sub_commands = [utterance]
        if len(sub_commands) > 1:                               # DECISIONS.md #77: check every part first
            checked = self._compound_precheck(sub_commands)
            if checked is not None:
                return self._done(checked, started)
        return self._done(self._run_parts(sub_commands), started)

    def _run_parts(self, sub_commands: List[str], confirmed: Sequence[int] = ()) -> Dict[str, Any]:
        """Runs the parts in order; #77: a part that does not finish (asks, is refused, fails) stops the rest."""
        results = []
        try:
            for i, cmd in enumerate(sub_commands, 1):
                res = self._run_single_command(cmd, started=time.monotonic(), risk_confirmed=i in confirmed)
                results.append(res)
                if isinstance(res, dict):                       # opt-in only (DECISIONS.md #28): codes, no text
                    debug_transcripts.record(
                        "result", status=res.get("status"), final_state=res.get("final_state"),
                        stop_reason=reason_code(res.get("stop_reason")) if res.get("stop_reason") else None,
                        ask_reason=reason_code(res.get("ask_reason")) if res.get("ask_reason") else None,
                        actions=[f"{a.get('op')}:{a.get('status')}:{a.get('verification')}"
                                 for a in res.get("actions") or [] if isinstance(a, dict)])
                if len(sub_commands) > 1 and not _finished(res):
                    break
        finally:
            self.reset_session()

        if len(results) == 1:
            return results[0]

        all_actions = []
        last_status = "SESSION_ENDED"
        last_final_state = "DONE_VERIFIED"
        stop_reason = None
        ask_reason = None
        total_audit_failures = 0

        for r in results:
            if isinstance(r, dict):
                if "actions" in r and isinstance(r["actions"], list):
                    all_actions.extend(r["actions"])
                if r.get("status") and r.get("status") != "SESSION_ENDED":
                    last_status = r["status"]
                if r.get("final_state"):
                    last_final_state = r["final_state"]
                if r.get("stop_reason"):
                    stop_reason = r["stop_reason"]
                if r.get("ask_reason"):
                    ask_reason = r["ask_reason"]
                total_audit_failures += r.get("audit_failures", 0)

        combined = {
            "status": last_status,
            "session_id": f"cc-{uuid.uuid4().hex[:12]}",
            "final_state": last_final_state,
            "stop_reason": stop_reason,
            "ask_reason": ask_reason,
            "actions": all_actions,
            "audit_failures": total_audit_failures,
            "sub_commands": sub_commands,
        }
        return combined

    def _menu_route(self, cmd_text: str, installed, exact_only: bool = False) -> Optional[Dict[str, Any]]:
        """DECISIONS.md #75b: the phrase against the front app's menu commands. Logs `1 MENU_MATCH kind=<kind>`.
        exact_only (a click whose label is not in the window): None unless an exact title matched."""
        from services.computer_control.menu_vocabulary import display, match_menu
        pre = self._observe(frontmost=True, include_menus=True)
        if pre.status != "OK" or pre.observation is None:
            return None if exact_only else self._observe_failed(pre, None)
        obs = pre.observation
        m = match_menu(cmd_text, obs.menu_targets, exact_only=exact_only)
        if exact_only and m.kind != "exact":
            return None

        def logged(kind):
            print(f"1 MENU_MATCH kind={kind}", flush=True)

        if m.kind == "none":
            logged("none")
            return {"status": "NOT_A_COMMAND", "normalized_transcript": cmd_text}
        targets = [obs.menu_targets[i] for i in m.indices]
        if m.kind == "toggle":
            logged("toggle")
            self._audit_menu(targets[0], obs, "MENU_ALREADY")
            return {"status": "MENU_ALREADY", "stop_reason": "MENU_ALREADY", "actions": []}
        if m.kind == "unavailable":                                 # #75d: a disabled item matched best
            logged("unavailable")
            self._audit_menu(targets[0], obs, "MENU_UNAVAILABLE")
            names = " and ".join(display(t) for t in targets)
            return {"status": "MENU_UNAVAILABLE", "stop_reason": "MENU_UNAVAILABLE", "actions": [],
                    "spoken_question": _spoken_text(f"{names} isn't available right now.", 200)}
        if m.kind == "ambiguous":
            logged("ambiguous")
            self._audit_menu(None, obs, "CHOOSER_ASK:AMBIGUOUS_MENU")
            question = f"I found {' and '.join(display(t) for t in targets)}. Say the one you want."
            return {"status": "SESSION_ENDED", "final_state": "ASKING", "ask_reason": "AMBIGUOUS_MENU",
                    "stop_reason": "CHOOSER_ASK:AMBIGUOUS_MENU", "actions": [],
                    "spoken_question": _spoken_text(question, 200)}
        t = targets[0]
        allowed = derive_allowed_apps(cmd_text, obs.frontmost, obs.running_apps, installed_apps=installed) or \
            frozenset({obs.app.bundle_id})
        g = evaluate(context_for(Op.MENU_ITEM_SELECT, NoArgs(),
                                 ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id=obs.obs_id), obs, allowed))
        if g.outcome is GateOutcome.BLOCK and m.kind != "exact":   # never propose what the gate would refuse
            logged("refused")
            self._audit_menu(t, obs, f"{g.risk.value}:{g.reason}")
            return {"status": "MENU_REFUSED", "stop_reason": f"MENU_REFUSED:{g.reason}", "actions": []}
        logged(m.kind)
        if m.kind == "exact":
            return self._session(cmd_text, obs, obs.app.bundle_id, installed, _MenuChooser(t.menu_path),
                                 include_menus=True, first_read=obs)           # #79
        self.pending = PendingClick(app=obs.app.bundle_id, name=display(t), role=t.role, display=display(t),
                                    reason=f"MENU_{m.kind.upper().replace('-', '_')}",
                                    expires_at=self.clock.now() + CONFIRM_TTL_S, op=Op.MENU_ITEM_SELECT,
                                    menu_path=tuple(t.menu_path))
        self._audit_menu(t, obs, "CHOOSER_ASK:CONFIRM_MENU")
        return {"status": "SESSION_ENDED", "final_state": "ASKING", "ask_reason": "CONFIRM_MENU",
                "stop_reason": "CHOOSER_ASK:CONFIRM_MENU", "actions": [],
                "confirm_question": f"Did you mean {_spoken_text(display(t), 160)}?"}

    def _audit_menu(self, target, obs, reason: str) -> None:
        """#75b: a menu outcome that runs nothing still writes one audit row (as #65/#68)."""
        if self.step_log is None:
            return
        try:
            from services.computer_control.audit import record_for_decision
            self.step_log.write(record_for_decision(f"cc-{uuid.uuid4().hex[:12]}", 1, "fast_path",
                                                    Op.MENU_ITEM_SELECT.value, target, obs.app, "ASKING", reason,
                                                    obs=obs))
        except Exception:
            print("1 AUDIT_WRITE_FAILED MENU", flush=True)

    def _installed(self) -> List[AppRef]:
        try:
            return [AppRef(bundle_id=a.bundle_id, name=a.name) for a in self.worker.installed_apps()] \
                if hasattr(self.worker, "installed_apps") else []
        except Exception:
            return []

    def _compound_precheck(self, parts: List[str]) -> Optional[Dict[str, Any]]:
        """DECISIONS.md #77: every part is checked before any runs. A refused part refuses the whole utterance; MEDIUM
        parts are asked about once, up front. None = nothing to refuse or ask: run the parts. Reads the screen once,
        acts on nothing. A part whose control is not on screen yet is left to run time (an earlier part may open it)."""
        from services.computer_control.chooser_boundary import choose
        installed = self._installed()

        def refused(i: int, code: str) -> Dict[str, Any]:
            print(f"1 COMPOUND_REFUSED part={i} reason={code}", flush=True)
            return {"status": "COMPOUND_REFUSED", "stop_reason": f"COMPOUND_REFUSED:{code}", "actions": [],
                    "sub_commands": parts}

        commands = [normalize_voice_transcript(p)[1] or p for p in parts]
        commands = [menu_family(c) or verb_family(c, [a.name for a in installed]) or c for c in commands]  # #75b
        menu_parts = set()
        for i, cmd in enumerate(commands, 1):                   # 1. the grammar, on the words alone
            fp = classify(cmd, installed_apps=installed)
            if fp is None and not _CLICK_COMMAND.match(cmd):
                menu_parts.add(i)                               # #75b: decided against the menus below
                continue
            if fp is not None and fp.kind == "STOP":
                return refused(i, "STOP_IN_COMPOUND")
            reason = str((fp.decision or {}).get("reason") or "") if fp is not None and fp.kind == "DECISION" else ""
            if (fp.decision or {}).get("status") == "BLOCKED" and _TEXT_REFUSAL.search(reason):
                return refused(i, reason)
        pre = self._observe(frontmost=True, **({"include_menus": True} if menu_parts else {}))   # 2. on the screen now
        if pre.status != "OK" or pre.observation is None:
            return refused(0, "PRECHECK_OBSERVE_FAILED")
        obs = pre.observation
        confirms = []
        for i, cmd in enumerate(commands, 1):
            if i in menu_parts:                                 # #75b: only an exact menu title may run in a compound
                from services.computer_control.menu_vocabulary import display, match_menu
                m = match_menu(cmd, obs.menu_targets)
                if m.kind != "exact":
                    return refused(i, "NOT_A_COMMAND" if m.kind == "none" else f"MENU_{m.kind.upper()}_IN_COMPOUND")
                t = obs.menu_targets[m.indices[0]]
                rt = ResolvedTarget(target=t, method=ResolutionMethod.EXACT, obs_id=obs.obs_id)
                g = evaluate(context_for(Op.MENU_ITEM_SELECT, NoArgs(), rt, obs, frozenset({obs.app.bundle_id})))
                if g.outcome is GateOutcome.BLOCK:
                    return refused(i, g.reason)
                if g.outcome is GateOutcome.ASK and g.reason.startswith(CONFIRM_PREFIX):
                    confirms.append((i, f"choose {_spoken_text(display(t), 120)}"))
                continue
            d = choose(cmd, obs, installed_apps=installed).decision
            if isinstance(d, BlockedDecision) and d.reason not in _LEFT_TO_RUN_TIME:
                return refused(i, d.reason)
            if not isinstance(d, ValidatedAction):
                continue
            t = next((x for x in obs.targets if x.index == d.target_index), None) if d.target_index is not None else None
            rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id) if t is not None else None
            allowed = derive_allowed_apps(cmd, obs.frontmost, obs.running_apps, installed_apps=installed) or \
                frozenset({obs.app.bundle_id})
            g = evaluate(context_for(d.op, d.args, rt, obs, allowed))
            if g.outcome is GateOutcome.BLOCK:
                return refused(i, g.reason)
            if g.outcome is GateOutcome.ASK and g.reason.startswith(CONFIRM_PREFIX) and t is not None:
                confirms.append((i, f"click {_spoken_text(t.label or control_name(t), 60)}"))
        if not confirms:
            return None
        print(f"1 COMPOUND_CONFIRM parts={len(parts)} confirm={len(confirms)}", flush=True)
        question = f"That has {len(parts)} steps, including {' and '.join(w for _, w in confirms)}. " \
                   f"Do you want me to do all of it?"
        self.pending = PendingClick(app="", name="", role="compound", display="", reason="CONFIRM_COMPOUND",
                                    expires_at=self.clock.now() + CONFIRM_TTL_S, risk_confirm=True,
                                    parts=tuple(parts), confirm_parts=tuple(i for i, _ in confirms))
        return {"status": "SESSION_ENDED", "final_state": "ASKING", "ask_reason": "CONFIRM_COMPOUND",
                "stop_reason": "CHOOSER_ASK:CONFIRM_COMPOUND", "actions": [], "confirm_question": question,
                "sub_commands": parts}

    def start_confirm_window(self) -> None:
        """DECISIONS.md #51: the question has finished playing, so the 15 s answer window starts now."""
        if self.pending is not None:
            self.pending = replace(self.pending, expires_at=self.clock.now() + CONFIRM_TTL_S)

    def _confirmation(self, utterance: str, source: str, input_rms: Optional[float] = None,
                      input_median: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """DECISIONS.md #50: the reply to a pending "Did you mean X?". None = not a reply; run the utterance as usual
        (any other utterance drops the proposal)."""
        pending, self.pending = self.pending, None
        if pending is None:
            return None
        said = normalize_transcript(utterance).rstrip(".!? ")
        answer = confirmation_answer(said, leading=pending.risk_confirm)
        if answer is None:
            if pending.risk_confirm and self.clock.now() <= pending.expires_at:
                self.pending = pending                         # #55: re-ask; the question and its window stay open
                _confirm_answer("repeat")
                debug_transcripts.record("confirmation", outcome="CONFIRMATION_REPEAT")
                return {"status": "CONFIRMATION_REPEAT", "stop_reason": "CONFIRMATION_REPEAT"}
            _confirm_answer("dropped")
            debug_transcripts.record("confirmation", outcome="DROPPED_BY_OTHER_COMMAND")
            return None
        if self.clock.now() > pending.expires_at:
            _confirm_answer("expired")
            outcome = {"status": "CONFIRMATION_EXPIRED", "stop_reason": "CONFIRMATION_EXPIRED"}
        elif answer == "no":
            _confirm_answer("no")
            outcome = {"status": "CONFIRMATION_DECLINED", "stop_reason": "CONFIRMATION_DECLINED"}
        elif source != "ptt":
            _confirm_answer("refused")
            outcome = {"status": "CONFIRMATION_REFUSED", "stop_reason": "CONFIRM_REQUIRES_PUSH_TO_TALK"}
        elif input_rms is not None and (input_rms < CONFIRM_FLOOR_DBFS or (
                input_median is not None and input_rms - input_median < -CONFIRM_MAX_DROP_DB)):
            # DECISIONS.md #70/#73: a too-quiet "yes" is not accepted; Evie re-asks once inside the same window; a
            # second quiet "yes" drops the question.
            delta = f"{input_rms - input_median:.1f}" if input_median is not None else "-"
            print(f"1 CONFIRM_TOO_QUIET rms_dbfs={input_rms:.1f} delta_db={delta}", flush=True)
            if not pending.quiet_reasked:
                self.pending = replace(pending, quiet_reasked=True)
                outcome = {"status": "CONFIRMATION_TOO_QUIET", "stop_reason": "CONFIRM_TOO_QUIET"}
            else:
                outcome = {"status": "CONFIRMATION_TOO_QUIET_DROPPED", "stop_reason": "CONFIRM_TOO_QUIET"}
        else:
            _confirm_answer("yes")
            outcome = self._run_confirmed(pending)
        debug_transcripts.record("confirmation", outcome=outcome.get("stop_reason") or outcome.get("status"))
        return outcome

    def _run_confirmed(self, pending: PendingClick) -> Dict[str, Any]:
        ok, reasons = self.identity()
        if not ok:
            return {"status": "IDENTITY_NOT_VERIFIED", "reasons": reasons}
        if pending.parts:                                       # DECISIONS.md #77: the whole compound utterance
            return self._run_parts(list(pending.parts), confirmed=pending.confirm_parts)
        if pending.menu_path:                                   # DECISIONS.md #75b: by exact path, through the gate
            pre = self._observe(bundle_id=pending.app, include_menus=True)
            if pre.status != "OK" or pre.observation is None:
                return self._observe_failed(pre, pending.app)
            return self._session(f"choose {pending.display}", pre.observation, pending.app, [],
                                 _MenuChooser(pending.menu_path), risk_confirmed=pending.risk_confirm,
                                 include_menus=True)
        if pending.op in (Op.ACTIVATE_APP, Op.QUIT_APP):       # DECISIONS.md #69: the original verb, the real name
            verb = "quit" if pending.op is Op.QUIT_APP else "open"
            return self._run_single_command(f"{verb} {pending.display}", started=time.monotonic())
        pre = self._observe(bundle_id=pending.app)
        if pre.status != "OK" or pre.observation is None:
            return self._observe_failed(pre, pending.app)
        return self._session(f"click {pending.display}", pre.observation, pending.app, [], _ConfirmedChooser(pending),
                             risk_confirmed=pending.risk_confirm)

    def _run_single_command(self, utterance: str, started: float, risk_confirmed: bool = False) -> Dict[str, Any]:
        raw_transcript, norm_text = normalize_voice_transcript(utterance)
        cmd_text = norm_text if norm_text else utterance
        installed = []
        if hasattr(self.worker, "installed_apps"):
            try:
                raw_installed = self.worker.installed_apps()
                installed = [AppRef(bundle_id=a.bundle_id, name=a.name) for a in raw_installed]
            except Exception:
                installed = []
        fp = classify(cmd_text, installed_apps=installed)
        debug_transcripts.record("normalized", received=utterance, normalized=cmd_text,   # opt-in (DECISIONS.md #28)
                                 rule=fp.rule if fp is not None else None)
        if fp is None:
            m_interaction = re.match(r"^\s*(?:click|select|press|tap)\s+(?:on\s+)?(?P<target>.+)$", cmd_text, re.I)
            if m_interaction and m_interaction.group("target"):
                target_str = m_interaction.group("target").strip()
                if target_str and target_str.lower() not in ("on", "the", "a", "an"):
                    fp = FastPathResult(kind="DECISION", rule="click", decision={"status": "ACTION", "op": Op.CLICK_ELEMENT})

        menu_phrase = menu_family(cmd_text) if fp is None else None      # DECISIONS.md #75b
        if menu_phrase is not None:
            ok, reasons = self.identity()
            if not ok:
                return {"status": "IDENTITY_NOT_VERIFIED", "reasons": reasons}
            return self._menu_route(menu_phrase, installed)
        if fp is None:                                          # DECISIONS.md #75b: verb families, then the menus
            rewritten = verb_family(cmd_text, [a.name for a in installed])
            if rewritten is not None:
                cmd_text = rewritten
                fp = classify(cmd_text, installed_apps=installed)
        if fp is None:
            ok, reasons = self.identity()
            if not ok:
                return {"status": "IDENTITY_NOT_VERIFIED", "reasons": reasons}
            return self._menu_route(cmd_text, installed)
        if fp.kind == "STOP":
            current = self.slot.current
            if current is not None and not current.is_terminal:
                current.cancel("USER_STOP")
                return {"status": "STOPPED", "session_id": current.session_id}
            return {"status": "NOTHING_TO_STOP"}
        ok, reasons = self.identity()
        if not ok:                                              # no session starts without signed Evie identity
            return {"status": "IDENTITY_NOT_VERIFIED", "reasons": reasons}
        # App-level commands name their app; they never act inside the frontmost app's windows, so they observe
        # Finder (always running) instead of a possibly huge or degraded frontmost app.
        activation = fp.rule in ("activate", "quit")
        if activation:
            pre = self._observe(bundle_id=FINDER)
            if pre.status != "OK" or pre.observation is None:
                return self._observe_failed(pre, FINDER)
            observe_bundle = FINDER
        else:
            # DECISIONS.md #68: the app in front first. The app remembered from the last "open ..." is read only when
            # the front app cannot be determined, and is forgotten as soon as a different app is in front (run 3:
            # after "open Notes", "click delete" in Finder read Notes).
            pre = self._observe(frontmost=True)
            undetermined = pre.status == "UNAVAILABLE" and str(pre.reason or "").startswith("FRONTMOST_UNRESOLVED")
            if pre.status == "OK" and pre.observation is not None:
                if self.target_bundle_id and self.target_bundle_id != pre.observation.app.bundle_id:
                    self.target_bundle_id = None
                observe_bundle = pre.observation.app.bundle_id
            elif undetermined and self.target_bundle_id:
                remembered = self.target_bundle_id
                pre = self._observe(bundle_id=remembered)
                if pre.status != "OK" or pre.observation is None:
                    self.target_bundle_id = None
                    return self._observe_failed(pre, remembered)
                observe_bundle = remembered
            else:
                return self._observe_failed(pre, None)

        obs0 = pre.observation
        chooser = FastPathChooser()

        class _InstalledChooser:                               # passes installed_apps to the fast path
            def choose(self, u, o, recent=(), step=1, allowed_apps=()):
                return chooser.choose(u, o, recent=recent, step=step, allowed_apps=allowed_apps, installed_apps=installed)

        summary = self._session(cmd_text, obs0, observe_bundle, installed, _InstalledChooser(),
                                risk_confirmed=risk_confirmed)                 # #77: approved up front
        if fp.rule == "click" and "CONTROL_NOT_FOUND" in str(summary.get("stop_reason") or ""):
            m_click = _CLICK_COMMAND_TARGET.match(cmd_text)     # DECISIONS.md #75b: not in the window: exact menu title?
            if m_click:
                menu = self._menu_route(click_label(m_click.group("target")), installed, exact_only=True)
                if menu is not None:
                    return menu
        if summary.get("ask_reason") == "CONFIRM_TARGET":       # DECISIONS.md #50: remember what was proposed
            proposal = proposal_for(cmd_text, build_input(cmd_text, obs0))
            if proposal is not None:
                self.pending = PendingClick(app=observe_bundle, name=proposal.name, role=proposal.role,
                                            display=proposal.display, reason=proposal.reason,
                                            expires_at=self.clock.now() + CONFIRM_TTL_S)
                summary["confirm_question"] = f"Did you mean {proposal.display}?"
            else:                                               # DECISIONS.md #76: the provider's proposal
                t = _provider_proposal(cmd_text, obs0)
                if t is not None:
                    self.pending = PendingClick(app=observe_bundle, name=_name(t), role=t.role, display=t.label,
                                                reason="PROVIDER", expires_at=self.clock.now() + CONFIRM_TTL_S)
                    summary["confirm_question"] = f"Did you mean {t.label}?"
        if summary.get("ask_reason") == "CONFIRM_APP":          # DECISIONS.md #69: remember the app proposed
            app_proposal = app_proposal_for(cmd_text, build_input(cmd_text, obs0).running_apps, installed)
            if app_proposal is not None:
                op, app = app_proposal
                self.pending = PendingClick(app=app.bundle_id, name=app.bundle_id, role="app", display=app.name,
                                            reason="CONFIRM_APP", expires_at=self.clock.now() + CONFIRM_TTL_S, op=op)
                summary["confirm_question"] = f"Did you mean {app.name}?"
        return summary

    def _session(self, cmd_text: str, obs0, observe_bundle: str, installed, session_chooser,
                 risk_confirmed: bool = False, include_menus: bool = False, first_read=None) -> Dict[str, Any]:
        print(f"3 CANDIDATES targets={len(obs0.targets)} app={obs0.app.bundle_id}", flush=True)   # #53
        allowed = derive_allowed_apps(cmd_text, obs0.frontmost, obs0.running_apps, installed_apps=installed) or frozenset({obs0.app.bundle_id})
        session = ComputerControlSession(f"cc-{uuid.uuid4().hex[:12]}", cmd_text, allowed, clock=self.clock,
                                         installed_apps=installed, risk_confirmed=risk_confirmed)
        try:
            self.slot.claim(session, preempt=True)              # one active session; preempts stale non-terminal session
        except SessionConflict:
            return {"status": "BUSY"}
        try:
            session.start(self.worker.status.probe.to_permission_status())

            def checkpoint(where: str) -> None:
                if where == "before_execute" and not session.is_terminal and not self.identity()[0]:
                    session.cancel("IDENTITY_NOT_VERIFIED")
                if self.extra_checkpoint is not None:
                    self.extra_checkpoint(where, session)

            menus = {"include_menus": True} if include_menus else {}          # DECISIONS.md #75b
            orchestrator = Orchestrator(session, lambda bundle: self._observe(bundle_id=bundle, **menus), self._act,
                                        checkpoint=checkpoint, step_log=self.step_log,
                                        post_action_observe=lambda bundle: self._observe(       # #60
                                            bundle_id=bundle, settle=False, read_budget_s=POST_ACTION_READ_S))
            try:
                first = first_read if first_read is not None and self._reusable_first(first_read, observe_bundle) \
                    else None
                if first is not None:
                    print(f"3 OBSERVE_REUSED age_ms={round((self.clock.now() - self._latest_read[1]) * 1000)}",
                          flush=True)
                result = orchestrator.run_command(session_chooser, observe_bundle, first_observation=first)
            except Exception as e:
                import traceback
                print(f"EXCEPT IN RUN_COMMAND: {type(e).__name__}", flush=True)
                traceback.print_exc()
                raise

            # Update universal target application context upon successful app activation / quit
            if result.final_state.value in ("DONE_VERIFIED", "DONE_UNVERIFIED"):
                for step in result.steps:
                    if step.op == Op.ACTIVATE_APP and (step.status == ActionStatus.SUCCESS or step.verification in ("VERIFIED", "VERIFIED_NO_CHANGE")):
                        bundle = step.evidence.get("target_bundle")
                        if isinstance(bundle, str) and bundle:
                            self.target_bundle_id = bundle
                    elif step.op == Op.QUIT_APP and step.status == ActionStatus.SUCCESS:
                        quit_bundle = step.evidence.get("target_bundle")
                        if self.target_bundle_id and quit_bundle == self.target_bundle_id:
                            self.target_bundle_id = None
        finally:
            self.slot.release(session)
        confirm_question = None
        if session.risk_proposal is not None:                  # DECISIONS.md #54: remember the MEDIUM action asked
            op, target = session.risk_proposal
            self.pending = PendingClick(app=observe_bundle, name=_name(target), role=target.role,
                                        display=target.label or control_name(target) or "", reason=result.ask_reason
                                        or "CONFIRM_MEDIUM", expires_at=self.clock.now() + CONFIRM_TTL_S, op=op,
                                        risk_confirm=True, menu_path=tuple(target.menu_path))   # #75b
            confirm_question = risk_question(target)
        return {
            "status": "SESSION_ENDED", "session_id": session.session_id, "final_state": result.final_state.value,
            "stop_reason": result.stop_reason, "ask_reason": result.ask_reason,
            "actions": [{"op": s.op.value, "status": s.status.value if s.status else None,
                         "verification": s.verification, "reason": s.reason, "gate": s.gate,
                         **{k: s.evidence[k] for k in SUMMARY_EVIDENCE if k in s.evidence}} for s in result.steps],
            "audit_failures": orchestrator.audit_failures,
            "searched_app": spoken_app_name(obs0.app),                   # DECISIONS.md #53: spoken, never logged
            **({"confirm_question": confirm_question} if confirm_question else {})}

    def _observe_failed(self, pre, bundle_id: Optional[str]) -> Dict[str, Any]:
        """DECISIONS.md #68: a read that fails before any session starts still writes one audit row
        (FAILED, OBSERVE_FAILED:<status>:<reason code>)."""
        reason = f"OBSERVE_FAILED:{pre.status}:{reason_code(pre.reason) if pre.reason else '-'}"
        if self.step_log is None:
            return {"status": "OBSERVE_FAILED", "reason": f"{pre.status}:{pre.reason}"}
        try:
            from services.computer_control.audit import record_for_decision
            from services.computer_control.models import AppIdentity
            app = AppIdentity(bundle_id=bundle_id, pid=0) if bundle_id else None
            self.step_log.write(record_for_decision(f"cc-{uuid.uuid4().hex[:12]}", 1, "plan", None, None, app,
                                                    "ERROR", reason))
        except Exception:
            print("1 AUDIT_WRITE_FAILED OBSERVE_FAILED", flush=True)
        return {"status": "OBSERVE_FAILED", "reason": f"{pre.status}:{pre.reason}"}

    def _observe(self, **kwargs):
        """Every worker observation, timed (DECISIONS.md #55): codes and numbers only, never labels or text."""
        started = time.monotonic()
        result = self.worker.observe(**kwargs)
        ms = round((time.monotonic() - started) * 1000)
        obs = result.observation
        self._latest_read = (obs.obs_id, self.clock.now()) if obs is not None and result.status == "OK" else None
        if obs is None:
            print(f"3 OBSERVE_TIMING elapsed_ms={ms} status={result.status} "
                  f"reason={reason_code(result.reason) if result.reason else '-'}", flush=True)
        else:
            settled = obs.settle.status.value == "settled"
            print(f"3 OBSERVE_TIMING elapsed_ms={ms} settled={'yes' if settled else 'no'} "
                  f"settle={obs.settle.status.value} settle_ms={obs.settle.elapsed_ms} targets={len(obs.targets)} "
                  f"app={obs.app.bundle_id} windows={len(obs.windows)} "                 # #57
                  f"caps={','.join(obs.caps_hit) if obs.caps_hit else '-'}", flush=True)
        return result

    def _reusable_first(self, obs, bundle_id: str) -> bool:
        """DECISIONS.md #79: the router's read may be a session's FIRST observation only if it is still the worker's
        latest (no read or action since), younger than REUSE_MAX_AGE_S, a settled, complete read of this app with its
        menus. The executor still re-checks the item and the front app live before pressing."""
        latest = self._latest_read
        return (latest is not None and latest[0] == obs.obs_id and self.clock.now() - latest[1] <= REUSE_MAX_AGE_S
                and obs.app.bundle_id == bundle_id and obs.settle.status.value == "settled" and obs.complete
                and not obs.menu_bar_pruned)

    def _act(self, request, utterance, allowed_apps):
        self._latest_read = None                                # #79: an action replaces the worker's read
        result = self.worker.act(request, utterance=utterance, allowed_apps=allowed_apps)
        reason = str(getattr(result, "reason", None) or "")
        if result is not None and getattr(result, "status", None) is not ActionStatus.SUCCESS and (
                "FRONTMOST" in reason or reason in _FRONTMOST_REASONS):
            ev = result.evidence or {}
            print(f"3 FRONTMOST reason={reason_code(reason)} at_act={_codes(ev.get('frontmost_sources'))} "    # #64
                  f"after={_codes(ev.get('frontmost_after_sources'))}", flush=True)
        return result

    def _done(self, summary: Dict[str, Any], started: float) -> Dict[str, Any]:
        summary["seconds"] = round(time.monotonic() - started, 3)
        self.history.append(summary)
        return summary


_RUNTIME: Optional[ComputerControlRuntime] = None


def set_runtime(runtime: Optional[ComputerControlRuntime]) -> None:
    global _RUNTIME
    _RUNTIME = runtime
    from services.computer_control.container import set_container
    if runtime is None:
        set_container(None)


def get_runtime() -> Optional[ComputerControlRuntime]:
    return _RUNTIME


def handle(command: str, source: str = "ipc", input_rms: Optional[float] = None,
           input_median: Optional[float] = None) -> Dict[str, Any]:
    runtime = get_runtime()
    if runtime is None:
        return {"status": "UNAVAILABLE", "reason": "NO_COMPUTER_CONTROL_RUNTIME"}
    return runtime.run(command, source=source, input_rms=input_rms, input_median=input_median)
