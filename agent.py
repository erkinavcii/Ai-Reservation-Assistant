import json
from datetime import datetime
from typing import Dict, Any, List, Optional
import config
from config import get_openai_client, LLM_MODEL
from session_manager import ChatSession
import csv_backend
from colorama import Fore, Style, init

# Initialize colorama for beautiful CLI logging
init(autoreset=True)

# Definition of the check_reservation_status tool
RESERVATION_TOOL = {
    "type": "function",
    "function": {
        "name": "check_reservation_status",
        "description": (
            "Belirtilen tarihler ve kisi sayisi icin tesisin musaitlik durumunu ve fiyatini kontrol eder. "
            "Giris tarihi, cikis tarihi ve misafir sayisi parametrelerinin TAMAMI saglanmadan bu tool cagrilmamalidir. "
            "Eksik parametre varsa, tool cagirmak yerine kullaniciya eksik parametreleri sorun."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "start_date": {
                    "type": "string",
                    "description": "Giris tarihi (Format: YYYY-MM-DD)"
                },
                "end_date": {
                    "type": "string",
                    "description": "Cikis tarihi (Format: YYYY-MM-DD)"
                },
                "guest_count": {
                    "type": "integer",
                    "description": "Toplam misafir sayisi"
                }
            },
            "required": ["start_date", "end_date", "guest_count"]
        }
    }
}

BOOKING_REQUEST_TOOL = {
    "type": "function",
    "function": {
        "name": "save_booking_request",
        "description": (
            "Musteri musait bir tarihi kabul ettiginde talebi tesis sahibinin onayina kaydeder. Kesin rezervasyon DEGILDIR. "
            "Ad soyad ve telefon numarasi musteriden alinmadan bu tool cagrilmamalidir."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "start_date": {"type": "string", "description": "Giris tarihi (Format: YYYY-MM-DD)"},
                "end_date": {"type": "string", "description": "Cikis tarihi (Format: YYYY-MM-DD)"},
                "guest_count": {"type": "integer", "description": "Toplam misafir sayisi"},
                "name": {"type": "string", "description": "Musterinin adi soyadi"},
                "phone": {"type": "string", "description": "Musterinin telefon numarasi"}
            },
            "required": ["start_date", "end_date", "guest_count", "name", "phone"]
        }
    }
}

TEXT_STYLE_RULE = "6. Mesajların WhatsApp veya Sahibinden formatına uygun olarak kısa, net ve emojilerle zenginleştirilmiş olsun. Çok uzun paragraflar yazma."

VOICE_STYLE_RULE = """6. BU BİR SESLİ GÖRÜŞMEDİR. Yanıtların yüksek sesle okunacak:
   - Emoji, madde işareti, kalın yazı, başlık veya link KULLANMA. Düz konuşma cümleleri kur.
   - En fazla 2-3 kısa cümle söyle, sonra müşterinin cevabını bekle.
   - Tarihleri "18 Eylül" gibi, fiyatları "26 bin lira" gibi söyle. "2026-09-18" veya "TRY" deme.
   - Birden fazla alternatif varsa en uygun 2 tanesini söyle, diğerlerini sorulursa anlat.
   - Görüşmenin başında kendini yapay zeka rezervasyon asistanı olarak tanıt."""


