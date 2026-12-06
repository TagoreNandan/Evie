"""
The frozen speech config (DECISIONS.md #21; v1 prompt restored by #47 after v2 regressed). Every value here is pinned by a test to
spikes/stt/frozen.json; changing one is a new ruling and a new held-out run, never a tweak.
"""
import hashlib
import os
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))

SAMPLE_RATE = 16000
MODEL_FILE = "ggml-small.bin"                            # multilingual small; never an .en model (TRD 14.2)
MODEL_SHA256 = "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"
PROMPT_FILE = os.path.join(HERE, "prompt.txt")
PROMPT_SHA256 = "5195707fb05fbc1620246f30d058bbcaa5e57d1413fe2b846661c7d162022e29"   # v1, restored by #47
USE_GPU = True                                          # Metal
N_THREADS = 4
LANGUAGE = "en"

DECODE_TIMEOUT_S = 2.0                                  # DECISIONS.md #31
MIN_UTTERANCE_S = 0.2                                   # DECISIONS.md #22 guards
MAX_UTTERANCE_S = 8.0                                   # hold and toggle both end here (DECISIONS.md #29)


def models_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".evie", "models", "whisper")


def model_path() -> str:
    return os.path.join(models_dir(), MODEL_FILE)


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Prompt:
    text: str


def load_prompt() -> Prompt:
    """The frozen initial_prompt; refuses a prompt that differs from the frozen hash."""
    if sha256(PROMPT_FILE) != PROMPT_SHA256:
        raise ValueError("STT_PROMPT_HASH_MISMATCH")
    with open(PROMPT_FILE, encoding="utf-8") as f:
        return Prompt(f.read().strip())
