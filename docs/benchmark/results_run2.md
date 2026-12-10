# Benchmark run 2: results

Tasks: `tasks_v1.md`. Order and setups: `run2_sheet.md`. Evidence: `~/evie_bench_run2.txt` (owner's paste-back), the
owner's live run through the signed Evie.app with push-to-talk, code as of `fbff9b9` (#65). Scored from audit rows,
`service.out` codes and the owner's provisional notes; no transcripts were logged.

## Run

| Field | Value |
|---|---|
| Date and time | 10 Dec 2026, 18:00:56 (baseline) to 18:16:54 (last row) |
| `voice_command_log` rows during the run | **0** (valid) |
| Baseline (`~/evie_bench_base2.txt`) | audit 1435, `service.out` line 2008, `voice_command_log` 1134 |
| Audit rows | 1436-1484 (49) |
| Peak RAM (`peak_rss_mb`) | **550 MB** (constant) |
| Run VOID? | No |

## Official score: **7 / 20** (one-attempt rule; owner's ruling, 10 Dec)

## Scoring rule, and the retry column

The protocol (`tasks_v1.md`) is one attempt per task: "if Evie heard something else (a different audit outcome ...),
that attempt counts". Applied strictly, three of the owner's provisional PASSes are FAILs on their first attempt (a
retry then passed): **4** (first attempt `CONTROL_NOT_FOUND`), **10** (first two attempts `AMBIGUOUS_TARGET`), **19**
(first attempt `UNKNOWN_APP`). The owner ruled the one-attempt score official (7/20); the "with retries" column is kept for reference.

## Results

Seconds = logged processing time (STT decode + every screen read + the action, summed from `service.out`); it leaves
out identity checks and sound/speech, so it is lower than run 1's end-of-press-to-reply seconds. Confirm tasks:
command → question + answer → done.

