"""SQLite store for everything Jarvis observes and remembers."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from .config import cfg

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    app TEXT NOT NULL,
    title TEXT,
    url TEXT,
    seconds INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_started ON activity(started_at);

CREATE TABLE IF NOT EXISTS transcripts (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,          -- 'mic' | 'chrome_ai'
    text TEXT NOT NULL,
    meta TEXT,                     -- json (url, host, ...)
    processed INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_transcripts_processed ON transcripts(processed, ts);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,            -- fact | task | decision | person | preference | learning | event
    content TEXT NOT NULL,
    importance INTEGER DEFAULT 3,  -- 1..5
    source TEXT,                   -- mic | chrome_ai | chat | manual
    tags TEXT,                     -- json list
    expires_at TEXT,
    UNIQUE(kind, content)
);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(content, tags, content='memories', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
  INSERT INTO memories_fts(rowid, content, tags) VALUES (new.id, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
  INSERT INTO memories_fts(memories_fts, rowid, content, tags) VALUES('delete', old.id, old.content, old.tags);
END;

CREATE TABLE IF NOT EXISTS learning (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    topic TEXT NOT NULL,
    summary TEXT,
    confidence REAL,
    evidence TEXT,                 -- json: urls/titles/transcript ids
    UNIQUE(topic)
);

CREATE TABLE IF NOT EXISTS quiz (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    topic TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT,                   -- user's answer
    feedback TEXT,                 -- model's grading
    score INTEGER                  -- 0..5
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    due_at TEXT,
    text TEXT NOT NULL,
    done INTEGER DEFAULT 0,
    fired INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS days (
    date TEXT PRIMARY KEY,
    wake_time TEXT,
    first_activity TEXT,
    last_activity TEXT,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            path = Path(cfg().data_dir) / "jarvis.db"
            _conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.executescript(SCHEMA)
        return _conn


def q(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    with _lock:
        return conn().execute(sql, tuple(params)).fetchall()


def x(sql: str, params: Iterable[Any] = ()) -> int:
    with _lock:
        cur = conn().execute(sql, tuple(params))
        return cur.lastrowid or cur.rowcount


# ---- activity -------------------------------------------------------------

def add_activity(started_at: str, ended_at: str, app: str, title: str | None, url: str | None, seconds: int) -> None:
    if seconds <= 0:
        return
    x("INSERT INTO activity(started_at, ended_at, app, title, url, seconds) VALUES (?,?,?,?,?,?)",
      (started_at, ended_at, app, title, url, seconds))
    d = started_at[:10]
    x("INSERT INTO days(date, first_activity, last_activity) VALUES (?,?,?) "
      "ON CONFLICT(date) DO UPDATE SET first_activity=MIN(first_activity, excluded.first_activity), "
      "last_activity=MAX(last_activity, excluded.last_activity)", (d, started_at, ended_at))


def activity_summary(date: str | None = None, top: int = 12) -> list[dict]:
    date = date or now()[:10]
    rows = q("SELECT app, title, url, SUM(seconds) s FROM activity WHERE started_at LIKE ? "
             "GROUP BY app, title, url ORDER BY s DESC LIMIT ?", (date + "%", top))
    return [dict(r) for r in rows]


def app_totals(date: str | None = None) -> list[dict]:
    date = date or now()[:10]
    return [dict(r) for r in q("SELECT app, SUM(seconds) s FROM activity WHERE started_at LIKE ? "
                               "GROUP BY app ORDER BY s DESC", (date + "%",))]


def current_activity() -> dict | None:
    r = q("SELECT * FROM activity ORDER BY ended_at DESC LIMIT 1")
    return dict(r[0]) if r else None


# ---- transcripts ----------------------------------------------------------

def add_transcript(source: str, text: str, meta: dict | None = None) -> int:
    return x("INSERT INTO transcripts(ts, source, text, meta) VALUES (?,?,?,?)",
             (now(), source, text, json.dumps(meta or {})))


def unprocessed_transcripts(limit: int = 50) -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM transcripts WHERE processed=0 ORDER BY ts LIMIT ?", (limit,))]


def mark_processed(ids: Iterable[int]) -> None:
    ids = list(ids)
    if ids:
        x(f"UPDATE transcripts SET processed=1 WHERE id IN ({','.join('?' * len(ids))})", ids)


def recent_transcripts(hours: int = 24, source: str | None = None) -> list[dict]:
    since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    sql, p = "SELECT * FROM transcripts WHERE ts >= ?", [since]
    if source:
        sql += " AND source=?"
        p.append(source)
    return [dict(r) for r in q(sql + " ORDER BY ts", p)]


# ---- memories -------------------------------------------------------------

def add_memory(kind: str, content: str, importance: int = 3, source: str = "manual",
               tags: list[str] | None = None, expires_at: str | None = None) -> int | None:
    content = content.strip()
    if not content:
        return None
    with _lock:
        cur = conn().execute(
            "INSERT OR IGNORE INTO memories(ts, kind, content, importance, source, tags, expires_at) VALUES (?,?,?,?,?,?,?)",
            (now(), kind, content, int(importance), source, json.dumps(tags or []), expires_at))
        return cur.lastrowid if cur.rowcount else None


def search_memories(query: str, limit: int = 10) -> list[dict]:
    if not query.strip():
        return recent_memories(limit)
    # fts5 query: quote each token so punctuation can't break the syntax
    tokens = " OR ".join(f'"{t}"' for t in query.replace('"', " ").split())
    rows = q("SELECT m.* FROM memories_fts f JOIN memories m ON m.id=f.rowid WHERE memories_fts MATCH ? "
             "ORDER BY bm25(memories_fts), m.importance DESC LIMIT ?", (tokens, limit))
    return [dict(r) for r in rows]


def recent_memories(limit: int = 20, min_importance: int = 1) -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM memories WHERE importance>=? ORDER BY ts DESC LIMIT ?",
                               (min_importance, limit))]


def all_memories() -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM memories ORDER BY kind, importance DESC, ts")]


def delete_memory(mid: int) -> None:
    x("DELETE FROM memories WHERE id=?", (mid,))


# ---- learning -------------------------------------------------------------

def upsert_learning(topic: str, summary: str, confidence: float, evidence: list) -> None:
    x("INSERT INTO learning(ts, topic, summary, confidence, evidence) VALUES (?,?,?,?,?) "
      "ON CONFLICT(topic) DO UPDATE SET ts=excluded.ts, summary=excluded.summary, "
      "confidence=MAX(confidence, excluded.confidence), evidence=excluded.evidence",
      (now(), topic.strip(), summary, confidence, json.dumps(evidence)))


def learning_topics(days: int = 14, limit: int = 20) -> list[dict]:
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    return [dict(r) for r in q("SELECT * FROM learning WHERE ts>=? ORDER BY ts DESC LIMIT ?", (since, limit))]


# ---- quiz -----------------------------------------------------------------

def add_quiz(topic: str, question: str) -> int:
    return x("INSERT INTO quiz(ts, topic, question) VALUES (?,?,?)", (now(), topic, question))


def grade_quiz(qid: int, answer: str, feedback: str, score: int) -> None:
    x("UPDATE quiz SET answer=?, feedback=?, score=? WHERE id=?", (answer, feedback, score, qid))


def pending_quiz() -> dict | None:
    r = q("SELECT * FROM quiz WHERE answer IS NULL ORDER BY ts DESC LIMIT 1")
    return dict(r[0]) if r else None


def quiz_history(limit: int = 20) -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM quiz ORDER BY ts DESC LIMIT ?", (limit,))]


# ---- reminders / days / kv ------------------------------------------------

def add_reminder(text: str, due_at: str | None) -> int:
    return x("INSERT INTO reminders(created_at, due_at, text) VALUES (?,?,?)", (now(), due_at, text))


def due_reminders() -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM reminders WHERE done=0 AND fired=0 AND due_at IS NOT NULL AND due_at<=?",
                               (now(),))]


def open_reminders() -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM reminders WHERE done=0 ORDER BY due_at")]


def mark_reminder(rid: int, fired: bool = False, done: bool = False) -> None:
    if fired:
        x("UPDATE reminders SET fired=1 WHERE id=?", (rid,))
    if done:
        x("UPDATE reminders SET done=1 WHERE id=?", (rid,))


def set_wake(date: str, wake_time: str) -> None:
    x("INSERT INTO days(date, wake_time) VALUES (?,?) ON CONFLICT(date) DO UPDATE SET "
      "wake_time=COALESCE(days.wake_time, excluded.wake_time)", (date, wake_time))


def day(date: str | None = None) -> dict | None:
    r = q("SELECT * FROM days WHERE date=?", (date or now()[:10],))
    return dict(r[0]) if r else None


def recent_days(n: int = 7) -> list[dict]:
    return [dict(r) for r in q("SELECT * FROM days ORDER BY date DESC LIMIT ?", (n,))]


def kv_get(key: str, default: str | None = None) -> str | None:
    r = q("SELECT value FROM kv WHERE key=?", (key,))
    return r[0]["value"] if r else default


def kv_set(key: str, value: str) -> None:
    x("INSERT INTO kv(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
