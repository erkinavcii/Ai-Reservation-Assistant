"""Loglara kişisel veri yazmamak için yardımcılar.

Oturum kimliği telefon numarası ya da kullanıcı adı olabilir; mesajlarda ad,
telefon ve sağlık bilgisi geçebilir. İkisi de varsayılan olarak loglanmaz.
"""
import hashlib
import logging
import os

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format=LOG_FORMAT)
    # httpx her isteğin tam adresini yazar; Telegram adresinde bot anahtarı bulunur.
    # Yeni openai sürümleri httpx yerine httpx2 kullanır.
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)


def message_content_enabled() -> bool:
    """Yalnızca yerel denemede açın; açıkken misafir mesajları loga yazılır."""
    return os.getenv("LOG_MESSAGE_CONTENT", "false").strip().lower() in ("1", "true", "yes")


def mask_id(session_id: str) -> str:
    """'wa:905551112233' -> 'wa:***2233'; telefon değilse kısa bir özet döner."""
    prefix, _, rest = str(session_id).rpartition(":")
    prefix = f"{prefix}:" if prefix else ""
    digits = "".join(ch for ch in rest if ch.isdigit())
    if len(digits) >= 8 and not any(ch.isalpha() for ch in rest):
        return f"{prefix}***{digits[-4:]}"
    return f"{prefix}#{hashlib.sha256(rest.encode()).hexdigest()[:8]}"
