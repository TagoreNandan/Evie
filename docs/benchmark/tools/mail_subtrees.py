"""
Read-only: where the nodes and the time go in an app's focused window (default Mail), subtree by subtree. Roles,
counts and milliseconds only; never labels or values. Each top-level subtree is walked twice:

  raw  - every child up to the 500-child slice (what Evie read before DECISIONS.md #63);
  evie - large tables/outlines/lists read through AXVisibleRows (observer.collection_children, #63).

AXSplitGroup subtrees are also broken into their children. Large collections are listed with their total and
visible row counts.

    cd ~/Desktop/Evie && python3 docs/benchmark/tools/mail_subtrees.py [bundle id]
"""
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from services.computer_control.macos_ax import PyObjCAXBackend
from services.computer_control.observer import (DEFAULT_LIMITS, LARGE_COLLECTION_MIN, LARGE_COLLECTION_ROLES,
                                                collection_children)

BUDGET_S = 20.0
b = PyObjCAXBackend(DEFAULT_LIMITS)


def role_of(node):
    return b.copy(node, "AXRole")[1]


def walk(node, evie: bool):
    """(nodes, ms, child_cap_hits, finished, collections) for one subtree."""
    t0 = time.monotonic()
    stack, n, capped, collections = [node], 0, 0, []
    while stack and time.monotonic() - t0 < BUDGET_S:
        x = stack.pop()
        n += 1
        role = role_of(x)
        if evie:
            err, kids, total, visible = collection_children(b, x, role, DEFAULT_LIMITS.max_children)
            if visible is not None:
                collections.append((role, b.children(x, 1)[2], visible))
        else:
            err, kids, total = b.children(x, DEFAULT_LIMITS.max_children)
            if role in LARGE_COLLECTION_ROLES and total > LARGE_COLLECTION_MIN:
                collections.append((role, total, None))
        if err != 0:
            continue
        if total > len(kids):
            capped += 1
        stack.extend(kids)
    return n, round((time.monotonic() - t0) * 1000), capped, not stack, collections


def report(node, indent=""):
    role = role_of(node)
    for mode in ("raw", "evie"):
        n, ms, capped, done, colls = walk(node, evie=(mode == "evie"))
        big = "".join(f" {r}(total={t}{'' if v is None else f', visible={v}'})" for r, t, v in colls[:3])
        print(f"{indent}{role:16s} {mode:4s} nodes={n:5d} walk_ms={ms:6d} child_cap_hits={capped} "
              f"finished={done}{big}")


bundle = sys.argv[1] if len(sys.argv) > 1 else "com.apple.mail"
app = b.app_by_bundle(bundle)
if app is None:
    sys.exit(f"{bundle} is not running")
el = b.app_element(app.pid)
win = b.copy(el, "AXFocusedWindow")[1] or b.copy(el, "AXMainWindow")[1]
if win is None:
    sys.exit(f"{bundle} has no focused or main window")
err, kids, total = b.children(win, 100)
print(f"app={bundle} window_subrole={b.copy(win, 'AXSubrole')[1]} top_level_children={total}")
for k in kids:
    report(k, "  ")
    if role_of(k) == "AXSplitGroup":
        for c in b.children(k, 100)[1]:
            report(c, "      ")
