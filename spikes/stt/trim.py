"""
Trim recorded clips to speech by frame energy (webrtcvad marked ~97% of frames as speech on this mic, ruling #20).

    cd ~/Desktop/Evie && python3 spikes/stt/trim.py            # out/clips -> out/clips_trimmed

Noise floor = 10th percentile of 30 ms frame energy; speech = frames at least 15 dB above it. Keeps the first to
last speech frame with 200 ms before and 300 ms after. Parameters were fixed before any trimmed clip was scored.
Prints durations only.
"""
import os
import sys

import numpy as np
import soundfile as sf

from common import CLIPS_DIR, OUT_DIR, SAMPLE_RATE

FRAME = SAMPLE_RATE * 30 // 1000
FLOOR_PERCENTILE = 10
ABOVE_FLOOR_DB = 15.0
PRE_PAD, POST_PAD = SAMPLE_RATE * 200 // 1000, SAMPLE_RATE * 300 // 1000


def trim_to_speech(audio: np.ndarray) -> np.ndarray:
    n = len(audio) // FRAME
    frames = audio[: n * FRAME].astype(np.float64).reshape(n, FRAME)
    db = 10 * np.log10(np.mean(frames**2, axis=1) + 1e-9)
    speech = np.flatnonzero(db >= np.percentile(db, FLOOR_PERCENTILE) + ABOVE_FLOOR_DB)
    if len(speech) == 0:
        return audio
    start = max(0, speech[0] * FRAME - PRE_PAD)
    end = min(len(audio), (speech[-1] + 1) * FRAME + POST_PAD)
    return audio[start:end]


def main() -> None:
    src = sys.argv[1] if len(sys.argv) > 1 else CLIPS_DIR
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(OUT_DIR, "clips_trimmed")
    os.makedirs(dst, exist_ok=True)
    for name in sorted(os.listdir(src)):
        if name.endswith(".wav"):
            audio, rate = sf.read(os.path.join(src, name), dtype="int16")
            trimmed = trim_to_speech(audio)
            sf.write(os.path.join(dst, name), trimmed, rate, subtype="PCM_16")
            print(f"{name}: {len(audio) * 1000 // rate} -> {len(trimmed) * 1000 // rate} ms")


if __name__ == "__main__":
    main()
