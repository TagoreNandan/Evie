"""
Audible feedback for push-to-talk (PRD: earcon when listening starts and ends): local system sounds and local
text-to-speech for Evie's own questions and errors. Never speaks or logs the user's transcript.

DECISIONS.md #51: speech uses an explicit voice (setting `tts_voice`, default Samantha; the system default voice
rendered empty audio on this Mac), a startup self-test renders a phrase and checks it is not empty (else
TTS_UNAVAILABLE and a distinct question sound replaces speech), and every spoken reply logs `SAY` (never the text).
"""
import os
import subprocess
import tempfile
from typing import Any, Callable, Optional, Sequence

SOUNDS = {
    "start": "/System/Library/Sounds/Tink.aiff",
    "end": "/System/Library/Sounds/Pop.aiff",
    "busy": "/System/Library/Sounds/Basso.aiff",
    "refused": "/System/Library/Sounds/Funk.aiff",
    "done": "/System/Library/Sounds/Glass.aiff",
    "ready": "/System/Library/Sounds/Purr.aiff",          # DECISIONS.md #36: the command lock is free again
    "question": "/System/Library/Sounds/Hero.aiff",       # DECISIONS.md #51: a question that could not be spoken
    "working": "/System/Library/Sounds/Morse.aiff",       # DECISIONS.md #55: a command is still running after 2 s
}
DEFAULT_VOICE = "Samantha"
SELF_TEST_PHRASE = "Ready."
MIN_SELF_TEST_S = 0.2
SPEECH_WAIT_S = 15.0


def _spawn(argv: Sequence[str]) -> Optional[Any]:
    try:
        return subprocess.Popen(list(argv), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def _render_seconds(voice: str, phrase: str) -> float:
    """Render phrase with voice to a temporary file (nothing plays) and return its length in seconds (0 = empty)."""
    import soundfile as sf
    fd, path = tempfile.mkstemp(suffix=".aiff")
    os.close(fd)
    try:
        subprocess.run(["/usr/bin/say", "-v", voice, "-o", path, phrase], check=True, timeout=20,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        info = sf.info(path)
        return info.frames / info.samplerate if info.samplerate else 0.0
    finally:
        os.unlink(path)


class Feedback:
    def __init__(self, run: Callable[[Sequence[str]], Optional[Any]] = _spawn, voice: str = DEFAULT_VOICE,
                 emit: Callable[[str], None] = lambda line: print(line, flush=True),
                 render: Callable[[str, str], float] = _render_seconds):
        self._run, self.voice, self._emit, self._render = run, voice, emit, render
        self.tts_ok = True                                 # until the self-test says otherwise

    def self_test(self) -> bool:
        """Render a short phrase with the configured voice; an empty or failed render disables speech."""
        try:
            seconds = self._render(self.voice, SELF_TEST_PHRASE)
        except Exception:
            seconds = 0.0
        self.tts_ok = seconds >= MIN_SELF_TEST_S
        self._emit(f"TTS {'OK' if self.tts_ok else 'TTS_UNAVAILABLE'} voice={self.voice} ms={round(seconds * 1000)}")
        return self.tts_ok

    def sound(self, name: str) -> Optional[Any]:
        return self._run(["/usr/bin/afplay", SOUNDS[name]])

    def say(self, text: str, question: bool = False) -> Optional[Any]:
        """Evie's own reply (a question or an error), spoken locally; returns a handle to wait on."""
        if not text:
            return None
        if not self.tts_ok:                                # TTS_UNAVAILABLE: a sound instead of silence
            self._emit("SAY_SKIPPED TTS_UNAVAILABLE")
            return self.sound("question" if question else "refused")
        self._emit("SAY")                                  # the text is never logged
        return self._run(["/usr/bin/say", "-v", self.voice, text[:200]])

    @staticmethod
    def wait(handle: Optional[Any], timeout: float = SPEECH_WAIT_S) -> None:
        """Block until a spoken reply (or its replacement sound) has finished playing."""
        if handle is not None and hasattr(handle, "wait"):
            try:
                handle.wait(timeout=timeout)
            except Exception:
                pass
