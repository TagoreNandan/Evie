"""
Voice command audit log (04_Backend_Schema.md Section 4, 06_Acceptance_Criteria.md Section 7).

Every /voice/command request is recorded in voice_command_log with its resolution outcome as CODES ONLY
(DECISIONS.md #7, TRD 14.2/18): resolved tool, speaker verification outcome, executed flag, rejection reason.
Never stored: the transcript, tool parameters, audio, embeddings, or similarity scores.
"""

import sqlite3
from typing import Any, Dict

_CODE_COLUMNS = "id, resolved_tool, speaker_verified, executed, rejected_reason, created_at"


def init_voice_command_log_table(db_path: str) -> None:
    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(voice_command_log)")}
        legacy = bool(columns & {"raw_transcript", "resolved_parameters"})
        if legacy:                                    # one-time purge: keep the codes, drop transcripts and parameters
            conn.execute("ALTER TABLE voice_command_log RENAME TO voice_command_log_legacy")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS voice_command_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                resolved_tool TEXT,
                speaker_verified INTEGER,
                executed INTEGER DEFAULT 0,
                rejected_reason TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        if legacy:
            conn.execute(f"INSERT INTO voice_command_log ({_CODE_COLUMNS}) "
                         f"SELECT {_CODE_COLUMNS} FROM voice_command_log_legacy")
            conn.execute("DROP TABLE voice_command_log_legacy")
        conn.commit()
    if legacy:
        with sqlite3.connect(db_path) as conn:        # rebuild the file so purged text is not left in free pages
            conn.execute("VACUUM")


def log_voice_command(db_path: str, result: Dict[str, Any], audit: Dict[str, Any]) -> None:
    tool = result.get("tool") or {}
    status = tool.get("status")
    init_voice_command_log_table(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO voice_command_log (resolved_tool, speaker_verified, executed, rejected_reason)
            VALUES (?, ?, ?, ?)
            """,
            (
                tool.get("name"),
                audit.get("speaker_verified"),
                1 if status == "executed" else 0,
                tool.get("reason") if status in ("rejected", "blocked", "failed") else None,
            ),
        )
        conn.commit()
