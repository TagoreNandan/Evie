"""
Transcribe the recorded clips with each whisper model, offline, and report word accuracy, latency and peak RAM.

    cd ~/Desktop/Evie && python3 spikes/stt/measure.py                       # out/clips, both models
    cd ~/Desktop/Evie && python3 spikes/stt/measure.py --clips DIR --cpu     # other clips; Metal off
    cd ~/Desktop/Evie && python3 spikes/stt/measure.py --clips out/clips_trimmed --prompt-file prompt.txt --tag v2
    cd ~/Desktop/Evie && python3 spikes/stt/measure.py --frozen --phrases phrases2.json --takes 2 \\
        --clips out/clips_set2 --tag set2                                      # ruling 21 config, held-out set

--frozen runs exactly the config in frozen.json (ruling 21): small on Metal, prompt.txt, in-process trim. It refuses
to run if the model, the prompt or the trim parameters differ from what was frozen.

Each model runs in its own fresh child process, so peak RAM (ru_maxrss) is that model's alone. The child refuses
every non-Unix socket and DNS lookup before loading anything and loads models by file path only (pywhispercpp
downloads only when given a model name). Benchmark mode: the clips are the fixed phrases in the phrase file, so
hypotheses are written to out/results-<model>[-cpu][-tag].jsonl (local, gitignored).
"""
import argparse
import hashlib
import json
import os
import resource
import statistics
import subprocess
import sys
import time

import trim
from common import (CLIPS_DIR, HERE, MODELS, MODELS_DIR, OUT_DIR, SAMPLE_RATE, block_network, clip_name, compact,
                    phrases, word_errors)

N_THREADS = 4  # M1: 4 performance cores
LANGUAGE = "en"


