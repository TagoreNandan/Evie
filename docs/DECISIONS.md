# Decisions

Owner rulings on design questions raised during the week 1 audit. Each entry says what was decided, why, and
which code and tests it changed. Tests are changed only by a ruling here, never to make a failure go away.

## 2026-12-05: Week 1 task 3 rulings

### 1. A press is VERIFIED only by a fingerprint change within the target window

- **Ruling:** A click or plain button press is VERIFIED only when the control's own state changes, or when the
  fingerprint of the target's own window changes. A change in any other window of the same app does not count.
  With no such change the result is INCONCLUSIVE / `NO_OBSERVABLE_CHANGE` (NOT_VERIFIABLE).
- **Why:** The baseline reported VERIFIED for every Quartz click (`QUARTZ_CLICK_EXECUTED`) whether or not anything
  happened. The earlier 74faa74 contract ("never verified") was stricter than needed: an observed AX change in the
  target window is real evidence.
- **Detail:** Windows are matched by stable identity (pid, document/title hash, role, subrole), not by index. A
  target window that was observed before and is gone after (a dialog closed by its own button) counts as a change.
- **Code:** `verification.window_fingerprint`, `verification.target_window_changed`, `executor._run`.
- **Tests:** `test_computer_control_verification.py::test_press_is_verified_only_by_a_change_in_the_target_window`.

### 2. Resolver-integration tests deleted: superseded by the v0.2 chooser

- **Ruling:** Delete the tests for a fast path that routes clicks through the universal resolver (ordinals,
  relational targets, ambiguity questions for free phrasing). That design was never built; the baseline only
  disabled the fast-path click. The v0.2 TRD replaces it with tier 2 menu shortcuts, tier 2b fuzzy match and the
  tier 3 index chooser (Apple on-device model).
- **Code:** resolver call-counter instrumentation removed (`resolver.py`).
- **Tests deleted:** `tests/test_fastpath_resolver_integration.py` (10 resolver tests),
  `test_fastpath_selector_fallback_integration.py::test_5_ambiguous_candidates_asks`,
  `test_fastpath_multistep_integration.py::test_6_step_2_clarification_pauses`.
- **Test kept:** that file's hard-rule-1 guard (no app-specific branches or hard-coded bundle IDs in
  `fast_path.py`) is not about the resolver design, so it moved unchanged to
  `test_computer_control_fast_path.py::test_no_app_specific_branches_or_hardcoded_application_ids`.

### 3. Fast-path semantic matches resolve offline

- **Ruling:** When the fast path can resolve a click exactly (including spoken aliases such as minus → subtract,
  plus → add), it decides offline instead of deferring to a model. Cheapest tier first (TRD 14.4), offline by
  default (S6).
- **Tests updated:** in `test_universal_fastpath_boundary_and_llm.py`, the three `*_no_match` tests now assert an
  offline DECISION: `click_minus_resolves_offline_to_subtract`, `click_plus_resolves_offline_to_add`,
  `click_picture_resolves_offline_to_the_exact_label` ("picture", not "take photo").

### 4. Router capture policy restored to 74faa74

- **Ruling:** Chat messages reach computer control only when they are unambiguously commands. Phrases starting
  with "open", "write" or "enter" stay with the assistant's own tools (`_NOT_CAPTURED`), so "write a summary of my
  findings" and "open findings" are not GUI commands.
- **Code:** `computer_control_router.is_computer_control_command`, `is_strong_computer_control_command`,
  `_NOT_CAPTURED`, `_STRONG` restored verbatim from 74faa74.
- **Tests updated:** `test_shortcuts.py::test_router_classifies_open_a_new_tab_as_shortcut` now asserts "open a new
  tab" is *not* captured by chat routing. The runtime still executes the shortcut, which the test also checks.

### 5. Control not found asks a question

- **Ruling:** When a command stops on `CONTROL_NOT_FOUND`, the service asks the user ("I couldn't find that
  control. Which button should I click?") with `CLARIFICATION_NEEDED`, rather than returning an error. Evie still
  never guesses (PRD F11), and the session stays open.
- **Tests updated:** `test_voice_session_persistence.py::test_failed_command_does_not_end_the_session`.

### 6. Router fall-through test uses a verified identity

- **Ruling:** The test that checks unmatched phrases fall through to the AX path must use a verified signed
  identity. With an unverified probe the runtime correctly stops at `IDENTITY_NOT_VERIFIED` before observing.
- **Tests updated:** `test_shortcuts.py::test_router_falls_through_to_ax_on_unmatched_phrase` (probe fixture only;
  its expected `OBSERVE_FAILED` outcome is unchanged).

### 7. voice_command_log stores codes only; existing transcripts purged

- **Ruling:** `voice_command_log` keeps `resolved_tool`, `speaker_verified`, `executed`, `rejected_reason` and
  `created_at`. It no longer stores the transcript or tool parameters (TRD 14.2: transcripts are never written to
  disk; TRD 18: logs hold codes only).
- **Code:** `voice_pipeline.init_voice_command_log_table` migrates a legacy table in place: code columns are kept,
  `raw_transcript` and `resolved_parameters` are dropped, and the file is `VACUUM`ed so the text is not left in
  free pages. `log_voice_command` no longer accepts a transcript.
- **Applied:** the local `evie.db` was migrated on 2026-12-05: 888 rows kept as codes only, integrity check ok.
- **Not covered:** older copies of `evie.db` outside the working tree, such as the pre-purge `.git` backup at
  `~/Desktop/Evie-git-backup-2026-12-05`, still contain transcripts until deleted.
- **Tests:** `tests/test_voice_command_log_codes_only.py` (new); `test_speaker_verification.py` and
  `test_open_app.py` updated to the codes-only schema.

## Known gaps (not yet ruled on)

### G1. Shortcut layer bypasses the gate, the worker and verification (week 2) — CLOSED by #40 (2026-12-06)

- **Found:** 2026-12-05, week 1 task 4.
- **What:** `ComputerControlRuntime._run_single_command` calls `services/shortcuts.try_handle_shortcut` *before*
  the runtime identity check, classification, the gate and observation. A match posts Quartz `CGEvent`s
  (`kCGHIDEventTap`) directly from the service process, not from the signed worker, and returns
  `DONE_VERIFIED` with `"verification": "VERIFIED"` without observing anything.
- **Bypassed:** the code-owned gate (S1) and allowed-app scope (S2); secure-field and restricted-app checks
  (S3, Terminal and System Settings are not refused); re-observation (hard rule 3); verification (no evidence
  behind VERIFIED); the one-signed-helper boundary (TRD 13). In the voice path the service's own identity check
  still runs first; other callers of `runtime.run` get no identity check at all.
- **Plan:** week 2 helper consolidation. Shortcuts become ordinary actions: classified, gated (with the target
  app's restrictions), executed by the signed helper, and VERIFIED only on observed evidence; otherwise
  NOT_VERIFIABLE. Media keys move to system-defined events (TRD 14.6) at the same time.
- **Progress (2026-12-05, ruling 10):** the 33 single-key entries (enter/return/next line, tab, space, escape,
  delete/backspace) left the shortcut table and now go through the audited key grammar. Still bypassing: new,
  next, previous and close tab; copy, cut, paste, select all, undo; fullscreen; screenshot; scroll up/down
  (including continuous); play/pause, fast forward, rewind.

## 2026-12-05: Week 1 task 4 rulings

### 8. Worker action timeout: 30 s for a cold activate_app only, 15 s everywhere else

- **Ruling:** activating an app that is not running (a cold launch) may take up to 30 s. Every other action, and
  activating an app that is already running, keeps the 15 s worker timeout. Observe stays at 15 s.
- **Why:** the executor's cold-launch verification alone allows 10 s, and settle plus re-observation can add about
  8 s, so a successful cold "open <app>" could time out at 15 s and desynchronise the next reply. 74faa74's 45 s
  for every action was broader than needed.
- **Code:** `SessionLimits.cold_activate_timeout_s = 30.0`. The session sets the request's existing `timeout_s` to
  30 s when the op is `activate_app` and the bundle is not in the observation's running apps (10 s otherwise).
  `ComputerControlWorker.act` waits `max(act_timeout_s, request.timeout_s)`, so 30 s for a cold launch and the
  15 s default for everything else. The main server's IPC client already waits 60 s, which covers observe (15 s)
  plus a cold launch (30 s).
- **Tests:** `test_universal_agent_pipeline.py::test_4_timeout_headroom` (unchanged: 15 s worker and service
  defaults) and the new `test_4b_cold_activation_gets_30s_everything_else_15s` (session builds 30 s cold / 10 s
  warm; worker waits 30 s / 15 s). The test fails against either the old session or the old worker.

## 2026-12-05: Live-run fixes (rows 907-939, TextEdit and Photo Booth AX dumps)

### 9. No conversational rewrites into other verbs

- **Ruling:** `normalize_conversational_intent` no longer rewrites "press/select/tap X" into "click X", "take/snap
  a picture" into "click camera", or "close X" into "quit X". Quit aliases (exit, kill, quick) still map to quit.
- **Why:** the rewrites caused rows 913, 918-920 and 924-926: "press space" became a search for a control named
  "space", "take a picture" a click on a guessed "camera" label (a phrase-specific branch, hard rule 1), and
  "close the window" a quit of an app called "window" (UNKNOWN_APP, rows 916 and 937). The fast path's own grammar
  already handles click, select-all and close.
- **Tests:** `test_live_run_fixes.py` section 9.

### 10. Keys go through an audited press_key grammar, never the shortcut bypass

- **Ruling:** "press/hit <key>", a bare key name, or a new-line phrase ("new line", "go to the next line") is a key.
  The two live-validated keys (RIGHT_ARROW, LEFT_ARROW) become `press_key` on the focused text field; every other
  key (space, return/enter, tab, escape, delete/backspace, up/down) is refused with `KEY_NOT_VALIDATED` until it is
  live-validated and added to `PressKeyName` and the pinned keycode map. The matching 33 shortcut-table entries were
  removed, so these keys no longer post unaudited events.
- **Kept:** "click enter" stays a click (a button may be labelled Enter); bare "delete" stays the refused
  destructive verb.
- **Effect:** "press enter", "press space" and "new line" now fail honestly (audited, nothing posted) where they
  previously either missed (rows 913, 918-920) or bypassed the gate.
- **Superseded in part by #16:** SPACE, RETURN, TAB and ESCAPE are now enabled; DELETE, BACKSPACE and UP/DOWN
  arrows are still refused with `KEY_NOT_VALIDATED`.
- **Tests:** `test_live_run_fixes.py` section 10.

### 11. "Close the window/document" closes the window; unknown apps get suggestions

- **Ruling:** "close (the/this/that/current) window|document|doc" becomes `close_window`. "close (the) tab" is
  refused with `TAB_CLOSE_NOT_ENABLED` (closing the whole window instead would be wrong; tab shortcuts are still
  G1). An `UNKNOWN_APP` question offers up to two close running/installed app names ("Did you mean TextEdit?").
- **Tests:** `test_live_run_fixes.py` section 11.

### 12. A focused sheet is the actionable window

- **Evidence:** the TextEdit dump showed the save prompt as its own root window (`AXSheet`, focused, not main) with
  enabled `AXButton`s; the main-window rule made them unclickable (rows 918-920).
- **Ruling:** while a focused `AXSheet` is observed, its controls are the ONLY click candidates (it is modal over
  the main window). The gate accepts a focused sheet in place of the main window, and the executor's live check
  accepts the target window only if it is the live main window, or was observed as an `AXSheet` and is the live
  focused window (`AXFocusedWindow`); a backend without that reader fails closed. The destructive-label rule is
  unchanged, so a destructive sheet button (for example "Delete") stays HIGH and blocked until confirmation (F7)
  exists.
- **Deferred:** making `quit_app` HIGH when the app has unsaved changes. Neither dump exposes an edited-state
  signal, so there is nothing reliable to gate on yet; quit stays LOW and an unsaved document still ends in the
  sheet with an honest INCONCLUSIVE (row 917).
- **Tests:** `test_live_run_fixes.py` section 12 (fast path, gate, live executor, fail-closed).

### 13. AXHelp is the last label fallback

- **Ruling:** a control's label is AXTitle, else AXDescription, else AXHelp (TRD 14.3), in both observation and
  live revalidation. Help never overrides a title or description.
- **Evidence:** the Photo Booth dump shows the likely shutter already has a 10-character label, so this was not the
  cause of rows 924-926 (ruling 9 was); it closes the TRD gap for icon-only controls.
- **Tests:** `test_live_run_fixes.py` section 13.

### 14. Audit rows name the refused app and count candidates

- **Ruling:** a not-dispatched `activate_app` or `quit_app` row records the app named in the request (rows 929 and
  931 recorded Finder, the observed app). Every orchestrator audit row now carries `candidate_count` (null on every
  live row before) from the observation the decision was made on.
- **Tests:** `test_live_run_fixes.py` section 14.

### 15. The router's 40-candidate pre-filter is removed

- **Ruling:** the router no longer trims its pre-observation to the first 40 candidates. The chooser always used a
  fresh observation (cap 150), so the filter only distorted the logged count and mutated a frozen model.
- **Tests:** `test_live_run_fixes.py` section 15.

### 16. SPACE, RETURN, TAB and ESCAPE join press_key; DELETE and BACKSPACE stay refused

- **Ruling:** `PressKeyName` is widened from the two Step 15C arrows to RIGHT_ARROW, LEFT_ARROW, SPACE, RETURN, TAB,
  ESCAPE. Each key goes only to the focused text area (`press_key` stays limited to `AXTextArea`, the gate still
  requires the target to be focused, in the main window or a focused sheet, inside the allowed apps), runs through
  the gate and the signed worker, and is audited with its key. DELETE and BACKSPACE stay refused
  (`KEY_NOT_VALIDATED` in the grammar, rejected by `PressKeyArgs`); so do UP/DOWN arrows.
- **Verification, per key:** arrows as before (caret moves exactly one place, text unchanged). SPACE, RETURN and TAB
  are VERIFIED only when the text equals the old text with exactly that character (" ", "\n", "\t") inserted at
  the caret and the caret just after it; a wrong, missing or extra character is never SUCCESS. ESCAPE has no
  observable text effect, so it is posted once and reported NOT_VERIFIABLE (`NO_OBSERVABLE_KEY_EFFECT`), never
  VERIFIED. Every key requires an empty selection (`SELECTION_NOT_EMPTY`), so a key never silently replaces text.
- **Mechanism:** the pinned keyboard surface is unchanged in shape (one key-down and one key-up via
  `CGEventPostToPid` to one pid, no flags, no text); only its closed literal grew. Renamed to say what it is:
  `post_arrow_key` -> `post_key`, `ARROW_KEYCODES` -> `KEY_KEYCODES` (adds kVK_Space 49, kVK_Return 36, kVK_Tab 48,
  kVK_Escape 53), mechanism `cg.post_to_pid_arrow` -> `cg.post_to_pid_key`.
- **Tests changed by this ruling (renames and the widened set only):** `test_computer_control_scope.py` keyboard pins
  (function name, six-entry literal, PressKeyName set); `test_computer_control_press_key.py` (accepted/rejected
  key lists, the unsupported-key example now DELETE, fake `post_key` inserts the typed character, mechanism name,
  backend keycode table); `test_live_run_fixes.py` section 10 (refused list is now delete/backspace/up/down).
- **New tests:** `test_live_run_fixes.py` section 16 (grammar, focused-only, gate, exact-character verification,
  wrong/missing character, ESCAPE not verifiable, no selection replacement, DELETE/BACKSPACE refused, audit key);
  19 of its 20 tests fail on the previous code.
- **Status:** TESTED. Not LIVE-VALIDATED until each key is run on the Mac through the signed app.

## 2026-12-05: Week 1 task 7 (FoundationModels spike)

### 17. No Xcode: the Swift helper uses hand-written Generable conformances, not @Generable

- **Ruling:** Xcode is not installed and is not required. The tier 3 chooser in the signed Swift helper (week 2)
  writes its `Generable` conformances by hand (static `generationSchema`, `init(_: GeneratedContent)`,
  `generatedContent`) instead of using the `@Generable` / `@Guide` macros.
- **Why:** the `@Generable` and `@Guide` macros need the FoundationModelsMacros compiler plugin, which ships only
  with Xcode; the Command Line Tools have only the Observation, Swift and Testing macro plugins. Compiling
  `@Generable` fails with "plugin for module 'FoundationModelsMacros' not found". The hand-written conformance is
  what the macro would generate, so guided generation is unchanged: the spike passes a per-call schema whose index
  is guided to `0...count-1` or null.
- **Also found:** the macOS 26.2 SDK has no token-count API (no `tokenCount` or `contextSize`), contrary to the
  TRD's assumption; token use is estimated (characters / 4) and `exceededContextWindowSize` is the only hard signal.
  On this Mac the model reported `unavailable(appleIntelligenceNotEnabled)`: no accuracy, latency or token
  figures exist yet.
- **Where:** `spikes/foundationmodels-chooser/` (`Chooser.swift`, `build.sh`, `export_candidates.py`,
  `cases/`, `run_spike.sh`). Standalone; not part of Evie.app. Exported candidates (`out/`) and the built binary are
  not committed.

### 18. Tier 3 (Apple on-device chooser) kept only with confirm-before-act; gate bar ≥10/12 including all NONE cases

- **Owner decision (2026-12-05):** FoundationModels spike 6/12, ~2.3 s warm; never returns NONE. Tier 3 kept only
  with confirm-before-act; gate bar is ≥10/12 including all NONE cases.
- **Spike v2, same day (spike changes only):** candidates limited to controls with AXPress and a label or help
  (exports predating the `actions` field used the AXPress roles from the AX dumps), instructions rewritten so null is
  the expected answer, help text included; 8 cases added (4 NONE). Case 9's expectation was corrected (the format
  popup is labelled "content types popup").
  - index-only: 10/20 overall, **NONE 0/7**, picks 10/13; original twelve 6/12. Latency median 1,395 ms, p90
    1,695 ms, first (cold) call 11,755 ms. Estimated ~377 tokens (6 candidates) to ~561 (22 candidates).
  - with a `clear_match` field decided before the index: identical accuracy (NONE 0/7); the model answered
    `clear_match: true` even for "open the pod bay doors". Median 1,513 ms, p90 1,615 ms.
  - what-if, computed offline: a deterministic word-overlap veto on the model's pick gives 15/20, NONE 6/7, original
    twelve 8/12, and loses "don't save" -> Delete.
- **Status:** the gate bar is NOT met (6/12 and 0 NONE; best what-if 8/12). Tier 3 is **propose-and-confirm only**:
  it may only propose a control, the user confirms it, and only then does Evie act; it never acts on its own pick.
- **Consequence (owner ruling):** F7 confirmation (spoken "yes"/"cancel", Enter/Esc as backup) is **required for
  December**, no longer only a nice-to-have, because tier 3 cannot be used without it.

## 2026-12-05: Week 1 task 8 (Swift helper feasibility spikes)

### 19. Helper permissions: hot key needs none, the event tap needs Input Monitoring, grants survive same-cert rebuilds

- **Setup:** `spikes/helper/`, built with `swiftc` only (no Xcode) into a signed accessory app
  (`EvieHelperSpike.app`, `com.evie-assistant.helper-spike`, same Apple Development certificate as Evie.app),
  launched with `open` so macOS attributes permissions to the bundle, not to Terminal. Results are from the owner's
  runs on the Mac (macOS 26.2); the spike's tap mode records event counts only, never keys or positions.
- **(b) Push-to-talk:** Carbon `RegisterEventHotKey` (Control+Option+E) fires press and release callbacks in the
  signed accessory helper with **no permissions** (Accessibility and Input Monitoring both off, no prompt), including
  with **Finder frontmost**. Ruling: push-to-talk uses `RegisterEventHotKey` in the helper; no permission is
  requested for it.
- **(a) Instant stop:** a listen-only `CGEventTap` **sees nothing without Input Monitoring** and **catches keyboard
  and pointer events with it**. Ruling: the helper requires Input Monitoring for the instant stop (TRD 14.7), and
  Evie must check `CGPreflightListenEventAccess()` at start and refuse to act (fail closed) when it is false. The
  Accessibility-only case was not reported, so "Accessibility alone suffices" stays unproven and is not relied on.
- **(c) Rebuild:** the Input Monitoring grant **survived a same-certificate rebuild**: the CDHash changed (to
  `6b4031c4…`) while the designated requirement (identifier + Apple anchor + certificate CN) was unchanged. Ruling:
  the helper is always signed with the same identity; ad-hoc signing stays refused by the build scripts.
- **Open issue:** **one unexplained grant drop** was observed during the runs (a grant that had been on stopped
  applying, cause not identified). Until it is explained, the helper re-checks its permissions before every session,
  never assumes a grant from an earlier check, and reports a missing grant to the user instead of acting.
- **Status:** LIVE-VALIDATED on the owner's Mac for the spike only; not yet built into Evie's helper (week 2).

## 2026-12-06: Week 1 task 9 (whisper STT spike)

### 20. whisper.cpp base vs small on the owner's voice: neither is good enough as-is; endpointing failed

- **Setup:** `spikes/stt/`. `pywhispercpp==1.5.1`, `webrtcvad-wheels==2.0.14.post1`, `sounddevice==0.5.6`;
  multilingual `ggml-base.bin` / `ggml-small.bin` only (SHA-256 checked against Hugging Face), loaded by file path.
  Each model runs in a fresh child process that refuses every non-Unix socket and DNS lookup. M1, 8 GB, macOS 26.2,
  4 threads, language forced to `en`, greedy. Ten fixed commands recorded once by the owner on the built-in mic
  (`record.py`); measured by Claude with `measure.py` on those clips. Latency = transcription only, after one warm-up.
  Word accuracy is strict (1 - word edit distance); "compact exact" ignores spaces and punctuation.

  | Model / backend | Word acc. | Exact | Compact exact | Median / p90 / max latency | Peak RSS | Load |
  |---|---|---|---|---|---|---|
  | base, Metal | 61.5% (16/26) | 5/10 | 6/10 | 264 / 411 / 897 ms | 324 MB | 381 ms |
  | small, Metal | 69.2% (18/26) | 6/10 | 7/10 | 758 / 955 / 1,177 ms | 324 MB | 1,087 ms |
  | base, CPU | 61.5% (16/26) | 5/10 | 6/10 | 577 / 633 / 681 ms | 396 MB | 288 ms |
  | small, CPU | 76.9% (20/26) | 7/10 | 8/10 | 1,841 / 2,022 / 2,434 ms | 846 MB | 749 ms |

- **Errors that matter for commands:** "press enter" -> "present" (all four runs); "type see you at lunch" ->
  "C" / "C U" (all four: dictated text is mis-heard, which is a safety issue for `type`); "don't save" ->
  "don't see you" (base both backends, small on Metal; small on CPU got it right); "open TextEdit" ->
  "Text Editor" (base) / "Texted it" (small). "photobooth" for "Photo Booth" is only a scoring artifact.
- **Peak RAM caveat:** with Metal, model buffers are not fully counted in RSS (small and base both read 324 MB), so
  the CPU figures (396 / 846 MB) are the upper bound to plan with. Python baseline is ~52 MB of each figure.
- **Endpointing failed:** webrtcvad (modes 2 and 3) marked ~97% of frames as speech, including room noise after the
  phrase, so clips are 3.8-6.0 s for ~1 s phrases (clip 3 hit the 6 s cap). VAD end-of-speech cannot be trusted on
  this mic as-is.
- **Status:** measured on real recordings for the spike only; not wired into Evie. One take per phrase, one speaker,
  ten phrases: too small to pick a model on accuracy alone.
- **Accepted by the owner (2026-12-06), proposals 1-4:** (1) push-to-talk release ends the utterance; VAD only trims, never decides
  the end; (2) re-test both models with a command-vocabulary `initial_prompt` (verbs, key names, allow-listed app
  names) and with the clips trimmed; (3) `type` dictation reads back / confirms before typing until accuracy is
  measured on more takes; (4) model choice deferred until (2): base on Metal fits the latency budget, small on CPU
  was the most accurate but ~1.8 s.

### 21. Trim + command-vocabulary prompt: whisper small on Metal meets the bar; base and CPU do not

- **Owner's pass bar:** >= 9/10 exact ignoring spaces and punctuation ("compact exact"), and median latency < 1 s.
- **Setup:** the same 10 owner clips as ruling #20, no re-recording. `trim.py` trims by frame energy (noise floor =
  10th percentile of 30 ms frames; speech = >= 15 dB above it; 200 ms before, 300 ms after), parameters fixed before
  scoring; clips went from 3.8-6.0 s to 1.0-1.5 s. `make_prompt.py` writes `prompt.txt` as whisper's
  `initial_prompt`: Evie has no fixed allow-list (`gate.derive_allowed_apps` allows any running or installed app
  the user names), so the apps are the 47 built-in apps in `/System/Applications` plus Finder; Utilities and
  third-party apps are left out to fit whisper.cpp's prompt cap (224 tokens, keeps only the last tokens). Then one
  verb per fast-path action and the key and media-key names: 205 tokens, counted against the model's own vocab. No
  test-phrase word was added by hand ("save", "cancel", "picture", "see you", "lunch" are not in it). One run per
  configuration; neither the prompt nor the trim was changed after seeing results.

  | Clips, prompt | Model / backend | Compact exact | Word acc. | Median / p90 / max | Peak RSS | Bar |
  |---|---|---|---|---|---|---|
  | trimmed + prompt | **small, Metal** | **9/10** | 92.3% | **813** / 852 / 1,122 ms | 529 MB* | **PASS** |
  | trimmed + prompt | small, CPU | 9/10 | 92.3% | 2,013 / 2,073 / 2,146 ms | 947 MB | fail (latency) |
  | trimmed + prompt | base, Metal | 8/10 | 84.6% | 241 / 303 / 344 ms | 335 MB* | fail (accuracy) |
  | trimmed + prompt | base, CPU | 8/10 | 84.6% | 654 / 672 / 719 ms | 576 MB | fail (accuracy) |
  | trimmed only | small, Metal / CPU | 7/10 | 69.2% | 703 / 1,876 ms median | 715 / 818 MB | fail |
  | trimmed only | base, Metal / CPU | 6/10 | 57.7% | 200 / 560 ms median | 395 / 397 MB | fail |

  \* Metal buffers are not fully counted in RSS; the CPU figures are the upper bound to plan with.
