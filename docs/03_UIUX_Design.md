# Evie — UI/UX Design Document
*Revision 3 — FINAL. Adds the Taz status indicator; dashboard-first and structured-chat sections from Revision 2 are unchanged and reconfirmed.*

## 1. Unchanged from Revision 2
Dashboard-first ("what's happening right now" with no question required), chat/voice as secondary exploratory interfaces, structured card/table/badge rendering instead of raw text blocks, voice framed around security incident response plus general commands, enrollment flow for speaker verification, accessibility/plain-language requirement for alert text. Refer to Revision 2 content for these — not reproduced here to avoid duplication/drift.

## 2. What Changes: Voice Is Now General-Purpose GUI Control, Not Just Incident Response
Revision 2 scoped voice narrowly to security actions plus a small allow-list. Revision 3 widens this: voice operates any accessible application's UI, per the Universal GUI Control Engine in the TRD. The security-incident-response commands ("revoke that key," "enable 2FA") are now a subset of the general capability, not a separate code path — they go through the same Observe→Plan→Act→Verify loop as "open Calculator" or "click Save," with their risk tier (Section 3 below) determining whether confirmation/speaker verification applies.

## 3. Risk-Tiered Confirmation (unchanged logic, now applied universally)
| Tier | Examples | UI behavior |
|---|---|---|
| Low | Open/switch app, scroll, click ordinary buttons, type into ordinary fields, navigate | Executes directly, status display shows Executing → Done |
| Medium | Create/save files, downloads, dev commands | Confirmation prompt shown before executing |
| High | Revoke a key, change 2FA, delete, send a message, credentials, shell | Confirmation prompt **and** speaker verification required before executing |

## 4. Live Transcript + Status, Shown Together on the Dashboard
While a voice session is active, the dashboard shows: the live transcript of what's being heard, the current internal state (Listening / Thinking / Executing / Verifying), and the result of the last completed action. This directly addresses the "I said something, waited, then had to check the dashboard and saw 'I did nothing'" problem — state is visible in real time, not only after the fact.

## 5. Taz Status Indicator (new)

| State | Color (full-screen fill on Taz's display) | Meaning |
|---|---|---|
| Idle | Off / dim white | No active session |
| Listening | Blue | Capturing speech |
| Thinking | Yellow, pulsing | Observer/Resolver/Action Selector running |
| Executing | Yellow, solid | Action dispatched to the signed worker |
| Verifying | Yellow, pulsing (distinct pulse rate from Thinking if feasible) | Re-observing to confirm the action worked |
| Done | Green, brief flash (~1s) then back to Idle or Listening if session continues | Verified success |
| Failed / did nothing | Red, brief flash (~1.5s, slightly longer than Done so it's not missed) | CANNOT_PROCEED or verification found no state change |
| Needs clarification | Orange | Planner returned ASK — Evie needs more info from the user |

- Implemented as a full-screen solid color fill on the existing 1.44" display — no new hardware, no additional wiring beyond what driving the display already requires.
- Driven by a push event from the backend's Goal Orchestrator (TRD Section 8) over the existing voice automation socket — the display should update within the same interaction cycle as the internal state change, not on a polling delay.
- This state machine is a direct visual mirror of the Observe→Plan→Act→Verify loop already implemented in the backend — building this is wiring existing internal state to a color, not inventing new logic.

## 6. Explicit Non-Requirements (reconfirmed)
No multi-user accounts, no mobile app this phase, no DRS/personality UI, no application-specific UI treatments (a "Calculator skin" or "Photo Booth skin" would contradict the universal-engine principle — the status indicator and transcript view look identical regardless of which application is being controlled).
