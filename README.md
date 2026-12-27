# Yapay Zekâ Rezervasyon Asistanı

Tek villalı veya küçük tesisler için WhatsApp ve web sitesi üzerinden gelen misafir mesajlarını cevaplayan asistan. Tarihleri ve kişi sayısını öğrenir, takvimi kontrol eder, fiyatı takvimden verir, isteyenin rezervasyon talebini tesis yetkilisine iletir. Türkçe, İngilizce, Rusça ve modelin bildiği diğer dillerde yazar.

Asistan rezervasyonu **onaylamaz, iptal etmez ve para almaz**. Bunlar her zaman yetkilinindir.

## Nasıl çalışır?

1. Misafir yazar. Art arda gelen kısa mesajlar birleştirilir.
2. Model eksik bilgiyi sorar ya da bir araç çağırır:

   | Araç | Ne yapar |
   | :--- | :--- |
   | `check_reservation_status` | Belirli tarihler için müsaitlik ve toplam fiyat. Doluysa en yakın boş aralıkları, varsa kısaltılmış konaklamayı önerir. |
   | `find_free_dates` | "Temmuzda ne zaman boş?" gibi sorularda dönemdeki boş aralıkları listeler. |
   | `create_booking_request` | Talebi kaydeder ve yetkiliye haber verir. Fiyat her seferinde takvimden alınır. |
   | `notify_staff` | İptal, değişiklik, indirim, şikâyet ve cevabı bilinmeyen soruları yetkiliye iletir. |

3. Cevap misafire gitmeden `reply_guard.py` tarafından denetlenir. Takvimde olmayan fiyat, indirim sözü, "rezervasyonunuz onaylandı" gibi yapılmamış işlem, yabancı bağlantı ve IBAN durdurulur. Model bir kez düzeltme hakkı alır, olmazsa konu yetkiliye gider.
4. Müsait çıkan konaklamanın tarih, kişi ve fiyat özetini model değil kod yazar; yanlış anlaşılan tarih hemen görülür.

### Dosyalar

| Dosya | Görevi |
| :--- | :--- |
| `agent.py` | Konuşma akışı, düzeltme, sınırlar |
| `prompts.py`, `tools.py` | Modele verilen kurallar ve araçlar |
| `reply_guard.py` | Cevap denetimi |
| `availability_rules.py` | Müsaitlik, fiyat ve alternatif kuralları |
| `mock_backend.py`, `otel_backend.py` | Deneme takvimi ve otel-projesi takvimi |
| `property_profile.py`, `tesis/` | Tesis bilgileri |
| `ops_store.py`, `notifier.py` | Talepler, kullanım sayacı, yetkiliye haber |
| `panel_sync.py` | Talepleri otel-projesi paneline yazar, oradaki kararı okur |
| `preflight.py` | Canlıya geçmeden önce ayarları dener |
| `session_manager.py`, `session_store.py` | Konuşma hafızası |
| `main.py`, `whatsapp_app.py` | API ve terminal, WhatsApp modu |
| `scenarios.py`, `evaluate.py` | Uydurma misafirlerle deneme |

## Kurulum

```bash
pip install -r requirements.txt
cp .env.example .env
cp tesis/property.example.json tesis/property.json
```

1. `.env` içine `DEEPSEEK_API_KEY` ve `API_AUTH_TOKEN` yazın. Rastgele anahtar için:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

2. `tesis/property.json` dosyasına tesisin adını ve asistanın söyleyebileceği bilgileri yazın. Orada olmayan soruyu asistan cevaplamaz, yetkiliye iletir. Dosya repoya girmez.

Varsayılan model `deepseek-flash`'tır. Eski `deepseek-chat` adı 24 Temmuz 2026'da kapandı; `.env` içinde duruyorsa otomatik çevrilir. OpenAI uyumlu başka bir sağlayıcı için `LLM_API_KEY`, `LLM_BASE_URL` ve `LLM_MODEL` kullanın.

### Terminalden deneme

```bash
python main.py                  # WhatsApp'taymış gibi yazışın
python evaluate.py              # 24 uydurma misafir senaryosunu gerçek modelle dener
python evaluate.py tr_dolu -v   # tek senaryo, konuşmayı göstererek
```

`evaluate.py` deneme takvimini kullanır, kimseye mesaj göndermez. Modeli veya promptu değiştirince çalıştırın.

### Gerçek takvim: otel-projesi

```env
AVAILABILITY_BACKEND=otel
OTEL_API_BASE_URL=https://otel-projesi-backend-adresi   # sonunda /api yok
OTEL_PROPERTY_SLUG=villanin-slugi                       # /api/properties/<slug>/
```

Kapasite, en az gece, özellikler, doluluk ve gecelik fiyat siteden okunur. Takvim yalnızca onaylı rezervasyonları ve kapatılan günleri dolu gösterir, bu yüzden kesin onayı yetkili verir. Fiyatı girilmemiş gece satılmaz. Son 48 saatte aynı geceler için başka bir talep açıldıysa misafire yerin ayrılmış olmadığı söylenir.

### Talepleri panelden onaylamak

```env
OTEL_ASSISTANT_KEY=...    # otel-projesi'ndeki ASSISTANT_API_KEY ile aynı, en az 32 karakter
```

1. Misafir rezervasyon isteyince talep panelde **Rezervasyonlar** bölümüne "Asistan" kaynağıyla, beklemede düşer.
2. Yetkili panelde onaylar veya reddeder. Misafir sorduğunda asistan gerçek durumu söyler; onaylanmamış talebe "onaylandı" diyemez.
3. Panel cevap vermezse talep kaybolmaz, `PANEL_SYNC_MINUTES` aralıkla yeniden denenir.

