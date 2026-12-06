"""Durable triggers, decisions, tickets, assignments, work queue and history."""
import json
from contextlib import contextmanager
from typing import Iterator
import sqlite3
import time
from pathlib import Path

RECOVERY = 'Host restarted. Check your directory and git log before repeating any outside action.'


class Store:
    """Short transactions and per-operation connections support three workers."""
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS triggers(trigger_id TEXT PRIMARY KEY,event TEXT,status TEXT);
            CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY,trigger_id TEXT,kind TEXT,payload TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY,trigger_id TEXT,event TEXT,instructions TEXT,status TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY,ticket_id TEXT,status TEXT,started REAL,ended REAL,summary TEXT);
            CREATE TABLE IF NOT EXISTS queue(id INTEGER PRIMARY KEY,kind TEXT,key TEXT UNIQUE,payload TEXT,status TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS history(position INTEGER PRIMARY KEY,message TEXT);
            ''')

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Use FULL synchronous rollback journaling for atomic attached commits."""
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:
                yield db
        finally:
            db.close()

    def pending(self) -> list[dict]:
        """Read undecided receipts oldest first."""
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT event FROM triggers WHERE status='pending' ORDER BY rowid")]

    def history(self) -> list[dict]:
        """Reload router session messages."""
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT message FROM history ORDER BY position')]

    def save_history(self, messages: list[dict], db: sqlite3.Connection | None = None) -> None:
        """Replace history in the caller's decision transaction when supplied."""
        if db is None:
            with self.connect() as connection:
                self.save_history(messages, connection)
            return
        db.execute('DELETE FROM history')
        db.executemany('INSERT INTO history VALUES (?,?)', enumerate(map(json.dumps, messages)))

    def decide(self, event: dict, kind: str, payload: dict, messages: list[dict]) -> None:
        """Commit decision, its work and router history before executing effects."""
        now = time.time()
        with self.connect() as db:
            db.execute('INSERT INTO decisions(trigger_id,kind,payload,at) VALUES (?,?,?,?)',
                       (event['trigger_id'], kind, json.dumps(payload), now))
            db.execute("UPDATE triggers SET status='decided' WHERE trigger_id=?", (event['trigger_id'],))
            if kind == 'open_ticket':
                db.execute('INSERT INTO tickets VALUES (?,?,?,?,?,?)',
                           (payload['short_name'], event['trigger_id'], json.dumps(event),
                            payload['instructions'], 'pending', now))
            if kind in ('open_ticket', 'reply'):
                db.execute('INSERT INTO queue(kind,key,payload,status,created) VALUES (?,?,?,?,?)',
                           (kind, event['trigger_id'], json.dumps({'event': event, 'args': payload}), 'pending', now))
            self.save_history(messages, db)

    def recover(self) -> None:
        """End interrupted assignments and requeue oldest stored work."""
        with self.connect() as db:
            db.execute("UPDATE assignments SET status='ended',ended=?,summary='host restarted' WHERE status='running'", (time.time(),))
            db.execute("UPDATE tickets SET status='pending' WHERE status='running'")
            db.execute("UPDATE queue SET status='pending' WHERE status='running'")

    def work(self) -> list[dict]:
        """Read ready effects in original creation order."""
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM queue WHERE status='pending' ORDER BY id")]

    def start(self, item: dict) -> tuple[int | None, bool]:
        """Claim stored work before launch, recording a new assignment."""
        with self.connect() as db:
            db.execute("UPDATE queue SET status='running' WHERE id=?", (item['id'],))
            if item['kind'] != 'open_ticket':
                return None, False
            ticket = json.loads(item['payload'])['args']['short_name']
            recovered = bool(db.execute('SELECT 1 FROM assignments WHERE ticket_id=?', (ticket,)).fetchone())
            cursor = db.execute("INSERT INTO assignments(ticket_id,status,started) VALUES (?,'running',?)", (ticket, time.time()))
            db.execute("UPDATE tickets SET status='running' WHERE id=?", (ticket,))
            return cursor.lastrowid, recovered

    def finish(self, item: dict, assignment: int | None, status: str, summary: str) -> None:
        """Persist final reports; exhausted attempts stay failed until explicit retry."""
        with self.connect() as db:
            db.execute("UPDATE queue SET status='ended' WHERE id=?", (item['id'],))
            if assignment:
                db.execute("UPDATE assignments SET status='ended',ended=?,summary=? WHERE id=?", (time.time(), summary, assignment))
                ticket = json.loads(item['payload'])['args']['short_name']
                db.execute('UPDATE tickets SET status=? WHERE id=?', (status, ticket))
