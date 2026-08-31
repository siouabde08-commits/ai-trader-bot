# -*- coding: utf-8 -*-
"""SQLite storage for channels, messages and parsed signals."""

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    id          INTEGER PRIMARY KEY,
    username    TEXT,
    title       TEXT,
    kind        TEXT,
    added_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    channel_id   INTEGER NOT NULL,
    message_id   INTEGER NOT NULL,
    date         TEXT    NOT NULL,
    date_ts      INTEGER NOT NULL,
    text         TEXT    NOT NULL DEFAULT '',
    sender_id    INTEGER,
    sender_name  TEXT,
    reply_to     INTEGER,
    views        INTEGER,
    forwards     INTEGER,
    media_type   TEXT,
    media_path   TEXT,
    fetched_at   TEXT    NOT NULL,
    PRIMARY KEY (channel_id, message_id),
    FOREIGN KEY (channel_id) REFERENCES channels(id)
);

CREATE INDEX IF NOT EXISTS idx_messages_date ON messages(date_ts DESC);
CREATE INDEX IF NOT EXISTS idx_messages_channel ON messages(channel_id, date_ts DESC);

CREATE TABLE IF NOT EXISTS signals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id  INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    symbol      TEXT    NOT NULL,
    side        TEXT    NOT NULL,
    entries     TEXT,
    targets     TEXT,
    stop_loss   REAL,
    leverage    REAL,
    created_at  TEXT    NOT NULL,
    UNIQUE (channel_id, message_id)
);
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MessageStore:
    """Thin, dependency-free wrapper around the SQLite database."""

    def __init__(self, path: str = "telegram_messages.db"):
        self.path = path
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ------------------------------------------------------------------ channels
    def upsert_channel(self, channel_id: int, username: Optional[str],
                       title: Optional[str], kind: str = "channel") -> None:
        self.conn.execute(
            """INSERT INTO channels (id, username, title, kind, added_at)
                    VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET username=excluded.username,
                                             title=excluded.title,
                                             kind=excluded.kind""",
            (channel_id, username, title, kind, _utcnow()),
        )
        self.conn.commit()

    def channels(self) -> List[sqlite3.Row]:
        return self.conn.execute(
            """SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.channel_id = c.id) AS messages
                 FROM channels c ORDER BY c.title COLLATE NOCASE"""
        ).fetchall()

    def channel_id_for(self, ref: str) -> Optional[int]:
        """Resolve a stored channel by id, @username or title."""
        ref = ref.strip().lstrip("@")
        if ref.lstrip("-").isdigit():
            row = self.conn.execute("SELECT id FROM channels WHERE id = ?", (int(ref),)).fetchone()
        else:
            row = self.conn.execute(
                "SELECT id FROM channels WHERE username = ? COLLATE NOCASE OR title = ? COLLATE NOCASE",
                (ref, ref),
            ).fetchone()
        return row["id"] if row else None

    # ------------------------------------------------------------------ messages
    def save_message(self, msg: Dict[str, Any]) -> bool:
        """Insert one message. Returns True when it was new."""
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO messages
               (channel_id, message_id, date, date_ts, text, sender_id, sender_name,
                reply_to, views, forwards, media_type, media_path, fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                msg["channel_id"], msg["message_id"], msg["date"], msg["date_ts"],
                msg.get("text") or "", msg.get("sender_id"), msg.get("sender_name"),
                msg.get("reply_to"), msg.get("views"), msg.get("forwards"),
                msg.get("media_type"), msg.get("media_path"), _utcnow(),
            ),
        )
        return cur.rowcount > 0

    def save_messages(self, messages: Iterable[Dict[str, Any]]) -> int:
        new = 0
        for msg in messages:
            if self.save_message(msg):
                new += 1
        self.conn.commit()
        return new

    def max_message_id(self, channel_id: int) -> int:
        row = self.conn.execute(
            "SELECT MAX(message_id) AS m FROM messages WHERE channel_id = ?", (channel_id,)
        ).fetchone()
        return row["m"] or 0

    def query_messages(self, channel_id: Optional[int] = None, search: Optional[str] = None,
                       since: Optional[str] = None, until: Optional[str] = None,
                       limit: Optional[int] = None, ascending: bool = False) -> List[sqlite3.Row]:
        sql = ["""SELECT m.*, c.title AS channel_title, c.username AS channel_username
                    FROM messages m LEFT JOIN channels c ON c.id = m.channel_id
                   WHERE 1=1"""]
        params: List[Any] = []
        if channel_id is not None:
            sql.append("AND m.channel_id = ?")
            params.append(channel_id)
        if search:
            sql.append("AND m.text LIKE ?")
            params.append(f"%{search}%")
        if since:
            sql.append("AND m.date >= ?")
            params.append(since)
        if until:
            sql.append("AND m.date <= ?")
            params.append(until)
        sql.append("ORDER BY m.date_ts " + ("ASC" if ascending else "DESC"))
        if limit:
            sql.append("LIMIT ?")
            params.append(limit)
        return self.conn.execute(" ".join(sql), params).fetchall()

    # ------------------------------------------------------------------- signals
    def save_signal(self, channel_id: int, message_id: int, signal: Dict[str, Any]) -> bool:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO signals
               (channel_id, message_id, symbol, side, entries, targets, stop_loss, leverage, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                channel_id, message_id, signal["symbol"], signal["side"],
                json.dumps(signal.get("entries") or []),
                json.dumps(signal.get("targets") or []),
                signal.get("stop_loss"), signal.get("leverage"), _utcnow(),
            ),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def signals(self, limit: Optional[int] = None) -> List[sqlite3.Row]:
        sql = """SELECT s.*, c.title AS channel_title FROM signals s
                   LEFT JOIN channels c ON c.id = s.channel_id
                  ORDER BY s.id DESC"""
        params: List[Any] = []
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        return self.conn.execute(sql, params).fetchall()

    # --------------------------------------------------------------------- misc
    def stats(self) -> Dict[str, Any]:
        row = self.conn.execute(
            """SELECT COUNT(*) AS messages, MIN(date) AS first_date, MAX(date) AS last_date
                 FROM messages"""
        ).fetchone()
        channels = self.conn.execute("SELECT COUNT(*) AS c FROM channels").fetchone()["c"]
        signals = self.conn.execute("SELECT COUNT(*) AS c FROM signals").fetchone()["c"]
        return {
            "channels": channels,
            "messages": row["messages"],
            "signals": signals,
            "first_date": row["first_date"],
            "last_date": row["last_date"],
        }

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "MessageStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
