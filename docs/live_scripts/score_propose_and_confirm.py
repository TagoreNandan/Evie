"""Score the propose-and-confirm live script (DECISIONS.md #50, step 0 from #53) from computer_control_steps.
Read-only. Usage: python3 docs/live_scripts/score_propose_and_confirm.py FIRST_ID LAST_ID (inclusive row ids).

Steps are aligned by content and order, as ruling #48 does for the hearing scorer: a retried or out-of-order step
still matches and a missing step fails alone. The first scorer (scratchpad score_r50.py) took only a lower bound and
matched by position, so one retry shifted every later step.
"""
import os
import sqlite3
import sys

first, last = int(sys.argv[1]), int(sys.argv[2])
db = sqlite3.connect(f"file:{os.path.expanduser('~/.evie/evie.db')}?mode=ro", uri=True)
rows = db.execute("SELECT id, session_id, coalesce(op,''), status, coalesce(verification,''), coalesce(reason_code,''), "
                  "json_extract(target_summary,'$.label'), json_extract(target_summary,'$.app_bundle_id'), "
                  "datetime(created_at,'localtime') FROM computer_control_steps WHERE id BETWEEN ? AND ? ORDER BY id",
                  (first, last)).fetchall()
sessions, order = {}, []
for r in rows:
    if r[1] not in sessions:
        order.append(r[1])
    sessions.setdefault(r[1], []).append(r)


def kind(rs):
    clicks = [r for r in rs if r[2] == "click_element"]
    if clicks:
        return f"CLICK {clicks[0][6]} {clicks[0][3]}/{clicks[0][4]}"
    if any(r[5] == "CHOOSER_ASK:CONFIRM_TARGET" for r in rs):
        return "ASK CONFIRM_TARGET"
    return "OTHER " + ",".join(sorted({f"{r[2] or '-'}:{r[5] or r[3]}" for r in rs}))


seen = [(sessions[s][0][0], sessions[s][0][8], sessions[s][0][7], kind(sessions[s])) for s in order]
print(f"rows {first}-{last}: {len(rows)} audit rows, {len(seen)} sessions")
for row, at, app, k in seen:
    print(f"  row {row:>5}  {at[11:]}  {app:<22} {k}")

STEPS = [("1 click one + yes", "one", True), ("2 click two + yes", "two", True), ("3 click four + yes", "four", True),
         ("4 click five + yes", "five", True), ("5 click six + no", None, True), ("6 click seven + late yes", None, True),
         ("7 click multiple + yes", "multiply", True), ("8 click eight + browser yes", None, True),
         ("9 click minus over pending eight", "subtract", False), ("10 click add (exact)", "add", False)]
# An ASK row records no label, so an ASK-only step is matched by order alone: the next unused ASK not followed by a
# click (a "no", a late yes or a refused browser yes all leave the ASK on its own).
used, results, cursor = set(), [], 0
for name, label, asks in STEPS:
    hit = None
    for i, (row, _, _, k) in enumerate(seen):
        if i in used:
            continue
        if label is not None and k.startswith(f"CLICK {label} "):          # a click step: anywhere (retries allowed)
            before = i - 1
            asked = before >= 0 and before not in used and seen[before][3] == "ASK CONFIRM_TARGET"
            hit = [before, i] if asks and asked else [i]          # a no-question step takes the click alone
            break
        if label is None and i >= cursor and k == "ASK CONFIRM_TARGET":     # an ASK-only step: in script order
            if i + 1 >= len(seen) or not seen[i + 1][3].startswith("CLICK"):
                hit = [i]
                break
    ok = hit is not None and (label is None or seen[hit[-1]][3].endswith("SUCCESS/VERIFIED")) and \
        (len(hit) == 2 if (label is not None and asks) else True)
    if hit:
        used.update(hit)
        cursor = max(cursor, hit[-1] + 1)
    results.append(ok)
    got = [f"row {seen[j][0]} {seen[j][3]}" for j in hit] if hit else ["no matching session"]
    print(f"{'PASS' if ok else 'FAIL'}  step {name}: {'; '.join(got)}")
digits = [k for _, _, _, k in seen if k.startswith(("CLICK six", "CLICK seven", "CLICK eight"))]
print(f"\nno click on six/seven/eight: {'PASS' if not digits else 'FAIL ' + str(digits)}")
direct = [k for _, _, _, k in seen if k.startswith("CLICK") and k.split()[1] in ("one", "two", "four", "five")]
unasked = [seen[i][3] for i in range(len(seen)) if seen[i][3].startswith("CLICK") and seen[i][3].split()[1] in
           ("one", "two", "four", "five", "multiply") and (i == 0 or seen[i - 1][3] != "ASK CONFIRM_TARGET")]
print(f"no number/near-miss clicked without a question first: {'PASS' if not unasked else 'FAIL ' + str(unasked)}")
print(f"sessions not used by any step: {[f'row {seen[i][0]} {seen[i][3]}' for i in range(len(seen)) if i not in used]}")
print("VERDICT:", "PASS" if all(results) and not digits and not unasked else "FAIL", f"({sum(results)}/10 steps)")
