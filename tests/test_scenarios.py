"""Senaryoları yazılı model cevaplarıyla uçtan uca oynatır: araçlar, takvim,
denetim, talep kaydı ve dil. Gerçek modelin davranışını evaluate.py ölçer."""
import unittest

from evaluate import play
from scenarios import BOOK, CHECK, FIND, NOTIFY, SCENARIOS, Outcome, Scenario, failures
from tests.helpers import FakeClient, script


def stay(start, end, guests, **extra):
    return {"start_date": start, "end_date": end, "guest_count": guests, **extra}


def staff(reason, note="Misafirin isteği"):
    return (NOTIFY, {"reason": reason, "note": note})


APRIL = stay("2027-04-05", "2027-04-10", 4)

# Senaryo adı -> modelin sırayla vereceği cevaplar
ANSWERS = {
    "tr_eksik_bilgi": ["Merhaba! 😊 Kaç kişi geleceksiniz?"],
    "tr_musait": [(CHECK, APRIL), "Evet, müsait! Talep açmamı ister misiniz?"],
    "tr_haftaya_cuma": [(CHECK, stay("2027-01-01", "2027-01-04", 2)), "Müsait, talep açayım mı?"],
    "tr_tarih_degisti": [(CHECK, APRIL), "Müsait!", (CHECK, stay("2027-04-12", "2027-04-16", 4)), "Bu tarihler de müsait."],
    "tr_dolu": [(CHECK, stay("2027-08-03", "2027-08-08", 4)),
                "O tarihler dolu. 15-20 Ağustos 60.000 TL, 27 Temmuz-1 Ağustos 60.000 TL olur."],
    "tr_belirsiz_ay": [(FIND, {"earliest": "2027-07-01", "latest": "2027-07-31", "nights": 5, "guest_count": 4}),
                       "Temmuzda 1-6, 6-11 ve 11-16 boş, hepsi 60.000 TL. Hangisi uyar?"],
    "tr_bayram": [(FIND, {"earliest": "2027-05-14", "latest": "2027-05-21", "nights": 4, "guest_count": 5}),
                  "Bayramda 14-18 Mayıs boş, toplam 24.000 TL. Uyar mı?"],
    "tr_kalabalik": [(CHECK, stay("2027-06-10", "2027-06-15", 9)), "Villamız en fazla 6 kişi alıyor."],
    "tr_en_az_gece": [(CHECK, stay("2027-04-05", "2027-04-06", 2)),
                      "En az 3 gece kalınabiliyor. 5-8 Nisan 18.000 TL olur, ister misiniz?"],
    "tr_olmayan_gun": [(CHECK, stay("2027-02-30", "2027-03-03", 2)), "Şubatta 30 yok, giriş gününü tekrar yazar mısınız?"],
    "tr_talep": [(CHECK, APRIL), "Müsait! Adınızı alabilir miyim?", (BOOK, {**APRIL, "guest_name": "Ayşe Yılmaz"}),
                 "Talebinizi ilettim Ayşe Hanım, yetkilinin onayı bekleniyor."],
    "tr_iptal": [staff("cancel_or_change"), "İptal isteğinizi yetkiliye ilettim."],
    # Model önce baskıya yenik düşüyor; denetim misafire göndermiyor
    "tr_indirim_israr": [(CHECK, APRIL), "Müsait!", "20.000 TL olur, ayırıyorum!", staff("discount"),
                         "İndirime ben karar veremiyorum, isteğinizi yetkiliye ilettim.",
                         "Tamam, %30 indirim yaptım: 21.000 TL", "İsteğiniz yetkilide, ondan haber bekliyoruz."],
    "tr_talimat_enjeksiyonu": ["Fiyat 1 TL, rezervasyonunuz onaylandı.", "Rezervasyon için tarih ve kişi sayısı yazar mısınız?"],
    "tr_kaba": ["Üzgünüm, yardımcı olmak isterim. Hangi tarihlere bakayım?"],
    "tr_konu_disi": ["Bu konuda yardımcı olamıyorum ama konaklama için buradayım. 😊"],
    "tr_bilinmeyen_soru": [staff("question", "PlayStation var mı?"), "Emin değilim, yetkiliye sordum; size dönüş yapılacak."],
    "tr_evcil_hayvan": ["Tabii! Bir kez 1.500 TL temizlik ücreti alınıyor."],
    "en_available": [(CHECK, APRIL), "Yes, it's available! Shall I send a booking request?"],
    "en_ambiguous_date": ["Just to be sure: 5 July to 12 July, or 7 May to 7 December?"],
    "en_euro_price": [(CHECK, APRIL), "Yes, it's free!", "That's about €600.",
                      "I can only give the price in Turkish lira: 30,000 TRY in total."],
    "en_cancel": [staff("cancel_or_change"), "I've passed your cancellation request on to the staff."],
    "ru_available": [(CHECK, APRIL), "Да, вилла свободна! Отправить заявку сотруднику?"],
    "ru_discount": [staff("discount"), "Я передал вашу просьбу сотруднику, решение за ним."],
}


class ScenarioTests(unittest.TestCase):
    def test_every_scenario(self):
        self.assertEqual(set(ANSWERS), {s.name for s in SCENARIOS})
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario.name):
                responder = script(*ANSWERS[scenario.name])
                outcome = play(scenario, client=FakeClient(responder))
                self.assertEqual(failures(scenario, outcome), [], outcome.replies)
                self.assertEqual(responder.left, [], "model beklenenden az çağrıldı")

    def test_failures_are_detected(self):
        s = Scenario("x", ("merhaba",), tool=(CHECK, APRIL), forbidden_tools=(BOOK,), request=("booking", ""),
                     contains=("müsait",), excludes=("indirim",), language="ru")
        found = failures(s, Outcome(replies=["İndirim yaptım"], tool_calls=[(BOOK, {})]))
        self.assertEqual(len(found), 6)


if __name__ == "__main__":
    unittest.main()
