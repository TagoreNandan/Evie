"""
`computer_control_steps` storage (docs/04 Backend Schema Section 4): one redacted row per attempted
computer-control decision, written by the orchestrator's audit port. Audit data only - never read back to decide
anything. Records are built redacted in services/computer_control/audit.py; secret-named keys are redacted again
here. Never stored: AX references, screenshots, typed text, document contents, secure-field anything.
"""

import json
import sqlite3

import redaction
from services.computer_control.audit import StepAuditRecord

DDL = """
CREATE TABLE IF NOT EXISTS computer_control_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    op TEXT,
    decision_source TEXT NOT NULL,
    target_summary TEXT,
    gate_decision TEXT NOT NULL,
    status TEXT NOT NULL,
    execution TEXT,
    verification TEXT,
    mechanism TEXT,
    ax_error INTEGER,
    latency_ms REAL,
    state_layers TEXT,
    tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL,
    candidate_count INTEGER,
    selected_target_index INTEGER,
    selected_capability TEXT,
    risk_tier TEXT,
    state_changed INTEGER,
    obs_id TEXT,
    reason_code TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE VIEW IF NOT EXISTS gui_control_steps AS SELECT
    id, session_id, step AS step_number, op, decision_source, target_summary, gate_decision, status,
    execution, verification, mechanism, ax_error, latency_ms, state_layers, tokens_in, tokens_out, cost_usd,
    candidate_count, selected_target_index AS selected_candidate_index, selected_capability, risk_tier, state_changed, obs_id, created_at
FROM computer_control_steps;
"""
COLUMNS = ("session_id", "step", "op", "decision_source", "target_summary", "gate_decision", "status", "execution",
           "verification", "mechanism", "ax_error", "latency_ms", "state_layers", "tokens_in", "tokens_out",
           "cost_usd", "candidate_count", "selected_target_index", "selected_capability", "risk_tier",
           "state_changed", "obs_id", "reason_code")


def init_computer_control_steps_table(db_path: str) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.executescript(DDL)
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(computer_control_steps)")
        existing_cols = {row[1] for row in cursor.fetchall()}
        new_cols = [
            ("candidate_count", "INTEGER"),
            ("selected_target_index", "INTEGER"),
            ("selected_capability", "TEXT"),
            ("risk_tier", "TEXT"),
            ("state_changed", "INTEGER"),
            ("obs_id", "TEXT"),
            ("reason_code", "TEXT"),                    # DECISIONS.md #26
        ]
        for col_name, col_type in new_cols:
            if col_name not in existing_cols:
                try:
                    conn.execute(f"ALTER TABLE computer_control_steps ADD COLUMN {col_name} {col_type}")
                except Exception:
                    pass


class SqliteStepLog:
    """The orchestrator's audit port: ready() before any dispatch, write() once per attempted decision."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        init_computer_control_steps_table(db_path)

    def ready(self) -> bool:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("SELECT 1 FROM computer_control_steps LIMIT 1").fetchall()
        return True

    def write(self, record: StepAuditRecord) -> None:
        row = record.model_dump()
        summary = row["target_summary"]
        row["target_summary"] = json.dumps(redaction.redact_dict_secrets(summary), sort_keys=True) \
            if summary is not None else None
        row["state_layers"] = json.dumps(row["state_layers"])
        if isinstance(row.get("state_changed"), bool):
            row["state_changed"] = 1 if row["state_changed"] else 0
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(f"INSERT INTO computer_control_steps ({', '.join(COLUMNS)}) "
                         f"VALUES ({', '.join('?' for _ in COLUMNS)})", [row[c] for c in COLUMNS])
