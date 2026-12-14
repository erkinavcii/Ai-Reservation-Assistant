"""Docker HEALTHCHECK: API ya da WhatsApp modu hangi portta çalışıyorsa /health'e bakar."""
import os
import sys
import urllib.request

ports = []
for name in ("PORT", "WHATSAPP_PORT"):
    value = os.environ.get(name)
    if value and value not in ports:
        ports.append(value)

for port in ports or ["8000"]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=4) as response:
            if response.status == 200:
                sys.exit(0)
    except OSError:
        continue
sys.exit(1)
