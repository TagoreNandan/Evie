"""
Read-only benchmark diagnostic: role + label of every target in an app's focused window, its rank against the
150-target cap (`*` = cut), the name Evie compares, and whether it is clickable. Prints control labels, so it is a
hand-run setup tool only, never part of a run (CLAUDE.md rule 6).

    cd ~/Desktop/Evie && python3 docs/benchmark/tools/dump_targets.py com.apple.finder [--click]
"""
import os, sys
from dataclasses import replace
sys.path.insert(0, os.getcwd())
from services.computer_control.macos_ax import observe_request
from services.computer_control.observer import DEFAULT_LIMITS
from services.computer_control.chooser import build_input
from services.computer_control.fast_path import control_name

bundle, only_click = sys.argv[1], "--click" in sys.argv
r = observe_request(bundle_id=bundle, settle=False, limits=replace(DEFAULT_LIMITS, max_targets=500))
o = r.observation
if o is None:
    sys.exit(f"status={r.status} reason={r.reason}")
o = o.model_copy(update={"frontmost": o.app})
ci = build_input("click x", o.model_copy(update={"targets": o.targets[:150]}), (), 1, 0, (o.app.bundle_id,))
ops = {t.index: t.ops for t in ci.targets}
print(f"app={bundle} windows={len(o.windows)} targets_total={len(o.targets)} caps={o.caps_hit} "
      f"evie_excluded={o.excluded.get('evie_self_window', 0)} win_role={o.window.subrole if o.window else None}")
for t in o.targets:
    click = "click_element" in ops.get(t.index, ())
    if only_click and not click and t.index < 150:
        continue
    lab = (t.label or "")[:50].replace("\n", " ")
    ident = f" id={t.identifier[:30]}" if not t.label and t.identifier else ""
    print(f"{t.index:3d}{' ' if t.index < 150 else '*'} {t.role:16s} {('' if t.enabled is not False else '[disabled] ')}"
          f"label={lab!r}{ident} name={control_name(t)!r} click={'y' if click else '-'}")
