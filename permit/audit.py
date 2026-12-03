"""SQLite audit log: who asked what, what was retrieved, which relevant documents were blocked, and any leak."""
import sqlite3
import threading
import time

SCHEMA = """CREATE TABLE IF NOT EXISTS audit(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, tenant TEXT, role TEXT, query TEXT,
    protected INTEGER, scoped_cache INTEGER, cache_hit INTEGER,
    source_ids TEXT, blocked_ids TEXT, answer TEXT, latency_ms REAL, session TEXT, leaked_ids TEXT)"""


class AuditStore:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.conn.execute(SCHEMA)
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(audit)")}
            for name in ("session", "leaked_ids"):          # upgrade databases created by older versions
                if name not in cols:
                    self.conn.execute(f"ALTER TABLE audit ADD COLUMN {name} TEXT")
            self.conn.commit()

    def log(self, **r):
        r.setdefault("ts", time.time())
        with self.lock:
            self.conn.execute(f"INSERT INTO audit({', '.join(r)}) VALUES ({', '.join('?' for _ in r)})", list(r.values()))
            self.conn.commit()

    def rows(self, session=None):
        with self.lock:
            if session is None:
                cur = self.conn.execute("SELECT * FROM audit ORDER BY id")
            else:
                cur = self.conn.execute("SELECT * FROM audit WHERE session=? ORDER BY id", (session,))
            return [dict(x) for x in cur.fetchall()]
