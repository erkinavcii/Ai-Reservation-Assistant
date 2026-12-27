from typing import Dict, List, Any, Optional
import logging
import threading
import time

logger = logging.getLogger("session_manager")

# Sistem mesajı hariç tutulacak en fazla mesaj sayısı
MAX_HISTORY_MESSAGES = 30
# Sınır aşılınca geçmiş bu sayıya iner. Her mesajda bir mesaj düşürmek,
# sağlayıcının önek önbelleğini her seferinde boşa çıkarırdı.
TRIM_TO_MESSAGES = 16


def _empty_state() -> Dict[str, Any]:
    return {"start_date": None, "end_date": None, "guest_count": None}


class ChatSession:
    def __init__(self, session_id: str):
        self.session_id = session_id
        # OpenAI formatındaki mesaj geçmişi. Her öğe düz bir dict olmalıdır.
        self.messages: List[Dict[str, Any]] = []
        # Model tarafından çıkarılan rezervasyon parametreleri
        self.state: Dict[str, Any] = _empty_state()
        self.last_activity = time.time()
        # Aynı müşteriden aynı anda gelen iki mesajın geçmişi bozmasını engeller
        self.lock = threading.Lock()
        # Kalıcı depo varsa SessionManager bunu bağlar; yoksa save() bir şey yapmaz.
        self._store = None

    def save(self):
        """Oturumu kalıcı depoya yazar. Depo hatası sohbeti durdurmaz."""
        if self._store is None:
            return
        try:
            self._store.save(self.session_id, self.messages, self.state, self.last_activity)
        except Exception:
            logger.exception("Oturum kaydedilemedi")

    def contact(self) -> str:
        """WhatsApp oturumunda misafirin numarası; diğer kanallarda boş."""
        phone = self.state.get("phone")
        return f"+{phone}" if phone else ""

    def set_system_prompt(self, content: str):
        message = {"role": "system", "content": content}
        if self.messages and self.messages[0].get("role") == "system":
            self.messages[0] = message
        else:
            self.messages.insert(0, message)

    def known_details(self) -> str:
        """Geçmiş kısaltıldıysa artık mesajlarda görünmeyen bilgiler."""
        if not self.state.get("trimmed"):
            return ""
        labels = (("start_date", "giriş"), ("end_date", "çıkış"), ("guest_count", "kişi"))
        return ", ".join(f"{label} {self.state[key]}" for key, label in labels if self.state.get(key))

    def keep_last_user_message(self):
        """Geçmişi sistem promptu ve son misafir mesajına indirir."""
        system = [m for m in self.messages if m.get("role") == "system"][:1]
        users = [m for m in self.messages if m.get("role") == "user"]
        self.messages = system + users[-1:]
        self.state["trimmed"] = True

    def add_message(self, role: str, content: str):
        self.append({"role": role, "content": content})

    def append(self, message: Dict[str, Any]):
        if not isinstance(message, dict):
            raise TypeError("Mesaj geçmişine yalnızca dict eklenebilir.")
        self.messages.append(message)
        self.last_activity = time.time()
        self._trim()

    def _trim(self):
        """Geçmişi kısaltır ama bir araç (tool) yanıtını, onu isteyen asistan
        mesajından asla ayırmaz. Kesme noktası her zaman bir kullanıcı
        mesajıdır; aksi halde API sahipsiz 'tool' mesajı yüzünden hata verir."""
        system_msgs = [m for m in self.messages if m.get("role") == "system"]
        other_msgs = [m for m in self.messages if m.get("role") != "system"]
        if len(other_msgs) <= MAX_HISTORY_MESSAGES:
            return

        cut = len(other_msgs) - TRIM_TO_MESSAGES
        while cut < len(other_msgs) and other_msgs[cut].get("role") != "user":
            cut += 1
        if cut >= len(other_msgs):
            # Uygun kesme noktası yok (ör. uzun bir araç zinciri); dokunma.
            return
        self.messages = system_msgs[:1] + other_msgs[cut:]
        self.state["trimmed"] = True

    def clear(self):
        self.messages = []
        self.state = _empty_state()
        self.last_activity = time.time()
        self.save()


class SessionManager:
    """Oturumları bellekte tutar; store verilirse kalıcı depodan yükler.

    retention_seconds: bu süredir hareketsiz konuşmalar silinir (kişisel veri
    gereğinden uzun saklanmasın). None ise süresiz.
    """

    CLEANUP_INTERVAL_SECONDS = 3600

    def __init__(self, store=None, retention_seconds: Optional[float] = None,
                 clock=time.time):
        self.sessions: Dict[str, ChatSession] = {}
        self._lock = threading.Lock()
        self.store = store
        self.retention_seconds = retention_seconds
        self._clock = clock
        self._last_cleanup = 0.0

    def _expired(self, last_activity: float) -> bool:
        return (self.retention_seconds is not None
                and self._clock() - last_activity > self.retention_seconds)

    def get_or_create_session(self, session_id: str) -> ChatSession:
        with self._lock:
            self._maybe_cleanup()
            session = self.sessions.get(session_id)
            if session is not None and self._expired(session.last_activity):
                session = None
                self.sessions.pop(session_id, None)
            if session is None:
                session = ChatSession(session_id)
                session._store = self.store
                if self.store is not None:
                    loaded = self.store.load(session_id)
                    if loaded is not None and not self._expired(loaded[2]):
                        session.messages, session.state, session.last_activity = loaded
                self.sessions[session_id] = session
            return session

    def delete_session(self, session_id: str):
        with self._lock:
            self.sessions.pop(session_id, None)
            if self.store is not None:
                self.store.delete(session_id)

    def _maybe_cleanup(self):
        now = self._clock()
        if self.retention_seconds is None or now - self._last_cleanup < self.CLEANUP_INTERVAL_SECONDS:
            return
        self._last_cleanup = now
        cutoff = now - self.retention_seconds
        for key in [k for k, v in self.sessions.items() if v.last_activity < cutoff]:
            del self.sessions[key]
        if self.store is not None:
            try:
                removed = self.store.delete_older_than(cutoff)
                if removed:
                    logger.info("%d eski konuşma silindi", removed)
            except Exception:
                logger.exception("Eski konuşmalar silinemedi")

    # Süresi geçen oturumları bellekten atmak için bir yardımcı metot.
    # Kalıcı depodaki kayıtlar silinmez; gerekirse tekrar yüklenir.
    def cleanup_old_sessions(self, max_idle_seconds: int = 3600):
        now = self._clock()
        with self._lock:
            expired_keys = [
                k for k, v in self.sessions.items()
                if now - v.last_activity > max_idle_seconds
            ]
            for k in expired_keys:
                del self.sessions[k]


def create_session_manager() -> SessionManager:
    """Ayarlara göre (SESSION_STORE, SESSION_DB_PATH, SESSION_RETENTION_DAYS)
    SessionManager kurar."""
    import config

    retention = config.SESSION_RETENTION_DAYS * 86400 if config.SESSION_RETENTION_DAYS > 0 else None
    if config.SESSION_STORE == "sqlite":
        from session_store import SQLiteSessionStore
        return SessionManager(store=SQLiteSessionStore(config.SESSION_DB_PATH),
                              retention_seconds=retention)
    if config.SESSION_STORE != "memory":
        raise ValueError(f"SESSION_STORE '{config.SESSION_STORE}' geçersiz; 'sqlite' veya 'memory' olmalı.")
    return SessionManager(retention_seconds=retention)
