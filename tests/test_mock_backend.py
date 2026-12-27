import unittest
from datetime import date, timedelta

from mock_backend import MIN_STAY, MockBackend

TODAY = date(2026, 12, 27)


class MockCalendarTests(unittest.TestCase):
    def setUp(self):
        self.b = MockBackend(today=TODAY)

    def check(self, start, end, guests=2):
        return self.b.check_reservation_status(start, end, guests)

    def test_available_result_carries_everything_the_reply_needs(self):
        r = self.check("2027-04-01", "2027-04-05", 4)
        self.assertTrue(r["is_available"])
        self.assertEqual(r["check_in"], "2027-04-01 Perşembe")
        self.assertEqual(r["check_out"], "2027-04-05 Pazartesi")
        self.assertEqual((r["nights"], r["guest_count"], r["total_price"]), (4, 4, 24000))
        self.assertEqual(r["average_nightly_price"], 6000)

    def test_season_change_is_priced_night_by_night(self):
        self.assertEqual(self.check("2027-05-30", "2027-06-02")["total_price"], 6000 + 6000 + 12000)

    def test_calendar_never_goes_stale(self):
        """Hangi gün çalıştırılırsa çalıştırılsın dolu dönem bulunur."""
        for offset in (0, 200, 900):
            b = MockBackend(today=TODAY + timedelta(days=offset))
            start = b._today() + timedelta(days=10)
            r = b.check_reservation_status(start.isoformat(), (start + timedelta(days=4)).isoformat(), 2)
            self.assertFalse(r["is_available"])
            self.assertTrue(r["alternatives"])

    def test_busy_august_offers_free_alternatives(self):
        r = self.check("2027-08-03", "2027-08-08")
        self.assertFalse(r["is_available"])
        for alt in r["alternatives"]:
            self.assertEqual(alt["nights"], 5)
            again = self.check(alt["start_date"], alt["end_date"])
            self.assertTrue(again["is_available"])
            self.assertEqual(again["total_price"], alt["total_price"])

    def test_too_many_guests(self):
        r = self.check("2027-04-01", "2027-04-05", 8)
        self.assertEqual((r["is_available"], r["max_guests"], r["alternatives"]), (False, 6, []))

    def test_min_stay_suggests_longer_stay(self):
        r = self.check("2027-04-01", "2027-04-02")
        self.assertEqual(r["min_stay"], MIN_STAY)
        self.assertEqual(r["alternatives"][0]["end_date"], "2027-04-04")

    def test_checkout_on_a_busy_day_is_fine(self):
        self.assertTrue(self.check("2027-07-28", "2027-08-01")["is_available"])

    def test_errors(self):
        cases = [
            ("2026-12-01", "2026-12-04", 2),   # geçmiş
            ("2027-04-04", "2027-04-01", 2),   # ters sıra
            ("2027-04-01", "2027-04-01", 2),   # sıfır gece
            (None, "2027-04-04", 2),           # eksik
            ("01.04.2027", "2027-04-04", 2),   # yanlış biçim
            ("2027-02-30", "2027-03-04", 2),   # olmayan gün
            ("2027-04-01", "2027-04-04", 0),   # sıfır kişi
            ("2027-04-01", "2027-04-04", True),
            ("2027-03-01", "2027-06-01", 2),   # 60 geceden uzun
            ("2028-04-01", "2028-04-05", 2),   # takvimin dışında
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assertIn("error", self.check(*args))


class FreeDateTests(unittest.TestCase):
    def setUp(self):
        self.b = MockBackend(today=TODAY)

    def find(self, earliest, latest, nights=5, guests=4):
        return self.b.find_free_dates(earliest, latest, nights, guests)

    def test_month_question_lists_bookable_windows(self):
        windows = self.find("2027-07-01", "2027-07-31")["free_windows"]
        self.assertEqual(len(windows), 5)
        for a, b in zip(windows, windows[1:]):
            self.assertLessEqual(a["end_date"], b["start_date"])
        for w in windows:
            r = self.b.check_reservation_status(w["start_date"], w["end_date"], 4)
            self.assertTrue(r["is_available"])
            self.assertEqual(r["total_price"], w["total_price"])

    def test_past_part_of_the_period_is_skipped(self):
        r = self.find("2026-12-01", "2027-01-05")
        self.assertGreaterEqual(r["free_windows"][0]["start_date"], TODAY.isoformat())

    def test_no_window_reports_longest_free_stay(self):
        # 28 Temmuz – 5 Ağustos: yalnızca 4 gece boş
        r = self.find("2027-07-28", "2027-08-05", nights=7)
        self.assertEqual(r["free_windows"], [])
        self.assertEqual((r["longest_free_stay"]["start_date"], r["longest_free_stay"]["nights"]), ("2027-07-28", 4))

    def test_fully_booked_period(self):
        r = self.find("2027-08-02", "2027-08-12")
        self.assertEqual(r["free_windows"], [])
        self.assertIn("reason", r)

    def test_min_stay_is_applied(self):
        r = self.find("2027-04-01", "2027-04-10", nights=1)
        self.assertIn("min_stay_note", r)
        self.assertEqual(r["free_windows"][0]["nights"], MIN_STAY)

    def test_errors(self):
        self.assertIn("error", self.find("2027-07-31", "2027-07-01"))
        self.assertIn("error", self.find("temmuz", "2027-07-31"))
        self.assertIn("error", self.find("2026-01-01", "2026-02-01"))
        self.assertIn("error", self.find("2027-07-01", "2027-07-31", nights=0))
        self.assertIn("error", self.find("2027-07-01", "2027-07-31", guests=0))
        self.assertFalse(self.find("2027-07-01", "2027-07-31", guests=9)["is_available"])


if __name__ == "__main__":
    unittest.main()
