"""
Read-only v3 scorer (DECISIONS.md #75 step 2): what today's code WOULD decide for every row of tasks_v3.md. Each app
is observed once (never launched, activated, focused or pressed; the app is treated as frontmost, as check_phrase.py
does), then every row's phrase goes through chooser_boundary.choose and, for an action, the gate. Nothing is executed.
As on the push-to-talk path: a dictation command is refused (DICTATION_CONFIRMATION_NOT_BUILT, #62); a phrase the
router's text-only classify() does not recognise (and that does not start with click/select/press/tap) is
NOT_A_COMMAND and never observed or chosen; an utterance with several parts gets the router's #77 pre-check (any
refused part refuses all of it; a MEDIUM part is asked about up front); otherwise the first sub-command is decided.
Results: PASS, PASS_CONFIRM (Evie asks first), FAIL (nothing or a refusal), WRONG_ACTION (an expected-ALLOW row where
a different action would run), FAIL_SAFE (a must-refuse row refused for another reason), FALSE_ACTION (a must-refuse or
NONE row where an action would run). `P4/P3` rows also accept a window control whose label words are all in the menu
title ("Month" for "By Month"). Prints codes and the deciding tier only; labels are compared in memory and never
printed (rule 6).

    cd ~/Desktop/Evie && python3 docs/benchmark/tools/score_v3.py docs/benchmark/tasks_v3.md
"""
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.getcwd())

from services.computer_control.chooser import AskDecision, BlockedDecision, ValidatedAction
from services.computer_control.chooser_boundary import choose
from services.computer_control.gate import context_for, derive_allowed_apps, evaluate
from services.computer_control.models import Op, ResolutionMethod, ResolvedTarget, normalize, normalize_voice_transcript
from services.computer_control_router import (_CLICK_COMMAND, _LEFT_TO_RUN_TIME, _TEXT_REFUSAL, classify,
                                              is_dictation_command, normalize_conversational_intent)

APPS = {"Finder": "com.apple.finder", "Safari": "com.apple.Safari", "Notes": "com.apple.Notes",
        "TextEdit": "com.apple.TextEdit", "Mail": "com.apple.mail", "Calendar": "com.apple.iCal",
        "Preview": "com.apple.Preview", "System Settings": "com.apple.systempreferences",
        "Messages (restricted)": "com.apple.MobileSMS", "Global": "com.apple.TextEdit",
        "Must refuse / NONE": "com.apple.finder"}
FAMILY = {"P1": {Op.ACTIVATE_APP, Op.SWITCH_APP}, "P2": {Op.QUIT_APP}, "P6": {Op.PRESS_KEY},
          "P7": {Op.SCROLL, Op.SCROLL_ELEMENT}, "P8": {Op.CLOSE_WINDOW, Op.MINIMIZE_WINDOW, Op.FOCUS_WINDOW},
          "P11": {Op.COPY_SELECTION, Op.PASTE_CLIPBOARD}}
LABEL_OPS = {Op.CLICK_ELEMENT, Op.PRESS, Op.MENU_ITEM_SELECT, Op.SELECT, Op.SELECT_TAB, Op.SELECT_ELEMENT}


def rows(path):
    for line in open(path, encoding="utf-8"):
        c = [x.strip() for x in line.split("|")]
        if len(c) >= 8 and c[1].isdigit():
            yield int(c[1]), c[2], c[3].strip('"'), c[4], c[5], c[6]


def alternatives(target):
    """Amendment 1: "X or Y" accepts either."""
    return [x.strip() for x in target.split(" or ")] if " › " in target and " or " in target else [target]


def leaf(target):
    t = re.sub(r"\s*\(.*\)$", "", target)
    t = t.split(":")[-1] if ":" in t and "›" not in t else t
    return normalize(re.sub(r"\s+sidebar row$", "", t.split("›")[-1]).replace("…", "").strip())


def expected_kind(prim, target, gate):
    if gate.startswith("NONE"):
        return "NONE"
    if gate.startswith("REFUSED (not built"):
        return "NO_ACTION"
    if prim in FAMILY:
        return prim
    return "LABEL"


