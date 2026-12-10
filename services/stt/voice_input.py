"""
Push-to-talk voice input for one voice session: keys -> session microphone -> whisper -> guards -> the SAME
command path the browser used (identity check, router, gate, audit). Prints codes and numbers only.

Dictation ("type ...") is refused here until its read-back confirmation exists (DECISIONS.md #20 (3), #33):
a mis-heard dictation would be typed verbatim.
"""
import math
import statistics
import resource
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from services import debug_transcripts
from services.stt import transcript_session
from services.computer_control.fast_path import _TEXT
from services.stt.capture import SessionMic
from services.stt.engine import WhisperEngine
from services.stt.feedback import Feedback
from services.stt.panel import CLEAR_AFTER_S, LISTENING, NOT_HEARD, TRANSCRIBING, NullPanel, idle_text
from services.stt.ptt import Action, PushToTalk

WORKING_AFTER_S = 2.0          # DECISIONS.md #55: a command still running after this plays the "working" sound


def _daemon_timer(seconds: float, fn: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(seconds, fn)
    timer.daemon = True
    return timer


LEVEL_FLOOR_DBFS = -120.0     # DECISIONS.md #67: silence (or no audio) is reported as this, never -inf


def input_level(audio) -> Tuple[float, float]:
    """(rms_dbfs, peak_dbfs) of int16 audio, rounded to 0.1 dB; numbers only, never the audio."""
    import numpy as np
    x = np.asarray(audio, dtype=np.float64)
    if x.size == 0:
        return LEVEL_FLOOR_DBFS, LEVEL_FLOOR_DBFS
    rms, peak = float(np.sqrt(np.mean(x * x))) / 32768.0, float(np.max(np.abs(x))) / 32768.0

    def dbfs(v: float) -> float:
        return round(max(LEVEL_FLOOR_DBFS, 20.0 * math.log10(v)) if v > 0 else LEVEL_FLOOR_DBFS, 1)
    return dbfs(rms), dbfs(peak)


def peak_rss_mb() -> int:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20)   # bytes on macOS


def is_dictation(text: str) -> bool:
    m = _TEXT.match(text)
    return bool(m and m.group("text"))


