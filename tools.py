"""Modelin çağırabildiği araçlar ve bunların güvenli çalıştırılması.

Model yalnızca istekte bulunur; tarih, kapasite ve fiyat her seferinde
takvimden doğrulanır. Rezervasyonu onaylayan, iptal eden veya para alan bir
araç bilerek yoktur.
"""
import json
import logging
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import availability_backend
from ops_store import BOOKING, HANDOFF
from prompts import held_until
from reply_guard import amounts_in_result
from session_manager import ChatSession
from texts import fold

logger = logging.getLogger("tools")

STAFF_REASONS = ("cancel_or_change", "discount", "complaint", "human", "question")

_DATE = {"type": "string", "description": "YYYY-MM-DD"}
_GUESTS = {"type": "integer", "description": "Çocuk ve bebekler dahil toplam kişi sayısı"}


def _tool(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


TOOLS = [
    _tool("check_reservation_status",
          "Belirli giriş ve çıkış günü için müsaitlik ve toplam fiyat. Üç bilgi de misafirden alınmadan çağırma.",
          {"start_date": _DATE, "end_date": _DATE, "guest_count": _GUESTS},
          ["start_date", "end_date", "guest_count"]),
    _tool("find_free_dates",
          "Kesin gün yokken bir dönemdeki boş aralıkları ve fiyatlarını listeler.",
          {"earliest": {**_DATE, "description": "Dönemin ilk günü, YYYY-MM-DD"},
           "latest": {**_DATE, "description": "Dönemin son günü, YYYY-MM-DD"},
           "nights": {"type": "integer", "description": "Gece sayısı"}, "guest_count": _GUESTS},
          ["earliest", "latest", "nights", "guest_count"]),
    _tool("create_booking_request",
          "Misafir rezervasyon istediğinde talebi yetkilinin onayına gönderir. Rezervasyonu kesinleştirmez.",
          {"start_date": _DATE, "end_date": _DATE, "guest_count": _GUESTS,
           "guest_name": {"type": "string", "description": "Misafirin yazdığı ad"},
           "phone": {"type": "string", "description": "Misafirin yazdığı telefon veya e-posta; WhatsApp'ta boş bırak"},
           "note": {"type": "string", "description": "Özel istek, kısa"}},
          ["start_date", "end_date", "guest_count", "guest_name"]),
    _tool("notify_staff",
          "Yetkilinin ilgilenmesi gereken konuyu iletir.",
          {"reason": {"type": "string", "enum": list(STAFF_REASONS)},
           "note": {"type": "string", "description": "Misafirin isteği, Türkçe tek cümle"}},
          ["reason", "note"]),
]


def _short(value: Any, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _integer(value: Any) -> Any:
    """Model bazen sayıyı metin olarak gönderir; '4' kabul, '4-5' veya 4.5 ret."""
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


class ToolBox:
    """Tek bir misafir mesajı boyunca yaşayan araç çalıştırıcı."""

    def __init__(self, session: ChatSession, store: Any, notifier: Any, now: float, panel: Any = None):
        self.session = session
        self.store = store
        self.notifier = notifier
        self.panel = panel
        self.now = now
        # Bu mesajda müsait çıkan konaklama; cevabın altına özeti eklenir.
        self.confirmed_stay: Optional[Dict[str, Any]] = None
        self.handed_off = False
        # Bu mesajda açılan talebin durumu ("pending" veya "held"). Önceki talebin
        # onayı yenisi için söylenemez.
        self.booked = ""

    def run(self, name: str, raw_arguments: str) -> Dict[str, Any]:
        """Hatalı argüman veya bilinmeyen araçta istisna fırlatmaz, modele açıklama döner."""
        try:
            args = json.loads(raw_arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError("nesne değil")
        except ValueError as e:
            logger.warning("Geçersiz araç argümanı: %s", type(e).__name__)
            return {"error": "Araç argümanları okunamadı. Tarihleri ve kişi sayısını kullanıcıdan tekrar teyit et."}
        handler = {
            "check_reservation_status": self._check,
            "find_free_dates": self._find,
            "create_booking_request": self._book,
            "notify_staff": self._notify,
        }.get(name)
        if handler is None:
            return {"error": f"Bilinmeyen araç: {name}"}
        try:
            return handler(args)
        except Exception as e:
            logger.error("%s aracı hata verdi: %s: %s", name, type(e).__name__, e)
            return {"error": "Sisteme şu an ulaşılamıyor. Kullanıcıya bunu söyle; tarih veya fiyat uydurma."}

    # --- Araçlar ------------------------------------------------------------

    def _availability(self, args: Dict[str, Any]) -> Dict[str, Any]:
        result = availability_backend.check_reservation_status(
            start_date=args.get("start_date"), end_date=args.get("end_date"),
            guest_count=_integer(args.get("guest_count")), own_stay=self._own_stay())
        if "error" not in result:
            self.session.state.update(start_date=args["start_date"].strip(), end_date=args["end_date"].strip(),
                                      guest_count=_integer(args["guest_count"]))
        self._remember_prices(result)
        return result

    def _check(self, args: Dict[str, Any]) -> Dict[str, Any]:
        result = self._availability(args)
        self.confirmed_stay = result if result.get("is_available") else None
        if self.confirmed_stay:
            others = self.store.competing_requests(self.session.session_id, result["start_date"], result["end_date"])
            if others:
                result = {**result, "note": "Bu geceler için onay bekleyen başka bir talep var. Müsait ama "
                                            "yer ayrılmış değil; bunu kibarca söyle."}
        return result

    def _find(self, args: Dict[str, Any]) -> Dict[str, Any]:
        result = availability_backend.find_free_dates(
            earliest=args.get("earliest"), latest=args.get("latest"),
            nights=_integer(args.get("nights")), guest_count=_integer(args.get("guest_count")),
            own_stay=self._own_stay())
        if "error" not in result:
            self.session.state["guest_count"] = _integer(args["guest_count"])
        self._remember_prices(result)
        return result

    def _book(self, args: Dict[str, Any]) -> Dict[str, Any]:
        name = _short(args.get("guest_name"), 100)
        if not self._guest_wrote(name):
            return {"error": "Misafir adını henüz yazmadı. Adını sor, sonra aracı yeniden çağır."}
        contact = self.session.contact()
        if not contact:
            contact = _short(args.get("phone"), 100)
            digits = "".join(ch for ch in contact if ch.isdigit())
            if not ("@" in contact and self._guest_wrote(contact)) and not (
                    len(digits) >= 8 and digits[-7:] in self._guest_digits()):
                return {"error": "Yetkilinin dönebilmesi için misafirin telefonunu veya e-postasını sor."}

        result = self._availability(args)
        if not result.get("is_available"):
            return result if "error" in result else {
                **result, "error": "Talep açılmadı: bu tarihler uygun değil. Alternatifleri sun."}

        previous = self.store.latest_booking(self.session.session_id)
        saved = self.store.save_request(
            self.session.session_id, BOOKING, guest_name=name, contact=contact,
            language=self.session.state.get("language"), start_date=result["start_date"],
            end_date=result["end_date"], guest_count=result["guest_count"],
            total_price=result["total_price"], note=_short(args.get("note")))
        if saved["changed"]:
            if self.panel:
                outcome, reason = self.panel.send_now(saved)
                if outcome == "refused":
                    self.store.undo_request(saved, previous)
                    availability_backend.forget_calendar()
                    kept = " Misafirin önceki talebi aynen duruyor." if previous and previous["id"] == saved["id"] else ""
                    return {"error": f"Talep açılmadı: {reason or 'bu tarihler az önce doldu.'}{kept} "
                                     "Kullanıcıya söyle, find_free_dates ile başka tarih öner."}
                saved = self.store.get_request(saved["id"])
            self.notifier.notify(saved)
        self.handed_off = True
        held = held_until(saved, self.now)
        self.booked = "held" if held else "pending"
        self.confirmed_stay = result
        return {"request_saved": True, "request_number": saved["id"],
                "status": (f"Geceler {held:%d.%m %H:%M} saatine kadar misafir için ayrıldı. " if held else
                           "Yer ayrılmadı. ") + "Yetkilinin onayı bekleniyor, rezervasyon henüz kesin değil.",
                "check_in": result["check_in"], "check_out": result["check_out"],
                "guest_count": result["guest_count"], "total_price": result["total_price"], "currency": "TRY"}

    def _notify(self, args: Dict[str, Any]) -> Dict[str, Any]:
        reason = args.get("reason")
        self.hand_off(reason if reason in STAFF_REASONS else "question", _short(args.get("note")))
        return {"notified": True, "status": "Yetkiliye iletildi. Dönüş için süre sözü verme."}

    def hand_off(self, reason: str, note: str = "") -> None:
        state = self.session.state
        saved = self.store.save_request(
            self.session.session_id, HANDOFF, reason=reason, note=note, contact=self.session.contact(),
            language=state.get("language"), start_date=state.get("start_date"), end_date=state.get("end_date"),
            guest_count=state.get("guest_count"))
        if saved["changed"]:
            self.notifier.notify(saved)
        self.handed_off = True

    # --- Yardımcılar --------------------------------------------------------

    def _own_stay(self) -> Optional[Tuple[date, date]]:
        request = self.store.latest_booking(self.session.session_id)
        if not held_until(request, self.now):
            return None
        return date.fromisoformat(request["start_date"]), date.fromisoformat(request["end_date"])

    def _remember_prices(self, result: Dict[str, Any]) -> None:
        quotes = self.session.state.setdefault("quotes", [])
        quotes.extend([amount, self.now] for amount in sorted(amounts_in_result(result)))
        del quotes[:-60]

    def _guest_text(self) -> str:
        return "\n".join(str(m.get("content") or "") for m in self.session.messages if m.get("role") == "user")

    def _guest_digits(self) -> str:
        return "".join(ch for ch in self._guest_text() if ch.isdigit())

    def _guest_wrote(self, value: str) -> bool:
        """Değer gerçekten misafirin mesajlarında geçiyor mu? Model ad uydurmasın."""
        words = [w for w in re.findall(r"[^\W\d_]{2,}", fold(value))]
        text = fold(self._guest_text())
        return bool(words) and any(re.search(rf"\b{re.escape(w)}", text) for w in words)
