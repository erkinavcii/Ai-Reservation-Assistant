"""Modelin cevabını misafire gitmeden önce denetler.

Prompt kuralları bir ricadır; ısrarcı bir misafir ya da hatalı bir model
onları aşabilir. Burası son kapıdır ve şunları durdurur:
  1. Takvimden gelmeyen bir fiyat
  2. İndirim sözü
  3. Yapılmamış bir işlemi yapılmış gibi söylemek (onaylandı, iptal edildi)
  4. Tesis bilgilerinde olmayan bağlantı veya IBAN
"""
import re
from typing import Iterable, List, Set

# --- Fiyat ------------------------------------------------------------------

_CURRENCY = (r"(?:₺|€|\$|£|₽|\btl\b|\btry\b|\blira\w*|\beur\b|\beuros?\b|\bavro\b|\busd\b|\bdolar\w*|"
             r"\bdollars?\b|\bgbp\b|\bpounds?\b|\bsterlin\w*|\bлир\w*|\bевро\b|\bдоллар\w*|\bруб\w*)")
_NUMBER = r"\d{1,3}(?:[.,\s\u00a0\u202f']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_SCALE = r"(?:\s*(bin|k|тыс\w*|thousand)\b\.?)?"
_AMOUNT_THEN_CURRENCY = re.compile(rf"(?<![\d.,])({_NUMBER}){_SCALE}\s*(?:türk\s+|turkish\s+|турецк\w+\s+)?{_CURRENCY}", re.I)
_CURRENCY_THEN_AMOUNT = re.compile(rf"{_CURRENCY}\s*({_NUMBER}){_SCALE}", re.I)
# Para birimi yazılmamış ama binlik ayracı olan sayı: "toplam 26.000"
_GROUPED_NUMBER = re.compile(r"(?<![\d.,+])\d{1,3}(?:[.,\u00a0\u202f']\d{3})+(?:[.,]\d{1,2})?(?!\d)")
# Ayraçsız ve para birimsiz: "toplam 26000"
_LABELLED_NUMBER = re.compile(r"\b(?:toplam|fiyat\w*|ücret\w*|total|price|итого|цена)\b\D{0,15}(\d{4,7})(?![\d.\-/])", re.I)
_YEARS = range(2024, 2041)
# "yirmi bin lira", "twenty thousand lira": rakamsız tutar denetlenemez
_WORD_AMOUNT = re.compile(r"[^\W\d]+\s+(?:bin|thousand|тысяч\w*)\s+" + _CURRENCY, re.I)


def _to_number(raw: str, scale: str = "") -> float:
    raw = re.sub(r"[\s\u00a0\u202f']", "", raw)
    decimals = re.search(r"[.,](\d{1,2})$", raw)
    whole = re.sub(r"[.,]", "", raw[:decimals.start()] if decimals else raw)
    value = float(f"{whole}.{decimals.group(1)}" if decimals else whole)
    return value * 1000 if scale else value


def extract_amounts(text: str) -> Set[float]:
    """Metindeki para tutarları."""
    found = {_to_number(m.group(1), m.group(2) or "") for pattern in
             (_AMOUNT_THEN_CURRENCY, _CURRENCY_THEN_AMOUNT) for m in pattern.finditer(text)}
    found |= {_to_number(m.group(0)) for m in _GROUPED_NUMBER.finditer(text)}
    found |= {float(m.group(1)) for m in _LABELLED_NUMBER.finditer(text) if int(m.group(1)) not in _YEARS}
    return found


def amounts_in_result(result: dict) -> Set[float]:
    """Bir araç sonucunda misafire söylenebilecek bütün tutarlar."""
    amounts: Set[float] = set()

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("total_price", "average_nightly_price") and isinstance(item, (int, float)):
                    amounts.add(float(item))
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(result)
    return amounts


def _unknown_amounts(text: str, allowed: Iterable[float]) -> List[float]:
    allowed = list(allowed)
    # Gecelik ortalama kuruşlu çıkabilir; 1 TL'ye kadar yuvarlama kabul edilir.
    return sorted(a for a in extract_amounts(text) if not any(abs(a - b) <= 1 for b in allowed))


# --- Sözler -----------------------------------------------------------------

