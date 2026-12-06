"""
Opt-in transcript debugging (DECISIONS.md #28), owner-approved for the click root-cause check.

OFF unless EVIE_DEBUG_TRANSCRIPTS=1 is set in the process environment. When on, each stage appends one JSON line to
~/.evie/debug_transcripts.log (mode 0600, outside the repo, never committed): what the browser finalized, the
command it sent, what Evie normalized and compared, and the outcome's reason codes. This is the ONLY runtime path
that may write spoken words; with the flag off it writes nothing and hard rule 6 holds unchanged.
"""
import json
import os
import time

ENV = "EVIE_DEBUG_TRANSCRIPTS"
PATH = os.path.expanduser("~/.evie/debug_transcripts.log")


def enabled() -> bool:
    return os.environ.get(ENV) == "1"


def record(stage: str, **fields) -> None:
    """Append one line for this stage. A no-op unless the flag is on; never raises."""
    if not enabled():
        return
    line = json.dumps({"t": round(time.time(), 3), "pid": os.getpid(), "stage": stage, **fields},
                      ensure_ascii=False, default=str)
    try:
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        fd = os.open(PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