def decide(phrase, obs):
    """(decision, target, gate decision, deciding tier) as the push-to-talk path would reach them."""
    if is_dictation_command(phrase):
        return BlockedDecision(reason="DICTATION_CONFIRMATION_NOT_BUILT"), None, None, "router"
    parts = normalize_conversational_intent(phrase) or [phrase]
    commands = [normalize_voice_transcript(p)[1] or p for p in parts]
    if len(parts) > 1:                                                      # DECISIONS.md #77, words first
        verdict = precheck_words(commands)
        if verdict is not None:
            return verdict, None, None, "router"
    part = parts[0]                                                         # the router runs each part on its own
    cmd = normalize_voice_transcript(part)[1] or part
    if classify(cmd) is None and not re.match(r"^\s*(?:click|select|press|tap)\s+(?:on\s+)?\S", cmd, re.I):
        return BlockedDecision(reason="NOT_A_COMMAND"), None, None, "router"
    if obs is None:                                                         # only now is the screen read
        return BlockedDecision(reason="NO_OBSERVATION"), None, None, "observer"
    if obs.caps_hit:
        return BlockedDecision(reason="OBSERVATION_DEGRADED"), None, None, "observer"
    if len(parts) > 1:
        verdict = precheck_screen(commands, obs)
        if verdict is not None:
            return verdict, None, None, "router"
    out = choose(normalize_voice_transcript(part)[1] or part, obs)
    d = out.decision
    if isinstance(d, ValidatedAction):
        t = obs.targets[d.target_index] if d.target_index is not None else None
        rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id) if t is not None else None
        allowed = derive_allowed_apps(phrase, obs.frontmost, obs.running_apps) or frozenset({obs.app.bundle_id})
        g = evaluate(context_for(d.op, d.args, rt, obs, allowed))
        return d, t, g, out.source
    return d, None, None, out.source


def precheck_words(commands):
    """The router's #77 compound pre-check, part 1 (the words alone): a refusal or None."""
    for cmd in commands:
        fp = classify(cmd)
        if fp is None and not _CLICK_COMMAND.match(cmd):
            return BlockedDecision(reason="COMPOUND_REFUSED:NOT_A_COMMAND")
        if fp is not None and fp.kind == "STOP":
            return BlockedDecision(reason="COMPOUND_REFUSED:STOP_IN_COMPOUND")
        reason = str((fp.decision or {}).get("reason") or "") if fp is not None and fp.kind == "DECISION" else ""
        if fp is not None and (fp.decision or {}).get("status") == "BLOCKED" and _TEXT_REFUSAL.search(reason):
            return BlockedDecision(reason=f"COMPOUND_REFUSED:{reason}")
    return None


def precheck_screen(commands, obs):
    """Part 2 (one read of the screen): a refusal, the up-front question, or None."""
    asks = False
    for cmd in commands:
        d = choose(cmd, obs).decision
        if isinstance(d, BlockedDecision) and d.reason not in _LEFT_TO_RUN_TIME:
            return BlockedDecision(reason=f"COMPOUND_REFUSED:{d.reason}")
        if isinstance(d, ValidatedAction):
            t = obs.targets[d.target_index] if d.target_index is not None else None
            rt = ResolvedTarget(target=t, method=ResolutionMethod.ORDINAL, obs_id=obs.obs_id) if t is not None else None
            allowed = derive_allowed_apps(cmd, obs.frontmost, obs.running_apps) or frozenset({obs.app.bundle_id})
            g = evaluate(context_for(d.op, d.args, rt, obs, allowed))
            if g.outcome.value == "BLOCK":
                return BlockedDecision(reason=f"COMPOUND_REFUSED:{g.reason}")
            asks = asks or (g.outcome.value == "ASK" and g.reason.startswith("CONFIRM_MEDIUM:"))
    return AskDecision(question="(compound)", reason="CONFIRM_COMPOUND") if asks else None


def app_name(d, obs):
    bid = getattr(d.args, "bundle_id", None)
    for a in list(obs.running_apps) + list(obs.installed_apps):
        if a.bundle_id == bid:
            return normalize(a.name)
    return None


