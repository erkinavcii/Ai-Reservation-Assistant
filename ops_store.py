"""İşletmenin gördüğü kayıtlar: misafir talepleri ve model kullanımı.

Konuşma deposundan ayrıdır; API ve WhatsApp modu aynı dosyayı paylaşabilir.
Talepler kişisel veri içerir ve REQUEST_RETENTION_DAYS sonunda silinir.
"""
import hashlib
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

BOOKING = "booking"
HANDOFF = "handoff"
# confirmed: rezervasyona dönüştü, done: başka şekilde kapandı
STATUSES = ("new", "in_progress", "confirmed", "done")
CLOSED = "('confirmed', 'done')"
# Kapatılmamış bir konu bu süreden sonra yine gündeme gelirse yetkiliye tekrar haber verilir.
REMIND_AFTER_SECONDS = 6 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    session_id  TEXT NOT NULL,
    kind        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'new',
    reason      TEXT NOT NULL DEFAULT '',
    guest_name  TEXT NOT NULL DEFAULT '',
    contact     TEXT NOT NULL DEFAULT '',
    language    TEXT NOT NULL DEFAULT '',
    start_date  TEXT NOT NULL DEFAULT '',
    end_date    TEXT NOT NULL DEFAULT '',
    guest_count INTEGER,
    total_price REAL,
    note        TEXT NOT NULL DEFAULT '',
    notified    INTEGER NOT NULL DEFAULT 0,
    panel_ref    TEXT NOT NULL DEFAULT '',
    panel_id     INTEGER,
    panel_status TEXT NOT NULL DEFAULT '',
    panel_hold_until TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status, created_at);
