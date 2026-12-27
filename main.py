import hmac
import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Literal, Optional

import uvicorn
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

# Proje ici moduller
from session_manager import create_session_manager
from agent import ReservationAgent
import availability_backend
import config
import notifier
import panel_sync
from log_utils import setup_logging
from colorama import Fore, Style, init

init(autoreset=True)
logger = logging.getLogger("reservation_api")


def require_api_key(x_api_key: Optional[str] = Header(default=None)):
    """Her istekte X-API-Key başlığını API_AUTH_TOKEN ile karşılaştırır.
    Anahtar tanımlı değilse sunucu, ALLOW_NO_AUTH açık olmadıkça istekleri reddeder."""
    if not config.API_AUTH_TOKEN:
        if config.ALLOW_NO_AUTH:
            return
        raise HTTPException(status_code=503, detail="Sunucuda API_AUTH_TOKEN tanımlı değil.")
    if not x_api_key or not hmac.compare_digest(x_api_key.encode(), config.API_AUTH_TOKEN.encode()):
        raise HTTPException(status_code=401, detail="Geçersiz veya eksik API anahtarı.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    availability_backend.warm_up()
    agent.panel = panel_sync.create_panel_sync(agent.store, agent.notifier)
    if agent.panel:
        agent.panel.start()
    yield
    if agent.panel:
        agent.panel.stop()


app = FastAPI(
    title="AI Reservation Assistant API",
    description="Web ve diğer kanallardan gelen misafir mesajlarını cevaplayan rezervasyon asistanı.",
    version="1.1.0",
    lifespan=lifespan,
)

# Global yoneticilerimiz
session_manager = create_session_manager()
agent = ReservationAgent()

# FastAPI Request/Response Modelleri
class WebhookRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=128)  # Telefon numarasi veya web tarayici session_id'si
    message: str = Field(..., min_length=1, max_length=4000)    # Kullanicinin attigi mesaj
    channel: str = Field("web", max_length=32)                  # whatsapp, sahibinden, web vb.

class WebhookResponse(BaseModel):
    session_id: str
    response: str                       # boşsa misafire bir şey göstermeyin (mesaj sınırı)
    extracted_state: Dict[str, Any]

# Oturumdaki iç kayıtlar (fiyat geçmişi, sayaçlar) dışarı verilmez.
PUBLIC_STATE_KEYS = ("start_date", "end_date", "guest_count", "language")

@app.get("/health")
def health():
    """Yük dengeleyici ve izleme için; kimlik doğrulama gerektirmez."""
    return {"status": "ok"}


@app.post("/chat", response_model=WebhookResponse, dependencies=[Depends(require_api_key)])
def chat_endpoint(request: WebhookRequest):
    """
    Web, WhatsApp veya Sahibinden gelen mesajlari karsilayacak ana endpoint.
    """
    try:
        session = session_manager.get_or_create_session(request.session_id)
        
        # Ajanin mesaji islemesi
        response_text = agent.process_message(session, request.message)
        
        return WebhookResponse(
            session_id=session.session_id,
            response=response_text,
            extracted_state={key: session.state.get(key) for key in PUBLIC_STATE_KEYS}
        )
    except Exception:
        # Ic hata ayrintisi istemciye donmez, sadece sunucu loguna yazilir
        logger.exception("chat endpoint hatasi")
        raise HTTPException(status_code=500, detail="Beklenmeyen bir hata olustu.")

@app.post("/session/clear", dependencies=[Depends(require_api_key)])
def clear_session(session_id: str = Body(..., embed=True, min_length=1, max_length=128),
                  delete_requests: bool = Body(False, embed=True)):
    """
    Konuşmayı siler. Misafir verilerinin silinmesini isterse delete_requests=true
    ile bu konuşmadan açılan talepler de silinir. panel_booking_ids, otel-projesi
    panelinde kalan kayıtlardır; onları yetkili panelden siler.
    """
    session = session_manager.get_or_create_session(session_id)
    with session.lock:
        session.clear()
    left_in_panel = agent.store.panel_ids(session_id) if delete_requests else []
    deleted = agent.store.delete_session_requests(session_id) if delete_requests else 0
    return {"status": "success", "deleted_requests": deleted, "panel_booking_ids": left_in_panel}


