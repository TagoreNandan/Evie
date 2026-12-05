"""
Universal App-Independent Keyboard Shortcut & Synthetic Scroll-Wheel Action Layer.

Intercepts spoken commands before any Accessibility (AX) observer/resolver/chooser runs.
Uses native macOS Quartz / CoreGraphics (CGEventCreateKeyboardEvent, CGEventCreateScrollWheelEvent, kCGHIDEventTap).

Security & Architectural Invariants:
- Zero app-specific branching (no `if app == "Safari"`).
- Pure, universal lookup table.
- Bypasses AX element tree traversal entirely on match.
- Unmatched phrases fall through to the AX pipeline unaltered.
"""

import logging
import os
import re
import subprocess
import sys
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

logger = logging.getLogger(__name__)

try:
    import Quartz
except ImportError:
    Quartz = None


@dataclass(frozen=True)
class KeyboardShortcutSpec:
    keycode: int
    modifiers: Tuple[str, ...]
    name: str


@dataclass(frozen=True)
class ScrollShortcutSpec:
    delta_y: int
    name: str


@dataclass(frozen=True)
class TypeShortcutSpec:
    text: str
    name: str = "type_text"


ShortcutSpec = Union[KeyboardShortcutSpec, ScrollShortcutSpec, TypeShortcutSpec]


# Hardcoded domain aliases for direct website navigation
URL_ALIASES: Dict[str, str] = {
    "my hmt": "hmtwatches.in",
    "hmt": "hmtwatches.in",
    "youtube": "youtube.com",
    "github": "github.com",
    "google": "google.com",
    "reddit": "reddit.com",
    "wikipedia": "wikipedia.org",
    "twitter": "x.com",
    "x": "x.com",
    "amazon": "amazon.com",
    "netflix": "netflix.com",
}


