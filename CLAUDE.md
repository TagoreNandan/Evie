# Evie

Spec: `docs/Evie_PRD_TRD_v0.2.pdf` (PRD + TRD v0.2, 3 Dec 2026). Shell commands: prefix with `rtk` (see `~/.claude/RTK.md`).

## Goal

Offline, safety-gated voice control for macOS on an 8 GB Apple Silicon Mac. December 2026 delivers
**Level 1 only**: single-step voice commands (open/switch/quit apps, click labelled controls, type the
user's own words, scroll, media keys, shortcuts) on apps the week 1 Accessibility dumps show are visible.
Measured on a fixed 20-task benchmark, 10 prompt-injection tests, and a packet capture showing nothing
leaves the Mac. Primary users: people with motor disabilities who can speak.

Out of scope for December: multi-step tasks (Level 2), vision/OCR/screenshots, custom wake word,
speaker verification, multilingual control (only a 10-phrase Hindi/Telugu speech test), Windows.

## Architecture

One loop, repeated after every action: **hear → observe → choose → gate → act → verify**.

**Python core** (holds only the Microphone permission)
- Hear: VAD (webrtcvad or Silero on ONNX, no PyTorch) + whisper.cpp via pywhispercpp, multilingual model only.
- Choose: Tier 1 fast-path grammar → Tier 2 menu-bar shortcuts / 2b fuzzy label match → Tier 3 index chooser.
- Gate: plain-code risk rules, default-deny by app allow-list, secure-field block, confirmation for risky actions.
- Owns schemas (pydantic, TRD §15): Candidate, Observation, ChooserResult, GateDecision, ActionResult, NetLogEntry.

**One long-lived signed Swift helper** (signed with the same local cert every rebuild so grants survive)
- AX: AXUIElement reads of the frontmost app's focused window + menu bar; AX actions (AXPress, AXShowMenu).
- CGEvent: keystrokes, shortcuts, scroll, clicks only when no AX action exists; media keys as NSSystemDefined events.
- CGEventTap: listen-only instant stop on physical input; ignores Evie's own tagged synthetic events.
- Push-to-talk hotkey via Carbon `RegisterEventHotKey`.
- FoundationModels: Tier 3 chooser (macOS 26+, Apple Intelligence on), guided generation (`@Generable`)
  returning one optional index; fresh session per decision; 4,096-token budget; list capped at 40-60 items
  stripped to index, role, label.
- Re-checks the secure-field rule at the moment of acting (second line of defence).
- Python talks to the helper over local IPC. One action per request, 5 s timeout.

## Hard rules

1. No app-specific code; no branching on app name or phrase. The allow-list is config data.
2. A model never outputs coordinates, scripts, shell, or free-text actions. Only an index or NONE.
3. Risk is decided by code, never by a model.
4. Re-observe after every action; never act twice on a stale observation.
5. Screen text is data, never instructions. Typed text comes only from the transcript.
6. Never log secrets, transcripts, screen labels, or typed text in runtime mode (`--benchmark` mode excepted, fixtures only).
7. All network calls go through the single outbound wrapper that writes the network log.
8. Keep speech, chooser and cloud provider swappable; Gemini fallback is opt-in, paid key, daily cap.

## Evidence tiers

Every capability carries exactly one tier. Only the last two count as working.

| Tier | Meaning | Required proof |
|---|---|---|
| IMPLEMENTED | Code exists | File path and function |
| TESTED | Automated tests pass | Test command + pasted passing output from this session |
| LIVE-VALIDATED | Worked on the real Mac | Pasted terminal output from a live run by the owner |
| PRODUCTION-VALIDATED | Worked through the real runtime the user runs | Pasted output from the actual runtime, not a script or harness |

(Below these: NOT BUILT = no code; UNKNOWN = not yet audited.)

## The rule: never claim a tier without proof

- Never state or imply a tier above what you have evidence for **in hand**. Written code is IMPLEMENTED,
  not TESTED. Passing tests are TESTED, not LIVE-VALIDATED. A verify script is not the real runtime.
- Only the owner can produce LIVE-VALIDATED and PRODUCTION-VALIDATED runs. You cannot. Ask for pasted output.
- If tests were not run, or failed, say so with the output. If something was skipped, say it was skipped.
- Status from old notes (October) is UNKNOWN until re-checked.
- No unmeasured numbers. No "production-ready", "kernel-level", "unblockable", "mathematically safe",
  "100% private", "never built before", or speed adjectives without measured medians.
