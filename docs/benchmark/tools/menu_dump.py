"""
Read-only benchmark diagnostic (DECISIONS.md #75 step 1): an app's menu bar as read through Accessibility. Reads
AXMenuBar → menu bar items → AXMenu → AXMenuItem (title, enabled, shortcut), three levels deep; never opens a menu,
presses anything or posts a key. Prints menu titles, so it is a hand-run setup tool only, never part of a run
(CLAUDE.md rule 6). Menus that list personal items (open windows, history, bookmarks, recent items) are not printed in
--list mode; --menus prints counts only and --check prints only the benchmark's own target paths.

    python3 docs/benchmark/tools/menu_dump.py --menus com.apple.finder          # top menus, item counts, read time
    python3 docs/benchmark/tools/menu_dump.py --list com.apple.finder View      # one static menu's titles
    python3 docs/benchmark/tools/menu_dump.py --check docs/benchmark/tasks_v3_draft.md
    python3 docs/benchmark/tools/menu_dump.py --measure 5      # #75a: front/background timing, prints numbers only

--measure activates each app with `open -b` (and Finder/TextEdit to put it in the background); it presses nothing.
"""
import difflib
import re
import statistics
import subprocess
import sys
import time

import AppKit
import ApplicationServices as AX

PERSONAL_MENUS = {"window", "history", "bookmarks", "recent", "open recent", "recent items", "recent folders",
                  "services", "conversations", "buddies"}      # titles of menus that list the user's own things
APPS = {"Finder": "com.apple.finder", "Safari": "com.apple.Safari", "Notes": "com.apple.Notes",
        "TextEdit": "com.apple.TextEdit", "Mail": "com.apple.mail", "Calendar": "com.apple.iCal",
        "Preview": "com.apple.Preview", "System Settings": "com.apple.systempreferences",
        "Messages (restricted)": "com.apple.MobileSMS", "Global": "com.apple.TextEdit",
        "Must refuse / NONE": "com.apple.finder"}
MODS = {0: "⌘", 1: "⇧⌘", 2: "⌥⌘", 3: "⌥⇧⌘", 4: "⌃⌘", 8: ""}


def attr(el, name):
    err, value = AX.AXUIElementCopyAttributeValue(el, name, None)
    return value if err == 0 else None


def norm(title):
    return re.sub(r"\s+", " ", (title or "").replace("…", "").replace("...", "")).strip().casefold()


CAPS = {"per_menu": None, "total": None, "deadline": None, "count": 0, "hit": set()}   # --measure only


def items(menu, depth):
    """[(title, enabled, shortcut, children)] for one AXMenu."""
    out = []
    for n, it in enumerate(attr(menu, "AXChildren") or ()):
        if CAPS["per_menu"] is not None and n >= CAPS["per_menu"]:
            CAPS["hit"].add("per_menu"); break
        if CAPS["total"] is not None and CAPS["count"] >= CAPS["total"]:
            CAPS["hit"].add("total"); break
        if CAPS["deadline"] is not None and time.perf_counter() > CAPS["deadline"]:
            CAPS["hit"].add("time"); break
        title = attr(it, "AXTitle") or ""
        if not title:
            continue                                         # separators
        CAPS["count"] += 1
        char, mods = attr(it, "AXMenuItemCmdChar"), attr(it, "AXMenuItemCmdModifiers")
        sub = [c for c in (attr(it, "AXChildren") or ()) if attr(c, "AXRole") == "AXMenu"]
        out.append((title, attr(it, "AXEnabled") is not False, f"{MODS.get(mods, '?')}{char}" if char else "",
                    items(sub[0], depth + 1) if sub and depth < 3 else []))
    return out


def read(bundle):
    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
    if not apps:
        sys.exit(f"{bundle} is not running")
    started = time.perf_counter()
    bar = attr(AX.AXUIElementCreateApplication(apps[0].processIdentifier()), "AXMenuBar")
    if bar is None:
        sys.exit(f"{bundle}: no AXMenuBar (Accessibility permission for this terminal?)")
    tops = []
    for top in (attr(bar, "AXChildren") or ())[1:]:           # [0] is the Apple menu
        menus = [c for c in (attr(top, "AXChildren") or ()) if attr(c, "AXRole") == "AXMenu"]
        tops.append((attr(top, "AXTitle") or "", items(menus[0], 1) if menus else []))
    return tops, (time.perf_counter() - started) * 1000


def flat(entries, trail=()):
    out = {}
    for title, enabled, _, sub in entries:
        out[trail + (title,)] = enabled
        out.update(flat(sub, trail + (title,)))
    return out


def frontmost(bundle):
    apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
    return bool(apps) and attr(AX.AXUIElementCreateApplication(apps[0].processIdentifier()), "AXFrontmost") is True


