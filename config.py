import logging
import os
from urllib.parse import urlparse

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

logger = logging.getLogger("config")


def _first_env(*names, default=""):
    """Listedeki ilk dolu ortam değişkenini döner."""
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return default


# --- Dil modeli -------------------------------------------------------------
# OpenAI uyumlu her sağlayıcıyla çalışır. Eski DEEPSEEK_* adları da geçerlidir.
PLACEHOLDER_API_KEY = "sk-placeholder-replace-with-your-key"
LLM_API_KEY = _first_env("LLM_API_KEY", "DEEPSEEK_API_KEY", default=PLACEHOLDER_API_KEY)
LLM_BASE_URL = _first_env("LLM_BASE_URL", "DEEPSEEK_BASE_URL", default="https://api.deepseek.com")

DEFAULT_MODEL = "deepseek-flash"
# Kapatılan eski adlar (deepseek-chat ve -reasoner 24 Temmuz 2026'da); istek hata döner.
RETIRED_DEEPSEEK_MODELS = ("deepseek-chat", "deepseek-reasoner", "deepseek-coder")


def is_deepseek(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    return host == "deepseek.com" or host.endswith(".deepseek.com")


def resolve_model(name: str, base_url: str) -> str:
    """Kapatılmış DeepSeek adlarını güncel modele çevirir. Eski .env dosyaları
    'deepseek-chat' yazdığı için yalnızca varsayılanı değiştirmek yetmez."""
    if is_deepseek(base_url) and name in RETIRED_DEEPSEEK_MODELS:
        logger.warning("%s modeli kapatıldı; yerine %s kullanılıyor. .env dosyasını güncelleyin.",
                       name, DEFAULT_MODEL)
        return DEFAULT_MODEL
    return name


LLM_MODEL = resolve_model(_first_env("LLM_MODEL", "DEEPSEEK_MODEL", default=DEFAULT_MODEL), LLM_BASE_URL)

# DeepSeek'te düşünme modu varsayılan olarak açıktır: cevabı yavaşlatır, çıktı
# ücretini artırır ve temperature'ı geçersiz kılar. Kısa rezervasyon
# konuşmalarında kapalı tutulur.
LLM_THINKING = os.getenv("LLM_THINKING", "disabled").strip().lower()
# Tek cevabın üst sınırı; model uzayıp gitmesin.
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "700"))


def llm_problems() -> list:
    """Sunucu başlamadan önce düzeltilmesi gereken model ayarları."""
    if LLM_API_KEY in ("", PLACEHOLDER_API_KEY, "your_deepseek_api_key_here"):
        return ["DEEPSEEK_API_KEY (veya LLM_API_KEY) tanımlı değil; asistan cevap üretemez."]
    return []


def llm_request_options() -> dict:
    """Her model isteğine eklenen, sağlayıcıya göre değişen ayarlar."""
    options = {"model": LLM_MODEL}
    thinking = is_deepseek(LLM_BASE_URL) and LLM_THINKING == "enabled"
    if is_deepseek(LLM_BASE_URL):
        options["extra_body"] = {"thinking": {"type": "enabled" if thinking else "disabled"}}
    if not thinking:
        # Düşük sıcaklık: tarih ve fiyat cevapları tutarlı olsun.
        options["temperature"] = 0.3
        # Düşünme açıkken sınır konmaz; düşünme metni de bu sınırdan yer.
        options["max_tokens"] = LLM_MAX_TOKENS
    return options


# LLM çağrısı için zaman aşımı (saniye) ve yeniden deneme sayısı.
# SDK varsayılanı 600 sn; müşteri 10 dakika cevap beklememeli.
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "2"))

# API erişim anahtarı. /chat ve /session/clear bu anahtar olmadan çalışmaz.
API_AUTH_TOKEN = os.getenv("API_AUTH_TOKEN", "")
# Yalnızca yerel geliştirme için: anahtarsız çalışmaya izin verir.
ALLOW_NO_AUTH = os.getenv("ALLOW_NO_AUTH", "false").lower() in ("1", "true", "yes")

# Tesisin saat dilimi. "Bugün" ve göreli tarihler buna göre hesaplanır.
TIMEZONE = os.getenv("TIMEZONE", "Europe/Istanbul")