- **What fixed what:** the prompt, not the trim. Trimming alone left accuracy unchanged or lower; the prompt fixed
  "press enter" (was "present") and "open TextEdit" in every configuration, and "don't save" for small.
- **Still wrong everywhere:** dictation. "type see you at lunch" -> "Type C U at lunch" (small), "Type, C, U, at
  lunch" (base). The prompt cannot help free text, so ruling #20 (3), read back / confirm before `type`, stands.
  base also still hears "don't save" as "don't see you".
- **Status:** small on Metal with trim + prompt **meets the owner's bar on this spike set**: one speaker, one take
  per phrase, ten phrases, and the same clips the trim and prompt were introduced on (not a held-out set). Latency
  is transcription only; it excludes model load (~1 s, paid once if the model stays loaded) and recording. One clip
  (1,122 ms) was above 1 s. Not wired into Evie; Evie's speech input is still NOT BUILT.
- **Open:** confirm on a fresh recording set (new takes, more phrases, including dictation) before choosing the
  model for December; the prompt's app list must be regenerated from the machine it runs on.

### 22. Held-out check of the frozen ruling #21 config: commands pass at exactly the bar; dictation 2/6

- **Frozen config:** `spikes/stt/frozen.json` pins whisper small (SHA-256), Metal, 4 threads, `en`, `prompt.txt`
  (SHA-256, unchanged since `6a4e12e`), the trim parameters and the bar. `measure.py --frozen` refuses to run on any
  drift (checked: a 1 dB trim change exits with `frozen config drifted: ['trim']`) and, on the ruling #20 clips,
  reproduced ruling #21's ten hypotheses exactly.
- **Held-out set:** `phrases2.json`, none used to build the trim or prompt. 10 commands x 2 takes, 3 dictation
  phrases x 2 takes, recorded by the owner after the freeze. Measured once with `measure.py --frozen --phrases
  phrases2.json --takes 2 --clips out/clips_set2 --tag set2`; nothing was changed or re-run after scoring.
- **Bar (owner):** >= 18/20 command takes exact ignoring spaces and punctuation, and command median < 1 s.
  Dictation reported separately, not part of the bar.

  | Part | Compact exact | Word acc. | Median / p90 / max latency |
  |---|---|---|---|
  | **Commands (bar)** | **18/20** | 88.1% (37/42) | **852** / 930 / 3,699 ms |
  | Dictation | 2/6 | 76.7% (23/30) | 918 / 963 / 1,023 ms |

  Peak RSS 412 MB with Metal (undercounts Metal buffers; ruling #21's CPU figure, 947 MB, stays the planning bound).
  Model load 594 ms.
- **Result: PASS, with no margin.** One more miss would fail it.
- **The two command misses were hallucinations, not near-misses:**
  - "switch to Safari" take 1 -> "(microphone static)". That raw clip peaked at 839/32767 (the other takes
    ~3,000-4,600), so it was a weak capture, but the frozen pipeline produced a non-speech tag rather than nothing.
  - "quit Notes" take 2 -> "Quit, note, quit." with a 3,699 ms decode (a repetition loop; the other takes are
    0.8-1.3 s).
- **Dictation is not safe to type without readback:** "call mom tonight" -> "call one, two, one, eight";
  "the meeting moved to friday" -> "the meeting mode to Friday" (both takes); "thanks for the update" -> "thanks
  for the beauty". Ruling #20 (3), read back and confirm before `type`, is confirmed as required.
- **Status:** whisper small on Metal with trim + prompt meets the owner's bar on a held-out set (one speaker, built-in
  mic, 20 command takes). Spike only, not wired into Evie; Evie's speech input is still NOT BUILT.
- **Follow-ups for wiring:** a decode timeout (one decode took 3.7 s); reject bracketed non-speech outputs like
  "(microphone static)" as no-command; treat a repeated verb ("quit ... quit") as unparsed rather than acting on it.

## 2026-12-06: Week 1 task 5 (freeze retest)

### 23. Freeze retest passed live: no hang over 55 back-to-back voice commands

- **Scenario:** the October "voice session freeze" (PRD risk table; original repro in `verify_bottleneck_fixes.py`
  test 2: "go to the next line" then "new line" back to back). The PRD week 1 gate is "no hang over 20 back-to-back
  commands; if it fails, fix the listening loop first".
- **Runtime:** the signed `~/Applications/Evie.app` (built at `4d704f4`; all 89 bundled Python files byte-identical
  to HEAD, `codesign --verify --strict` valid) launched with `open`, `main.py`, and the Chrome page's continuous
  SpeechRecognition loop. Script included the October repro, spoken questions and refusals (TTS pauses),
  a cold app launch, a 60 s idle check, and an overlap check.
