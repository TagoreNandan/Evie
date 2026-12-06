"""
Score one live push-to-talk run against the bar (DECISIONS.md #22 measure, #37 validity, #45 protocol).

    cd ~/Desktop/Evie && python3 spikes/stt/score_run.py --phrases phrases3.json --since-line B_OUT --log-base B_LOG

Protocol: each phrase is said once, in order; a busy press (dropped, no engine line) may be repeated. People still
retry after a miss, so attempts are aligned to phrases by CONTENT AND ORDER (DECISIONS.md #48), never by position:
every engine attempt (OK or a refusal such as STT_TIMEOUT) is assigned, in order, to the phrase it most resembles,
monotonically, preferring to give every phrase an attempt; attempts after the last phrase are extras. A phrase's
FIRST attempt is the one scored. Correct = equal ignoring case, spaces and punctuation (digits are NOT words: "8" !=
"eight", as in #39); similarity for alignment reads digits as words so "click 4" still aligns to "click four".
Transcripts come from ~/.evie/debug_transcripts.log (EVIE_DEBUG_TRANSCRIPTS=1, ruling #28): score BEFORE deleting it.
"""
import argparse
import difflib
import json
import os
import re
import sqlite3
import statistics
from typing import Dict, List, Optional

from common import HERE, compact, phrases

_ENGINE_LINE = re.compile(r"^STT (?P<code>\S+) audio_ms=(?P<audio>\d+) decode_ms=(?P<decode>\d+)")


def engine_lines(service_out: List[str]) -> List[Dict]:
    """One entry per utterance that reached the engine: OK or a refusal code. BUSY / SESSION lines are not attempts."""
    out = []
    for line in service_out:
        m = _ENGINE_LINE.match(line.strip())
        if m:
            out.append({"code": m["code"], "audio_ms": int(m["audio"]), "decode_ms": int(m["decode"])})
    return out


_DIGITS = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven",
           "8": "eight", "9": "nine"}
SKIP_COST = 1.0                  # a phrase left with no attempt costs more than any single mis-assignment
EXTRA_COST = 0.1                 # an attempt treated as "after the list" (e.g. dismissing a dialog)


def _gain(text: Optional[str], reference: str) -> float:
    """Alignment gain: above 0 when the transcript resembles the phrase, below 0 when it does not; a refusal (no
    text) is neutral and lands where the order puts it."""
    return 0.0 if not text else similarity(text, reference) - 0.5


def _words(text: str) -> List[str]:
    return [_DIGITS.get(w, w) for w in re.findall(r"[a-z0-9]+", text.lower())]


def similarity(text: Optional[str], reference: str) -> float:
    """0..1 word-sequence similarity used only for ALIGNMENT; a refusal (no text) is 0."""
    if not text:
        return 0.0
    return difflib.SequenceMatcher(None, _words(text), _words(reference)).ratio()


def align(phrase_list: List[str], texts: List[Optional[str]]) -> List[int]:
    """For each attempt, the index of the phrase it belongs to (len(phrase_list) = an extra after the list).
    Monotonic dynamic programme maximising total gain minus SKIP_COST per phrase never attempted."""
    n, m = len(phrase_list), len(texts)
    if m == 0:
        return []
    neg = float("-inf")
    gain = [[_gain(t, p) for p in phrase_list] + [-EXTRA_COST] for t in texts]
    best = [[neg] * (n + 1) for _ in range(m)]
    back = [[-1] * (n + 1) for _ in range(m)]
    for j in range(n + 1):
        best[0][j] = gain[0][j] - SKIP_COST * min(j, n)
    for i in range(1, m):
        for j in range(n + 1):
            for k in range(j + 1):                                    # previous attempt's phrase k <= j
                skipped = max(0, min(j, n) - k - 1) if j > k else 0
                value = best[i - 1][k] + gain[i][j] - SKIP_COST * skipped
                if value > best[i][j] or (value == best[i][j] and k > back[i][j]):
                    best[i][j], back[i][j] = value, k
    final = [best[m - 1][j] - SKIP_COST * max(0, n - 1 - j) for j in range(n + 1)]
    j = max(range(n + 1), key=lambda x: (final[x], -x))
    path = [j]
    for i in range(m - 1, 0, -1):
        j = back[i][j]
        path.append(j)
    return path[::-1]


