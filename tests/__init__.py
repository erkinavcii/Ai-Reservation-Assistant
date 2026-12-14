import os

# Testler gerçek konuşma veritabanına yazmasın.
os.environ.setdefault("SESSION_STORE", "memory")
