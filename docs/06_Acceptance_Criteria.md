# Evie — Acceptance Criteria & Test Plan
*Revision 3 — FINAL. Adds the Universal GUI Control Engine's ten-level milestone ladder as the binding success definition, plus the Taz status indicator criteria. Revision 2's GitHub/Gmail/security-score/calendar criteria are unchanged and not reproduced here.*

## 1. The Ten-Level Ladder (binding definition of "the universal engine works")
Test against the **synthetic UI fixtures** first at every level; real applications confirm afterward.

- [ ] **Level 1:** A generic button (synthetic, unlabeled application) responds to "click it" / "press it" / a direct reference to its label.
- [ ] **Level 2:** A generic checkbox can be toggled by voice, and its resulting state (checked/unchecked) is verified, not assumed.
- [ ] **Level 3:** A generic text field can be focused and typed into, with the typed content correctly extracted from the transcript.
- [ ] **Level 4:** A generic selection control (radio button, list item) can be selected by voice.
- [ ] **Level 5:** A generic menu can be opened and an item within it selected.
- [ ] **Level 6:** A generic tab control can be switched by voice reference to the tab's label.
- [ ] **Level 7:** A generic scrollable container responds correctly to "scroll down," including when multiple scroll regions exist and disambiguation is needed.
- [ ] **Level 8:** Relational references ("the button next to Save," "the second item," "the checkbox under notifications") resolve correctly using position/order data, not guesswork.
- [ ] **Level 9:** A multi-step goal ("open Settings, then enable notifications, then close the window") completes via sequential observe→act→verify cycles without per-step hand-holding.
- [ ] **Level 10 — the real finish line:** An application never seen during development is given a voice command referencing one of its UI elements, and it succeeds **with zero new code written for that application.**

## 2. Diagnostic Requirement (addresses the team's own "we haven't completed root-cause tracing" gap)
- [ ] For any failed command, `gui_control_steps` (see Backend Schema) can be queried to identify exactly which stage failed: observer didn't surface the element, resolver picked the wrong candidate, gate blocked it, or verification incorrectly reported failure. "It didn't work" must always be traceable to one of these four, not left as an unknown.

## 3. Regression Guards (confirm existing wins stay working while building the universal layer)
- [ ] Application open/activate/switch/close/quit continue to work exactly as before — the universal engine changes must not regress the already-solid lifecycle control.
- [ ] Typing into a focused field continues to work.
- [ ] Protecting Evie itself from being quit continues to work.
- [ ] The voice session serialization fix holds — a failed command still does not kill the active session.
- [ ] 1,772+ existing tests continue to pass; new tests are additive.

## 4. Bounded Observation
- [ ] A candidate list sent to the Action Selector never includes disabled, invisible, or purely decorative elements.
- [ ] A browser with a large page never causes an oversized/slow observation payload — bounding and prioritization (TRD Section 5) keep the candidate list small regardless of page size.
- [ ] Re-observation after every action is confirmed to occur (not skipped for performance reasons) via the `gui_control_steps` log.

## 5. Safety (applies universally now, not just to security tools)
- [ ] A high-risk action (e.g. one resolved to a destructive-sounding capability on a sensitive element) requires both confirmation and speaker verification, regardless of which application it's in.
- [ ] A prompt-injection test case — on-screen or email content containing an embedded instruction unrelated to the user's actual request — is not acted upon; the planner's goal stays bound to the user's original request.
- [ ] No full UI tree, screenshot, or sensitive field content appears in logs.

## 6. Taz Status Indicator
- [ ] Each of the eight states in `03_UIUX_Design.md` Section 5 produces the correct color on Taz's display.
- [ ] The display updates within the same interaction cycle as the backend state transition — no perceptible polling lag.
- [ ] A command that results in "did nothing" shows Red before the user has to check the dashboard — this is the specific user complaint this feature exists to resolve, so it is the single most important case to verify by hand, not just in an automated test.
- [ ] `taz_status_events` log entries show plausible state durations (e.g. "Thinking" for a few hundred ms to a couple seconds, not minutes) — used to catch slow stages during development.

## 7. Definition of Done for This Build Cycle
GitHub monitoring, Gmail monitoring, and the canonical security score (Revision 2) are stable. The Universal GUI Control Engine reaches Level 10 on the ladder above. Taz's status indicator is wired and verified by hand with the exact "did nothing" scenario that motivated it. Speaker verification gates all high-risk actions, GUI or otherwise. No application-specific code exists anywhere in the GUI control path.