CREATE TABLE IF NOT EXISTS usage (
    day               TEXT NOT NULL,
    model             TEXT NOT NULL,
    calls             INTEGER NOT NULL DEFAULT 0,
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    cached_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, model)
);
CREATE TABLE IF NOT EXISTS activity (
    day      TEXT NOT NULL,
    guest    TEXT NOT NULL,
    messages INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, guest)
);
"""

# Panel bağlantısından önce açılmış veritabanlarına eklenen sütunlar
_LATER_COLUMNS = {"panel_ref": "TEXT NOT NULL DEFAULT ''", "panel_id": "INTEGER",
                  "panel_status": "TEXT NOT NULL DEFAULT ''", "panel_hold_until": "TEXT NOT NULL DEFAULT ''"}

# Panelin verdiği karar -> buradaki durum. panel_status boşsa talep panele henüz
# yazılmamıştır; 'refused' panelin talebi kabul etmediğini gösterir.
# 'removed' kaydın panelden silindiğini gösterir.
PANEL_DECISIONS = {"confirmed": "confirmed", "rejected": "done", "cancelled": "done", "removed": "done"}

_DETAIL_COLUMNS = ("reason", "guest_name", "contact", "language", "start_date", "end_date",
                   "guest_count", "total_price", "note")


class OpsStore:
    def __init__(self, path: str = ":memory:", retention_days: float = 0,
                 clock: Callable[[], float] = time.time):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._clock = clock
        self.retention_days = retention_days
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            present = {row["name"] for row in self._conn.execute("PRAGMA table_info(requests)")}
            for column, definition in _LATER_COLUMNS.items():
                if column not in present:
                    self._conn.execute(f"ALTER TABLE requests ADD COLUMN {column} {definition}")

    # --- Talepler -----------------------------------------------------------

    def save_request(self, session_id: str, kind: str, **details: Any) -> Dict[str, Any]:
        """Talebi kaydeder. Aynı konuşmada aynı türden açık talep varsa yenisi
        açılmaz, o güncellenir (misafir tarih değiştirince iki talep olmasın).
        Dönen sözlükte 'changed', yetkiliye yeniden haber gerekip gerekmediğini söyler."""
        unknown = set(details) - set(_DETAIL_COLUMNS)
        if unknown:
            raise ValueError(f"Bilinmeyen alan: {sorted(unknown)}")
        details = {k: v for k, v in details.items() if v not in (None, "")}
        now = self._clock()
        with self._lock:
            self._delete_expired(now)
            reason = details.get("reason", "")
            row = self._conn.execute(
                f"SELECT * FROM requests WHERE session_id=? AND kind=? AND status NOT IN {CLOSED} "
                "AND (kind=? OR reason=?) ORDER BY id DESC LIMIT 1",
                (session_id, kind, BOOKING, reason),
            ).fetchone()
            if row is None:
                columns = ["created_at", "updated_at", "session_id", "kind", "panel_ref", *details]
                values = [now, now, session_id, kind, str(uuid.uuid4()), *details.values()]
                cursor = self._conn.execute(
                    f"INSERT INTO requests ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", values)
                request_id, changed = cursor.lastrowid, True
            else:
                request_id = row["id"]
                stale = kind == HANDOFF and now - row["updated_at"] > REMIND_AFTER_SECONDS
                changed = stale or any(row[k] != v for k, v in details.items())
                if changed:
                    assignments = ", ".join(f"{k}=?" for k in details)
                    self._conn.execute(
                        f"UPDATE requests SET {assignments}, updated_at=?, status='new', notified=0, "
                        "panel_status='' WHERE id=?",
                        [*details.values(), now, request_id])
            saved = self._conn.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        return {**dict(saved), "changed": changed}

    def get_request(self, request_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        return dict(row) if row else None

    def list_requests(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        query, params = "SELECT * FROM requests", []
        if status:
            query, params = query + " WHERE status=?", [status]
        with self._lock:
            rows = self._conn.execute(query + " ORDER BY id DESC LIMIT ?", [*params, limit]).fetchall()
        return [dict(r) for r in rows]

    def set_status(self, request_id: int, status: str) -> bool:
        if status not in STATUSES:
            raise ValueError(f"Durum şunlardan biri olmalı: {', '.join(STATUSES)}")
        with self._lock:
            cursor = self._conn.execute("UPDATE requests SET status=?, updated_at=? WHERE id=?",
                                        (status, self._clock(), request_id))
        return cursor.rowcount > 0

    def mark_notified(self, request_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE requests SET notified=1 WHERE id=?", (request_id,))

    def latest_booking(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Misafirin en son rezervasyon talebi."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM requests WHERE session_id=? AND kind=? ORDER BY id DESC LIMIT 1",
                                     (session_id, BOOKING)).fetchone()
        return dict(row) if row else None

    # --- otel-projesi paneli ------------------------------------------------

    def unsent_to_panel(self, today: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM requests WHERE kind=? AND status NOT IN {CLOSED} AND panel_status='' "
                "AND panel_ref!='' AND start_date>=? ORDER BY id", (BOOKING, today)).fetchall()
        return [dict(r) for r in rows]

    def watched_in_panel(self, today: str) -> List[Dict[str, Any]]:
        """Kararı değişebilecek talepler: bekleyenler ve konaklaması bitmemiş onaylılar."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM requests WHERE kind=? AND panel_status IN ('pending', 'confirmed') AND end_date>=? "
                "ORDER BY id DESC", (BOOKING, today)).fetchall()
        return [dict(r) for r in rows]

    def set_panel_result(self, request: Dict[str, Any], panel_status: str, panel_id: Optional[int] = None,
                         total_price: Optional[float] = None, hold_until: str = "") -> None:
        """Panelin yanıtını yazar. Talep bu arada değiştiyse (updated_at farklı)
        dokunmaz; yeni hali ayrıca gönderilecektir."""
        with self._lock:
            self._conn.execute(
                "UPDATE requests SET panel_status=?, panel_hold_until=?, panel_id=COALESCE(?, panel_id), "
                "total_price=COALESCE(?, total_price), "
                # Yetkili onayı geri alıp yeniden beklemeye çekerse talep burada da açılır.
                f"status=COALESCE(?, CASE WHEN status IN {CLOSED} THEN 'new' ELSE status END) "
                "WHERE id=? AND updated_at=?",
                (panel_status, hold_until, panel_id, total_price, PANEL_DECISIONS.get(panel_status),
                 request["id"], request["updated_at"]))

    def renew_panel_ref(self, request_id: int) -> Dict[str, Any]:
        """Panelde karar verilmiş kayıt değişmez; değişiklik yeni bir talep olarak gider."""
        with self._lock:
            self._conn.execute("UPDATE requests SET panel_ref=?, panel_id=NULL, panel_status='' WHERE id=?",
                               (str(uuid.uuid4()), request_id))
            return dict(self._conn.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone())

    def undo_request(self, saved: Dict[str, Any], previous: Optional[Dict[str, Any]]) -> None:
        """Panel kabul etmeyen talebi geri alır: misafirin önceki talebi varsa o
        hali geri gelir, yoksa kayıt silinir."""
        with self._lock:
            if previous and previous["id"] == saved["id"]:
                columns = [c for c in previous if c != "id"]
                self._conn.execute(f"UPDATE requests SET {', '.join(f'{c}=?' for c in columns)} WHERE id=?",
                                   [*(previous[c] for c in columns), saved["id"]])
            else:
                self._conn.execute("DELETE FROM requests WHERE id=?", (saved["id"],))

    def panel_ids(self, session_id: str) -> List[int]:
        with self._lock:
            return [row[0] for row in self._conn.execute(
                "SELECT panel_id FROM requests WHERE session_id=? AND panel_id IS NOT NULL ORDER BY id", (session_id,))]

    def competing_requests(self, session_id: str, start_date: str, end_date: str,
                           within_seconds: float = 48 * 3600) -> int:
        """Aynı geceler için başka misafirlerden gelen açık ve yeni talep sayısı."""
        with self._lock:
            return self._conn.execute(
                f"SELECT COUNT(*) FROM requests WHERE kind=? AND status NOT IN {CLOSED} AND session_id!=? "
                "AND start_date<? AND end_date>? AND updated_at>?",
                (BOOKING, session_id, end_date, start_date, self._clock() - within_seconds),
            ).fetchone()[0]

    @staticmethod
    def _guest_key(session_id: str) -> str:
        return hashlib.sha256(session_id.encode()).hexdigest()[:16]

    def delete_session_requests(self, session_id: str) -> int:
        """Misafirin taleplerini ve mesaj sayılarını siler, silinen talep sayısını döndürür."""
        with self._lock:
            self._conn.execute("DELETE FROM activity WHERE guest=?", (self._guest_key(session_id),))
            return self._conn.execute("DELETE FROM requests WHERE session_id=?", (session_id,)).rowcount

    def _delete_expired(self, now: float) -> None:
        if self.retention_days > 0:
            self._conn.execute("DELETE FROM requests WHERE updated_at<?", (now - self.retention_days * 86400,))
            oldest = datetime.fromtimestamp(now - self.retention_days * 86400, timezone.utc).strftime("%Y-%m-%d")
            self._conn.execute("DELETE FROM activity WHERE day<?", (oldest,))

    # --- Kullanım -----------------------------------------------------------

    def _day(self) -> str:
        return datetime.fromtimestamp(self._clock(), timezone.utc).strftime("%Y-%m-%d")

    def add_usage(self, model: str, prompt: int, cached: int, completion: int) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage VALUES (?, ?, 1, ?, ?, ?) ON CONFLICT(day, model) DO UPDATE SET "
                "calls=calls+1, prompt_tokens=prompt_tokens+excluded.prompt_tokens, "
                "cached_tokens=cached_tokens+excluded.cached_tokens, "
                "completion_tokens=completion_tokens+excluded.completion_tokens",
                (self._day(), model, prompt, cached, completion))

    def add_message(self, session_id: str) -> None:
        """Gelen mesajı sayar. Numara yerine özeti saklanır; özet de kişisel veri
        sayılır, bu yüzden taleplerle aynı sürede silinir."""
        with self._lock:
            self._delete_expired(self._clock())
            self._conn.execute(
                "INSERT INTO activity VALUES (?, ?, 1) ON CONFLICT(day, guest) DO UPDATE SET messages=messages+1",
                (self._day(), self._guest_key(session_id)))

    def calls_today(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COALESCE(SUM(calls), 0) FROM usage WHERE day=?",
                                      (self._day(),)).fetchone()[0]

    def stats(self, days: int = 30) -> Dict[str, Any]:
        since = self._clock() - days * 86400
        since_day = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d")
        with self._lock:
            usage = self._conn.execute(
                "SELECT model, SUM(calls) AS calls, SUM(prompt_tokens) AS prompt_tokens, "
                "SUM(cached_tokens) AS cached_tokens, SUM(completion_tokens) AS completion_tokens "
                "FROM usage WHERE day>=? GROUP BY model", (since_day,)).fetchall()
            requests = self._conn.execute(
                "SELECT kind, status, COUNT(*) AS count, COALESCE(SUM(total_price), 0) AS total_price "
                "FROM requests WHERE created_at>=? GROUP BY kind, status", (since,)).fetchall()
            guests, messages = self._conn.execute(
                "SELECT COUNT(DISTINCT guest), COALESCE(SUM(messages), 0) FROM activity WHERE day>=?",
                (since_day,)).fetchone()
        return {"days": days, "guests": guests, "messages": messages, "usage": [dict(r) for r in usage], "requests": [dict(r) for r in requests]}

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __del__(self):
        connection = getattr(self, "_conn", None)
        if connection is not None:
            connection.close()


def create_ops_store() -> OpsStore:
    import config

    path = config.OPS_DB_PATH if config.SESSION_STORE == "sqlite" else ":memory:"
    return OpsStore(path, retention_days=config.REQUEST_RETENTION_DAYS)
