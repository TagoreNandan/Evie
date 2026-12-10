"""
One-off transcript session (DECISIONS.md #71), owner-approved, outside the benchmark.

OFF unless EVIE_TRANSCRIPT_SESSION=1 is in the process environment (the signed launcher passes it only when exactly
"1"). When on, each push-to-talk utterance appends "n<TAB>verb classes<TAB>raw transcript" to ~/evie_transcripts_tmp.txt
(mode 0600) and is NOT run: no screen read, no action, no audit row, nothing in evie.db. The owner deletes the file and
turns the flag off after the session. With the flag off this module writes nothing (hard rule 6 unchanged).
"""
import os

ENV = "EVIE_TRANSCRIPT_SESSION"
DEFAULT_PATH = os.path.expanduser("~/evie_transcripts_tmp.txt")
PATH = DEFAULT_PATH


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def record(n: int, verbs: str, text: str) -> None:
    """Append one line; never raises."""
    line = f"{n}\t{verbs}\t{' '.join(str(text).split())}\n"
    try:
        fd = os.open(PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass
