# 🤖 Yapay Zeka Rezervasyon Asistanı (DeepSeek Agent)

Bu proje; WhatsApp, Web Chat veya sahibinden.com gibi kanallardan gelen rezervasyon taleplerini doğal dilde karşılayan, eksik parametreleri (Giriş Tarihi, Çıkış Tarihi, Kişi Sayısı) tamamlatıp ardından backend API'niz (`check_reservation_status`) ile konuşan bir **Yapay Zeka Rezervasyon Asistanı (Agent)** projesidir.

LLM motoru olarak **DeepSeek** veya **Groq** (OpenAI uyumlu API formatında) kullanılabilir; `.env` içindeki `LLM_PROVIDER` ile seçilir. Müsaitlik ve fiyatlar `data/` klasöründeki CSV dosyalarından okunur. Bilgisayarın mikrofonu ve hoparlörüyle telefon görüşmesini simüle eden **sesli test modu** vardır.

---

## 🛠️ Mimari ve Nasıl Çalışır?

Asistan, deterministik kurallar ile LLM'in esnekliğini birleştiren bir yapıya sahiptir:

1. **Eksik Parametre Kontrolü (Slot Filling):** Sistem promptunda belirlenen katı kurallarla, asistan `giriş tarihi`, `çıkış tarihi` ve `kişi sayısı` parametrelerinin tamamına sahip olmadan API çağrısı (Tool Call) yapmaz. Eksik parametreleri kullanıcıdan doğal dille ister.
2. **Doğal Dil Tarih Çözümleme:** Kullanıcının "haftaya cuma", "Ağustos ortası", "15-20 Ağustos" gibi ifadelerini, asistan sistem saatini (`Bugünün Tarihi`) baz alarak `YYYY-MM-DD` biçimine çevirir.
3. **Müsaitlik & Alternatif Yönetimi (Tool Calling):** Tüm parametreler toplandığında asistan `check_reservation_status` aracını tetikler:
   * **Müsaitse:** Toplam fiyatı ve para birimini alıp kullanıcıya sunar, rezervasyon isteyip istemediğini sorar.
   * **Doluysa:** Backend'den dönen alternatif tarih ve fiyatları analiz edip müşteriye alternatifli teklifler sunar.
4. **Talep Kaydı:** Müşteri bir tarihi kabul ederse asistan ad soyad ve telefonu alıp `save_booking_request` aracıyla `data/talepler.csv` dosyasına yazar. Bu kesin rezervasyon değildir; tesis sahibi arayıp kapora ile onaylar.
5. **Hafıza ve Oturum Yönetimi (Session Memory):** WhatsApp veya Sahibinden gibi kanallar durumsuz (stateless) olduğundan, her bir kullanıcı (örneğin telefon numarası) için `ChatSession` nesnesi oluşturulup konuşma geçmişi hafızada tutulur.

---

## 📂 Proje Yapısı

* `requirements.txt` / `requirements-voice.txt`: Temel kütüphaneler / sesli mod için ek kütüphaneler.
* `.env`: API anahtarları, LLM seçimi ve tesis kuralları (örnek: `.env.example`).
* `config.py`: API bağlantısı ve yapılandırma yönetimi.
* `csv_backend.py`: CSV'den müsaitlik, fiyat ve alternatif tarih hesaplama; talep kaydı.
* `data/musaitlik.csv`, `data/rezervasyonlar.csv`: Tesisin kiraya açık dönemleri ve alınmış rezervasyonlar.
* `session_manager.py`: Telefon numarası / Session ID bazlı konuşma geçmişi ve durum (state) yöneticisi.
* `agent.py`: LLM arayüzü, sistem promptları (yazılı ve sesli kanal kuralları) ve Tool Calling mekanizması.
* `voice_io.py`: Sesli mod için mikrofon (Groq Whisper) ve hoparlör (Edge-TTS) katmanı.
* `main.py`: Yazılı CLI, sesli CLI (`--voice`) ve FastAPI Webhook sunucusu (`--server`).
* `tests/`: CSV müsaitlik motorunun birim testleri (`python -m unittest discover tests`).

---

## 📅 Müsaitlik Verisi (CSV)