# Asistanın söyleyebileceği tesis bilgileri (ad, evcil hayvan, giriş saati...)
# Dosya taşımanın zor olduğu sunucularda aynı JSON, PROPERTY_PROFILE_JSON
# değişkenine de yazılabilir; doluysa dosyadan önce gelir.
PROPERTY_PROFILE_JSON = os.getenv("PROPERTY_PROFILE_JSON", "").strip()
PROPERTY_PROFILE_PATH = os.getenv("PROPERTY_PROFILE_PATH", "").strip() or "tesis/property.json"

# Müsaitlik kaynağı: "mock" (deneme verisi) veya "otel" (otel-projesi takvimi).
AVAILABILITY_BACKEND = os.getenv("AVAILABILITY_BACKEND", "mock").strip().lower()
# otel-projesi backend kök adresi, ör. https://api.ornek.com (sonunda /api yok)
OTEL_API_BASE_URL = os.getenv("OTEL_API_BASE_URL", "").strip()
# Villanın slug'ı: /api/properties/<slug>/ adresindeki kısa ad
OTEL_PROPERTY_SLUG = os.getenv("OTEL_PROPERTY_SLUG", "").strip()
OTEL_HTTP_TIMEOUT_SECONDS = float(os.getenv("OTEL_HTTP_TIMEOUT_SECONDS", "10"))
# Takvim bu kadar saniye önbellekte tutulur (otel-projesi de 60 sn tutuyor).
OTEL_CACHE_SECONDS = float(os.getenv("OTEL_CACHE_SECONDS", "60"))
# Dolu ise rezervasyon talepleri otel-projesi paneline de yazılır. Panelin
# ASSISTANT_API_KEY ayarıyla aynı değer olmalı.
OTEL_ASSISTANT_KEY = os.getenv("OTEL_ASSISTANT_KEY", "").strip()
# Yazılamayan talepler bu aralıkla yeniden denenir, paneldeki kararlar okunur.
PANEL_SYNC_MINUTES = float(os.getenv("PANEL_SYNC_MINUTES", "10"))


def get_openai_client():
    return OpenAI(
        api_key=LLM_API_KEY,
        base_url=LLM_BASE_URL,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=LLM_MAX_RETRIES,
    )

# Konuşma hafızası: "sqlite" (kalıcı, varsayılan) veya "memory" (yeniden başlayınca silinir)
SESSION_STORE = os.getenv("SESSION_STORE", "sqlite").strip().lower()
SESSION_DB_PATH = os.getenv("SESSION_DB_PATH", "data/sessions.db")
# Bu kadar gündür hareketsiz konuşmalar silinir (0 = süresiz saklama)
SESSION_RETENTION_DAYS = float(os.getenv("SESSION_RETENTION_DAYS", "30"))

# --- Talepler ve yetkiliye haber -------------------------------------------
OPS_DB_PATH = os.getenv("OPS_DB_PATH", "data/ops.db")
REQUEST_RETENTION_DAYS = float(os.getenv("REQUEST_RETENTION_DAYS", "180"))
OWNER_NOTIFY = os.getenv("OWNER_NOTIFY", "log").strip().lower()
OWNER_TELEGRAM_BOT_TOKEN = os.getenv("OWNER_TELEGRAM_BOT_TOKEN", "").strip()
OWNER_TELEGRAM_CHAT_ID = os.getenv("OWNER_TELEGRAM_CHAT_ID", "").strip()
OWNER_WEBHOOK_URL = os.getenv("OWNER_WEBHOOK_URL", "").strip()

# --- Kötüye kullanım ve maliyet sınırları -----------------------------------
# Bir misafirin saatte / günde yazabileceği mesaj sayısı (0 = sınırsız)
MAX_MESSAGES_PER_HOUR = int(os.getenv("MAX_MESSAGES_PER_HOUR", "40"))
MAX_MESSAGES_PER_DAY = int(os.getenv("MAX_MESSAGES_PER_DAY", "120"))
# Bütün misafirler için günlük model çağrısı sınırı (0 = sınırsız)
LLM_DAILY_CALL_LIMIT = int(os.getenv("LLM_DAILY_CALL_LIMIT", "3000"))
# Söylenen fiyat bu kadar saat geçerli sayılır; sonra takvim yeniden sorulur.
QUOTE_VALID_HOURS = float(os.getenv("QUOTE_VALID_HOURS", "12"))
