"""
DECISIONS.md #7: voice_command_log stores codes only, and a legacy table holding transcripts is purged on init.
"""

import sqlite3
import uuid

from services.voice_pipeline import init_voice_command_log_table, log_voice_command

TOKEN = f"zqxspoken{uuid.uuid4().hex[:12]}"


def test_new_rows_hold_codes_only(tmp_path):
    db = str(tmp_path / "evie.db")
    log_voice_command(db, {"tool": {"name": "open_app", "status": "executed"}},
                      {"resolved_parameters": {"app_name": TOKEN}, "speaker_verified": None})
    with sqlite3.connect(db) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(voice_command_log)")]
        rows = conn.execute("SELECT resolved_tool, executed FROM voice_command_log").fetchall()
    assert columns == ["id", "resolved_tool", "speaker_verified", "executed", "rejected_reason", "created_at"]
    assert rows == [("open_app", 1)]
    assert TOKEN.encode() not in (tmp_path / "evie.db").read_bytes()


def test_legacy_transcripts_are_purged_and_codes_kept(tmp_path):
    db = tmp_path / "evie.db"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE voice_command_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, raw_transcript TEXT NOT NULL, resolved_tool TEXT,
            resolved_parameters TEXT, speaker_verified INTEGER, executed INTEGER DEFAULT 0, rejected_reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        conn.executemany(
            "INSERT INTO voice_command_log (raw_transcript, resolved_tool, resolved_parameters, speaker_verified, "
            "executed, rejected_reason) VALUES (?, ?, ?, ?, ?, ?)",
            [(f"open {TOKEN}", "open_app", f'{{"app_name": "{TOKEN}"}}', None, 1, None),
             (f"resolve {TOKEN}", "resolve_finding", None, 0, 0, "SPEAKER_MISMATCH")])
    assert TOKEN.encode() in db.read_bytes()

    init_voice_command_log_table(str(db))

    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(voice_command_log)")}
        rows = conn.execute("SELECT id, resolved_tool, speaker_verified, executed, rejected_reason "
                            "FROM voice_command_log ORDER BY id").fetchall()
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not columns & {"raw_transcript", "resolved_parameters"}
    assert rows == [(1, "open_app", None, 1, None), (2, "resolve_finding", 0, 0, "SPEAKER_MISMATCH")]
    assert "voice_command_log_legacy" not in tables
    assert TOKEN.encode() not in db.read_bytes()                   # VACUUM: not left behind in free pages

    init_voice_command_log_table(str(db))                          # idempotent on the new schema
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM voice_command_log").fetchone()[0] == 2
