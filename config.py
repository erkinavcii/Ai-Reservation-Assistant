import os
from dotenv import load_dotenv
from openai import OpenAI

# Load environment variables
load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# LLM saglayicisi: "deepseek" veya "groq" (ikisi de OpenAI uyumlu API)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "deepseek").lower()

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "sk-placeholder-replace-with-your-key")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# Groq: LLM_PROVIDER=groq ise sohbet icin, sesli modda her durumda Whisper (STT) icin kullanilir
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")

if LLM_PROVIDER == "groq":
    LLM_API_KEY, LLM_BASE_URL, LLM_MODEL = GROQ_API_KEY, GROQ_BASE_URL, GROQ_MODEL
else:
    LLM_API_KEY, LLM_BASE_URL, LLM_MODEL = DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, DEEPSEEK_MODEL

# Musaitlik verisi (bkz. csv_backend.py)
AVAILABILITY_CSV = os.getenv("AVAILABILITY_CSV", os.path.join(BASE_DIR, "data", "musaitlik.csv"))
BOOKINGS_CSV = os.getenv("BOOKINGS_CSV", os.path.join(BASE_DIR, "data", "rezervasyonlar.csv"))
REQUESTS_CSV = os.getenv("REQUESTS_CSV", os.path.join(BASE_DIR, "data", "talepler.csv"))  # Kisisel veri icerir, git'e eklenmez

# Tesis kurallari
MAX_GUESTS = int(os.getenv("MAX_GUESTS", 6))
MIN_NIGHTS = int(os.getenv("MIN_NIGHTS", 2))
CLEANING_FEE = int(os.getenv("CLEANING_FEE", 2000))
CURRENCY = os.getenv("CURRENCY", "TRY")
ALTERNATIVE_SEARCH_DAYS = int(os.getenv("ALTERNATIVE_SEARCH_DAYS", 30))  # Daha erken alternatif icin geriye bakilacak gun

# Sesli test modu
TTS_VOICE = os.getenv("TTS_VOICE", "tr-TR-EmelNeural")  # Erkek ses: tr-TR-AhmetNeural
AUDIO_INPUT_DEVICE = int(os.getenv("AUDIO_INPUT_DEVICE")) if os.getenv("AUDIO_INPUT_DEVICE") else None

# Initialize OpenAI client with the selected provider settings
def get_openai_client():
    return OpenAI(
        api_key=LLM_API_KEY,
        base_url=LLM_BASE_URL
    )
