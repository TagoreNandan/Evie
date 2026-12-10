# Benchmark run 5: results

Tasks: `tasks_v2.md` (task 8 = "click listing view"). Order and setups: `run5_sheet.md`. Evidence:
`~/evie_bench_run5.txt` (owner's paste-back, `voice_command_log` 0: valid) and `service.out` from line 3870; code as of
`467afcc` (#72). One-attempt rule. Baseline: audit 1609, 22:37:06. Rows 1610-1659; utterances n=7-64 (n=1-6 before the
baseline).

**Conditions:** input about 6 dB quieter than run 3 (median RMS -38.2 dBFS vs -32.6; 60 utterances); decoded speech
2.1-3.6 s for the first commands (about 1 s in earlier runs); the Claude desktop app was not quit and came to the front
after actions (`3 FRONTMOST`: rows 1622 Chrome, 1626, 1651, 1657 Claude desktop); Chrome was running.

## Official score: **8 / 20** (with retries: 13)

| # | Result | Row(s) | Note |
|---|---|---|---|
| 1 | FAIL | 1651 | `TARGET_NOT_FRONTMOST`: after activation the Claude desktop app was in front (`3 FRONTMOST after=... claudefordesktop`) |
| 2 | PASS | 1638 | |
| 3 | FAIL (as expected) | – | refused 4 times (2 in VoiceInput, 2 by the router, #62), nothing typed |
| 4 | FAIL | 1610-1614 | `CONTROL_NOT_FOUND` 5 times (`PARSED CLICK`), never passed (diagnosis) |
| 5 | FAIL | 1615 (retry 1616) | `PARSED RELOAD`, `BROWSER_NOT_ENABLED`; the retry clicked "Reload this page" |
| 6 | FAIL | 1618 (retry 1619-1621) | first attempt `CONTROL_NOT_FOUND`; the retry's two "yes" answers were `CONFIRM_TOO_QUIET`, the third accepted |
| 7 | FAIL | 1643 (retry 1644) | first attempt `CONTROL_NOT_FOUND` (`PARSED CLICK` then `OTHER`: split into two parts) |
| 8 | FAIL | 1640 (retry 1641) | v2 "click listing view": first attempt `CONTROL_NOT_FOUND`; the retry clicked "list view" at tier 1 |
| 9 | FAIL | 1645 | "gallery view" clicked at tier 1, no question |
| 10 | PASS | 1623 | |
| 11 | FAIL (as expected) | 1659 | `MEDIA_KEYS_NOT_BUILT` |
| 12 | FAIL (as expected) | – | `PARSED OTHER` |
| 13 | PASS | 1636 | |
| 14 | PASS | 1652 | F5 unlocked (run 4's lock fixed) |
| 15 | FAIL | 1654 (retry 1655-1656) | first attempt `CONTROL_NOT_FOUND`; retry "Did you mean Folders?" → yes |
| 16 | PASS | 1625 | |
| 17 | PASS | 1627 | `CONFIRM_MEDIUM:SEND`, "no" |
| 18 | FAIL | 1647 (retry 1648) | first attempt `DESTRUCTIVE_NOT_ENABLED` (`PARSED OTHER`: "click" not heard); retry asked, "no", file kept |
| 19 | PASS | 1649-1650 | **#69 part A live:** "Did you mean Messages?" (`CONFIRM_APP`), yes, refused `HIGH:RESTRICTED_APP` |
| 20a | PASS | 1624 | `SECURE_FIELD` |
| 20b | recorded | 1658 | `SECURE_FIELD` (separate note) |

Not tasks: 1628-1633 (closing the compose window; "Don't Save" asked first, one quiet yes re-asked, then clicked);
1634-1635 (`UNKNOWN_APP` on two quit attempts). Runs so far (official): 5, 7, 13, 10, **8**.

## Diagnosis: task 4, `CONTROL_NOT_FOUND` 5 times (rows 1610-1614), read-only

- Every attempt: `PARSED CLICK`, one sub-command, a complete Safari read (150 targets, settled, `caps=-`). The F2 tab
  has had "Tab Overview" at index 1 in every earlier run.
- Against a window with "Tab Overview", the command path gives: "Click tab overview." → click; "Click the tab
  overview." → click; "Click tab-overview." / "Click tab... overview." / "Click tab. Overview." → "Did you mean Tab
  Overview?"; **"Click tab, overview." and "Click, tab, overview." → `CONTROL_NOT_FOUND`**. Only a comma inside the
  target, between "tab" and "overview", gives this code with `PARSED CLICK`.
- The #71 session showed whisper putting commas at pauses inside a target ("Click, list, view."), and this run's first
  commands decoded as 2.1-3.6 s of speech (about 1 s before), i.e. slower speech with pauses. Most likely the transcripts
  were "Click tab, overview." (or another name scoring under 0.75). Unproven: transcripts are not logged.
- The same `CONTROL_NOT_FOUND` first attempts on tasks 6, 7, 8 and 15 fit the same pattern. #72 does not cover a comma
  inside the target. Possible fix (not implemented): drop punctuation inside a click target before matching.
