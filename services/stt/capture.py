"""
The session microphone (DECISIONS.md #30): one 16 kHz mono stream, open from session START to STOP, so a press
never waits for the device and the first syllable is kept by a 300 ms pre-roll. Audio is held in memory only
while capturing and handed to the engine; it is never written to disk.

DECISIONS.md #52: stopping the stream can hang inside CoreAudio (AudioOutputUnitStop), so it runs on its own thread
with a timeout; on a hang Evie logs MIC_STOP_TIMEOUT and abandons the stream instead of blocking its caller.
"""
import collections
import threading
from typing import Any, Callable, Optional

import numpy as np

from services.stt.config import MAX_UTTERANCE_S, SAMPLE_RATE

FRAME = SAMPLE_RATE * 30 // 1000
PRE_ROLL_FRAMES = 300 // 30
MAX_FRAMES = int(MAX_UTTERANCE_S * 1000 // 30) + PRE_ROLL_FRAMES
STOP_TIMEOUT_S = 2.0


def _real_stream(callback: Callable[[bytes], None]) -> Any:
    import sounddevice as sd
    return sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME,
                             callback=lambda data, frames, time_info, status: callback(bytes(data)))


class SessionMic:
    def __init__(self, stream_factory: Callable[[Callable[[bytes], None]], Any] = _real_stream,
                 stop_timeout_s: float = STOP_TIMEOUT_S,
                 emit: Callable[[str], None] = lambda line: print(line, flush=True)):
        self._factory, self._stop_timeout_s, self._emit = stream_factory, stop_timeout_s, emit
        self._stream: Any = None
        self._lock = threading.Lock()
        self._pre = collections.deque(maxlen=PRE_ROLL_FRAMES)
        self._frames: Optional[list] = None

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self) -> Optional[str]:
        if self._stream is not None:
            return None
        try:
            self._stream = self._factory(self._on_audio)
            self._stream.start()
        except Exception as e:                         # no device, or Microphone permission denied
            self._stream = None
            return f"MIC_OPEN_FAILED:{type(e).__name__}"[:60]
        return None

    def close(self) -> Optional[str]:
        """Stop the stream, waiting at most stop_timeout_s; returns MIC_STOP_TIMEOUT if it was abandoned."""
        stream, self._stream = self._stream, None
        with self._lock:
            self._frames = None
            self._pre.clear()
        if stream is None:
            return None
        stopped = threading.Event()

        def stop() -> None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
            finally:
                stopped.set()
        threading.Thread(target=stop, daemon=True, name="mic-stop").start()
        if stopped.wait(self._stop_timeout_s):
            return None
        self._emit(f"MIC_STOP_TIMEOUT after_ms={round(self._stop_timeout_s * 1000)}")   # the stream is abandoned
        return "MIC_STOP_TIMEOUT"

    def _on_audio(self, data: bytes) -> None:
        with self._lock:
            if self._frames is not None:
                if len(self._frames) < MAX_FRAMES:
                    self._frames.append(data)
            else:
                self._pre.append(data)

    def begin(self) -> None:
        with self._lock:
            self._frames = list(self._pre)
            self._pre.clear()

    def end(self) -> np.ndarray:
        with self._lock:
            frames, self._frames = self._frames or [], None
        return np.frombuffer(b"".join(frames), dtype=np.int16) if frames else np.zeros(0, dtype=np.int16)
