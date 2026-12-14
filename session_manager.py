from typing import Dict, List, Any
import threading
import time

# Sistem mesajı hariç tutulacak en fazla mesaj sayısı
MAX_HISTORY_MESSAGES = 30


class ChatSession:
    def __init__(self, session_id: str):
        self.session_id = session_id
        # OpenAI formatındaki mesaj geçmişi. Her öğe düz bir dict olmalıdır.
        self.messages: List[Dict[str, Any]] = []
        # Model tarafından çıkarılan rezervasyon parametreleri
        self.state: Dict[str, Any] = {
            "start_date": None,
            "end_date": None,
            "guest_count": None
        }
        self.last_activity = time.time()
        # Aynı müşteriden aynı anda gelen iki mesajın geçmişi bozmasını engeller
        self.lock = threading.Lock()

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

        cut = len(other_msgs) - MAX_HISTORY_MESSAGES
        while cut < len(other_msgs) and other_msgs[cut].get("role") != "user":
            cut += 1
        if cut >= len(other_msgs):
            # Uygun kesme noktası yok (ör. uzun bir araç zinciri); dokunma.
            return
        self.messages = system_msgs[:1] + other_msgs[cut:]

    def clear(self):
        self.messages = []
        self.state = {
            "start_date": None,
            "end_date": None,
            "guest_count": None
        }
        self.last_activity = time.time()


class SessionManager:
    def __init__(self):
        self.sessions: Dict[str, ChatSession] = {}
        self._lock = threading.Lock()

    def get_or_create_session(self, session_id: str) -> ChatSession:
        with self._lock:
            if session_id not in self.sessions:
                self.sessions[session_id] = ChatSession(session_id)
            return self.sessions[session_id]

    def delete_session(self, session_id: str):
        with self._lock:
            self.sessions.pop(session_id, None)

    # Süresi geçen oturumları temizlemek için bir yardımcı metot
    def cleanup_old_sessions(self, max_idle_seconds: int = 3600):
        now = time.time()
        with self._lock:
            expired_keys = [
                k for k, v in self.sessions.items()
                if now - v.last_activity > max_idle_seconds
            ]
            for k in expired_keys:
                del self.sessions[k]
