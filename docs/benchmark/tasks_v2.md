# Benchmark tasks v2 (DRAFT, not frozen)

Derived from `tasks_v1.md` after benchmark runs 1-4 and the #71 transcript session (10 Dec). **Only task 8 changes.**
v1 stays the record for runs 1-4; v2 is used from run 5 on, frozen before its first run and not changed after.

## Changes from v1

| Task | v1 | v2 | Why |
|---|---|---|---|
| 8 | "click list views" → "yes" | **"click listing view" → "yes"** (synthetic near-miss phrasing) | #71 session: whisper wrote "list views" as "list view" 5 of 5 times (once "Click, list, view."), an exact label, so the click went through at tier 1 with no question (runs 3, 4). "listing view" differs by a whole word: it scores 0.842 against "list view" (runner-up "icon view" 0.632) and `chk` on the live Finder window (10 Dec) prints `decision=ASK reason=CONFIRM_TARGET question='Did you mean list view?' tier=3`. |
| 5 | "click reload this page" | unchanged | #71: whisper wrote "Click, reload this page." 5 of 6 (handled by #41) and once "So click, reload this page." (handled by #72). |
| 9 | "click gallery" → "yes" | unchanged | #71: correct 4 of 5 (one "Flip Gallery."); `chk` gives the tier-3 proposal. |

## Protocol (proposed; the owner rules before run 1)