Onayı misafire asistan kendiliğinden yazmaz. Paneldeki **Yaz** bağlantısı misafirle WhatsApp konuşmasını açar.

**Tarihleri hemen kapatma (isteğe bağlı).** Panelde villanın sayfasındaki "Asistanın aldığı tarihleri hemen kapat" anahtarı kapalı gelir. Açılınca asistanın aldığı geceler sitede ve villanın iCal adresinde hemen kapanır, talep yine onay bekler. Onay süresi (varsayılan 24 saat) dolarsa, talep reddedilir veya iptal edilirse geceler yeniden açılır. Aynı geceleri aynı anda isteyen iki misafirden yalnızca biri alır. Panele Airbnb veya Booking takvimi eklenirse orada satılan geceler asistanda da dolu görünür ve talep açılmadan hemen önce yeniden bakılır. Airbnb ise buradaki değişikliği yaklaşık 3 saatte bir okur; o arada orada gelen rezervasyon çakışabilir.

`evaluate.py`, terminal denemesi ve `WHATSAPP_DRY_RUN` panele hiçbir şey yazmaz.

### Canlıya geçiş kontrolü

```bash
python preflight.py             # hiçbir yere yazmaz, sıradaki eksiği söyler
python preflight.py --telegram  # sana bir deneme bildirimi gönderir
```

### Render'a kurulum

`render.yaml` hazırdır: Render'da **New > Blueprint** ile bu repoyu seçin, sorulan değerleri yazın. Meta'daki webhook doğrulama metni, Render'ın ürettiği `WHATSAPP_VERIFY_TOKEN` değeridir.

## API

```bash
python main.py --server
```

Bütün uçlar `X-API-Key: <API_AUTH_TOKEN>` ister, yalnızca `/health` açıktır. **Anahtarı tarayıcıya koymayın**; web sitesi isteği kendi sunucusundan geçirmelidir.

| Uç | Görevi |
| :--- | :--- |
| `POST /chat` | `{"session_id", "message"}` alır, `{"response", "extracted_state"}` döner. `response` boşsa misafire bir şey göstermeyin. |
| `GET /requests?status=new` | Yetkiliyi bekleyen talepler |
| `POST /requests/{id}/status` | `in_progress`, `confirmed` (rezervasyona dönüştü) veya `done` |
| `GET /stats?days=30` | Yazan misafir, mesaj, talep ve token sayıları; onaylanan taleplerin tutarı |
| `POST /session/clear` | Konuşmayı siler; `delete_requests: true` ile talepleri de |

## Yetkiliye haber

`OWNER_NOTIFY=log` yalnızca kaydeder. `telegram` veya `webhook` anında haber verir. Asistan "ilettim" dediği halde model aracı çağırmadıysa kayıt yine de açılır.

## WhatsApp modu

```bash
python whatsapp_app.py          # WHATSAPP_ENABLED=true olmalı
```

Meta panelinde webhook adresi `https://<sunucu>/whatsapp/webhook`, doğrulama metni `WHATSAPP_VERIFY_TOKEN`'dır. `messages` alanına, kendi telefonunuzdan da yazacaksanız `smb_message_echoes` alanına abone olun.

* İmzasız (`X-Hub-Signature-256`) istek işlenmez, tekrar gelen mesaj bir kez cevaplanır.
* Numarası gelmeyen, kullanıcı adıyla yazan misafirler de cevaplanır.
* Yetkili WhatsApp Business uygulamasından misafire yazınca asistan o konuşmada 12 saat susar.
* Ses ve fotoğrafa "yalnızca yazılı mesaj" cevabı gider; tepkilere cevap verilmez.
* Gerçek gönderimde `OWNER_NOTIFY` olarak `telegram` veya `webhook` zorunludur.
* Deneme için `WHATSAPP_DRY_RUN=true` (hiç göndermez) veya `WHATSAPP_ALLOWED_NUMBERS` (yalnızca bu numaralar).

Meta, 1 Ekim 2026'dan beri numara başına ayda ilk 1.000 yanıtı ücretsiz veriyor, sonrasını ücretlendiriyor.

## Kişisel veriler

* Loglarda numaranın yalnızca son 4 hanesi bulunur, mesaj metni bulunmaz.
* Konuşmalar 30 gün (`SESSION_RETENTION_DAYS`), talepler ve misafir başına mesaj sayıları 180 gün (`REQUEST_RETENTION_DAYS`) sonra silinir. `data/` klasörü repoya girmez.
* Mesajlar seçtiğiniz model sağlayıcısına gider. Aydınlatma metninin adresini `tesis/property.json` içindeki `privacy_url` alanına yazın; ilk cevaba eklenir.
* İlk cevapta karşıdakinin yapay zekâ olduğu söylenir.
* Misafir verisinin silinmesini isterse `POST /session/clear` yanıtındaki `panel_booking_ids`, panelden elle silinmesi gereken kayıtlardır.

## Docker

```bash
docker compose up -d --build                      # API, port 8000
docker compose --profile whatsapp up -d --build   # + WhatsApp modu, port 8001
```

Veriler `asistan-data` volume'ünde durur. Kilitler süreç içi olduğu için her modu tek worker ile çalıştırın.

## Testler

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m unittest discover -s tests -t .
```

Testler ağa çıkmaz. GitHub Actions her push'ta testleri Python 3.11, 3.12 ve 3.13 ile çalıştırır, ardından Docker imajını kurup `/health` kontrolü yapar.

## Chrome eklentisi

`chrome-extension/` sahibinden.com mesajlarına yanıt taslağı hazırlar; mesajı her zaman siz gönderirsiniz. Önerilen yol, ilk temastan sonra misafiri WhatsApp'a yönlendirmektir.

Sıradaki işler için [features.md](features.md).
