import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.abspath("."))

from services.computer_control.models import normalize_voice_transcript
from services.computer_control_router import classify, handle, ComputerControlRuntime
from services.computer_control.chooser import build_input, AppRef
from services.computer_control.chooser_boundary import FastPathChooser, choose
from services.computer_control.fast_path import fast_path, control_name, spoken
from services.computer_control.worker import ComputerControlWorker
from services.computer_control.resolver import resolve, TargetSpec

def run_diagnostics():
    test_cases = [
        ("click the minus button", "Calculator frontmost", True),
        ("click the plus button", "Calculator frontmost", True),
        ("click the place button", "Calculator frontmost (STT mishearing)", True),
        ("click the minus button", "Terminal/Chrome frontmost (Wrong app in front)", False),
    ]

    worker = ComputerControlWorker(start_timeout_s=10, probe_timeout_s=10, observe_timeout_s=10, act_timeout_s=10)
    worker.start()

    try:
        for raw_transcript, scenario, bring_calc_front in test_cases:
            print(f"==================================================")
            print(f"SCENARIO: {scenario}")
            print(f"==================================================")
            if bring_calc_front:
                subprocess.run(["open", "-a", "Calculator"])
                time.sleep(0.5)
            else:
                subprocess.run(["open", "-a", "Terminal"])
                time.sleep(0.5)

            # 1. Raw transcript
            print(f"1. RAW VOICE TRANSCRIPT:\n   '{raw_transcript}'")

            # 2. Normalized transcript
            valid, norm = normalize_voice_transcript(raw_transcript)
            print(f"2. NORMALIZED VOICE TRANSCRIPT:\n   '{norm}' (valid_utf8={valid})")

            # 3. Goal
            print(f"3. GOAL SENT TO GoalExecutionOrchestrator:\n   '{norm}'")

            # 4. Observation
            obs_res = worker.observe(frontmost=True)
            obs = obs_res.observation
            print(f"4. OBSERVATION USED BY PRODUCTION COMMAND:")
            print(f"   App: {obs.app.bundle_id} (pid={obs.app.pid}), obs_id={obs.obs_id}")
            print(f"   Actionable Targets ({len(obs.targets)} total):")
            for t in obs.targets[:35]:
                print(f"     [idx={t.index}] role={t.role} subrole={t.subrole} label={t.label!r} identifier={t.identifier!r} enabled={t.enabled} selected={t.selected}")

            # 5. Target spec / FastPath decision
            ci = build_input(norm, obs, [], 1, 0, [obs.app.bundle_id])
            fp_res = fast_path(ci)
            print(f"5. TARGET SPEC / DECISION PRODUCED BY PRODUCTION PLANNER:")
            print(f"   kind={fp_res.kind}, rule={fp_res.rule}, decision={fp_res.decision}")

            # 6. Exact resolver call & 7. Resolver result
            print(f"6. EXACT RESOLVER CALL & 7. RESOLVER RESULT:")
            print(f"   Production FastPath pipeline does NOT call resolver.py resolve().")
            print(f"   Instead, fast_path() uses strict control_name() equality against spoken(target_label).")
            print(f"   Evaluating control_name() for all observation targets:")
            matched = False
            for t in obs.targets:
                cname = control_name(t)
                if cname:
                    print(f"     idx={t.index} identifier={t.identifier!r} label={t.label!r} -> control_name: {cname!r}")
            
            # 8. Candidates compared
            rest = norm.replace("click ", "").replace("the ", "").replace(" button", "").strip()
            wanted = spoken(rest).replace(" ", "") if spoken(rest) else ""
            print(f"8. CANDIDATES COMPARED IN FAST PATH:")
            print(f"   Query label extracted from utterance: '{rest}' -> spoken/normalized wanted: '{wanted}'")
            hits = []
            for t in obs.targets:
                cn = (control_name(t) or "").replace(" ", "")
                if cn == wanted:
                    hits.append(t)
                print(f"     Compare idx={t.index} control_name='{cn}' == wanted='{wanted}' -> {cn == wanted}")
            print(f"   Hits count: {len(hits)}")

            # 9. Schema comparison & 10. Divergence
            print(f"9. OBSERVATION SCHEMA DIFFERENCE:")
            print(f"   Production Observation uses ObservedTarget(index, role, subrole, label, identifier, bounds, enabled, selected, value, focused).")
            print(f"10. PRODUCTION VS SYNTHETIC DIVERGENCE:")
            print(f"   Synthetic test calls resolver.resolve(TargetSpec(...), SyntheticNode(...)).")
            print(f"   Production fast_path calls control_name(ObservedTarget) and checks string equality.")
            print(f"   Outcome for '{raw_transcript}': {fp_res.rule} -> {'MATCH target ' + str(fp_res.decision.get('target_index')) if fp_res.kind == 'DECISION' else 'NO MATCH (' + str(fp_res.rule) + ')'}\n")

    finally:
        worker.stop()

if __name__ == "__main__":
    run_diagnostics()
