"""Simüle edilmiş müsaitlik servisi.

Gerçek takvim ve fiyatlar otel-projesi'ndeki rezervasyon motorundan gelmelidir;
bu dosya o entegrasyona kadar sohbet akışını denemek içindir.
"""
from datetime import date, datetime, timedelta
from typing import Dict, Any, Optional
from zoneinfo import ZoneInfo

from config import TIMEZONE

MAX_GUESTS = 6
MAX_NIGHTS = 60
NIGHTLY_PRICE_PER_GUEST = 1800
CLEANING_FEE = 2500

# Mock doluluk senaryosu: bu aralıkta tesis tamamen dolu (çıkış günü hariç)
BUSY_START = date(2026, 8, 1)
BUSY_END = date(2026, 8, 15)


def _today() -> date:
    return datetime.now(ZoneInfo(TIMEZONE)).date()


def _parse(value: Any) -> Optional[date]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def _price(nights: int, guest_count: int) -> int:
    return nights * NIGHTLY_PRICE_PER_GUEST * guest_count + CLEANING_FEE


def check_reservation_status(start_date: str, end_date: str, guest_count: int,
                             today: Optional[date] = None) -> Dict[str, Any]:
    """
    Belirtilen tarihler ve kişi sayısı için tesisin müsaitlik durumunu kontrol eder.

    start_date: 'YYYY-MM-DD' formatında giriş tarihi
    end_date: 'YYYY-MM-DD' formatında çıkış tarihi
    guest_count: Misafir sayısı
    today: Testler için; verilmezse tesisin saat dilimindeki bugün kullanılır.
    """
    today = today or _today()
    start = _parse(start_date)
    end = _parse(end_date)

    if start is None or end is None:
        return {"error": "Geçersiz tarih formatı. Tarihler YYYY-MM-DD formatında olmalıdır."}
    if start >= end:
        return {"error": "Giriş tarihi, çıkış tarihinden önce olmalıdır."}
    if start < today:
        return {"error": f"Giriş tarihi geçmişte olamaz. Bugün {today.isoformat()}. Kullanıcıdan tarihi teyit et."}
    if not isinstance(guest_count, int) or isinstance(guest_count, bool) or guest_count < 1:
        return {"error": "Kişi sayısı en az 1 olmalıdır. Kullanıcıdan misafir sayısını iste."}

    nights = (end - start).days
    if nights > MAX_NIGHTS:
        return {"error": f"Tek rezervasyonda en fazla {MAX_NIGHTS} gece kalınabilir."}

    if guest_count > MAX_GUESTS:
        return {
            "is_available": False,
            "reason": f"Tesisimiz tek seferde en fazla {MAX_GUESTS} misafir kabul edebilmektedir.",
            "alternatives": [],
        }

    overlap = max(start, BUSY_START) < min(end, BUSY_END)
    if not overlap:
        return {
            "is_available": True,
            "nights": nights,
            "total_price": _price(nights, guest_count),
            "currency": "TRY",
        }

    # Doluysa aynı gece sayısında, dolu dönemin hemen sonrası ve öncesini öner.
    candidates = [
        (BUSY_END, BUSY_END + timedelta(days=nights)),
        (BUSY_START - timedelta(days=nights), BUSY_START),
    ]
    alternatives = [
        {
            "start_date": s.isoformat(),
            "end_date": e.isoformat(),
            "nights": nights,
            "total_price": _price(nights, guest_count),
            "currency": "TRY",
        }
        for s, e in candidates
        if s >= today
    ]
    return {
        "is_available": False,
        "reason": f"{start_date} ile {end_date} tarihleri arasında tesisimiz doludur.",
        "alternatives": alternatives,
    }
