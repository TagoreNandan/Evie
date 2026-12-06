"""
The session microphone (DECISIONS.md #30): one 16 kHz mono stream, open from session START to STOP, so a press
never waits for the device and the first syllable is kept by a 300 ms pre-roll. Audio is held in memory only
while capturing and handed to the engine; it is never written to disk.
"""
import collections
import threading
from typing import Any, Callable, Optional

import numpy as np

from services.stt.config import MAX_UTTERANCE_S, SAMPLE_RATE

FRAME = SAMPLE_RATE * 30 // 1000
PRE_ROLL_FRAMES = 300 // 30
MAX_FRAMES = int(MAX_UTTERANCE_S * 1000 // 30) + PRE_ROLL_FRAMES


def _real_stream(callback: Callable[[bytes], None]) -> Any:
    import sounddevice as sd
    return sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME,
                             callback=lambda data, frames, time_info, status: callback(bytes(data)))


class SessionMic:
    def __init__(self, stream_factory: Callable[[Callable[[bytes], None]], Any] = _real_stream):
        self._factory = stream_factory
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

    def close(self) -> None:
        stream, self._stream = self._stream, None
        with self._lock:
            self._frames = None
            self._pre.clear()
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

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
