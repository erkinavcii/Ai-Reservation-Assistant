"""Müsaitlik isteği için ortak doğrulama ve alternatif tarih arama.

Hem mock hem otel-projesi istemcisi aynı kuralları kullanır; böylece model
iki ortamda da aynı hata mesajlarını görür.
"""
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

MAX_NIGHTS = 60
# Alternatif ararken istenen tarihten en fazla kaç gün ileri/geri bakılır.
ALTERNATIVE_SEARCH_DAYS = 45
MAX_ALTERNATIVES = 3


def parse_date(value: Any) -> Optional[date]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def validate_request(start_date: Any, end_date: Any, guest_count: Any,
                     today: date) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[date, date, int]]]:
    """(hata, None) ya da (None, (giriş, çıkış, gece)) döner."""
    start = parse_date(start_date)
    end = parse_date(end_date)
    if start is None or end is None:
        return {"error": "Geçersiz tarih formatı. Tarihler YYYY-MM-DD formatında olmalıdır."}, None
    if start >= end:
        return {"error": "Giriş tarihi, çıkış tarihinden önce olmalıdır."}, None
    if start < today:
        return {"error": f"Giriş tarihi geçmişte olamaz. Bugün {today.isoformat()}. Kullanıcıdan tarihi teyit et."}, None
    if not isinstance(guest_count, int) or isinstance(guest_count, bool) or guest_count < 1:
        return {"error": "Kişi sayısı en az 1 olmalıdır. Kullanıcıdan misafir sayısını iste."}, None
    nights = (end - start).days
    if nights > MAX_NIGHTS:
        return {"error": f"Tek rezervasyonda en fazla {MAX_NIGHTS} gece kalınabilir."}, None
    return None, (start, end, nights)


def find_alternatives(start: date, nights: int, today: date,
                      window_price: Callable[[date, date], Optional[float]],
                      limit: int = MAX_ALTERNATIVES,
                      search_days: int = ALTERNATIVE_SEARCH_DAYS) -> List[Dict[str, Any]]:
    """İstenen girişe en yakın, aynı gece sayısında ve birbiriyle çakışmayan
    boş aralıkları bulur.

    window_price(giriş, çıkış): aralık tamamen boşsa toplam fiyatı, değilse None.
    Önce ileri, sonra geri bakılarak yakınlık sırasıyla aday denenir.
    """
    found: List[Tuple[date, date, float]] = []
    for offset in range(1, search_days + 1):
        for candidate in (start + timedelta(days=offset), start - timedelta(days=offset)):
            if len(found) >= limit:
                break
            if candidate < today:
                continue
            end = candidate + timedelta(days=nights)
            if any(candidate < f_end and f_start < end for f_start, f_end, _ in found):
                continue
            price = window_price(candidate, end)
            if price is not None:
                found.append((candidate, end, price))
        if len(found) >= limit:
            break

    found.sort(key=lambda item: item[0])
    return [
        {
            "start_date": s.isoformat(),
            "end_date": e.isoformat(),
            "nights": nights,
            "total_price": p,
            "currency": "TRY",
        }
        for s, e, p in found
    ]
