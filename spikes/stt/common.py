"""Shared helpers for the STT spike: paths, phrases, offline guard, word-accuracy scoring."""
import json
import os
import re
import socket

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(HERE, "models")
OUT_DIR = os.path.join(HERE, "out")
CLIPS_DIR = os.path.join(OUT_DIR, "clips")
SAMPLE_RATE = 16000
MODELS = {"base": "ggml-base.bin", "small": "ggml-small.bin"}  # multilingual only, never .en (TRD 14.2)


def phrases(path: str = "phrases.json") -> list[tuple[str, str]]:
    """[(text, kind)]: phrases.json is a plain list of commands; phrases2.json has "command" and "dictation" lists."""
    with open(os.path.join(HERE, path), encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return [(text, "command") for text in data]
    return [(text, kind) for kind in ("command", "dictation") for text in data.get(kind, [])]


def clip_name(n: int, take: int, takes: int) -> str:
    return f"{n:02}.wav" if takes == 1 else f"{n:02}-t{take}.wav"


class NetworkBlocked(RuntimeError):
    pass


def block_network() -> None:
    """Refuse every non-Unix socket connection and DNS lookup in this process."""
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def guarded(real):
        def call(self, *args, **kwargs):
            if self.family != socket.AF_UNIX:
                raise NetworkBlocked(f"outbound connection refused (family={self.family})")
            return real(self, *args, **kwargs)
        return call

    def no_dns(*_args, **_kwargs):
        raise NetworkBlocked("DNS lookup refused")

    socket.socket.connect = guarded(real_connect)
    socket.socket.connect_ex = guarded(real_connect_ex)
    socket.getaddrinfo = no_dns
    socket.gethostbyname = no_dns


def words(text: str) -> list[str]:
    text = text.lower().replace("’", "'")
    return re.sub(r"[^a-z0-9' ]+", " ", text).split()


def compact(text: str) -> str:
    """Lowercase letters and digits only, so "photobooth" == "Photo Booth" and "dont" == "don't"."""
    return "".join(words(text)).replace("'", "")


def word_errors(reference: str, hypothesis: str) -> tuple[int, int]:
    """(word edit distance, reference word count). Word accuracy = 1 - errors / count."""
    ref, hyp = words(reference), words(hypothesis)
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1], len(ref)
