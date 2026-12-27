"""Rezervasyon taleplerini otel-projesi paneline yazar ve oradaki kararı okur.

  POST {OTEL_API_BASE_URL}/api/asistan/talepler/          talebi açar veya günceller
  GET  {OTEL_API_BASE_URL}/api/asistan/talepler/?ref=...  bekliyor, onaylandı, reddedildi, iptal

Panel yalnızca bekleyen talep kabul eder; onayı yetkili panelde verir. Panelde
"Asistanın aldığı tarihleri hemen kapat" açıksa geceler hold_until saatine kadar
sitede ve iCal'de kapalı tutulur. Bağlantı koparsa talep burada durur ve PANEL_SYNC_MINUTES aralıkla yeniden denenir.
Bu dosya misafire hiçbir şey göndermez.
"""
import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx

import availability_backend
import config

logger = logging.getLogger("panel_sync")

MIN_KEY_LENGTH = 32
# Render'ın ücretsiz sunucusu uykudan yaklaşık bir dakikada uyanır; arka planda beklenir.
BACKGROUND_TIMEOUT = 90.0
# Misafir cevap beklerken panel bundan uzun beklenmez.
GUEST_WAITING_TIMEOUT = 8.0
REFRESH_EVERY_SECONDS = 20
MAX_REFS = 100

SENT, REFUSED, LATER = "sent", "refused", "later"


def config_problems() -> List[str]:
    if not config.OTEL_ASSISTANT_KEY:
        return []
    problems = []
    if config.AVAILABILITY_BACKEND != "otel":
        problems.append("OTEL_ASSISTANT_KEY dolu ama AVAILABILITY_BACKEND=otel değil; "
                        "deneme takviminden gelen talepler panele yazılmamalı.")
    if len(config.OTEL_ASSISTANT_KEY) < MIN_KEY_LENGTH:
        problems.append(f"OTEL_ASSISTANT_KEY en az {MIN_KEY_LENGTH} karakter olmalı.")
    return problems


def _refusal(response: httpx.Response) -> str:
    """Panelin doğrulama hatasındaki cümleler (misafir bilgisi içermez)."""
    try:
        data = response.json()
    except ValueError:
        return ""
    values = data.values() if isinstance(data, dict) else []
    return " ".join(str(item) for value in values for item in (value if isinstance(value, list) else [value]))[:300]


