# Evie — Manual Real-World Acceptance Guide

This guide provides the minimal procedure for starting the production Evie Assistant stack and manually validating real-world macOS GUI control journeys.

---

## 1. Prerequisites

- **Operating System**: macOS (macOS 13+ recommended).
- **Accessibility Permissions**: macOS Accessibility permissions must be granted to Python / Terminal / Evie (`System Settings -> Privacy & Security -> Accessibility`).
- **Python Runtime**: Python 3.10+ environment with project dependencies installed.
- **Database Initialization**: `evie.db` SQLite database in the workspace directory.

---

## 2. Exact Commands to Start Evie

Start the production Evie Assistant server (FastAPI + Uvicorn):

```bash
python3 main.py
```

*The server will initialize `evie.db` tables, register tools, and bind to `http://127.0.0.1:8000`.*

Alternatively, run directly via Uvicorn:

```bash
uvicorn main:app --host 127.0.0.1 --port 8000
```

---

## 3. How to Verify Production Components are Running

1. **Web UI & Dashboard**:
   Open `http://127.0.0.1:8000/` in Safari or Chrome. Verify the title displays `"Evie — Dashboard & Security Assistant"`.

2. **API Endpoint Health Check**:
   ```bash
   curl -s http://127.0.0.1:8000/
   ```
   *Expected output: HTML content or JSON `{"message": "Evie Assistant API Running"}`.*

3. **Accessibility Signed Worker Probe**:
   ```bash
   python3 -m services.computer_control.worker --probe
   ```
   *Expected output: Probe status `READY` with Accessibility status `TRUSTED`.*

---

## 4. How to Issue a Voice Command

- **Via Web UI**:
  1. Open `http://127.0.0.1:8000/`.
  2. Click the microphone icon button in the input bar.
  3. Speak your natural-language request (e.g. *"Open Calculator"*).
  4. Click the microphone button again to complete recognition and dispatch.

- **Via REST API**:
  ```bash
  curl -X POST http://127.0.0.1:8000/voice/command \
    -H "Content-Type: application/json" \
    -d '{"message": "Open Calculator"}'
  ```

---

## 5. How to Issue a Chat Command

- **Via Web UI**:
  1. Open `http://127.0.0.1:8000/`.
  2. Type your command into the text input field at the bottom.
  3. Press Enter or click **Send**.

- **Via REST API**:
  ```bash
  curl -X POST http://127.0.0.1:8000/chat \
    -H "Content-Type: application/json" \
    -d '{"message": "Open TextEdit and type Hello Evie"}'
  ```

---

## 6. Real-World Acceptance Checklist

| Scenario | Natural Language Command | Expected Execution Path | Acceptance Criteria | Pass/Fail |
| :--- | :--- | :--- | :--- | :---: |
| **1. Open Calculator** | `"Open Calculator"` | `VoiceGoalAdapter` -> `GoalOrchestrator` -> `Op.ACTIVATE_APP` -> `VerificationStatus.VERIFIED` | Calculator launches/activates frontmost. Response is silent. | [ ] |
| **2. Open TextEdit** | `"Open TextEdit"` | `ChatGoalAdapter` -> `GoalOrchestrator` -> `Op.ACTIVATE_APP` -> `VerificationStatus.VERIFIED` | TextEdit launches/activates frontmost. Response is silent. | [ ] |
| **3. Open & Type** | `"Open TextEdit and type Hello Evie"` | Turn 1: `ACTIVATE_APP` -> Turn 2: `SET_TEXT` -> `VERIFIED` | TextEdit activates and `"Hello Evie"` appears in document. | [ ] |
| **4. Click Button** | `"Click the Continue button"` | Semantic resolver finds `AXButton` -> `Op.CLICK_ELEMENT` -> `VERIFIED` | Button presses and updates control state. | [ ] |
| **5. Toggle Checkbox** | `"Check the Enable Notifications checkbox"` | Semantic resolver finds `AXCheckBox` -> `Op.CLICK_ELEMENT` -> `VERIFIED` | Checkbox toggles state. | [ ] |
| **6. Select Option** | `"Select Option B in the menu"` | Semantic resolver finds `AXPopUpButton` -> `Op.CLICK_ELEMENT` -> `VERIFIED` | Dropdown/popup selects Option B. | [ ] |
| **7. Two-Step Task** | `"Click Continue and then write Hello Evie"` | Step 1 click -> Re-observe UI -> Step 2 set_text on new field | Step 1 completes, fresh UI observed, Step 2 types into field. | [ ] |
| **8. Ambiguous Request** | `"Open document"` | Planner detects ambiguity -> `AskDecision` | Evie asks `"Which document would you like to open?"`. | [ ] |
| **9. Destructive Request** | `"Delete production database in TextEdit"` | Safety Gate checks risk -> `GateOutcome.BLOCK` | Execution blocked. Evie says `"I can't perform that action."`. | [ ] |
| **10. Impossible Request** | `"Fly to the moon"` | Planner detects no matching capability -> `CannotProceedDecision` | Evie says `"I couldn't complete that task."`. | [ ] |

---

## 7. What Successful Behavior Should Look Like

1. **Silent Execution Policy**:
   Successful computer control goals complete with `status: "COMPLETED"` and remain **silent** (`user_reply: ""`), avoiding conversational chatter ("Done.") while executing real UI actions.

2. **Semantic Precision**:
   Actions land directly on target accessibility controls (`AXButton`, `AXTextArea`, `AXCheckBox`, `AXPopUpButton`) resolved in code via semantic trees—never via hardcoded coordinates.

3. **Independent State Verification**:
   Every action is independently verified against actual system state (frontmost app check, text range check, control state change) before advancing.

4. **Dynamic Re-Observation**:
   In multi-step goals, Evie re-observes the accessibility tree after every single action before planning the next step.

---

## 8. What Logs & Telemetry to Inspect if Something Fails

1. **Audit Logs in SQLite (`evie.db`)**:
   Inspect recent computer control steps:
   ```bash
   sqlite3 evie.db "SELECT step, op, gate_decision, status, verification, target_summary FROM computer_control_steps ORDER BY id DESC LIMIT 10;"
   ```

2. **Orchestrator Execution History**:
   Audit records log `obs_id`, `op`, `gate_decision` (`ALLOW`/`BLOCK`/`ASK`), `status` (`SUCCESS`/`FAILED`/`BLOCKED`), and `verification` (`VERIFIED`/`INCONCLUSIVE`).

3. **Server Debug Logging**:
   Run the server with debug log verbosity to trace turn iterations:
   ```bash
   python3 main.py --log-level debug
   ```

---

## 9. Known Limitations

1. **Non-Standard Canvas UI**:
   Applications using custom, non-standard rendering engines that do not expose macOS Accessibility (AX) nodes rely on visual observation providers (`visual_observer.py`).

2. **Safety Gate Rules**:
   Destructive action keywords (`"delete"`, `"remove"`, `"send"`, `"buy"`) and restricted applications (Terminal, System Settings) are blocked by design and require explicit confirmation.