@app.get("/requests", dependencies=[Depends(require_api_key)])
def list_requests(status: Optional[Literal["new", "in_progress", "confirmed", "done"]] = None,
                  limit: int = Query(100, ge=1, le=500)) -> List[Dict[str, Any]]:
    """Yetkilinin ilgileneceği rezervasyon talepleri ve iletilen konular, yeniden eskiye."""
    return agent.store.list_requests(status, limit)


@app.post("/requests/{request_id}/status", dependencies=[Depends(require_api_key)])
def update_request(request_id: int, status: Literal["new", "in_progress", "confirmed", "done"] = Body(..., embed=True)):
    if not agent.store.set_status(request_id, status):
        raise HTTPException(status_code=404, detail="Talep bulunamadı.")
    return {"status": "success"}


@app.get("/stats", dependencies=[Depends(require_api_key)])
def stats(days: int = Query(30, ge=1, le=365)) -> Dict[str, Any]:
    """Yazan misafir, mesaj, talep ve token sayıları; onaylanan taleplerin toplam tutarı."""
    return agent.store.stats(days)


def startup_problems() -> List[str]:
    return (config.llm_problems() + availability_backend.config_problems()
            + panel_sync.config_problems() + notifier.config_problems())


def run_interactive_cli():
    """
    Gelistiricilerin sistemi terminal uzerinden kolayca test edebilmesi icin etkilesimli CLI.
    """
    print(f"\n{Fore.GREEN}=== AI REZERVASYON ASISTANI CLI TEST EKRANI ==={Style.RESET_ALL}")
    print(f"{Fore.YELLOW}Rezervasyon asistanini terminalden deneyebilirsiniz.{Style.RESET_ALL}")
    print("Oturumu sifirlamak icin: 'clear'")
    print("Cikmak icin: 'exit' yazin.\n")
    
    test_session_id = "test_user_whatsapp_01"
    session = session_manager.get_or_create_session(test_session_id)
    
    while True:
        try:
            user_input = input(f"{Fore.MAGENTA}Siz (WhatsApp/Web): {Style.RESET_ALL}")
            if not user_input.strip():
                continue
                
            if user_input.lower() == 'exit':
                print(f"{Fore.YELLOW}Cikis yapiliyor...{Style.RESET_ALL}")
                break
                
            if user_input.lower() == 'clear':
                session.clear()
                print(f"{Fore.GREEN}[SISTEM] Oturum hafizasi ve rezervasyon parametreleri sifirlandi!{Style.RESET_ALL}\n")
                continue
                
            # Asistanin cevabi
            response = agent.process_message(session, user_input)
            
            print(f"\n{Fore.CYAN}Asistan: {Style.RESET_ALL}{response}")
            
            known = {key: session.state.get(key) for key in PUBLIC_STATE_KEYS}
            print(f"{Fore.BLUE}Bilinenler: {known}{Style.RESET_ALL}\n")
            
        except KeyboardInterrupt:
            print("\nCikis yapiliyor...")
            break
        except Exception as e:
            print(f"{Fore.RED}Bir hata olustu: {e}{Style.RESET_ALL}\n")

if __name__ == "__main__":
    # Eger komut satirindan '--server' parametresi gelirse FastAPI server calissin
    if "--server" in sys.argv:
        setup_logging()
        if not config.API_AUTH_TOKEN and not config.ALLOW_NO_AUTH:
            print(f"{Fore.RED}API_AUTH_TOKEN tanimli degil. .env dosyasina ekleyin "
                  f"(yerel deneme icin ALLOW_NO_AUTH=true).{Style.RESET_ALL}")
            sys.exit(1)
        problems = startup_problems()
        if problems:
            for problem in problems:
                print(f"{Fore.RED}{problem}{Style.RESET_ALL}")
            sys.exit(1)
        port = int(os.getenv("PORT", 8000))
        host = os.getenv("HOST", "0.0.0.0")
        print(f"API Sunucusu baslatiliyor: http://{host}:{port}")
        uvicorn.run(app, host=host, port=port)
    else:
        # Varsayilan olarak kolay test icin CLI modu calisir
        run_interactive_cli()
