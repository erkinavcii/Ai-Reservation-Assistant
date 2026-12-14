# 🤖 Yapay Zeka Rezervasyon Asistanı (DeepSeek Agent)

Bu proje; WhatsApp, Web Chat veya sahibinden.com gibi kanallardan gelen rezervasyon taleplerini doğal dilde karşılayan, eksik parametreleri (Giriş Tarihi, Çıkış Tarihi, Kişi Sayısı) tamamlatıp ardından backend API'niz (`check_reservation_status`) ile konuşan bir **Yapay Zeka Rezervasyon Asistanı (Agent)** projesidir.

Projede LLM motoru olarak **DeepSeek-V4-Flash / DeepSeek-V4-Pro** modelleri (OpenAI uyumlu API formatında) kullanılmıştır.

---

## 🛠️ Mimari ve Nasıl Çalışır?

Asistan, deterministik kurallar ile LLM'in esnekliğini birleştiren bir yapıya sahiptir:

1. **Eksik Parametre Kontrolü (Slot Filling):** Sistem promptunda belirlenen katı kurallarla, asistan `giriş tarihi`, `çıkış tarihi` ve `kişi sayısı` parametrelerinin tamamına sahip olmadan API çağrısı (Tool Call) yapmaz. Eksik parametreleri kullanıcıdan doğal dille ister.
2. **Doğal Dil Tarih Çözümleme:** Kullanıcının "haftaya cuma", "Ağustos ortası", "15-20 Ağustos" gibi ifadelerini, asistan sistem saatini (`Bugünün Tarihi`) baz alarak `YYYY-MM-DD` biçimine çevirir.
3. **Müsaitlik & Alternatif Yönetimi (Tool Calling):** Tüm parametreler toplandığında asistan `check_reservation_status` aracını tetikler:
   * **Müsaitse:** Toplam fiyatı ve para birimini alıp kullanıcıya sunar, rezervasyon isteyip istemediğini sorar.
   * **Doluysa:** Backend'den dönen alternatif tarih ve fiyatları analiz edip müşteriye alternatifli teklifler sunar.
4. **Hafıza ve Oturum Yönetimi (Session Memory):** WhatsApp veya Sahibinden gibi kanallar durumsuz (stateless) olduğundan, her bir kullanıcı (örneğin telefon numarası) için `ChatSession` nesnesi oluşturulup konuşma geçmişi hafızada tutulur.

---

## 📂 Proje Yapısı

