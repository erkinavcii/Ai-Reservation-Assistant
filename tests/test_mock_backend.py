import unittest
from datetime import date

from mock_backend import check_reservation_status as check

TODAY = date(2026, 7, 1)


class AvailabilityTests(unittest.TestCase):
    def test_available(self):
        r = check("2026-09-01", "2026-09-04", 2, today=TODAY)
        self.assertTrue(r["is_available"])
        self.assertEqual(r["nights"], 3)
        self.assertEqual(r["total_price"], 3 * 1800 * 2 + 2500)

    def test_busy_offers_alternatives_with_same_length_and_price(self):
        r = check("2026-08-03", "2026-08-06", 2, today=TODAY)
        self.assertFalse(r["is_available"])
        self.assertEqual(len(r["alternatives"]), 2)
        for alt in r["alternatives"]:
            self.assertEqual(alt["nights"], 3)
            self.assertEqual(alt["total_price"], 3 * 1800 * 2 + 2500)

    def test_past_alternatives_are_dropped(self):
        r = check("2026-08-03", "2026-08-06", 2, today=date(2026, 7, 31))
        self.assertEqual([a["start_date"] for a in r["alternatives"]], ["2026-08-15"])

    def test_checkout_on_busy_start_is_available(self):
        self.assertTrue(check("2026-07-28", "2026-08-01", 2, today=TODAY)["is_available"])

    def test_too_many_guests_has_no_fake_alternative(self):
        r = check("2026-09-01", "2026-09-04", 8, today=TODAY)
        self.assertFalse(r["is_available"])
        self.assertEqual(r["alternatives"], [])

    def test_errors(self):
        cases = [
            ("2026-06-01", "2026-06-04", 2),   # geçmiş
            ("2026-09-04", "2026-09-01", 2),   # ters sıra
            ("2026-09-01", "2026-09-01", 2),   # sıfır gece
            (None, "2026-09-04", 2),           # eksik
            ("01.09.2026", "2026-09-04", 2),   # yanlış biçim
            ("2026-09-01", "2026-09-04", 0),   # sıfır kişi
            ("2026-09-01", "2026-12-01", 2),   # 60 geceden uzun
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assertIn("error", check(*args, today=TODAY))


if __name__ == "__main__":
    unittest.main()