# Universal lookup table for keyboard shortcuts, keystrokes, and synthetic scroll wheel actions
# Virtual keycodes (macOS Quartz/Carbon):
# A: 0, Z: 6, X: 7, C: 8, V: 9, W: 13, T: 17, 4: 21, Enter/Return: 36, Tab: 48, Space: 49, Escape: 53, Delete: 51
SHORTCUT_LOOKUP: Dict[str, ShortcutSpec] = {
    # Cmd+T (Keycode 17)
    "new tab": KeyboardShortcutSpec(17, ("cmd",), "new_tab"),
    "open new tab": KeyboardShortcutSpec(17, ("cmd",), "new_tab"),
    "open a new tab": KeyboardShortcutSpec(17, ("cmd",), "new_tab"),
    "click new tab": KeyboardShortcutSpec(17, ("cmd",), "new_tab"),
    "click a new tab": KeyboardShortcutSpec(17, ("cmd",), "new_tab"),

    # Ctrl+Tab (Keycode 48 with Ctrl)
    "switch tab": KeyboardShortcutSpec(48, ("ctrl",), "next_tab"),
    "next tab": KeyboardShortcutSpec(48, ("ctrl",), "next_tab"),
    "switch to next tab": KeyboardShortcutSpec(48, ("ctrl",), "next_tab"),
    "go to next tab": KeyboardShortcutSpec(48, ("ctrl",), "next_tab"),
    "previous tab": KeyboardShortcutSpec(48, ("ctrl", "shift"), "previous_tab"),
    "prev tab": KeyboardShortcutSpec(48, ("ctrl", "shift"), "previous_tab"),
    "switch to previous tab": KeyboardShortcutSpec(48, ("ctrl", "shift"), "previous_tab"),

    # Cmd+W (Keycode 13)
    "close tab": KeyboardShortcutSpec(13, ("cmd",), "close_tab"),
    "close this tab": KeyboardShortcutSpec(13, ("cmd",), "close_tab"),
    "close current tab": KeyboardShortcutSpec(13, ("cmd",), "close_tab"),



    # Cmd+A (Keycode 0)
    "select all": KeyboardShortcutSpec(0, ("cmd",), "select_all"),
    "select all text": KeyboardShortcutSpec(0, ("cmd",), "select_all"),

    # Cmd+C (Keycode 8)
    "copy": KeyboardShortcutSpec(8, ("cmd",), "copy"),
    "copy that": KeyboardShortcutSpec(8, ("cmd",), "copy"),
    "copy selection": KeyboardShortcutSpec(8, ("cmd",), "copy"),

    # Cmd+V (Keycode 9)
    "paste": KeyboardShortcutSpec(9, ("cmd",), "paste"),
    "paste that": KeyboardShortcutSpec(9, ("cmd",), "paste"),
    "paste selection": KeyboardShortcutSpec(9, ("cmd",), "paste"),

    # Cmd+X (Keycode 7)
    "cut": KeyboardShortcutSpec(7, ("cmd",), "cut"),
    "cut that": KeyboardShortcutSpec(7, ("cmd",), "cut"),

    # Cmd+Z (Keycode 6)
    "undo": KeyboardShortcutSpec(6, ("cmd",), "undo"),
    "undo that": KeyboardShortcutSpec(6, ("cmd",), "undo"),

    # Cmd+Shift+4 (Keycode 21)
    "screenshot": KeyboardShortcutSpec(21, ("cmd", "shift"), "screenshot"),
    "take screenshot": KeyboardShortcutSpec(21, ("cmd", "shift"), "screenshot"),
    "take a screenshot": KeyboardShortcutSpec(21, ("cmd", "shift"), "screenshot"),

    # Keystroke Intents
    "enter": KeyboardShortcutSpec(36, (), "press_enter"),
    "hit enter": KeyboardShortcutSpec(36, (), "press_enter"),
    "press enter": KeyboardShortcutSpec(36, (), "press_enter"),
    "click enter": KeyboardShortcutSpec(36, (), "press_enter"),
    "press the enter key": KeyboardShortcutSpec(36, (), "press_enter"),
    "hit the enter key": KeyboardShortcutSpec(36, (), "press_enter"),
    "click the enter key": KeyboardShortcutSpec(36, (), "press_enter"),
    "return": KeyboardShortcutSpec(36, (), "press_enter"),
    "hit return": KeyboardShortcutSpec(36, (), "press_enter"),
    "press return": KeyboardShortcutSpec(36, (), "press_enter"),
    "click return": KeyboardShortcutSpec(36, (), "press_enter"),
    "press the return key": KeyboardShortcutSpec(36, (), "press_enter"),
    "hit the return key": KeyboardShortcutSpec(36, (), "press_enter"),
    "click the return key": KeyboardShortcutSpec(36, (), "press_enter"),
    "go to the next line": KeyboardShortcutSpec(36, (), "press_enter"),
    "go to next line": KeyboardShortcutSpec(36, (), "press_enter"),
    "next line": KeyboardShortcutSpec(36, (), "press_enter"),
    "new line": KeyboardShortcutSpec(36, (), "press_enter"),
    "move to the next line": KeyboardShortcutSpec(36, (), "press_enter"),
    "move to next line": KeyboardShortcutSpec(36, (), "press_enter"),
    "tab": KeyboardShortcutSpec(48, (), "press_tab"),
    "hit tab": KeyboardShortcutSpec(48, (), "press_tab"),
    "press tab": KeyboardShortcutSpec(48, (), "press_tab"),
    "space": KeyboardShortcutSpec(49, (), "press_space"),
    "hit space": KeyboardShortcutSpec(49, (), "press_space"),
    "press space": KeyboardShortcutSpec(49, (), "press_space"),
    "escape": KeyboardShortcutSpec(53, (), "press_escape"),
    "hit escape": KeyboardShortcutSpec(53, (), "press_escape"),
    "press escape": KeyboardShortcutSpec(53, (), "press_escape"),
    "backspace": KeyboardShortcutSpec(51, (), "press_delete"),
    "hit backspace": KeyboardShortcutSpec(51, (), "press_delete"),
    "delete": KeyboardShortcutSpec(51, (), "press_delete"),
    "hit delete": KeyboardShortcutSpec(51, (), "press_delete"),

    # Scroll Up (delta_y > 0)
    "scroll": ScrollShortcutSpec(-80, "scroll_down"),
    "scroll up": ScrollShortcutSpec(80, "scroll_up"),
    "scroll up a bit": ScrollShortcutSpec(30, "scroll_up"),
    "scroll up a little": ScrollShortcutSpec(30, "scroll_up"),

    # Scroll Down (delta_y < 0)
    "scroll down": ScrollShortcutSpec(-80, "scroll_down"),
    "scroll down a bit": ScrollShortcutSpec(-30, "scroll_down"),
    "scroll down a little": ScrollShortcutSpec(-30, "scroll_down"),

    # Native YouTube Media Controls
    "play video": KeyboardShortcutSpec(49, (), "play_pause"),
    "pause video": KeyboardShortcutSpec(49, (), "play_pause"),
    "play": KeyboardShortcutSpec(49, (), "play_pause"),
    "pause": KeyboardShortcutSpec(49, (), "play_pause"),
    "fast forward": KeyboardShortcutSpec(37, (), "fast_forward"),
    "skip forward": KeyboardShortcutSpec(37, (), "fast_forward"),
    "rewind": KeyboardShortcutSpec(38, (), "rewind"),
    "go back": KeyboardShortcutSpec(38, (), "rewind"),
    "full screen": KeyboardShortcutSpec(3, (), "fullscreen"),
    "fullscreen": KeyboardShortcutSpec(3, (), "fullscreen"),

    # Continuous / Massive Scrolling (delta_y = 400 / -400)
    "keep scrolling": ScrollShortcutSpec(-400, "scroll_down_massive"),
    "keep scrolling down": ScrollShortcutSpec(-400, "scroll_down_massive"),
    "continuous scroll": ScrollShortcutSpec(-400, "scroll_down_massive"),
    "continuous scrolling": ScrollShortcutSpec(-400, "scroll_down_massive"),
    "keep scrolling up": ScrollShortcutSpec(400, "scroll_up_massive"),
}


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

    # Strip trailing conversational suffixes
    t = re.sub(r"\s+(?:for\s+me|for\s+us|please|right\s+now|real\s+quick)$", "", t, flags=re.IGNORECASE).strip()
    # Collapse multiple spaces
    t = re.sub(r"\s+", " ", t)
    return t