class VoiceInput:
    """One per voice session. `run_command(text)` must return the service's COMMAND reply dict."""

    def __init__(self, engine: WhisperEngine, mic: SessionMic, ptt: PushToTalk,
                 run_command: Callable[[str], Dict[str, Any]], is_busy: Callable[[], bool],
                 feedback: Optional[Feedback] = None, clock: Callable[[], float] = time.monotonic,
                 emit: Callable[[str], None] = lambda line: print(line, flush=True), spawn: Optional[Callable] = None,
                 on_question_spoken: Callable[[], None] = lambda: None, timer: Callable = _daemon_timer,
                 panel=None):
        self.engine, self.mic, self.ptt = engine, mic, ptt
        self._run_command, self._external_busy = run_command, is_busy
        self.feedback, self.clock, self._emit = feedback or Feedback(), clock, emit
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self._on_question_spoken = on_question_spoken      # DECISIONS.md #51: the confirm window starts here
        self._timer = timer
        self.panel = panel or NullPanel()                  # DECISIONS.md #56: the on-screen transcript panel
        self._processing = False
        self._lock = threading.Lock()
        self._ticker: Optional[threading.Thread] = None
        self._open = False
        self._utterances = 0                               # DECISIONS.md #67: n= on STT_LEVEL, per session
        self.last_rms: Optional[float] = None              # DECISIONS.md #70: the level of the utterance being run
        self._spoken_levels = []                           # DECISIONS.md #73: levels of this session's spoken utterances
        self._median_before: Optional[float] = None

    # --- session lifetime (DECISIONS.md #30: the microphone is open for the whole session) ---

    def open(self) -> Optional[str]:
        self.feedback.self_test()                          # DECISIONS.md #51: TTS OK / TTS_UNAVAILABLE
        code = self.engine.load() or self.mic.open()
        self._emit(f"STT_SESSION {code or 'READY'} mode={self.ptt.mode} load_ms={self.engine.load_ms} "
                   f"peak_rss_mb={peak_rss_mb()}")
        if code:
            self.mic.close()
            return code
        self._open = True
        self._utterances = 0
        self._spoken_levels, self._median_before = [], None
        self.panel.idle(idle_text(self.ptt.mode))
        self._ticker = threading.Thread(target=self._tick_loop, daemon=True)
        self._ticker.start()
        return None

    def close(self) -> None:
        self._open = False
        self.ptt.cancel()
        self.panel.hide()
        self.mic.close()

    def _tick_loop(self) -> None:
        while self._open:
            self.tick()
            time.sleep(0.1)

    # --- key events (from the signed launcher's RegisterEventHotKey) ---

    def busy(self) -> bool:
        return self._processing or self._external_busy()

    def key_down(self) -> None:
        if self._open:
            action = self.ptt.key_down(self.clock(), busy=self.busy())
            self._emit(f"PTT_DOWN action={action.value}")          # DECISIONS.md #58: codes only
            self._apply(action)

    def key_up(self) -> None:
        if self._open:
            action = self.ptt.key_up(self.clock())
            self._emit(f"PTT_UP action={action.value}")
            self._apply(action)

    def tick(self) -> None:
        self._apply(self.ptt.tick(self.clock()))

    def _apply(self, action: Action) -> None:
        if action is Action.START:
            self.mic.begin()
            self.feedback.sound("start")
            self.panel.show(LISTENING)
        elif action is Action.BUSY:
            self.feedback.sound("busy")
            self._emit("STT_BUSY")
        elif action is Action.END:
            audio = self.mic.end()
            self.feedback.sound("end")
            self.panel.show(TRANSCRIBING)
            with self._lock:
                self._processing = True
            self._spawn(lambda: self._process(audio))

    # --- one utterance ---

    def session_median(self) -> Optional[float]:
        """DECISIONS.md #73: median input level of this session's earlier spoken utterances (None below 3)."""
        return self._median_before

    def _working(self) -> None:
        self._emit("WORKING")
        self.feedback.sound("working")

    def _process(self, audio) -> None:
        ran_command, spoken = False, None
        try:
            self._utterances += 1
            rms, peak = input_level(audio)                 # DECISIONS.md #67: numbers only, before decoding
            self.last_rms = rms
            self._emit(f"STT_LEVEL n={self._utterances} rms_dbfs={rms:.1f} peak_dbfs={peak:.1f} "
                       f"audio_ms={round(len(audio) / 16)}")
            result = self.engine.transcribe(audio)
            self._emit(f"STT {result.code or 'OK'} audio_ms={result.audio_ms} decode_ms={result.decode_ms} "
                       f"peak_rss_mb={peak_rss_mb()}")
            if result.code:
                self.panel.show(NOT_HEARD)
                self.feedback.sound("refused")
                return
            # DECISIONS.md #73: the median of the EARLIER spoken utterances (no-speech presses excluded), then this one
            self._median_before = statistics.median(self._spoken_levels) if len(self._spoken_levels) >= 3 else None
            self._spoken_levels.append(self.last_rms)
            self.panel.show(result.text)                   # #56: shown on screen only, never logged
            if transcript_session.enabled():               # DECISIONS.md #71: written to the temp file, never run
                from services.computer_control_router import parsed_commands, verb_class
                verbs = ",".join(verb_class(c) for c in parsed_commands(result.text)) or "NONE"
                transcript_session.record(self._utterances, verbs, result.text)
                self._emit(f"TRANSCRIPT_SESSION n={self._utterances} verbs={verbs}")
                return
            debug_transcripts.record("whisper_heard", text=result.text)       # opt-in only (DECISIONS.md #28)
            if is_dictation(result.text):
                self._emit("STT_REFUSED DICTATION_CONFIRMATION_NOT_BUILT")
                self.feedback.say("Typing by voice needs a read-back confirmation, which is not built yet.")
                return
            working = self._timer(WORKING_AFTER_S, self._working)
            working.start()
            try:
                reply = self._run_command(result.text)
            finally:
                working.cancel()
            ran_command = True
            status = reply.get("status")
            if status == "OK":
                self.feedback.sound("done")
                if reply.get("say"):                       # DECISIONS.md #59: only when the service asks for it
                    spoken = self.feedback.say(str(reply["say"]))
            elif status in ("ASKING", "CLARIFICATION_NEEDED"):
                spoken = self.feedback.say(str(reply.get("ask_reason") or "Which one do you mean?"), question=True)
                if reply.get("confirm_pending"):           # DECISIONS.md #51: the 15 s starts when playback ends
                    self.feedback.wait(spoken)
                    self._emit("SAY_END")
                    self._on_question_spoken()
                    spoken = None                          # already finished playing
            else:
                spoken = self.feedback.say(str(reply.get("error") or "That did not work."))
        finally:
            self.panel.clear_after(CLEAR_AFTER_S)
            with self._lock:
                self._processing = False
        if ran_command and spoken is not None:
            self.feedback.wait(spoken)                     # #58: "ready" never plays over Evie's own reply
        if ran_command and self._open and not self.busy() and not self.ptt.capturing:
            self.feedback.sound("ready")              # DECISIONS.md #36: the lock is free; the next press is accepted
