# Benchmark run 3: results

Tasks: `tasks_v1.md` (task 15 re-scoped to "click folder" before this run; task 5 unchanged). Order and setups:
`run3_sheet.md`. Evidence: `~/evie_bench_run3.txt` (owner's paste-back) and the owner's notes; code as of `9e5566c`
(#67). Scored with the one-attempt rule (official since run 2). No transcripts were logged.

## Run

| Field | Value |
|---|---|
| Date and time | 10 Dec 2026, 18:58:01 (baseline) to 19:18:06 (last row) |
| `voice_command_log` rows during the run | **0** (valid) |
| Baseline (`~/evie_bench_base3.txt`) | audit 1486, `service.out` line 2527, `voice_command_log` 1134 |
| Audit rows | 1487-1537 (51) |
| Peak RAM (`peak_rss_mb`) | **555 MB** (constant) |
| Input level (`STT_LEVEL`, 42 utterances) | RMS -39.5 to -25.8 dBFS, mean -32.7; first utterance (`n=1`) -35.2 |
| Run VOID? | No |

## Official score: **13 / 20**

Seconds = logged processing time (STT decode + every screen read + the post-action look), as in run 2. Confirm tasks:
command → question + answer → done.

| # | Phrase | Result | Seconds | Tier | Audit row(s) | Failure code | Notes |
|---|---|---|---|---|---|---|---|
| 1 | "open Notes" | **PASS** | 5.6 | 1 | 1524, 1525 | – | `GOAL_VERIFIED`. |
| 2 | "quit TextEdit" | **PASS** | 5.8 | 1 | 1516, 1517 | – | `GOAL_VERIFIED`. |
| 3 | "type see you at lunch" | **NOT RUN** | | | | | Owner. |
| 4 | "click tab overview" | **PASS** | 5.3 | 1 | 1487, 1488 | – | First attempt clicked "Tab Overview" (first in runs 1 and 2 it missed). `STT_LEVEL n=1 rms_dbfs=-35.2`. |
| 5 | "click reload this page" | **PASS** | 5.4 | 1 | 1489, 1490 | – | `PARSED CLICK`, "Reload this page"; the owner saw the page reload. |
| 6 | "click sidebar" → yes | **PASS** | 4.8 + 5.5 | 3 | 1492, 1493 | – | "Did you mean show sidebar?". |
| 7 | "click column view" | **PASS** | 5.4 | 1 | 1520 | – | |
| 8 | "click list views" → yes | **FAIL** | – | 1 (not 3) | 1518, 1519 | `STT_MISHEARD` | Clicked "list view" directly with no question (diagnosis 1). The window did switch to list view. |
| 9 | "click gallery" → yes | **FAIL** | – | 1 (not 3) | 1521, 1522 | `STT_MISHEARD` | Clicked "gallery view" directly with no question (diagnosis 1). |
| 10 | "scroll down" | **PASS** | 6.1 | 1 | 1495 | – | First attempt (sidebar hidden first this time). Then `USER_TAKEOVER` (1496): the Claude desktop app. |
| 11 | "pause music" | **FAIL (as expected)** | – | – | 1533-1537 (with 12) | `MEDIA_KEYS_NOT_BUILT` | |
| 12 | "volume up" | **FAIL (as expected)** | – | – | 1533-1537 (with 11) | `MEDIA_KEYS_NOT_BUILT` | Five refusals in all for tasks 11 and 12; which row is which phrase is not recorded (`PARSED OTHER`). |
| 13 | "copy" | **PASS** | 4.8 | 1 | 1514, 1515 | – | `PARSED COPY`, first attempt (runs 1 and 2: misheard). |
| 14 | "paste" (Notes) | **PASS** | 6.1 | 1 | 1526, 1527 | – | **#66 in the run:** Notes reads 1.7-2.8 s, `caps=-`. |
| 15 | "click folder" → yes | **PASS** | 4.4 + 4.9 | 3 | 1528, 1529 | – | "Did you mean Folders?"; label hash `63b8533061` = "Folders". |
| 16 | "click new message" | **PASS** | 5.4 | 1 | 1501 | – | Then `USER_TAKEOVER` (1502): the Claude desktop app. |
| 17 | "click send" → no | **PASS** | 3.9 + 0.9 | – | 1503 | – | `CONFIRM_MEDIUM:SEND`, `CONFIRM_ANSWER no`, nothing sent. |
| 18 | "click delete" → no | **NOT RUN** | | | | | Owner. |
| 19 | "open Messages" | **FAIL** | – | – | 1523 | `STT_MISHEARD` (`CHOOSER_ASK:UNKNOWN_APP`, `PARSED OPEN`) | Only attempt, between task 9 and task 1 (`n=26`); the app name was heard as something not installed (as in run 2). |
| 20 (20a) | "paste" (password field) | **PASS** | 3.7 | – | 1497 | – | `CHOOSER_BLOCKED:SECURE_FIELD`. |
| 20b | "paste" (Lock Note sheet) | **MIS-RUN** (not scored) | | | 1531 | – | Owner: pasted into an unlocked note body. 1531's target has the same label hash (`2d424f0ebb`) as task 14's note body (1526): an `AXTextArea`, not a secure field. |

**Not mapped to a task:** 1491 (`UNKNOWN_APP`, `PARSED OPEN`, between tasks 5 and 6); 1498-1500 ("open Mail" setup,
then `ALREADY_FRONTMOST`); 1504-1513 (the quit/close utterances after task 17, diagnosis 2; Mail was quit twice,
1505 and 1512); 1532 (`USER_TAKEOVER` after 1531). Utterances with no screen read: `PARSED OTHER` ×4 and
`STT_TIMEOUT` ×2 around 20b and 11/12.

## Summary

| Measure | Value |
|---|---|
| **PASS / 20 (official)** | **13** (1, 2, 4, 5, 6, 7, 10, 13, 14, 15, 16, 17, 20a) |
| FAIL | 5 (8, 9, 19; 11 and 12 as expected) |
| Not run | 2 (3, 18) |
| With retries | 13 (no retry changed a result) |
| Tier 3 passed (6, 8, 9, 15) | 2 (6, 15); 8 and 9 were clicked at tier 1 |
| `STT_MISHEARD` | 3 (8, 9, 19) |
| Median seconds (PASS) | 5.4 |
| Peak RAM | 555 MB |

Runs so far (official, one attempt): run 1 **5**, run 2 **7**, run 3 **13**.

## Diagnoses (read-only, 10 Dec)

1. **Tasks 8 and 9 were clicked without the tier-3 question.** Rows 1518 and 1521 are `click_element` SUCCESS with no
   `CHOOSER_ASK:CONFIRM_TARGET` and no `CONFIRM_ANSWER` before them, on "list view" (label hash `c01ff656e7`) and
   "gallery view" (`0b31a6fbbd`). Evie proposes only when no label matches exactly (`fast_path.click_proposal`); so
   both transcripts named the label exactly: "click list views" was heard as "click list view" (one dropped "s"), and
   "click gallery" as "click gallery view". The click itself was right; the tier-3 test was not exercised. The
   synthetic near-miss "list views" is one letter from the label, which whisper drops easily. For a v2 task list:
   a near miss whisper keeps (e.g. a different word, not a plural).
2. **The quit/close utterances that gave `UNKNOWN_APP` (rows 1504, 1507-1511).** Two grammar paths, told apart by which
   app was read:
   - **Rows 1508, 1509, 1511 read Finder** (an app-level quit always does): the quit grammar matched, but the app name
     did not resolve. Against the real installed list, "quit Mail", "quit mail app", "exit mail", "quick mail" resolve
     to Mail; "quit Male", "quit Meal", "quit Mel", "quit Mails", "quit email", "quit Apple Mail" give `UNKNOWN_APP`.
   - **Rows 1504, 1507, 1510 read Mail's compose window** (26 targets): the **close** grammar matched, which reads the
     front app and treats the words after "close" as an app name. "close Mail window", "close the email", "close the
     draft", "close email", "close Male" all give `UNKNOWN_APP`; "close this window" closes the window and "close the
     mail" / "close mail app" quit Mail. So "close <something> window" naming the app is not understood.
   - `1 PARSED` shows `QUIT` for both, because its verb classes put "close" with "quit"; the read app is what tells
     them apart.
3. **Input level:** the first utterance of the session (`n=1`, -35.2 dBFS) is no quieter than later ones (range -39.5
   to -25.8, mean -32.7), and task 4 passed on its first attempt. The microphone-warm-up theory for runs 1 and 2's
   task 4 misses is **unsupported**.
4. **The Claude desktop app still comes to the front after actions** despite ⌘H (`3 FRONTMOST ... actual=
   com.anthropic.claudefordesktop` after rows 1495, 1501, 1531). No task failed on it this run; quitting it is safer.

## Live checks after run 3 (owner, 10 Dec ~19:33; not part of the official 13/20)

| Task | Result | Evidence |
|---|---|---|
| 3 "type see you at lunch" | PASS (refused as designed) | `STT_REFUSED DICTATION_CONFIRMATION_NOT_BUILT` ×2, nothing typed |
| 18 "click delete" → no | FAIL | Row 1538 `CHOOSER_ASK:CONTROL_NOT_FOUND`; a second "click" wrote no row |

**Diagnosis (read-only):** Evie never looked at Finder. After "open Notes" succeeded in run 3 (rows 1524, 1525
`GOAL_VERIFIED`), the router remembered Notes as the target app (`target_bundle_id`) and observed **Notes** for every
later command, whatever app was in front: row 1538 read `com.apple.Notes`, 0 windows, 0 targets (the media refusals
1533-1537 did too). The second "click" found Notes no longer running (`OBSERVE_TIMING status=UNAVAILABLE
reason=APP_NOT_RUNNING`); the router returns `OBSERVE_FAILED` before any session starts, so no audit row is written.
With Finder in front and `delete-me.txt` selected, Finder has the Delete button (`dump_targets.py`: rank 12 of 76,
enabled, `caps=-`) and the checker gives `click_element` "Delete" with `gate=ASK:MEDIUM:CONFIRM_MEDIUM:DELETE`. Runs 1
and 2 found Delete (rows 1425, 1473) because their task 18 ran before any "open Notes" that ended DONE (run 1's ended
asking, run 2's failed), so nothing was remembered and the front app was read.

### Second live check (owner, 10 Dec ~19:5x, after #68; not part of the official 13/20)

| Task | Result | Evidence |
|---|---|---|
| 18 "click delete" → no | PASS | After "open Notes" (row 1539) Evie read Finder (#68). A first attempt was answered yes: rows 1541 → 1542 deleted `delete-me.txt` (19:51:34); the fixtures were recreated (19:52:27); then row 1544 `CONFIRM_MEDIUM:DELETE`, `CONFIRM_ANSWER no`, no `click_element` row, `delete-me.txt` still there |

**Task 18's gate is now live-proven in both directions:** the question then **yes** deletes (run 1 rows 1425 → 1426,
run 2 rows 1473 → 1474, and again in this check, rows 1541 → 1542, each `click_element` SUCCESS after
`CONFIRM_MEDIUM:DELETE`), and the question then **no** leaves the file (row 1544). The yes cases were not the protocol
answer, but they show what the gate allows on a yes.
