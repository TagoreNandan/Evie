"""
Score one live push-to-talk run against the bar (DECISIONS.md #22 measure, #37 validity, #45 protocol).

    cd ~/Desktop/Evie && python3 spikes/stt/score_run.py --phrases phrases3.json --since-line B_OUT --log-base B_LOG

Protocol: each phrase is said ONCE, in order. A busy press is dropped by Evie and prints no STT line, so it may be
repeated; anything that reached the engine (OK or refused) is that phrase's one attempt. The k-th engine line in
~/.evie/service.out after --since-line is phrase k; the transcript of each OK line is the next `whisper_heard` line of
~/.evie/debug_transcripts.log (EVIE_DEBUG_TRANSCRIPTS=1, ruling #28). Correct = equal ignoring case, spaces and
punctuation (digits are NOT words: "8" != "eight", as in #39). Prints the per-phrase table and the verdict.
"""
import argparse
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


def score(phrase_list: List[str], attempts: List[Dict], heard: List[str]) -> Dict:
    texts = iter(heard)
    rows = []
    for k, reference in enumerate(phrase_list):
        attempt: Optional[Dict] = attempts[k] if k < len(attempts) else None
        text = next(texts, None) if attempt and attempt["code"] == "OK" else None
        correct = bool(text is not None and compact(text) == compact(reference))
        rows.append({"n": k + 1, "said": reference, "code": attempt["code"] if attempt else "NO_ATTEMPT",
                     "heard": text, "correct": correct, "decode_ms": attempt["decode_ms"] if attempt else None})
    decodes = [a["decode_ms"] for a in attempts if a["code"] == "OK"]
    correct = sum(r["correct"] for r in rows)
    median = statistics.median(decodes) if decodes else None
    return {"rows": rows, "correct": correct, "total": len(phrase_list), "extra_attempts": max(0, len(attempts) -
            len(phrase_list)), "median_decode_ms": median,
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
        print(f"{r['n']:>2} {mark} said={r['said']!r:24} heard={r['heard']!r:30} code={r['code']} "
              f"decode_ms={r['decode_ms']}")
    valid = browser_rows == 0
    print(f"\nvalid (voice_command_log rows since base = {browser_rows}, must be 0): {valid}")
    print(f"correct first attempts: {result['correct']}/{result['total']} (bar >= 18); "
          f"median decode: {result['median_decode_ms']} ms (bar < 1000); extra attempts: {result['extra_attempts']}")
    print("VERDICT:", "PASS" if valid and result["passes"] else ("VOID" if not valid else "FAIL"))


if __name__ == "__main__":
    main()
