"""
CSV tabanli musaitlik ve fiyat kontrolu.

data/musaitlik.csv      -> Tesisin kiraya acik oldugu donemler ve gecelik fiyatlari
data/rezervasyonlar.csv -> Alinmis rezervasyonlar ('iptal' durumundakiler yok sayilir)
data/talepler.csv       -> Asistanin topladigi, tesis sahibinin onaylamasini bekleyen talepler

Tum tarih araliklari [giris, cikis) mantigindadir: giris gecesi dahil, cikis gunu dahil degil.
Ornek: 2026-09-18 -> 2026-09-25 = 7 gece; ayni gun (25'i) yeni misafir giris yapabilir.

Dosyalar her sorguda yeniden okunur; CSV'yi Excel'de guncellemek aninda etkili olur.
"""
import csv
import os
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import config

DATE_FORMAT = "%Y-%m-%d"


def _parse_date(value: str) -> date:
    return datetime.strptime(value.strip(), DATE_FORMAT).date()


def _nights(start: date, end: date) -> List[date]:
    return [start + timedelta(days=i) for i in range((end - start).days)]


def load_open_nights(path: str) -> Dict[date, int]:
    """Kiraya acik her geceyi gecelik fiyatiyla dondurur. Cakisan satirlarda ilk satir gecerlidir."""
    open_nights: Dict[date, int] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            try:
                start, end = _parse_date(row["baslangic"]), _parse_date(row["bitis"])
                price = int(row["gecelik_fiyat"])
            except (KeyError, ValueError) as e:
                raise ValueError(f"{path} satir {line_no} hatali: {e}") from e
            for night in _nights(start, end):
                open_nights.setdefault(night, price)
    return open_nights


def load_booked_nights(path: str) -> set:
    """Iptal edilmemis rezervasyonlarin doldurdugu geceleri dondurur."""
    booked = set()
    with open(path, encoding="utf-8-sig", newline="") as f:
        for line_no, row in enumerate(csv.DictReader(f), start=2):
            if row.get("durum", "").strip().lower() == "iptal":
                continue
            try:
                start, end = _parse_date(row["giris"]), _parse_date(row["cikis"])
            except (KeyError, ValueError) as e:
                raise ValueError(f"{path} satir {line_no} hatali: {e}") from e
            booked.update(_nights(start, end))
    return booked


def _stay_price(free: Dict[date, int], start: date, night_count: int) -> Optional[int]:
    """Tum geceler bossa toplam fiyati (temizlik dahil), degilse None dondurur."""
    total = 0
    for i in range(night_count):
        night = start + timedelta(days=i)
        if night not in free:
            return None
        total += free[night]
    return total + config.CLEANING_FEE


def _option(free: Dict[date, int], start: date, night_count: int, note: str) -> Dict[str, Any]:
    return {
        "start_date": start.strftime(DATE_FORMAT),
        "end_date": (start + timedelta(days=night_count)).strftime(DATE_FORMAT),
        "nights": night_count,
        "total_price": _stay_price(free, start, night_count),
        "currency": config.CURRENCY,
        "note": note,
    }


def _longest_free_run(free: Dict[date, int], start: date, end: date) -> Tuple[Optional[date], int]:
    best_start, best_len, run_start, run_len = None, 0, None, 0
    for night in _nights(start, end):
        if night in free:
            if run_len == 0:
                run_start = night
            run_len += 1
            if run_len > best_len:
                best_start, best_len = run_start, run_len
        else:
            run_len = 0
    return best_start, best_len


def find_alternatives(free: Dict[date, int], start: date, night_count: int, today: date) -> List[Dict[str, Any]]:
    """Ayni sure icin en yakin onceki/sonraki bos araligi ve istenen araligin icindeki en uzun bos donemi bulur."""
    alternatives = []

    earliest = max(today, start - timedelta(days=config.ALTERNATIVE_SEARCH_DAYS))
    candidate = start - timedelta(days=1)
    while candidate >= earliest:
        if _stay_price(free, candidate, night_count) is not None:
            alternatives.append(_option(free, candidate, night_count, "Ayni sure, daha erken"))
            break
        candidate -= timedelta(days=1)

    last_night = max(free) if free else start
    candidate = max(start + timedelta(days=1), today)
    while candidate <= last_night:
        if _stay_price(free, candidate, night_count) is not None:
            alternatives.append(_option(free, candidate, night_count, "Ayni sure, daha gec"))
            break
        candidate += timedelta(days=1)

    run_start, run_len = _longest_free_run(free, start, start + timedelta(days=night_count))
    if config.MIN_NIGHTS <= run_len < night_count:
        alternatives.append(_option(free, run_start, run_len, "Istenen tarihlerin icinde, daha kisa konaklama"))

    return sorted(alternatives, key=lambda a: a["start_date"])


