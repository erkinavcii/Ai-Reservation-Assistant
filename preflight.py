"""Canlıya geçmeden önce ayarları dener ve sıradaki eksiği söyler.

    python preflight.py             # hiçbir yere yazmaz, kimseye mesaj atmaz
    python preflight.py --telegram  # ayrıca SANA bir deneme bildirimi gönderir

Yalnızca okur: modele tek kelimelik bir soru sorar, villanın takvimini ve panel
bağlantısını kontrol eder, Telegram ve WhatsApp bilgilerinin geçerliliğine bakar.
"""
import argparse
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, List, Optional

import httpx

import availability_backend
import config
import notifier
import panel_sync
from availability_rules import BUSY, CalendarUnavailable
from property_profile import load_profile
from texts import fold, format_money
from whatsapp_app import WhatsAppSettings

OK, MISSING, WARNING = "tamam", "EKSİK", "dikkat"
# Misafirin en çok sorduğu, sitede olmayan bilgiler
EXPECTED_FACTS = ("giriş", "evcil", "havuz")


@dataclass
class Result:
    state: str
    title: str
    detail: str = ""


def check_model(client: Any = None) -> Result:
    title = "Yapay zekâ modeli"
    if config.llm_problems():
        return Result(MISSING, title, config.llm_problems()[0])
    try:
        (client or config.get_openai_client()).chat.completions.create(
            messages=[{"role": "user", "content": "Yalnızca 'tamam' yaz."}], **config.llm_request_options())
    except Exception as e:
        return Result(MISSING, title, f"{config.LLM_MODEL} cevap vermedi ({type(e).__name__}). Anahtarı ve bakiyeyi kontrol et.")
    return Result(OK, title, f"{config.LLM_MODEL} cevap veriyor. Konuşmaları denemek için: python evaluate.py")


def check_profile() -> Result:
    title = "Villa bilgileri"
    if not config.PROPERTY_PROFILE_JSON and not os.path.isfile(config.PROPERTY_PROFILE_PATH):
        return Result(MISSING, title, f"{config.PROPERTY_PROFILE_PATH} yok. tesis/property.example.json dosyasını kopyalayıp "
                                      "doldur ya da aynı metni PROPERTY_PROFILE_JSON ayarına yaz.")
    try:
        profile = load_profile()
    except ValueError as e:
        return Result(MISSING, title, f"Dosya okunamadı: {e}")
    absent = [word for word in EXPECTED_FACTS if not any(fold(word) in fold(key) for key in profile.facts)]
    if absent:
        return Result(WARNING, title, f"Şunlar yazılmamış, asistan bu soruları sana iletir: {', '.join(absent)}")
    if not profile.privacy_url:
        return Result(MISSING, title, "privacy_url boş. Gerçek misafirden önce aydınlatma metninin adresini yaz.")
    return Result(OK, title, f"{len(profile.facts)} bilgi ve gizlilik adresi var")


def check_calendar() -> Result:
    title = "Villanın takvimi"
    if config.AVAILABILITY_BACKEND != "otel":
        return Result(MISSING, title, "AVAILABILITY_BACKEND=otel değil; asistan uydurma deneme takvimini kullanıyor.")
    problems = availability_backend.config_problems()
    if problems:
        return Result(MISSING, title, problems[0])
    backend = availability_backend.get_backend()
    try:
        backend.warm()
        rules, night = backend._load()
    except (httpx.HTTPError, ValueError, CalendarUnavailable) as e:
        return Result(MISSING, title, f"Okunamadı ({type(e).__name__}). OTEL_API_BASE_URL ve OTEL_PROPERTY_SLUG değerlerini kontrol et.")
    today = backend._today()
    prices = [p for p in (night(today + timedelta(days=i)) for i in range(365)) if p not in (None, BUSY)]
    if not prices:
        return Result(MISSING, title, "Önümüzdeki bir yılda satılabilir gece yok; fiyatları ve kapalı günleri kontrol et.")
    return Result(OK, title, f"{(backend.last_info or {}).get('name')}: en fazla {rules.max_guests} kişi, en az "
                             f"{rules.min_stay} gece, {len(prices)} boş gece, gecelik {format_money(min(prices), 'tr')} - {format_money(max(prices), 'tr')}")