Dosyalar Excel ile düzenlenebilir ve her sorguda yeniden okunur. Tüm aralıklarda **giriş günü dahil, çıkış günü hariçtir**: `2026-09-18 → 2026-09-25` 7 gecedir ve 25'inde yeni misafir giriş yapabilir.

**`data/musaitlik.csv`** — Tesisin kiraya açık olduğu dönemler. Burada olmayan tarihler "kapalı" sayılır.
```csv
baslangic,bitis,gecelik_fiyat,aciklama
2027-07-01,2027-09-01,9500,Yüksek sezon
```

**`data/rezervasyonlar.csv`** — Dolu tarihler. `durum` sütunu `iptal` olan satırlar yok sayılır.
```csv
giris,cikis,misafir,kisi_sayisi,durum
2027-07-10,2027-07-17,Ayşe K.,4,onaylandi
```

Toplam fiyat = gece gece dönem fiyatlarının toplamı + `CLEANING_FEE`. Talep edilen tarihler doluysa asistana şunlar sunulur: aynı süre için en yakın daha erken tarih (en fazla `ALTERNATIVE_SEARCH_DAYS` gün geriye), en yakın daha geç tarih ve istenen aralığın içindeki en uzun boş dönem.

> ⚠️ Depo herkese açıktır. Gerçek misafir adlarını içeren `rezervasyonlar.csv` dosyasını commit etmeyin; `data/talepler.csv` zaten `.gitignore` içindedir.

---

## 🚀 Başlangıç

### 1. Kurulum ve Bağımlılıklar
İlk olarak terminalde gerekli paketleri yükleyin (sesli mod gerekmiyorsa `requirements.txt` yeterli):
```bash
pip install -r requirements-voice.txt
```

### 2. Yapılandırma (`.env`)
`.env.example` dosyasını `.env` olarak kopyalayıp LLM sağlayıcısını ve anahtarını tanımlayın:
```env
LLM_PROVIDER=groq
GROQ_API_KEY=gsk_...
```
DeepSeek kullanmak için `LLM_PROVIDER=deepseek` ve `DEEPSEEK_API_KEY` girin. Sesli mod, konuşma tanıma için her durumda `GROQ_API_KEY` ister.

### 3. Etkileşimli CLI ile Test Etme (Hızlı Başlangıç)
FastAPI sunucusunu başlatmadan önce asistanın eksik parametreleri nasıl kovaladığını terminal üzerinden canlı olarak test edebilirsiniz:
```bash
python main.py
```
*Bu modda asistanla doğrudan WhatsApp'taymış gibi yazışabilirsiniz. Oturumu sıfırlamak için `clear`, çıkmak için `exit` yazmanız yeterlidir.*

### 4. Sesli Test Modu
Telefon görüşmesini bilgisayarın mikrofonu ve hoparlörüyle simüle eder:
```bash
python main.py --voice
```
Konuşmak için **Enter**'a basın, bitirince tekrar **Enter**'a basın; isterseniz cevabı yazabilirsiniz. Konuşma tanıma Groq Whisper, ses sentezi Microsoft Edge-TTS (`tr-TR-EmelNeural`) ile yapılır. Sesli kanalda asistan emoji ve madde işareti kullanmaz, en fazla 2 alternatif söyler ve tarihleri "18 Eylül" gibi okur. Varsayılan dışında bir mikrofon için `.env` içine `AUDIO_INPUT_DEVICE=<id>` yazın.

### 5. API Sunucusu (FastAPI Webhook) Olarak Çalıştırma
Üretim ortamında veya test webhook entegrasyonlarında API'yi sunucu modunda ayağa kaldırmak için:
```bash
python main.py --server
```
Varsayılan olarak sunucu `http://127.0.0.1:8000` adresinde başlayacaktır. API dökümantasyonunuza `http://127.0.0.1:8000/docs` adresinden erişebilirsiniz.

---

## 🛜 Webhook API Kullanım Örneği

Asistanınızı WhatsApp (örn. Twilio Webhook veya Meta Cloud) ya da web sitenizin chat balonuna bağlamak için `/chat` endpoint'ine POST isteği atmanız yeterlidir:

**İstek (POST `/chat`):**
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
4. CSV backend bu tarih aralığı dolu olduğu için alternatif tarihleri döner.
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
