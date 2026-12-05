import sqlite3

def print_voice_commands():
    conn = sqlite3.connect("evie.db")
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM voice_commands ORDER BY rowid DESC LIMIT 20").fetchall()
    print("=== VOICE COMMANDS IN evie.db ===")
    for r in rows:
        print(dict(r))

if __name__ == "__main__":
    print_voice_commands()