def peak_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20  # bytes on macOS


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_frozen() -> dict:
    """Load frozen.json and refuse to run if anything it pins has drifted."""
    with open(os.path.join(HERE, "frozen.json"), encoding="utf-8") as f:
        frozen = json.load(f)
    t = frozen["trim"]
    drift = {
        "model": sha256(os.path.join(MODELS_DIR, MODELS[frozen["model"]])) != frozen["model_sha256"],
        "prompt": sha256(os.path.join(HERE, frozen["prompt_file"])) != frozen["prompt_sha256"],
        "trim": (trim.FRAME, trim.FLOOR_PERCENTILE, trim.ABOVE_FLOOR_DB, trim.PRE_PAD, trim.POST_PAD)
                != (SAMPLE_RATE * t["frame_ms"] // 1000, t["floor_percentile"], t["above_floor_db"],
                    SAMPLE_RATE * t["pre_pad_ms"] // 1000, SAMPLE_RATE * t["post_pad_ms"] // 1000),
        "decoder": (N_THREADS, LANGUAGE) != (frozen["n_threads"], frozen["language"]),
    }
    if any(drift.values()):
        sys.exit(f"frozen config drifted: {[k for k, v in drift.items() if v]}")
    return frozen


def child(model_key: str, args: argparse.Namespace, prompt: str) -> None:
    block_network()
    import numpy as np
    import soundfile as sf
    from pywhispercpp.model import Model

    use_gpu = not args.cpu
    baseline = peak_rss_mb()
    log_path = os.path.join(OUT_DIR, f"whisper-{model_key}{'' if use_gpu else '-cpu'}.log")
    extra = {"initial_prompt": prompt} if prompt else {}
    t0 = time.perf_counter()
    model = Model(os.path.join(MODELS_DIR, MODELS[model_key]), redirect_whispercpp_logs_to=log_path,
                  context_params={"use_gpu": use_gpu}, n_threads=N_THREADS, language=LANGUAGE,
                  print_progress=False, print_realtime=False, no_context=True, single_segment=True, **extra)
    load_ms = (time.perf_counter() - t0) * 1000

    def transcribe(audio) -> tuple[str, float]:
        t = time.perf_counter()
        text = " ".join(s.text for s in model.transcribe(audio)).strip()
        return text, (time.perf_counter() - t) * 1000

    _, warmup_ms = transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
    rows = []
    for n, (reference, kind) in enumerate(phrases(args.phrases), 1):
        for take in range(1, args.takes + 1):
            path = os.path.join(args.clips, clip_name(n, take, args.takes))
            if not os.path.exists(path):
                continue
            audio, rate = sf.read(path, dtype="int16")
            assert rate == SAMPLE_RATE and audio.ndim == 1, path
            if args.trim:
                audio = trim.trim_to_speech(audio)
            audio = audio.astype(np.float32) / 32768.0
            assert len(audio) >= SAMPLE_RATE // 5, f"{path}: under 200 ms of audio"
            hypothesis, ms = transcribe(audio)
            errors, count = word_errors(reference, hypothesis)
            rows.append({"n": n, "take": take, "kind": kind, "reference": reference, "hypothesis": hypothesis,
                         "errors": errors, "words": count, "audio_ms": round(len(audio) * 1000 / SAMPLE_RATE),
                         "latency_ms": round(ms)})
    with open(log_path, encoding="utf-8", errors="replace") as f:
        log = f.read().lower()
    print(json.dumps({"model": model_key, "use_gpu": use_gpu, "metal_in_log": "metal" in log,
                      "baseline_rss_mb": round(baseline), "peak_rss_mb": round(peak_rss_mb()),
                      "load_ms": round(load_ms), "warmup_ms": round(warmup_ms), "rows": rows}))


def p90(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]


def summary(name: str, rows: list[dict]) -> tuple[float, float]:
    """Print one summary line; return (compact exact fraction, median latency ms)."""
    errors, count = sum(x["errors"] for x in rows), sum(x["words"] for x in rows)
    lat = [x["latency_ms"] for x in rows]
    hits = sum(compact(x["reference"]) == compact(x["hypothesis"]) for x in rows)
    rtf = sum(lat) / sum(x["audio_ms"] for x in rows)
    print(f"{name}: word_accuracy={1 - errors / count:.1%} ({count - errors}/{count} words, "
          f"exact {sum(x['errors'] == 0 for x in rows)}/{len(rows)}, compact exact {hits}/{len(rows)}) "
          f"latency median={statistics.median(lat):.0f} p90={p90(lat)} max={max(lat)} ms rtf={rtf:.2f}")
    return hits / len(rows), statistics.median(lat)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clips", default=CLIPS_DIR)
    parser.add_argument("--phrases", default="phrases.json")
    parser.add_argument("--takes", type=int, default=1)
    parser.add_argument("--cpu", action="store_true", help="disable Metal (use_gpu=False)")
    parser.add_argument("--models", nargs="+", default=list(MODELS))
    parser.add_argument("--prompt-file", help="initial_prompt text file (see make_prompt.py)")
    parser.add_argument("--trim", action="store_true", help="trim each clip in-process with trim.trim_to_speech")
    parser.add_argument("--frozen", action="store_true", help="run exactly the frozen.json config (ruling 21)")
    parser.add_argument("--tag", default="", help="suffix for out/results-<model>[-cpu]-<tag>.jsonl")
    parser.add_argument("--child")
    args = parser.parse_args()
    args.clips = os.path.join(HERE, args.clips)
    frozen = None
    if args.frozen:
        frozen = check_frozen()
        args.models, args.cpu, args.trim = [frozen["model"]], not frozen["use_gpu"], True
        args.prompt_file = os.path.join(HERE, frozen["prompt_file"])
    if args.child:
        prompt = open(args.prompt_file, encoding="utf-8").read().strip() if args.prompt_file else ""
        return child(args.child, args, prompt)

    os.makedirs(OUT_DIR, exist_ok=True)
    print(f"clips={args.clips} phrases={args.phrases} takes={args.takes} threads={N_THREADS} language={LANGUAGE} "
          f"network=blocked-in-child prompt={args.prompt_file or 'none'} trim={args.trim} "
          f"frozen={'ruling ' + str(frozen['ruling']) if frozen else 'no'}")
    results = {}
    for key in args.models:
        cmd = [sys.executable, os.path.abspath(__file__), "--child", key, "--clips", args.clips,
               "--phrases", args.phrases, "--takes", str(args.takes)]
        cmd += ["--cpu"] if args.cpu else []
        cmd += ["--trim"] if args.trim else []
        cmd += ["--prompt-file", os.path.abspath(args.prompt_file)] if args.prompt_file else []
        out = subprocess.run(cmd, capture_output=True, text=True)
        if out.returncode != 0:
            sys.exit(f"{key} child failed (exit {out.returncode}):\n{out.stderr[-2000:]}")
        results[key] = res = json.loads(out.stdout.strip().splitlines()[-1])
        suffix = ("" if res["use_gpu"] else "-cpu") + (f"-{args.tag}" if args.tag else "")
        with open(os.path.join(OUT_DIR, f"results-{key}{suffix}.jsonl"), "w", encoding="utf-8") as f:
            for row in res["rows"]:
                f.write(json.dumps(row) + "\n")

    print(f"\n{'#':>5} {'audio_ms':>8} " + " ".join(f"{k + ' ms':>9} {k + ' err':>9}" for k in results))
    for i, row in enumerate(next(iter(results.values()))["rows"]):
        cells = " ".join(f"{r['rows'][i]['latency_ms']:>9} {r['rows'][i]['errors']:>5}/{r['rows'][i]['words']:<3}"
                         for r in results.values())
        label = f"{row['n']:02}" + (f"-t{row['take']}" if args.takes > 1 else "")
        print(f"{label:>5} {row['audio_ms']:>8} {cells}")
    print()
    for key, r in results.items():
        rows = r["rows"]
        if not rows:
            print(f"{key}: no clips found in {args.clips}")
            continue
        print(f"{key}: load={r['load_ms']} ms warmup={r['warmup_ms']} ms peak_rss={r['peak_rss_mb']} MB "
              f"(python baseline {r['baseline_rss_mb']} MB) use_gpu={r['use_gpu']} metal_in_log={r['metal_in_log']}")
        summary(f"  {key} all", rows)
        by_kind = {kind: [x for x in rows if x["kind"] == kind] for kind in ("command", "dictation")}
        scores = {kind: summary(f"  {key} {kind}", kind_rows) for kind, kind_rows in by_kind.items() if kind_rows}
        if frozen and "command" in scores:
            exact, median = scores["command"]
            bar = frozen["bar"]
            passed = exact >= bar["compact_exact_min"] and median < bar["median_latency_ms_below"]
            print(f"  BAR (commands): compact exact {exact:.0%} >= {bar['compact_exact_min']:.0%} and median "
                  f"{median:.0f} < {bar['median_latency_ms_below']} ms -> {'PASS' if passed else 'FAIL'}")


if __name__ == "__main__":
    main()