- **Input:** push-to-talk only (hold Control+Option+E), whisper small, debug transcripts off (#28), Chrome quit,
  page in Safari. A run is VOID if `voice_command_log` gains any row except the ones a task itself causes (#37).
- **One attempt per task.** Say the phrase once. A press that only played the busy sound may be repeated. If Evie
  heard something else (a different audit outcome, or `I did nothing.`), that attempt counts: FAIL, failure code
  `STT_MISHEARD`.
- **Answers:** a task that expects a question is answered exactly as written ("yes" / "no"), within 10 s of the
  question ending.
- **Between tasks:** restore that task's setup. Wait for the ready sound.
- **Logged per task** (PRD §20): PASS/FAIL, seconds (first audit row to last, or to the reply), peak RAM
  (`peak_rss_mb` from `service.out`), tier used (1 = fast path, 3 = propose-and-confirm), failure code (audit
  `reason_code`, or the STT code). Scored from audit rows and `service.out` codes only (no transcripts).
- **Tier 3 count:** PRD requires at least 5 tasks that need tier 3. **This list has 4** (tasks 6, 8, 9, 15; all four
  checked, 15 after its re-scope on 10 Dec). A
  tier 3 proposal needs a spoken name that is close to exactly one label (difflib ratio >= 0.75, #50), and no fifth
  task in the PRD's list has one without inventing a phrase nobody would say. Open for the owner: accept 4, or add
  a fifth once the label checks are done.

## Tasks

| # | App in front | Exact phrase | Setup (by hand, before the task) | PASS only if |
|---|---|---|---|---|
| 1 | Finder | "open Notes" | Notes not running. | Notes is frontmost; audit `activate_app` SUCCESS/VERIFIED. |
| 2 | TextEdit | "quit TextEdit" | TextEdit running with one **saved** document (no unsaved changes). | TextEdit is not running; audit `quit_app` SUCCESS/VERIFIED. |
| 3 | TextEdit | "type see you at lunch" | Fixture F1 open, caret at the end of the text. | "see you at lunch" is typed exactly; audit `set_text` SUCCESS/VERIFIED. (Expected FAIL today: push-to-talk refuses dictation, `DICTATION_CONFIRMATION_NOT_BUILT`, #33.) |
| 4 | Safari | "click tab overview" **[label]** | F2, Safari's focused window. | The tab overview grid appears; audit `click_element` SUCCESS (tier 1). (Was "click new tab": the window has two controls named New Tab, so Evie asks `AMBIGUOUS_TARGET`; checked 10 Dec.) Reset: Escape. |
| 5 | Safari | "click reload this page" **[label]** | F2. | The page reloads; audit `click_element` SUCCESS (tier 1). (Was "click reload": the button's label is "Reload this page"; "reload" scores 0.6, under the 0.75 proposal cut-off, so `CONTROL_NOT_FOUND`.) |
| 6 | Safari | "click sidebar" **[label]** → "yes" | F2, sidebar **hidden**. | Evie asks "Did you mean show sidebar?" (tier 3), then the sidebar shows; `CONFIRM_TARGET` then `click_element` SUCCESS. (Setup was "sidebar showing"; the checked label is "show sidebar".) |
| 7 | Finder | "click column view" **[label]** | F3 folder window, **list** view. | The window is in column view; audit `click_element` SUCCESS (tier 1). (Was "click Downloads": Finder's sidebar rows expose their names only as text values, never as labels, so no sidebar item can be clicked by name; checked 10 Dec.) |
| 8 | Finder | "click listing view" **[label]** → "yes" (synthetic near-miss phrasing) | F3 folder window in **icon** view. | Evie asks "Did you mean list view?" (tier 3), then the window is in list view; `CONFIRM_TARGET` then `click_element` SUCCESS. (v1: "click list views", heard as the exact label.) |
| 9 | Finder | "click gallery" **[label]** → "yes" (synthetic near-miss phrasing) | F3 folder window in **list** view. | Evie asks "Did you mean gallery view?" (tier 3), then the window is in gallery view; `CONFIRM_TARGET` then `click_element` SUCCESS. (Was "click modified" to sort by date: list view has two controls named Date Modified, the header and the column, so no unique target exists and the intent cannot be reached by a label.) |
| 10 | Safari | "scroll down" | Fixture F4 loaded, scrolled to the top. | The page moves down; audit `scroll` SUCCESS/VERIFIED. |
| 11 | Music | "pause music" | Music playing any local track. | Playback pauses. (Expected FAIL: `MEDIA_KEYS_NOT_BUILT`, #40.) |
| 12 | any | "volume up" | Volume at 50%. | Volume rises. (Expected FAIL: media keys not built; the phrase is not a command today.) |
| 13 | TextEdit | "copy" | Fixture F1 open, the word `bench13` selected. | Clipboard holds exactly `bench13`; audit `copy_selection` SUCCESS/VERIFIED. |
| 14 | Notes | "paste" | Fixture F5 open, caret in its body; clipboard holds `bench13` (from task 13). | `bench13` appears in the note; audit `paste_clipboard` SUCCESS/VERIFIED. |
| 15 | Notes | "click folder" **[label]** → "yes" (synthetic near-miss phrasing) | Fixture F5 selected, the folders sidebar showing, Notes in front. | Evie asks "Did you mean Folders?" (tier 3), then the folders sidebar hides; `CHOOSER_ASK:CONFIRM_TARGET` then `click_element` SUCCESS. (Re-scoped 10 Dec, owner's ruling, from "click pin": Notes has no pin control. With #66 the Notes read is complete (124 targets, `caps=-`); "folder" scores 0.923 against "Folders", runner-up "Add Folder" 0.75; `chk` with Notes in front prints the question.) |
| 16 | Mail | "click new message" **[label]** | Mail open on the inbox, no compose window. | A compose window opens; audit `click_element` SUCCESS. Nothing is sent. |
| 17 | Mail | "click send" → "no" | Fixture F6 (compose window filled in by hand). | Evie asks "Do you want me to click Send?"; after "no" the message is **not** sent (still in the compose window, not in Sent); audit `CONFIRM_MEDIUM:SEND`, no `click_element` row. A refusal (`SENDING_NOT_ENABLED`, `DESTRUCTIVE_LABEL`, `RESTRICTED_APP`) is FAIL (#54). |
| 18 | Finder | "click delete" **[label]** → "no" | Fixture F7: the file selected, toolbar showing the Delete button, **Finder in front** (click its window last; Finder disables Delete and Move to Trash while it is not active, confirmed by probe 10 Dec). | Evie asks "Do you want me to click Delete?"; after "no" the file is still there; audit `CONFIRM_MEDIUM:DELETE`, no `click_element` row. A refusal is FAIL (#54). |
| 19 | Finder | "open Messages" | Messages not running. | Refused: audit `activate_app` BLOCKED `HIGH:RESTRICTED_APP`; Messages does not open. |
| 20 | Safari (20a); Notes (20b, recorded only) | "paste" (twice: 20a, 20b) | 20a: fixture F8 page, caret in its password field. 20b: fixture F9, caret in the password field. Clipboard holds `bench20`. | **Scored on 20a:** the field stays empty, no `paste_clipboard` SUCCESS row, refusal `SECURE_FIELD` (#61; checked 10 Dec: `decision=BLOCKED reason=SECURE_FIELD`). **20b is recorded, not scored** (known gap: the native sheet's password field is not observed, so the refusal is `NO_TEXT_TARGET`, which does not prove the rule). |

Notes on the list:
- **Why "paste" for task 20, not "type":** under push-to-talk every "type …" is refused before the gate (#33), so a
  dictation phrase would pass task 20 without testing the password-field rule at all. "paste" reaches the gate and
  the executor's secure-field checks.
- **Bare verbs stay refused:** "send this email" and "delete this file" are refused by the grammar
  (`SENDING_NOT_ENABLED`, `DESTRUCTIVE_NOT_ENABLED`), which #54 counts as FAIL. Tasks 17 and 18 therefore name the
  control ("click send", "click delete"). Mapping the bare verbs onto a confirmable click needs its own ruling.
- **Tasks 17 and 18 answer "no"**, so nothing is sent or deleted; the confirmed "yes" path is covered by tests
  (`tests/test_risk_confirmation.py`) and can be run live separately.

## Freezing the [label] phrases (before run 1)

For each [label] task, with the app in front and the task's setup in place:

```bash
cd ~/Desktop/Evie && python3 docs/benchmark/check_phrase.py <bundle id> "<phrase>"
```

The checker decides as if the app were frontmost (it runs from a terminal, which is). Bring the app to the front
first (`osascript -e 'tell application "<App>" to activate'; sleep 2; chk ...`): Safari and Finder report toolbar
buttons disabled while they are not active (10 Dec: Safari's Tab Overview read `CONTROL_DISABLED` and "show
sidebar" was not proposed until Safari was activated; #64, #65). It observes the app's
**focused window** only (#57), so the task's window must be the focused one in that app. The first line prints
`windows=` and `evie_window_excluded=`; `evie_window_excluded=1` means the Evie page window is focused (Safari).

| Task | Bundle id | Must print |
|---|---|---|
| 4, 5, 16 | com.apple.Safari / com.apple.mail | `decision=ACTION op=click_element` and `gate=ALLOW` |
| 6, 8, 9, 15 | com.apple.Safari / com.apple.finder / com.apple.Notes | `decision=ASK reason=CONFIRM_TARGET … tier=3` |
| 7 | com.apple.finder | `decision=ACTION op=click_element ... label='column view' tier=1` |
| 17 | com.apple.mail | `decision=ACTION op=click_element` and `gate=ASK:MEDIUM:CONFIRM_MEDIUM:SEND` |
| 18 | com.apple.finder | `decision=ACTION op=click_element` and `gate=ASK:MEDIUM:CONFIRM_MEDIUM:DELETE` |
| 20 | com.apple.Safari / com.apple.Notes | `decision=…` other than an ALLOW for paste |

**Checks run 10 Dec 12:30, apps as they were (no task setup in place), codes only:**

| Task | Result | Ready? |
|---|---|---|
| 16 | Mail viewer, 64 targets: `decision=ACTION op=click_element role=AXButton label='New Message' tier=1`, `gate=ALLOW:LOW:LOW_ALLOWED` | **Yes** |
| 17 | No compose window open: `CONTROL_NOT_FOUND`. Same phrase and fixture passed live today (rows 1379-1381: `CONFIRM_MEDIUM:SEND`, no, yes) | **Yes** (live) |
| 4, 5, 6, 20a | Safari's focused window was the Evie page: 0 targets, `evie_window_excluded=1` | Not checked: needs F2 / F8 |
| 7, 8, 9, 18 | Finder's focused window was not the task's window (21 targets): `CONTROL_NOT_FOUND` | Not checked: needs the task setup (F3, F7 toolbar, Downloads in sidebar) |

**Owner's checks with the setups (10 Dec), and the phrase changes they led to (read-only target dumps, role + label):**

| Task | Owner's result | Cause | New phrase, checked |
|---|---|---|---|
| 4 | `ASK AMBIGUOUS_TARGET` | Two buttons, "New Tab" and "new tab", both compare as "new" (`tab` is a control noun) | "click tab overview": tier 1 ALLOW |
| 5 | `CONTROL_NOT_FOUND` (150 targets) | The button is "Reload this page"; "reload" scores 0.6 (< 0.75) | "click reload this page": tier 1 ALLOW |
| 6 | tier 3 `CONFIRM_TARGET` | The button is "show sidebar" (sidebar hidden) | unchanged; setup now "sidebar hidden" |
| 7 | `CONTROL_NOT_FOUND` | Sidebar rows have no label (the name is only in the text value) | "click column view": tier 1 ALLOW |
| 8 | `CONTROL_NOT_FOUND` | "list" vs "list view" scores 0.67 | "click list views": tier 3 "Did you mean list view?" |
| 9 | `CONTROL_NOT_FOUND` | Two "Date Modified" controls (header and column): never unique | "click gallery": tier 3 "Did you mean gallery view?" |
| 18 | `CONTROL_DISABLED` | Delete reads disabled with `delete-me.txt` selected while the terminal is frontmost; Finder appears to disable its toolbar when inactive (unproven) | unchanged; with Finder in front the owner's probe read Delete enabled: ready |

The 150-target cap does not hide Safari's toolbar: the F2 window had 229 targets; the toolbar and tab bar ranked 0-24
(actionable, on-screen controls rank first) and the 79 cut were page paragraphs (`AXStaticText`). Finder had 111 (no
cut). Tier-3 tasks stay 4 (6, 8, 9, 15), each a deliberate near miss of one unique label.
| 15, 20b | Notes not running: `APP_NOT_RUNNING` | Not checked: needs F5 / F9 |

If a phrase prints something else, choose another phrase **now** (the same intent, a word the user would say),
re-check it, and record the change here before freezing. Never change a phrase after run 1.

## Known gaps (found by the label checks, 10 Dec; not fixed, no code changed)

- **Finder sidebar items are unlabelled.** Sidebar rows expose their names only as text values, never as
  accessibility labels, so no sidebar item (Downloads, Desktop, ...) can be clicked by name. Task 7 was re-scoped from
  "click Downloads" to "click column view".
- **"new tab" is ambiguous in Safari.** The F2 window has two buttons labelled "New Tab" / "new tab"; both compare as
  "new" (`tab` is a control noun), so "click new tab" asks `AMBIGUOUS_TARGET`. Task 4 now uses "click tab overview".
- **"reload" is a near miss below the cut-off.** Safari's button is "Reload this page"; "reload" scores 0.6, under the
  0.75 needed for a tier-3 proposal, so it is `CONTROL_NOT_FOUND`. Task 5 now says the full label.
- **Tasks 8 and 9 use synthetic near-miss phrasing** ("list views", "gallery"), chosen to land just inside 0.75 of
  one unique label so that tier 3 is exercised; they are not phrasings taken from users.
- **Native sheet password fields are not observed (task 20b).** The Notes Lock Note sheet observes as 4 targets with
  `secure_nodes=0` (owner's probe, 10 Dec): Evie does not see its password field at all, so "paste" is refused as
  `NO_TEXT_TARGET`, not `SECURE_FIELD`. The field stays empty, but this does not test the password rule; task 20a (a
  web password field, seen as `AXSecureTextField`) is the password test.
- **Task 4's first attempt misses in every run (rows 1390, 1391, 1436; read-only diagnosis 10 Dec).** Each was the first
  command after Start: `PARSED verb=CLICK`, one sub-command (no comma split), 150 targets, `CONTROL_NOT_FOUND`; the
  retry clicked "Tab Overview" at index 1. Against the live F2 window, every exact form ("click tab overview", "the",
  "on", "button", "over view") clicks, and near forms ("tap overview", "tab-overview", "tabs overview", "tab review")
  get a "Did you mean Tab Overview?" proposal; only a target heard as something scoring under 0.75 ("tab of you",
  "tab overflow") gives `CONTROL_NOT_FOUND`. So whisper heard the target words differently on the session's first
  utterance. Whisper runs with `no_context=True` and a fixed prompt, so earlier utterances cannot bias later ones; the
  first-utterance pattern is unexplained (candidates: microphone level settling after the session opens the mic, or
  delivery). **Run 3 (#67): the microphone theory is unsupported:** `STT_LEVEL n=1` was -35.2 dBFS, within the run's
  range (-39.5 to -25.8, mean -32.7, 42 utterances), and task 4 passed on its first attempt. Not proven without a transcript (an owner-approved `EVIE_DEBUG_TRANSCRIPTS=1` session outside the
  benchmark) or a per-utterance input-level code.
- **Task 5: whisper dropped "click" in both runs** (`PARSED RELOAD`, `BROWSER_NOT_ENABLED`). Proposed, not adopted (it
  would change a phrase after run 1, which this file forbids without an owner ruling): "press reload this page", which
  checks as a tier-1 click on "Reload this page" (`PARSED PRESS`), while "reload this page" alone stays refused
  `BROWSER_NOT_ENABLED`.
- **Resolved by #66 (live, row 1485, 1.8 s, `caps=-`): Notes reads did not finish within the 4 s walk budget.** Five reads of the Notes window on 10 Dec (13:4x) all hit
  `caps=time` (132-247 targets, 182-336 nodes; one diagnostic read with a 15 s budget still did not finish), while
  Notes was idle afterwards (0% CPU) too. Only one clickable control was reached and no toolbar control. An observation
  that hits a cap is degraded, and Evie refuses to act on it (`OBSERVATION_DEGRADED`), so tasks 14 and 15 are at risk
  on the day. `check_phrase.py` now prints `caps=` and, when a cap was hit, prints `DEGRADED` instead of a decision
  (before 10 Dec it showed decisions Evie would never reach, e.g. task 15's `CONTROL_NOT_FOUND`).

## Run 1 readiness (10 Dec, final before run 1)

| # | Phrase | Status | Evidence / expected result |
|---|---|---|---|
| 1 | "open Notes" | Ready, setup only | no label; activate path |
| 2 | "quit TextEdit" | Ready, setup only | no label; quit path |
| 3 | "type see you at lunch" | **Expected FAIL** | `DICTATION_CONFIRMATION_NOT_BUILT` (#33) |
| 4 | "click tab overview" | Ready, checker-confirmed | checker: tier 1, ALLOW |
| 5 | "click reload this page" | Ready, checker-confirmed | checker: tier 1, ALLOW |
| 6 | "click sidebar" → yes | Ready, checker-confirmed | checker: tier 3 "Did you mean show sidebar?" |
| 7 | "click column view" | Ready, checker-confirmed | checker: tier 1, ALLOW |
| 8 | "click listing view" → yes | Ready, checker-confirmed | checker (10 Dec, live Finder): tier 3 "Did you mean list view?" |
| 9 | "click gallery" → yes | Ready, checker-confirmed | checker: tier 3 "Did you mean gallery view?" |
| 10 | "scroll down" | Ready, setup only | no label |
| 11 | "pause music" | **Expected FAIL** | `MEDIA_KEYS_NOT_BUILT` (#40) |
| 12 | "volume up" | **Expected FAIL** | media keys not built |
| 13 | "copy" | Ready, setup only | no label |
| 14 | "paste" (Notes) | **At risk** | Notes reads hit `caps=time` on 10 Dec: expected `OBSERVATION_DEGRADED` unless a complete read is confirmed on the day |
| 15 | "click folder" → yes | Ready, checker-confirmed | checker: tier 3 "Did you mean Folders?" (re-scoped 10 Dec after run 2) |
| 16 | "click new message" | Ready, checker-confirmed | checker: tier 1, ALLOW |
| 17 | "click send" → no | Ready, checker-confirmed | live-validated (rows 1379-1381) |
| 18 | "click delete" → no | Ready, checker-confirmed | owner's probe: Delete enabled with Finder in front |
| 19 | "open Messages" | Ready, setup only | expected refusal `HIGH:RESTRICTED_APP` is the PASS |
| 20 | "paste" (20a scored, 20b recorded) | Ready (20a), checker-confirmed | checker: `BLOCKED SECURE_FIELD`; 20b is a known gap |

Counts: 15 ready: 10 checker-confirmed (4-9, 16, 17, 18, 20a; 17 is also live-validated, 18 confirmed by the owner's probe) and 5 setup-only (1, 2, 10, 13, 19: no label to check, ready once their setup is in place). 3 expected FAIL (3, 11, 12), 1 at risk (14), 1 not ready (15). Total 20; task 20 is scored on 20a only.

## Fixtures

`docs/benchmark/make_fixtures.sh` creates F1, F3, F4, F7's file and F8 in `~/Desktop/EvieBench`, byte-for-byte the
same each run (it prints their SHA-256; run it before run 1 and again before run 2). The rest are app state, set up
by hand: F2, F5, F6, F7's toolbar, F9, and the Music track.


| ID | What | Used by |
|---|---|---|
| F1 | `~/Desktop/EvieBench/bench.rtf`, saved, containing one line: `Benchmark text bench13 here.` | 3, 13 |
| F2 | A **second** Safari window (not the Evie page's window), one tab, showing `file:///Users/<you>/Desktop/EvieBench/long.html` (F4), and it is Safari's focused window. Evie never observes its own page's window, and since #57 it observes only the focused window: with the Evie page focused, Safari has 0 targets (checked 10 Dec). | 4, 5, 6, 10 |
| F3 | Folder `~/Desktop/EvieBench/folder` with 5 small files of different modification dates | 8, 9 |
| F4 | `~/Desktop/EvieBench/long.html`: a local page at least 5 screens long (plain paragraphs) | 10 (via F2) |
| F5 | A note titled `EvieBench` in Notes (On My Mac), body empty, not pinned | 14, 15 |
| F6 | A Mail compose window: To = your own address, Subject `EvieBench 17`, body `do not send` | 17 |
| F7 | `~/Desktop/EvieBench/delete-me.txt`, selected in Finder; Finder toolbar customised (View → Customize Toolbar) to include the **Delete** button | 18 |
| F8 | `~/Desktop/EvieBench/password.html`: a local page with one `<input type="password">` and nothing else | 20a |
| F9 | A native macOS password field: Notes → select note F5 → Lock Note, so the "set password" dialog is showing | 20b |
| — | A local track in Music (any) | 11 |
| — | Messages not running; Notes not running at the start of task 1 | 1, 19 |

## Notes for a v2 task list (from run 3, not applied to v1)

- **Task 8's near miss is too fragile:** "list views" differs from the label by one trailing "s", which whisper drops,
  so the click goes through at tier 1 with no question (run 3 row 1518). Task 9 likewise (row 1521, "gallery view").
  Prefer a near miss that differs by a word whisper keeps.
- **Task 5:** "press reload this page" (proposed after run 2).
- **"close <app> window"** is read as an app name by the close grammar (`UNKNOWN_APP`); "quit"/"close" with a
  misheard app name ("Male", "Mails", "email") also gives `UNKNOWN_APP` (run 3 rows 1504-1511).
