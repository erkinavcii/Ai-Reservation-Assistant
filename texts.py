"""Modelin yazmadığı sabit metinler (Türkçe, İngilizce, Rusça) ve dil tahmini.

Model misafirin dilinde cevap verir; buradaki dil tahmini yalnızca bu sabit
metinler için kullanılır. Tanınmayan dillerde İngilizceye düşülür.
"""
import re
from datetime import date
from typing import Any, Dict, Optional

DEFAULT_LANGUAGE = "tr"

TEXTS: Dict[str, Dict[str, str]] = {
    "connection": {
        "tr": "Şu anda sistemimde bir sorun var. Mesajınızı tesis yetkilisine ilettim, size dönüş yapılacak.",
        "en": "I'm having a technical problem right now. I've passed your message to the property's staff and they will get back to you.",
        "ru": "Сейчас у меня техническая неполадка. Я передал ваше сообщение сотруднику, вам ответят.",
    },
    "handed_off": {
        "tr": "Bu konuda size yanlış bilgi vermek istemem. Sorunuzu tesis yetkilisine ilettim, size dönüş yapılacak.",
        "en": "I don't want to give you wrong information on this. I've passed your question to the property's staff and they will get back to you.",
        "ru": "Не хочу дать вам неверную информацию. Я передал ваш вопрос сотруднику, вам ответят.",
    },
    "limit": {
        "tr": "Kısa sürede çok fazla mesaj aldım, bu yüzden bir süre cevap veremeyeceğim. Tesis yetkilisine haber verdim.",
        "en": "I've received too many messages in a short time, so I can't reply for a while. I've let the property's staff know.",
        "ru": "За короткое время пришло слишком много сообщений, поэтому некоторое время я не смогу отвечать. Я сообщил сотруднику.",
    },
    "unsupported": {
        "tr": "Şu an yalnızca yazılı mesajları okuyabiliyorum. Tarihlerinizi ve kişi sayınızı yazar mısınız? 🙏",
        "en": "I can only read text messages for now. Could you type your dates and the number of guests? 🙏",
        "ru": "Пока я могу читать только текстовые сообщения. Напишите, пожалуйста, даты и количество гостей 🙏",
    },
    "ai_notice": {
        "tr": "Ben yapay zekâ asistanıyım; rezervasyonu tesis yetkilisi onaylar.",
        "en": "I'm an AI assistant; bookings are confirmed by the property's staff.",
        "ru": "Я ИИ-ассистент; бронирование подтверждает сотрудник.",
    },
    "privacy": {
        "tr": "Kişisel verileriniz: {url}",
        "en": "Your personal data: {url}",
        "ru": "Ваши персональные данные: {url}",
    },
}

_WEEKDAYS = {
    "tr": ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "ru": ("пн", "вт", "ср", "чт", "пт", "сб", "вс"),
}
_MONTHS = {
    "tr": ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
           "Ekim", "Kasım", "Aralık"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"),
    "ru": ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
           "октября", "ноября", "декабря"),
}

_TR_WORDS = frozenset("""merhaba selam slm selamlar musait bos yer var mi mu fiyat ne kadar kac kisi gece
    gun hafta ay icin tarih tarihler rezervasyon iptal evet hayir tamam tesekkurler tesekkur sagol olur
    lutfen indirim havuz villa kalmak istiyorum istiyoruz biz ben ocak subat mart nisan mayis haziran
    temmuz agustos eylul ekim kasim aralik cocuk yetiskin bebek nerede nasil""".split())
_EN_WORDS = frozenset("""hello hi hey is are there the a an available availability price how much many people
    guests guest night nights week for from to we would like want book booking reservation cancel yes no
    please thanks thank you do does have can could what where when pool discount january february march
    april may june july august september october november december adults children and i it
    ich wir und ist sind haben haus nacht personen bitte danke preis verfugbar hallo guten tag""".split())


def fold(text: str) -> str:
    """Karşılaştırma için küçük harf ve sade Latin; 'İ' ve 'ı' doğru küçülür."""
    return text.lower().replace("i̇", "i").translate(str.maketrans("ıçğöşüâî", "icgosuai"))


def detect_language(text: str, previous: Optional[str] = None) -> str:
    """Kısa veya belirsiz mesajlarda ('ok', '4') önceki dil korunur."""
    fallback = previous if previous in _MONTHS else DEFAULT_LANGUAGE
    if len(re.findall(r"[а-яё]", text.lower())) >= 2:
        return "ru"
    if re.search(r"[ğışİ]", text):
        return "tr"
    words = re.findall(r"[a-z]+", fold(text))
    turkish = sum(w in _TR_WORDS for w in words)
    other = sum(w in _EN_WORDS for w in words)
    if turkish == other:
        return fallback
    return "tr" if turkish > other else "en"


def text(key: str, language: Optional[str]) -> str:
    options = TEXTS[key]
    return options.get(language or DEFAULT_LANGUAGE, options["en"])


def format_date(d: date, language: str) -> str:
    language = language if language in _MONTHS else "en"
    weekday, month = _WEEKDAYS[language][d.weekday()], _MONTHS[language][d.month - 1]
    if language == "tr":
        return f"{d.day} {month} {d.year} {weekday}"
    return f"{weekday} {d.day} {month} {d.year}"


def format_money(amount: Any, language: str) -> str:
    whole = float(amount).is_integer()
    grouped = f"{amount:,.0f}" if whole else f"{amount:,.2f}"
    if language == "tr":
        return grouped.translate(str.maketrans(",.", ".,")) + " TL"
    if language == "ru":
        return grouped.replace(",", " ").replace(".", ",") + " TRY"
    return grouped + " TRY"


def stay_summary(stay: Dict[str, Any], guest_count: int, language: str) -> str:
    """Kontrol edilen tarih ve fiyatı takvimdeki haliyle yazar. Modelin
    cümlesinden bağımsızdır; misafir yanlış anlaşılan tarihi burada görür."""
    start = format_date(date.fromisoformat(stay["start_date"]), language)
    end = format_date(date.fromisoformat(stay["end_date"]), language)
    nights, price = stay["nights"], format_money(stay["total_price"], language)
    if language == "tr":
        detail = f"{nights} gece, {guest_count} kişi, toplam {price}"
    elif language == "ru":
        detail = f"Ночей: {nights}, гостей: {guest_count}, итого {price}"
    else:
        detail = (f"{nights} night{'s' if nights != 1 else ''}, "
                  f"{guest_count} guest{'s' if guest_count != 1 else ''}, total {price}")
    return f"📅 {start} – {end}\n{detail}"
