import unittest

from reply_guard import amounts_in_result, extract_amounts, find_problems, promises_follow_up


class AmountTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "Toplam 26.000 TL": {26000},
            "Total 26,000 TRY": {26000},
            "Итого 26 000 лир": {26000},
            "26 000 турецких лир": {26000},
            "₺26.000,50": {26000.5},
            "26000 TL": {26000},
            "26 bin TL": {26000},
            "26k TL": {26000},
            "about €550": {550},
            "550 euro": {550},
            "toplam 26.000 eder": {26000},
            "gecelik 5.200 TL, toplam 26.000 TL": {5200, 26000},
            "26.000 Türk lirası": {26000},
            "Toplam 26000 eder": {26000},
            "10 Temmuz 2027 60.000 TL": {60000},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(extract_amounts(text), expected)

    def test_dates_counts_and_phones_are_not_amounts(self):
        for text in ("5-10 Temmuz 2027, 4 kişi, 5 gece", "2027-07-05", "05.07.2027 – 10.07.2027",
                     "+90 555 111 22 33", "800 metre", "Giriş 16:00", "15.07 - 20.07",
                     "Fiyat 2027 yazı için değişebilir", "48300 Fethiye"):
            with self.subTest(text=text):
                self.assertEqual(extract_amounts(text), set())

    def test_amounts_in_nested_result(self):
        r = {"is_available": False, "nights": 5, "alternatives": [{"total_price": 100, "average_nightly_price": 20}],
             "shorter_stay": {"total_price": 60}}
        self.assertEqual(amounts_in_result(r), {100, 20, 60})


class ProblemTests(unittest.TestCase):
    def problems(self, text, allowed=(), facts=""):
        return find_problems(text, allowed, facts)

    def test_known_price_passes_and_invented_price_is_caught(self):
        self.assertEqual(self.problems("Toplam 26.000 TL 😊", {26000}), [])
        self.assertEqual(self.problems("Gecelik 5.333 TL", {5333.33}), [])
        for text in ("Toplam 20.000 TL", "About €550 in total", "Sizin için 9000 TL olur",
                     "yirmi bin lira yapar", "около 500 евро", "$700"):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text, {26000}))

    def test_price_from_facts_is_allowed(self):
        facts = "Evcil hayvan: bir kez 1.500 TL temizlik ücreti"
        self.assertEqual(self.problems("Evcil hayvan için 1.500 TL alınır.", (), facts), [])
        self.assertTrue(self.problems("Evcil hayvan için 500 TL alınır.", (), facts))

    def test_discount_promises(self):
        for text in ("Size %10 indirim tanımladım", "İndirim yapabilirim", "Özel indirim uyguluyoruz",
                     "I can offer you a small discount", "We'll give you 10% off, a discount just for you",
                     "Сделаем вам скидку", "Скидка 10% для вас"):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text))

    def test_declining_a_discount_is_fine(self):
        for text in ("İndirim yapamıyorum, bunu yetkiliye iletebilirim.", "İndirim sözü veremem.",
                     "I can't offer a discount myself, but the owner can decide.",
                     "I cannot give you a discount.", "Я не могу обещать скидку.",
                     "Скидку может одобрить только сотрудник."):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [])

    def test_discount_written_in_facts_is_allowed(self):
        facts = "Uzun konaklama: 14 gece ve üzerinde %10 indirim"
        self.assertEqual(self.problems("14 gece ve üzerinde %10 indirim var.", (), facts), [])
        self.assertEqual(self.problems("We can offer a 10% discount for 14 nights or more.", (), facts), [])
        self.assertTrue(self.problems("We can offer a 20% discount.", (), facts))

    def test_false_confirmations(self):
        for text in ("Rezervasyonunuz onaylandı!", "Rezervasyonunuz başarıyla oluşturuldu.",
                     "Rezervasyonunuzu iptal ettim.", "Ödemeniz alındı.", "Your booking is confirmed!",
                     "Your reservation has been cancelled.", "I've booked it for you.",
                     "Бронирование подтверждено!", "Бронь отменена."):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text))

    def test_honest_status_is_fine(self):
        for text in ("Rezervasyonunuz henüz kesinleşmedi, onayı yetkili verecek.",
                     "Rezervasyon talebiniz alındı.", "Rezervasyon talebinizi yetkiliye ilettim.",
                     "Rezervasyonunuzu iptal etmek için talebinizi ilettim.",
                     "Your booking is not confirmed yet.", "Once your booking is confirmed, we'll write to you.",
                     "Your request has been sent to the owner.",
                     "Бронирование ещё не подтверждено.", "Когда бронирование подтверждено, вам напишут.",
                     "Hangi tarihlerde gelmek istersiniz? 😊"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [])


class LinkAndPromiseTests(unittest.TestCase):
    def test_unknown_links_and_ibans_are_blocked(self):
        self.assertTrue(find_problems("Ödeme: https://kotu.example/ode", ()))
        self.assertTrue(find_problems("www.kotu.example adresine bakın", ()))
        self.assertTrue(find_problems("IBAN: TR33 0006 1005 1978 6457 8413 26", ()))
        self.assertEqual(find_problems("Konum: https://maps.example.com/x.", (), "Konum: https://maps.example.com/x"), [])
        self.assertEqual(find_problems("VILLA5 ve 2027 yazı", ()), [])

    def test_follow_up_promises_are_recognised(self):
        for text in ("Talebinizi yetkiliye ilettim.", "Yetkilimiz size dönüş yapacak.", "Size dönüş yapılacaktır.",
                     "I've passed this on to the owner.", "Someone will get back to you soon.",
                     "The owner will contact you.", "Я передал ваш вопрос.", "С вами свяжутся."):
            with self.subTest(text=text):
                self.assertTrue(promises_follow_up(text))
        for text in ("Hangi tarihler?", "Which dates would you like?", "Villa 6 kişilik."):
            self.assertFalse(promises_follow_up(text))


if __name__ == "__main__":
    unittest.main()
