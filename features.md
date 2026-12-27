# Yol haritası

Güncelleme: 27 Aralık 2026. Biten işler README'de.

## Canlıya çıkmadan önce

1. `python evaluate.py` ile gerçek modelde 24 senaryonun hepsini geçirmek.
2. `tesis/property.json` dosyasını gerçek bilgilerle doldurmak.
3. Aydınlatma metnini yayınlamak ve adresini `privacy_url` alanına yazmak.
4. otel-projesi takvimine bağlanmak (`AVAILABILITY_BACKEND=otel`).
5. Yetkiliye haber kanalını açmak (`OWNER_NOTIFY`).
6. WhatsApp'ı önce `WHATSAPP_DRY_RUN=true`, sonra yalnızca kendi numaranızla denemek.

## Sonraki geliştirmeler

| İş | Neden | Neye bağlı |
| :--- | :--- | :--- |
| Talebi otel-projesi paneline yazmak | Yetkili tek yerden onaylar | otel-projesi'nde asistana özel anahtar ve hız sınırı istisnası |
| Tarihi kısa süre tutmak ve kapora linki | Aynı tarih iki kişiye söz verilmez | Ödeme sağlayıcısı kararı |
| Sesli mesajı yazıya çevirmek | WhatsApp'ta ses yaygın | Ses servisi seçimi ve ücreti |
| Site sohbet kutusu | Site ziyaretçisi de sorar | otel-projesi'nde anahtarı saklayan bir sunucu adresi |
| Birden fazla villa | Portföy büyüyünce "4 kişi için hangisi boş?" | İkinci villanın siteye eklenmesi |
| Yetkili susturduğunda gelen mesajları hafızaya almak | Asistan geri döndüğünde konuşmayı bilir | |

## Bilerek yapılmayanlar

* **sahibinden.com otomasyonu:** Site kurallarına aykırı, ilan hesabını riske atar. Misafir WhatsApp'a yönlendirilir.
* **Asistanın onay, iptal veya ödeme alması:** Hatası geri alınamaz.
* **LangChain:** Tek ajan ve dört araç için gereksiz bir katman.
