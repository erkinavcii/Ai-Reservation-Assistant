import os
from dotenv import load_dotenv
from openai import OpenAI

# Load environment variables
load_dotenv()

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "sk-placeholder-replace-with-your-key")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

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

# Müsaitlik kaynağı: "mock" (deneme verisi) veya "otel" (otel-projesi takvimi).
AVAILABILITY_BACKEND = os.getenv("AVAILABILITY_BACKEND", "mock").strip().lower()
# otel-projesi backend kök adresi, ör. https://api.ornek.com (sonunda /api yok)
OTEL_API_BASE_URL = os.getenv("OTEL_API_BASE_URL", "").strip()
# Villanın slug'ı: /api/properties/<slug>/ adresindeki kısa ad
OTEL_PROPERTY_SLUG = os.getenv("OTEL_PROPERTY_SLUG", "").strip()
OTEL_HTTP_TIMEOUT_SECONDS = float(os.getenv("OTEL_HTTP_TIMEOUT_SECONDS", "10"))
# Takvim bu kadar saniye önbellekte tutulur (otel-projesi de 60 sn tutuyor).
OTEL_CACHE_SECONDS = float(os.getenv("OTEL_CACHE_SECONDS", "60"))


# Initialize OpenAI client with DeepSeek settings
def get_openai_client():
    return OpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=LLM_MAX_RETRIES,
    )

# Konuşma hafızası: "sqlite" (kalıcı, varsayılan) veya "memory" (yeniden başlayınca silinir)
SESSION_STORE = os.getenv("SESSION_STORE", "sqlite").strip().lower()
SESSION_DB_PATH = os.getenv("SESSION_DB_PATH", "data/sessions.db")
# Bu kadar gündür hareketsiz konuşmalar silinir (0 = süresiz saklama)
SESSION_RETENTION_DAYS = float(os.getenv("SESSION_RETENTION_DAYS", "30"))
