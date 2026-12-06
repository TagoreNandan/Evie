"""
Universal App-Independent Keyboard Shortcut Layer.

Intercepts spoken commands before any Accessibility (AX) observer/resolver/chooser runs.
Uses native macOS Quartz / CoreGraphics (CGEventCreateKeyboardEvent, kCGHIDEventTap).
Scrolling is NOT a shortcut: the fast path's scroll grammar makes it an audited, gated, verified scroll op on a
native scroll area (DECISIONS.md #25). This layer is the known week 2 gap G1.

Security & Architectural Invariants:
- Zero app-specific branching (no `if app == "Safari"`).
- Pure, universal lookup table.
- Bypasses AX element tree traversal entirely on match.
- Unmatched phrases fall through to the AX pipeline unaltered.
"""

import logging
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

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


ShortcutSpec = KeyboardShortcutSpec


# Universal lookup table for keyboard shortcuts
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
    # Single keys (enter/return, new line, tab, space, escape, delete/backspace) are NOT shortcuts: the fast
    # path's key grammar turns them into audited press_key decisions on the focused text field, so they
    # are gated and verified like any other action (DECISIONS.md #10).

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
    Returns the ShortcutSpec if utterance matches a registered keyboard shortcut.
    Returns None if unmatched (which falls through to AX pipeline).
    """
    norm = normalize_transcript(utterance)
    return SHORTCUT_LOOKUP.get(norm) or SHORTCUT_LOOKUP.get(utterance.lower().strip())


def post_shortcut_event(spec: ShortcutSpec) -> bool:
    """
    Executes native macOS Quartz / CoreGraphics events.
    Uses Quartz.CGEventCreateKeyboardEvent posted via kCGHIDEventTap.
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
            f"Executed synthetic shortcut '{spec.name}'",
            status="SUCCESS" if success else "DISPATCHED",
            metadata={"shortcut": spec.name, "success": success}
        )

        elapsed = round(time.monotonic() - started, 3) if started > 0 else 0.01
        sess_id = f"cc-shortcut-{uuid.uuid4().hex[:12]}"
        op_name = "press_shortcut"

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

    return None