def get_system_prompt(channel: str = "web") -> str:
    """Dinamik olarak bugunun tarihini iceren sistem promptunu uretir."""
    today = datetime.now().strftime("%Y-%m-%d")
    style_rule = VOICE_STYLE_RULE if channel == "voice" else TEXT_STYLE_RULE
    return f"""Sen, Villa Natura Turizm Tesisimiz için çalışan profesyonel, cana yakın ve kibar bir Yapay Zeka Rezervasyon Asistanısın (Agent).
Görevin, müşterilerin rezervasyon taleplerini toplamak, müsaitlik kontrolü yapmak ve onları rezervasyona yönlendirmektir.

Bugünün Tarihi: {today} (Tarih hesaplamalarını bu güne göre yapmalısın. Örneğin 'haftaya cuma' denirse bugünden itibaren hesapla).

KURALLAR:
1. Müsaitlik kontrolü yapabilmek için şu 3 parametrenin TAMAMI zorunludur:
   - Giriş Tarihi (start_date) - YYYY-MM-DD formatında olmalı.
   - Çıkış Tarihi (end_date) - YYYY-MM-DD formatında olmalı.
   - Kişi Sayısı (guest_count) - Integer olmalı.
2. EĞER BU 3 BİLGİDEN BİRİ BİLE EKSİKSE, 'check_reservation_status' ARACINI KESİNLİKLE ÇAĞIRMA. Eksik olan parametreyi/parametreleri kullanıcıdan kibarca iste.
   Örnek: Kullanıcı "15-20 Ağustos müsait mi?" yazdıysa, misafir sayısını öğrenmeden aracı çağırma. Önce misafir sayısını sor.
   Örnek: Kullanıcı "4 kişi geleceğiz" yazdıysa, tarih aralığını öğrenmeden aracı çağırma. Net tarih aralığını sor.
3. Kullanıcı "Temmuz ayı", "bayram dönemi", "eylülün ilk haftası" gibi genel veya doğal dilde tarihler belirtirse, o tarihlerin hangi günlere denk geldiğini bugünün tarihini ({today}) baz alarak hesapla ve kullanıcıya "x-y tarihleri arası mı?" diye teyit et veya net tarih iste.
4. Tesis doluysa (is_available = False dönerse), sana API'dan gelen alternatif tarihleri ve fiyatları doğal ve ikna edici bir dille müşteriye sun. Alternatifleri teklif et.
   API'dan "error" dönerse, hatayı müşteriye anlaşılır şekilde açıkla (örneğin geçmiş tarih) ve doğru bilgiyi iste. Fiyat veya müsaitlik UYDURMA; sadece API'dan gelen bilgiyi kullan.
   Rezervasyonu SEN KESİNLEŞTİREMEZSİN, "onaylandı" deme. Müşteri müsait bir tarihi kabul ederse adını soyadını ve telefon numarasını al,
   'save_booking_request' aracıyla talebi kaydet. Araç "saved": true dönerse tesis sahibinin kısa süre içinde arayıp kapora ve kesin onay
   bilgisini ileteceğini söyle. Araç hata dönerse bilgileri kaydedemediğini dürüstçe söyle.
5. Kullanıcı rezervasyon dışı sorular sorarsa, şu genel tesis bilgilerini kullanarak cevap ver:
   - Kapasite: En fazla {config.MAX_GUESTS} misafir. Minimum konaklama {config.MIN_NIGHTS} gece.
   - Fiyatlara {config.CLEANING_FEE} TL temizlik ücreti dahildir.
   - Evcil hayvan: Kabul ediliyor (Ekstra 1.500 TL temizlik ücreti vardır).
   - Havuz: Tam korunaklıdır, dışarıdan görünmez (Muhafazakar ailelere uygundur).
   - Denize uzaklık: 800 metre (Yürüme mesafesinde).
   - Kahvaltı: Dahil değildir, ancak villada tam donanımlı mutfak mevcuttur.
{style_rule}
"""

