"""
The whisper engine: loads the frozen small model ONCE by file path (no download path exists: pywhispercpp only
downloads when given a model name), then transcribes one utterance at a time with a hard decode deadline.
Returns codes; the transcript goes only to the caller, never to a log.
"""
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

import numpy as np

from services.stt import config, guards
from services.stt.trim import trim_to_speech


@dataclass(frozen=True)
class SttResult:
    text: Optional[str]          # None unless code is None
    code: Optional[str]          # None = a usable transcript
    audio_ms: int = 0
    decode_ms: int = 0


def _real_model_factory(path: str, prompt: str) -> Any:
    from pywhispercpp.model import Model
    return Model(path, redirect_whispercpp_logs_to=None, context_params={"use_gpu": config.USE_GPU},
                 n_threads=config.N_THREADS, language=config.LANGUAGE, print_progress=False, print_realtime=False,
                 no_context=True, single_segment=True, initial_prompt=prompt)


class WhisperEngine:
    def __init__(self, model_factory: Callable[[str, str], Any] = _real_model_factory,
                 clock: Callable[[], float] = time.monotonic, model_path: Optional[str] = None,
                 verify_hash: Callable[[str], str] = config.sha256):
        self._factory, self._clock, self._verify_hash = model_factory, clock, verify_hash
        self.model_path = model_path or config.model_path()
        self._model: Any = None
        self.load_ms = 0

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> Optional[str]:
        """None when ready; otherwise a code (the engine then refuses every utterance)."""
        if self._model is not None:
            return None
        if not os.path.isfile(self.model_path):
            return "STT_MODEL_MISSING"
        if self._verify_hash(self.model_path) != config.MODEL_SHA256:
            return "STT_MODEL_HASH_MISMATCH"
        try:
            prompt = config.load_prompt().text
        except ValueError as e:
            return str(e)
        start = self._clock()
        self._model = self._factory(self.model_path, prompt)
        self.load_ms = round((self._clock() - start) * 1000)
        return None

    def transcribe(self, audio: np.ndarray) -> SttResult:
        """int16 mono 16 kHz in. Trim -> length guard -> decode with a 2 s deadline -> text guards."""
        if self._model is None:
            return SttResult(None, "STT_NOT_LOADED")
        audio = trim_to_speech(np.asarray(audio, dtype=np.int16))
        audio_ms = round(len(audio) * 1000 / config.SAMPLE_RATE)
        code = guards.audio_code(len(audio))
        if code:
            return SttResult(None, code, audio_ms)
        deadline = self._clock() + config.DECODE_TIMEOUT_S
        start = self._clock()
        try:
            segments = self._model.transcribe(audio.astype(np.float32) / 32768.0,
                                              abort_callback=lambda: self._clock() > deadline)
        except Exception as e:
            return SttResult(None, f"STT_DECODE_FAILED:{type(e).__name__}"[:60], audio_ms)
        decode_ms = round((self._clock() - start) * 1000)
        if self._clock() > deadline:
            return SttResult(None, "STT_TIMEOUT", audio_ms, decode_ms)
        text = " ".join(getattr(s, "text", "") for s in segments or ()).strip()
        code = guards.text_code(text)
        return SttResult(None if code else text, code, audio_ms, decode_ms)
