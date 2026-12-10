# Benchmark run 4: results

Evidence: `~/evie_bench_run4.txt` (owner's paste-back, `voice_command_log` 0: valid) and `service.out` from line
3286; code as of `5bef446` (#70). One-attempt rule. Baseline: audit 1560, 20:18:42. Rows 1561-1603.

## Official score: **10 / 20**

| # | Result | Row(s) | Note |
|---|---|---|---|
| 1 | PASS | 1591-1592 | open Notes, `GOAL_VERIFIED` |
| 2 | PASS | 1583-1584 | |
| 3 | FAIL (as expected) | – | `STT_REFUSED DICTATION_CONFIRMATION_NOT_BUILT` (n=15), nothing typed |
| 4 | PASS | 1561 | first attempt |
| 5 | FAIL | 1563 (retry 1564) | `PARSED RELOAD`, `BROWSER_NOT_ENABLED` (third run in a row) |
| 6 | PASS | 1566-1567 | tier 3 |
| 7 | PASS | 1587 | |
| 8 | FAIL | 1585 | "list view" clicked at tier 1, no question (see diagnosis) |
| 9 | FAIL | 1588 | "gallery view" clicked at tier 1, no question |
| 10 | PASS | 1569 | first attempt |
| 11 | FAIL (as expected) | 1603 | `MEDIA_KEYS_NOT_BUILT` |
| 12 | FAIL (as expected) | – | `PARSED OTHER`, not a command |
| 13 | PASS | 1581 | |
| 14 | FAIL | 1593-1595 (retry 1596) | `TEXT_STATE_UNREADABLE` (see diagnosis) |
| 15 | FAIL | 1598 (retry 1599-1600) | first attempt `CONTROL_NOT_FOUND` (`PARSED CLICK`, target words misheard); retry "Did you mean Folders?" → yes passed |
| 16 | PASS | 1572 | |
| 17 | FAIL | 1574, then 1575 | first attempt `CONTROL_DISABLED` (Send disabled, most likely before the compose was filled); the retry asked and "no" sent nothing |
| 18 | PASS | 1590 | `CONFIRM_MEDIUM:DELETE`, "no", file kept (#68 live in the run) |
| 19 | NOT RUN | – | no "open Messages" utterance (n=23 was "open Notes") |
| 20a | PASS | 1571 | `SECURE_FIELD` |
| 20b | recorded | 1602 | `CHOOSER_BLOCKED:SECURE_FIELD` (not scored) |

Also: 1576-1580, closing the compose window (#69 B) and "Don't Save" asking first then yes (#70). Peak RAM 417 MB.
Runs so far (official): 5, 7, 13, **10**.

## Diagnoses (read-only, 10 Dec)

1. **Notes paste `TEXT_STATE_UNREADABLE` (1593-1595): not #68 or #70.** Since run 3's code (`9e5566c`) the only
   executor change is #68's 3-line click check; `macos_actions.text_state` and the paste path are unchanged; #70 touches
   quote matching, the discard lexicon and the yes level only. The refusal is raised when the field's character count,
   value or selection cannot be read. Notes reports **all three notes named "EvieBench" as password-protected**
   (AppleScript, read-only; three copies is itself a setup problem). A locked note's body does not expose its text, and
   Notes re-locks on relaunch (row 1591 relaunched it). The fourth try succeeded after the window changed (92 → 93
   targets), consistent with the note being unlocked by hand. Setup fix: keep F5 unlocked and use a separate note for
   20b's Lock Note sheet; delete the duplicate EvieBench notes.
2. **Tasks 8 and 9 still skip tier 3.** The live Finder window, checked now: "click list views" and "click gallery" →
   `CONFIRM_TARGET` ("Did you mean list view / gallery view?", tier 3); "click list view" and "click gallery view" →
   tier-1 click. Rows 1585 and 1588 were fast-path tier-1 clicks (`decision_source=fast_path`), which happen only on an
   exact label, so the transcripts contained "list view" and "gallery view". The prompt contains none of these words.
   What was said vs what whisper wrote is unknown without transcripts; the code path is correct. For v2: a near miss
   whisper will not normalise to the label, or one owner-approved `EVIE_DEBUG_TRANSCRIPTS=1` session to see the text.
3. **Task 15's first attempt (1598):** `PARSED CLICK`, `CONTROL_NOT_FOUND` against a complete Notes read (93 targets,
   `caps=-`): the target words were heard as something under 0.75 from every label; the preceding press (n=28) was
   `STT_NO_SPEECH` at -55.4 dBFS.
4. **Task 19 did not run.**