* [requirements.txt](file:///c:/Users/Administrator/Desktop/Projelerim/AI-reservation-assistant/requirements.txt): Gerekli kütüphaneler.
* [.env](file:///c:/Users/Administrator/Desktop/Projelerim/AI-reservation-assistant/.env): DeepSeek API Key ve yapılandırma bilgileri.
* [config.py](file:///c:/Users/Administrator/Desktop/Projelerim/AI-reservation-assistant/config.py): API bağlantısı ve yapılandırma yönetimi.
* `mock_backend.py`: Deneme için simüle edilmiş doluluk ve fiyat.
* `otel_backend.py`: otel-projesi'nin gerçek takvimini okuyan istemci.
* `availability_backend.py`: `AVAILABILITY_BACKEND` ayarına göre kaynağı seçer.
* `availability_rules.py`: Ortak tarih doğrulaması ve alternatif tarih arama.
* [session_manager.py](file:///c:/Users/Administrator/Desktop/Projelerim/AI-reservation-assistant/session_manager.py): Telefon numarası / Session ID bazlı konuşma geçmişi ve durum (state) yöneticisi.
* [agent.py](file:///c:/Users/Administrator/Desktop/Projelerim/AI-reservation-assistant/agent.py): DeepSeek arayüzü, sistem promptları ve Tool Calling mekanizması.
* [main.py](file:///c:/Users/Administrator/Desktop/Projelerim/AI-reservation-assistant/main.py): Test için etkileşimli CLI arayüzü ve API entegrasyonları için FastAPI Webhook sunucusu.

---

## 🚀 Başlangıç

### 1. Kurulum ve Bağımlılıklar
İlk olarak terminalde gerekli paketleri yükleyin:
```bash
pip install -r requirements.txt
```

### 2. Yapılandırma (`.env`)
`.env.example` dosyasını `.env` olarak kopyalayıp **DeepSeek API Key** ve **API erişim anahtarını** tanımlayın:
```env
DEEPSEEK_API_KEY=your_real_deepseek_api_key
# Zorunlu: istemciler bunu X-API-Key başlığında gönderir
API_AUTH_TOKEN=uzun-rastgele-bir-deger
```
Anahtar üretmek için: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
`API_AUTH_TOKEN` tanımlı değilse sunucu açılmaz (yalnızca yerel deneme için `ALLOW_NO_AUTH=true`).
Saat dilimi `TIMEZONE` (varsayılan `Europe/Istanbul`), LLM zaman aşımı `LLM_TIMEOUT_SECONDS` (varsayılan 30) ile ayarlanır.

#### Gerçek takvim: otel-projesi

Varsayılan kaynak deneme verisidir (`AVAILABILITY_BACKEND=mock`). Villanın sitedeki gerçek takvimini ve fiyatlarını kullanmak için:

```env
AVAILABILITY_BACKEND=otel
OTEL_API_BASE_URL=https://otel-projesi-backend-adresi   # sonunda /api yok
OTEL_PROPERTY_SLUG=villanin-slugi                       # /api/properties/<slug>/
```

Asistan `GET /api/properties/<slug>/` (kapasite, en az gece) ve `GET /api/properties/<slug>/availability/` (365 günlük doluluk ve gecelik fiyat) uçlarını okur, 60 saniye önbellekte tutar. Toplam fiyat sitenin gecelik fiyatlarının toplamıdır; alternatif tarihler aynı gece sayısında, istenen tarihe en yakın boş aralıklardan seçilir. Takvim yalnızca onaylı rezervasyonları ve panelden kapatılan günleri dolu gösterir, bu yüzden kesin onayı tesis yetkilisi verir. Ayar eksikse `--server` başlamaz.

### 3. Etkileşimli CLI ile Test Etme (Hızlı Başlangıç)
FastAPI sunucusunu başlatmadan önce asistanın eksik parametreleri nasıl kovaladığını terminal üzerinden canlı olarak test edebilirsiniz:
```bash
python main.py
```
*Bu modda asistanla doğrudan WhatsApp'taymış gibi yazışabilirsiniz. Oturumu sıfırlamak için `clear`, çıkmak için `exit` yazmanız yeterlidir.*

### 4. API Sunucusu (FastAPI Webhook) Olarak Çalıştırma
Üretim ortamında veya test webhook entegrasyonlarında API'yi sunucu modunda ayağa kaldırmak için:
```bash
python main.py --server
```
Varsayılan olarak sunucu `http://127.0.0.1:8000` adresinde başlayacaktır. API dökümantasyonunuza `http://127.0.0.1:8000/docs` adresinden erişebilirsiniz.
Sağlık kontrolü için `GET /health` anahtar istemez.

#### Konuşma hafızası

Konuşmalar ve çıkarılan rezervasyon bilgileri varsayılan olarak `data/sessions.db` (SQLite) dosyasına yazılır; sunucu yeniden başlasa da misafir kaldığı yerden devam eder. `SESSION_RETENTION_DAYS` (varsayılan 30) gündür hareketsiz konuşmalar kişisel veri gereğinden uzun tutulmasın diye silinir. Dosya kişisel veri içerir, repoya eklenmez (`.gitignore`) ve yedeklenirken buna göre korunmalıdır. Kilitler süreç içi olduğu için sunucuyu tek worker ile çalıştırın. Eski davranış için `SESSION_STORE=memory`.

### WhatsApp modu (isteğe bağlı)

Mevcut `/chat` API'si ve CLI olduğu gibi kalır; WhatsApp ayrı bir giriş noktasıyla çalışır:

```bash
python whatsapp_app.py     # .env içinde WHATSAPP_ENABLED=true olmalı
```

Meta (WhatsApp Cloud API) panelinde webhook adresi `https://<sunucu>/whatsapp/webhook`, doğrulama metni `WHATSAPP_VERIFY_TOKEN` olur ve `messages` alanına abone olunur.

* Her POST, `X-Hub-Signature-256` imzası `WHATSAPP_APP_SECRET` ile doğrulanmadan işlenmez.
* Meta aynı mesajı tekrar gönderirse bir kez cevaplanır; okundu/iletildi bildirimleri atlanır.
* Her numaranın kendi oturumu vardır (`wa:<numara>`); loglarda numaraların yalnızca son 4 hanesi görünür.
* Yazı dışındaki mesajlara (ses, fotoğraf) kibar bir "yalnızca yazılı mesaj" cevabı gider.
* Deneme için `WHATSAPP_ALLOWED_NUMBERS` ile yalnızca kendi numaranıza, `WHATSAPP_DRY_RUN=true` ile hiç kimseye cevap gönderilmeden çalıştırabilirsiniz.

### Docker ile çalıştırma

```bash
cp .env.example .env               # değerleri doldurun (API_AUTH_TOKEN zorunlu)
docker compose up -d --build       # /chat API'si, port 8000
docker compose --profile whatsapp up -d --build   # + WhatsApp modu, port 8001
```

Konuşma veritabanı `asistan-data` isimli volume'de durur; konteyner yeniden başlasa veya güncellense de silinmez. API ve WhatsApp modu ayrı veritabanı dosyası kullanır. İmaj root olmayan kullanıcıyla çalışır ve `/health` üzerinden sağlık kontrolü yapar.

### 5. Testler
```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m unittest discover -s tests -t .
```
Testler gerçek DeepSeek API'sine gitmez; sahte bir istemci kullanır.
GitHub Actions her push'ta testleri Python 3.11, 3.12 ve 3.13 ile çalıştırır, ardından Docker imajını kurup `/health` kontrolü yapar.

---

## 🛜 Webhook API Kullanım Örneği

Asistanınızı WhatsApp (örn. Twilio Webhook veya Meta Cloud) ya da web sitenizin chat balonuna bağlamak için `/chat` endpoint'ine `X-API-Key` başlığıyla POST isteği atmanız yeterlidir:

**İstek (POST `/chat`, başlık `X-API-Key: <API_AUTH_TOKEN>`):**
```json
{
  "session_id": "+905551234567",
  "message": "Ağustos'un ilk haftası 4 kişi gelmek istiyoruz, yeriniz var mı?",
  "channel": "whatsapp"
}
```

**Modelin API'yi Tetikleme ve Yanıt Süreci (Arka Planda):**
1. Ajan bugün tarihine bakar, "Ağustos ilk haftası" -> `2026-08-01` - `2026-08-07` aralığını tespit eder.
2. Misafir sayısı `4` belirlenmiştir.
3. 3 zorunlu parametre de tam olduğu için `check_reservation_status` aracını tetikler.
4. Mock backend bu tarih aralığı dolu olduğu için alternatif tarihleri döner.
5. Ajan alternatifleri analiz edip kullanıcıya şu şekilde doğal dilde cevap döner:

**Yanıt:**
```json
{
  "session_id": "+905551234567",
  "response": "Merhaba! 🌸 İstediğiniz 1 - 7 Ağustos tarihleri arasında tesisimiz maalesef doludur. Ancak sizleri ağırlamayı çok isteriz! 😊 Aynı süre için şu alternatif tarihlerimiz uygundur:\n\n📅 **15 - 22 Ağustos** (Fiyat: 20.000 TL)\n📅 **25 Temmuz - 1 Ağustos** (Fiyat: 19.000 TL)\n\nBu alternatif tarihlerden biri sizin için uygun olur mu? Hangi aralığı tercih edersiniz? 🏡✨",
  "extracted_state": {
    "start_date": "2026-08-01",
    "end_date": "2026-08-07",
    "guest_count": 4
  }
}
```