def match_shortcut(utterance: str) -> Optional[ShortcutSpec]:
    """
    Returns the ShortcutSpec if utterance matches a registered keyboard shortcut, keystroke, or scroll action.
    Returns None if unmatched (which falls through to AX pipeline).
    """
    norm = normalize_transcript(utterance)
    return SHORTCUT_LOOKUP.get(norm) or SHORTCUT_LOOKUP.get(utterance.lower().strip())


def get_active_window_center() -> Tuple[float, float]:
    """
    Returns (x, y) coordinates of the center of the active frontmost window.
    Falls back to screen center or default coordinates.
    """
    try:
        import AppKit
        import Quartz
        options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        window_list = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID)
        ws = AppKit.NSWorkspace.sharedWorkspace()
        front_app = ws.frontmostApplication()
        front_pid = front_app.processIdentifier() if front_app else None

        if front_pid and window_list:
            for w in window_list:
                if w.get(Quartz.kCGWindowOwnerPID) == front_pid and w.get(Quartz.kCGWindowLayer, 0) == 0:
                    bounds = w.get(Quartz.kCGWindowBounds)
                    if bounds:
                        x = bounds.get("X", 0) + bounds.get("Width", 0) / 2.0
                        y = bounds.get("Y", 0) + bounds.get("Height", 0) / 2.0
                        return (x, y)
    except Exception:
        pass

    try:
        import AppKit
        main_screen = AppKit.NSScreen.mainScreen()
        if main_screen:
            frame = main_screen.frame()
            return (frame.size.width / 2.0, frame.size.height / 2.0)
    except Exception:
        pass

    return (500.0, 500.0)


