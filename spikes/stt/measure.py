"""
Transcribe the recorded clips with each whisper model, offline, and report word accuracy, latency and peak RAM.

    cd ~/Desktop/Evie && python3 spikes/stt/measure.py                       # out/clips, both models
    cd ~/Desktop/Evie && python3 spikes/stt/measure.py --clips DIR --cpu     # other clips; Metal off
    cd ~/Desktop/Evie && python3 spikes/stt/measure.py --clips out/clips_trimmed --prompt-file prompt.txt --tag v2

Each model runs in its own fresh child process, so peak RAM (ru_maxrss) is that model's alone. The child refuses
every non-Unix socket and DNS lookup before loading anything and loads models by file path only (pywhispercpp
downloads only when given a model name). Benchmark mode: the clips are the fixed phrases in phrases.json, so
hypotheses are written to out/results-<model>.jsonl (local, gitignored).
"""
import argparse
import json
import os
import resource
import statistics
import subprocess
import sys
import time

from common import CLIPS_DIR, MODELS, MODELS_DIR, OUT_DIR, SAMPLE_RATE, block_network, compact, phrases, word_errors

N_THREADS = 4  # M1: 4 performance cores


def peak_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20  # bytes on macOS


def child(model_key: str, clips_dir: str, use_gpu: bool, prompt: str) -> None:
    block_network()
    import numpy as np
    import soundfile as sf
    from pywhispercpp.model import Model

    baseline = peak_rss_mb()
    log_path = os.path.join(OUT_DIR, f"whisper-{model_key}{'' if use_gpu else '-cpu'}.log")
    extra = {"initial_prompt": prompt} if prompt else {}
    t0 = time.perf_counter()
    model = Model(os.path.join(MODELS_DIR, MODELS[model_key]), redirect_whispercpp_logs_to=log_path,
                  context_params={"use_gpu": use_gpu}, n_threads=N_THREADS, language="en",
                  print_progress=False, print_realtime=False, no_context=True, single_segment=True, **extra)
    load_ms = (time.perf_counter() - t0) * 1000

    def transcribe(audio) -> tuple[str, float]:
        t = time.perf_counter()
        text = " ".join(s.text for s in model.transcribe(audio)).strip()
        return text, (time.perf_counter() - t) * 1000

    _, warmup_ms = transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
    rows = []
    for n, reference in enumerate(phrases(), 1):
        path = os.path.join(clips_dir, f"{n:02}.wav")
        if not os.path.exists(path):
            continue
        audio, rate = sf.read(path, dtype="float32")
        assert rate == SAMPLE_RATE and audio.ndim == 1, path
        assert len(audio) >= SAMPLE_RATE // 5, f"{path}: under 200 ms of audio"
        hypothesis, ms = transcribe(audio)
        errors, count = word_errors(reference, hypothesis)
        rows.append({"n": n, "reference": reference, "hypothesis": hypothesis, "errors": errors, "words": count,
                     "audio_ms": round(len(audio) * 1000 / SAMPLE_RATE), "latency_ms": round(ms)})
    with open(log_path, encoding="utf-8", errors="replace") as f:
        log = f.read().lower()
    print(json.dumps({"model": model_key, "use_gpu": use_gpu, "metal_in_log": "metal" in log,
                      "baseline_rss_mb": round(baseline), "peak_rss_mb": round(peak_rss_mb()),
                      "load_ms": round(load_ms), "warmup_ms": round(warmup_ms), "rows": rows}))


def p90(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clips", default=CLIPS_DIR)
    parser.add_argument("--cpu", action="store_true", help="disable Metal (use_gpu=False)")
    parser.add_argument("--models", nargs="+", default=list(MODELS))
    parser.add_argument("--prompt-file", help="initial_prompt text file (see make_prompt.py)")
    parser.add_argument("--tag", default="", help="suffix for out/results-<model>[-cpu]-<tag>.jsonl")
    parser.add_argument("--child")
    args = parser.parse_args()
    if args.child:
        prompt = open(args.prompt_file, encoding="utf-8").read().strip() if args.prompt_file else ""
        return child(args.child, args.clips, not args.cpu, prompt)

    os.makedirs(OUT_DIR, exist_ok=True)
    print(f"clips={args.clips} threads={N_THREADS} language=en network=blocked-in-child "
          f"prompt={args.prompt_file or 'none'}")
    results = {}
    for key in args.models:
        cmd = [sys.executable, os.path.abspath(__file__), "--child", key, "--clips", args.clips]
        cmd += ["--cpu"] if args.cpu else []
        cmd += ["--prompt-file", os.path.abspath(args.prompt_file)] if args.prompt_file else []
        out = subprocess.run(cmd, capture_output=True, text=True)
        if out.returncode != 0:
            sys.exit(f"{key} child failed (exit {out.returncode}):\n{out.stderr[-2000:]}")
        results[key] = res = json.loads(out.stdout.strip().splitlines()[-1])
        suffix = ("" if res["use_gpu"] else "-cpu") + (f"-{args.tag}" if args.tag else "")
        with open(os.path.join(OUT_DIR, f"results-{key}{suffix}.jsonl"), "w", encoding="utf-8") as f:
            for row in res["rows"]:
                f.write(json.dumps(row) + "\n")

    print(f"\n{'#':>2} {'audio_ms':>8} " + " ".join(f"{k + ' ms':>9} {k + ' err':>9}" for k in results))
    for i, row in enumerate(next(iter(results.values()))["rows"]):
        cells = " ".join(f"{r['rows'][i]['latency_ms']:>9} {r['rows'][i]['errors']:>5}/{r['rows'][i]['words']:<3}"
                         for r in results.values())
        print(f"{row['n']:>2} {row['audio_ms']:>8} {cells}")
    print()
    for key, r in results.items():
        rows = r["rows"]
        if not rows:
            print(f"{key}: no clips found in {args.clips}")
            continue
        errors, count = sum(x["errors"] for x in rows), sum(x["words"] for x in rows)
        lat = [x["latency_ms"] for x in rows]
        rtf = sum(lat) / sum(x["audio_ms"] for x in rows)
        print(f"{key}: word_accuracy={1 - errors / count:.1%} ({count - errors}/{count} words, "
              f"exact {sum(x['errors'] == 0 for x in rows)}/{len(rows)}, "
              f"compact exact {sum(compact(x['reference']) == compact(x['hypothesis']) for x in rows)}/{len(rows)}) latency median={statistics.median(lat):.0f} "
              f"p90={p90(lat)} max={max(lat)} ms rtf={rtf:.2f} | load={r['load_ms']} ms warmup={r['warmup_ms']} ms | "
              f"peak_rss={r['peak_rss_mb']} MB (python baseline {r['baseline_rss_mb']} MB) | "
              f"use_gpu={r['use_gpu']} metal_in_log={r['metal_in_log']}")


if __name__ == "__main__":
    main()
