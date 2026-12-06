"""
Audible feedback for push-to-talk (PRD: earcon when listening starts and ends): local system sounds and local
text-to-speech for Evie's own questions and errors. Never speaks or logs the user's transcript.
"""
import subprocess
from typing import Callable, Sequence

SOUNDS = {
    "start": "/System/Library/Sounds/Tink.aiff",
    "end": "/System/Library/Sounds/Pop.aiff",
    "busy": "/System/Library/Sounds/Basso.aiff",
    "refused": "/System/Library/Sounds/Funk.aiff",
    "done": "/System/Library/Sounds/Glass.aiff",
    "ready": "/System/Library/Sounds/Purr.aiff",          # DECISIONS.md #36: the command lock is free again
}


def _spawn(argv: Sequence[str]) -> None:
    try:
        subprocess.Popen(list(argv), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


class Feedback:
    def __init__(self, run: Callable[[Sequence[str]], None] = _spawn):
        self._run = run

    def sound(self, name: str) -> None:
        self._run(["/usr/bin/afplay", SOUNDS[name]])

    def say(self, text: str) -> None:
        """Evie's own reply (a question or an error), spoken locally."""
        if text:
            self._run(["/usr/bin/say", text[:200]])
