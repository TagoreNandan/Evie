"""
Read-only export of one running app's chooser candidates for the FoundationModels spike.

    cd ~/Desktop/Evie && python3 spikes/foundationmodels-chooser/export_candidates.py com.apple.TextEdit textedit_sheet

Uses Evie's own observer (services.computer_control.macos_ax.observe_request): it observes an already-running app
and never launches, activates, focuses or presses anything. Writes role, label, AXHelp and AX action names for the first 60
observer-ranked targets to spikes/foundationmodels-chooser/out/<name>.json. Never writes field values. Prints counts
only. Needs the terminal app to have Accessibility.
"""
import json
import os
import sys

sys.path.insert(0, os.getcwd())
from services.computer_control.macos_ax import PyObjCAXBackend, observe_request  # noqa: E402
from services.computer_control.observer import DEFAULT_LIMITS  # noqa: E402

MAX_CANDIDATES = 60
bundle, name = sys.argv[1], sys.argv[2]
backend = PyObjCAXBackend(DEFAULT_LIMITS)
result, handles = observe_request(bundle_id=bundle, settle=False, backend=backend, with_handles=True)
if result.observation is None:
    print(f"status={result.status} reason={result.reason}")
    sys.exit(1)

obs = result.observation
candidates = []
for t in obs.targets[:MAX_CANDIDATES]:
    err, help_text = backend.copy(handles.targets[t.index], "AXHelp")
    help_text = " ".join(str(help_text).split())[:200] if err == 0 and help_text else None
    candidates.append({"role": t.role, "label": t.label, "help": help_text, "actions": list(t.actions)})

out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(out_dir, exist_ok=True)
path = os.path.join(out_dir, f"{name}.json")
with open(path, "w", encoding="utf-8") as f:
    json.dump({"app": bundle, "candidates": candidates}, f, indent=1)
windows = ", ".join(f"{w.role}{'(focused)' if w.is_focused else ''}" for w in obs.windows)
print(f"wrote {path}: {len(candidates)} candidates (of {len(obs.targets)} targets), windows: {windows}, "
      f"with help: {sum(1 for c in candidates if c['help'])}")
