import os
from dotenv import load_dotenv
from openai import OpenAI

# Load environment variables
load_dotenv()

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "sk-placeholder-replace-with-your-key")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# API erişim anahtarı. /chat ve /session/clear bu anahtar olmadan çalışmaz.
API_AUTH_TOKEN = os.getenv("API_AUTH_TOKEN", "")
# Yalnızca yerel geliştirme için: anahtarsız çalışmaya izin verir.
ALLOW_NO_AUTH = os.getenv("ALLOW_NO_AUTH", "false").lower() in ("1", "true", "yes")


# Initialize OpenAI client with DeepSeek settings
def get_openai_client():
    return OpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL
    )
