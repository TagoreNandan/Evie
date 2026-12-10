"""Read-only: the app's AXFocusedUIElement role/subrole/attribute NAMES (no values except role-like codes), and
what Evie's observer records for focused/secure targets. Never prints a field's value.

    cd ~/Desktop/Evie && python3 docs/benchmark/tools/focus_probe.py com.apple.Safari
"""
import os, sys
sys.path.insert(0, os.getcwd())
from services.computer_control.macos_actions import PyObjCActionBackend
from services.computer_control.macos_ax import observe_request
from services.computer_control.observer import DEFAULT_LIMITS

bundle = sys.argv[1]
b = PyObjCActionBackend(DEFAULT_LIMITS)
app = b.app_by_bundle(bundle)
el = b.app_element(app.pid)
err, f = b.copy(el, "AXFocusedUIElement")
print(f"app={bundle} focused_err={err} focused={'yes' if f is not None else 'no'}")
if f is not None:
    for a in ("AXRole", "AXSubrole", "AXRoleDescription", "AXDOMClassList", "AXFocused", "AXEnabled"):
        e, v = b.copy(f, a)
        v = v if a != "AXDOMClassList" else (len(v) if isinstance(v, (list, tuple)) else v)
        print(f"  {a}: err={e} value={v!r}")
    e, names = b.attribute_names(f)
    print(f"  attribute_names: {sorted(n for n in names if n in ('AXValue','AXSelectedText','AXPlaceholderValue','AXDOMIdentifier','AXInputType'))} (subset)")
    print(f"  executor.is_secure_element -> {b.is_secure_element(f)}")
    # walk up: is the focused element inside the focused window?
    e, w = b.copy(f, "AXWindow"); e2, fw = b.copy(el, "AXFocusedWindow")
    print(f"  in_focused_window={b.same(w, fw) if w is not None and fw is not None else None}")
r = observe_request(bundle_id=bundle, settle=False)
o = r.observation
if o is None:
    sys.exit(f"observe {r.status} {r.reason}")
print(f"observe targets={len(o.targets)} secure_nodes={o.counts.secure_nodes} caps={o.caps_hit} "
      f"window_subrole={o.window.subrole if o.window else None} windows={len(o.windows)}")
for t in o.targets:
    if t.focused or t.is_secure or t.role in ("AXTextField", "AXSecureTextField", "AXTextArea"):
        print(f"  idx={t.index} role={t.role} subrole={t.subrole} focused={t.focused} secure={t.is_secure} "
              f"sensitivity={[s.value for s in t.sensitivity]} value_present={t.value_summary is not None}")
