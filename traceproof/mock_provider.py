"""An independent SQLite mock provider; never moves money or sends messages."""
import sqlite3
from contextlib import closing
from .ledger import Outcome, canonical

class MockProvider:
    def __init__(self,path):
        self.path=str(path)
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls(
                key TEXT PRIMARY KEY, action TEXT, payload TEXT NOT NULL)""")

    def call(self, action, args, provider_key):
        payload=canonical(args)
        with closing(sqlite3.connect(self.path,timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT action,payload FROM calls WHERE key=?", (provider_key,)).fetchone()
            if row and row!=(action,payload):
                return Outcome("unknown","mock_provider_key_conflict")
            if not row:
                db.execute("INSERT INTO calls VALUES(?,?,?)",(provider_key,action,payload))
        return Outcome("succeeded","mock_receipt:"+provider_key)

    def lookup_after_worker_stopped(self,provider_key):
        """Trustworthy NO-effect lookup in this synchronous local mock only."""
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            row=db.execute("SELECT 1 FROM calls WHERE key=?",(provider_key,)).fetchone()
        return Outcome("succeeded" if row else "failed",
                       ("mock_receipt:" if row else "mock_confirmed_absent:")+provider_key)

    def count(self):
        with closing(sqlite3.connect(self.path,timeout=15)) as db:
            return db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
