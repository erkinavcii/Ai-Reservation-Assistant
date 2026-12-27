"""Modele verilen takvim bilgisi: haftanın günü, yakın günler ve bayramlar.

Modeller tarihten haftanın gününü hesaplarken sık yanılır; "haftaya cuma" gibi
ifadeler doğru çözülsün diye gün adları hazır verilir.
"""
from datetime import date, timedelta
from typing import List, Tuple

WEEKDAYS_TR = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")

# Diyanet takvimine göre; arife dahil. Yeni yıl açıklandıkça ekleyin.
RELIGIOUS_HOLIDAYS: Tuple[Tuple[str, date, date], ...] = (
    ("Ramazan Bayramı", date(2027, 3, 8), date(2027, 3, 11)),
    ("Kurban Bayramı", date(2027, 5, 15), date(2027, 5, 19)),
)
# (ad, ay, gün)
NATIONAL_HOLIDAYS = (
    ("Yılbaşı", 1, 1),
    ("23 Nisan", 4, 23),
    ("1 Mayıs", 5, 1),
    ("19 Mayıs", 5, 19),
    ("15 Temmuz", 7, 15),
    ("30 Ağustos", 8, 30),
    ("29 Ekim", 10, 29),
)


def weekday_tr(d: date) -> str:
    return WEEKDAYS_TR[d.weekday()]


def with_weekday(d: date) -> str:
    """2027-07-05 -> '2027-07-05 Pazartesi'"""
    return f"{d.isoformat()} {weekday_tr(d)}"


def upcoming_days(today: date, count: int = 14) -> str:
    """Bugünden sonraki günleri tek satırda verir: '28 Pzt' yerine tam tarih."""
    return ", ".join(with_weekday(today + timedelta(days=i)) for i in range(1, count + 1))


def upcoming_holidays(today: date, horizon_days: int = 365) -> List[str]:
    end = today + timedelta(days=horizon_days)
    items = [(start, f"{name} (arife dahil): {start.isoformat()} – {last.isoformat()}")
             for name, start, last in RELIGIOUS_HOLIDAYS if last >= today and start <= end]
    for name, month, day in NATIONAL_HOLIDAYS:
        for year in (today.year, today.year + 1):
            d = date(year, month, day)
            if today <= d <= end:
                items.append((d, f"{name}: {with_weekday(d)}"))
    return [text for _, text in sorted(items)]
