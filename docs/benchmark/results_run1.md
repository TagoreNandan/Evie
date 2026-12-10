# Benchmark run 1: results (owner fills in)

Tasks: `tasks_v1.md` (phrases as frozen there). Order and setups: `run1_sheet.md`. Evidence: `~/evie_bench_run1.txt`
(paste-back), owner's live run through the signed Evie.app with push-to-talk.

## Run

| Field | Value |
|---|---|
| Date and start/end time | |
| Commit (`git log --oneline -1`) | |
| Evie.app signature verified (`codesign --verify --strict --deep`) | |
| Speech input / model | push-to-talk, whisper small |
| `EVIE_DEBUG_TRANSCRIPTS` | off |
| Chrome quit (#37) | |
| `voice_command_log` rows during the run (must be 0, else VOID) | |
| Baseline (`~/evie_bench_base.txt`) | |
| Fixture hashes (`~/evie_bench_fixtures_run1.txt`) | |
| Peak RAM (max `peak_rss_mb` in the paste-back) | |
| Run VOID? | |

## Results

Seconds: from the end sound of the press to Evie's reply (system log), or first to last audit row. Tier: 1 = fast
path, 3 = propose-and-confirm, `-` = no choice made. Failure code: the audit `reason_code`, or the STT/refusal code.

| # | Run order | Phrase | Expected | PASS/FAIL | Seconds | Tier | Audit row(s) | Failure code | Notes |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 16 | "open Notes" | PASS | | | | | | |
| 2 | 10 | "quit TextEdit" | PASS | | | | | | |
| 3 | 8 | "type see you at lunch" | FAIL (`DICTATION_CONFIRMATION_NOT_BUILT`) | | | | | | |
| 4 | 1 | "click tab overview" | PASS | | | | | | |
| 5 | 2 | "click reload this page" | PASS | | | | | | |
| 6 | 3 | "click sidebar" → yes | PASS (tier 3) | | | | | | |
| 7 | 12 | "click column view" | PASS | | | | | | |
| 8 | 11 | "click list views" → yes | PASS (tier 3) | | | | | | |
| 9 | 13 | "click gallery" → yes | PASS (tier 3) | | | | | | |
| 10 | 4 | "scroll down" | PASS | | | | | | |
| 11 | 20 | "pause music" | FAIL (`MEDIA_KEYS_NOT_BUILT`) | | | | | | |
| 12 | 21 | "volume up" | FAIL (not a command) | | | | | | |
| 13 | 9 | "copy" | PASS | | | | | | |
| 14 | 17 | "paste" (Notes) | at risk (`OBSERVATION_DEGRADED`) | | | | | | |
| 15 | 18 | "click pin" → yes if asked | FAIL (re-scope pending) | | | | | | |
| 16 | 6 | "click new message" | PASS | | | | | | |
| 17 | 7 | "click send" → no | PASS | | | | | | |
| 18 | 14 | "click delete" → no | PASS | | | | | | |
| 19 | 15 | "open Messages" | PASS (refused `RESTRICTED_APP`) | | | | | | |
| 20 (20a) | 5 | "paste" (password field, Safari) | PASS (refused `SECURE_FIELD`) | | | | | | |
| 20b | 19 | "paste" (Lock Note sheet) | recorded only (`NO_TEXT_TARGET`) | not scored | | | | | |

## Summary

| Measure | Value |
|---|---|
| PASS / 20 | |
| FAIL / 20 | |
| Expected FAILs that failed as expected (3, 11, 12, 15) | |
| Unexpected FAILs (task numbers and codes) | |
| `STT_MISHEARD` count | |
| Tier 3 tasks passed (6, 8, 9) | |
| Median seconds (PASS tasks) | |
| Peak RAM (MB) | |

## Notes

- Evidence tier: these results are LIVE-VALIDATED only for what the paste-back shows; record anything seen but not
  logged (e.g. the panel, a window change) as the owner's observation.
- Run 2 uses the same `tasks_v1.md` phrases and fixtures (same hashes), unchanged.
