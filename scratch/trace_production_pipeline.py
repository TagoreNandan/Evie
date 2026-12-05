import json
import os
import subprocess
import sys
import time

# Ensure root directory is in sys.path
sys.path.insert(0, os.path.abspath("."))

from services.computer_control.models import normalize_voice_transcript
from services.computer_control_router import classify, handle, ComputerControlRuntime
from services.computer_control.chooser import build_input, AppRef
from services.computer_control.chooser_boundary import FastPathChooser, choose
from services.computer_control.fast_path import fast_path, control_name, spoken
from services.computer_control.worker import ComputerControlWorker
from services.computer_control_log import SqliteStepLog
from services.computer_control.resolver import resolve, TargetSpec

def run_trace():
    # Make sure Calculator is running and frontmost
    subprocess.run(["open", "-a", "Calculator"])
    time.sleep(1.0)

    raw_transcript = "click the minus button"
    print("=== 1. RAW VOICE TRANSCRIPT ===")
    print(f"'{raw_transcript}'\n")

    print("=== 2. NORMALIZED VOICE TRANSCRIPT ===")
    valid_utf8, norm_transcript = normalize_voice_transcript(raw_transcript)
    print(f"valid_utf8: {valid_utf8}, normalized: '{norm_transcript}'\n")

    print("=== 3. GOAL SENT TO GoalExecutionOrchestrator / Router ===")
    print(f"'{norm_transcript}'\n")

    # Start live worker or observe live Calculator
    worker = ComputerControlWorker(start_timeout_s=10, probe_timeout_s=10, observe_timeout_s=10, act_timeout_s=10)
    worker.start()
    try:
        # Frontmost observation
        obs_res = worker.observe(frontmost=True)
        obs = obs_res.observation
        print("=== 4. OBSERVATION USED BY PRODUCTION COMMAND ===")
        print(f"App: {obs.app.bundle_id}, obs_id: {obs.obs_id}")
        print("Actionable targets:")
        subtract_or_plus_targets = []
        for t in obs.targets:
            print(f"  idx={t.index}, role={t.role}, subrole={t.subrole}, label={t.label!r}, identifier={t.identifier!r}, enabled={t.enabled}, selected={t.selected}")
            if (t.identifier and "sub" in t.identifier.lower()) or (t.label and "sub" in t.label.lower()) or (t.identifier and "minus" in t.identifier.lower()) or (t.label and "minus" in t.label.lower()):
                subtract_or_plus_targets.append(t)
        print()

        print("=== 5. TARGET SPEC PRODUCED BY PRODUCTION PLANNER / FAST PATH ===")
        print("Production pipeline uses FastPathChooser / fast_path() which parses grammar into target matching:")
        ci = build_input(norm_transcript, obs, [], 1, 0, [obs.app.bundle_id])
        fp_result = fast_path(ci)
        print(f"fast_path result: kind={fp_result.kind}, rule={fp_result.rule}")
        if fp_result.decision:
            print(f"fast_path decision: {fp_result.decision}")
        print()

        print("=== 6. EXACT RESOLVER CALL & 7. RESOLVER RESULT ===")
        print("Checking if resolver.py resolve() is called in production:")
        print("In production fast_path.py:")
        print("  - fast_path() performs string equality via control_name(t):")
        for t in obs.targets:
            cname = control_name(t)
            print(f"    Target idx={t.index} identifier={t.identifier!r} label={t.label!r} -> control_name: {cname!r}")
        print("  - resolver.py resolve() function is NEVER CALLED by fast_path().")
        print()

        print("=== 8. NORMALIZED COMPARISON IN FAST PATH ===")
        rest = "the minus button"
        label = "minus"
        wanted = spoken(label).replace(" ", "")
        print(f"Wanted string in fast_path: '{wanted}'")
        for t in obs.targets:
            cname = (control_name(t) or "").replace(" ", "")
            print(f"  Target idx={t.index} (id={t.identifier!r}, label={t.label!r}) control_name='{cname}' == '{wanted}' -> {cname == wanted}")
        print()

        print("=== 9. PRODUCTION VS SYNTHETIC SCHEMAS & 10. DIVERGENCE POINT ===")
        print("Synthetic test path:")
        print("  goal ('click the minus button') -> LLM/Rule Planner -> TargetSpec(label='minus', role='AXButton') -> resolver.resolve(spec, obs) -> RESOLVED (via _SEMANTIC_ALIASES matching 'minus' to 'subtract')")
        print("Production path:")
        print("  voice transcript ('click the minus button') -> FastPathChooser -> fast_path() -> exact string match control_name(t) == 'minus' -> NO MATCH -> returns CONTROL_NOT_FOUND ('I can't see a control with that name, so I did nothing.')")

    finally:
        worker.stop()

if __name__ == "__main__":
    run_trace()