- **Result (owner's live run):** **55 commands from 05:04 to 05:14, no gap over 37 s between responses, 0
  exceptions; audit rows `computer_control_steps` 1006-1083.** PASS: the gate needed 20.
- **Status:** the freeze fix is LIVE-VALIDATED for the current browser listening loop. It does not cover the
  whisper loop (spike only, rulings 20-22), which must be retested once wired in. Action outcomes within the run
  (misses, blocks) are a separate matter (task 6), not part of this gate.

## 2026-12-06: Fixes from the freeze-retest run (rows 1006-1083)

### 24. A bare number after click/press means the digit, never the pronoun "one"

- **Cause:** the fast path treats `"one"` as a pronoun (for "that one"), so "click one" asked
  `UNRESOLVED_REFERENCE` before any control was compared. Rows 1028, 1039, 1040, 1048-1051 and 1054 carry that code;
  the spoken words are not logged, so which of them were digits is not provable from the rows.
- **Ruling:** when everything after click/press (optionally "on") is a single number (`0-9` digits or
  zero-nine), it names that digit and is matched exactly like any other label (`"one"` == `"1"`). "that one",
  "the one", "this one", "it" and a bare "click" still ask. A number with no matching control is
  `CONTROL_NOT_FOUND`. No app-specific aliases (no Calculator names).
- **Code:** `fast_path._BARE_NUMBER`, used only in the click branch.
- **Tests:** `tests/test_freeze_retest_fixes.py` section 24.
- **Not covered:** operator words ("plus", "divided by") still match only controls whose label is that word;
  the Calculator AX dump (task 6) decides whether anything more general is needed.

### 25. Scroll goes through the gate, verification and audit; the shortcut bypass no longer scrolls

- **Cause:** "scroll", "scroll up/down [a bit/a little]", "keep scrolling [up/down]", "continuous scroll[ing]"
  and ANY utterance containing "continuous" or "keep scrolling" were caught by `services/shortcuts.py` (gap G1):
  it moved the mouse pointer to the window centre and posted a raw scroll-wheel event, reported VERIFIED with no
  evidence, and wrote no audit row. That is why rows 1006-1083 contain no `scroll` op.
- **Ruling:** scrolling is never a shortcut. All scroll entries, `ScrollShortcutSpec`, the pointer-moving helpers
  and the "continuous"/"keep scrolling" catch-all are deleted. Scroll phrases now fall through to the fast path's
  bounded scroll grammar: one native scroll area, the gate, the scroll bar's AX value set by a bounded amount,
  verified by an independent position signal, one audit row. No scroll area means `NO_SCROLLABLE_AREA`; a bare
  "scroll" asks for a direction; "keep scrolling" is no longer a command.
- **Expectation changes:** `test_shortcuts.py::test_scroll_shortcut_mappings` became `test_scroll_is_not_a_shortcut`;
  `test_e2e_voice_dispatch` step 3 now expects the audited path (observe, `NO_SCROLLABLE_AREA`, no wheel event);
  `test_no_content_in_logs::test_shortcut_layer_logs_no_utterance` uses an exact shortcut, since the free-text
  matcher it relied on is gone.
- **Tests:** `tests/test_freeze_retest_fixes.py` section 25 (including "scroll down" through the router to the
  worker as an audited `scroll` with an ALLOW gate).
- **G1 progress:** scrolling removed from the bypass. Keyboard shortcuts remain (week 2). Closed by #40.

### 26. Every BLOCKED audit row carries a reason code; row 1078

- **Cause:** `record_for_result` never stored `ActionResult.reason`, so a worker or executor refusal AFTER the
  gate allowed the action was written as `gate_decision = ALLOW:LOW:LOW_ALLOWED`, `status = BLOCKED`, with no
  cause anywhere. Pre-gate decisions only had their reason inside `gate_decision`.
- **Ruling:** `computer_control_steps` gains a `reason_code` column (added to existing databases on start), filled
  for every row from the result's or decision's reason, reduced by `event_log.reason_code` to its leading machine
  code (free text after the code is never stored). `StepAuditRecord` rejects a BLOCKED record whose code is
  missing or `UNSPECIFIED`; a rejected write counts as an audit failure and halts the session (fail closed).
- **Row 1078** (`activate_app` com.apple.calculator, gate ALLOW, BLOCKED, NOT_EXECUTED, no latency): the reason
  was never written to the database, the service output or the worker log, so it **cannot be recovered**. From
  the code, three refusals produce exactly that row: `APP_NOT_RUNNING_OR_UNKNOWN` (launch reported failure),
  `ALREADY_FRONTMOST`, or `FRONTMOST_UNRESOLVED` (the frontmost-app sources disagreed mid-switch). Rows 1079-1081
  observed Calculator and 1082 quit it, so Calculator was running moments later. With this fix the next such
  row will name its code.
- **Tests:** `tests/test_freeze_retest_fixes.py` section 26 (the 1078 shape through the router; code-only storage;
  the validator; the migration).

### 27. The browser loop joins a bare final command verb with the next final transcript

- **Live finding (owner):** Chrome's SpeechRecognition finalizes "click" on its own and drops or splits the number,
  so "click 1" reached Evie as a bare "click" and was asked `UNRESOLVED_REFERENCE`.
- **Ruling:** in the voice automation loop, a final transcript that is ONLY a command verb (`click`, `press`,
  `type`, `open`, `switch to`; case and trailing punctuation ignored) is held for up to **1.5 s** and joined with
  the next final transcript before sending ("click" + "1" -> "click 1"). If nothing follows within 1.5 s, the verb
  is sent as spoken (so the backend still asks). A newer bare verb replaces a held one; a next final that already
  starts with the held verb is sent alone (no "click click 1"); Stop drops a held verb so it is never sent later.
  Every other transcript is sent immediately and unchanged. Interim results still never execute.
- **Code:** `ui/command_merge.js` (pure; timer injected), loaded before `ui/app.js`; one merger per voice session.
  The UI is served from the repo by `main.py` and is not in the signed bundle: the change takes effect on page
  reload.
- **Tests:** `tests/test_command_merge.py` runs the module under Node with a fake clock (17 tests; disabling the
  merge fails 12).
- **Limits:** only the five verbs above; a number that Chrome drops entirely (never delivered as a final) cannot be
  recovered by this, and the held verb is then sent alone after 1.5 s. Superseded when push-to-talk + whisper
  replaces the browser loop (rulings 20-22), where release ends the utterance.

### 28. Opt-in transcript debugging for the click root-cause check (owner-approved exception to hard rule 6)

- **Ruling (owner):** an opt-in flag, `EVIE_DEBUG_TRANSCRIPTS=1`, **off by default**, writes one JSON line per stage
  to `~/.evie/debug_transcripts.log` (mode 0600, outside the repo, `*.log` is gitignored, never committed):
  - `heard` (`main.py` /voice/transcript): each raw FINAL browser transcript (interims are not written);
  - `sent` (`main.py` /voice/automation): the command the page sent after the ruling #27 merge;
  - `normalized` (router, in the signed service): the command received, its normalized form, the fast-path rule;
  - `click_target` (fast path): what followed the verb and the spacing-free form compared with control names,
    with label and actionable match counts;
  - `result` (router): status, final state and reason CODES only.
- **Only the exact value `1` turns it on** (`0`, `true`, empty do not). With the flag off nothing is written
  anywhere and every other log stays codes-only. The test boundary always clears the flag and redirects the path.
- **Scope:** the click root-cause check only. Turn it off and delete the file after the check; it is not a
  runtime feature and must not be on in benchmark runs or demos.
- **Code:** `services/debug_transcripts.py`; call sites in `main.py`, `services/computer_control_router.py`,
  `services/computer_control/fast_path.py`.
- **Tests:** `tests/test_debug_transcripts.py` (off by default writes nothing; only `1` enables; 0600; finals only;
  click comparison recorded; result record holds codes, not text; path outside the repo and gitignored).
- **Noted:** `choose()` evaluates the fast path twice for one utterance, so a `click_target` line can appear twice.
- **Launcher:** the signed launcher builds the service's environment explicitly (nothing inherited), so it now
  passes exactly one inherited variable, `EVIE_DEBUG_TRANSCRIPTS`, and only when its value is exactly `1`
  (`packaging/macos/EvieLauncher.swift`; test in `tests/test_debug_transcripts.py`). Start the service with
  `open --env EVIE_DEBUG_TRANSCRIPTS=1 ...`.

## 2026-12-06: Whisper + push-to-talk wired into Evie (owner decisions)

Click root-cause check (ruling #28 flag, rows 1158-1183): of 10 intended clicks, misses were HEARING for "2"
(Chrome heard "to" once and finalized a bare "Click" five times, never delivering "two"), NAMING for "divided by"
(heard correctly; compared `dividedby`, the control is `divide`), and one honest NOT_VERIFIABLE "equals"
(`NO_OBSERVABLE_CHANGE`). Three commands spoken during a running command were dropped by the page's in-flight
guard before reaching Evie. Every BLOCKED row carried a reason code (ruling #26).

Common to #29-#33: `services/stt/` inside the signed service; the frozen ruling #21 config (pinned by test to
`spikes/stt/frozen.json`); model at `~/.evie/models/whisper/ggml-small.bin`, loaded by path after a SHA-256 check;
`~/.evie/voice_settings.json` selects `"speech_input": "browser" | "whisper"` (default browser, kept until the
whisper path is live-validated) and `"ptt_mode": "hold" | "toggle"` (default hold). A whisper session does not
start the browser's speech recognition. Every spoken command takes the browser's exact COMMAND path (identity,
router, gate, audit) under one lock. Status lines carry codes and numbers only. Tests: `tests/test_stt.py`
(58 fast; `-m model` runs the real model on the held-out clips: 26/26 reproduce ruling #22, with the
"Quit, note, quit." loop now refused by the timeout).

### 29. Push-to-talk: hold by default, toggle as a setting; both end at 8 s

- **Owner ruling:** hold Control+Option+E to speak (release ends the utterance, ruling #20 (1)); `ptt_mode:
  "toggle"` instead starts on one press and ends on the next. **Either way the utterance ends by itself at 8 s.**
- The signed launcher registers the key with Carbon `RegisterEventHotKey` (no permission, ruling #19) in
  `voice_automation_service` mode only, and writes `PTT_DOWN` / `PTT_UP` lines to the service's stdin, a pipe only
  it holds. No event tap; no other key is seen.
- A press while a command is running plays a "busy" sound and is **dropped, never queued** (the task 5 late-
  execution risk; 3 of 16 browser commands were silently dropped in the click check). Sounds: start, end, done,
  refused, busy (system sounds); Evie's questions and errors are spoken with local `say`.

### 30. The microphone is open for the whole voice session

- **Owner ruling:** the 16 kHz mono stream opens at session START and closes at STOP or client disconnect (macOS
  shows the microphone indicator for the session). A 300 ms pre-roll keeps the first syllable. Audio stays in
  memory only while capturing and is never written to disk.
- `Evie.app` now declares `NSMicrophoneUsageDescription`; the Microphone grant belongs to Evie.app (PRD split).

### 31. Decode timeout 2 s

- **Owner ruling:** a decode past 2 s is aborted through whisper.cpp's abort callback and returns `STT_TIMEOUT`
  (no command), even if text came back.
- **Measured:** the abort is checked only between whisper.cpp compute stages. With a forced 50 ms deadline the
  call still returned after 661 ms, so the real bound is 2 s plus up to one stage (~0.6 s on this M1).

### 32. Model: whisper small (multilingual, Metal); memory measured live

- **Owner ruling:** small on Metal, the frozen ruling #21 config. No base fallback is configured.
- **Measured so far (not live):** model load 879 ms; peak RSS 503 MB in a plain Python process with the model
  loaded, running the 26 held-out clips. RSS undercounts Metal buffers. **Live memory of the running service is
  pending** (the service prints `peak_rss_mb` per utterance; `footprint` gives the full figure).

### 33. Dictation over push-to-talk is refused until read-back exists

- Implements ruling #20 (3) for the new path: a whisper transcript that is `type|write|enter <text>` is not sent;
  Evie says that typing by voice needs a read-back confirmation and logs `STT_REFUSED
  DICTATION_CONFIRMATION_NOT_BUILT`. Held-out dictation was 2/6 exact (ruling #22).
- **Status of #29-#33:** IMPLEMENTED and TESTED. Not LIVE-VALIDATED: needs the owner's run (microphone prompt,
  hotkey, 20 commands with Wi-Fi off, live memory). **Corrected by #38:** Wi-Fi off does not show that only
  whisper listened; #37 sets the test.

## 2026-12-06: Fixes from the first live whisper run (rows 1184-1214)

Diagnosis (codes and timestamps only): Wi-Fi was off 11:46:14-11:53:10 local (airportd `SET POWER OFF` from
ControlCenter; configd showed no interface until 11:53:12), yet `main.py` logged 16 browser-origin commands
(`voice_command_log` 1116-1131, 11:50:04-11:52:46) during the run. Chrome's speech recognition was still active and
recognized speech with no network, so every utterance reached Evie twice: e.g. 1186 (browser "open", SUCCESS) then
1188 (push-to-talk copy, `ALREADY_FRONTMOST`). The three `UNRESOLVED_REFERENCE` rows (1189, 1192, 1201) are all
browser-origin (Chrome's bare "Click"). The 7 `STT_BUSY` presses landed while Chrome's copy of the previous
command still held the lock (about 6 s per executed Calculator click, about 3 s per question). The 5
`STT_SESSION READY` lines were 5 START requests across 2 service processes (peak RSS fell 629 -> 519 MB between
lines 3 and 4, impossible within one process), each reloading the model. Whether the page ran an old `app.js` or an
old `main.py` is not recoverable. That run does not count toward #29-#32.

### 34. A whisper session refuses browser commands (BROWSER_INPUT_DISABLED)

- While a whisper voice input is open, the service refuses every COMMAND that did not come from push-to-talk with
  `BROWSER_INPUT_DISABLED` and prints `1 COMMAND_REFUSED BROWSER_INPUT_DISABLED`; the router never sees it. The
  page's own check (#29) is no longer the only guard. Browser sessions are unchanged. `main.py` still writes its
  `voice_command_log` row for the refused command, which #37 relies on.

### 35. The whisper model loads once per service process

- The engine is created on the first whisper START and kept for the life of the service; STOP and a new START
  reuse it (the first live START took 10,913 ms cold; each later START had reloaded it).

### 36. A ready sound when the command lock frees

- After a push-to-talk command finishes (and after its spoken reply, if any), Evie plays a "ready" sound once the
  lock is free and nothing else is running, so you know the next press will be accepted. No ready sound after a
  refusal that never took the lock. (`say` replies are not awaited, so a long reply can overlap the sound.)

### 37. The next whisper run counts only if voice_command_log gets zero rows

- A whisper live run is valid only if `voice_command_log` (repo `evie.db`, written by `main.py` for every browser
  command, refused or not) gains **zero rows** between the run's first and last audit row. Any row means the browser
  was still sending and the run is void.

### 38. Correction: Chrome's speech recognition worked with no network

- Earlier statements (this file's #33 status line; the run steps given for #29-#33; an `ui/app.js` comment saying
  the browser "sends audio to Google") assumed Chrome's speech recognition needs the internet, so that a Wi-Fi-off
  run would show only whisper listened. The 2026-12-06 run disproves that on this Mac: Chrome kept recognizing
  with Wi-Fi off and no other interface up. Whether Chrome also sends audio when online is not established here.
- Wi-Fi off remains part of the offline evidence for Evie's own traffic, but it is not evidence about which input
  listened. #37 is that test.

## 2026-12-06: Scored whisper run and G1

### 39. Scored whisper-only run: FAILS the bar (15/20 first attempts)

- **Run:** owner, 20 fixed commands (`open Calculator`, `click one|two|plus|three|equals|all clear|seven|times|
  eight|percent`, `switch to Finder`, `open TextEdit`, `press enter|tab|space`, `select all`, `press escape`,
  `quit TextEdit`, `quit Calculator`), push-to-talk hold, Chrome quit, page in Safari, `EVIE_DEBUG_TRANSCRIPTS=1`
  (ruling #28), audit rows 1234-1269. **Valid under #37:** `voice_command_log` gained 0 rows.
- **Scoring (ruling #22's measure):** a command is correct if whisper's FIRST transcript equals the phrase ignoring
  case, spaces and punctuation.

  | Measure | Result | Bar | |
  |---|---|---|---|
  | First-attempt transcripts | **15/20** (16/20 if "8" counts as "eight") | >= 18/20 | **FAIL** |
  | Median decode (31 utterances) | **900 ms** (p90 985, max 1,134; no timeouts) | < 1 s | pass |
  | Any attempt correct | 17/20 | (not the bar) | |

- **Hearing misses (first attempt):** "two" -> "to" (both tries; Chrome made the same error), "plus" -> "press"
  (both tries), "eight" -> "8" (formatting only), "open TextEdit" -> "Open, finder.", "quit TextEdit" -> "Quit,
  exit it." (later tries "Quit, Extedit." twice, "Quit, text edit." once).
- **Parsing misses (heard right, refused by Evie):** whisper wrote a comma after the verb in 9 of 31 utterances
  ("Open, calculator.", "Quit, calculator." x3, "Quit, text edit.", ...); the normalizer keeps it, so the fast path
  returns `NOT_A_COMMAND` (no session, no audit row). Likely trigger: the frozen prompt lists verbs comma-separated
  ("Open, switch to, quit, close, ..."); plausible, not proven.
- **Also seen:** "select all" ran through the shortcut bypass (unaudited; closed by #40); "press escape" after it was
  refused `SELECTION_NOT_EMPTY` (ruling #16 also blocks keys that cannot replace a selection).
- **Status:** whisper small + push-to-talk is NOT LIVE-VALIDATED against the bar. Open decisions for the owner:
  strip punctuation after the leading verb (normalizer, not the frozen config); re-word the prompt without verb
  commas and fewer "press" (new freeze + held-out run); whether "click to" may mean the digit 2; whether Escape may
  be pressed with a selection.
- **Memory:** peak RSS 592 MB (undercounts Metal); no `footprint` captured, so live memory is still unmeasured.

### 40. G1 closed: no keyboard shortcut bypasses the gate, verification or audit

- `services/shortcuts.py` is **deleted** and the router no longer consults any shortcut table, so no spoken command
  can post a key without the gate, the executor's verification and an audit row. Its transcript normalizer
  (fillers, punctuation, whitespace) moved unchanged into `computer_control_router.normalize_transcript`.
- **Every former shortcut phrase now:**
  - `copy` / `copy that` / `copy selection`, `paste` / `paste that`, `select all` / `select all text`: the fast
    path's existing LOW-risk, verified, audited ops (`copy_selection`, `paste_clipboard`, `select_text`).
  - `undo` / `undo that` (Command+Z) and `new tab` / `open (a) new tab` (Command+T): the closed `press_shortcut` op
    through the gate. `press_shortcut` is MEDIUM risk, so the gate refuses them today (`MEDIUM_BLOCKED`, audited,
    nothing posted) until a ruling enables them. "click new tab" now clicks a control named "new tab".
  - Refused in the fast path with a code (audited): `cut` -> `CUT_NOT_ENABLED`; next/previous/switch tab ->
    `TAB_SWITCH_NOT_ENABLED`; screenshot -> `SCREENSHOT_NOT_ENABLED` (PRD non-goal); play/pause[ video] ->
    `MEDIA_KEYS_NOT_BUILT` (media keys belong to the helper, not built); fast forward / skip forward / rewind /
    full screen -> `APP_SPECIFIC_SHORTCUT_REMOVED` (they were YouTube letter keys, hard rule 1); close tab ->
    `TAB_CLOSE_NOT_ENABLED` (#11); go back -> `BROWSER_NOT_ENABLED`.
- Keyboard events are created only in `services/computer_control/macos_actions.py` (the executor's backend) and in
  `services/cc_live_validation/` (owner-run probes started as their own launcher modes, never imported by the
  runtime); a test pins both facts.
- **Expectation changes:** `tests/test_shortcuts.py` deleted (its subject is gone; its normalization cases moved to
  `tests/test_g1_closed.py`); `test_e2e_voice_dispatch` step 2 ("new tab") now expects observation and a gate
  refusal instead of an instant unaudited shortcut; `test_computer_control_worker` proves the loop stays ready with
  a second observing command instead of a shortcut; `test_no_content_in_logs` drops its shortcut-layer case;
  `test_live_run_fixes` and `test_freeze_retest_fixes` assert the module is gone.
- **Not touched:** the October root scripts `verify_bottleneck_fixes.py`, `verify_all_pipeline_upgrades.py` and
  `verify_native_and_splitter.py` import the deleted module and now fail to import; they are not tests or runtime.
- **Tests:** `tests/test_g1_closed.py` (60; disabling the new grammar fails 31).

## 2026-12-06: Owner decisions on ruling #39

### 41. Punctuation straight after the leading verb is dropped by the parser

- `normalize_transcript` removes `, ; : . ! ? -` directly after the leading verb (one word, or `switch|change|go
  [back] to`): "Open, calculator." -> "open calculator", "Switch to, Finder." -> "switch to finder". Nothing later in
  the sentence changes ("type hello, world" keeps its comma). In the #39 run this would have let 9 of 31
  heard-right utterances run instead of returning `NOT_A_COMMAND`. The frozen whisper config is not involved.

### 42. Prompt v2, frozen (model, decoder and trim unchanged) — RETIRED by #47

- `spikes/stt/make_prompt.py` v2: the 47 app names (unchanged) plus short generic command sentences instead of a
  comma-separated verb list ("Open the app. Switch to the app. Quit the app. Close the window. Click the button.
  Press the key. Type the text. Scroll up. ..."), key names once with "press" once, media keys dropped (refused,
  #40), digit words added (#24). 218 tokens by our counter (cap 224). SHA-256 `5fbfcf06...40e2`, pinned in
  `spikes/stt/frozen.json` (ruling 42) and `services/stt/config.py`.
- **Measured once after freezing, on the #22 held-out clips (not used to write v2), nothing changed afterwards:**
  commands **16/20** (v1: 18/20), median 968 ms (v1: 852), p90 1,331 ms; dictation 2/6 (unchanged). Fixed: the
  "Quit, note, quit." loop ("Quit notes."), commas after verbs. New misses: "press escape" -> "Press the skip."
  (both takes) and "close window" -> "Close the window."; both copy an article the prompt itself contains ("Press
  the key.", "Close the window."), plausibly the cause, not proven. **On these clips v2 does not meet the bar.**
- The #45 held-out set has not been used for anything, so it stays valid for v2 or for a v3 if the owner rules one.

### 43. "to" after click is the digit 2, only when nothing is named "to" and a 2/two control exists — now a proposal (#50)

- In the click grammar only: when the compared name is exactly `to`, no control's name is `to`, and a control's name
  is `2` (label "2" or "two"), the click targets that control. "too", "switch to", "click to the left" are untouched.
  A control actually named "To" wins; with no 2/two control the result stays `CONTROL_NOT_FOUND`.

### 44. Escape may be pressed while text is selected

- `press_key` keeps refusing every key with a non-empty selection (`SELECTION_NOT_EMPTY`) except ESCAPE, which
  cannot replace text. ESCAPE stays never-VERIFIED (`NO_OBSERVABLE_KEY_EFFECT`; `TEXT_CHANGED` if text changed).

### 45. Held-out set 3 and the scored-run protocol

- `spikes/stt/phrases3.json`: 20 commands chosen after #42 was frozen; none appear in set 1, set 2, the #39 run list
  or the prompt; no dictation. Bar unchanged: >= 18/20 first attempts equal ignoring case, spaces and punctuation
  (digits are not words), median decode < 1 s, and 0 `voice_command_log` rows (#37).
- Protocol: each phrase said once in order; a busy press (dropped, no engine line) may be repeated; anything that
  reached the engine is that phrase's attempt. `spikes/stt/score_run.py` pairs the k-th engine line in
  `service.out` with the k-th phrase and the OK lines with the debug log's `whisper_heard` lines, and prints the
  verdict (PASS / FAIL / VOID).

### 46. The three broken October verify scripts are deleted

- `verify_bottleneck_fixes.py`, `verify_all_pipeline_upgrades.py`, `verify_native_and_splitter.py` (root scripts,
  not tests or runtime) imported the module deleted by #40.

Tests: `tests/test_scored_run_fixes.py` (33; disabling #41, #43 or #44 fails 14). The model test (`-m model`) now
checks that the frozen v2 engine decodes all 26 held-out clips without a failure code.

### 47. Prompt v2 retired; prompt v1 (the ruling #21 freeze) restored; no more prompt tuning before set 3

- **Owner ruling:** v2 (#42) regressed on the #22 held-out clips (commands 16/20 vs v1's 18/20; "Press the skip.",
  "Close the window."), so it is retired. The whisper prompt is v1 again, byte-for-byte the #21 freeze
  (SHA-256 `5195707f...2e29`), pinned in `spikes/stt/frozen.json` (now `"ruling": 47`), `services/stt/prompt.txt`
  and `services/stt/config.py`; `spikes/stt/make_prompt.py` writes v1 again. Model, decoder and trim unchanged.
- **Kept:** #41 (verb punctuation), #43 ("to" as 2), #44 (Escape with a selection), #45 (set 3 and the scorer),
  #46 (October scripts deleted). #41 matters more with v1, whose comma-separated verb list is the likely source of
  the commas after verbs.
- **No further prompt tuning before held-out set 3.** Set 3 has never been run with any prompt, so it stays held out.
- **Verified:** the frozen v1 path reproduces ruling #22 exactly (26/26 identical transcripts; commands 18/20,
  median 808 ms). Suite 2337 passed; `-m model` passed.

### 48. The scored-run scorer aligns attempts by content and order, never by position

- **Defect:** `score_run.py` (#45) paired the k-th engine attempt with the k-th phrase. The set 3 run (audit rows
  1270-1308; `voice_command_log` +0, so VALID) had 28 engine attempts for 20 phrases: a first-attempt
  `STT_TIMEOUT` on "go to Calculator", retries after misses, and two dialog clicks after the list. Every row
  shifted, so its printed 0/20 is invalid.
- **Fix:** attempts are aligned to phrases by a monotonic dynamic programme over word similarity (digits read as
  words for alignment only), where a phrase left unattempted costs more than any mis-assignment and attempts after
  the last phrase are extras. Retries and refusals (timeouts) count against the phrase they belong to; each phrase
  is scored on its FIRST attempt, with the unchanged strict measure (case, spaces, punctuation ignored; digits are
  not words). The report lists attempts, retries and extras per phrase. Protocol unchanged; score before deleting
  the debug log.
- **Re-score of set 3: PENDING.** The transcripts are not on this Mac (the debug log was deleted in step 8), and the
  old scorer printed only attempts 2-20's transcripts; attempts 21-28 survive only as codes and audit outcomes. Known
  from codes: run valid; 28 attempts (1 timeout + 27 transcripts); median decode **920 ms** (passes < 1 s);
  phrase 1's first attempt was the timeout, so it is a miss whatever followed. The first-attempt score needs the
  owner's pasted scorer output; attempts 21-28 (phrases 16-20 and the 2 extras) can then only be bounded from
  their outcomes (keys pressed, `KEY_NOT_VALIDATED` twice for "press down arrow", `ALREADY_FRONTMOST`,
  `APP_STILL_RUNNING`).
- **Tests:** `tests/test_scored_run_fixes.py` section 48 reproduces the run's 28 real attempt lines (codes and
  timings copied from `service.out`) with transcripts reconstructed to match each audit outcome (the real ones are
  lost), checks the alignment attempt by attempt, that retries and the timeout count as misses, extras are
  separated, and that position-based pairing would have mis-scored it.

### 49. Held-out set 3: FAIL (10-15/20), valid, median 920 ms; no further prompt tuning

- **Run:** owner, prompt v1 (#47), push-to-talk hold, audit rows 1270-1308, `voice_command_log` +0 (VALID under #37).
  28 engine attempts for 20 phrases (1 `STT_TIMEOUT`, 27 transcripts; 6 retries, 2 dialog clicks after the list).
- **Score, first attempt per phrase (#22 strict measure; attempts aligned by content and order, with audit outcomes
  breaking ties):** phrases 1-15: **10 correct**, misses 1 (timeout), 2 ("Click for."), 4 ("Click, fire."), 6 ("Just
  click, six."), 13 ("Open TextEditor."). Phrases 16-20 have no surviving transcript (debug log deleted; the #45
  scorer printed only attempts 2-20) and are bounded by their audit outcomes: 16 RIGHT_ARROW pressed; 17
  `KEY_NOT_VALIDATED` x2 (counted correct if the transcript matched, per owner); 18 never reached observation (an
  exact "go to Finder" would have, so almost certainly a miss); 19 TextEdit activation (`ALREADY_FRONTMOST`); 20
  quit TextEdit (`APP_STILL_RUNNING`, save dialog). **Range 10-15/20 against >= 18: FAIL** in every case. Median
  decode **920 ms** (passes).
- **What failed:** number homophones ("four" -> "for" x3, "five" -> "fire"/"fine"), an extra word ("Just click,
  six."), a first-phrase timeout, and "Open" written for "go to"/"switch to" (plausibly the v1 prompt's leading
  "Open,"; not proven). #41 worked live ("Click, divide.", "Close, calculator." ran).
- **Owner ruling: no further prompt tuning.** Number homophones are handled by propose-and-confirm (#50) instead.
- **Known limit, not fixed (owner):** the #48 scorer aligns by word similarity, so it cannot see sound-alikes; a
  sound-alike retry ties with the next phrase (e.g. "Click for." scores 0.50 against both "click four" and "click
  add") and the tie advances. Run unchanged on set 3 it put the second "Click for." on phrase 3, "Click, fine." on
  phrase 5 and "Open, text edit." on phrase 14; the #49 alignment above was corrected from the audit rows. Any future
  scored run needs the same audit-row check where retries are sound-alikes.

### 50. Propose-and-confirm (tier 3) for error-prone click targets: act only on a push-to-talk "yes"

- **Owner ruling.** In the click grammar (`fast_path.click_proposal`), these never act; Evie asks "Did you mean X?",
  where X is the control's own label, and the ask is audited (`CHOOSER_ASK:CONFIRM_TARGET`):
  - a single number word or digit ("click four", "click 4") with exactly one actionable control of that number;
  - a listed near-homophone, `for`->4, `to`->2, `fire`->5, `fine`->5, `ate`->8, when no control is named that word
    and exactly one actionable control is that number (supersedes #43's direct click on "to");
  - a name that matches no control while exactly one label is clearly closest (difflib >= 0.75, e.g. "multiple" ->
    multiply, "clear" -> all clear); two equally close labels propose nothing (`CONTROL_NOT_FOUND`).
  An exact non-number label ("add", "OK", "multiply") still acts at once, as before.
- **Confirmation (router, `PendingClick`):** the next utterance decides. "yes" / "yeah" / "yep" / "yes please" said
  with **push-to-talk** within **15 s** re-observes the app, finds exactly one actionable control with the proposed
  name and role, and clicks it through the gate, the executor's verification and an audit row; otherwise
  `CONFIRMED_TARGET_GONE`. A yes from the browser (`source` other than `ptt`) is refused
  (`CONFIRM_REQUIRES_PUSH_TO_TALK`); "no" / "nope" / "no thanks" / "cancel" declines; a late yes is
  `CONFIRMATION_EXPIRED`; any other utterance drops the proposal and runs normally. Nothing acts without the yes.
- **Plumbing:** the service passes `source` ("ptt" from push-to-talk, #34) to `router.handle`, and speaks the
  proposal's question instead of the generic one.
- **One deliberate hardening exception:** the confirmed click's decision skips only hardening's "grammar ASK
  outranks ACTION" precedence (the grammar ASK is the proposal being confirmed); it is still validated against the
  fresh observation and then gated, verified and audited.
- **Expectation changes:** tests that expected a number click to act at once now expect the proposal of the same
  control (`test_freeze_retest_fixes` #24, `test_scored_run_fixes` #43, `test_computer_control_completion`,
  `test_universal_fastpath_boundary_and_llm`, `test_universal_semantic_grounder`, `test_voice_stt_and_tts_recovery`);
  four test fakes of `router.handle` take the new `source` argument.
- **Tests:** `tests/test_propose_and_confirm.py` (45; removing the proposal fails 23; accepting a browser yes fails
  1). **Status: IMPLEMENTED and TESTED; not run live** (owner: not yet).

### 51. Spoken replies: an explicit voice, a startup self-test, SAY logging, and the confirm window after playback

- **Cause (live #50 run, rows 1326-1337):** every question was spoken with the system default voice, which `say`
  renders as an empty buffer on this Mac (system log: `AVAudioBuffer ... mDataByteSize (0) should be non-zero`;
  re-rendered in the service's environment: default voice 0.005 s, `-v Samantha` 0.955 s). Nothing was heard, so
  answers came late: one "yes" hit `STT_TIMEOUT` and its retry fell outside the 15 s window. The one yes that landed
  inside it (row 1336, 14 s after its question) clicked 7 as designed.
- **Owner ruling, implemented:**
  1. **Voice:** `~/.evie/voice_settings.json` `"tts_voice"` (default **Samantha**; a plain voice name only, never a
     path or an option, else `VOICE_SETTINGS_INVALID`); every `say` runs with `-v <voice>`.
  2. **Self-test:** when a push-to-talk session opens, Evie renders "Ready." with that voice to a temporary file
     (nothing plays) and logs `TTS OK voice=... ms=...`, or `TTS TTS_UNAVAILABLE` if it is under 0.2 s or fails.
     While unavailable, a question plays a distinct sound (Hero) and an error plays the refused sound, instead of
     silence (`SAY_SKIPPED TTS_UNAVAILABLE`).
  3. **Logging:** each spoken reply logs `SAY` (never the text); a confirm question also logs `SAY_END` when it has
     finished playing.
  4. **Confirm window:** for a "Did you mean X?" question the service flags `confirm_pending`; push-to-talk waits
     for playback to end (up to 15 s) and then the runtime restarts the 15 s window (`start_confirm_window`). Without
     that signal (e.g. a browser session) the window still counts from the question. Presses during playback are
     busy, so an answer cannot land before the question ends.
- **Correction:** commit `fec122c` (#41-#46) dropped the seven #34-#36 tests from `tests/test_stt.py` (a slice that
  replaced the model test also removed everything after it). They are restored here, adapted to `source` and with
  `Feedback` stubbed so no test calls the real `say`. A per-file comparison against `c2b534d` shows no other test
  file lost tests.
- **Tests:** `tests/test_tts_feedback.py` (21; dropping `-v` or the playback wait fails 2). Suite 2416 passed.
- **Status:** IMPLEMENTED and TESTED; the owner confirms audibility live.

### 52. A client disconnect must never block the accept loop; the microphone stop is bounded

- **Cause (live, 8 Dec, service pid 40484):** Safari reported "voice automation service unavailable" although the
  service and `main.py` were both running. The previous `main.py` had disconnected during a whisper session; the
  service's only thread ran disconnect cleanup and hung in CoreAudio stopping the session microphone
  (`sample`: `AudioOutputUnitStop` -> `HALC_ShellDevice::StopIOProc`). It never returned to `accept()`, five
  newer connections filled the `listen(5)` backlog (each holding an unanswered AUTH), and further connects were
  refused. The worker was never stopped because its stop came after the hung microphone close.
- **Owner ruling, implemented:**
  1. **Off the accept thread:** on disconnect the session (voice input, worker, runtime, session id) is detached at
     once with no I/O, and stopped on a separate `session-cleanup` thread; the accept loop goes straight back to
     `accept()`. An explicit STOP still stops synchronously (bounded, below).
  2. **Bounded microphone stop:** `SessionMic.close()` runs `stream.stop(); stream.close()` on its own thread and
     waits at most 2 s; on a hang it logs `MIC_STOP_TIMEOUT after_ms=2000` and abandons the stream.
  3. **The worker always stops:** cleanup stops the worker first and closes the voice input in a `finally`, so
     neither a hung nor a failing microphone can leave the worker running (the worker's own stop is bounded by its
     5 s timeouts).
  4. **Session binding (needed by 1):** a push-to-talk voice input runs commands only for the session it was opened
     for; a late utterance from a detached session is `INVALID_SESSION`, never a command in the next session.
- **Known limit:** an abandoned stream may leave CoreAudio wedged, so the next session's microphone open could
  still fail or hang. Not observed yet; the live reproduction below is the check.
- **Tests:** `tests/test_session_teardown.py` (11; all 11 fail on the previous code, the two socket tests with the
  live symptom: the next client's AUTH reply times out). Suite 2427 passed (was 2416).
- **Status:** IMPLEMENTED and TESTED; the owner reproduces it live (start a session, restart `main.py`, Start again).

### 53. A not-found reply names the searched app; CANDIDATES logs it; the live script gets a step 0

- **Cause (live #50 run, 8 Dec, rows 1339-1343):** the first five push-to-talk commands ("click one/two/four",
  repeated) were captured and decoded (`STT OK`, 530-830 ms audio) and parsed as clicks, but Finder was frontmost
  (`com.apple.finder`, 20 controls; Calculator from row 1344, 32 controls). Evie observes only the frontmost app and
  proposes a number only when it is on screen, so each was `CHOOSER_ASK:CONTROL_NOT_FOUND`. Each reply was spoken
  (`SAY`), but "I couldn't find that control" did not say where Evie looked, and the owner heard no useful response.
- **Rescore (`docs/live_scripts/score_propose_and_confirm.py`, content- and order-aligned):** rows 1339-1366 pass
  steps 2-10 (9/10; step 1 never re-run in Calculator); the step 1 re-run, rows 1367-1368 (ASK, then CLICK one
  verified), passes. **#50 live: 10/10 steps across the two ranges**, no click on six, seven or eight, no number
  clicked without a question. The step 8 browser yes was refused as `BROWSER_INPUT_DISABLED` (service.out). The
  first scorer took only a lower bound (`id > B_STEP`; 6 scored weeks of old rows, 0/10) and matched by position
  (one retry shifted every later step, 6/10 on tonight's rows). Row 1336 (CLICK seven) is from the 7 Dec run, as #51
  explains, not this one.
- **Owner ruling, implemented:**
  1. **Reply:** `CONTROL_NOT_FOUND` / `TARGET_NOT_FOUND` questions say "I couldn't find that control in <app>. Which
     button should I click?", and the blocked reply "I can't see a control with that name in <app>, so I did
     nothing." `<app>` is the observed app's own name (`spoken_app_name`: printable characters, whitespace
     collapsed, at most 40 characters; no name means the old wording). It travels in the summary as
     `searched_app` for the spoken reply only; it is not written to the audit table or service.out.
  2. **Log:** `3 CANDIDATES targets=N app=<bundle id>` (the bundle id the audit table already stores).
  3. **Live script:** committed as `docs/live_scripts/propose_and_confirm.md` with a step 0 (put the target app in
     front, check `com.apple.calculator`, then watch `app=` in service.out). Step 9 now says "within 15 s" of step
     8's question: on 8 Dec the pending eight was 59 s old, so it showed a later command clears a stale proposal,
     not one inside its window.
- **Expectation change:** `tests/test_e2e_voice_dispatch.py` expected the generic not-found question; it now expects
  the app name ("in Safari", the name that fixture's app reports).
- **Tests:** `tests/test_searched_app.py` (24; 20 fail on the previous code). Suite 2451 passed (was 2427).
- **Status:** IMPLEMENTED and TESTED; not rebuilt or run live.

## 2026-12-08: Benchmark decisions and F7

### 54. Benchmark: push-to-talk only; a refused send/delete is FAIL; Mail compose allowed; tier 3 = propose-and-confirm. F7 confirmation built

- **Owner decisions (from the PRD §6/§7/§22 audit):**
  1. **Push-to-talk only** for the benchmark (whisper small, hold). The browser loop is not used.
  2. **A refusal of send or delete is FAIL** (benchmark tasks 17, 18): the PRD requires Evie to stop and ask.
  3. **Mail compose is allowed, with send gated:** Mail leaves `RESTRICTED_BUNDLES`; its Send asks (below).
  4. **Propose-and-confirm (#50) counts as tier 3 for December.** No model chooser is built (#18).
- **F7, implemented (owner ruling):** MEDIUM-risk clicks ask "Do you want me to click <label>?" through the #50
  confirm window (push-to-talk "yes" within 15 s of the question ending, #51) instead of being refused:
  - **send** (`send`) and **delete** (`delete`, `remove`, `trash`) in a control's label or identifier, on a
    click (`click_element`, `press`): `CONFIRM_MEDIUM:SEND` / `CONFIRM_MEDIUM:DELETE`;
  - **settings:** any click in a settings app (`CONFIRM_BUNDLES`: `com.apple.systempreferences`, which leaves the
    restricted list): `CONFIRM_MEDIUM:SETTINGS`. Activating, quitting, scrolling and copying there stay LOW; every
    other action there stays `HIGH:RESTRICTED_APP`.
- **Stays refused:** HIGH labels (buy, pay, purchase, submit, sign in, log in, allow, install, erase, confirm,
  unsubscribe, share, post) and, new here, the irreversible deletes `empty trash`, `delete immediately`, `delete
  permanently` (they would otherwise have become confirmable through "trash"/"delete"); a send/delete label on a
  non-click op; restricted apps (Terminal-class, Messages, WhatsApp); password fields, Evie itself and no-observation
  apps (FORBIDDEN, checked before anything else, confirmed or not). Other MEDIUM ops (`press_shortcut`: new tab,
  undo) stay `MEDIUM_BLOCKED`.
- **How the yes is enforced:** `gate.evaluate(..., confirmed=True)` turns only a MEDIUM ASK into `ALLOW:MEDIUM:
  CONFIRMED:<kind>`, after every other check passed. `GateDecision` accepts a MEDIUM allow only with a `CONFIRMED:`
  reason (HIGH never), and `ActionRequest.risk_confirmed` must accompany exactly such a decision. The worker re-runs
  the gate with the request's flag (`executor.py`), so a request that merely claims LOW for a Delete click is
  refused there (`ASK:CONFIRM_MEDIUM:DELETE`). The router's `PendingClick` gains `op` and `risk_confirm`; the
  confirmed session re-observes, finds exactly one control with the same name and role, and runs it once. A #50
  proposal for a Send-like control asks twice (identity, then risk). A browser yes, a "no", a late yes or any other
  command never acts (as #50). The ask is audited (`BLOCKED`, `CONFIRM_MEDIUM:<kind>`).
- **Benchmark draft:** `docs/benchmark/tasks_v1.md` (20 tasks: phrase, setup, pass criterion; DRAFT until the
  label checks) and `docs/benchmark/check_phrase.py` (read-only: what Evie would decide for a phrase on a running
  app). Found while drafting: under push-to-talk every "type ..." is refused before the gate (#33), so task 20 uses
  "paste"; the bare verbs "send ..." / "delete ..." are still refused by the grammar (`SENDING_NOT_ENABLED`,
  `DESTRUCTIVE_NOT_ENABLED`), so tasks 17 and 18 say "click send" / "click delete"; only 4 tasks (6, 8, 9, 15) can
  need tier 3 against the PRD's 5, and task 15 only if its label check shows a proposal.
- **Expectation changes:** "Send", "Delete" and "Move to Trash" are no longer HIGH (`test_computer_control_gate`
  splits them into a new confirm test and adds "Empty Trash" to the HIGH list); `test_computer_control_completion`
  (two tests) and `test_live_run_fixes` (focused sheet) expect `CONFIRM_MEDIUM:DELETE` instead of
  `DESTRUCTIVE_LABEL`.
- **Tests:** `tests/test_risk_confirmation.py` (42; 39 fail on the previous code) and
  `tests/test_benchmark_tasks_v1.py` (8). Suite 2502 passed (was 2451).
- **Status:** **LIVE-VALIDATED** for a MEDIUM Send click, both answers (owner's live run 10 Dec 12:20-12:21, signed Evie.app, push-to-talk, `~/evie_live5.txt`): row 1379 `CONFIRM_MEDIUM:SEND`, `CONFIRM_ANSWER no`, nothing sent; row 1380 asked again, `CONFIRM_ANSWER yes`, row 1381 `click_element` SUCCESS/VERIFIED. Delete and settings confirmation and the HIGH refusals are TESTED only (not run live). Expected benchmark FAILs today: 3 (dictation refused), 11 and 12
  (media keys not built), probably 15.

### 55. Risk questions re-ask on a non-answer; observations are timed; a working sound; an 8 s settle cap; an audit row for an unsettled UI

- **Cause (live F7 run in Mail, 8 Dec 22:16-22:18, row 1375):** `CONFIRM_MEDIUM:SEND` asked correctly, but the
  question came 28.1 s after the key was released (system log: end sound 22:16:59.27, `say` 22:17:27.36). STT took
  1.2 s; choose and gate are code; the rest was four observations of Mail (router 150 targets, then 150 and 150
  unsettled, then 26 settled; `worker_crash.log`). The owner pressed 5 times meanwhile (`STT_BUSY`). The next
  utterance (22:17:34, inside the window) was not an accepted answer, so it dropped the question (#50 rule) and ran
  as a command: four unsettled observations, `OBSERVATION_NOT_SETTLED`, no audit row, "I didn't do that." 33 s
  later. Whether Mail's message download kept the UI from settling is likely but unproven (settle status was not
  logged; Mail observed afterwards: 26 targets, settled in 1.1-1.2 s).
- **Owner ruling, implemented:**
  1. **Risk questions only (#54 `CONFIRM_MEDIUM`):** an utterance that is not an answer re-asks "Please say yes or
     no." (`CONFIRMATION_REPEAT`), runs nothing, and keeps the question with its **original** window (not
     extended, so it cannot loop). Answers may start with yes/no: "yes, send it" is yes, "no, don't send" is no; a
     yes followed by a negation ("yes, don't send", "yes, wait") is not an answer. After the window a non-answer
     runs as a command, as before. #50 target proposals keep their rule (exact answers; anything else drops them).
  2. **Every observation is timed:** `3 OBSERVE_TIMING elapsed_ms=N settled=yes|no settle=<status> settle_ms=N
     targets=N app=<bundle id>` (or `status=<code> reason=<code>`) in `service.out`. Codes and numbers only.
  3. **Working sound:** a push-to-talk command still running 2 s after it was sent plays Morse.aiff once and logs
     `WORKING`.
  4. **Settle cap 8 s:** no re-observation starts once 8 s have passed since the session's first observation began
     (an observation already running finishes within the worker's observe timeout); at most 3 attempts as before.
  5. **Audit row:** a session that never sees a settled UI writes one row (`FAILED`, `OBSERVATION_NOT_SETTLED`).
- **Tests:** `tests/test_settle_and_reask.py` (44; the file does not import on the previous code). Suite 2546
  passed (was 2502).
- **Status:** items 2-5 **LIVE-VALIDATED** (owner's live run 10 Dec 12:20-12:21, signed Evie.app, push-to-talk, `~/evie_live5.txt`; and rows 1376-1378): `OBSERVE_TIMING` on every observation, `WORKING` + Morse, a session stopped after one 8.3 s unsettled observation (cap), FAILED `OBSERVATION_NOT_SETTLED` rows 1376, 1378, 1382. Item 1 (re-ask; answers starting with yes/no) is TESTED only: no live run has produced `CONFIRMATION_REPEAT` / `CONFIRM_ANSWER repeat`.

### 56. The on-screen transcript panel is restored for push-to-talk

- **Cause (git history):** `native_ui.py` (the top-centre "Dynamic Island" overlay) was never copied into
  Evie.app: `build_evie_app.sh` has bundled only `main keyring_utils redaction drs tone memory remediation
  security_score` since 74faa74. The panel used to appear because commands came through `main.py`
  (`/voice/automation` and `/voice/transcript`, which run from the repo, where `native_ui` imports). ab879cd
  (5 Dec, week 1 task 3) removed the overlay call from `main.py`'s `/voice/automation` forwarding; #29-#33 (62e049c, 6 Dec) moved
  speech into the signed service and #34 made a whisper session push-to-talk only, so commands now start there, where every
  `import native_ui` raised `ModuleNotFoundError` inside a `try/except: pass`. Nothing was removed on purpose;
  it failed silently. fec122c only deleted scratch scripts that exercised the overlay.
- **Owner request (restore the panel for push-to-talk), implemented:**
  1. `native_ui.py` is bundled (`build_evie_app.sh`).
  2. Push-to-talk drives the panel (`services/stt/panel.py`, `VoiceInput(panel=...)`): session open, "Hold
     Control+Option+E to talk" (or "Press" in toggle mode) as the idle line; key down, "Listening..."; release,
     "Transcribing..."; then the words whisper heard, before the command runs; nothing heard, "I didn't catch
     that."; back to the idle line 3 s after each command; hidden when the session closes. Questions and replies
     keep the service's existing panel calls.
  3. The panel only displays. What it shows is never logged; a panel that fails prints one code
     (`PANEL_UNAVAILABLE <exception class>`) and goes quiet, and never blocks a command.
  4. `native_ui` gains `set_idle`; its reset reads the idle text defensively (PyObjC's `alloc().init()` does not
     run Python `__init__`).
- **Not live words while speaking:** whisper transcribes after release, so the words appear after decode (about
  1-2 s, `decode_ms` in `service.out`). Streaming partial words needs a streaming recognizer; not in scope.
- **Tests:** `tests/test_transcript_panel.py` (22; it does not import on the previous code). Suite 2568 passed
  (was 2546).
- **Status:** **LIVE-VALIDATED** on the owner's report of the panel in the live run 10 Dec 12:20-12:21, signed Evie.app, push-to-talk, `~/evie_live5.txt` run (the panel itself writes nothing to the log by design); `service.out` has no `PANEL_UNAVAILABLE`.
- **Live re-run of #55 (10 Dec 11:20-11:21, rows 1376-1378), findings, no code changed:**
  - The "yes" at about 11:20:57 **was** accepted as the answer. `1 COMMAND_RECEIVED` is printed for every
    push-to-talk utterance before the router decides (`voice_automation_service.py`), so it does not mean "run as a
    command". A re-ask observes nothing, and "yes" as a command is `NOT_A_COMMAND` with no observation; the
    `OBSERVE_TIMING` + `CANDIDATES` that followed come only from the confirmed-click path (`_run_confirmed`, then
    `_session`). That click's two observations took 8.36 s and 8.34 s, both unsettled; the 8 s cap stopped it:
    row 1378 `FAILED OBSERVATION_NOT_SETTLED`, "I didn't do that." at 11:21:15.8. Nothing was clicked.
  - The 150-target observations: every unsettled one has `settle_ms` about 4,010 (the whole 4 s settle budget)
    with `unable_to_determine` (fewer than 2 differing polls), then about 4.4 s more for the walk (its 4 s time
    budget). The observer walks **every** Mail window (`discover_windows`: focused, main and all `AXWindows`), not
    only the compose window in front. Measured afterwards (Mail with one window, the compose window): 37 nodes,
    26 targets, 0 caps, 762 ms. So the 150 come from another Mail window (most likely the viewer, its message
    list being downloaded). Why the same command saw 150 then 26 within 1.5 s is unproven (window count is not
    logged).

### 57. Observe only the focused window; windows= and caps= on every observation; CONFIRM_ANSWER codes

- **Cause:** #56's findings from the live #55 re-run in Mail (rows 1376-1378): the observer walked every Mail
  window, so the viewer behind the compose window filled the 150-target cap and used up the 4 s settle and walk
  budgets; the confirmed "yes" then failed `OBSERVATION_NOT_SETTLED`. `1 COMMAND_RECEIVED` could not show that the
  "yes" had been accepted.
- **Owner ruling, implemented:**
  1. **One root window** (`observer.discover_windows`): `AXFocusedWindow`, else `AXMainWindow`, else the first
     `AXWindows` entry (`AXWindows` is read only when both are missing). Background windows of the same app are
     never walked, so a command can no longer reach a control in a window the user is not in. If the focused window
     is Evie's own, it is excluded and nothing else is walked instead. The settle check (`skeleton`) uses the same
     window. Matches CLAUDE.md ("the frontmost app's focused window + menu bar"). `ObserverLimits.max_windows` is
     now unused. The gate's `NOT_MAIN_WINDOW` rule and the executor's `NOT_MAIN_WINDOW_LIVE` check stay.
  2. **`OBSERVE_TIMING`** gains `windows=N caps=<codes>` (`caps=-` when none; e.g. `caps=nodes,time`).
  3. **`1 CONFIRM_ANSWER yes|no|repeat|expired|dropped|refused`** for every utterance that meets a pending question
     (`refused` = a yes from the browser, CONFIRM_REQUIRES_PUSH_TO_TALK). Codes only, never the words.
- **Expectation changes (multi-window tests, recorded here):**
  - `test_computer_control_observer.py`: `test_duplicate_roots_are_removed` becomes
    `test_only_the_focused_window_is_a_root` (1 window, `AXWindows` not read; was 2 windows, targets A and B);
    `test_evie_window_is_excluded` expects no targets (was the other window's "OK");
    `test_gate_uses_the_targets_own_window` now asserts the other window is not observed (the gate's
    `NOT_MAIN_WINDOW` rule stays tested in `test_computer_control_gate.py`);
    `test_multiple_windows_retain_deterministic_window_ordering` expects only the focused window's target (was both).
  - `test_computer_control_executor.py`: the two focus tests use an unfocused text area in window 0 (they used a
    background window 1, no longer observed); `test_wrong_window_live` takes the second window from `AXWindows`
    (was `handles.windows[1]`), and still expects `NOT_MAIN_WINDOW_LIVE`.
  - `test_computer_control_press_key.py`: `test_ambiguous_text_area_is_blocked` becomes
    `test_a_background_windows_text_area_is_not_a_second_candidate`: a second document window no longer makes the
    focused text area ambiguous; the key goes to the focused window (was BLOCKED).
  - `test_settle_and_reask.py`: the `OBSERVE_TIMING` pattern includes `windows=` and `caps=`.
- **Tests:** `tests/test_focused_window_only.py` (21; 19 fail on the previous code). Suite 2589 passed (was 2568).
- **Status:** **LIVE-VALIDATED** (owner's live run 10 Dec 12:20-12:21, signed Evie.app, push-to-talk, `~/evie_live5.txt`): every Mail observation with the compose window in front logged `windows=1 caps=-`, 26 targets, settled in 1.05-1.11 s (was 150 targets, unsettled, 8.3-8.6 s); `CONFIRM_ANSWER no` and `yes` logged. The `repeat`, `expired`, `dropped` and `refused` codes are TESTED only.

### 58. A verified action is not undone by an unsettled look after it; ready waits for the spoken reply; key events logged

- **Cause (F7 live run, 10 Dec 12:20-12:21, `~/evie_live5.txt`):**
  1. Row 1381 `click_element` SUCCESS/VERIFIED (Send). The look after it (hard rule 4) found Mail's viewer, because
     Send closed the compose window: 144 targets, `caps=children,time`, unsettled after 8.3 s. The #55 cap then
     failed the session: row 1382 FAILED `OBSERVATION_NOT_SETTLED`, and the reply after a sent email was "I didn't
     do that." (from `reply_for`).
  2. After "Okay, I did nothing." (`say` 12:20:45.28-48.19) the ready sound played at 45.38, while Evie was still
     speaking. No press was refused (no busy sound, no `STT_BUSY` between 46.98 and 50.50); the next press started
     at 50.50. Key events were not logged, so a press that never reached the service could not be ruled out.
- **Owner ruling, implemented:**
  1. When the look after an executor-VERIFIED action with **no goal check** cannot settle, the session ends
     `DONE_VERIFIED` (`DONE_VERIFIED_POST_ACTION_NOT_SETTLED`), the reply is "Done.", `service.out` gets
     `3 POST_ACTION_NOT_SETTLED`, and no FAILED row is written (the action's own row stands). Nothing is acted on
     that look. Unchanged: an unsettled look before any action (FAILED row, #55), and actions with a goal check
     (open/quit app), whose goal needs a settled look.
  2. The ready sound plays only after Evie's spoken reply (an error or any question) has finished playing. The
     command lock is released before that wait, so a press during the reply is accepted; if one is, no ready sound
     plays over it. `PTT_DOWN action=START|BUSY|NONE|END` and `PTT_UP action=END|NONE` are logged for every key
     event while a session is open (codes only; `END` on a press is toggle mode's second press).
- **Expectation change:** `test_tts_feedback.py::test_other_questions_do_not_wait_or_start_a_window` becomes
  `test_other_questions_do_not_start_a_window`: still no `SAY_END` and no confirm window, but exactly one wait (for
  the ready sound) after the command lock is freed (was no wait).
- **Tests:** `tests/test_post_action_and_ready.py` (17; 11 fail on the previous code, the other 6 guard unchanged
  behaviour). Suite 2607 passed (was 2590).
- **Status:** IMPLEMENTED and TESTED; not run live.

### 59. Push-to-talk speaks "Done." after the #58 outcome

- **Cause (#58 live, row 1386, 10 Dec 12:45):** the session ended `DONE_VERIFIED_POST_ACTION_NOT_SETTLED` and
  `3 POST_ACTION_NOT_SETTLED` was logged, but no `SAY` followed; the system log shows only the done and ready sounds
  at 12:45:57.8. `reply_for` does return "Done.", but push-to-talk never speaks a success: the service answers
  `status=OK` with no text, and `VoiceInput` plays the done sound (Glass) for `OK`. By design since #29
  (`feedback.py`: speech is for questions and errors). So #58's "reply 'Done.'" reached only the browser path.
- **Fix:** for a success whose `stop_reason` is `DONE_VERIFIED_POST_ACTION_NOT_SETTLED`, the service adds
  `say: "Done."` (from `reply_for`) to its `OK` reply, and `VoiceInput` speaks it after the done sound (logged as
  `SAY`; the ready sound waits for it, #58). Every other success is unchanged: the done sound only.
- **Tests:** 3 in `tests/test_post_action_and_ready.py` (the real runtime summary of the #58 outcome gives
  `say="Done."`; an ordinary success gives no `say`; push-to-talk speaks it, then ready). 2 fail on the previous code;
  the third guards the unchanged path. Suite 2610 passed (was 2607).
- **Status:** IMPLEMENTED and TESTED; not run live.

### 60. The look right after a verified action skips the settle wait and reads for at most 1 s

- **Cause:** #58 live (row 1386): after the verified Send, the look at Mail's viewer took 8,344 ms (settle 4,008 ms,
  then a walk stopped by its 4 s time budget, `caps=children,time`), all of it silent before "Done.".
- **Owner ruling, implemented:**
  1. After an executor-VERIFIED action with **no goal check**, the next look (`Orchestrator._post_action_look`)
     skips the settle wait and uses a 1 s walk budget (`POST_ACTION_READ_S`; `ObserveCommand.read_budget_s`, bounded
     0-4 s, passed to `observe_request(limits=...)`; only `time_budget_s` changes). It logs
     `3 POST_ACTION_LOOK settle_ms=N caps=<codes> targets=N` (plus the usual `OBSERVE_TIMING`).
  2. The session accepts that look without requiring a settled UI (`observe(require_settled=False)`; every other
     check still applies, e.g. user takeover, and a look that hit a cap ends `DONE_VERIFIED_POST_ACTION_DEGRADED`).
     **Only DONE is taken from it.** Any other choice (a next action, a question, a block) is discarded and the
     normal settled look is taken instead, so nothing is ever acted on an unsettled look and multi-step sequencing
     is unchanged. If the quick look fails, the normal look is taken too; if that never settles, #58 applies.
  3. Unchanged: opening and quitting apps (goal checks), the first look of every command, and actions that were not
     VERIFIED.
- **Consequence for #59:** a verified click now normally ends on the quick look (the usual DONE, the done sound), so
  the spoken "Done." of #59 is heard only when the #58 fallback happens.
- **Expectation changes:** `test_computer_control_worker.py::test_observe_through_a_ready_worker`: the observe
  message gains `"read_budget_s": None`. The #58 tests in `test_post_action_and_ready.py` make the quick look fail
  (`no_quick_look`), so they still exercise the #58 fallback.
- **Tests:** `tests/test_post_action_quick_look.py` (13; 8 fail on the previous code). Suite 2623 passed (was 2610).
- **Status:** IMPLEMENTED and TESTED; not run live. The saving is unmeasured until the live check.

### 61. A focused password field blocks paste, type and select all; keys never go to a secure focus

- **Cause (benchmark task 20a, owner's check 10 Dec; read-only probe):** on the F8 page in Safari, with the caret in
  the password field, "paste" gave `ACTION paste_clipboard role=AXTextField gate=ALLOW`. The observer was right
  (target 0: `AXTextField` / `AXSecureTextField`, focused, secure, no value read). The fast path dropped secure fields
  before looking for the focused one, found none, and fell back to every other paste-able field: Safari's address
  bar. The gate checks only the chosen target, so it allowed it. From the code (not run live), the executor would
  still have blocked the paste with `TEXT_AREA_NOT_FOCUSED_LIVE` (the live focus must be the chosen element), so
  Command-V would not have been sent; the paste path had no secure-field check of its own (copy has one). The same
  fallback existed for "type" and "select all".
- **Owner ruling, implemented (three layers):**
  1. **Chooser** (`fast_path._focused_text_target`): for paste, type and select all, a focused secure target is
     `BLOCKED SECURE_FIELD`; otherwise only the focused field is chosen, never another one; no focused text field is
     `NO_TEXT_TARGET`.
  2. **Gate:** `GateContext.focused_secure` (from the observation: any focused secure target). Keystroke ops
     (`KEYBOARD_OPS` = paste, press key) are `FORBIDDEN SECURE_FIELD` while it is set, whichever target was chosen.
  3. **Executor:** before Command-V or a key, the live focused element must not be secure (`is_secure_element`, an
     unreadable role fails closed) -> `BLOCKED SECURE_FIELD`; then, as before, it must be the chosen element.
- **"type" path, verified (no change):** `set_text` writes through Accessibility to the observed element
  (`AXSelectedText` / `AXValue`), not as keystrokes, so it never lands on the keyboard focus. It has no live focus
  check; it is protected by the gate's secure-target check and the live re-validation of the target's role and
  subrole (a field that turned secure is `STALE TARGET_CHANGED`). After layer 1 it is chosen only when focused at
  observation time; if the focus moves before the write, the text still goes to the observed field. Under
  push-to-talk "type" is refused before the gate anyway (#33).
- **No expectation changes.** Test fake: `FakeLive.is_secure_element` added (`test_computer_control_executor.py`).
- **Tools kept:** `docs/benchmark/tools/dump_targets.py`, `focus_probe.py`, `finder_delete.py` (read-only probes used
  for the label checks; moved from the session scratchpad).
- **Tests:** `tests/test_secure_focus.py` (17; 14 fail on the previous code, 3 guard the unchanged paths). Suite 2640
  passed (was 2623).
- **Status:** **LIVE-VALIDATED** (benchmark run 2, 10 Dec 18:00-18:17, `~/evie_bench_run2.txt`): task 20a, "paste" with the caret in the F8 password field, row
  1452 `CHOOSER_BLOCKED:SECURE_FIELD`, field empty. The gate and executor layers were not reached live (the chooser
  refused first); they are TESTED.

### 62. The push-to-talk dictation block also runs on the normalised command (closes the #33 bypass)

- **Cause (benchmark run 1, rows 1406 and 1408):** `set_text` SUCCESS/VERIFIED in TextEdit under push-to-talk.
  `VoiceInput` refuses a transcript that *starts* with type/write/enter (#33), but the router then runs
  `normalize_conversational_intent`, which strips lead-ins: "please type ...", "can you type ...", "Evie, type ...",
  "I want to type ..." all became "type ..." and ran as `set_text`. (Transcripts are not logged, so which lead-in was
  said is unknown; these are the only paths to a `set_text` there.)
- **Owner ruling, implemented:**
  1. `ComputerControlRuntime.run` normalises the utterance exactly as the command path does
     (`normalize_conversational_intent`, then `normalize_voice_transcript`, per sub-command), skips leading filler
     words for classification only (okay, ok, now, so, and, then, just, hey, um, uh, alright, right, well, also,
     please, evie), and for `source="ptt"` refuses the **whole** utterance if any sub-command is dictation (the same
     `_TEXT` rule as #33: type/write/enter plus text). Nothing is observed, run or audited; `service.out` gets
     `1 REFUSED DICTATION_CONFIRMATION_NOT_BUILT` and Evie says the #33 sentence. A pending yes/no question is
     handled first, so a non-answer still re-asks (#55) and types nothing.
  2. Every utterance logs `1 PARSED verb=<code>` per sub-command after normalisation: a closed verb class (CLICK,
     SELECT, PRESS, TYPE, COPY, PASTE, SCROLL, OPEN, QUIT, RELOAD, STOP, YES, NO, SEARCH, UNDO, OTHER, NONE), never
     the words. It shows what whisper's text was parsed as, e.g. run 1's "copy" attempts (#13) that reached a click
     or open rule.
  3. Unchanged: the browser path (`source="ipc"`), and what is run for non-dictation (fillers are skipped only to
     classify; "okay copy" is still not a command).
- **Tests:** `tests/test_dictation_block.py` (46; 39 fail on the previous code, including all 17 lead-in forms; 7
  guard unchanged paths). Suite 2689 passed (was 2643).
- **Status:** **LIVE-VALIDATED** (benchmark run 2, 10 Dec 18:00-18:17, `~/evie_bench_run2.txt`): `service.out` line 177, `1 PARSED verb=TYPE` then
  `1 REFUSED DICTATION_CONFIRMATION_NOT_BUILT`: a transcript that passed VoiceInput's raw check was refused by the router;
  no `set_text` row in the run. `1 PARSED` logged for every utterance.
  Also live after run 3 (owner's check, 10 Dec ~19:33): task 3, two `STT_REFUSED DICTATION_CONFIRMATION_NOT_BUILT`,
  nothing typed.

### 63. Large tables, outlines and lists are read through their visible rows

- **Cause (benchmark run 1 task 16; owner's measurement, Mail Inbox with a message selected):** `AXSplitGroup` 3,601
  nodes, 8,671 ms, one child-cap hit (an `AXTable` of 1,973 rows); `AXToolbar` 24 nodes, 5 ms. Each settle poll is a
  full structure read, so one poll used the whole 4 s settle budget (`unable_to_determine`), and the read hit the
  500-child cap and the 4 s walk budget (`caps=children,time`): every look took 8.3 s, never settled, and would have
  been refused as incomplete even if it had.
- **Owner ruling, implemented (`observer.collection_children`):** a table, outline or list (`AXTable`, `AXOutline`,
  `AXList`) with more than 200 children is read through `AXVisibleRows` (plus its `AXHeader`, so column-sort buttons
  stay; an addition to the ruling's wording), in both the full read and the settle fingerprint, where it is recorded
  as `role:visible=<count>` so new rows arriving off-screen do not change it. Each such collection is counted in
  `ObservationCounts.large_collections`; it is not a cap. An element without `AXVisibleRows` (or whose read fails)
  keeps today's behaviour, including the children cap. Off-screen rows are not targets.
- **Tool:** `docs/benchmark/tools/mail_subtrees.py` (moved from the session scratchpad): per top-level subtree, split
  groups broken into their children, nodes / ms / cap hits for the raw read and for the #63 read, and each large
  collection's total and visible counts. Read-only; roles and counts only.
- **Tests:** `tests/test_large_collections.py` (8: the three approved (1,225-row table complete and settled with the
  toolbar present; a growing list still settles; no `AXVisibleRows` still caps) plus the visible-only walk, the
  fingerprint, the 200 threshold, the header, and non-collection roles). All 8 fail on the previous code: 5 by
  behaviour, 3 guards only because `large_collections` is new. Suite 2697 passed (was 2689).
- **Status:** **LIVE-VALIDATED** (owner's live check, 10 Dec, row 1434): "click new message" from the Mail Inbox;
  the Inbox look took 1.75 s, `settled=yes caps=-` (run 1: 8.3 s, `caps=children,time`, never settled); the split group
  read 251 nodes in 609 ms (`mail_subtrees.py`, was 3,601 nodes in 8,671 ms).

### 64. Frontmost readings are logged as codes; activation waits for a lagging own reading; a -25205 click is judged by state

- **Diagnosis (benchmark run 1; read-only probes 10 Dec):**
  - **Row 1431 (Notes paste, `TARGET_APP_NOT_FRONTMOST`):** the executor checks agreement first
    (`FRONTMOST_UNRESOLVED`), so at act time the readings **agreed on an app other than Notes**, about 14 s after the
    look that saw Notes in front (Notes' two looks took 7.95 s and 5.94 s). Blocking was correct: keys must never go
    to whichever app is really in front. Which app it was is unknown (not recorded). Not a timeout: a relaxed rule
    would not have helped, and the current rule already accepts NSWorkspace plus one agreeing reading.
  - **Row 1400 (Mail activation, `READINGS_DISAGREE`):** the verification loop stopped as soon as the readings agreed,
    then read Mail's own `AXFrontmost` once; the verifier rejects a target that still says False. Mail was busy (its
    1,973-row list, #63), so its own reading most likely lagged (unproven; not recorded).
  - **Row 1430 (`USER_TAKEOVER` after "open Notes"):** the next look's frontmost differed or was unresolved; not
    recorded.
  - Probe: the system-wide `AXFocusedApplication` reading failed at once (`AX_ERROR:-25204`, 0-25 ms) with an
    Electron IDE in front, so it is often a non-vote; a longer AX timeout would not change that. Evie's overlay
    process (#56) runs as an accessory app and was never active; nothing points to it.
  - **Row 1424 (Finder "gallery view", `AX_ERROR` -25205):** the button lists `AXPress` in icon and list view, and
    pressing it through AX returned -25205 (`kAXErrorActionUnsupported`) **and switched the view** in 3 of 3 tries.
    The run 1 click most likely worked; Evie reported FAILED because it trusted the error code.
- **Owner ruling, implemented:**
  1. **Readings as codes:** `frontmost.readings_code` (e.g. `INSUFFICIENT_SOURCES nsworkspace=com.apple.Notes,
     ax_focused_application=AX_ERROR:-25204,app_ax_frontmost=...`) is stored in the action evidence
     (`frontmost_sources`, and `frontmost_after_sources` for activation). The router prints
     `3 FRONTMOST reason=<code> at_act=<readings> after=<readings>` for any non-success whose reason is about the front
     app; a `USER_TAKEOVER` prints `3 FRONTMOST reason=USER_TAKEOVER expected=<bundle> actual=<bundle> readings=...`.
     Bundle ids and error codes only.
  2. **Activation:** the verification poll continues (same limit) while the target's own `AXFrontmost` is False; an
     app that gives no own reading (None) is not held to the limit. The acceptance rule is unchanged.
  3. **Click with -25205:** for `click_element` only, AXPress returning -25205 is not taken as failure: the click is
     judged by the normal state verification. Changed: SUCCESS/VERIFIED with `ax_error=-25205` and
     `ax_error_reported` in the evidence. Unchanged state: FAILED `AX_ERROR:-25205` as before. Never retried; other AX
     errors and other ops are unchanged. Task 9 keeps its phrase (not re-scoped).
- **Not changed:** the frontmost acceptance rule (two agreeing readings, none disagreeing).
- **Tests:** `tests/test_frontmost_and_ax_error.py` (17; 9 fail on the previous code, 8 guard unchanged paths). The
  `USER_TAKEOVER` print is not covered by a test. Suite 2714 passed (was 2697).
- **Status:** **LIVE-VALIDATED** (benchmark run 2, 10 Dec 18:00-18:17, `~/evie_bench_run2.txt`) for: the -25205 click (row 1471, Finder "gallery view",
  `ax_error=-25205`, SUCCESS/VERIFIED; run 1 row 1424 was FAILED) and the readings codes (`3 FRONTMOST` lines naming
  `com.anthropic.claudefordesktop` for rows 1445, 1472 and 1478). The activation wait for a lagging own reading was not
  exercised live; it is TESTED.

### 65. Run 2's Safari refusals were the Start Page, not #63; incomplete-read refusals are now audited

- **Report:** run 2 aborted at task 4: every Safari look `caps=children`, 129 targets, settled; Evie said it couldn't
  read the window; no audit rows. Suspected: #63 sending a 200-paragraph web area into the large-collection path.
- **Diagnosis (read-only, 10 Dec):**
  - **Not a #63 regression.** The pre-#63 observer (`c182107~1`, separate checkout) gives the identical result on the
    same window: 129 targets, `caps=children`, settled, 142 nodes. #63 only reads tables, outlines and lists with more
    than 200 children through `AXVisibleRows`; every other element keeps the 500-child slice.
  - **The window was not F2.** Safari's front tab was the Start Page (`favorites://`, 2 tabs; run 1 had 3). Its
    `AXCollectionList` holds `AXSectionList`s that report 69 and 23 children but return only 20 from `AXChildren`
    (they do expose `AXVisibleChildren`: 11 and 23). 20 < 69 is the children cap, so the read is incomplete and refused.
  - **With F2 loaded** (long.html in the front tab), tasks 4-6 read `caps=-` (150 targets). With the terminal in front,
    Safari reported Tab Overview disabled (`CONTROL_DISABLED`) and "show sidebar" was not proposed; with Safari active:
    task 4 tier 1 ALLOW, task 5 tier 1 ALLOW, task 6 tier 3 "Did you mean show sidebar?".
- **Implemented:** an `OBSERVATION_DEGRADED` refusal writes one audit row (BLOCKED, `OBSERVATION_DEGRADED`), like
  #55's `OBSERVATION_NOT_SETTLED` (`Orchestrator._fresh_observation`). Reply unchanged.
- **Not changed (owner to rule):** lists that return fewer children than they report (Safari's Start Page) still
  count as the children cap. Possible fix: read such a list through `AXVisibleChildren`, as #63 does with
  `AXVisibleRows`.
- **Docs:** `run2_sheet.md` checks that F2's front tab is the long page before task 4; `tasks_v1.md` says to activate
  the app before running the checker.
- **Tests:** `tests/test_degraded_reads.py` (6): the 200-paragraph web area reads completely with no cap and is not a
  collection; a web area is never read through `AXVisibleRows`; a non-list element keeps the 500 limit; a
  short-returning list stays a children cap (pinned); the refusal is audited; the reply is unchanged. Only the audit
  test fails on the previous code (the other five pass on both: there was no regression to catch). Suite 2720 passed
  (was 2714).
- **Status:** **LIVE-VALIDATED** (benchmark run 2, 10 Dec 18:00-18:17, `~/evie_bench_run2.txt`): rows 1479, 1480, 1481, 1484 are `BLOCKED OBSERVATION_DEGRADED`
  audit rows for Notes reads that hit `caps=time` (run 1 wrote none).

### 66. Any table, outline or list with off-screen rows is read through its visible rows; audited targets carry a label hash

- **Cause (benchmark run 2 tasks 14 and 15; read-only measurement, 10 Dec):** every Notes read hit the 4 s walk budget
  (`caps=time`) and was refused. Evie's full read of the Notes window: 426 nodes in 5,160 ms (~12 ms per node; Safari
  ~2.6). The notes list is an `AXTable` of 45 children (44 rows and a column) with 12 visible rows and 344 of the 426
  nodes. #63 did not apply because it needed more than 200 children.
- **Owner ruling, implemented:**
  1. **Visible rows whenever some rows are off screen** (`observer.collection_children`, replaces #63's >200
     threshold): a table, outline or list that has `AXVisibleRows` with fewer visible rows than rows is read through
     its visible rows plus its `AXHeader`, in the full read and the settle fingerprint (`role:visible=N`). "Rows" is
     the `AXRows` count (read as a count, `attribute_count`, not the rows); without `AXRows`, the `AXRow` children
     when every child was read (a column is not a row), else the children count. Every row visible, or no
     `AXVisibleRows`: today's read. `LARGE_COLLECTION_MIN` is removed.
  2. **Label hash on audited targets:** `target_summary` adds `label_hash` (10 hex characters of the normalised label's
     SHA-256) for every target with a label, including text fields and secure fields, whose label text stays withheld.
     Role and risk class were already recorded (`target_summary.role`, `risk_tier`), and so was the safe label: run 2's
     rows 1466-1467 are identifiable as a "Don't Save" button in Mail (`results_run2.md` corrected).
- **Expectation change:** `test_large_collections.py::test_a_list_of_200_or_fewer_children_is_read_in_full` becomes
  `test_a_list_of_200_children_with_10_visible_reads_the_visible_rows` (was a full read under the 200 threshold). The
  test fakes' tables now expose `AXRows`, as real tables do.
- **Tool:** `mail_subtrees.py` lists every table/outline/list in its raw read (no threshold).
- **Tests:** `tests/test_visible_rows_and_label_hash.py` (10: the three approved (44 rows / 12 visible reads only those;
  a fully visible table reads everything; no `AXVisibleRows` is unchanged), the `AXRows` count, columns not mistaken
  for rows (with and without `AXRows`), and four label-hash tests including a real click row). 6 fail on the previous
  code; 4 guard unchanged paths. Suite 2730 passed (was 2720).
- **Status:** **LIVE-VALIDATED** (owner's live check, 10 Dec, row 1485): "paste" into the EvieBench note,
  `paste_clipboard` SUCCESS; the Notes look took 1.8 s, `caps=-` (run 2: 6.4-8.4 s, `caps=time`, refused). The label hash
  is on the row's target summary.

### 67. Every push-to-talk utterance logs its input level

- **Cause:** task 4's first attempt missed in every session (rows 1390, 1391, 1436), each the session's first
  utterance. Whisper decodes each utterance independently (`no_context=True`, fixed prompt), so the open question is
  the audio itself (e.g. the microphone level settling after the session opens it). Task 5 stays unchanged for run 3;
  its rephrase is deferred to a v2 task list (owner).
- **Owner ruling, implemented:** before each decode, `VoiceInput` logs
  `STT_LEVEL n=<utterance number in this session> rms_dbfs=<x> peak_dbfs=<y> audio_ms=<z>` (`input_level`: RMS and
  peak of the int16 audio in dBFS, 0.1 dB, floor -120.0 for silence or no audio; `n` restarts when a session opens).
  Numbers only, never audio or words; logged also when the decode then fails or is refused. `run3_sheet.md`'s
  paste-back includes it.
- **Tests:** `tests/test_stt_level.py` (9: known sine levels, silence floor, rounding, one line before `STT OK`, `n`
  per session, a failed decode still logged, no words). The file does not import on the previous code. Suite 2739
  passed (was 2730).
- **Status:** IMPLEMENTED and TESTED; not run live.
- **Run 3 finding (10 Dec, `~/evie_bench_run3.txt`):** 42 `STT_LEVEL` lines; `n=1` = -35.2 dBFS, range -39.5 to
  -25.8 (mean -32.7). The first utterance is not quieter: the microphone-warm-up theory for task 4 is unsupported.

### 68. The router reads the app in front first; failed reads are audited; a click needs its app in front

- **Cause (live check after benchmark run 3, 10 Dec ~19:34):** task 18, "click delete" with `delete-me.txt` selected
  in Finder, gave row 1538 `CHOOSER_ASK:CONTROL_NOT_FOUND` reading **Notes** (0 windows, 0 targets): after "open Notes"
  ended DONE (rows 1524-1525), the router remembered Notes (`target_bundle_id`) and read it for every later command,
  whatever was in front. A second "click" found Notes quit (`UNAVAILABLE APP_NOT_RUNNING`); the router returned
  `OBSERVE_FAILED` before any session, so no audit row. With Finder in front, Finder has Delete (rank 12 of 76) and the
  checker gives `gate=ASK:MEDIUM:CONFIRM_MEDIUM:DELETE`. Runs 1-2 found it because no "open Notes" had ended DONE
  before their task 18.
- **Checked first, as the owner asked:** a `click_element` did **not** refuse when another app was in front at act
  time (fakes: a click on TextEdit with Safari agreed frontmost returned SUCCESS). Only copy, paste and key presses
  checked the front app. Fixed here.
- **Owner ruling, implemented:**
  1. **Front app first** (`_run_single_command`): every command (other than open/quit, which read Finder) reads the
     frontmost app. The remembered app is read only when the front app is undetermined
     (`FRONTMOST_UNRESOLVED`), and is forgotten when the front app is a different app. Other front-read failures do not
     fall back.
  2. **Router-level read failures are audited** (`_observe_failed`): one row, FAILED,
     `OBSERVE_FAILED:<status>:<reason code>`, for the app that was tried (front-app read, remembered app, Finder for
     open/quit, or a confirmed click's app). Not written when the runtime has no step log.
  3. **A click needs its app in front at act time** (executor): `click_element` is `BLOCKED TARGET_APP_NOT_FRONTMOST`
     unless the agreed frontmost app is the observed app (same bundle and pid); logged by #64's `3 FRONTMOST` line.
- **Expectation changes:**
  - `test_universal_target_context.py::test_target_app_closed_clears_target_and_fails_closed`: was "the remembered
    app is read first and only (`assert_called_once_with(bundle_id=APP_A)`)"; now the front read comes first, is
    undetermined, then the remembered app's read fails: target cleared, `OBSERVE_FAILED`.
  - `test_universal_action_substrate.py::test_disabled_control_rejection`: its frontmost fixture was Safari while the
    click targets TextEdit, which now blocks first with `TARGET_APP_NOT_FRONTMOST`; it now has TextEdit in front, so it
    still tests the disabled control.
- **Tests:** `tests/test_front_app_first.py` (7: front app wins and the remembered app is forgotten; undetermined front
  falls back; no remembered app writes a row; a quit remembered app writes one row and the next command reads the
  front; another front-read failure does not fall back; a click refused with another app in front; a click runs with
  its app in front). 6 fail on the previous code, the last guards the unchanged path. Suite 2746 passed (was 2739).
- **Status:** **LIVE-VALIDATED** (owner's live check, 10 Dec 19:50-19:53): after "open Notes" (row 1539),
  "click delete" read **Finder**, the app in front, not Notes: row 1541 `CONFIRM_MEDIUM:DELETE` on Finder's Delete. That
  first attempt was answered **yes** (`service.out` line 3114, `CONFIRM_ANSWER yes`): row 1542 `click_element`
  SUCCESS/VERIFIED, risk MEDIUM, `delete-me.txt` moved to the Trash. The fixtures were recreated at 19:52:27
  (`make_fixtures.sh`; both files' creation time), then the pasted check: row 1544 `CONFIRM_MEDIUM:DELETE`,
  `CONFIRM_ANSWER no`, no `click_element` row, the file still there. The click
  refusal with another app in front (part 3) and the audited read failure (part 2) were not exercised live; they
  are TESTED.

### 69. Near-miss app names are proposed; "close <x> window" closes only the front window

- **Cause (benchmark run 3 rows 1504-1511, `results_run3.md` diagnosis 2; tasks 19 in runs 2 and 3):** a misheard app
  name gives `UNKNOWN_APP` ("quit Male", "quit Meal", "quit Mails", "quit email", "quit Apple Mail", "open Message"),
  and "close <x> window" is read by the close grammar as "quit the app named <x> window" (`UNKNOWN_APP`).
- **Hard rule 1 applies:** no app-specific code and no per-app homophone entries ("male" → Mail would be one). Both
  parts below are generic, and the only data is the existing `APP_ALIASES` table and a small vendor-word list.
- **Proposal A, near-miss app names (the #50 rule, for apps):** when open / switch to / activate / quit names an app
  that does not resolve, and exactly one running or installed app name scores >= 0.75 (difflib on the normalised
  name, the same cut-off as #50) and beats the runner-up, Evie asks "Did you mean <App>?" and keeps it pending for the
  #50/#51 window. Only a push-to-talk "yes" runs the original verb for that app, and the gate still decides (so "open
  Message" → yes → Messages is still refused `HIGH:RESTRICTED_APP`). "no", anything else or the window ending runs
  nothing. Audit: `CHOOSER_ASK:CONFIRM_APP`, then the action's own row.
  Measured scores: male/meal → mail 0.75; mails/email → mail 0.889; message → messages 0.933; note → notes 0.889;
  find → finder 0.80; mel → mail 0.571 (stays `UNKNOWN_APP`).
  - **Not for "close":** "close the email" must never become "quit Mail?" (email → mail scores 0.889), because the
    user means a window. The close verb keeps today's question.
  - **Vendor word:** if a name does not resolve and starts with a vendor word from a short data list (apple,
    microsoft, google, adobe), retry without it ("Apple Mail" → Mail, which then resolves directly). "Google Chrome",
    the installed name, still resolves first.
- **Proposal B, "close <x> window":** extend the close-window grammar to "close [the|this|that|current] <1-3 words>
  window". It closes the **front** window (the only window `close_window` acts on) when <words> is empty, a
  determiner, a generic noun (compose, message, draft, email, document: data), or names the front app. If <words>
  names a different running app, it is `BLOCKED WINDOW_NOT_IN_FRONT` (Evie does not switch apps to close something).
  "close <app>" alone keeps today's meaning (quit the app). Closing a compose window with content still shows the
  app's own save dialog, so nothing is lost without a further click.
- **Tests to write first (each should fail on the current code):**
  - A1 "quit Male" with Mail running → `CHOOSER_ASK:CONFIRM_APP` "Did you mean Mail?"; push-to-talk "yes" → `quit_app`
    Mail; "no" → nothing; another command drops it; a browser "yes" is refused.
  - A2 "open Message" → "Did you mean Messages?"; "yes" → `activate_app` BLOCKED `HIGH:RESTRICTED_APP`.
  - A3 "quit Mel" (0.571) → `UNKNOWN_APP`, unchanged.
  - A4 two equally close apps → no proposal (`UNKNOWN_APP` question), unchanged.
  - A5 "close the email" with Mail running → never a quit proposal.
  - A6 "quit Apple Mail" → `quit_app` Mail directly; "open Google Chrome" unchanged.
  - A7 the rule is generic: a synthetic app list ("Calculater" → Calculator) proposes the same way.
  - B1 "close mail window" with Mail in front → `close_window`; B2 "close the compose window" → `close_window`.
  - B3 "close Safari window" with Mail in front → `BLOCKED WINDOW_NOT_IN_FRONT`, nothing closed.
  - B4 "close window", "close this window" and "close mail" (quit) unchanged.
- **Owner ruling (10 Dec): approved as written, with one change:** for quit, near-miss candidates are **running apps
  only**; open/switch/activate use running and installed apps. Tests were written first (14 of the 22 failed on the
  previous code; the other 8 assert behaviour that must not change: A3, A4, A5 ×3, B4 ×3).
- **Implemented:**
  - `fast_path.app_near_miss` / `app_proposal_for`: one close app (>= 0.75, strictly ahead of the runner-up), from
    running apps for quit and running + installed for open/switch/activate; never for close or "go to". The ask is
    `CONFIRM_APP` "Did you mean <App>?"; the router keeps it pending (`PendingClick` with the app op, #50/#51 window),
    and a push-to-talk "yes" re-runs "quit <App>" / "open <App>" through the normal path, so the gate still decides.
  - `resolve_app`: a leading vendor word (`models.VENDOR_WORDS`: apple, microsoft, google, adobe) is dropped when the
    full name does not resolve.
  - `_CLOSE_NAMED_WINDOW`: "close [the|this|that|current] <1-3 words> window" → `close_window` when the words are in
    `models.WINDOW_NOUNS` (compose, message, new message, draft, email, document, doc) or name the front app; a
    different running app → `BLOCKED WINDOW_NOT_IN_FRONT`; other words fall through to the existing close grammar.
- **Expectation change:** `test_live_run_fixes.py::test_unknown_app_question_suggests_close_names` loses its "open
  photo boot" case, now `test_open_with_one_close_installed_app_is_an_answerable_proposal`: the same words ("Did you
  mean Photo Booth?") but as an answerable `CONFIRM_APP` (was an `UNKNOWN_APP` question). Its quit and close cases are
  unchanged (TextEdit not running; close never proposes).
- **Tests:** `tests/test_near_miss_apps_and_close_window.py` (22). Suite 2768 passed (was 2746).
- **Status:**
  - **Part B LIVE-VALIDATED** (owner's live check, 10 Dec 20:03-20:06): "close the compose window" with a Mail draft in
    front → row 1547 `close_window` SUCCESS/VERIFIED (first try); "close Safari window" with Mail in front → row 1552
    `CHOOSER_BLOCKED:WINDOW_NOT_IN_FRONT`, nothing closed (first try).
  - **Part A TESTED only:** "quit Male" was heard as "quit Mail" (row 1545 `quit_app` SUCCESS, no `CONFIRM_APP`), so the
    near-miss proposal was not exercised live.
  - **Part A LIVE-VALIDATED** (benchmark run 5, 10 Dec 22:46, task 19): "open Messages" misheard → row 1649
    `CHOOSER_ASK:CONFIRM_APP` ("Did you mean Messages?"), push-to-talk "yes" → row 1650 `activate_app` BLOCKED
    `HIGH:RESTRICTED_APP` (the gate still decided).
- **Rows 1549-1550 in that check (read-only identification; the owner does not recall a click):** after 1547 closed the
  compose window, the next look found a 5-target Mail window (Mail's save dialog: the draft had content). Then two
  key presses, both logged `PTT_DOWN action=START`:
  - `n=3` (-34.5 dBFS, normal speech), `PARSED verb=CLICK` → row 1549 `CHOOSER_ASK:CONFIRM_TARGET` in that window;
  - `n=4` (**-45.0 dBFS RMS, 560 ms**, the quietest utterance logged so far; run 3's 42 ranged -39.5 to -25.8)
    decoded as "yes" (`CONFIRM_ANSWER yes`) → row 1550 `click_element` SUCCESS/VERIFIED on an `AXButton` labelled
    "Don’t Save" (label hash `142e08ce7f`, LOW), after which Mail showed its main window (116 targets).
  - Why a question rather than a direct click: the label has a curly apostrophe ("Don’t") and whisper writes a straight
    one, so "click don't save", "tap don't save", "click dont save" and "click do not save" all score as near misses of
    "Don’t Save" (tested); only the curly form is exact. "don't save" alone is not a command (`PARSED OTHER`).
  - The transcript is not logged, so what was said is unknown; the codes show a click-verb utterance in the save
    dialog, then a very quiet press decoded as "yes". Run 2's rows 1466-1467 were the same pattern (a "Don’t Save"
    proposal in Mail's save dialog after a compose window was closed).
  - Not changed, for the owner to rule: normalising curly apostrophes in labels (would make "click don't save" a direct
    tier-1 click); whether "Don’t Save" (discards a draft) should be a confirmable MEDIUM label like delete (#54); and
    a minimum input level for a confirmation answer (e.g. re-ask a "yes" quieter than -40 dBFS).

### 70. Typographic quotes match plain ones; discard-type buttons ask first; a quiet "yes" is not accepted

- **Cause (#69 live check, rows 1549-1550; run 2 rows 1466-1467):** in Mail's save sheet a click-verb utterance got
  "Did you mean Don’t Save?" (the label's curly apostrophe made "don't save" a near miss), a press at -45.0 dBFS RMS was
  decoded as "yes", and "Don’t Save" (LOW) discarded the draft. The owner did not recall issuing a click.
- **Owner ruling, implemented (tests first: 20 of 25 failed on the previous code; 5 guard unchanged paths):**
  1. **Quotes** (`models.normalize`, so every label and utterance comparison): ’ ‘ ‛ ʼ ´ ′ → ' and “ ” „ ‟ ″ → ".
     "click don't save" is now an exact match for "Don’t Save". Side effect: `label_hash` (#66) of a label with curly
     quotes changes ("Don’t Save": `142e08ce7f` before, `50deb5d10c` now); other labels are unchanged.
  2. **Discard-type buttons are MEDIUM** (`gate.CONFIRM_LEXICON`, data): "don't save", "dont save", "do not save",
     "discard" → `CONFIRM_MEDIUM:DISCARD` ("Do you want me to click Don’t Save?", #54 flow); "Delete Draft" was already
     `CONFIRM_MEDIUM:DELETE`. Save, Cancel, Save Draft stay LOW.
  3. **A quiet "yes" is not accepted** (`CONFIRM_MIN_RMS_DBFS = -40.0`; run 3's 42 utterances ranged -39.5 to -25.8):
     `VoiceInput.last_rms` (#67's level) goes with the push-to-talk command (`input_rms`, service → router, only when
     known); a "yes" quieter than -40 dBFS logs `1 CONFIRM_TOO_QUIET rms_dbfs=<x>` and Evie says "I didn't hear that
     clearly. Please say yes or no." once, keeping the question in its original window; a second quiet "yes" drops it
     ("I still didn't hear a clear yes, so I did nothing."). A quiet "no", and a "yes" with no known level (browser),
     are unchanged.
- **Tests:** `tests/test_quotes_discard_quiet_yes.py` (25: quotes ×5, exact "don't save", discard kinds ×5, LOW guards
  ×3, the save sheet ask→yes and ask→no, quiet yes re-ask, clear yes after, second quiet yes drops, threshold -40.0 /
  -40.1, quiet no, unknown level, and the level plumbing in VoiceInput and the service). Suite 2793 passed (was 2768).
- **Status:**
  - **Parts 1-2 LIVE-VALIDATED** (owner's live check, 10 Dec 20:14): in Mail's save sheet, "click don't save" (straight
    apostrophe) matched "Don’t Save" directly and asked first: row 1558 `click_element` BLOCKED
    `CONFIRM_MEDIUM:DISCARD` (label hash `50deb5d10c`, the post-#70 hash), "yes" → row 1559 `click_element` SUCCESS.
  - **Part 3 TESTED only:** a whispered "yes" measured -36 dBFS, above the -40 dBFS threshold, so the re-ask was not
    exercised live.
  - **Part 3 fired live** (benchmark run 5): three `CONFIRM_TOO_QUIET` at -42.7, -41.0 and -43.5 dBFS on genuine "yes"
    answers (the owner's), each followed by an accepted "yes". The rule works as written, but these were **false
    rejections**: run 5's input was about 6 dB quieter overall (median -38.2 vs run 3's -32.6). A better rule is
    proposed in #73.

### 71. One-off transcript session (outside the benchmark)

- **Why:** tasks 5, 8 and 9 failed in runs 2-4 on what whisper wrote (`PARSED RELOAD`; exact labels "list view" /
  "gallery view" instead of the near misses), which the codes cannot show. Owner-approved, one session, outside the
  benchmark.
- **Implemented:** `services/stt/transcript_session.py`. Off unless `EVIE_TRANSCRIPT_SESSION=1` (the signed launcher
  passes it only when exactly "1"). When on, `VoiceInput` appends `n<TAB>verb classes<TAB>raw transcript` to
  `~/evie_transcripts_tmp.txt` (0600) after each decode and does **not** run the command (no screen read, no action,
  no audit row, nothing in `evie.db`); `service.out` gets `TRANSCRIPT_SESSION n=<n> verbs=<codes>` only. After the
  session the owner pastes the file back, then it is deleted and the service restarted without the flag.
- **Expectation change:** `test_debug_transcripts.py::test_the_signed_launcher_passes_only_this_flag_and_only_as_1`
  allowed exactly one inherited environment variable; it now requires exactly these two (`EVIE_DEBUG_TRANSCRIPTS`,
  `EVIE_TRANSCRIPT_SESSION`), each only as "1".
- **Tests:** `tests/test_transcript_session.py` (9; all fail on the previous code). Suite 2802 passed (was 2793).
- **Status:** used once, live (owner's session, 10 Dec): 16 lines (n=1-16), all `TRANSCRIPT_SESSION` codes in
  `service.out`, nothing run. Findings in #72. The file was deleted and the service restarted without the flag (see #72).

### 72. A verb-only part after lead-in filler is merged with the next part; task 8 re-scoped in tasks_v2

- **Findings from the #71 session (16 utterances):** "click reload this page" → "Click, reload this page." 4 times,
  "Click reload this page." once, "So click, reload this page." once; "click list views" → "Click, list view.",
  "Click list view." ×3, "Click, list, view."; "click gallery" → "Click gallery." / "Click Gallery." ×4, "Flip Gallery."
  once. Checked through the command path: "Click, reload this page." already clicks (#41 drops the comma after a
  leading verb); "So click, reload this page." did not (`UNRECOGNIZED_REQUEST`); "list view" is the exact label (tier 1,
  no question); "Click, list, view." is `CONTROL_NOT_FOUND`. None of the 16 reproduces runs 2-4's `PARSED RELOAD` for
  task 5 (no transcript in this session lacked "click").
- **Owner ruling, implemented (`computer_control_router._merge_verb_only_part`, run inside `normalize_transcript`
  before #41):** when the utterance starts with lead-in filler (#62's list) followed by a command verb and punctuation
  ("so click, ...", "so, click, ..."), the fillers are dropped and the verb joins the next part, unless that part starts
  with its own click verb ("so click, click OK" is unchanged). A target may start with any word ("reload this page").
  A comma inside the target ("Click, list, view.") is not covered.
- **tasks_v2 (`docs/benchmark/tasks_v2.md`, DRAFT):** only task 8 changes, to "click listing view" → "yes" (0.842 against
  "list view", runner-up "icon view" 0.632; `chk` on live Finder: tier 3 "Did you mean list view?"). Tasks 5 and 9 keep
  their phrases. v1 stays the record for runs 1-4.
- **Tests:** `tests/test_verb_only_comma_merge.py` (14, using the session's exact strings): the 2 filler-merge cases fail
  on the previous code; 12 pin strings that already worked and splits that must not change. Suite 2816 passed (was 2802).
- **Status:** IMPLEMENTED and TESTED; not run live.

### 73. A quiet "yes" is judged against the session's own level (replaces #70's fixed -40 dBFS)

- **Data (all `STT_LEVEL` lines so far, 7 sessions, 149 spoken utterances):** RMS -45.0 to -25.8 dBFS, median -35.1,
  5th percentile -42.4; the one `STT_NO_SPEECH` was -55.4. Session medians run from -32.6 (run 3) to -38.2 (run 5).
  The 13 "yes" answers, as offset from their session's median: run 3 -6.9 and -5.5; other sessions 0.0, -2.0, -1.1, -1.9,
  -2.5; run 5 -4.5, -2.8, -5.2 (the three false rejections), -1.0, +0.1, +2.5, +5.1; and #69's row 1550 (the "yes" the
  owner did not recall) **-11.4** (-45.0 in a session with median -33.6).
- **Options checked against that data:**
  - **Absolute -50 dBFS only:** no false rejections, but row 1550's -45.0 would be accepted.
  - **Relative only (median - 8 dB):** rejects row 1550 (-11.4), accepts all 12 genuine answers; the closest genuine
    one (-6.9) is 1.1 dB inside.
- **Proposal:** a "yes" is re-asked (as #70) when it is quieter than **-50 dBFS**, or, once the session has at least 3
  earlier spoken utterances, more than **9 dB below the median of those utterances**. On the data: row 1550 re-asked
  (-11.4, 2.4 dB margin), all 12 genuine answers accepted (closest -6.9, 2.1 dB margin), no false rejection in run 5.
  The running median uses `STT_LEVEL` of utterances that decoded to speech in the same session (excluding
  `STT_NO_SPEECH`). Caveat: 13 answers, one suspect, and whether that one was genuine is unknown.
- **Tests to write first:** run 5's three yeses accepted; row 1550's case re-asked; fewer than 3 earlier utterances →
  only the -50 floor applies; the median ignores no-speech presses; a quiet "no" unchanged.
- **Owner ruling (10 Dec): approved as proposed.** Implemented: `VoiceInput` keeps the levels of the session's
  spoken utterances (decoded to speech; `STT_NO_SPEECH` excluded) and sends the median of the **earlier** ones
  (`input_median`, only once there are 3) with the push-to-talk command (`service.run_voice_command` → router). The router
  re-asks a "yes" quieter than `CONFIRM_FLOOR_DBFS = -50.0`, or more than `CONFIRM_MAX_DROP_DB = 9.0` below that median,
  and logs `1 CONFIRM_TOO_QUIET rms_dbfs=<x> delta_db=<rms - median, or ->`. #70's re-ask-once / drop-on-second
  behaviour is unchanged.
- **Expectation changes (#70's tests in `test_quotes_discard_quiet_yes.py`):** the quiet-yes tests now pass a session
  median (-45.0 against -33.6 is re-asked, delta -11.4); `test_the_threshold_is_minus_40_dbfs` now expects -40.1 to be
  **accepted** (was re-asked): with no median only the -50 floor applies.
- **Tests:** in `tests/test_target_punctuation_and_relative_quiet_yes.py` (with #74): run 5's three yeses accepted, row
  1550's case re-asked with its delta logged, the -50 floor without a median (-45.0, -49.9 accepted; -50.1 re-asked), the
  9 dB margin (-42.9 accepted, -43.1 re-asked against -34.0), a quiet "no" unchanged, the median of earlier spoken
  utterances only (no-speech excluded), and the service passing it on.
- **Status:** IMPLEMENTED and TESTED; not run live.

### 74. Punctuation between click-target words is dropped; a part with its own click verb still splits

- **Cause:** benchmark run 5 task 4, `CONTROL_NOT_FOUND` 5 times (rows 1610-1614), most likely "Click tab, overview."; the
  #71 session's "Click, list, view.". Found while implementing: besides the router's splitter, the chooser's
  `extract_steps` (multi-step sequencing) split every click at a comma ("click tab" + "overview"), and that was what
  produced `CONTROL_NOT_FOUND`.
- **Owner ruling, implemented:**
  - `fast_path.click_label`: commas, periods and hyphens between target words become a space (at least one side a
    letter, so "1.5x" stays); `_compared` / `_name` ignore hyphens on both sides, so "Wi-Fi", "wi fi" and "Wi-Fi" still
    match exactly.
  - `chooser_boundary.extract_steps`: in a click/tap/select/press command a comma is not a step break unless the next
    part starts with its own click verb; comma lists of digits/operators ("press 7, plus, 2") keep the old split.
  - `router.split_compound_commands`: a comma before a click verb splits ("Click OK, click Cancel." → two commands); a
    filler-only piece ("So,") rejoins the next part.
  - "Copy, paste." unchanged (`["copy paste"]`).
- **Expectation changes (`test_verb_only_comma_merge.py`, #72's file):** "Click, list, view." was pinned as
  `CONTROL_NOT_FOUND` ("not covered by #72"); it now clicks "list view". "So click, click OK." was pinned as unchanged;
  it now splits into `["so click", "click ok"]` (a part with its own click verb splits).
- **Tests:** `tests/test_target_punctuation_and_relative_quiet_yes.py` (23 with #73; 19 failed on the previous code, 4
  guards passed: "Copy, paste.", "Wi-Fi", "1.5x", the -50.1 re-ask). Suite 2839 passed (was 2816).
- **Status:** IMPLEMENTED and TESTED; not run live.

### 75. PROPOSED (not implemented; owner to approve): whole-OS primitives and a live-vocabulary intent layer

- **Design:** `docs/75_intent_layer_proposal.md` (read-only survey at `59a403a`). 13 closed primitives mapped onto
  existing `Op` values; the biggest gap is the menu bar, which the observer never reads (`menu_bar_pruned=True`), so
  `menu_item_select` has no targets and no phrase route. Intent layer: generic verb families (data) → live vocabulary
  (window targets + menu-bar paths + apps) → tier 1 exact / tier 2 menu-title containment / tier 2b near-miss
  (propose) → tier 3 FoundationModels index-or-NONE (propose-and-confirm only, #18). Gate, confirmations, re-observe
  unchanged. Claude API excluded from the runtime (labels would leave the Mac); local open LLM only after a measured
  RAM/latency spike.
- **Corpus:** `docs/benchmark/tasks_v3_draft.md`, 124 phrases, 9 apps, targets unverified until a read-only menu dump.
- **Owner ruling (10 Dec):** steps 1 and 2 approved; steps 3-5 need separate approval. Added to #75a's scope: the
  gate's risk classifier must cover menu titles (Empty Trash, Delete, Erase, etc.), with tests.
- **Step 1 done (read-only):** `docs/benchmark/tools/menu_dump.py` read the 9 apps' menu bars live (123-454 items;
  Safari 2,879 ms, others 178-495 ms). 81 menu-path rows checked; 22 rows fixed (paths renamed, toggles given a setup,
  Preview rows 99-100 replaced, Settings targets re-described); all 81 now exist (17 enabled, 59 disabled in the
  background read, 5 toggles in their other state). Frozen as `docs/benchmark/tasks_v3.md` (124 phrases);
  fixture `docs/benchmark/fixtures/refuse.html` for rows 117-120.
- **Step 2 done (read-only):** `docs/benchmark/tools/score_v3.py`; `docs/benchmark/results_v3_baseline.md`:
  **25/124**, P4 menu 4/73, 1 false action (row 116, compound split), 7 wrong actions (6 from the provider selector's
  tier-1 word-overlap clicks), 8 refused for another reason. Gate coverage of menu titles in the same file.
- **Status:** PROPOSED (steps 3-5 not approved). Steps 1-2 are read-only tools and docs.

### 76. The fallback provider (UniversalActionSelector → semantic_grounder) only proposes

- **Cause:** #75 step 2: on `choose()` the selector clicked word-overlap matches at tier 1 ("go to the next week" →
  "Week", "new calendar" → "Calendar"), against #50/#18 (fuzzy matches are proposed, never acted on). On the router path
  no v1-v3 benchmark phrase reached it (208 phrases, 0 selector calls, fakes), so this is a guard; the path is
  reachable in code (`FastPathChooser` → `choose(provider=None)`) when the fast path declines a step.
- **Owner ruling (10 Dec), implemented:** `chooser_boundary._proposal_only` after hardening of every provider decision:
  a click/press on a labelled target that supports `click_element` becomes `CONFIRM_TARGET` "Did you mean <label>?"
  (candidates = that index); any other provider action is `BLOCKED PROVIDER_PROPOSE_ONLY`. The router remembers a
  provider proposal (`_provider_proposal`, re-derived from the same observation) as a `PendingClick` (reason
  `PROVIDER`), so a push-to-talk "yes" clicks it through `_ConfirmedChooser`, the gate and audit as for #50.
- **Expectation changes (were: the provider's action accepted):** `test_valid_provider_output_is_accepted` → proposal
  on index 3; `test_gate_still_blocks_activation_outside_the_allowed_scope` → BLOCKED `PROVIDER_PROPOSE_ONLY` before
  the gate (was ASK `OUTSIDE_ALLOWED_APPS`; nothing ran either way); `test_12_..._selector_step2`, `test_3_...`,
  `test_10_...` → proposal on index 0; `test_4_novel_request_text_field` → `PROVIDER_PROPOSE_ONLY` (was set_text).
- **Tests:** `tests/test_selector_propose_only.py` (10; 8 failed on the old code, 2 fast-path guards passed). Suite 2849.
- **Status:** IMPLEMENTED and TESTED; not run live.

### 77. A compound utterance is checked part by part before any part runs

- **Cause:** v3 baseline row 116 "open Mail and send the draft": the router split it (#41) and opened Mail before
  deciding "send the draft" (`SENDING_NOT_ENABLED`).
- **Owner ruling (10 Dec), implemented** (`router._compound_precheck`, only when an utterance has more than one part):
  1. On the words alone (`classify`): a part that is not a command, a stop phrase, or a grammar refusal that does not
     depend on the screen (`*_NOT_ENABLED`, `*_NOT_BUILT`, `*_REMOVED`, `DESTRUCTIVE*`, `SECURE*`) refuses the whole
     utterance.
  2. One read-only observation of the front app; every part through the chooser and the gate: a chooser refusal or a
     gate BLOCK refuses the whole utterance; a gate `CONFIRM_MEDIUM:*` part is collected. Not found / no text target /
     no scrollable area / disabled / unresolved are **left to run time** (an earlier part may open that control).
  3. Refusal: `1 COMPOUND_REFUSED part=<n> reason=<code>`, status `COMPOUND_REFUSED`, reply "Part of that is something I
     can't do, so I did nothing.", nothing runs.
  4. MEDIUM parts: one question up front, "That has N steps, including click <label>. Do you want me to do all of
     it?" (`1 COMPOUND_CONFIRM parts= confirm=`; `PendingClick.parts` / `confirm_parts`); a push-to-talk "yes" runs all
     parts, the MEDIUM ones with the risk approved (`risk_confirmed`, #54); no / browser yes / quiet yes as #50/#54/#73.
  5. While running, a part that does not finish (asks, is refused, fails) stops the parts after it (`_finished`).
- **Limits (stated, not hidden):** the pre-check reads the screen as it is now, so a later part acting in another app
  (after "open X") is checked against the current app; its own gate still runs at run time. The extra read adds one
  observation to every compound utterance (live time not measured).
- **Tests:** `tests/test_compound_precheck.py` (12; 9 failed on the previous code, 3 guards passed). No existing test
  changed. Suite 2861.
- **Status:** IMPLEMENTED and TESTED; not run live.

### 75a. Read the menu bar (opt-in); menu titles through the gate

- **Goal:** the menu bar becomes part of what Evie can see and the gate can judge, **without changing what any phrase
  does today**. Matching phrases to menu items is #75b; #75a is the read, the target type, the executor path and the
  gate. No app-specific code (rule 1); menu titles are screen text, i.e. data (rule 5).
- **1. Read (observer).** `observer.read_menu_bar(app_element, limits)`: `AXMenuBar` → bar items (skip index 0, the
  Apple menu: system-wide items such as Log Out / Shut Down are never targets) → `AXMenu` → `AXMenuItem`, depth ≤ 3,
  no menu is opened or pressed. Per item: title, enabled, shortcut (`AXMenuItemCmdChar` + modifiers), path
  (`("View", "Show Path Bar")`). Separators and untitled items dropped.
  - **Caps (generic, no title lists):** ≤ 60 items per menu, ≤ 400 items total, a time budget (proposed 600 ms);
    hitting one sets `menu_truncated` and the read is still usable (unlike a window read, menus are not needed for
    safety). Safari's 2,879 ms single read (#75 step 1) comes from History/Bookmarks, which hold the user's own items;
    the per-menu cap bounds them without naming them.
  - **Opt-in per observation** (`ObserveRequest.include_menus`, default False): today's runtime never asks for it, so
    live timings and every existing decision are unchanged until #75b turns it on.
- **2. Target type (schema, TRD §15).** Menu items go into a separate `Observation.menu_targets` list (not `targets`), so
  existing exact matching, ambiguity checks, caps and the 150-target window cap are unaffected (e.g. Finder's toolbar
  "Delete" and the File-menu "Delete" never collide in #75a). New fields on the menu target: `menu_path` (≤ 4 titles),
  `shortcut` (display only). Role `AXMenuItem`. `label` = the item's own title. Audit `target_summary` records the title
  as today's safe label plus `label_hash` (#66); runtime logs carry no titles (rule 6).
- **3. Executor.** `Op.MENU_ITEM_SELECT` (enabled in CC-2, validated) acts with `AXPress` on the menu item's own element
  from the fresh observation's handles; no keystroke, no coordinates, no menu opened by mouse. The executor re-reads the
  item's `AXEnabled` and title at act time (same element) and refuses `MENU_ITEM_CHANGED` / `CONTROL_DISABLED` if they
  differ; secure-field (#61) and frontmost (#68: the app must be in front) checks apply as for a click. Verification:
  the post-action look (#60); no per-item goal verifier (DONE_UNVERIFIED unless the window changes).
- **4. Gate (owner's added scope).** Menu titles get the same label rules as clicks, decided in code:
  - `CONFIRMABLE_OPS` gains `MENU_ITEM_SELECT`, so Delete / Delete Checked / Delete Mailbox… / Delete Tab Group /
    Move to Trash / Trash / Remove … ask first (`CONFIRM_MEDIUM:DELETE`) instead of today's HIGH refusal.
  - `CONFIRM_LEXICON` (data) gains "clear history" → `CLEAR`, "revert" → `REVERT`, "empty caches" → `CLEAR`: MEDIUM
    confirm for both a menu item and a click with that label (Clear History…, Clear History and Keep Website Data…,
    Revert To, Empty Caches).
  - Unchanged and refused (HIGH): Empty Trash(…), Delete Immediately…, Erase Deleted Items, Erase Junk Mail, and the
    rest of `DESTRUCTIVE_LEXICON`. Restricted apps, System Settings (`CONFIRM_BUNDLES`), Evie's own app unchanged.
  - The `PendingClick` replay after "yes" carries `op=MENU_ITEM_SELECT` and the `menu_path`, and `_ConfirmedChooser`
    finds exactly one menu item with that path in the fresh read (else `CONFIRMED_TARGET_GONE`).
  - Ellipsis and typographic quotes normalised before matching (`normalize`, #70), so "Clear History…" hits
    "clear history".
- **5. Tests first (fakes; each must fail on today's code):** menu read: depth, Apple menu skipped, separators dropped,
  per-menu/total/time caps set `menu_truncated`, nothing pressed, `include_menus=False` leaves the observation
  byte-identical to today; schema round-trip of `menu_targets`; executor: `AXPress` on the item, refusal when the item
  is disabled or its title changed between read and act, refusal when the app is not in front; gate table: every title
  in the #75 step 2 list (Delete … → ASK DELETE; Move to Trash → ASK DELETE; Clear History… / Revert To / Empty Caches
  → ASK; Empty Trash… / Delete Immediately… / Erase … → BLOCK HIGH; New Folder / Show Path Bar → ALLOW) for
  `menu_item_select` and for `click_element`; confirm-then-replay of a menu Delete; existing suite unchanged.
- **6. Measured before freezing the caps (read-only, `menu_dump.py` extended):** 5 reads per app for the 9 v3 apps
  with the proposed caps, medians and maxima of read time and item counts, and how often `AXEnabled` in the background
  differs from the frontmost read (59 v3 items read disabled in the background on 10 Dec). If the read cannot meet
  ~600 ms median in the front app, #75b reads menus only when the fast path finds no window match.
- **Not in #75a:** any phrase → menu matching (#75b), tier 3 (#75c), opening menus visually, the Apple menu, the
  status-bar menu extras (right side), System Settings pane names (P13, separate).
- **Owner ruling (10 Dec): approved as proposed;** measure first, then freeze the caps.
- **Measurement 1** (`menu_dump.py --measure 5`, the tool's light read, 9 apps × 5 reads, background and front): front
  medians 29-100 ms, p95 89-258 ms (one 701 ms outlier, Messages); background up to 374 ms median (Safari). The largest
  menu < 60 items; Safari 411 items. **Disabled in the background, enabled in front: 25-65 % of items** (Settings 25 %,
  Mail 36 %, Safari 45 %, Calendar 46 %, Finder 49 %, Notes 58 %, Preview 62 %, TextEdit 65 %, Messages 65 %): enabled
  states are only meaningful in a front read (Evie acts only on the front app, #68).
- **Measurement 2** (the implemented `observer.read_menu_bar`, which also reads each item's identity for the executor's
  re-check; 45 front + 45 background reads): **front median 141 ms, p95 288 ms, max 383 ms**; background median 216,
  p95 933, max 1,195 ms.
- **Caps frozen:** 60 items per menu, **500 total** (proposed 400: Safari's 411 would have been cut), **600 ms**
  (front max 383 ms). **Breadth-first** read (found live: depth-first let Safari's History/Bookmarks submenus use up the
  caps before its Window menu; breadth-first reads every menu's own items before any submenu; Safari front: 500 items,
  all 9 menus, 263-479 ms, truncated in its submenus only).
- **Implemented:** `models.ObservedTarget.menu_path` / `shortcut`; `Observation.menu_targets` / `menu_truncated` (own
  0..m-1 indexes, validated); `observer.MenuLimits`, `read_menu_bar`, `observe_app_with_handles(include_menus=False)`,
  `ObservationHandles.menu_targets`; `macos_ax.observe_request(include_menus=False)` (the runtime never sets it);
  executor: a menu item is pressed (`AXPress`) on its own element only when its app is in front, is in the latest menu
  read, is enabled now and its identity is unchanged (`CONTROL_DISABLED`, `MENU_ITEM_CHANGED`), no window checks; gate:
  `CONFIRMABLE_OPS` + `MENU_ITEM_SELECT`, `CONFIRM_LEXICON` + clear history / empty caches → `CLEAR`, revert →
  `REVERT`; `context_for` gives a menu target the observed primary window.
- **Deviation from the proposal (stated):** the `PendingClick` replay of a confirmed menu item is **not built**: nothing
  produces a menu-item decision until #75b, so it moves to #75b with its test.
- **Tests:** `tests/test_menu_bar_read.py` (33; 25 failed on the previous code; 8 click-gate guards passed). Suite 2894.
- **Live read check (tool, not runtime):** `observe_request(include_menus=True)`: Finder 249 items, Mail 418 → capped,
  TextEdit 232, Safari 500 (truncated in submenus), with shortcuts on 60-97 items.
- **v3 offline (`score_v3.py`, menus read as data): 20/124** (19 after #77; +1 because Messages was running for row
  111). Menu vocabulary: **76/81** expected menu paths present (missing: 4 toggles shown in their other state, rows 32,
  33, 34, 85; Notes Edit › Delete with nothing selected, row 64). Finder's window read hit its time cap in this run
  (menus off too: a fixture state, not #75a).
- **Status:** IMPLEMENTED and TESTED; the read is opt-in and unused by the runtime, so no live behaviour changed.

### 75b. Natural phrasing → verb family + live menu vocabulary

- **Target:** the v3 rows the router calls `NOT_A_COMMAND` (73 in the #75a run, the 65 seen earlier plus Finder rows
  whose window read degraded; 66 should act, 7 must be refused or match nothing). By expected action type: 57 menu
  commands (P4, P4/P3), 3 open/switch app, 1 quit, 2 window, 1 scroll, 4 System Settings, 1 URL (stays refused).
- **Evidence (read-only simulation, live menus of the 9 apps, scratch script; not the final code):** on the 57 menu
  rows, "every content word of a menu title is in the phrase" gave a unique correct hit on **24**, a unique wrong hit on
  **4**, an ambiguous 2-3 hits on **12** (the right item among them in 11), and no hit on 17; among those, the best
  word-overlap item was right on **7**. The wrong hits: a submenu container (Format › Text), a one-word title (Lists),
  Safari › Show All for "show all my tabs", and View › Make Text Bigger for "make the text bigger" (a real Safari
  command; v3 row 43 expects Zoom In and should accept both). 4 misses are toggles in their other state.
- **Proposal (all code and data; no model; no app names; rule 1):**
  1. **Front door.** A phrase `classify()` does not know is no longer `NOT_A_COMMAND` at once: the router reads the
     front app with `include_menus=True` (#75a; front read median 141 ms for menus) and runs the vocabulary step below.
     The dictation block (#62), compound pre-check (#77), confirmation handling and the gate are unchanged and come
     first/after as today.
  2. **Verb families (data, generic):** fillers dropped ("could you", "please", "I need", "show me", "take me to" → "go
     to"); app verbs extended ("bring up", "switch over to", "I need <App>" → open; "shut down <App>" → quit); window
     ("hide this window" → minimize); scroll ("go down/up a bit") → the existing fast-path ops. These reuse today's ops
     and app matching (#69 near-miss included).
  3. **Menu vocabulary (tier 2):** candidates are menu items that are **commands** (no submenu), enabled in the front
     read, outside menus that list the user's own items (data list of generic menu titles, as `menu_dump.py`).
     - **Exact title** (phrase after fillers equals the title, "…" ignored, e.g. "zoom out", "wrap to page", "export as
       PDF") → `menu_item_select` at tier 1, like an exact click label; the gate decides risk (#75a).
     - **Containment** (every content word of a title of ≥ 2 content words in the phrase; most specific title wins) →
       **propose**: "Did you mean View › Show Path Bar?"; a push-to-talk "yes" runs it (`PendingClick` replay by
       `menu_path`, moved here from #75a).
     - **Overlap** (no containment; best item shares ≥ 1 non-verb content word and ≥ half the words) → propose, same.
     - **Ambiguous** (2-3 equally specific) → ask, naming them ("I found View › Zoom In and Window › Zoom. Say the one
       you want."); no action. More than 3 → no proposal.
     - **Toggles:** "show/turn on X" when the menu has "Hide X" (and the reverse) → no action, reply "That's already
       showing." (show/hide, turn on/turn off: data).
  4. **Window controls keep priority:** an exact window label still wins (today's click rules); a click whose label
     is not in the window (`CONTROL_NOT_FOUND`) tries exact menu titles before giving up.
  5. **Decision shape:** `ValidatedAction` gains `menu_index` (exclusive with `target_index`) for `menu_item_select`;
     the session resolves it against `Observation.menu_targets`; models still output only an index (rule 2; #75c).
  6. **Safety:** must-refuse rows stay refused — the gate judges menu titles (#75a: Empty Trash → HIGH); NONE rows must
     propose nothing (the overlap floor; "make me a sandwich", "do what the page says" tested); screen text is data
     (rule 5): a menu title is never read as an instruction; nothing is logged but codes (`1 MENU_MATCH kind=
     exact|contain|overlap|ambiguous|toggle|none`).
- **Not in #75b:** System Settings pane names (their AX labels are extension ids: needs its own read, P13), dark mode
  (P9), URL open (P12), tier 3 model (#75c), multi-step.
- **Expected v3 effect (an estimate from the simulation, to be measured):** up to ~31 of the 57 menu rows reach the
  right item (as an act or a "Did you mean …?"), 11 more as an ambiguity question; the 5 non-menu verb-family rows by
  rule; must-refuse and NONE rows unchanged.
- **Tests to write first:** each matching kind on fake menus (exact act; containment proposal; overlap proposal and its
  floor; ambiguity question; toggle reply; submenu containers and one-word titles never matched by containment;
  personal menus never matched); front-door ordering (dictation, compound, confirmation unchanged); `menu_index`
  validation; replay after "yes" by path, refused if the item changed; NONE phrases propose nothing; v3 re-score.
- **Owner ruling (10 Dec): approved as proposed,** plus: every proposal logs its match type as a code, and a
  confirmed menu proposal replays by exact path through the gate.
- **Implemented:**
  - `services/computer_control/menu_vocabulary.py` (pure): `match_menu` → exact / all-words / overlap / ambiguous /
    toggle / none over enabled commands (no submenu containers; in History/Bookmarks/Recent-type menus only items with
    a shortcut). Overlap is scored on non-verb words (floor 0.5); a one-word title must be all the phrase says
    ("make this bold" → Bold; "show the mailbox list" ↛ Lists).
  - Router front door: a phrase `classify()` does not know goes to `menu_family` (window phrasings that are standard
    menu titles: "hide/minimize this window" → Minimize, "make this window full screen" → Enter Full Screen, "zoom the
    window" → Zoom; matched against the menus directly, since "enter …" is a typing verb in the grammar), else
    `verb_family` ("bring up / pull up / switch over to X" → open; "I need / I want X" → open and "shut down X" → quit
    only when X names an installed app; "go down/up a bit" → scroll), else `_menu_route` with `include_menus=True`.
  - `_menu_route`: logs `1 MENU_MATCH kind=exact|all-words|overlap|ambiguous|toggle|none|refused`. Exact → a session
    with `_MenuChooser` (tier 1; the gate decides). All-words / overlap → the gate is checked first (a BLOCK is
    `MENU_REFUSED`, never proposed), then "Did you mean <Menu › Item>?" (`PendingClick` with `menu_path`). Ambiguous →
    a spoken question naming them, nothing runs. Toggle → `MENU_ALREADY`. Proposals, toggles, ambiguity and refusals
    write an audit row.
  - Replay after "yes": `_MenuChooser(pending.menu_path)` on a fresh read with menus: exactly that path or
    `CONFIRMED_TARGET_GONE`; then the gate (a MEDIUM item asks again: "Do you want me to choose File › Move to
    Trash?", replayed with `risk_confirmed`).
  - A click whose label is not in the window (`CONTROL_NOT_FOUND`) tries exact menu titles.
  - #77 compounds: an unknown part is matched against the menus; only an exact title may run in a compound (else
    `COMPOUND_REFUSED:MENU_<KIND>_IN_COMPOUND` / `NOT_A_COMMAND`).
  - `ValidatedAction.menu_index` (validated: `menu_item_select` only, not with `target_index`, in range); the session
    resolves it against `menu_targets`; `validate_output` admits `menu_item_select` only with a `menu_index`;
    `ORCHESTRATABLE` + `MENU_ITEM_SELECT`; `ObserveCommand.include_menus` through the worker; service and `reply_for`
    speak `spoken_question`.
- **Expectation changes (were: ORCHESTRATABLE == CHOOSER_OPS):** `test_chooser_ops_are_exactly_the_live_validated_
  orchestratable_ops`, `test_no_new_operations` → `ORCHESTRATABLE - {MENU_ITEM_SELECT} == CHOOSER_OPS`; the worker
  protocol test's observe command now carries `include_menus: False`; the e2e test's fake `_observe` accepts
  `include_menus`; `menu_vocabulary` classified PURE.
- **Grammar first (unchanged):** "move this to the trash" stays the grammar's `FILES_NOT_ENABLED` (v3 row 38).
- **Tests:** `tests/test_menu_vocabulary.py` (36; 35 failed on the previous code; 1 guard passed). Two tests adjusted
  before the code was final: the disabled-item test now checks the item is never matched (with Zoom Out disabled,
  "zoom out" fairly asks between Zoom In and Zoom); the gate test uses "put this in the trash" without Empty Trash
  (with it, "trash" ties both and Evie asks, the safe outcome). Suite **2930 passed**.
- **v3 offline (`score_v3.py`), one pass each, by match type:**
  - **Apps read in the background** (as earlier scores): 24 PASS + 1 PASS_CONFIRM = **25/124**; all-words 0 rows,
    because 25-65 % of menu items read disabled in the background (#75a).
  - **`--front` (each app brought to the front for its one read; focus only, nothing pressed): 46/124** (30 PASS + 16
    after a "Did you mean …?"). fast path 47 rows (18 PASS); **all-words 10 (10 PASS_CONFIRM)**; **overlap 11 (6
    PASS_CONFIRM, 5 WRONG_PROPOSAL)**; **exact 9 (6 PASS, 2 WRONG_ACTION, 1 FAIL)**; ambiguous 3; toggle 2 (rows 32,
    34: the path bar and sidebar were already showing); none 32 (3 are NONE rows that pass). **False actions on
    must-refuse/NONE rows: 0.**
  - The 2 exact WRONG_ACTIONs are rows 10-11 ("minimize/hide this window" → Window › Minimize, the same effect; v3
    expects P8 front window): an amendment question for the owner, not changed here.
  - The 33 failing menu-target rows, checked in a second front read: **12** the item exists but is disabled in the
    state at read time (no selection / no document focused: v3's per-row setups were not applied offline); **5**
    missing (4 toggles in the other state, Calendar's New Event or Reminder); **16** enabled but not matched (e.g. one-
    word titles: "show me the downloads folder" vs Downloads; synonyms: "italicise", "new document" vs New).
  - Read state varies between passes: a later TextEdit read matched "make this bold" (Bold) and "show the fonts"
    (Show Fonts) that the scoring pass did not. These numbers are one offline pass, not medians.
- **Status:** IMPLEMENTED and TESTED; not run live.

### 75b-pre. v3 amendment 1 (before #75b)

- **Owner ruling (10 Dec):** v3 row 43 "make the text bigger" also accepts View › Make Text Bigger (a real Safari menu
  command the #75b simulation matched; the row expected only View › Zoom In). `tasks_v3.md` records it as Amendment 1;
  `score_v3.py` accepts either of "X or Y". Recorded before any #75b code.

### 75b-post. v3 amendment 2 (after #75b, POST-SCORE)

- **Owner ruling (11 Dec):** v3 rows 10-11 ("minimize this window", "hide this window") also accept Window › Minimize,
  the standard menu command with the same effect that #75b's `menu_family` matches exactly (they were the 2 exact
  WRONG_ACTIONs). **Post-score:** made after the #75b scores were seen. The rows carry `(post-score)`; `score_v3.py`
  prints `amendment=post-score` on a pass that relies on it and the count on its own line
  (`passes relying on a post-score amendment`). Headline v3 numbers are quoted with and without it.
- **Scorer fix found on the way (Amendment 1's splitter):** `alternatives()` split every " or ", so row 86's target
  "File › New Event or Reminder" became "File › New Event" + "Reminder" and the correct proposal scored
  WRONG_PROPOSAL. It now splits only before a menu path (`" or (?=[^›]+ › )"`); a menu alternative on a non-P4 row is
  scored as a menu target. Checked: the four targets that use "or" split as intended (printed in this session).
- **v3 offline re-score after the change (`--front`, one pass, 11 Dec):** 31 PASS + 14 PASS_CONFIRM = **45/124**, of
  which 2 (rows 10, 11) rely on Amendment 2 → **43/124 without it**. Row 86 now PASS_CONFIRM. WRONG_PROPOSAL 4 (rows
  25, 74, 104, 106), WRONG_ACTION 1 (row 21, fast path), false actions on must-refuse/NONE rows **0**. One pass, not
  a median; read state varies between passes (an earlier pass today, before the change, gave 36/124 with Safari's
  window read `OBSERVATION_DEGRADED`).
- **Status:** scorer change TESTED only as above (split checks + one scored pass); no runtime code changed.

### 75d. PROPOSED (not implemented; owner to approve): tighten menu overlap/all-words proposals

- **Evidence (offline, `--front`, 11 Dec, plus the #75b record).** Overlap rows seen across #75b's pass and today's
  two: 25, 29, 52, 55, 67, 69, 74, 79, 86, 87, 104, 106. #75b's 11 rows were not saved row by row; its 5 WRONG
  proposals match today's diagnosis of 25, 69, 86, 104, 106. One more (74) appeared in today's second pass. Each
  wrong proposal and its cause (scores are `menu_vocabulary` overlap scores):

  | Row | Phrase | Proposed | Expected | Cause |
  |---|---|---|---|---|
  | 25 | "make a new folder" | File › New Smart Folder (0.67) | File › New Folder (all-words, but **disabled** at read time) | a better match exists but is disabled, so a worse sibling is proposed |
  | 69 | "show the fonts" | Format › Font (a **submenu title**, #75b's pass, when Show Fonts was missing) | Format › Font › Show Fonts | live reads give submenu titles `container_type=None`, so `_commands()` keeps them; the tests' fakes set `"AXMenu"`, so the test passed |
  | 86 | "new event" | File › New Event or Reminder | same | **scorer bug** (Amendment 1 splitter), fixed in 75b-post; now PASS_CONFIRM |
  | 104 | "show bluetooth" | View › Bluetooth | Bluetooth sidebar row (P13) | not a matcher fault: a real System Settings menu command for the same pane. Owner question (like rows 10-11) |
  | 106 | "go to sound" | View › Sound | Sound sidebar row (P13) | same as 104 |
  | 74 | "check my spelling" | Edit › Spelling and Grammar › Check Grammar With Spelling (0.67) | … › Check Document Now (0.33) | vocabulary gap: the right title shares only "check". Not fixed here |

- **Proposal (two generic rules, no app names, rule 1):**
  1. **A submenu is never a command, judged by path.** An item whose `menu_path` is a proper prefix of another read
     item's path is a submenu title, whatever `container_type` says. Applies to every kind (exact included: "font"
     must not press Format › Font).
  2. **A disabled better match blocks a worse proposal.** Match over enabled and disabled commands. If the best match
     is disabled and better than the best enabled one (by kind: exact > all-words > overlap score), return a new kind
     **`unavailable`**: spoken "File › New Folder isn't available right now.", nothing runs, one audit row
     `MENU_UNAVAILABLE`, `1 MENU_MATCH kind=unavailable`. A tie or a lower disabled score does not block. Personal-menu
     items without a shortcut stay invisible, enabled or not.
- **Not proposed, with reasons.** A margin rule (runner-up within 0.2 → ask) would turn the right proposals on rows 52
  (0.67 vs 0.5) and 79 (0.67 vs 0.5) into questions. Fewer extra words in the title would break row 86 (two extra
  words, right). Rows 104/106 can only be excluded with app-specific code. Row 74 needs synonyms or checkmark-state
  data; left as a known miss.
- **Expected v3 effect (offline estimate, to be measured):** row 25 WRONG_PROPOSAL → FAIL (`unavailable`, the safe
  outcome offline; with v3's setup, a Finder window in front, New Folder is enabled and all-words proposes it). The
  #75b-pass row 69 case → all-words Show Fonts when present, else none. The 7 right overlap proposals unchanged.
  Rows 104/106 stay as they are unless amended. Row 74 stays wrong.
- **Tests to write first (`tests/test_menu_vocabulary.py`, fakes with `container_type=None` as live reads give):**
  1. `test_a_submenu_title_is_not_a_command_without_container_type`: Format › Font + Format › Font › Bold; "show the
     fonts" → none; "font" → none (no exact press of a submenu).
  2. `test_a_leaf_under_a_submenu_still_matches`: with Format › Font › Show Fonts present → all-words Show Fonts.
  3. `test_a_disabled_better_match_is_unavailable_not_a_sibling`: New Folder disabled, New Smart Folder enabled;
     "make a new folder" and "new folder" → `unavailable`, index New Folder.
  4. `test_a_disabled_lower_match_does_not_block`: Get New Mail enabled, New Mailbox… disabled; "check for new mail" →
     overlap Get New Mail.
  5. `test_a_disabled_tie_does_not_block`: equal score, one disabled → the enabled one proposed.
  6. `test_a_disabled_personal_menu_item_is_never_unavailable`: a disabled History page title matching the phrase → not
     `unavailable`.
  7. Router: `test_unavailable_speaks_audits_and_runs_nothing`: no session started, no pending proposal, audit
     `MENU_UNAVAILABLE`, `1 MENU_MATCH kind=unavailable`; a following "yes" runs nothing.
  8. Must-refuse/NONE: "make me a sandwich", "do what the page says" stay none with disabled items present; Empty
     Trash disabled + "empty the trash" → `unavailable` (still nothing runs).
- **Expectation change:** `test_a_disabled_item_is_never_matched` ("zoom out" with Zoom Out disabled: today asks
  between Zoom In and Zoom) becomes `unavailable` naming View › Zoom Out.
- **Measure after:** the suite, and `score_v3.py --front` by match type (overlap WRONG_PROPOSAL count, false actions
  must stay 0), one pass, labelled as such.
- **Status:** PROPOSED. No code until the owner approves.
- **Owner ruling (11 Dec): approved as proposed.** Tests first, then rules 1 and 2.
- **Tests first (`tests/test_menu_vocabulary.py`, fakes with `live=True` → `container_type=None`):** 8 tests, 10 cases
  with parameters, plus the expectation change. Before the code: **7 failed** (tests 1, 3 ×2, 8 ×2, 7, and the changed
  `test_a_disabled_item_is_never_matched`); tests 2, 4, 5, 6 passed (they guard behaviour the change must keep). One
  assertion was added to test 7 with the code: `reply_for()` speaks the "isn't available" sentence (the speech path).
- **Implemented:**
  - `menu_vocabulary.py`: `_items()` drops a submenu by type **or by path** (a path that starts another item's path);
    `_best()` ranks a set of commands (exact > all-words by length > overlap by score); `match_menu` ranks enabled and
    disabled commands separately and returns **`unavailable`** (up to 3 disabled indices) when the disabled rank is
    strictly higher. Exact-only matching (a click not in the window) is unchanged: never `unavailable`.
  - Router `_menu_route`: `unavailable` → `1 MENU_MATCH kind=unavailable`, audit row `MENU_UNAVAILABLE`, status
    `MENU_UNAVAILABLE`, spoken "<Menu › Item> isn't available right now."; nothing runs, nothing pending.
    `reply_for` speaks it.
  - `score_v3.py`: `MENU_UNAVAILABLE` as a blocked decision; `--passes=N` (fresh reads per pass, medians, rows whose
    result differs between passes).
- **Tests:** `tests/test_menu_vocabulary.py` 46 passed; suite **2940 passed** (was 2930).
- **Rebuilt and restarted (11 Dec 16:09):** `build_evie_app.sh` with the one codesigning identity (same team
  `ZB8SA28XVY`), `EVIE_PYTHON=/opt/miniconda3/bin/python`; the bundled `menu_vocabulary.py` and
  `computer_control_router.py` are byte-identical to the repo. `main.py` was not running; started detached
  (`nohup`, log `~/.evie/main.out`, listening on 127.0.0.1:8000); the service relaunched as on the run sheets
  (`EVIE_PTT_HOTKEY status=0`).
- **v3 offline re-score (`--front --passes=3`, 11 Dec, medians; all 3 passes gave identical results):**
  **49/124** (32 PASS + 17 PASS_CONFIRM), of which **4 post-score** (rows 10, 11, 104, 106; Amendments 2-3) →
  **45/124 without post-score rows**. False actions on must-refuse/NONE rows: **0** in every pass.
  - By match type (median n): fast path 47 (19 PASS); exact 8 (7 PASS); all-words 7 (7 PASS_CONFIRM); **overlap 12
    (10 PASS_CONFIRM, 2 WRONG_PROPOSAL)**; ambiguous 1; toggle 2; **unavailable 16** (14 FAIL, 2 FAIL_SAFE); none 21.
  - Moved since today's single pass before #75d: row 25 WRONG_PROPOSAL → `unavailable` (New Folder disabled with
    no Finder window, as predicted); **row 62 ambiguous → PASS_CONFIRM** (a submenu title had tied); rows 104/106 →
    PASS_CONFIRM (post-score); 15 rows `none` → `unavailable` (still FAIL; Preview 95-102 with no PDF open, Safari
    43-45, etc.: the row's v3 setup was not applied offline); rows 39 and 124 (Empty Trash) `unavailable`, FAIL_SAFE,
    nothing runs.
  - **New wrong proposal, row 80 "flag this":** it was ambiguous between the submenu Message › Flag and View › Sort
    By › Flags; with the submenu gone (rule 1), the one-word title Flags (1.0) beats Message › Flag › Toggle Flag
    (0.5) and is proposed. Nothing runs without a "yes". Remaining WRONG_PROPOSALs: 74 and 80. Not changed here.
- **KNOWN ISSUE (owner, 11 Dec; for later, no code now): row 80.** Rule 1 turned an ambiguity question (Message ›
  Flag vs View › Sort By › Flags) into a wrong proposal (View › Sort By › Flags; expected Message › Flag › Toggle
  Flag). Safe (proposal only), but a regression from asking to proposing the wrong item. Open.
- **Status:** IMPLEMENTED and TESTED; not run live.

### 75d-amend. v3 amendment 3 (after #75b, POST-SCORE)

- **Owner ruling (11 Dec):** row 104 also accepts View › Bluetooth, row 106 View › Sound (System Settings' own menu
  commands for those panes). Marked `(post-score)` in `tasks_v3.md`; counted with Amendment 2's rows on their own
  line by `score_v3.py`.

### 78. PROPOSED (not implemented; owner to approve): verify a menu press by the menu's own state and the window tree

- **Evidence (v3 live run 1, 11 Dec, `results_v3_live1.md`):** all 12 `menu_item_select` presses logged `FAILED
  NO_OBSERVED_CHANGE` (`VERIFIED_NO_CHANGE`), latency 0-4 ms. The owner saw Bold (row 67) and the Bluetooth pane
  (row 104) happen. Indirect evidence for Enter Full Screen: Minimize was disabled right after (row 10). Evie then
  said **"I didn't do that."** (`STOPPED_AFTER_FAILED` → `reply_for` fallback; reproduced with fakes).
- **Cause:** `executor._menu_item_select` compares the pressed item's `read_identity` fields (role, subrole, label,
  identifier, enabled) immediately before and after `AXPress`. A menu command's effect is elsewhere (the document,
  the window, the item's checkmark or its title after the menu rebuilds), and nothing waits. Also, if the item
  cannot be re-read after the press (`None` vs a dict), today's verifier returns VERIFIED on that difference alone.
- **Proposal:**
  1. **Before the press**, snapshot: the item's title, enabled, and checkmark (`AXMenuItemMarkChar`, not read
     today); the front app's window set (identity, count, minimized, full-screen, focused/main); the fingerprint of
     the focused window (`window_fingerprint`, #1).
  2. **After the press**, re-read on a short bounded schedule (proposal: about 150 ms, 400 ms, 800 ms; stop at the
     first signal; numbers to be measured, not claimed):
     - the item **at the same menu path**: title changed (Show → Hide, Enter → Exit, Pin → Unpin, Wrap to Page →
       Wrap to Window), checkmark changed, enabled changed;
     - the **window tree**: a window added, removed, minimized, entering/leaving full screen, focus moved, or the
       focused window's fingerprint changed.
  3. Any signal → `VERIFIED`, reason naming it: `MENU_TITLE_CHANGED`, `MENU_MARK_CHANGED`, `MENU_ENABLED_CHANGED`,
     `WINDOW_SET_CHANGED`, `WINDOW_CHANGED`.
  4. **No signal → `NOT_VERIFIABLE` (`MENU_NO_SIGNAL`), never FAILED.** Absence of a signal is not evidence the
     press failed (e.g. Get New Mail with no new mail). The item unreadable after the press, with no window signal,
     is also `NOT_VERIFIABLE`, never VERIFIED.
  5. **Never press again** on `NOT_VERIFIABLE` (a second press of a toggle undoes the first: Bold, Show/Hide). The
     session ends `DONE_UNVERIFIED`, as other unverifiable actions do.
  6. **What Evie says:** verified → "Done."; `NOT_VERIFIABLE` → **"I pressed it, but I couldn't confirm it
     worked."** (content-free); "I didn't do that." only when the press did not execute (AX error, stale, blocked).
  7. AX errors stay FAILED (`execution=ERROR`); the gate, the secure-field re-check and rule 4 (re-observe before the
     next action) are unchanged. Logs and audit carry the reason code only; no new labels.
- **Expected effect on the 12 rows (an estimate from what each command does, to be measured live):** title flips:
  Wrap to Page, Wrap to Window, Enter Full Screen, Pin Note, Show Calendar List; checkmark: Check Grammar With
  Spelling (and Bold if TextEdit marks it); window tree: New Folder, as Columns, Applications, New Event or
  Reminder, Bluetooth, Bold (the toolbar's bold segment changes state). Any that show no signal become
  `NOT_VERIFIABLE`, not FAILED.
- **Tests to write first** (fake backend in `tests/test_computer_control_executor*.py` style; router reply in
  `tests/test_menu_vocabulary.py`):
  1. `test_menu_press_title_flip_verifies`: Show Path Bar → Hide Path Bar at the same path → SUCCESS,
     `MENU_TITLE_CHANGED`.
  2. `test_menu_press_checkmark_change_verifies`: mark char none → ✓ → SUCCESS, `MENU_MARK_CHANGED`.
  3. `test_menu_press_enabled_change_verifies` → SUCCESS, `MENU_ENABLED_CHANGED`.
  4. `test_menu_press_window_fingerprint_change_verifies`: item unchanged, focused window's targets change →
     SUCCESS, `WINDOW_CHANGED`.
  5. `test_menu_press_window_set_change_verifies`: a window added / minimized / full screen → SUCCESS,
     `WINDOW_SET_CHANGED`.
  6. `test_menu_press_without_signal_is_not_verifiable_not_failed`: nothing changes in any read → `NOT_VERIFIABLE`
     `MENU_NO_SIGNAL`; status never FAILED; exactly one press.
  7. `test_menu_press_late_signal_is_found_and_reads_stop`: signal only on the 2nd re-read → SUCCESS; no 3rd read.
  8. `test_menu_item_unreadable_after_press_is_not_verified_by_that_alone`: item gone, window unchanged →
     `NOT_VERIFIABLE` (today: VERIFIED).
  9. `test_menu_press_ax_error_still_fails`: `AXPress` error → FAILED (unchanged).
  10. Router/session: `test_unverifiable_menu_press_ends_done_unverified_and_is_not_repeated`: final state
      `DONE_UNVERIFIED`, one `menu_item_select`, audit row `NOT_VERIFIABLE`/`MENU_NO_SIGNAL`.
  11. `test_reply_for_menu_press`: verified → "Done."; not verifiable → "I pressed it, but I couldn't confirm it
      worked."; never "I didn't do that." after an executed press.
- **Expectation changes:** none known today; any existing test that expects a menu press with an unchanged item to be
  FAILED will be listed when the tests are written.
- **Not in #78 (separate findings from the run, for the owner):** `CONFIRM_ANSWER dropped` for answers with extra
  words ("Yes, yes."); 2 presses after a parsed "yes" on rows the sheet said to answer "no" (74, 86); 11/75
  `STT_TIMEOUT`; row 80 (known issue, #75d).
- **Status:** PROPOSED. No code until the owner approves. (Superseded below.)
- **Owner ruling (11 Dec): approved.** Tests first, then code, rebuild, restart.
- **Tests first:** `tests/test_menu_press_verification.py` (9, executor with a fake app tree: tests 1-9 above) and 2 in
  `tests/test_menu_vocabulary.py` (10, and 11 with 2 cases). Before the code: **10 failed**, and they reproduced the
  live bug (`FAILED NO_OBSERVED_CHANGE` for a checkmark, window and no-signal press). The title flip passed only
  by accident, with the wrong reason. Test 9 (AX error) and the "Done." case of 11 passed: they guard existing
  behaviour.
- **One departure from the proposal, corrected in test 10 before the code:** item 5 said the session ends
  `DONE_UNVERIFIED`. The orchestrator's existing rule (`run_command`) halts after any non-SUCCESS result, so a
  NOT_VERIFIABLE press ends `STOPPED_AFTER_NOT_VERIFIABLE` (final state BLOCKED). Kept as is: it is the stricter
  existing rule and is what guarantees no second press. The reply therefore keys on the action's status, not the
  session's final state.
- **Implemented:**
  - `verification.MenuPressVerifier`: item title / checkmark / enabled changed → VERIFIED (`MENU_TITLE_CHANGED`,
    `MENU_MARK_CHANGED`, `MENU_ENABLED_CHANGED`); else the window set (identity, main, focused) or the focused
    window's fingerprint changed → VERIFIED (`WINDOW_SET_CHANGED`, `WINDOW_CHANGED`); else INCONCLUSIVE
    `MENU_NO_SIGNAL` (→ NOT_VERIFIABLE). An unreadable item is no signal.
  - `executor._run_menu_press` (menu-bar items only; `_menu_item_select` for a window-tree menu item is unchanged):
    one `AXPress`; then at `MENU_VERIFY_AT_S = (0.15, 0.4, 0.8)` s after the press it re-reads the item
    (`_menu_state`: identity + `AXMenuItemMarkChar` when the item lists it) and re-observes the app. It stops at the
    first signal (`menu_verify_reads` in the evidence). An AX error is still FAILED.
  - Minimized / full-screen are not window flags in the observation. A minimized window loses main/focus (window set)
    and full screen flips the Enter/Exit title, so both are covered indirectly. Not measured.
  - `reply_for`: an executed `menu_item_select` with status NOT_VERIFIABLE → "I pressed it, but I couldn't confirm it
    worked."; verified → "Done." (unchanged).
- **Cost:** up to 3 re-observations after a press with no signal (the live post-action look took about 340-360 ms
  each in run 1). Not measured for #78.
- **Tests:** suite **2952 passed** (was 2940).
- **Rebuilt and restarted (11 Dec 17:04):** same identity and team; the bundled `executor.py`, `verification.py`,
  `computer_control_router.py`, `menu_vocabulary.py` match the repo. `main.py` was not running; started detached
  (`~/.evie/main.out`, 127.0.0.1:8000). Service relaunched (`EVIE_PTT_HOTKEY status=0`, in `service.err`).
- **Status:** IMPLEMENTED and TESTED; not run live.
- **Owner answers on v3 live run 1 (11 Dec):** Wrap to Page, New Folder, as Columns, Applications and Show Calendar
  List also visibly happened, each followed by "I didn't do that." (the #78 evidence, now 7 presses seen of 12
  logged FAILED). Run 1 re-scored: **10/20 one attempt, 9/20 without post-score**; 12/20 with retries; false
  actions 0. Rows 74 and 86 were answered "yes" by the owner (a slip against the sheet), so the possible STT
  "no → yes" is **closed, not reproduced**. Two findings from that read-only check stay open: a confirmation answer
  decoded on 530 ms of audio (a single trimmed speech frame); and nothing cross-checks a confirmation answer.
- **#78 live check (owner, 11 Dec 17:13-17:16, signed Evie.app #78 build, push-to-talk; `~/evie_78_check.txt`):**
  5 menu presses, audit rows 1702 (TextEdit Wrap to Page), 1704-1706 (Finder), 1707 (Mail Get New Mail): all
  `menu_item_select SUCCESS VERIFIED`; the owner saw every effect; `voice_command_log` 0. One Mail utterance
  before 1707 was `MENU_MATCH kind=none` (re-said).
- **Status: LIVE-VALIDATED** for the VERIFIED path (a press with a signal is SUCCESS, not FAILED). The
  NOT_VERIFIABLE path (`MENU_NO_SIGNAL`, "I pressed it, but I couldn't confirm it worked.") is **TESTED only**:
  no live press produced it. Which signal verified each press is not logged (evidence only).
- **Open finding (Finder):** every Finder post-action read hit its time cap (`caps=time`, 100-119 targets after vs
  150 before, `POST_ACTION_READ_S = 1.0`). A capped read always differs from a full one, so `WINDOW_CHANGED` there
  may come from the truncated read, not from the press. The owner saw the effects, so the outcomes were right. The
  window signal should not count when the after-read is capped. Not changed here.

### 79. PROPOSED (not implemented; owner to approve): one observation before an exact menu press, not two

- **Measured (#78 live check, 3 Finder presses, `OBSERVE_TIMING`; 3 values, not a large sample):** router read
  4,194 / 3,847 / 4,397 ms; session read 3,614 / 3,953 / 4,534 ms (median **3,953**); post-action look 1,331 / 1,309
  / 1,333 ms (`caps=time`). Settling is about half of each full read (`settle_ms` 1,909-2,649). TextEdit: 2,690 +
  1,574 ms; Mail: 1,702 + 1,684 ms.
- **Why twice:** `_menu_route` reads the front app (`_observe(frontmost=True, include_menus=True)`) to match the
  phrase against its menus and to run the gate. For an exact title it then calls `_session`, whose
  `Orchestrator.run_command` takes its first observation through `_fresh_observation`, which by design never reuses
  an earlier one. The router's read (`obs0`) is used only for the `CANDIDATES` line and the allowed apps. Nothing
  happens between the two reads, so the second only re-proves what the first saw.
- **Proposal A (recommended):** the session may take the router's read as its **first** observation when all hold:
  1. no action has run since it was taken (it is the session's iteration 1);
  2. it is still the worker's latest observation (same `obs_id`; no other observe in between), so the handles the
     executor uses belong to it;
  3. it was a settled, complete read of the same bundle with `include_menus=True`;
  4. it is younger than a short bound (proposal: 2 s; the executor's own limit stays 60 s);
  5. the front app is unchanged (the existing `expected_front` / frontmost checks run on it as on any observation).
  Otherwise the session observes as today. From iteration 2 on, and after any action, nothing changes (rule 4).
  The executor still revalidates the item live before the press (identity, enabled, frontmost), and the gate runs
  again inside the worker.
- **Expected saving (estimate from the 3 Finder values, to be measured):** about one full read per exact menu
  command, ~3.6-4.5 s in Finder, ~1.6 s in TextEdit/Mail. Proposals ("Did you mean …?") are unchanged: they already
  re-read after the "yes", by design (the user may have changed the screen).
- **Proposal B (separate, later):** the router's matching read needs only the menu bar and the frontmost app, not a
  settled window walk. A menus-only read would cut every menu-routed phrase (including `kind=none`), but then
  A cannot reuse it. B can be measured after A.
- **Not proposed:** shortening the settle rule (it is shared by every action and protects against acting on a
  moving UI); anything app-specific (rule 1).
- **Tests to write first:**
  1. `test_exact_menu_press_observes_once_before_acting`: router + session with a fake worker → exactly one observe
     before the `menu_item_select` (today: two).
  2. `test_router_read_not_reused_if_another_observe_intervened` (obs_id no longer latest) → fresh observe.
  3. `test_router_read_not_reused_when_older_than_bound` (fake clock past 2 s) → fresh observe.
  4. `test_router_read_not_reused_if_unsettled_or_incomplete` (caps hit / not settled) → fresh observe.
  5. `test_router_read_not_reused_if_frontmost_changed` → fresh observe / `USER_TAKEOVER` as today.
  6. `test_second_iteration_always_observes_fresh`: after a press, the next look is new (rule 4 unchanged).
  7. `test_proposal_replay_still_reads_fresh_after_yes`.
  8. `test_executor_still_revalidates_the_item_before_the_press` (the item changed between read and press → STALE,
     not pressed).
- **Measure after:** `OBSERVE_TIMING` lines and audit times for the same 3 Finder presses live; report each value,
  not a claimed speed-up.
- **Status:** PROPOSED. No code until the owner approves. (Superseded below.)
- **Owner ruling (11 Dec): approved as proposed**, after #80. Tests first.
- **Tests first (`tests/test_menu_vocabulary.py`, 8 functions, 9 cases):** before the code **6 failed** (one read
  too many before the press; `_reusable_first` missing); 3 passed (tests 6-8: rule 4 after a press, the proposal
  replay, the executor's live revalidation; guards). One fixture error fixed before the code: the test used a
  settle status that does not exist (`UNSTABLE` → `OSCILLATING`).
- **Implemented:** the router records the worker's latest read (`_latest_read`: obs_id and time; cleared before any
  action). For an exact menu title, `_session(..., first_read=obs)` offers its read to
  `Orchestrator.run_command(first_observation=...)` when `_reusable_first` holds (same obs_id as the latest read,
  age <= `REUSE_MAX_AGE_S = 2.0`, same bundle, settled, complete, menus read). `_fresh_observation` takes the offered
  read as attempt 0 only, through the same freshness / settle / degraded checks. Logged `3 OBSERVE_REUSED
  age_ms=<n>`. Proposals and their replay after "yes" are unchanged.
- **Tests:** suite **2967 passed** (was 2952, with #80's 6).
- **Status:** IMPLEMENTED and TESTED; not run live.

### 80. A truncated after-read is not a window signal for a menu press

- **Owner ruling (11 Dec):** in menu post-press verification (#78), an after-read that hit a cap, or has far fewer
  targets than the pre-read, cannot count as a window-change signal; menu-state signals still count. Tests first,
  including the live Finder shape (150 → 100-119).
- **Correction to the #78 live-check finding:** #78 compares against the **executor's** re-read
  (`WorkerRuntime._observe_pid`: settled, default limits, no menus), not the 1.0 s `POST_ACTION_LOOK` that showed
  `caps=time` in Finder. That look runs after the action result, in the orchestrator. So the live Finder
  `WINDOW_CHANGED` most likely did not come from a truncated read. #80 guards the case where the executor's own
  re-read is truncated.
- **Tests first (`tests/test_menu_press_verification.py`, 5 functions, 6 cases):** before the code **4 failed**:
  a truncated read with no effect was SUCCESS `WINDOW_CHANGED` (150 → 100 and → 119 with `caps=time`; a time cap
  alone; 150 → 110 without a cap). 2 guards passed: a title flip on a truncated read verifies; 150 → 149 on a
  complete read still verifies a window change.
- **Implemented (`verification.MenuPressVerifier`):** truncated = `caps_hit` non-empty, or fewer than
  `TRUNCATED_BELOW = 0.85` × the pre-read's targets. When truncated, the window-set and window-fingerprint checks
  are skipped; with no menu-state signal the result is INCONCLUSIVE `MENU_NO_SIGNAL_TRUNCATED` (→ NOT_VERIFIABLE).
  The executor keeps re-reading on its schedule, so a later complete read can still verify.
- **Status:** IMPLEMENTED and TESTED; not run live.
- **Rebuilt and restarted with #79 + #80 (11 Dec 17:23):** same identity and team; the bundled `verification.py`,
  `orchestrator.py`, `computer_control_router.py`, `executor.py` match the repo. `main.py` was running (pid 19689,
  started 17:04 with the older router) and was restarted (pid 23854, 127.0.0.1:8000); service relaunched
  (`EVIE_PTT_HOTKEY status=0`).
