"""Ajanın kullandığı müsaitlik kaynağını seçer.

AVAILABILITY_BACKEND=mock  -> mock_backend (deneme verisi)
AVAILABILITY_BACKEND=otel  -> otel-projesi'nin gerçek takvimi
"""
import threading
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import config
from mock_backend import MockBackend

_backend: Optional[Any] = None
_lock = threading.Lock()


def config_problems() -> List[str]:
    """Sunucu başlamadan önce düzeltilmesi gereken ayar sorunları."""
    problems = []
    kind = config.AVAILABILITY_BACKEND
    if kind not in ("mock", "otel"):
        problems.append(f"AVAILABILITY_BACKEND '{kind}' geçersiz; 'mock' veya 'otel' olmalı.")
    if kind == "otel":
        url = urlparse(config.OTEL_API_BASE_URL)
        local = url.hostname in ("localhost", "127.0.0.1")
        if url.scheme not in ("https", "http") or not url.hostname:
            problems.append("OTEL_API_BASE_URL eksik veya geçersiz (ör. https://api.ornek.com).")
        elif url.scheme == "http" and not local:
            problems.append("OTEL_API_BASE_URL https olmalı (http yalnızca localhost için).")
        if not config.OTEL_PROPERTY_SLUG:
            problems.append("OTEL_PROPERTY_SLUG eksik (villanın sitedeki adresindeki kısa adı).")
    return problems


def get_backend():
    global _backend
    with _lock:
        if _backend is None:
            if config.AVAILABILITY_BACKEND == "otel":
                from otel_backend import OtelProjesiBackend
                _backend = OtelProjesiBackend(
                    base_url=config.OTEL_API_BASE_URL,
                    slug=config.OTEL_PROPERTY_SLUG,
                    timezone=config.TIMEZONE,
                    timeout=config.OTEL_HTTP_TIMEOUT_SECONDS,
                    cache_seconds=config.OTEL_CACHE_SECONDS,
                )
            else:
                _backend = MockBackend()
        return _backend


def check_reservation_status(start_date: str, end_date: str, guest_count: int,
                             own_stay: Optional[Tuple[date, date]] = None) -> Dict[str, Any]:
    return get_backend().check_reservation_status(
        start_date=start_date, end_date=end_date, guest_count=guest_count, own_stay=own_stay,
    )


def find_free_dates(earliest: str, latest: str, nights: int, guest_count: int,
                    own_stay: Optional[Tuple[date, date]] = None) -> Dict[str, Any]:
    return get_backend().find_free_dates(
        earliest=earliest, latest=latest, nights=nights, guest_count=guest_count, own_stay=own_stay,
    )


def forget_calendar() -> None:
    """Önbellekteki takvimi atar (deneme takviminde önbellek yoktur)."""
    forget = getattr(_backend, "forget_calendar", None)
    if forget:
        forget()


def known_property_info() -> Optional[Dict[str, Any]]:
    """Siteden en son okunan villa bilgisi; ağ isteği yapmaz."""
    return getattr(_backend, "last_info", None)


def warm_up() -> None:
    """Takvimi arka planda önbelleğe alır. Misafirin mesajı gelir gelmez
    başlatılır; model tarihi çözerken takvim hazırlanır, cevap hızlanır.
    Hata olursa asıl istek zaten bildirir."""
    if config.AVAILABILITY_BACKEND != "otel":
        return

    def load():
        try:
            get_backend().warm()
        except Exception:
            pass
    threading.Thread(target=load, daemon=True).start()
