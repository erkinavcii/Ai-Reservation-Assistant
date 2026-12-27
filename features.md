# Yol haritası

Güncelleme: 27 Aralık 2026. Biten işler README'de.

## Canlıya çıkmadan önce

1. `python evaluate.py` ile gerçek modelde 24 senaryonun hepsini geçirmek.
2. `tesis/property.json` dosyasını gerçek bilgilerle doldurmak.
3. Aydınlatma metnini yayınlamak ve adresini `privacy_url` alanına yazmak.
4. otel-projesi takvimine bağlanmak (`AVAILABILITY_BACKEND=otel`).
5. Talepleri panele bağlamak (`OTEL_ASSISTANT_KEY`) ve yetkiliye haber kanalını açmak (`OWNER_NOTIFY`).
6. WhatsApp'ı önce yalnızca kendi numaranızla denemek (`WHATSAPP_ALLOWED_NUMBERS`).

Her adımdan sonra `python preflight.py` sıradaki eksiği söyler.

## Sonraki geliştirmeler

| İş | Neden | Neye bağlı |
| :--- | :--- | :--- |
| Airbnb takvimini panele okutmak | Airbnb'den gelen rezervasyon sitede ve asistanda da kapanır | otel-projesi'nde iCal okuma |
| Onayı misafire WhatsApp'tan yazmak | Yetkili tek tek yazmaz | 24 saatten eski konuşmalar için Meta onaylı şablon |
| Kapora linki | Onaydan önce niyet netleşir | Ödeme sağlayıcısı kararı |
| Sesli mesajı yazıya çevirmek | WhatsApp'ta ses yaygın | Ses servisi seçimi ve ücreti |
| Site sohbet kutusu | Site ziyaretçisi de sorar | otel-projesi'nde anahtarı saklayan bir sunucu adresi |
| Birden fazla villa | Portföy büyüyünce "4 kişi için hangisi boş?" | İkinci villanın siteye eklenmesi |
| Yetkili susturduğunda gelen mesajları hafızaya almak | Asistan geri döndüğünde konuşmayı bilir | |

## Bilerek yapılmayanlar

* **sahibinden.com otomasyonu:** Site kurallarına aykırı, ilan hesabını riske atar. Misafir WhatsApp'a yönlendirilir.
* **Asistanın onay, iptal veya ödeme alması:** Hatası geri alınamaz.
* **LangChain:** Tek ajan ve dört araç için gereksiz bir katman.