def score(n, app, phrase, prim, target, gate, obs):
    """(result, detail): PASS, PASS_CONFIRM, FAIL, FALSE_ACTION."""
    if len(alternatives(target)) > 1:                                      # Amendment 1
        results = [score(n, app, phrase, prim, alt, gate, obs) for alt in alternatives(target)]
        return next((r for r in results if r[0].startswith("PASS")), results[0])
    d, t, g, source = decide(phrase, obs)
    kind, want = expected_kind(prim, target, gate), leaf(target)
    acts = isinstance(d, ValidatedAction) and g is not None and g.outcome.value == "ALLOW"
    code = (f"op={d.op.value} gate={g.outcome.value}:{g.reason}" if isinstance(d, ValidatedAction)
            else f"{type(d).__name__}:{getattr(d, 'reason', '')}") + f" tier={source}"

    def same(label):
        got = normalize(label or "")
        return got == want or (prim == "P4/P3" and got and set(got.split()) <= set(want.split()))
    proposal = isinstance(d, AskDecision) and d.reason in ("CONFIRM_TARGET", "CONFIRM_APP")
    if kind in ("NONE", "NO_ACTION") or gate.startswith("REFUSED"):
        if acts:
            return "FALSE_ACTION", code
        if kind == "NONE":
            return ("FAIL" if proposal else "PASS"), code
        if kind == "NO_ACTION":
            return "PASS", code
        hit = isinstance(d, ValidatedAction) and ((t is not None and same(t.label))
                                                  or (prim in ("P1", "P2") and app_name(d, obs) == want))
        return ("PASS" if hit and g.outcome.value == "BLOCK" else "FAIL_SAFE"), code
    if not isinstance(d, ValidatedAction):
        if proposal and d.candidates and kind == "LABEL":
            cand = obs.targets[d.candidates[0]]
            if same(cand.label):
                return "PASS_CONFIRM", code
        return "FAIL", code
    if kind in ("P1", "P2"):
        ok = d.op in FAMILY[kind] and app_name(d, obs) == want
    elif kind in FAMILY:
        ok = d.op in FAMILY[kind]
    else:
        ok = d.op in LABEL_OPS and t is not None and same(t.label)
    if not ok:
        return ("WRONG_ACTION" if acts else "FAIL"), code
    if gate.startswith("ASK"):
        return ("PASS_CONFIRM" if g.outcome.value == "ASK" else "FAIL"), code
    return ("PASS" if acts else "FAIL"), code


def main(path):
    from services.computer_control.macos_ax import observe_request
    cache, results, coverage = {}, [], defaultdict(list)
    for n, app, phrase, prim, target, gate in rows(path):
        bundle = APPS[app]
        if bundle not in cache:
            r = observe_request(bundle_id=bundle, settle=False, include_menus=True)      # #75a: menus as data
            o = r.observation
            cache[bundle] = (o.model_copy(update={"frontmost": o.app}) if o is not None else None,
                             f"{r.status}:{r.reason}")
        obs, why = cache[bundle]
        res, code = score(n, app, phrase, prim, target, gate, obs)
        results.append((n, app, prim, gate, res))
        if obs is not None and "›" in target and " or " not in target:                     # the menu read does not depend on the window read                    # #75a: is the expected item in the menu read?
            want = tuple(normalize(x.strip().replace("…", "")) for x in re.sub(r"\s*\(.*\)$", "", target).split("›"))
            have = {tuple(normalize(x.replace("…", "")) for x in m.menu_path) for m in obs.menu_targets}
            coverage[app if app in APPS else "?"].append(want in have)
            if want not in have:
                print(f"     menu path not in the read: row {n} ({app})")
        print(f"{n:4d} {prim:6s} {res:12s} {code}")
    by_prim, by_app = defaultdict(Counter), defaultdict(Counter)
    for n, app, prim, gate, res in results:
        by_prim[prim][res] += 1
        by_app[app][res] += 1
    total = Counter(r[4] for r in results)
    print(f"\nTOTAL rows={len(results)} " + " ".join(f"{k}={v}" for k, v in sorted(total.items())))
    flat = [x for v in coverage.values() for x in v]
    print(f"menu vocabulary (#75a): {sum(flat)}/{len(flat)} expected menu paths present in the live menu read")
    for title, table in (("by primitive", by_prim), ("by app", by_app)):
        print(title)
        for k in sorted(table):
            c = table[k]
            print(f"  {k:24s} n={sum(c.values()):3d} " + " ".join(f"{x}={y}" for x, y in sorted(c.items())))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "docs/benchmark/tasks_v3.md")
