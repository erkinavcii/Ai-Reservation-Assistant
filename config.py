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


# Initialize OpenAI client with DeepSeek settings
def get_openai_client():
    return OpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=LLM_MAX_RETRIES,
    )
