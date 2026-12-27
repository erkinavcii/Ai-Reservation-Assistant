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
  - WHATSAPP_DRY_RUN=true iken cevap gönderilmez, yalnızca loglanır.
"""
import hashlib
import hmac
import json
import logging
import os
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, Optional

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

load_dotenv()

logger = logging.getLogger("whatsapp")

MAX_INCOMING_CHARS = 4000
MAX_OUTGOING_CHARS = 4096          # WhatsApp metin mesajı sınırı
SEEN_MESSAGE_LIMIT = 5000          # Meta tekrar gönderirse aynı mesaj iki kez işlenmesin
UNSUPPORTED_REPLY = ("Şu an yalnızca yazılı mesajları okuyabiliyorum. "
                     "Tarihlerinizi ve kişi sayınızı yazar mısınız? 🙏")


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes")


def _digits(value: str) -> str:
    return "".join(ch for ch in value if ch.isdigit())


def mask_number(number: str) -> str:
    """Loglarda telefon numarasının yalnızca son 4 hanesi görünür."""
    digits = _digits(number)
    return f"***{digits[-4:]}" if len(digits) > 4 else "***"


@dataclass(frozen=True)
class WhatsAppSettings:
    enabled: bool = False
    verify_token: str = ""
    app_secret: str = ""
    access_token: str = ""
    phone_number_id: str = ""
    graph_version: str = "v23.0"
    allowed_numbers: FrozenSet[str] = field(default_factory=frozenset)
    dry_run: bool = False

    @classmethod
    def from_env(cls) -> "WhatsAppSettings":
        allowed = os.getenv("WHATSAPP_ALLOWED_NUMBERS", "")
        return cls(
            enabled=_env_bool("WHATSAPP_ENABLED"),
            verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip(),
            app_secret=os.getenv("WHATSAPP_APP_SECRET", "").strip(),
            access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip(),
            phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            graph_version=os.getenv("WHATSAPP_GRAPH_VERSION", "v23.0").strip(),
            allowed_numbers=frozenset(_digits(n) for n in allowed.split(",") if _digits(n)),
            dry_run=_env_bool("WHATSAPP_DRY_RUN"),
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


def extract_messages(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Webhook gövdesinden gelen mesajları çıkarır; okundu/iletildi
    bildirimlerini (statuses) atlar."""
    out = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for message in value.get("messages") or []:
                if isinstance(message, dict) and message.get("from") and message.get("id"):
                    out.append(message)
    return out


class WhatsAppSender:
    def __init__(self, settings: WhatsAppSettings, client: Optional[httpx.Client] = None):
        self.settings = settings
        self.client = client or httpx.Client(timeout=15)

    def send_text(self, to: str, text: str) -> None:
        body = text[:MAX_OUTGOING_CHARS]
        if self.settings.dry_run:
            logger.info("[DRY RUN] %s numarasına gönderilmedi: %d karakter", mask_number(to), len(body))
            return
        url = (f"https://graph.facebook.com/{self.settings.graph_version}/"
               f"{self.settings.phone_number_id}/messages")
        response = self.client.post(
            url,
            headers={"Authorization": f"Bearer {self.settings.access_token}"},
            json={
                "messaging_product": "whatsapp",
                "to": to,
                "type": "text",
                "text": {"preview_url": False, "body": body},
            },
        )
        if response.status_code >= 400:
            # Gövde Meta'nın hata kodunu içerir; token içermez.
            logger.error("WhatsApp gönderimi başarısız (%s): %s",
                         response.status_code, response.text[:500])
            response.raise_for_status()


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

    app = FastAPI(title="AI Reservation Assistant - WhatsApp")

    def handle_message(message: Dict[str, Any]) -> None:
        number = str(message["from"])
        who = mask_number(number)
        try:
            if message.get("type") != "text":
                logger.info("%s: desteklenmeyen mesaj türü %s", who, message.get("type"))
                sender.send_text(number, UNSUPPORTED_REPLY)
                return
            text = str((message.get("text") or {}).get("body") or "").strip()
            if not text:
                return
            session = session_manager.get_or_create_session(f"wa:{_digits(number)}")
            answer = agent.process_message(session, text[:MAX_INCOMING_CHARS])
            sender.send_text(number, answer)
            logger.info("%s: cevaplandı", who)
        except Exception:
            logger.exception("%s: WhatsApp mesajı işlenemedi", who)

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

        for message in extract_messages(payload if isinstance(payload, dict) else {}):
            if settings.allowed_numbers and _digits(str(message["from"])) not in settings.allowed_numbers:
                logger.info("%s izinli numaralarda değil, atlandı", mask_number(str(message["from"])))
                continue
            if not seen.first_time(str(message["id"])):
                continue
            # Meta 200'ü hızlı bekler; LLM çağrısı arka planda yapılır.
            background.add_task(handle_message, message)
        return {"status": "ok"}

    return app


def main() -> None:
    import uvicorn
    import availability_backend
    import config

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = WhatsAppSettings.from_env()
    problems = settings.problems() + config.llm_problems() + availability_backend.config_problems()
    if problems:
        for problem in problems:
            print(problem)
        sys.exit(1)
    if settings.dry_run:
        print("WHATSAPP_DRY_RUN açık: cevaplar gönderilmeyecek, yalnızca loglanacak.")
    if settings.allowed_numbers:
        print(f"Yalnızca {len(settings.allowed_numbers)} izinli numaraya cevap verilecek.")
    port = int(os.getenv("WHATSAPP_PORT", os.getenv("PORT", "8001")))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run(create_app(settings), host=host, port=port)


if __name__ == "__main__":
    main()
