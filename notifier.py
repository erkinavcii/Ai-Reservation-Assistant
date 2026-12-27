"""Tesis yetkilisine haber verme.

Misafire "yetkiliye ilettim" denebilmesi için talebin birine ulaşması gerekir.
OWNER_NOTIFY:
  log       yalnızca kaydeder; talepler /requests ile elle takip edilir (varsayılan)
  telegram  OWNER_TELEGRAM_BOT_TOKEN ve OWNER_TELEGRAM_CHAT_ID'ye mesaj atar
  webhook   OWNER_WEBHOOK_URL adresine JSON gönderir

Bu dosya misafire hiçbir şey göndermez.
"""
import logging
import threading
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

import config
from texts import format_money

logger = logging.getLogger("notifier")

CHANNELS = ("log", "telegram", "webhook")

REASONS = {
    "cancel_or_change": "İptal veya değişiklik isteği",
    "discount": "İndirim isteği",
    "complaint": "Şikâyet",
    "human": "Yetkiliyle görüşmek istiyor",
    "question": "Cevabı bilinmeyen soru",
    "blocked_reply": "Asistanın cevabı denetimden geçmedi",
    "system_error": "Sistem hatası, misafir cevapsız kaldı",
    "limit": "Çok fazla mesaj, asistan durdu",
}


def config_problems() -> List[str]:
    kind = config.OWNER_NOTIFY
    if kind not in CHANNELS:
        return [f"OWNER_NOTIFY '{kind}' geçersiz; {', '.join(CHANNELS)} olmalı."]
    if kind == "telegram" and not (config.OWNER_TELEGRAM_BOT_TOKEN and config.OWNER_TELEGRAM_CHAT_ID):
        return ["OWNER_NOTIFY=telegram için OWNER_TELEGRAM_BOT_TOKEN ve OWNER_TELEGRAM_CHAT_ID gerekli."]
    if kind == "webhook":
        url = urlparse(config.OWNER_WEBHOOK_URL)
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
            return ["OWNER_WEBHOOK_URL https olmalı."]
    return []


def format_request(request: Dict[str, Any]) -> str:
    """Yetkiliye giden Türkçe özet."""
    lines = [f"Yeni rezervasyon talebi #{request['id']}" if request["kind"] == "booking"
             else f"{REASONS.get(request.get('reason'), 'Yetkili gerekiyor')} #{request['id']}"]
    if request.get("start_date") and request.get("end_date"):
        lines.append(f"Tarih: {request['start_date']} – {request['end_date']}")
    if request.get("guest_count"):
        lines.append(f"Kişi: {request['guest_count']}")
    if request.get("total_price"):
        lines.append(f"Takvimdeki fiyat: {format_money(request['total_price'], 'tr')}")
    for key, label in (("guest_name", "Misafir"), ("contact", "İletişim"), ("language", "Dil"), ("note", "Not")):
        if request.get(key):
            lines.append(f"{label}: {request[key]}")
    if request.get("panel_hold_until"):
        until = datetime.fromisoformat(request["panel_hold_until"]).astimezone(ZoneInfo(config.TIMEZONE))
        lines.append(f"Tarihler {until:%d.%m.%Y %H:%M} saatine kadar kapalı; onaylamazsan yeniden açılır")
    if request.get("panel_error"):
        lines.append(f"Panele yazılamadı, elle ekleyin: {request['panel_error']}")
    return "\n".join(lines)


class OwnerNotifier:
    def __init__(self, store: Any, client: Optional[httpx.Client] = None,
                 run: Optional[Callable[[Callable[[], None]], None]] = None):
        self.store = store
        self.client = client or httpx.Client(timeout=10)
        # Misafir, yetkiliye giden bildirimi beklemesin.
        self._run = run or (lambda job: threading.Thread(target=job, daemon=True).start())

    def notify(self, request: Dict[str, Any]) -> None:
        self._run(lambda: self._deliver(request))

    def _deliver(self, request: Dict[str, Any]) -> None:
        try:
            if config.OWNER_NOTIFY == "telegram":
                response = self.client.post(
                    f"https://api.telegram.org/bot{config.OWNER_TELEGRAM_BOT_TOKEN}/sendMessage",
                    json={"chat_id": config.OWNER_TELEGRAM_CHAT_ID, "text": format_request(request)})
            elif config.OWNER_NOTIFY == "webhook":
                fields = {k: v for k, v in request.items()
                          if k not in ("session_id", "changed", "notified", "panel_ref", "panel_id", "panel_status")}
                response = self.client.post(config.OWNER_WEBHOOK_URL,
                                            json={"text": format_request(request), "request": fields})
            else:
                logger.warning("Talep #%s kaydedildi; OWNER_NOTIFY=log olduğu için kimseye haber gitmedi.", request["id"])
                return
            if response.status_code >= 400:
                logger.error("Talep #%s için yetkiliye haber verilemedi: HTTP %s", request["id"], response.status_code)
                return
            self.store.mark_notified(request["id"])
        except Exception as e:
            # İstisna metni adres içinde bot anahtarını taşıyabilir; yalnızca türü yazılır.
            logger.error("Talep #%s için yetkiliye haber verilemedi: %s", request["id"], type(e).__name__)
