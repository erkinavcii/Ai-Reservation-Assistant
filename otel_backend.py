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
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Optional
from zoneinfo import ZoneInfo

import httpx

from availability_rules import find_alternatives, validate_request

logger = logging.getLogger("otel_backend")

UNREACHABLE = {
    "error": "Müsaitlik takvimine şu anda ulaşılamıyor. Kullanıcıya kısa süre "
             "sonra tesis yetkilisinin dönüş yapacağını söyle; tarih veya fiyat uydurma."
}
VILLA_CLOSED = {
    "error": "Villa şu anda rezervasyona kapalı görünüyor. Kullanıcıya tesis "
             "yetkilisinin dönüş yapacağını söyle; tarih veya fiyat uydurma."
}


def _money(value: float) -> Any:
    value = round(float(value), 2)
    return int(value) if value.is_integer() else value


class OtelProjesiBackend:
    def __init__(self, base_url: str, slug: str, timezone: str = "Europe/Istanbul",
                 timeout: float = 10.0, cache_seconds: float = 60.0,
                 client: Optional[httpx.Client] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.base_url = base_url.rstrip("/")
        self.slug = slug
        self.timezone = timezone
        self.timeout = timeout
        self.cache_seconds = cache_seconds
        self._client = client or httpx.Client(
            timeout=timeout, headers={"Accept": "application/json"},
        )
        self._clock = clock
        self._cache: Dict[str, tuple] = {}
        self._lock = threading.Lock()

    # --- HTTP ---------------------------------------------------------------

    def _get_json(self, path: str) -> Any:
        key = path
        now = self._clock()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self.cache_seconds:
                return hit[1]

        response = self._client.get(f"{self.base_url}{path}", timeout=self.timeout)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError(f"{path} beklenmeyen yanıt döndü")

        with self._lock:
            self._cache[key] = (now, data)
        return data

    def property_info(self) -> Dict[str, Any]:
        return self._get_json(f"/api/properties/{self.slug}/")

    def calendar(self) -> Dict[str, Any]:
        return self._get_json(f"/api/properties/{self.slug}/availability/")

    # --- Tool ---------------------------------------------------------------

    def _today(self) -> date:
        return datetime.now(ZoneInfo(self.timezone)).date()

    def check_reservation_status(self, start_date: str, end_date: str, guest_count: int,
                                 today: Optional[date] = None) -> Dict[str, Any]:
        today = today or self._today()
        error, parsed = validate_request(start_date, end_date, guest_count, today)
        if error:
            return error
        start, end, nights = parsed

        try:
            info = self.property_info()
            calendar = self.calendar()
            max_guests = int(info.get("max_guests") or 0)
            min_stay = int(info.get("min_stay") or 1)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.error("otel-projesi villayı bulamadı (slug=%s); villa pasif veya slug yanlış", self.slug)
                return VILLA_CLOSED
            logger.error("otel-projesi HTTP %s döndü", e.response.status_code)
            return UNREACHABLE
        except (httpx.HTTPError, ValueError, TypeError) as e:
            logger.error("otel-projesi okunamadı: %s: %s", type(e).__name__, e)
            return UNREACHABLE

        if max_guests and guest_count > max_guests:
            return {
                "is_available": False,
                "reason": f"Villamız en fazla {max_guests} misafir kabul edebilmektedir.",
                "alternatives": [],
            }
        if nights < min_stay:
            return {
                "error": f"Bu villada en az {min_stay} gece konaklama gerekir. Kullanıcıya "
                         f"bunu söyle ve tarihleri uzatmak isteyip istemediğini sor."
            }

        def night(d: date) -> Optional[dict]:
            entry = calendar.get(d.isoformat())
            return entry if isinstance(entry, dict) else None

        last_night = end - timedelta(days=1)
        if night(start) is None or night(last_night) is None:
            return {
                "error": "Bu tarihler için takvim henüz açık değil (takvim yaklaşık bir yıl "
                         "ilerisini kapsar). Kullanıcıya tesis yetkilisinin dönüş yapacağını söyle."
            }

        def window_price(s: date, e: date) -> Optional[float]:
            total = 0.0
            d = s
            while d < e:
                entry = night(d)
                if entry is None or entry.get("status") != "available":
                    return None
                try:
                    total += float(entry.get("price"))
                except (TypeError, ValueError):
                    return None
                d += timedelta(days=1)
            return total

        total = window_price(start, end)
        if total is not None:
            return {
                "is_available": True,
                "nights": nights,
                "total_price": _money(total),
                "currency": "TRY",
            }

        alternatives = find_alternatives(start, nights, today, window_price)
        for alt in alternatives:
            alt["total_price"] = _money(alt["total_price"])
        return {
            "is_available": False,
            "reason": f"{start_date} ile {end_date} tarihleri arasında villamız doludur.",
            "alternatives": alternatives,
        }