def check_panel(client: httpx.Client) -> Result:
    title = "Talepleri panele yazma"
    if not config.OTEL_ASSISTANT_KEY:
        return Result(WARNING, title, "OTEL_ASSISTANT_KEY boş; talepler panele yazılmaz, yalnızca /requests ile görünür.")
    if panel_sync.config_problems():
        return Result(MISSING, title, panel_sync.config_problems()[0])
    try:
        response = client.get(f"{config.OTEL_API_BASE_URL.rstrip('/')}/api/asistan/talepler/",
                              params={"ref": str(uuid.uuid4())}, headers={"X-Assistant-Key": config.OTEL_ASSISTANT_KEY})
    except httpx.HTTPError as e:
        return Result(MISSING, title, f"Panele ulaşılamadı ({type(e).__name__}).")
    if response.status_code == 200:
        return Result(OK, title, "Anahtar kabul edildi")
    return Result(MISSING, title, {
        403: "Anahtar panelinkiyle aynı değil (panelde ASSISTANT_API_KEY).",
        404: "Panelde bağlantı kapalı: asistan-talepleri dalı yayında değil veya ASSISTANT_API_KEY tanımlı değil.",
    }.get(response.status_code, f"Panel HTTP {response.status_code} döndü."))


def check_owner(client: httpx.Client, send: bool = False) -> Result:
    title = "Sana haber verme"
    if notifier.config_problems():
        return Result(MISSING, title, notifier.config_problems()[0])
    if config.OWNER_NOTIFY == "log":
        return Result(MISSING, title, "OWNER_NOTIFY=log; indirim, iptal ve şikâyet mesajlarından haberin olmaz. Telegram botunu bağla.")
    if config.OWNER_NOTIFY != "telegram":
        return Result(OK, title, config.OWNER_NOTIFY)
    api = f"https://api.telegram.org/bot{config.OWNER_TELEGRAM_BOT_TOKEN}"
    chat = {"chat_id": config.OWNER_TELEGRAM_CHAT_ID}
    try:
        response = (client.post(f"{api}/sendMessage", json={**chat, "text": "Rezervasyon asistanı: deneme bildirimi"}) if send
                    else client.get(f"{api}/getChat", params=chat))
    except httpx.HTTPError as e:
        return Result(MISSING, title, f"Telegram'a ulaşılamadı ({type(e).__name__}).")
    if response.status_code != 200:
        return Result(MISSING, title, "Telegram bot anahtarı ya da sohbet numarası yanlış; bota önce sen bir mesaj yazmalısın.")
    return Result(OK, title, "Deneme bildirimi gönderildi" if send else "Telegram bağlı. Denemek için: python preflight.py --telegram")


def check_whatsapp(client: httpx.Client, settings: Optional[WhatsAppSettings] = None) -> Result:
    title = "WhatsApp"
    settings = settings or WhatsAppSettings.from_env()
    problems = settings.problems()
    if problems:
        return Result(MISSING, title, " ".join(problems))
    if settings.dry_run:
        return Result(WARNING, title, "WHATSAPP_DRY_RUN açık; mesajlar okunur, cevap gönderilmez.")
    try:
        response = client.get(f"https://graph.facebook.com/{settings.graph_version}/{settings.phone_number_id}",
                              params={"fields": "verified_name"},
                              headers={"Authorization": f"Bearer {settings.access_token}"})
    except httpx.HTTPError as e:
        return Result(MISSING, title, f"Meta'ya ulaşılamadı ({type(e).__name__}).")
    if response.status_code != 200:
        return Result(MISSING, title, "Meta anahtarı ya da WHATSAPP_PHONE_NUMBER_ID yanlış veya süresi dolmuş.")
    if settings.allowed_numbers:
        return Result(WARNING, title, f"Yalnızca {len(settings.allowed_numbers)} izinli numaraya cevap verir (deneme).")
    return Result(OK, title, "Herkese cevap verir")


def run_checks(client: Optional[httpx.Client] = None, send_telegram: bool = False) -> List[Result]:
    client = client or httpx.Client(timeout=panel_sync.BACKGROUND_TIMEOUT)
    checks: List[Callable[[], Result]] = [
        check_model, check_profile, check_calendar, lambda: check_panel(client),
        lambda: check_owner(client, send_telegram), lambda: check_whatsapp(client)]
    return [check() for check in checks]


def report(results: List[Result]) -> str:
    lines = [f"{number}. [{r.state}] {r.title}: {r.detail}" for number, r in enumerate(results, 1)]
    missing = [r for r in results if r.state == MISSING]
    return "\n".join([*lines, "", f"Sıradaki adım: {missing[0].title}" if missing else "Eksik yok."])


def main() -> int:
    parser = argparse.ArgumentParser(description="Canlıya geçiş kontrolü")
    parser.add_argument("--telegram", action="store_true", help="sana bir deneme bildirimi gönder")
    results = run_checks(send_telegram=parser.parse_args().telegram)
    print(report(results))
    return 1 if any(r.state == MISSING for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