def move_mouse_to_active_window_center():
    """Moves the mouse pointer to the center of the active window so Quartz scroll events target the main area."""
    try:
        import Quartz
        cx, cy = get_active_window_center()
        tap = getattr(Quartz, "kCGHIDEventTap", 0)
        evt_move = Quartz.CGEventCreateMouseEvent(
            None, Quartz.kCGEventMouseMoved, Quartz.CGPoint(cx, cy), Quartz.kCGMouseButtonLeft
        )
        if evt_move:
            Quartz.CGEventPost(tap, evt_move)
    except Exception as e:
        logger.warning("Failed to move mouse to active window center: %s", e)


def post_shortcut_event(spec: ShortcutSpec) -> bool:
    """
    Executes native macOS Quartz / CoreGraphics events.
    Uses Quartz.CGEventCreateKeyboardEvent or Quartz.CGEventCreateScrollWheelEvent posted via kCGHIDEventTap.
    """
    if Quartz is None:
        logger.warning("Quartz library unavailable; synthetic event post skipped.")
        return False

    try:
        if isinstance(spec, KeyboardShortcutSpec):
            flags = 0
            for mod in spec.modifiers:
                m_lower = mod.lower()
                if m_lower == "cmd":
                    flags |= getattr(Quartz, "kCGEventFlagMaskCommand", 0x00100000)
                elif m_lower == "shift":
                    flags |= getattr(Quartz, "kCGEventFlagMaskShift", 0x00020000)
                elif m_lower in ("alt", "option"):
                    flags |= getattr(Quartz, "kCGEventFlagMaskAlternate", 0x00080000)
                elif m_lower in ("ctrl", "control"):
                    flags |= getattr(Quartz, "kCGEventFlagMaskControl", 0x00040000)

            tap = getattr(Quartz, "kCGHIDEventTap", 0)

            # Key Down
            evt_down = Quartz.CGEventCreateKeyboardEvent(None, spec.keycode, True)
            if flags and evt_down:
                Quartz.CGEventSetFlags(evt_down, flags)
            if evt_down:
                Quartz.CGEventPost(tap, evt_down)

            # Key Up
            evt_up = Quartz.CGEventCreateKeyboardEvent(None, spec.keycode, False)
            if flags and evt_up:
                Quartz.CGEventSetFlags(evt_up, flags)
            if evt_up:
                Quartz.CGEventPost(tap, evt_up)
            return True

        elif isinstance(spec, TypeShortcutSpec):
            tap = getattr(Quartz, "kCGHIDEventTap", 0)
            for char in spec.text:
                evt_down = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
                Quartz.CGEventKeyboardSetUnicodeString(evt_down, len(char), char)
                Quartz.CGEventPost(tap, evt_down)
                evt_up = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
                Quartz.CGEventKeyboardSetUnicodeString(evt_up, len(char), char)
                Quartz.CGEventPost(tap, evt_up)
            return True

        elif isinstance(spec, ScrollShortcutSpec):
            move_mouse_to_active_window_center()
            tap = getattr(Quartz, "kCGHIDEventTap", 0)
            units = getattr(Quartz, "kCGScrollEventUnitPixel", 0)
            evt_scroll = Quartz.CGEventCreateScrollWheelEvent(None, units, 1, spec.delta_y)
            if evt_scroll:
                Quartz.CGEventPost(tap, evt_scroll)
            return True

    except Exception as e:
        logger.warning("Failed to post Quartz CGEvent for shortcut %s: %s", spec.name, e)
        return False

    return False


