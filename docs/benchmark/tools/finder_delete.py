"""Read-only: Finder's Delete toolbar button enabled state, the File menu's Move to Trash enabled state, and the
focused element's role. Reads only; presses nothing.

    cd ~/Desktop/Evie && sleep 5; python3 docs/benchmark/tools/finder_delete.py
"""
import os, sys
sys.path.insert(0, os.getcwd())
from services.computer_control.macos_actions import PyObjCActionBackend
from services.computer_control.observer import DEFAULT_LIMITS
b = PyObjCActionBackend(DEFAULT_LIMITS)
app = b.app_by_bundle("com.apple.finder"); el = b.app_element(app.pid)
print("finder_active", b.is_active(app.pid))
e, f = b.copy(el, "AXFocusedUIElement")
print("focused_role", b.copy(f, "AXRole")[1] if f is not None else f"none err={e}")

def walk(node, depth=0, path=()):
    if depth > 12: return
    r = b.copy(node, "AXRole")[1]; t = b.copy(node, "AXTitle")[1] or b.copy(node, "AXDescription")[1]
    if r in ("AXButton", "AXMenuItem") and isinstance(t, str) and ("Trash" in t or t == "Delete"):
        print(f"  {r} {t!r} enabled={b.copy(node, 'AXEnabled')[1]} via={'/'.join(path[-2:])}")
    e, kids, _ = b.children(node, 500)
    for k in (kids if e == 0 else []):
        walk(k, depth + 1, path + (str(r),))
e, win = b.copy(el, "AXFocusedWindow"); print("window:"); walk(win)
e, mb = b.copy(el, "AXMenuBar")
e, menus, _ = b.children(mb, 50)
for m in menus:
    if b.copy(m, "AXTitle")[1] == "File":
        print("File menu:"); walk(m)
