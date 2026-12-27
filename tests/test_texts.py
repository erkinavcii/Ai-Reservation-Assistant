import unittest

import texts

STAY = {"start_date": "2027-07-05", "end_date": "2027-07-10", "nights": 5, "total_price": 60000}


class LanguageTests(unittest.TestCase):
    def test_detection(self):
        cases = {
            "Merhaba, 5-10 Temmuz müsait mi?": "tr",
            "slm temmuzda yer var mi 4 kisi": "tr",
            "Hello, is the villa available in July for 4 people?": "en",
            "Здравствуйте, есть ли места в июле?": "ru",
            "Hallo, ist das Haus im Juli frei? Danke": "en",
        }
        for message, language in cases.items():
            with self.subTest(message=message):
                self.assertEqual(texts.detect_language(message), language)

    def test_ambiguous_message_keeps_previous_language(self):
        for message in ("ok", "4", "👍", "5-10"):
            self.assertEqual(texts.detect_language(message, "ru"), "ru")
            self.assertEqual(texts.detect_language(message), "tr")
        self.assertEqual(texts.detect_language("4", "xx"), "tr")

    def test_every_text_exists_in_every_language(self):
        for key, options in texts.TEXTS.items():
            self.assertEqual(set(options), {"tr", "en", "ru"}, key)
        self.assertEqual(texts.text("limit", "de"), texts.TEXTS["limit"]["en"])


class SummaryTests(unittest.TestCase):
    def test_summary_in_each_language(self):
        self.assertEqual(texts.stay_summary(STAY, 4, "tr"),
                         "📅 5 Temmuz 2027 Pazartesi – 10 Temmuz 2027 Cumartesi\n5 gece, 4 kişi, toplam 60.000 TL")
        self.assertEqual(texts.stay_summary(STAY, 1, "en"),
                         "📅 Mon 5 July 2027 – Sat 10 July 2027\n5 nights, 1 guest, total 60,000 TRY")
        self.assertEqual(texts.stay_summary(STAY, 4, "ru"),
                         "📅 пн 5 июля 2027 – сб 10 июля 2027\nНочей: 5, гостей: 4, итого 60 000 TRY")

    def test_money(self):
        self.assertEqual(texts.format_money(1500.5, "tr"), "1.500,50 TL")
        self.assertEqual(texts.format_money(900, "en"), "900 TRY")


if __name__ == "__main__":
    unittest.main()
