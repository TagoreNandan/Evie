"""
Synthetic UI Fixtures model and SQLite persistence store (docs/04_Backend_Schema.md Section 2).

Provides minimal schema and persistence for synthetic UI test fixtures used by the universal
GUI engine's validation harness.
"""

from dataclasses import dataclass
import json
import sqlite3
from typing import Any, Dict, List, Optional


DDL = """
CREATE TABLE IF NOT EXISTS synthetic_ui_fixtures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fixture_name TEXT NOT NULL,
    fixture_tree_json TEXT NOT NULL,
    test_goal TEXT NOT NULL,
    expected_outcome TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


@dataclass
class SyntheticUiFixture:
    fixture_name: str
    fixture_tree: Dict[str, Any]
    test_goal: str
    expected_outcome: str
    id: Optional[int] = None
    created_at: Optional[str] = None

    def to_tree_json(self) -> str:
        return json.dumps(self.fixture_tree)


def init_synthetic_ui_fixtures_table(db_path: str) -> None:
    """Initialize the synthetic_ui_fixtures SQLite table."""
    with sqlite3.connect(db_path) as conn:
        conn.executescript(DDL)


class SyntheticFixtureStore:
    """SQLite repository for synthetic UI fixtures."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        init_synthetic_ui_fixtures_table(db_path)

    def save_fixture(self, fixture: SyntheticUiFixture) -> int:
        tree_json = fixture.to_tree_json()
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO synthetic_ui_fixtures (fixture_name, fixture_tree_json, test_goal, expected_outcome)
                VALUES (?, ?, ?, ?)
                """,
                (fixture.fixture_name, tree_json, fixture.test_goal, fixture.expected_outcome)
            )
            return cursor.lastrowid

    def get_fixture_by_name(self, fixture_name: str) -> Optional[SyntheticUiFixture]:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, fixture_name, fixture_tree_json, test_goal, expected_outcome, created_at
                FROM synthetic_ui_fixtures
                WHERE fixture_name = ?
                ORDER BY id DESC LIMIT 1
                """,
                (fixture_name,)
            )
            row = cursor.fetchone()
            if not row:
                return None
            return SyntheticUiFixture(
                id=row[0],
                fixture_name=row[1],
                fixture_tree=json.loads(row[2]),
                test_goal=row[3],
                expected_outcome=row[4],
                created_at=row[5]
            )

    def list_fixtures(self) -> List[SyntheticUiFixture]:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, fixture_name, fixture_tree_json, test_goal, expected_outcome, created_at
                FROM synthetic_ui_fixtures
                ORDER BY id ASC
                """
            )
            rows = cursor.fetchall()
            return [
                SyntheticUiFixture(
                    id=row[0],
                    fixture_name=row[1],
                    fixture_tree=json.loads(row[2]),
                    test_goal=row[3],
                    expected_outcome=row[4],
                    created_at=row[5]
                )
                for row in rows
            ]
