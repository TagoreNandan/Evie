import os
import sqlite3
import sys

def check_logs():
    db_paths = ["evie.db", os.path.expanduser("~/.evie/evie.db")]
    for db_path in db_paths:
        if not os.path.exists(db_path):
            continue
        print(f"=== DB: {db_path} ===")
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        
        # Check tables
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        print("Tables:", tables)
        
        if "voice_commands" in tables:
            rows = conn.execute("SELECT * FROM voice_commands ORDER BY rowid DESC LIMIT 10").fetchall()
            print("\nRecent voice_commands:")
            for r in rows:
                print(dict(r))
                
        if "computer_control_steps" in tables:
            rows = conn.execute("SELECT * FROM computer_control_steps ORDER BY rowid DESC LIMIT 10").fetchall()
            print("\nRecent computer_control_steps:")
            for r in rows:
                print(dict(r))

if __name__ == "__main__":
    check_logs()