class PanelSync:
    def __init__(self, store: Any, notifier: Any, base_url: str, slug: str, key: str,
                 client: Optional[httpx.Client] = None, clock: Callable[[], float] = time.time,
                 run: Optional[Callable[[Callable[[], None]], None]] = None):
        self.store = store
        self.notifier = notifier
        self.slug = slug
        self.url = f"{base_url.rstrip('/')}/api/asistan/talepler/"
        self.clock = clock
        self._headers = {"X-Assistant-Key": key, "Accept": "application/json"}
        self._client = client or httpx.Client()
        self._run = run or (lambda job: threading.Thread(target=job, daemon=True).start())
        self._push_lock = threading.Lock()
        self._refreshed_at: Dict[str, float] = {}
        self._stop = threading.Event()

    def _today(self) -> str:
        return datetime.fromtimestamp(self.clock(), ZoneInfo(config.TIMEZONE)).date().isoformat()

    # --- Yazma --------------------------------------------------------------

    def send_soon(self) -> None:
        """Bekleyen talepleri arka planda gönderir; misafir beklemez."""
        self._run(self.send_waiting)

    def send_waiting(self) -> None:
        with self._push_lock:
            for request in self.store.unsent_to_panel(self._today()):
                outcome, reason = self._send(request, BACKGROUND_TIMEOUT)
                if outcome == LATER:
                    return
                if outcome == REFUSED:
                    # Misafire "iletildi" denmişti; yetkili elle ilgilenmeli.
                    self.store.set_panel_result(request, "refused")
                    self.notifier.notify({**request, "panel_error": reason or "Panel talebi kabul etmedi."})

    def send_now(self, request: Dict[str, Any]) -> Tuple[str, str]:
        """Misafir beklerken gönderir ve (sonuç, panelin gerekçesi) döner. Panel
        cevap vermezse talep kaybolmaz, arka planda yeniden denenir."""
        outcome, reason = LATER, ""
        if self._push_lock.acquire(timeout=GUEST_WAITING_TIMEOUT):
            try:
                outcome, reason = self._send(request, GUEST_WAITING_TIMEOUT)
            finally:
                self._push_lock.release()
        if outcome == LATER:
            self.send_soon()
        return outcome, reason

    def _post(self, request: Dict[str, Any], timeout: float) -> httpx.Response:
        contact = request["contact"]
        is_email = "@" in contact
        return self._client.post(self.url, headers=self._headers, timeout=timeout, json={
            "ref": request["panel_ref"], "property": self.slug, "guest_name": request["guest_name"],
            "guest_email": contact if is_email else "", "guest_phone": "" if is_email else contact[:20],
            "check_in_date": request["start_date"], "check_out_date": request["end_date"],
            "guests_count": request["guest_count"], "note": request["note"], "quoted_price": request["total_price"]})

    def _send(self, request: Dict[str, Any], timeout: float) -> Tuple[str, str]:
        try:
            return self._send_once(request, timeout)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            logger.warning("Panele ulaşılamadı, talep #%s sonra denenecek: %s", request["id"], type(e).__name__)
            return LATER, ""

    def _send_once(self, request: Dict[str, Any], timeout: float) -> Tuple[str, str]:
        response = self._post(request, timeout)
        if response.status_code == 409:
            decided = response.json()
            if (decided.get("check_in_date"), decided.get("check_out_date")) == (request["start_date"], request["end_date"]):
                self._apply(request, decided)
                return SENT, ""
            # Yetkili karar verdikten sonra misafir tarihi değiştirdi.
            request = self.store.renew_panel_ref(request["id"])
            earlier = f"Önceki talebi panelde #{decided.get('id')}."
            response = self._post({**request, "note": f"{earlier} {request['note']}".strip()}, timeout)
        if response.status_code in (200, 201):
            self._apply(request, response.json())
            availability_backend.forget_calendar()
            logger.info("Talep #%s panele yazıldı", request["id"])
            return SENT, ""
        if response.status_code == 400:
            reason = _refusal(response)
            logger.warning("Panel talep #%s için hayır dedi: %s", request["id"], reason)
            return REFUSED, reason
        logger.error("Talep panele yazılamadı: HTTP %s. Adresi, OTEL_PROPERTY_SLUG ve OTEL_ASSISTANT_KEY "
                     "ayarlarını kontrol edin.", response.status_code)
        return LATER, ""

    def _apply(self, request: Dict[str, Any], panel: Dict[str, Any]) -> None:
        price = panel.get("total_price")
        self.store.set_panel_result(request, str(panel["status"]), panel.get("id"),
                                    float(price) if price is not None else None, panel.get("hold_until") or "")

    # --- Okuma --------------------------------------------------------------

    def refresh(self, requests: List[Dict[str, Any]], timeout: float = BACKGROUND_TIMEOUT) -> None:
        by_ref = {r["panel_ref"]: r for r in requests}
        refs = list(by_ref)
        for start in range(0, len(refs), MAX_REFS):
            response = self._client.get(self.url, headers=self._headers, timeout=timeout,
                                        params={"ref": refs[start:start + MAX_REFS]})
            response.raise_for_status()
            found = {panel["ref"]: panel for panel in response.json()}
            for ref in refs[start:start + MAX_REFS]:
                request, panel = by_ref[ref], found.get(ref, {"status": "removed"})
                if (panel["status"], panel.get("hold_until") or "") != (request["panel_status"], request["panel_hold_until"]):
                    self._apply(request, panel)
                    logger.info("Talep #%s panelde: %s", request["id"], panel["status"])

    def refresh_guest(self, session_id: str) -> None:
        """Misafir yazdığında talebinin durumunu tazeler. Hata sohbeti durdurmaz."""
        request = self.store.latest_booking(session_id)
        if (not request or request["panel_status"] not in ("pending", "confirmed")
                or request["end_date"] < self._today()
                or self.clock() - self._refreshed_at.get(session_id, 0) < REFRESH_EVERY_SECONDS):
            return
        self._refreshed_at[session_id] = self.clock()
        try:
            self.refresh([request], timeout=GUEST_WAITING_TIMEOUT)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            logger.warning("Paneldeki durum okunamadı: %s", type(e).__name__)

    # --- Arka plan ----------------------------------------------------------

    def sync_once(self) -> None:
        self.send_waiting()
        self._refreshed_at.clear()
        try:
            watched = self.store.watched_in_panel(self._today())
            if watched:
                self.refresh(watched)
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("Paneldeki kararlar okunamadı: %s", type(e).__name__)

    def start(self) -> None:
        def loop():
            while not self._stop.is_set():
                try:
                    self.sync_once()
                    # Takvim de tazelenir; ücretsiz sunucu bu sayede uykuya geçmez.
                    availability_backend.warm_up()
                except Exception:
                    logger.exception("Panel eşitlemesi hata verdi")
                self._stop.wait(max(config.PANEL_SYNC_MINUTES, 1) * 60)
        threading.Thread(target=loop, daemon=True, name="panel-sync").start()

    def stop(self) -> None:
        self._stop.set()


def create_panel_sync(store: Any, notifier: Any) -> Optional[PanelSync]:
    """Ayar eksikse None; talepler o zaman yalnızca burada tutulur."""
    if config.AVAILABILITY_BACKEND != "otel" or not config.OTEL_ASSISTANT_KEY or config_problems():
        return None
    return PanelSync(store, notifier, config.OTEL_API_BASE_URL, config.OTEL_PROPERTY_SLUG, config.OTEL_ASSISTANT_KEY)
