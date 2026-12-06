"""
Push-to-talk state machine (DECISIONS.md #29). Pure: events in, one action out; the caller does the audio.

  hold   : key down starts an utterance, key up ends it (ruling #20 (1): release ends the utterance).
  toggle : a press starts it, the next press ends it; key up is ignored.
  both   : an utterance ends by itself at MAX_UTTERANCE_S (8 s).
  busy   : a press while a command is still running is refused with BUSY and dropped, never queued.
"""
from enum import Enum
from typing import Optional

from services.stt.config import MAX_UTTERANCE_S

MODES = ("hold", "toggle")


class Action(str, Enum):
    START = "START"          # begin capturing (keep the pre-roll)
    END = "END"              # stop capturing and process the utterance
    BUSY = "BUSY"            # refused: a command is running
    NONE = "NONE"


class PushToTalk:
    def __init__(self, mode: str = "hold", max_s: float = MAX_UTTERANCE_S):
        if mode not in MODES:
            raise ValueError("PTT_MODE_INVALID")
        self.mode, self.max_s = mode, max_s
        self.capturing_since: Optional[float] = None
        self._busy_press = False                       # the key that was refused is still down (hold mode)

    @property
    def capturing(self) -> bool:
        return self.capturing_since is not None

    def key_down(self, now: float, busy: bool) -> Action:
        if self.capturing:
            if self.mode == "toggle":
                self.capturing_since = None
                return Action.END
            return Action.NONE                         # key repeat while holding
        if busy:
            self._busy_press = True
            return Action.BUSY
        self.capturing_since = now
        return Action.START

    def key_up(self, now: float) -> Action:
        if self._busy_press:
            self._busy_press = False
            return Action.NONE
        if self.mode == "hold" and self.capturing:
            self.capturing_since = None
            return Action.END
        return Action.NONE

    def tick(self, now: float) -> Action:
        if self.capturing and now - self.capturing_since >= self.max_s:
            self.capturing_since = None
            return Action.END                          # 8 s cap: hold and toggle both end here
        return Action.NONE

    def cancel(self) -> None:
        self.capturing_since = None
        self._busy_press = False
