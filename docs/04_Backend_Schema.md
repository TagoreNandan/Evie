# Evie — Backend Schema Document
*Revision 3 — FINAL. This adds tables/events for the Universal GUI Control Engine and status indicator on top of Revision 2's schema (GitHub/Gmail/security-score/voice-command tables are unchanged and not reproduced here).*

## 1. Semantic Observation Log (new)
Useful for debugging the exact root-cause tracing the team flagged as still missing (is a failure in the observer, resolver, selector, gate, or verifier?).

```sql
CREATE TABLE gui_control_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,          -- ties to the existing voice automation session
    step_number INTEGER NOT NULL,
    app_name TEXT,
    window_name TEXT,
    candidate_count INTEGER,           -- how many actionable elements the observer surfaced
    selected_candidate_index INTEGER,  -- which one the Action Selector picked, if any
    selected_capability TEXT,          -- e.g. 'press', 'type', 'scroll'
    risk_tier TEXT,                    -- 'low' | 'medium' | 'high'
    confirmation_required INTEGER DEFAULT 0,
    speaker_verified INTEGER,          -- NULL if not required
    outcome TEXT,                      -- 'executed' | 'blocked_by_gate' | 'verification_failed' | 'cannot_process' | 'ask'
    state_changed INTEGER,             -- did re-observation confirm an actual change
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```
This table is the practical tool for the exact diagnosis the team said was still missing: query it per failed command to see at which stage (observer never surfaced the element vs. selector picked wrong index vs. gate blocked it vs. verification falsely failed) the breakdown occurred, instead of guessing.

## 2. Synthetic Test Fixtures (new, supports TRD Section 9)
```sql
CREATE TABLE synthetic_ui_fixtures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fixture_name TEXT NOT NULL,        -- e.g. 'basic_form', 'tabbed_settings'
    fixture_tree_json TEXT NOT NULL,   -- the fake accessibility tree, same schema as real observations
    test_goal TEXT NOT NULL,           -- e.g. 'click Save'
    expected_outcome TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```
Used by the test suite to validate the engine against fake UIs with no real application behind them, per the binding testing strategy.

## 3. Status Indicator Events (new, supports UI/UX Section 5)
This is a push event, not necessarily a persisted table, but logging it is useful for debugging display-lag complaints:
```sql
CREATE TABLE taz_status_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    state TEXT NOT NULL,               -- 'idle' | 'listening' | 'thinking' | 'executing' | 'verifying' | 'done' | 'failed' | 'needs_clarification'
    emitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```
Emitted by the Goal Orchestrator on every state transition; consumed over the existing voice automation socket. If a user ever reports "the light was stuck," this table shows exactly how long each state actually lasted.

## 4. Unchanged
All Revision 2 tables (`secret_findings`, `github_scanned_commits`, `gmail_messages`, `security_score_current`, `calendar_proposals`, `tool_registry`, `voice_command_log`, etc.) remain as previously specified. The `tool_registry` concept from Revision 2 is subsumed by the Universal Capability Model (TRD Section 4) for GUI actions specifically — security/GitHub/Gmail tools (revoke key, resolve finding) continue to be registered there and now also flow through the same Action Selector mechanism as GUI actions, unifying the two.