def check_reservation_status(
    start_date: str,
    end_date: str,
    guest_count: int,
    today: Optional[date] = None,
    availability_path: Optional[str] = None,
    bookings_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Belirtilen tarihler ve kisi sayisi icin tesisin musaitlik durumunu kontrol eder.

    start_date: 'YYYY-MM-DD' formatinda giris tarihi
    end_date: 'YYYY-MM-DD' formatinda cikis tarihi
    guest_count: Misafir sayisi
    """
    today = today or date.today()

    try:
        start, end = _parse_date(start_date), _parse_date(end_date)
    except (TypeError, ValueError):
        return {"error": "Gecersiz tarih formati. Tarihler YYYY-MM-DD formatinda olmalidir."}

    if start >= end:
        return {"error": "Giris tarihi, cikis tarihinden once olmalidir."}
    if start < today:
        return {"error": f"Giris tarihi gecmiste kaliyor. Bugunun tarihi: {today.strftime(DATE_FORMAT)}"}
    if guest_count < 1:
        return {"error": "Misafir sayisi en az 1 olmalidir."}
    if guest_count > config.MAX_GUESTS:
        return {
            "is_available": False,
            "reason": f"Tesisimiz en fazla {config.MAX_GUESTS} misafir kabul edebilmektedir.",
            "alternatives": [],
        }

    try:
        open_nights = load_open_nights(availability_path or config.AVAILABILITY_CSV)
        booked_nights = load_booked_nights(bookings_path or config.BOOKINGS_CSV)
    except (OSError, ValueError) as e:
        print(f"[CSV BACKEND HATA] {e}")
        return {"error": "Musaitlik verisine su an ulasilamiyor. Misafire kisa sure icinde donus yapilacagini soyleyin."}

    free = {night: price for night, price in open_nights.items() if night not in booked_nights}
    night_count = (end - start).days

    if night_count < config.MIN_NIGHTS:
        alternatives = []
        if _stay_price(free, start, config.MIN_NIGHTS) is not None:
            alternatives.append(_option(free, start, config.MIN_NIGHTS, "Minimum konaklama suresine uzatilmis"))
        return {
            "is_available": False,
            "reason": f"Minimum konaklama suresi {config.MIN_NIGHTS} gecedir.",
            "alternatives": alternatives,
        }

    total_price = _stay_price(free, start, night_count)
    if total_price is not None:
        return {
            "is_available": True,
            "nights": night_count,
            "total_price": total_price,
            "currency": config.CURRENCY,
            "cleaning_fee_included": config.CLEANING_FEE,
        }

    requested = _nights(start, end)
    if not any(night in open_nights for night in requested):
        reason = f"{start_date} ile {end_date} arasinda tesis kiralamaya acik degildir."
    else:
        busy = sum(1 for night in requested if night not in free)
        reason = f"{start_date} ile {end_date} arasindaki {night_count} gecenin {busy} gecesi dolu veya kapali."

    return {
        "is_available": False,
        "reason": reason,
        "alternatives": find_alternatives(free, start, night_count, today),
    }


REQUEST_FIELDS = ["olusturma", "giris", "cikis", "kisi_sayisi", "ad_soyad", "telefon", "toplam_fiyat", "kanal", "oturum", "durum"]


def save_booking_request(
    start_date: str,
    end_date: str,
    guest_count: int,
    name: str,
    phone: str,
    channel: str = "",
    session_id: str = "",
    today: Optional[date] = None,
    availability_path: Optional[str] = None,
    bookings_path: Optional[str] = None,
    requests_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Musteri bir tarihi kabul ettiginde talebi tesis sahibinin onayina kaydeder.
    Kaydetmeden once musaitligi yeniden kontrol eder; bu bir kesin rezervasyon DEGILDIR.
    """
    if not (name or "").strip() or not (phone or "").strip():
        return {"error": "Talep kaydi icin ad soyad ve telefon numarasi zorunludur."}

    status = check_reservation_status(start_date, end_date, guest_count, today, availability_path, bookings_path)
    if "error" in status:
        return status
    if not status["is_available"]:
        return {"error": "Bu tarihler artik musait degil.", "details": status}

    path = requests_path or config.REQUESTS_CSV
    row = {
        "olusturma": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "giris": start_date,
        "cikis": end_date,
        "kisi_sayisi": guest_count,
        "ad_soyad": name.strip(),
        "telefon": phone.strip(),
        "toplam_fiyat": status["total_price"],
        "kanal": channel,
        "oturum": session_id,
        "durum": "yeni",
    }
    try:
        is_new_file = not os.path.exists(path) or os.path.getsize(path) == 0
        with open(path, "a", encoding="utf-8-sig" if is_new_file else "utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=REQUEST_FIELDS)
            if is_new_file:
                writer.writeheader()
            writer.writerow(row)
    except OSError as e:
        print(f"[CSV BACKEND HATA] Talep kaydedilemedi: {e}")
        return {"error": "Talep su an kaydedilemedi. Misafirden tesisi dogrudan aramasini rica edin."}

    print(f"[CSV BACKEND] Yeni talep kaydedildi: {row}")
    return {"saved": True, "total_price": status["total_price"], "currency": config.CURRENCY}