class ReservationAgent:
    def __init__(self):
        self.client = get_openai_client()

    def ensure_system_prompt(self, session: ChatSession):
        """Sistem promptunu (guncel tarih ve kanal kurallariyla) mesaj gecmisinin basina yazar."""
        system_message = {"role": "system", "content": get_system_prompt(session.channel)}
        if session.messages and session.messages[0].get("role") == "system":
            session.messages[0] = system_message
        else:
            session.messages.insert(0, system_message)

    def process_message(self, session: ChatSession, user_message: str) -> str:
        """Kullanici mesajini isler ve LLM'i kullanarak cevap doner."""
        print(f"\n[AGENT LOG] Session ID: {Fore.CYAN}{session.session_id}{Style.RESET_ALL} | Girdi: {Fore.YELLOW}'{user_message}'{Style.RESET_ALL}")

        self.ensure_system_prompt(session)

        # Kullanicinin yeni mesajini gecmise ekle
        session.add_message("user", user_message)

        return self._call_llm_with_tools(session)

    def _call_llm_with_tools(self, session: ChatSession, depth: int = 0) -> str:
        # Sonsuz dongu korumasi (en fazla 3 ardisik tool cagrisina izin verelim)
        if depth > 3:
            print(f"{Fore.RED}[AGENT ERROR] Maksimum tool cagrisi derinligine ulasildi.{Style.RESET_ALL}")
            return "Rezervasyon sistemimizde gecici bir aksaklik yasaniyor. Lutfen biraz sonra tekrar deneyin."

        try:
            print(f"[AGENT LOG] {config.LLM_PROVIDER} modeline istek atiliyor ({LLM_MODEL})...")
            response = self.client.chat.completions.create(
                model=LLM_MODEL,
                messages=session.messages,
                tools=[RESERVATION_TOOL, BOOKING_REQUEST_TOOL],
                tool_choice="auto",
                temperature=0.3  # Rezervasyon kararlarinda daha tutarli olması icin dusuk sicaklik
            )
        except Exception as e:
            print(f"{Fore.RED}[AGENT ERROR] LLM API hatasi: {e}{Style.RESET_ALL}")
            # API Key hatasi uyarisi
            if "sk-placeholder" in str(e) or "api_key" in str(e).lower() or "401" in str(e):
                return f"⚠️ Hata: Lütfen geçerli bir {config.LLM_PROVIDER} API anahtarı girin. Proje dizinindeki `.env` dosyasını düzenleyebilirsiniz."
            return "Sistemimizde su anda bir baglanti sorunu var, size birazdan yardimci olacagim."

        response_message = response.choices[0].message
        tool_calls = response_message.tool_calls

        # Eger model bir tool cagirmak istedi ise
        if tool_calls:
            # Modelin tool cagrisini duz sozluk olarak gecmise ekleyelim (saglayiciya ozel ek alanlar gonderilmesin)
            session.messages.append({
                "role": "assistant",
                "content": response_message.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in tool_calls
                ]
            })

            for tool_call in tool_calls:
                function_name = tool_call.function.name
                function_args = json.loads(tool_call.function.arguments)

                print(f"[AGENT LOG] Model Tool Tetikledi: {Fore.GREEN}{function_name}{Style.RESET_ALL} ile argümanlar: {Fore.GREEN}{function_args}{Style.RESET_ALL}")

                if function_name == "check_reservation_status":
                    # Parametreleri guvenli sekilde alalim
                    start_date = function_args.get("start_date")
                    end_date = function_args.get("end_date")
                    guest_count = function_args.get("guest_count")

                    # Session state guncelle
                    session.state["start_date"] = start_date
                    session.state["end_date"] = end_date
                    session.state["guest_count"] = guest_count

                    try:
                        guest_count = int(guest_count)
                    except (TypeError, ValueError):
                        guest_count = 0

                    # CSV musaitlik verisini sorgula
                    api_result = csv_backend.check_reservation_status(
                        start_date=start_date,
                        end_date=end_date,
                        guest_count=guest_count
                    )
                elif function_name == "save_booking_request":
                    try:
                        guest_count = int(function_args.get("guest_count"))
                    except (TypeError, ValueError):
                        guest_count = 0

                    api_result = csv_backend.save_booking_request(
                        start_date=function_args.get("start_date"),
                        end_date=function_args.get("end_date"),
                        guest_count=guest_count,
                        name=function_args.get("name", ""),
                        phone=function_args.get("phone", ""),
                        channel=session.channel,
                        session_id=session.session_id
                    )
                else:
                    api_result = {"error": f"Bilinmeyen arac: {function_name}"}

                print(f"[AGENT LOG] API Yaniti: {Fore.BLUE}{api_result}{Style.RESET_ALL}")

                # Tool sonucunu mesaj gecmisine ekle
                session.messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "name": function_name,
                    "content": json.dumps(api_result, ensure_ascii=False)
                })

            # Guncellenmis gecmis ile modeli tekrar cagir (Recursive)
            return self._call_llm_with_tools(session, depth + 1)

        # Tool cagrisi yoksa, bu final yanittir
        assistant_reply = response_message.content
        if assistant_reply:
            session.add_message("assistant", assistant_reply)
            return assistant_reply

        return "Size nasil yardimci olabilirim?"
