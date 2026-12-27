"""otel-projesi takviminden müsaitlik ve fiyat okuyan istemci.

Kullanılan uçlar (otel-projesi backend):
  GET /api/properties/{slug}/               -> max_guests, min_stay, name
  GET /api/properties/{slug}/availability/  -> {'YYYY-MM-DD': {'status', 'price'}}
                                               (bugünden itibaren 365 gece)

Fiyat, otel-projesi'nin rezervasyonda kullandığı gecelik fiyatların toplamıdır;
burada ayrıca hesap yapılmaz. Takvim yalnızca ONAYLI rezervasyonları ve panelden
kapatılan günleri dolu gösterir; bekleyen talepler boş görünür. Kesin onayı
her zaman tesis yetkilisi verir.
"""
import logging
import threading
import time
from datetime import date
from typing import Any, Callable, Dict, Optional, Tuple

import httpx

from availability_rules import BUSY, CalendarBackend, CalendarUnavailable, NightLookup, StayRules

logger = logging.getLogger("otel_backend")

UNREACHABLE = {
    "error": "Müsaitlik takvimine şu anda ulaşılamıyor. notify_staff ile yetkiliye ilet ve "
             "kullanıcıya dönüş yapılacağını söyle; tarih veya fiyat uydurma."
}
VILLA_CLOSED = {
    "error": "Villa şu anda rezervasyona kapalı görünüyor. notify_staff ile yetkiliye ilet ve "
             "kullanıcıya dönüş yapılacağını söyle; tarih veya fiyat uydurma."
}

# Kapasite, en az gece ve özellikler nadiren değişir; takvimden uzun saklanır.
PROPERTY_CACHE_SECONDS = 600


def _price(entry: Any) -> Optional[float]:
    try:
        price = float(entry["price"])
    except (TypeError, ValueError, KeyError):
        return None
    return price if price > 0 else None


class OtelProjesiBackend(CalendarBackend):
    def __init__(self, base_url: str, slug: str, timezone: str = "Europe/Istanbul",
                 timeout: float = 10.0, cache_seconds: float = 60.0,
                 client: Optional[httpx.Client] = None, wake_timeout: float = 90.0,
                 clock: Callable[[], float] = time.monotonic):
        self.base_url = base_url.rstrip("/")
        self.slug = slug
        self.timezone = timezone
        self.timeout = timeout
        # Render'ın ücretsiz sunucusu uykudan yaklaşık bir dakikada uyanır (bkz. warm).
        self.wake_timeout = max(wake_timeout, timeout)
        self.cache_seconds = cache_seconds
        self._client = client or httpx.Client(
            timeout=timeout, headers={"Accept": "application/json"},
        )
        self._clock = clock
        self._cache: Dict[str, tuple] = {}
        self._lock = threading.Lock()
        # Aynı anda gelen istekler tek ağ çağrısını paylaşsın
        self._fetch_lock = threading.Lock()
        # Son okunan villa bilgisi; prompt hazırlanırken ağ beklenmesin diye saklanır.
        self.last_info: Optional[Dict[str, Any]] = None

    # --- HTTP ---------------------------------------------------------------

    def _cached(self, path: str, cache_seconds: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            hit = self._cache.get(path)
        return hit[1] if hit and self._clock() - hit[0] < cache_seconds else None

    def _get_json(self, path: str, cache_seconds: float, timeout: Optional[float] = None) -> Dict[str, Any]:
        data = self._cached(path, cache_seconds)
        if data is not None:
            return data
        with self._fetch_lock:
            data = self._cached(path, cache_seconds)     # beklerken başka istek getirmiş olabilir
            if data is not None:
                return data
            started = self._clock()
            response = self._client.get(f"{self.base_url}{path}", timeout=timeout or self.timeout)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError(f"{path} beklenmeyen yanıt döndü")
            with self._lock:
                self._cache[path] = (started, data)
            return data

    def property_info(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self._get_json(f"/api/properties/{self.slug}/",
                              max(self.cache_seconds, PROPERTY_CACHE_SECONDS), timeout)

    def calendar(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return self._get_json(f"/api/properties/{self.slug}/availability/", self.cache_seconds, timeout)

    def warm(self) -> None:
        """Arka planda çağrılır. Sunucu uykudaysa uyanmasını bekler; aynı anda
        yazan misafir hata almak yerine bu isteğin sonucunu bekler."""
        self.last_info = self.property_info(self.wake_timeout)
        self.calendar(self.wake_timeout)

    def forget_calendar(self) -> None:
        """Panele yeni talep yazıldı; sıradaki misafir güncel takvimi görsün."""
        with self._lock:
            self._cache.pop(f"/api/properties/{self.slug}/availability/", None)

    # --- Takvim --------------------------------------------------------------

    def _price_when_busy(self, d: date) -> Any:
        price = _price(self.calendar().get(d.isoformat()))
        return price if price else BUSY

    def _load(self) -> Tuple[StayRules, NightLookup]:
        try:
            info = self.last_info = self.property_info()
            calendar = self.calendar()
            rules = StayRules(max_guests=int(info.get("max_guests") or 0),
                              min_stay=max(int(info.get("min_stay") or 1), 1))
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.error("otel-projesi villayı bulamadı (slug=%s); villa pasif veya slug yanlış", self.slug)
                raise CalendarUnavailable(VILLA_CLOSED) from e
            logger.error("otel-projesi HTTP %s döndü", e.response.status_code)
            raise CalendarUnavailable(UNREACHABLE) from e
        except (httpx.HTTPError, ValueError, TypeError) as e:
            logger.error("otel-projesi okunamadı: %s: %s", type(e).__name__, e)
            raise CalendarUnavailable(UNREACHABLE) from e

        def night(d: date) -> Any:
            entry = calendar.get(d.isoformat())
            if not isinstance(entry, dict):
                return None
            if entry.get("status") != "available":
                return BUSY
            # Fiyatı girilmemiş (0) gece satılmaz; "0 TL" denmesindense dolu sayılır.
            return _price(entry) or BUSY

        return rules, night
