"""
The frozen energy trim (DECISIONS.md #21): webrtcvad marked room noise as speech on the built-in mic (#20), so
clips are trimmed by frame energy. VAD only trims; push-to-talk release ends the utterance (#20 (1)).
"""
import numpy as np

from services.stt.config import SAMPLE_RATE

FRAME = SAMPLE_RATE * 30 // 1000
FLOOR_PERCENTILE = 10
ABOVE_FLOOR_DB = 15.0
PRE_PAD, POST_PAD = SAMPLE_RATE * 200 // 1000, SAMPLE_RATE * 300 // 1000


def trim_to_speech(audio: np.ndarray) -> np.ndarray:
    """int16 mono at 16 kHz in, the first-to-last speech frame (+200 ms before, +300 ms after) out."""
    n = len(audio) // FRAME
    if n == 0:
        return audio
    frames = audio[: n * FRAME].astype(np.float64).reshape(n, FRAME)
    db = 10 * np.log10(np.mean(frames**2, axis=1) + 1e-9)
    speech = np.flatnonzero(db >= np.percentile(db, FLOOR_PERCENTILE) + ABOVE_FLOOR_DB)
    if len(speech) == 0:
        return audio
    start = max(0, speech[0] * FRAME - PRE_PAD)
    end = min(len(audio), (speech[-1] + 1) * FRAME + POST_PAD)
    return audio[start:end]
