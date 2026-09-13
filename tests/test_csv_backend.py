"""
Calistirma: python -m unittest discover tests
"""
import csv
import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import csv_backend

TODAY = date(2026, 9, 13)

AVAILABILITY = """baslangic,bitis,gecelik_fiyat,aciklama
2026-09-01,2026-10-01,6000,Eylul
2026-10-01,2026-11-01,4500,Ekim
2027-05-15,2027-07-01,7000,Erken sezon
"""

BOOKINGS = """giris,cikis,misafir,kisi_sayisi,durum
2026-09-18,2026-09-25,A,4,onaylandi
2026-10-10,2026-10-17,B,6,kapora_bekleniyor
2026-10-20,2026-10-24,C,3,iptal
"""


class CsvBackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.availability = os.path.join(cls.tmp.name, "musaitlik.csv")
        cls.bookings = os.path.join(cls.tmp.name, "rezervasyonlar.csv")
        with open(cls.availability, "w", encoding="utf-8") as f:
            f.write(AVAILABILITY)
        with open(cls.bookings, "w", encoding="utf-8") as f:
            f.write(BOOKINGS)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self._saved = (config.MAX_GUESTS, config.MIN_NIGHTS, config.CLEANING_FEE, config.ALTERNATIVE_SEARCH_DAYS)
        config.MAX_GUESTS, config.MIN_NIGHTS, config.CLEANING_FEE, config.ALTERNATIVE_SEARCH_DAYS = 6, 2, 2000, 30

    def tearDown(self):
        config.MAX_GUESTS, config.MIN_NIGHTS, config.CLEANING_FEE, config.ALTERNATIVE_SEARCH_DAYS = self._saved

    def check(self, start, end, guests):
        return csv_backend.check_reservation_status(
            start, end, guests, today=TODAY, availability_path=self.availability, bookings_path=self.bookings
        )

    def dates(self, result):
        return [(a["start_date"], a["end_date"]) for a in result["alternatives"]]

    def test_available_price_includes_cleaning_fee(self):
        result = self.check("2026-09-14", "2026-09-17", 4)
        self.assertTrue(result["is_available"])
        self.assertEqual(result["total_price"], 3 * 6000 + 2000)

    def test_checkout_day_can_be_next_checkin(self):
        self.assertTrue(self.check("2026-09-25", "2026-09-27", 2)["is_available"])
        self.assertTrue(self.check("2026-09-16", "2026-09-18", 2)["is_available"])

    def test_price_spans_two_periods(self):
        result = self.check("2026-09-29", "2026-10-02", 2)
        self.assertEqual(result["total_price"], 2 * 6000 + 4500 + 2000)

    def test_fully_booked_offers_nearest_before_and_after(self):
        result = self.check("2026-09-19", "2026-09-23", 4)
        self.assertFalse(result["is_available"])
        self.assertEqual(self.dates(result), [("2026-09-14", "2026-09-18"), ("2026-09-25", "2026-09-29")])

    def test_partially_booked_offers_shorter_stay_inside_request(self):
        result = self.check("2026-09-15", "2026-09-21", 2)
        self.assertIn(("2026-09-15", "2026-09-18"), self.dates(result))

    def test_closed_period_offers_next_season(self):
        result = self.check("2026-12-20", "2027-01-03", 4)
        self.assertIn("acik degil", result["reason"])
        self.assertEqual(self.dates(result), [("2027-05-15", "2027-05-29")])

    def test_earlier_alternative_never_in_past(self):
        result = self.check("2026-09-19", "2026-09-26", 2)
        self.assertTrue(all(a["start_date"] >= TODAY.isoformat() for a in result["alternatives"]))

    def test_cancelled_booking_is_ignored(self):
        self.assertTrue(self.check("2026-10-20", "2026-10-24", 3)["is_available"])

    def test_min_nights(self):
        result = self.check("2026-09-14", "2026-09-15", 2)
        self.assertFalse(result["is_available"])
        self.assertEqual(self.dates(result), [("2026-09-14", "2026-09-16")])

    def test_max_guests(self):
        result = self.check("2026-09-14", "2026-09-17", 7)
        self.assertFalse(result["is_available"])
        self.assertEqual(result["alternatives"], [])

    def test_invalid_inputs_return_error(self):
        self.assertIn("error", self.check("2026-09-01", "2026-09-05", 2))
        self.assertIn("error", self.check("2026-09-20", "2026-09-18", 2))
        self.assertIn("error", self.check("20.09.2026", "2026-09-22", 2))

    def save(self, start, end, guests, name="Ali Yilmaz", phone="05551112233"):
        requests_path = os.path.join(self.tmp.name, "talepler.csv")
        result = csv_backend.save_booking_request(
            start, end, guests, name, phone, channel="voice", session_id="t1", today=TODAY,
            availability_path=self.availability, bookings_path=self.bookings, requests_path=requests_path,
        )
        return result, requests_path

    def test_booking_request_is_appended_with_price(self):
        result, path = self.save("2026-09-14", "2026-09-17", 4)
        self.assertTrue(result["saved"])
        self.save("2026-09-25", "2026-09-27", 2)
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["toplam_fiyat"], str(3 * 6000 + 2000))
        self.assertEqual(rows[0]["durum"], "yeni")
        self.assertEqual(len(rows), 2)
        os.remove(path)

    def test_booking_request_rejected_when_not_available_or_missing_contact(self):
        result, path = self.save("2026-09-19", "2026-09-23", 4)
        self.assertIn("error", result)
        result, path = self.save("2026-09-14", "2026-09-17", 4, phone=" ")
        self.assertIn("error", result)
        self.assertFalse(os.path.exists(path))

    def test_missing_csv_returns_error_instead_of_crashing(self):
        result = csv_backend.check_reservation_status(
            "2026-09-14", "2026-09-17", 2, today=TODAY, availability_path="yok.csv", bookings_path=self.bookings
        )
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()
