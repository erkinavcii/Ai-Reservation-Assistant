"""Konuşmaların kalıcı olarak saklandığı SQLite deposu.

Sunucu yeniden başlasa da misafirin yarım kalan konuşması ve çıkarılan
rezervasyon bilgileri (tarih, kişi sayısı) kaybolmaz.

Not: Kilitler süreç içidir. Aynı veritabanını kullanan birden fazla
uvicorn worker'ı çalıştırmayın (varsayılan tek worker'dır).
"""
import json
import logging
import os
import sqlite3
import threading
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("session_store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    messages      TEXT NOT NULL,
    state         TEXT NOT NULL,
    last_activity REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_last_activity ON sessions(last_activity);
"""


class SQLiteSessionStore:
    def __init__(self, path: str):
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)

    def load(self, session_id: str) -> Optional[Tuple[List[Dict[str, Any]], Dict[str, Any], float]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT messages, state, last_activity FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            messages, state = json.loads(row[0]), json.loads(row[1])
            if not isinstance(messages, list) or not isinstance(state, dict):
                raise ValueError("beklenmeyen biçim")
        except ValueError:
            # Bozuk kayıt yüzünden misafirin konuşması kilitlenmesin; sıfırdan başlar.
            logger.error("Bozuk oturum kaydı atlandı")
            return None
        return messages, state, float(row[2])

    def save(self, session_id: str, messages: List[Dict[str, Any]],
             state: Dict[str, Any], last_activity: float) -> None:
        data = (
            session_id,
            json.dumps(messages, ensure_ascii=False),
            json.dumps(state, ensure_ascii=False),
            last_activity,
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (session_id, messages, state, last_activity) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET "
                "messages = excluded.messages, state = excluded.state, "
                "last_activity = excluded.last_activity",
                data,
            )

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))

    def delete_older_than(self, timestamp: float) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM sessions WHERE last_activity < ?", (timestamp,))
            return cursor.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()
