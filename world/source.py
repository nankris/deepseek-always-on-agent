"""SQLite notification spool with at-most-once delivery."""
import json
from contextlib import contextmanager
from typing import Iterator
import sqlite3
import time
from pathlib import Path


class Source:
    """Deliver visible rows once; distinct rows may share a trigger ID."""
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS events
                (id TEXT PRIMARY KEY, trigger_id TEXT NOT NULL, due_at REAL,
                 sender TEXT, kind TEXT, body TEXT, delivered INTEGER DEFAULT 0)''')

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a short-lived connection with dictionary-style rows."""
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, events: list[dict]) -> None:
        """Insert generated source rows; expected answers live only in manifest."""
        with self.connect() as db:
            db.executemany('INSERT INTO events VALUES (:id,:trigger_id,:due_at,:sender,:kind,:body,0)', events)

    def fetch_unread(self, now: float | None = None, state: Path | None = None) -> list[dict]:
        """Mark delivery atomically, optionally with B4 durable inbox receipt.

        Attached rollback-journal databases provide one atomic commit across the
        spool and state.db. This closes the fetched-but-not-stored crash window.
        """
        with self.connect() as db:
            if state:
                db.execute('ATTACH DATABASE ? AS durable', (str(state),))
            db.execute('BEGIN IMMEDIATE')
            events = [dict(r) for r in db.execute(
                'SELECT * FROM events WHERE delivered=0 AND due_at<=? ORDER BY due_at,rowid',
                (time.time() if now is None else now,))]
            for event in events:
                if state:
                    inserted = db.execute('INSERT OR IGNORE INTO durable.triggers(trigger_id,event,status) VALUES (?, ?, ?)',
                                          (event['trigger_id'], json.dumps(event), 'pending')).rowcount
                    if not inserted:
                        db.execute('INSERT INTO durable.decisions(trigger_id,kind,payload,at) VALUES (?,?,?,?)',
                                   (event['trigger_id'], 'duplicate', json.dumps({'event_id': event['id']}), time.time()))
                db.execute('UPDATE events SET delivered=1 WHERE id=?', (event['id'],))
            return events

    def remaining(self) -> int:
        """Count all undelivered rows, including future events."""
        with self.connect() as db:
            return db.execute('SELECT count(*) FROM events WHERE delivered=0').fetchone()[0]
