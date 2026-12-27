"""Müsaitlik kuralları: doğrulama, fiyat, alternatif ve boş tarih arama.

Takvimin nereden geldiği (deneme verisi ya da otel-projesi) burayı
ilgilendirmez; ikisi de CalendarBackend'den türer. Böylece model iki ortamda
da aynı biçimde sonuç ve hata görür.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from calendar_info import with_weekday

MAX_NIGHTS = 60
# Alternatif ararken istenen tarihten en fazla kaç gün ileri/geri bakılır.
ALTERNATIVE_SEARCH_DAYS = 45
MAX_ALTERNATIVES = 3
# find_free_dates tek seferde en fazla bu kadar aralık döner.
MAX_FREE_WINDOWS = 5

# Bir gecenin durumu: fiyat (boş), BUSY (dolu) veya None (takvim o günü kapsamıyor)
BUSY = "busy"
NightLookup = Callable[[date], Any]


@dataclass(frozen=True)
class StayRules:
    max_guests: int = 0     # 0 = sınır yok
    min_stay: int = 1


class CalendarUnavailable(Exception):
    """Takvim okunamadı. payload, modele verilecek açıklamadır."""

    def __init__(self, payload: Dict[str, Any]):
        super().__init__(payload.get("error", ""))
        self.payload = payload


def parse_date(value: Any) -> Optional[date]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def money(value: float) -> Any:
    value = round(float(value), 2)
    return int(value) if value.is_integer() else value


def _guest_error(guest_count: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(guest_count, int) or isinstance(guest_count, bool) or guest_count < 1:
        return {"error": "Kişi sayısı en az 1 olmalıdır. Kullanıcıdan misafir sayısını iste."}
    return None


def validate_request(start_date: Any, end_date: Any, guest_count: Any,
                     today: date) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[date, date, int]]]:
    """(hata, None) ya da (None, (giriş, çıkış, gece)) döner."""
    start = parse_date(start_date)
    end = parse_date(end_date)
    if start is None or end is None:
        return {"error": "Tarih geçersiz veya takvimde böyle bir gün yok. Kullanıcıdan giriş ve çıkış "
                         "gününü tekrar iste."}, None
    if start >= end:
        return {"error": "Giriş tarihi, çıkış tarihinden önce olmalıdır."}, None
    if start < today:
        return {"error": f"Giriş tarihi geçmişte olamaz. Bugün {with_weekday(today)}. "
                         "Kullanıcıdan tarihi teyit et."}, None
    error = _guest_error(guest_count)
    if error:
        return error, None
    nights = (end - start).days
    if nights > MAX_NIGHTS:
        return {"error": f"Tek rezervasyonda en fazla {MAX_NIGHTS} gece kalınabilir."}, None
    return None, (start, end, nights)


def stay_dict(start: date, end: date, total: float) -> Dict[str, Any]:
    nights = (end - start).days
    return {
        "check_in": with_weekday(start),
        "check_out": with_weekday(end),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "nights": nights,
        "total_price": money(total),
        "average_nightly_price": money(total / nights),
        "currency": "TRY",
    }


def window_total(night: NightLookup, start: date, end: date) -> Optional[float]:
    """Aralıktaki her gece boşsa toplam fiyat, değilse None."""
    total = 0.0
    d = start
    while d < end:
        value = night(d)
        if value is None or value == BUSY:
            return None
        total += value
        d += timedelta(days=1)
    return total


def find_alternatives(start: date, nights: int, today: date, night: NightLookup,
                      limit: int = MAX_ALTERNATIVES,
                      search_days: int = ALTERNATIVE_SEARCH_DAYS) -> List[Dict[str, Any]]:
    """İstenen girişe en yakın, aynı gece sayısında ve birbiriyle çakışmayan
    boş aralıklar. Önce ileri, sonra geri bakılarak yakınlık sırasıyla denenir."""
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
            total = window_total(night, candidate, end)
            if total is not None:
                found.append((candidate, end, total))
        if len(found) >= limit:
            break
    return [stay_dict(*item) for item in sorted(found)]


def longest_free_run(night: NightLookup, start: date, end: date) -> Optional[Tuple[date, date, float]]:
    """[start, end) içindeki en uzun kesintisiz boş aralık; eşitlikte ilki."""
    best = None
    run_start, total = None, 0.0
    d = start
    while d <= end:
        value = night(d) if d < end else BUSY
        if value is None or value == BUSY:
            if run_start is not None and (best is None or (d - run_start) > (best[1] - best[0])):
                best = (run_start, d, total)
            run_start, total = None, 0.0
        else:
            if run_start is None:
                run_start = d
            total += value
        d += timedelta(days=1)
    return best


class CalendarBackend:
    """Takvim kaynaklarının ortak davranışı. Alt sınıf yalnızca _load() yazar."""

    timezone = "Europe/Istanbul"

    def _load(self) -> Tuple[StayRules, NightLookup]:
        """Kuralları ve gece sorgusunu döner; okunamazsa CalendarUnavailable fırlatır."""
        raise NotImplementedError

    def _price_when_busy(self, d: date) -> Any:
        """Dolu gecenin fiyatı; bilinmiyorsa BUSY."""
        return BUSY

    def _load_for(self, own_stay: Optional[Tuple[date, date]]) -> Tuple[StayRules, NightLookup]:
        """own_stay: panelin bu misafir için kapattığı geceler. Misafir tarihini
        uzatmak isterse kendi geceleri ona dolu görünmesin."""
        rules, night = self._load()
        if not own_stay:
            return rules, night
        start, end = own_stay

        def lookup(d: date) -> Any:
            value = night(d)
            return self._price_when_busy(d) if value == BUSY and start <= d < end else value
        return rules, lookup

    def _today(self) -> date:
        return datetime.now(ZoneInfo(self.timezone)).date()

    @staticmethod
    def _too_many_guests(rules: StayRules, guest_count: int) -> Optional[Dict[str, Any]]:
        if rules.max_guests and guest_count > rules.max_guests:
            return {
                "is_available": False,
                "reason": f"Tesis en fazla {rules.max_guests} misafir kabul edebilir.",
                "max_guests": rules.max_guests,
                "alternatives": [],
            }
        return None

    def check_reservation_status(self, start_date: str, end_date: str, guest_count: int,
                                 today: Optional[date] = None,
                                 own_stay: Optional[Tuple[date, date]] = None) -> Dict[str, Any]:
        """Belirli bir giriş-çıkış için müsaitlik ve toplam fiyat."""
        today = today or self._today()
        error, parsed = validate_request(start_date, end_date, guest_count, today)
        if error:
            return error
        start, end, nights = parsed

        try:
            rules, night = self._load_for(own_stay)
        except CalendarUnavailable as e:
            return e.payload

        too_many = self._too_many_guests(rules, guest_count)
        if too_many:
            return too_many

        if night(start) is None or night(end - timedelta(days=1)) is None:
            return {
                "error": "Bu tarihler için takvim henüz açık değil (takvim yaklaşık bir yıl "
                         "ilerisini kapsar). Kullanıcıya bunu söyle ve notify_staff ile yetkiliye ilet."
            }

        if nights < rules.min_stay:
            result = {
                "is_available": False,
                "reason": f"En az {rules.min_stay} gece konaklama gerekir (istenen: {nights} gece).",
                "min_stay": rules.min_stay,
                "alternatives": [],
            }
            longer_end = start + timedelta(days=rules.min_stay)
            total = window_total(night, start, longer_end)
            if total is not None:
                result["alternatives"] = [stay_dict(start, longer_end, total)]
            return result

        total = window_total(night, start, end)
        if total is not None:
            return {"is_available": True, "guest_count": guest_count, **stay_dict(start, end, total)}

        result = {
            "is_available": False,
            "reason": f"{with_weekday(start)} – {with_weekday(end)} aralığının tamamı boş değil.",
            "alternatives": find_alternatives(start, nights, today, night),
        }
        # İstenen aralığın bir bölümü boşsa kısaltılmış konaklama da satılabilir.
        shorter = longest_free_run(night, start, end)
        if shorter and (shorter[1] - shorter[0]).days >= rules.min_stay:
            result["shorter_stay"] = stay_dict(*shorter)
        return result

    def find_free_dates(self, earliest: str, latest: str, nights: int, guest_count: int,
                        today: Optional[date] = None,
                        own_stay: Optional[Tuple[date, date]] = None) -> Dict[str, Any]:
        """'Temmuzda boş yer var mı?' gibi kesin tarihi olmayan sorular için,
        aralıkta istenen gece sayısına uyan boş dönemleri döner."""
        today = today or self._today()
        first, last = parse_date(earliest), parse_date(latest)
        if first is None or last is None or first >= last:
            return {"error": "Aranacak dönem geçersiz. Kullanıcıdan ay veya tarih aralığı iste."}
        if last <= today:
            return {"error": f"Aranan dönem geçmişte. Bugün {with_weekday(today)}."}
        error = _guest_error(guest_count)
        if error:
            return error
        if not isinstance(nights, int) or isinstance(nights, bool) or not 1 <= nights <= MAX_NIGHTS:
            return {"error": f"Gece sayısı 1 ile {MAX_NIGHTS} arasında olmalıdır. Kullanıcıdan iste."}
        first = max(first, today)

        try:
            rules, night = self._load_for(own_stay)
        except CalendarUnavailable as e:
            return e.payload
        too_many = self._too_many_guests(rules, guest_count)
        if too_many:
            return too_many

        result: Dict[str, Any] = {}
        if nights < rules.min_stay:
            result["min_stay_note"] = f"En az {rules.min_stay} gece gerekir; arama {rules.min_stay} geceyle yapıldı."
            nights = rules.min_stay

        windows, d = [], first
        while d + timedelta(days=nights) <= last and len(windows) < MAX_FREE_WINDOWS:
            total = window_total(night, d, d + timedelta(days=nights))
            if total is None:
                d += timedelta(days=1)
            else:
                windows.append(stay_dict(d, d + timedelta(days=nights), total))
                d += timedelta(days=nights)
        result["free_windows"] = windows
        if not windows:
            best = longest_free_run(night, first, last)
            if best and (best[1] - best[0]).days >= rules.min_stay:
                result["longest_free_stay"] = stay_dict(*best)
            else:
                result["reason"] = "Bu dönemde uygun boş aralık yok."
        return result
