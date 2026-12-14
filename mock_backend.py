"""Simüle edilmiş müsaitlik servisi.

Gerçek takvim ve fiyatlar otel-projesi'ndeki rezervasyon motorundan gelmelidir;
bu dosya o entegrasyona kadar sohbet akışını denemek içindir.
"""
from datetime import date, datetime, timedelta
from typing import Dict, Any, Optional
from zoneinfo import ZoneInfo

from availability_rules import validate_request
from config import TIMEZONE

MAX_GUESTS = 6
NIGHTLY_PRICE_PER_GUEST = 1800
CLEANING_FEE = 2500

# Mock doluluk senaryosu: bu aralıkta tesis tamamen dolu (çıkış günü hariç)
BUSY_START = date(2026, 8, 1)
BUSY_END = date(2026, 8, 15)


def _today() -> date:
    return datetime.now(ZoneInfo(TIMEZONE)).date()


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
    error, parsed = validate_request(start_date, end_date, guest_count, today)
    if error:
        return error
    start, end, nights = parsed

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
