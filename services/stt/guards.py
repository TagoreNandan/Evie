"""
Ruling #22 guards: a transcript that is not plainly one command never reaches the router. Each refusal is a code.
"""
import re
from typing import Optional

from services.stt.config import MAX_UTTERANCE_S, MIN_UTTERANCE_S, SAMPLE_RATE

COMMAND_VERBS = frozenset({"open", "switch", "quit", "close", "click", "press", "type", "scroll", "select", "copy",
                           "paste", "tap"})
_NON_SPEECH = re.compile(r"^\s*[\(\[\*♪].*[\)\]\*♪]\s*[.!?]*\s*$", re.S)   # "(microphone static)", "[BLANK_AUDIO]"
_WORD = re.compile(r"[a-z0-9']+")


def audio_code(n_samples: int) -> Optional[str]:
    seconds = n_samples / SAMPLE_RATE
    if seconds < MIN_UTTERANCE_S:
        return "STT_TOO_SHORT"
    if seconds > MAX_UTTERANCE_S + 0.05:
        return "STT_TOO_LONG"
    return None


def text_code(text: Optional[str]) -> Optional[str]:
    """None when the transcript may go to the router; otherwise the refusal code."""
    stripped = (text or "").strip()
    if not stripped or _NON_SPEECH.match(stripped) or not _WORD.search(stripped.lower()):
        return "STT_NO_SPEECH"
    words = _WORD.findall(stripped.lower())
    first = words[0]
    if first in COMMAND_VERBS and first != "type" and first in words[1:]:
        return "STT_REPEATED_VERB"                      # "Quit, note, quit." (ruling #22 decode loop)
    return None
