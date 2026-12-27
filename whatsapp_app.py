"""WhatsApp Cloud API modu.

Mevcut /chat API'sine ve CLI'ya dokunmayan, ayrı çalışan bir giriş noktasıdır:

    python whatsapp_app.py            # WHATSAPP_ENABLED=true olmalı

Meta'nın webhook'u buraya gelir, mesaj aynı ReservationAgent ile işlenir ve
cevap WhatsApp Cloud API ile gönderilir.

Güvenlik:
  - GET /whatsapp/webhook  : Meta'nın abonelik doğrulaması (WHATSAPP_VERIFY_TOKEN)
  - POST /whatsapp/webhook : X-Hub-Signature-256 imzası WHATSAPP_APP_SECRET ile
                             doğrulanmadan hiçbir mesaj işlenmez.
  - WHATSAPP_ALLOWED_NUMBERS doluysa yalnızca o numaralara cevap verilir
    (deneme aşaması için).
  - WHATSAPP_DRY_RUN=true iken cevap gönderilmez, panele talep yazılmaz;
    yalnızca loglanır.

Davranış:
  - Art arda gelen kısa mesajlar birkaç saniye beklenip tek seferde cevaplanır.
    Hem model hem WhatsApp ücreti (ayda 1000 ücretsiz yanıttan sonrası) düşer.
  - Yetkili, WhatsApp Business uygulamasından misafire kendisi yazarsa asistan
    o konuşmada WHATSAPP_TAKEOVER_HOURS saat susar.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, Optional

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

import texts
from log_utils import mask_id, setup_logging

load_dotenv()

logger = logging.getLogger("whatsapp")

MAX_INCOMING_CHARS = 4000
MAX_OUTGOING_CHARS = 4096          # WhatsApp metin mesajı sınırı
SEEN_MESSAGE_LIMIT = 5000          # Meta tekrar gönderirse aynı mesaj iki kez işlenmesin
MAX_BATCH_WAIT_SECONDS = 15.0      # Misafir yazmaya devam etse de en fazla bu kadar beklenir
# Cevap gerektirmeyen türler; "yalnızca yazılı mesaj" uyarısı bunlara gönderilmez
SILENT_TYPES = frozenset({"reaction", "system", "ephemeral", "unsupported"})


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes")


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


@dataclass(frozen=True)
class WhatsAppSettings:
    enabled: bool = False
    verify_token: str = ""
    app_secret: str = ""
    access_token: str = ""
    phone_number_id: str = ""
    graph_version: str = "v26.0"
    allowed_numbers: FrozenSet[str] = field(default_factory=frozenset)
    dry_run: bool = False
    batch_seconds: float = 4.0
    takeover_hours: float = 12.0

    @classmethod
    def from_env(cls) -> "WhatsAppSettings":
        allowed = os.getenv("WHATSAPP_ALLOWED_NUMBERS", "")
        return cls(
            enabled=_env_bool("WHATSAPP_ENABLED"),
            verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip(),
            app_secret=os.getenv("WHATSAPP_APP_SECRET", "").strip(),
            access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip(),
            phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            graph_version=os.getenv("WHATSAPP_GRAPH_VERSION", "v26.0").strip(),
            allowed_numbers=frozenset(_digits(n) for n in allowed.split(",") if _digits(n)),
            dry_run=_env_bool("WHATSAPP_DRY_RUN"),
            batch_seconds=float(os.getenv("WHATSAPP_BATCH_SECONDS", "4")),
            takeover_hours=float(os.getenv("WHATSAPP_TAKEOVER_HOURS", "12")),
        )

    def problems(self) -> List[str]:
        if not self.enabled:
            return ["WHATSAPP_ENABLED=true değil; WhatsApp modu kapalı."]
        missing = [name for name, value in (
            ("WHATSAPP_VERIFY_TOKEN", self.verify_token),
            ("WHATSAPP_APP_SECRET", self.app_secret),
        ) if not value]
        if not self.dry_run:
            missing += [name for name, value in (
                ("WHATSAPP_ACCESS_TOKEN", self.access_token),
                ("WHATSAPP_PHONE_NUMBER_ID", self.phone_number_id),
            ) if not value]
        return [f"{name} eksik." for name in missing]


def verify_signature(app_secret: str, body: bytes, header: Optional[str]) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip())


def _changes(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for entry in payload.get("entry") or []:
        for change in (entry.get("changes") or [] if isinstance(entry, dict) else []):
            if isinstance(change, dict) and isinstance(change.get("value"), dict):
                out.append(change["value"])
    return out


def extract_messages(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Webhook gövdesinden gelen mesajları çıkarır; okundu/iletildi
    bildirimlerini (statuses) atlar. Kullanıcı adı kullanan misafirlerde
    'from' (numara) gelmeyebilir; o zaman 'from_user_id' yeterlidir."""
    return [m for value in _changes(payload) for m in value.get("messages") or []
            if isinstance(m, dict) and m.get("id") and (m.get("from") or m.get("from_user_id"))]