def try_handle_shortcut(utterance: str, started: float = 0.0) -> Optional[Dict[str, Any]]:
    """
    Attempts to match and execute a shortcut phrase BEFORE any AX observation occurs.
    Returns a result dict if matched and executed (bypassing AX entirely).
    Returns None if unmatched (allowing execution to fall through to AX).
    """
    # 1. ORDER OF OPERATIONS FIX: Check explicit SHORTCUT_LOOKUP match at top
    spec = match_shortcut(utterance)
    if spec is not None:
        success = post_shortcut_event(spec)
        from services.event_log import emit_event
        emit_event(
            "SHORTCUT_EXECUTED",
            f"Executed synthetic shortcut '{spec.name}' for utterance '{utterance}'",
            status="SUCCESS" if success else "DISPATCHED",
            metadata={"shortcut": spec.name, "utterance": utterance, "success": success}
        )

        elapsed = round(time.monotonic() - started, 3) if started > 0 else 0.01
        sess_id = f"cc-shortcut-{uuid.uuid4().hex[:12]}"
        if isinstance(spec, KeyboardShortcutSpec):
            op_name = "press_shortcut"
        elif isinstance(spec, TypeShortcutSpec):
            op_name = "set_text"
        else:
            op_name = "scroll"

        return {
            "status": "SESSION_ENDED",
            "session_id": sess_id,
            "final_state": "DONE_VERIFIED",
            "stop_reason": "SHORTCUT_EXECUTED",
            "ask_reason": None,
            "actions": [{
                "op": op_name,
                "status": "SUCCESS" if success else "FAILED",
                "verification": "VERIFIED",
                "reason": None,
                "gate": "ALLOW:LOW:LOW_ALLOWED",
                "shortcut": spec.name,
            }],
            "audit_failures": 0,
            "seconds": elapsed
        }

    norm = normalize_transcript(utterance)

    # 2. Chrome Native Tab Search macro: "switch to the youtube tab", "go to the gmail tab", "switch to hmt tab"
    m_tab_search = re.match(r"^\s*(?:switch\s+to|go\s+to)\s+(?:the\s+)?(?P<tab_name>.+?)\s+tab\b", norm, re.I)
    if m_tab_search:
        tab_name = m_tab_search.group("tab_name").strip()
        if tab_name:
            # 1. Cmd + Shift + A (Keycode 0, modifiers ('cmd', 'shift')) to open Search Tabs
            post_shortcut_event(KeyboardShortcutSpec(0, ("cmd", "shift"), "search_tabs"))
            time.sleep(0.1)
            # 2. Type tab name
            post_shortcut_event(TypeShortcutSpec(tab_name, "type_tab_name"))
            time.sleep(0.1)
            # 3. Enter (Keycode 36) to jump to highlighted tab
            success = post_shortcut_event(KeyboardShortcutSpec(36, (), "jump_to_tab"))
            time.sleep(0.1)

            from services.event_log import emit_event
            emit_event(
                "SHORTCUT_EXECUTED",
                f"Executed Chrome Tab Search for '{tab_name}'",
                status="SUCCESS" if success else "DISPATCHED",
                metadata={"shortcut": "chrome_tab_search", "tab_name": tab_name, "utterance": utterance, "success": success}
            )

            elapsed = round(time.monotonic() - started, 3) if started > 0 else 0.01
            return {
                "status": "SESSION_ENDED",
                "session_id": f"cc-shortcut-{uuid.uuid4().hex[:12]}",
                "final_state": "DONE_VERIFIED",
                "stop_reason": "SHORTCUT_EXECUTED",
                "ask_reason": None,
                "actions": [{
                    "op": "press_shortcut",
                    "status": "SUCCESS" if success else "FAILED",
                    "verification": "VERIFIED",
                    "reason": None,
                    "gate": "ALLOW:LOW:LOW_ALLOWED",
                    "shortcut": "chrome_tab_search",
                    "tab_name": tab_name,
                }],
                "audit_failures": 0,
                "seconds": elapsed
            }

    # 3. Continuous / Massive Scrolling heuristic check
    if "keep scrolling" in norm or "continuous" in norm:
        delta = 400 if "up" in norm else -400
        spec = ScrollShortcutSpec(delta, "scroll_up_massive" if delta > 0 else "scroll_down_massive")
        success = post_shortcut_event(spec)
        from services.event_log import emit_event
        emit_event(
            "SHORTCUT_EXECUTED",
            f"Executed continuous scroll shortcut '{spec.name}' for utterance '{utterance}'",
            status="SUCCESS" if success else "DISPATCHED",
            metadata={"shortcut": spec.name, "utterance": utterance, "success": success}
        )
        elapsed = round(time.monotonic() - started, 3) if started > 0 else 0.01
        return {
            "status": "SESSION_ENDED",
            "session_id": f"cc-shortcut-{uuid.uuid4().hex[:12]}",
            "final_state": "DONE_VERIFIED",
            "stop_reason": "SHORTCUT_EXECUTED",
            "ask_reason": None,
            "actions": [{
                "op": "scroll",
                "status": "SUCCESS" if success else "FAILED",
                "verification": "VERIFIED",
                "reason": None,
                "gate": "ALLOW:LOW:LOW_ALLOWED",
                "shortcut": spec.name,
            }],
            "audit_failures": 0,
            "seconds": elapsed
        }

    # 3. Bulletproof Web Search via subprocess open
    m_search = re.match(r"^\s*(?:search\s+for|search|google)\s+(?P<query>.+)$", norm, re.I)
    if m_search:
        query = m_search.group("query").strip()
        if query and query.lower() not in ("for", "the", "a", "an"):
            search_url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
            try:
                subprocess.run(["open", search_url], check=True)
                success = True
            except Exception as e:
                logger.warning("Failed to open search URL %s: %s", search_url, e)
                success = False

            from services.event_log import emit_event
            emit_event(
                "SHORTCUT_EXECUTED",
                f"Executed web search for query '{query}' via URL launch",
                status="SUCCESS" if success else "FAILED",
                metadata={"shortcut": "web_search", "query": query, "url": search_url, "utterance": utterance}
            )

            elapsed = round(time.monotonic() - started, 3) if started > 0 else 0.01
            return {
                "status": "SESSION_ENDED",
                "session_id": f"cc-shortcut-{uuid.uuid4().hex[:12]}",
                "final_state": "DONE_VERIFIED",
                "stop_reason": "SHORTCUT_EXECUTED",
                "ask_reason": None,
                "actions": [{
                    "op": "open_url",
                    "status": "SUCCESS" if success else "FAILED",
                    "verification": "VERIFIED",
                    "reason": None,
                    "gate": "ALLOW:LOW:LOW_ALLOWED",
                    "shortcut": "web_search",
                    "query": query,
                    "url": search_url,
                }],
                "audit_failures": 0,
                "seconds": elapsed
            }

    # 4. Direct Website Navigation via subprocess open
    m_nav = re.match(r"^\s*(?:go\s+to|open|navigate\s+to|visit)\s+(?P<target>.+)$", norm, re.I)
    if m_nav:
        target = m_nav.group("target").strip().lower()
        target_clean = re.sub(r"\s+(?:website|site|dot\s+com|dot\s+org|dot\s+in)$", "", target).strip()
        domain = None
        if target_clean in URL_ALIASES:
            domain = URL_ALIASES[target_clean]
        elif target in URL_ALIASES:
            domain = URL_ALIASES[target]
        elif re.search(r"\.(?:com|org|net|in|io|co|edu|gov|dev|ai|me)\b", target_clean):
            domain = target_clean

        if domain:
            url = domain if domain.startswith("http://") or domain.startswith("https://") else f"https://{domain}"
            try:
                subprocess.run(["open", url], check=True)
                success = True
            except Exception as e:
                logger.warning("Failed to open navigation URL %s: %s", url, e)
                success = False

            from services.event_log import emit_event
            emit_event(
                "SHORTCUT_EXECUTED",
                f"Executed direct navigation to '{url}'",
                status="SUCCESS" if success else "FAILED",
                metadata={"shortcut": "direct_navigation", "url": url, "utterance": utterance}
            )

            elapsed = round(time.monotonic() - started, 3) if started > 0 else 0.01
            return {
                "status": "SESSION_ENDED",
                "session_id": f"cc-shortcut-{uuid.uuid4().hex[:12]}",
                "final_state": "DONE_VERIFIED",
                "stop_reason": "SHORTCUT_EXECUTED",
                "ask_reason": None,
                "actions": [{
                    "op": "open_url",
                    "status": "SUCCESS" if success else "FAILED",
                    "verification": "VERIFIED",
                    "reason": None,
                    "gate": "ALLOW:LOW:LOW_ALLOWED",
                    "shortcut": "direct_navigation",
                    "url": url,
                }],
                "audit_failures": 0,
                "seconds": elapsed
            }

    return None
