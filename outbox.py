"""One local SQLite database. One sender. No Telegram credentials or network."""

import sqlite3
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def database(path: Path):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.executescript("""
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY,
                revision INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                update_id INTEGER PRIMARY KEY
            );
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY,
                draft_id INTEGER NOT NULL UNIQUE REFERENCES drafts(id),
                revision INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS outbox (
                order_id INTEGER PRIMARY KEY REFERENCES orders(id),
                sent INTEGER NOT NULL DEFAULT 0
            );
        """)
        yield db
    finally:
        db.close()


def confirm(
    db: sqlite3.Connection, update_id: int, draft_id: int, revision: int
) -> str:
    """Persist the event, accepted order and pending notification as one unit."""
    # Acquire the write lock before reading the draft. No network calls here.
    db.execute("BEGIN IMMEDIATE")
    try:
        event = db.execute(
            "INSERT INTO events VALUES (?) ON CONFLICT DO NOTHING", (update_id,)
        )
        if event.rowcount == 0:
            status = "duplicate_event"
        elif not db.execute(
            "SELECT 1 FROM drafts WHERE id = ? AND revision = ?", (draft_id, revision)
        ).fetchone():
            status = "stale_draft"
        else:
            order = db.execute(
                """INSERT INTO orders (draft_id, revision) VALUES (?, ?)
                   ON CONFLICT (draft_id) DO NOTHING""",
                (draft_id, revision),
            )
            if order.rowcount:
                db.execute(
                    "INSERT INTO outbox(order_id) VALUES (?)", (order.lastrowid,)
                )
                status = "created"
            else:
                status = "already_confirmed"
        db.execute("COMMIT")
        return status
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def send_next(db: sqlite3.Connection, send: Callable[[int], None]) -> str:
    """Try the oldest pending order. Only one sender may run at a time."""
    row = db.execute(
        "SELECT order_id FROM outbox WHERE sent = 0 ORDER BY order_id LIMIT 1"
    ).fetchone()
    if row is None:
        return "idle"
    order_id = row[0]
    # If send raises, the task stays pending. The recipient may have received it.
    send(order_id)
    db.execute("UPDATE outbox SET sent = 1 WHERE order_id = ?", (order_id,))
    return "sent"
