"""
Record the 10 spike phrases from the default microphone, trimmed by webrtcvad.

    cd ~/Desktop/Evie && python3 spikes/stt/record.py            # all 10
    cd ~/Desktop/Evie && python3 spikes/stt/record.py 4          # redo phrase 4 only
    cd ~/Desktop/Evie && python3 spikes/stt/record.py --phrases phrases2.json --takes 2 --out out/clips_set2

For each phrase: press Enter, say it once, stop talking (with --takes 2, each phrase twice in a row). Recording
starts at the first speech (with 300 ms pre-roll so the first syllable is kept) and stops after 800 ms of silence.
Writes <out>/NN.wav, or NN-tK.wav with --takes (16 kHz mono, local only, gitignored). Prints durations only. First run
asks for Microphone access for your terminal app.
"""
import argparse
import collections
import os
import queue

import numpy as np
import sounddevice as sd
import soundfile as sf
import webrtcvad

from common import CLIPS_DIR, HERE, SAMPLE_RATE, clip_name, phrases

FRAME_MS = 30
FRAME = SAMPLE_RATE * FRAME_MS // 1000
PRE_ROLL = 300 // FRAME_MS
START_VOICED = 3                 # voiced frames in a row that count as speech starting
END_SILENCE = 800 // FRAME_MS
WAIT_LIMIT = 8000 // FRAME_MS    # give up if no speech within 8 s
SPEECH_LIMIT = 6000 // FRAME_MS  # cut off after 6 s of speech
VAD_MODE = 2


def record_one() -> np.ndarray | None:
    vad = webrtcvad.Vad(VAD_MODE)
    frames: queue.Queue = queue.Queue()
    pre = collections.deque(maxlen=PRE_ROLL)
    kept: list[bytes] = []
    voiced_run = silence_run = waited = 0
    started = False
    with sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME,
                           callback=lambda data, n, t, status: frames.put(bytes(data))):
        while True:
            frame = frames.get()
            if len(frame) != FRAME * 2:
                continue
            voiced = vad.is_speech(frame, SAMPLE_RATE)
            if not started:
                pre.append(frame)
                voiced_run = voiced_run + 1 if voiced else 0
                waited += 1
                if voiced_run >= START_VOICED:
                    started, kept = True, list(pre)
                elif waited >= WAIT_LIMIT:
                    return None
                continue
            kept.append(frame)
            silence_run = 0 if voiced else silence_run + 1
            if silence_run >= END_SILENCE or len(kept) >= SPEECH_LIMIT:
                break
    trailing = max(0, silence_run - 300 // FRAME_MS)  # keep 300 ms of the trailing silence
    return np.frombuffer(b"".join(kept[: len(kept) - trailing]), dtype=np.int16)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("only", nargs="?", type=int, help="record just this phrase number (all its takes)")
    parser.add_argument("--phrases", default="phrases.json")
    parser.add_argument("--takes", type=int, default=1)
    parser.add_argument("--out", default=CLIPS_DIR, help="clip directory (relative paths are under spikes/stt)")
    args = parser.parse_args()
    out_dir = os.path.join(HERE, args.out)
    items = list(enumerate(phrases(args.phrases), 1))
    if args.only:
        items = [items[args.only - 1]]
    os.makedirs(out_dir, exist_ok=True)
    print(f"input device: {sd.query_devices(kind='input')['name']}")
    for (n, (phrase, kind)), take in ((item, t) for item in items for t in range(1, args.takes + 1)):
        label = f"{n:02}" + (f" take {take}/{args.takes}" if args.takes > 1 else "")
        while True:
            input(f"\n[{label}] ({kind}) Press Enter, then say:  {phrase}")
            audio = record_one()
            if audio is None:
                print("     no speech heard in 8 s; try again")
                continue
            peak = int(np.abs(audio).max())
            print(f"     captured {len(audio) * 1000 // SAMPLE_RATE} ms, peak {peak}/32767"
                  + ("  (quiet: move closer?)" if peak < 3000 else ""))
            if input("     Enter = keep, r = redo: ").strip().lower() != "r":
                sf.write(os.path.join(out_dir, clip_name(n, take, args.takes)), audio, SAMPLE_RATE, subtype="PCM_16")
                break
    print(f"\nsaved to {out_dir}")


if __name__ == "__main__":
    main()
