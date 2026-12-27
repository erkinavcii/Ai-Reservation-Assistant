import os

# Testler gerçek konuşma veritabanına yazmasın.
os.environ.setdefault("SESSION_STORE", "memory")
# Geliştiricinin .env dosyası testleri etkilemesin.
os.environ["AVAILABILITY_BACKEND"] = "mock"
os.environ["OWNER_NOTIFY"] = "log"
os.environ["PROPERTY_PROFILE_PATH"] = "tesis/property.example.json"
os.environ.setdefault("LLM_API_KEY", "test")