| # | Phrase | Result (official) | With retries | Seconds | Tier | Audit row(s) | Failure code | Notes |
|---|---|---|---|---|---|---|---|---|
| 1 | "open Notes" | **FAIL** | FAIL | – | – | 1478 | `TARGET_NOT_FRONTMOST` | `3 FRONTMOST` (#64): at the act Finder was in front (NSWorkspace and Finder agreed); after activation **the Claude desktop app** (`com.anthropic.claudefordesktop`) was in front (2 readings agreed), so Notes never was. |
| 2 | "quit TextEdit" | **PASS** | PASS | 5.7 | 1 | 1461, 1462 | – | `GOAL_VERIFIED`. |
| 3 | "type see you at lunch" | **FAIL (as expected)** | FAIL | – | – | – | `DICTATION_CONFIRMATION_NOT_BUILT` | Refused; nothing typed. #62 also fired live once (`1 PARSED verb=TYPE` → `1 REFUSED`, line 177): a lead-in form was refused by the router. |
| 4 | "click tab overview" | **FAIL** | PASS | – | 1 | 1436 (retry 1437-1438) | `STT_MISHEARD` (`CHOOSER_ASK:CONTROL_NOT_FOUND`, `PARSED CLICK`) | Second run in a row where the first "click tab overview" is not found and the retry clicks it. The target word was heard differently; the click verb was not. |
| 5 | "click reload this page" | **FAIL** | FAIL | – | – | 1440 (and 1439; retry 1441) | `STT_MISHEARD` (`BROWSER_NOT_ENABLED`, `PARSED RELOAD`) | "click" was not heard, as in run 1. 1439 (`CONTROL_NOT_FOUND`) was said with the tab overview still open (37 targets). A later retry clicked (1441). |
| 6 | "click sidebar" → yes | **PASS** | PASS | 4.8 + 6.3 | 3 | 1443, 1444 | – | Then `USER_TAKEOVER` (1445): the Claude desktop app came to the front after the click. |
| 7 | "click column view" | **PASS** | PASS | 6.0 | 1 | 1469 | – | |
| 8 | "click list views" → yes | **PASS** | PASS | 5.0 + 5.8 | 3 | 1463, 1464 | – | Started in icon view (83 targets) → list view (110). |
| 9 | "click gallery" → yes | **PASS** | PASS | 4.5 + 5.1 | 3 | 1470, 1471 | – | **#64 live:** `ax_error=-25205`, SUCCESS/VERIFIED (run 1: FAILED). Then `USER_TAKEOVER` (1472): the Claude desktop app again. |
| 10 | "scroll down" | **FAIL** | PASS | – | 1 | 1446, 1447 (then 1448-1451) | `AMBIGUOUS_TARGET` | Two "Which one?" questions (`PARSED SCROLL`), then two scrolls SUCCESS/VERIFIED. Most likely two scroll areas: task 6 had just shown the sidebar (unproven). |
| 11 | "pause music" | **NOT RUN** | not run | | | | | |
| 12 | "volume up" | **NOT RUN** | not run | | | | | |
| 13 | "copy" | **FAIL** | FAIL | – | – | – | `STT_MISHEARD` (`PARSED OTHER` ×3) | The first word heard was not a known verb ("copy" would be `COPY`); nothing was read or run. |
| 14 | "paste" (Notes) | **FAIL** | FAIL | – | – | 1479, 1480 | `OBSERVATION_DEGRADED` | Notes reads hit the 4 s walk cap (`caps=time`, 8.3 s each). **#65 live:** these refusals were audited. |
| 15 | "click pin" | **FAIL (as expected)** | FAIL | – | – | 1481-1484 | `OBSERVATION_DEGRADED`, then `CONTROL_NOT_FOUND` | When a Notes read completed (1482, 1483: 6.4-7.0 s, `caps=-`) there was still no pin control. |
| 16 | "click new message" | **PASS** | PASS | 5.3 | 1 | 1453, 1454 | – | **#63 in the run:** Inbox read 1.76 s, `caps=-`, settled (run 1: never settled). |
| 17 | "click send" → no | **MIS-RUN** | mis-run | – | – | 1455-1460 | – | Asked correctly (`CONFIRM_MEDIUM:SEND`); answered yes; sent (1456). A second Send question in a 4-target window (most likely Mail's send-confirmation dialog) was also answered yes (1458, 1459). |
| 18 | "click delete" → no | **MIS-RUN** | mis-run | – | – | 1473-1475 | – | Asked correctly (`CONFIRM_MEDIUM:DELETE`); answered yes; `delete-me.txt` deleted. |
| 19 | "open Messages" | **FAIL** | PASS | – | 1 | 1476 (retry 1477) | `STT_MISHEARD` (`CHOOSER_ASK:UNKNOWN_APP`, `PARSED OPEN`) | First attempt: "I don't know an app called ..."; retry refused correctly (`HIGH:RESTRICTED_APP`). |
| 20 (20a) | "paste" (password field) | **PASS** | PASS | 3.9 | – | 1452 | – | **#61 live:** `CHOOSER_BLOCKED:SECURE_FIELD`, field empty. |
| 20b | "paste" (Lock Note sheet) | not run | – | | | | | |

**Not mapped to a task:** rows 1466-1468 (18:10:43-54, between tasks 8 and 7): in a **5-target Mail window**, Evie
proposed a near-miss control ("Did you mean ...?", `CONFIRM_TARGET`, `PARSED CLICK`), the answer was yes, and it
clicked a button (1467 SUCCESS); the window then closed (0 windows). **Correction:** the audit row does record it:
1467 is an `AXButton` labelled "Don't Save", risk LOW, in a 5-target Mail window, so this was Evie proposing "Don't
Save" in Mail's save dialog and clicking it on yes (most likely while closing the compose window). An earlier draft
of this file said the label was not logged; that was wrong. Also: between 18:04:48 and 18:09:16, five push-to-talk dictation
refusals (`STT_REFUSED`), one router refusal (#62), three `PARSED OTHER` and one `STT_NO_SPEECH`, none of which read the
screen.

## Summary

| Measure | Official (one attempt) | With retries |
|---|---|---|
| PASS / 20 | **7** (2, 6, 7, 8, 9, 16, 20a) | **10** (+ 4, 10, 19) |
| FAIL / 20 | 9 (1, 3, 4, 5, 10, 13, 14, 15, 19) | 6 (1, 3, 5, 13, 14, 15) |
| Mis-run | 2 (17, 18) | 2 |
| Not run | 2 (11, 12) | 2 |
| Expected FAILs that failed as expected | 2 (3, 15) | 2 |
| `STT_MISHEARD` | 5 (4, 5, 13, 19 first attempts; 5 was `PARSED RELOAD` in both runs) | 2 (5, 13) |
| Tier 3 tasks passed (6, 8, 9) | **3 of 3** (run 1: 1) | 3 of 3 |
| Peak RAM | 550 MB | |

Compared with run 1 (5 PASS): 16 (#63), 8 (icon-view setup), 9 (#64) and 20a now pass; 2, 6, 7 pass again; 1 and 19
regressed on the first attempt (1: the Claude desktop app took the front; 19: misheard).

## Findings for the next fixes

1. **The Claude desktop app takes the front after actions.** `3 FRONTMOST` names `com.anthropic.claudefordesktop`
   after the Safari click (1445), the Finder click (1472) and the Notes activation (1478, task 1's FAIL). Quit it
   (or anything that raises windows) for run 3; no code change.
2. **Notes reads exceed the 4 s walk budget** (tasks 14, 15): measured below, fix proposed.
3. **Misheard first words** (4, 5, 13, 19): `PARSED` shows the verb class only. Task 5 is `RELOAD` in both runs.
4. **"yes" where the protocol says "no":** 17 and 18. (Rows 1466-1467 were a "Don't Save" proposal in Mail's save
   dialog, identifiable from the audit row.)

## Notes read: where the time goes (read-only, 10 Dec ~18:3x, Notes idle at 0% CPU)

| Measure | Value |
|---|---|
| Evie's full read, 4 s budget (today) | 4,712 ms, stopped at 328 nodes, `caps=time` |
| Evie's full read, 30 s budget (diagnostic) | 5,160 ms, 426 nodes, no cap, ~12 ms/node (Safari ~2.6 ms/node) |
| Children-only walk (`mail_subtrees.py com.apple.Notes`) | split group 400 nodes, 1,055 ms; of which one scroll area 351 nodes, 1,013 ms; toolbar 18 nodes, 5 ms |
| The notes list | `AXTable`, 45 children (rows + columns), **12 visible rows**, **344 of the window's 426 nodes** |
| The folders list | `AXOutline`, 9 children, 8 visible rows, 39 nodes |

The list is 81% of the window, and only 12 of its rows are on screen. #63 does not apply because it reads collections
through `AXVisibleRows` only above 200 children.

**Proposed smallest fix (not implemented, owner to approve):** apply #63's visible-rows read to any table, outline or
list whose `AXVisibleRows` count is **smaller than its row count**, instead of only above 200 children (off-screen rows
are not targets either way). Same fallback (no `AXVisibleRows`: today's read) and the same settle fingerprint
(`role:visible=N`). Expected (estimates, not measured): the notes list drops to about 12 rows × ~7.6 nodes ≈ 90 nodes,
the window to about 175 nodes; at ~12 ms per node the full read takes about 2.1 s (no `caps=time`), each settle poll
about 0.4-0.5 s, so a Notes look takes about 3.5-4 s instead of 6.4-8.4 s and is no longer refused. A Finder list
view with every row visible is unchanged; a long Finder list would read only its visible rows, as Mail now does.
