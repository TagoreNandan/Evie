# Evie — Product Requirements Document (PRD)
*Revision 3 — FINAL for this build cycle. This supersedes Revision 2's voice-control section entirely. No further architectural pivots are planned; from here, changes should be implementation detail within this design, not redesigns of it.*

## 1. Vision
Evie is a personal, dashboard-first assistant that (a) monitors GitHub and Gmail for security exposure, and (b) lets the user operate their Mac entirely by voice, including inside arbitrary applications, through a Universal GUI Control Engine rather than per-application code. Taz (Pi Zero 2 W) is the physical embodiment, showing a live status indicator so the user always knows what Evie is doing.

## 2. The Architectural Correction (why Revision 3 exists)
Testing exposed a real pattern: application open/close/switch/quit works reliably; in-application control ("press 7," "click the camera button") does not. The team's own diagnosis, confirmed here, is correct: **the problem is not Calculator or Photo Booth — it is that the semantic-observation-to-action pipeline is not yet reliably connected for arbitrary UI elements.** The fix is a Universal GUI Control Engine: one generic pipeline that understands any accessible macOS UI, not a library of per-application handlers. See TRD for the full architecture.

**Hard rule, stated once and binding for the remainder of this build:** do not write application-specific code (`CalculatorController`, `PhotoBoothController`, `if app == "Finder"`, `if phrase == "press 7"`, etc.) for any reason. If an application doesn't work, the fix is in the universal observer, resolver, or capability engine — never a special case for that application.

## 3. Final Feature Set (locked)
| # | Feature | Status |
|---|---|---|
| 1 | GitHub monitoring (secret scanning, activity, webhooks) | Built, stable |
| 2 | Gmail monitoring (classification, Laya-assisted phishing) | Built, Laya integration + phishing/spam separation pending |
| 3 | Universal voice-driven GUI control (open, close, click, type, scroll, select, multi-step goals, on any accessible app) | Strong foundation exists (security, IPC, signed execution, planner, safety gate); universal semantic layer is the current work |
| 4 | Speaker verification gate before sensitive actions | Built |
| 5 | Taz (Pi Zero 2 W): wake-word start/stop, far-field mic, spoken replies, and a real-time status display (see Section 6) | Hardware in hand; software integration is the next hardware milestone |

Deferred, unchanged from Revision 2: DRS, personality/humor/RL layer, Taz-on-Pi-4 upgrade, multilingual voice (documented as a strong future research direction, not current scope).

## 4. Product Philosophy (unchanged, reconfirmed)
Dashboard first. Voice/chat second. Grounded answers. Incremental processing. Event-driven monitoring. Safe actions via Propose→Confirm→Execute, with speaker verification added for sensitive voice actions. Local-first. Cost-conscious intelligence. Structured presentation.

**New principle, added this revision:** *Natural language is open-ended; the set of things Evie can decide between at each step is always small and explicit.* This is the single idea that fixes both reliability (the model can't fail at something it was never asked to freely improvise) and speed/cost (choosing one of a short list is fast and cheap; writing free text is not). See TRD Section 3.

## 5. Why This Is Still Secure Cyberspace
Unchanged from the prompt-injection discussion: an agent that can click and type on a user's behalf is an attack surface. Evie's defense-in-depth — untrusted on-screen/email content never treated as instructions, a code-owned safety gate the model cannot override, speaker verification before sensitive actions, signed production execution, redacted audit logging — is the security contribution. The Universal GUI Control Engine doesn't change this; it makes the capability the defense is protecting more powerful, which makes the defense more necessary and more worth presenting, not less relevant.

## 6. Taz Status Indicator (new, this revision)
The user's real problem — issuing a command, waiting, and only then discovering via the dashboard that "I did nothing" happened — is a feedback-latency problem, not a capability problem. Fix: surface Evie's internal state live, in color, on the display Taz already has.
- **No new hardware required.** The 1.44" display already planned for Taz renders a full-screen color fill for the current state. This is a software change to what's already being built, not an additional component.
- States and colors are specified in the UI/UX document (Section 5) and map directly onto states the Goal Orchestrator already tracks internally (observe → plan → execute → verify) — this is surfacing existing internal state, not building new state tracking.

## 7. Success Criteria (Revision 3)
- A previously untested, ordinary native macOS application can have its buttons, checkboxes, text fields, and tabs operated by voice **without any new code being written for that application** (the Level 10 milestone from the team's own report — this is the real finish line, not any single app working).
- A synthetic, fake UI (not a real application) can be fully operated by voice — proving the engine, not a memorized app.
- "Press 7" in Calculator, "click the shutter button" in Photo Booth, and an equivalent action in an application never tested during development all succeed through the same code path.
- The Taz display changes color within the same interaction cycle as each internal state transition — the user is never left wondering if Evie is working.
- A prompt-injection test (malicious instruction embedded in on-screen/email content) is blocked and logged, not executed.

## 8. Explicitly Out of Scope (reconfirmed, unchanged)
Public multi-tenant deployment, social media integration, any "infallible answer" framing, unrestricted shell/AppleScript execution, multilingual voice (documented as future research), Taz running any part of the reasoning/execution pipeline itself (it is sensors + display + audio I/O only — see TRD Section 7).
