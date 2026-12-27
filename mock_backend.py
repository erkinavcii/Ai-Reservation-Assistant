"""Deneme takvimi: gerçek takvime bağlanmadan sohbeti denemek içindir.

Dolu dönemler bugüne göre hesaplanır; böylece takvim eskimez ve dolu tarih,
alternatif ve kısa konaklama senaryoları her zaman denenebilir.
"""
from datetime import date, timedelta
from typing import Any, Optional, Tuple

from availability_rules import BUSY, CalendarBackend, NightLookup, StayRules
from config import TIMEZONE

MAX_GUESTS = 6
MIN_STAY = 3
CALENDAR_DAYS = 365
LOW_SEASON_PRICE = 6000
HIGH_SEASON_PRICE = 12000      # Haziran–Eylül

# Bugünden kaç gün sonra başlayıp kaç gece sürdüğü
BUSY_OFFSETS = ((10, 5), (40, 7), (75, 4))
# Her yıl dolu olan dönem (çıkış günü hariç)
BUSY_SEASON = ((8, 1), (8, 15))


class MockBackend(CalendarBackend):
    timezone = TIMEZONE

    def __init__(self, today: Optional[date] = None):
        self._fixed_today = today

    def _today(self) -> date:
        return self._fixed_today or super()._today()

    def night(self, d: date) -> Any:
        today = self._today()
        offset = (d - today).days
        if offset < 0 or offset >= CALENDAR_DAYS:
            return None
        if any(start <= offset < start + length for start, length in BUSY_OFFSETS):
            return BUSY
        if BUSY_SEASON[0] <= (d.month, d.day) < BUSY_SEASON[1]:
            return BUSY
        return HIGH_SEASON_PRICE if 6 <= d.month <= 9 else LOW_SEASON_PRICE

    def _load(self) -> Tuple[StayRules, NightLookup]:
        return StayRules(max_guests=MAX_GUESTS, min_stay=MIN_STAY), self.night