def score(phrase_list: List[str], attempts: List[Dict], heard: List[str]) -> Dict:
    """attempts: engine lines in order; heard: the OK lines' transcripts in order."""
    texts_iter = iter(heard)
    texts = [next(texts_iter, None) if a["code"] == "OK" else None for a in attempts]
    owner = align(phrase_list, texts)
    rows = []
    for k, reference in enumerate(phrase_list):
        mine = [i for i, j in enumerate(owner) if j == k]
        first = mine[0] if mine else None
        text = texts[first] if first is not None else None
        rows.append({"n": k + 1, "said": reference, "attempts": len(mine),
                     "code": attempts[first]["code"] if first is not None else "NO_ATTEMPT", "heard": text,
                     "correct": bool(text is not None and compact(text) == compact(reference)),
                     "decode_ms": attempts[first]["decode_ms"] if first is not None else None,
                     "retries": [texts[i] if texts[i] is not None else attempts[i]["code"] for i in mine[1:]]})
    extras = [texts[i] if texts[i] is not None else attempts[i]["code"] for i, j in enumerate(owner)
              if j == len(phrase_list)]
    decodes = [a["decode_ms"] for a in attempts if a["code"] == "OK"]
    correct = sum(r["correct"] for r in rows)
    median = statistics.median(decodes) if decodes else None
    return {"rows": rows, "correct": correct, "total": len(phrase_list), "extras": extras,
            "retries": sum(max(0, r["attempts"] - 1) for r in rows), "median_decode_ms": median,
            "passes": correct >= 0.9 * len(phrase_list) and median is not None and median < 1000}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phrases", default="phrases3.json")
    parser.add_argument("--since-line", type=int, required=True, help="service.out line count before the run (B_OUT)")
    parser.add_argument("--log-base", type=int, required=True, help="max(id) of voice_command_log before the run (B_LOG)")
    parser.add_argument("--service-out", default=os.path.expanduser("~/.evie/service.out"))
    parser.add_argument("--debug-log", default=os.path.expanduser("~/.evie/debug_transcripts.log"))
    parser.add_argument("--voice-db", default=os.path.join(HERE, "..", "..", "evie.db"))
    args = parser.parse_args()

    with open(args.service_out, encoding="utf-8", errors="replace") as f:
        attempts = engine_lines(f.read().splitlines()[args.since_line:])
    with open(args.debug_log, encoding="utf-8") as f:
        heard = [r["text"] for r in map(json.loads, f) if r.get("stage") == "whisper_heard"]
    with sqlite3.connect(args.voice_db) as conn:
        browser_rows = conn.execute("SELECT count(*) FROM voice_command_log WHERE id > ?", (args.log_base,)).fetchone()[0]

    result = score([text for text, _ in phrases(args.phrases)], attempts, heard)
    for r in result["rows"]:
        mark = "ok " if r["correct"] else "MISS"
        print(f"{r['n']:>2} {mark} said={r['said']!r:24} first={r['heard']!r:30} code={r['code']} "
              f"attempts={r['attempts']}" + (f" retries={r['retries']}" if r["retries"] else ""))
    if result["extras"]:
        print(f"extras after the list: {result['extras']}")
    valid = browser_rows == 0
    print(f"\nvalid (voice_command_log rows since base = {browser_rows}, must be 0): {valid}")
    print(f"correct first attempts: {result['correct']}/{result['total']} (bar >= 18); "
          f"median decode: {result['median_decode_ms']} ms (bar < 1000); retries: {result['retries']}; "
          f"extras: {len(result['extras'])}")
    print("VERDICT:", "PASS" if valid and result["passes"] else ("VOID" if not valid else "FAIL"))


if __name__ == "__main__":
    main()
