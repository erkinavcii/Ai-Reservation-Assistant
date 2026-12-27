# Rezervasyon asistanı: /chat API'si (varsayılan) veya WhatsApp modu.
#   docker build -t rezervasyon-asistani .
#   docker run --env-file .env -p 8000:8000 -v asistan-data:/app/data rezervasyon-asistani
#   WhatsApp modu: ... rezervasyon-asistani python whatsapp_app.py
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    SESSION_DB_PATH=/app/data/sessions.db \
    OPS_DB_PATH=/app/data/ops.db

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Root olmayan kullanıcı; konuşma veritabanı /app/data volume'ünde durur.
RUN useradd --create-home --uid 10001 app && mkdir -p /app/data && chown app:app /app/data
COPY --chown=app:app *.py ./
COPY --chown=app:app tesis/property.example.json ./tesis/
USER app

VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "healthcheck.py"]

CMD ["python", "main.py", "--server"]