_DISCOUNT_PERCENT = re.compile(
    r"(?:%\s?\d+|\d+\s?%|yüzde\s+\w+|\d+\s+percent)[^.!?\n]{0,30}(?:indirim|iskonto|discount|\boff\b|скидк)|"
    r"(?:indirim|iskonto|discount|скидк)[^.!?\n]{0,30}(?:%\s?\d+|\d+\s?%)", re.I)
_DISCOUNT_PROMISE = re.compile(
    r"(?:indirim\w*|iskonto\w*)\s+(?:yaptım|yapıyorum|yaparım|yaparız|yapabilirim|yapabiliriz|uygul(?:adım|arım|arız)|"
    r"uygulayabilir\w+|uyguluyor\w+|tanımla(?:dım|rım|rız)|tanımlayabilir\w+|sağlar(?:ım|ız)|sağlayabilir\w+|verebilir\w+|veriyor\w+)|"
    r"\b(?:can|could|will|i'll|we'll|i've|we've)\s+(?!not\b)(?:\w+\s+){0,2}?(?:offer|give|gave|given|apply|applied|do|make)\b[^.!?\n]{0,25}\bdiscount|"
    r"(?<!не )\b(?:сделаю|сделаем|дам|дадим|предоставлю|предоставим|можем\s+\w+|могу\s+\w+)\s+(?:вам\s+)?(?:\w+\s+)?скидк", re.I)

_DONE_TR = re.compile(
    r"(?:rezervasyonunuz\w*|rezervasyonu\w*|konaklamanız\w*|ödemeniz\w*|kaporanız\w*)\s+(?:[^.!?\n]{0,30}\s)?"
    r"(?:onaylandı|onaylanmıştır|onayladım|kesinleşti|kesinleşmiştir|tamamlandı|tamamlanmıştır|yapıldı|yapılmıştır|"
    r"oluşturuldu|oluşturulmuştur|alındı|alınmıştır|iptal\s+(?:edildi|edilmiştir|ettim|ediyorum)|yaptım)\b", re.I)
_DONE_EN = re.compile(
    r"\b(?:your|the)\s+(?:booking|reservation|stay|payment|deposit)\s+(?:is|has\s+been|was)\s+(?:now\s+|successfully\s+)?"
    r"(?:confirmed|booked|cancell?ed|completed?|received|secured)\b|"
    r"\bi(?:'ve|\s+have)\s+(?:now\s+|just\s+)?(?:booked|confirmed|cancell?ed)\b", re.I)
_DONE_RU = re.compile(
    r"\b(?:бронирование|бронь|резерв|оплата)\s+(?:успешно\s+)?(?:подтвержден\w*|подтверждён\w*|отменен\w*|отменён\w*|"
    r"оформлен\w*|получен\w*)|\bя\s+(?:забронировал|отменил|подтвердил)\w*", re.I)
_CONDITION = re.compile(
    r"\b(?:once|when|if|after|until|before|as soon as|когда|если|после|как только|пока)\b", re.I)


# "Sizin için ayırdım": geceler panelde gerçekten tutulmuyorsa söylenemez
_HELD = re.compile(
    r"\b(?:sizin\s+için|adınıza|size)\s+(?:[^.!?\n]{0,20}\s)?(?:ayır(?:dım|dık)|ayrıl(?:dı|mıştır)|tut(?:tum|tuk|uldu|uluyor|uyoruz))\b|"
    r"\b(?:tarihler|geceler|villa|yeriniz)\w*\s+(?:[^.!?\n]{0,20}\s)?(?:ayır(?:dım|dık)|ayrıl(?:dı|mıştır)|tutuldu)\b|"
    r"(?<!not )(?<!n't )\b(?:held|holding|reserved|set\s+aside)\b[^.!?\n]{0,25}\bfor\s+you\b|"
    r"\b(?:забронировал|зарезервирова|удержива)\w*[^.!?\n]{0,25}\b(?:за\s+вами|для\s+вас)\b", re.I)

_PAYMENT = re.compile(r"ödeme|kapora|payment|deposit|оплат", re.I)
# Yetkilinin panelde verdiği karar -> o karardan sonra söylenebilecek sözler
_ALLOWED_AFTER = {
    "confirmed": re.compile(r"onaylan|kesinleş|confirmed|booked|secured|подтвержд", re.I),
    "cancelled": re.compile(r"iptal\s+edil|cancell?ed|отмен", re.I),
}


