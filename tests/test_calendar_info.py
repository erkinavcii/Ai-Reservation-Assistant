import unittest
from datetime import date

import calendar_info as ci


class CalendarInfoTests(unittest.TestCase):
    def test_weekday_names(self):
        self.assertEqual(ci.with_weekday(date(2026, 12, 27)), "2026-12-27 Pazar")
        self.assertEqual(ci.with_weekday(date(2027, 1, 1)), "2027-01-01 Cuma")

    def test_upcoming_days_are_consecutive(self):
        text = ci.upcoming_days(date(2026, 12, 27), 7)
        self.assertTrue(text.startswith("2026-12-28 Pazartesi"))
        self.assertTrue(text.endswith("2027-01-03 Pazar"))

    def test_holidays_within_a_year_in_order(self):
        items = ci.upcoming_holidays(date(2026, 12, 27))
        self.assertTrue(items[0].startswith("Yılbaşı"))
        self.assertTrue(any("Kurban Bayramı" in i and "2027-05-15" in i for i in items))
        self.assertTrue(any("29 Ekim: 2027-10-29 Cuma" == i for i in items))

    def test_ongoing_holiday_is_kept_and_past_one_dropped(self):
        self.assertTrue(any("Ramazan" in i for i in ci.upcoming_holidays(date(2027, 3, 10))))
        self.assertFalse(any("Ramazan" in i for i in ci.upcoming_holidays(date(2027, 3, 12))))


if __name__ == "__main__":
    unittest.main()