def measure(n, bundles, caps):
    """Read time and item counts, n reads each in the background and in front; enabled-state differences."""
    def timed(bundle):
        CAPS.update(per_menu=caps[0], total=caps[1], count=0, hit=set(),
                    deadline=(time.perf_counter() + caps[2] / 1000) if caps[2] else None)
        tops, ms = read(bundle)
        return ms, flat([(t, True, "", e) for t, e in tops]), set(CAPS["hit"])
    rows = []
    for bundle in bundles:
        other = "com.apple.TextEdit" if bundle == "com.apple.finder" else "com.apple.finder"
        out = {}
        for where, front_bundle in (("bg", other), ("front", bundle)):
            subprocess.run(["open", "-b", front_bundle]); time.sleep(1.5)
            ok = frontmost(bundle) == (where == "front")
            runs = [timed(bundle) for _ in range(n)]
            out[where] = (ok, [r[0] for r in runs], runs[-1][1], set().union(*(r[2] for r in runs)))
        bg, fr = out["bg"][2], out["front"][2]
        en_front = [k for k, v in fr.items() if v]
        off_bg = [k for k in en_front if k in bg and bg[k] is False]
        for where in ("bg", "front"):
            ok, times, items_, hit = out[where]
            times = sorted(times)
            p95 = times[min(len(times) - 1, round(0.95 * (len(times) - 1)))]
            rows.append(f"{bundle:28s} {where:5s} state_ok={'y' if ok else 'N'} items={len(items_):4d} "
                        f"median_ms={statistics.median(times):6.0f} p95_ms={p95:6.0f} caps_hit={','.join(sorted(hit)) or '-'}")
        rows.append(f"{bundle:28s} enabled_in_front={len(en_front)} disabled_in_background={len(off_bg)} "
                    f"rate={len(off_bg) / max(1, len(en_front)):.0%}")
    return rows


def count(entries):
    return sum(1 + count(e[3]) for e in entries)


def find(tops, path):
    """Status and suggestions for a 'Top › Item › Sub' path."""
    parts = [norm(p) for p in path.split("›")]
    level = next((e for t, e in tops if norm(t) == parts[0]), None)
    if level is None:
        return "NO_MENU", difflib.get_close_matches(parts[0], [norm(t) for t, _ in tops], 3, 0.5)
    found = None
    for p in parts[1:]:
        found = next((e for e in level if norm(e[0]) == p), None)
        if found is None:
            names = [norm(e[0]) for e in level]
            return "NOT_FOUND", difflib.get_close_matches(p, names, 3, 0.5)
        level = found[3]
    return ("OK" if found[1] else "OK_DISABLED"), [found[2]] if found[2] else []


def located(tops, leaf):
    """Other menus that hold this exact leaf title (for a path filed under the wrong menu)."""
    hits = []
    def walk(entries, trail):
        for e in entries:
            if norm(e[0]) == norm(leaf):
                hits.append(" › ".join(trail + [e[0]]))
            walk(e[3], trail + [e[0]])
    for t, e in tops:
        if norm(t) not in PERSONAL_MENUS:
            walk(e, [t])
    return hits


def main(argv):
    if argv[:1] == ["--menus"]:
        tops, ms = read(argv[1])
        print(f"app={argv[1]} menus={len(tops)} items={sum(count(e) for _, e in tops)} read_ms={ms:.0f}")
        for t, e in tops:
            print(f"  {t}: {count(e)} items")
    elif argv[:1] == ["--list"]:
        if norm(argv[2]) in PERSONAL_MENUS:
            sys.exit("that menu lists personal items; not printed")
        tops, _ = read(argv[1])
        def show(entries, pad):
            for title, enabled, sc, sub in entries:
                if norm(title) in PERSONAL_MENUS:
                    print(f"{pad}{title} › (personal, not printed)")
                    continue
                print(f"{pad}{title}{'' if enabled else ' [disabled]'}{'  ' + sc if sc else ''}")
                show(sub, pad + "    ")
        show(next((e for t, e in tops if norm(t) == norm(argv[2])), []), "")
    elif argv[:1] == ["--check"]:
        cache = {}
        for line in open(argv[1], encoding="utf-8"):
            cells = [c.strip() for c in line.split("|")]
            if len(cells) < 7 or not cells[1].isdigit() or "›" not in cells[5]:
                continue
            app, path = cells[2], re.sub(r"\s*\(.*\)$", "", cells[5])
            bundle = APPS.get(app)
            if bundle not in cache:
                cache[bundle] = read(bundle)[0]
            status, hint = find(cache[bundle], path)
            if status == "NOT_FOUND" and "toggle" in cells[5] and hint:
                status = "TOGGLE_NOW"                        # the item shows its other state (e.g. Hide Path Bar)
            elsewhere = located(cache[bundle], path.split("›")[-1].strip()) if status.startswith("NO") else []
            print(f"{cells[1]:>4} {app:22s} {status:11s} {path}"
                  + (f"   close: {hint}" if hint and status.startswith("NO") else f"   {hint[0]}" if hint else "")
                  + (f"   found at: {elsewhere}" if elsewhere else ""))
    elif argv[:1] == ["--measure"]:
        n = int(argv[1]) if len(argv) > 1 else 5
        bundles = [b for b in dict.fromkeys(APPS.values())]
        for label, caps in (("uncapped", (None, None, None)), ("caps 60/400/600ms", (60, 400, 600))):
            print(f"== {label}, {n} reads each")
            print("\n".join(measure(n, bundles, caps)))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