def extract_owner_messages(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Yetkilinin WhatsApp Business uygulamasından yazdığı mesajlar
    (smb_message_echoes). Silme ve düzenleme olayları sayılmaz."""
    return [m for value in _changes(payload) for m in value.get("message_echoes") or []
            if isinstance(m, dict) and (m.get("to") or m.get("to_user_id"))
            and m.get("type") not in ("revoke", "edit")]


def to_whatsapp(text: str) -> str:
    """Modelin Markdown'ını WhatsApp'ın biçimine çevirir."""
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    text = re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", text, flags=re.M)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1: \2", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_text(text: str, limit: int = MAX_OUTGOING_CHARS) -> List[str]:
    """Uzun metni paragraf, satır veya kelime sınırından böler."""
    parts = []
    while len(text) > limit:
        cuts = (text.rfind(separator, limit // 2, limit) for separator in ("\n\n", "\n", " "))
        cut = next((c for c in cuts if c > 0), limit)
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


@dataclass(frozen=True)
class Recipient:
    """Misafirin adresi: varsa numarası, yoksa işletmeye özel kullanıcı kimliği."""
    phone: str = ""
    user_id: str = ""

    @classmethod
    def of(cls, message: Dict[str, Any]) -> "Recipient":
        return cls(phone=_digits(str(message.get("from") or "")), user_id=str(message.get("from_user_id") or ""))

    @property
    def session_id(self) -> str:
        # Numara bazı mesajlarda gelip bazılarında gelmeyebilir; kimlik hep aynıdır.
        return f"wa:{self.user_id or self.phone}"

    def address(self) -> Dict[str, str]:
        return {"to": self.phone} if self.phone else {"recipient": self.user_id}


class WhatsAppSender:
    def __init__(self, settings: WhatsAppSettings, client: Optional[httpx.Client] = None):
        self.settings = settings
        self.client = client or httpx.Client(timeout=15)

    def _post(self, body: Dict[str, Any]) -> httpx.Response:
        url = (f"https://graph.facebook.com/{self.settings.graph_version}/"
               f"{self.settings.phone_number_id}/messages")
        return self.client.post(url, headers={"Authorization": f"Bearer {self.settings.access_token}"},
                                json={"messaging_product": "whatsapp", **body})

    def send_text(self, to: Recipient, text: str) -> None:
        who = mask_id(to.session_id)
        for body in split_text(to_whatsapp(text)):
            if self.settings.dry_run:
                logger.info("[DRY RUN] %s: gönderilmedi (%d karakter)", who, len(body))
                continue
            response = self._post({"recipient_type": "individual", **to.address(), "type": "text",
                                   "text": {"preview_url": False, "body": body}})
            if response.status_code >= 400:
                # Gövde Meta'nın hata kodunu içerir; token içermez.
                logger.error("WhatsApp gönderimi başarısız (%s): %s",
                             response.status_code, response.text[:500])
                response.raise_for_status()

    def mark_read(self, message_id: str) -> None:
        """Mesajı okundu yapar ve "yazıyor" gösterir. Hata cevabı engellemez."""
        if self.settings.dry_run:
            return
        try:
            self._post({"status": "read", "message_id": message_id, "typing_indicator": {"type": "text"}})
        except httpx.HTTPError as e:
            logger.warning("Okundu bilgisi gönderilemedi: %s", type(e).__name__)


class MessageBatcher:
    """Bir misafirin art arda yazdığı mesajları tek seferde işler.

    Son mesajdan sonra delay saniye sessizlik beklenir. delay 0 ise mesaj
    hemen, çağıranın iş parçacığında işlenir (testler)."""

    def __init__(self, delay: float, handler: Callable[[str, List[Any]], None],
                 max_wait: float = MAX_BATCH_WAIT_SECONDS):
        self.delay = delay
        self.max_wait = max_wait
        self.handler = handler
        self._pending: Dict[str, List[Any]] = {}
        self._first_at: Dict[str, float] = {}
        self._timers: Dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def add(self, key: str, item: Any) -> None:
        if self.delay <= 0:
            self.handler(key, [item])
            return
        with self._lock:
            self._pending.setdefault(key, []).append(item)
            first = self._first_at.setdefault(key, time.monotonic())
            old = self._timers.pop(key, None)
            if old:
                old.cancel()
            wait = min(self.delay, max(0.0, first + self.max_wait - time.monotonic()))
            timer = threading.Timer(wait, self.flush, args=(key,))
            timer.daemon = True
            self._timers[key] = timer
            timer.start()

    def flush(self, key: str) -> None:
        with self._lock:
            items = self._pending.pop(key, [])
            self._first_at.pop(key, None)
            timer = self._timers.pop(key, None)
            if timer:
                timer.cancel()
        if items:
            self.handler(key, items)

    def flush_all(self) -> None:
        """Sunucu kapanırken bekleyen mesajlar cevapsız kalmasın."""
        for key in list(self._pending):
            self.flush(key)


class _SeenIds:
    def __init__(self, limit: int = SEEN_MESSAGE_LIMIT):
        self.limit = limit
        self._ids: "OrderedDict[str, None]" = OrderedDict()
        self._lock = threading.Lock()

    def first_time(self, message_id: str) -> bool:
        with self._lock:
            if message_id in self._ids:
                return False
            self._ids[message_id] = None
            while len(self._ids) > self.limit:
                self._ids.popitem(last=False)
            return True


def create_app(settings: Optional[WhatsAppSettings] = None,
               agent: Any = None,
               session_manager: Any = None,
               sender: Optional[WhatsAppSender] = None) -> FastAPI:
    settings = settings or WhatsAppSettings.from_env()
    if agent is None:
        from agent import ReservationAgent
        agent = ReservationAgent()
    if session_manager is None:
        from session_manager import create_session_manager
        session_manager = create_session_manager()
    sender = sender or WhatsAppSender(settings)
    seen = _SeenIds()
    # Numara -> oturum. Yetkilinin mesajı yalnızca numarayla gelirse doğru konuşma bulunur.
    session_by_phone: Dict[str, str] = {}

    def handle_batch(session_id: str, messages: List[Dict[str, Any]]) -> None:
        who = mask_id(session_id)
        to = Recipient.of(messages[-1])
        try:
            session = session_manager.get_or_create_session(session_id)
            if to.phone:
                session.state["phone"] = to.phone
                session_by_phone[to.phone] = session_id
            if session.state.get("paused_until", 0) > time.time():
                logger.info("%s: konuşma yetkilide, asistan cevap vermedi", who)
                return
            body = "\n".join(filter(None, (
                str((m.get("text") or {}).get("body") or "").strip() for m in messages if m.get("type") == "text")))
            if not body:
                kinds = {str(m.get("type")) for m in messages}
                if kinds <= SILENT_TYPES | {"text"}:
                    return
                logger.info("%s: desteklenmeyen mesaj türü %s", who, ", ".join(sorted(kinds)))
                sender.send_text(to, texts.text("unsupported", session.state.get("language")))
                return
            sender.mark_read(str(messages[-1]["id"]))
            answer = agent.process_message(session, body[:MAX_INCOMING_CHARS])
            if answer:
                sender.send_text(to, answer)
                logger.info("%s: cevaplandı", who)
        except Exception:
            logger.exception("%s: WhatsApp mesajı işlenemedi", who)

    batcher = MessageBatcher(settings.batch_seconds, handle_batch)

    def pause_for_owner(message: Dict[str, Any]) -> None:
        """Yetkili konuşmaya girdi; iki ayrı cevap gitmesin diye asistan susar."""
        phone = _digits(str(message.get("to") or ""))
        session_id = (f"wa:{message['to_user_id']}" if message.get("to_user_id")
                      else session_by_phone.get(phone, f"wa:{phone}"))
        session = session_manager.get_or_create_session(session_id)
        with session.lock:
            session.state["paused_until"] = time.time() + settings.takeover_hours * 3600
            session.save()
        logger.info("%s: yetkili yazdı, asistan %g saat susacak", mask_id(session_id), settings.takeover_hours)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        import availability_backend
        availability_backend.warm_up()
        import panel_sync
        # Kuru denemede hiçbir yere yazılmaz; talepler yalnızca kayıtta kalır.
        panel = None if settings.dry_run else panel_sync.create_panel_sync(agent.store, agent.notifier)
        if panel:
            agent.panel = panel
            panel.start()
        yield
        batcher.flush_all()
        if panel:
            panel.stop()

    app = FastAPI(title="AI Reservation Assistant - WhatsApp", lifespan=lifespan)

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "whatsapp", "dry_run": settings.dry_run}

    @app.get("/whatsapp/webhook", response_class=PlainTextResponse)
    def verify(request: Request):
        params = request.query_params
        token = params.get("hub.verify_token") or ""
        if (params.get("hub.mode") == "subscribe" and settings.verify_token
                and hmac.compare_digest(token.encode(), settings.verify_token.encode())):
            return params.get("hub.challenge") or ""
        raise HTTPException(status_code=403, detail="Doğrulama başarısız.")

    @app.post("/whatsapp/webhook")
    async def receive(request: Request, background: BackgroundTasks):
        body = await request.body()
        if not verify_signature(settings.app_secret, body,
                                request.headers.get("X-Hub-Signature-256")):
            raise HTTPException(status_code=401, detail="Geçersiz imza.")
        try:
            payload = json.loads(body)
        except ValueError:
            raise HTTPException(status_code=400, detail="Geçersiz JSON.")

        payload = payload if isinstance(payload, dict) else {}
        if settings.takeover_hours > 0:
            for message in extract_owner_messages(payload):
                background.add_task(pause_for_owner, message)
        for message in extract_messages(payload):
            guest = Recipient.of(message)
            if settings.allowed_numbers and guest.phone not in settings.allowed_numbers:
                logger.info("%s izinli numaralarda değil, atlandı", mask_id(guest.session_id))
                continue
            if not seen.first_time(str(message["id"])):
                continue
            # Meta 200'ü hızlı bekler; model çağrısı arka planda yapılır.
            background.add_task(batcher.add, guest.session_id, message)
        return {"status": "ok"}

    return app


def main() -> None:
    import uvicorn
    import availability_backend
    import config
    import notifier
    import panel_sync

    setup_logging()
    settings = WhatsAppSettings.from_env()
    problems = (settings.problems() + config.llm_problems() + availability_backend.config_problems()
                + panel_sync.config_problems() + notifier.config_problems())
    if not settings.dry_run and config.OWNER_NOTIFY == "log":
        # Asistan misafire "yetkiliye ilettim" diyor; bu sözün birine ulaşması gerekir.
        problems.append("OWNER_NOTIFY=telegram veya webhook olmalı; yoksa talepler kimseye ulaşmaz.")
    if problems:
        for problem in problems:
            print(problem)
        sys.exit(1)
    if settings.dry_run:
        print("WHATSAPP_DRY_RUN açık: cevaplar gönderilmeyecek, yalnızca loglanacak.")
    if settings.allowed_numbers:
        print(f"Yalnızca {len(settings.allowed_numbers)} izinli numaraya cevap verilecek.")
    if _env_bool("PREFLIGHT_ON_START"):
        # Komut satırı olmayan sunucularda ayarların doğruluğu loglardan görülsün.
        import preflight
        threading.Thread(target=lambda: print(preflight.report(preflight.run_checks()), flush=True), daemon=True).start()
    port = int(os.getenv("WHATSAPP_PORT", os.getenv("PORT", "8001")))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run(create_app(settings), host=host, port=port)


if __name__ == "__main__":
    main()