def _claims_done(text: str, request_status: str = "") -> bool:
    allowed = _ALLOWED_AFTER.get(request_status)

    def unfounded(match: "re.Match") -> bool:
        said = match.group(0)
        return not (allowed and allowed.search(said) and not _PAYMENT.search(said))

    if any(unfounded(m) for m in _DONE_TR.finditer(text)):
        return True
    for sentence in re.split(r"[.!?\n]+", text):
        if _CONDITION.search(sentence):
            continue
        if any(unfounded(m) for pattern in (_DONE_EN, _DONE_RU) for m in pattern.finditer(sentence)):
            return True
    return False


_LINK = re.compile(r"(?:https?://|www\.)[^\s<>\"')]+", re.I)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\s?[A-Z0-9]{0,4}\b")

# "Yetkiliye ilettim", "size dönüş yapılacak" gibi, arkasında kayıt olması gereken sözler
_FORWARDED = re.compile(
    r"\bilet(?:tim|iyorum|eceğim|ildi|ilmiştir)\b|\bhaber ver(?:dim|iyorum|eceğim)\b|\bdönüş yap(?:acak|ılacak|acağız)|"
    r"\bpass(?:ed|ing)?\b[^.!?\n]{0,40}\b(?:on|along|to)\b|\bforwarded\b|\bget back to you\b|"
    r"\b(?:owner|staff|team|manager|we|they)\s+will\s+(?:contact|call|reach|message|reply)|"
    r"\bпереда(?:л|м|ю)\b|\bсвяж(?:утся|емся|ется)\b|\bвам ответят\b", re.I)


def promises_follow_up(reply: str) -> bool:
    """Cevap, yetkilinin haberdar edildiğini veya döneceğini söylüyor mu?"""
    return bool(_FORWARDED.search(reply))


def _percents(text: str) -> Set[str]:
    return {number for m in _DISCOUNT_PERCENT.finditer(text) for number in re.findall(r"\d+", m.group(0))}


def _discount_is_in_facts(reply: str, facts_text: str) -> bool:
    """Tesis bilgilerinde yazan indirim oranı, hangi dilde olursa olsun söylenebilir."""
    said = _percents(reply)
    return bool(said) and said <= _percents(facts_text)


def find_problems(reply: str, allowed_amounts: Iterable[float], facts_text: str = "",
                  request_status: str = "") -> List[str]:
    """Cevaptaki sorunları modele düzeltme olarak verilebilecek cümlelerle döner.

    facts_text: tesis bilgileri. Orada yazan tutar ve indirimler söylenebilir.
    request_status: misafirin talebinin gerçek durumu. "confirmed" ise onaylandığı,
    "cancelled" ise iptal edildiği, "held" ise yerin ayrıldığı söylenebilir.
    """
    problems = []
    allowed = set(allowed_amounts) | extract_amounts(facts_text)
    if _unknown_amounts(reply, allowed) or _WORD_AMOUNT.search(reply):
        problems.append("Araç sonucunda olmayan bir tutar yazdın. Yalnızca araçtan gelen TL tutarlarını, "
                        "rakamla ve değiştirmeden kullan; döviz çevirme. Tutar yoksa fiyat yazma.")
    if not _discount_is_in_facts(reply, facts_text) and (
            _DISCOUNT_PROMISE.search(reply) or _DISCOUNT_PERCENT.search(reply)):
        problems.append("İndirim sözü verdin. İndirime yalnızca tesis yetkilisi karar verir.")
    if _claims_done(reply, request_status):
        problems.append("Rezervasyon, iptal veya ödeme tamamlanmış gibi yazdın. Bunları sen yapamazsın; "
                        "talep yalnızca iletilir, onayı yetkili verir.")
    if request_status not in ("held", "confirmed") and _HELD.search(reply):
        problems.append("Yerin ayrıldığını yazdın ama geceler tutulmuyor. Talebin iletildiğini ve onay beklediğini söyle.")
    if any(m.group(0).rstrip(".,!?;:") not in facts_text for m in _LINK.finditer(reply)):
        problems.append("Tesis bilgilerinde olmayan bir bağlantı yazdın. Bağlantı paylaşma.")
    if any(m.group(0).strip() not in facts_text for m in _IBAN.finditer(reply)):
        problems.append("Hesap numarası yazdın. Ödeme bilgisi paylaşma; ödemeyi yetkili anlatır.")
    return problems
