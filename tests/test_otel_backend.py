import threading
import time
import unittest
from datetime import date, timedelta

import httpx

import availability_backend
import config
from otel_backend import OtelProjesiBackend
from unittest import mock

TODAY = date(2026, 12, 14)
SLUG = "deniz-villa"


def make_calendar(blocked=(), prices=None, days=365):
    prices = prices or {}
    cal = {}
    for i in range(days):
        d = TODAY + timedelta(days=i)
        key = d.isoformat()
        cal[key] = {
            "status": "blocked" if key in blocked else "available",
            "price": prices.get(key, 5000.0),
        }
    return cal


def blocked_range(start, end):
    d, out = date.fromisoformat(start), []
    while d < date.fromisoformat(end):
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class FakeServer:
    def __init__(self, calendar=None, info=None, status=200):
        self.calendar = calendar if calendar is not None else make_calendar()
        self.info = info or {"name": "Deniz Villa", "max_guests": 6, "min_stay": 3}
        self.status = status
        self.calls = []

    def handler(self, request):
        self.calls.append(request.url.path)
        if self.status != 200:
            return httpx.Response(self.status, json={})
        if request.url.path == f"/api/properties/{SLUG}/availability/":
            return httpx.Response(200, json=self.calendar)
        if request.url.path == f"/api/properties/{SLUG}/":
            return httpx.Response(200, json=self.info)
        return httpx.Response(404, json={})


def backend_for(server, clock=lambda: 0.0):
    client = httpx.Client(transport=httpx.MockTransport(server.handler))
    return OtelProjesiBackend("https://api.example.com/", SLUG, client=client, clock=clock)


class OtelBackendTests(unittest.TestCase):
    def check(self, server, *args):
        with self.assertLogs("otel_backend", "ERROR") if server.status != 200 else _noop():
            return backend_for(server).check_reservation_status(*args, today=TODAY)

    def test_available_price_is_sum_of_nightly_prices(self):
        server = FakeServer(make_calendar(prices={"2027-06-02": 7000.0}))
        r = self.check(server, "2027-06-01", "2027-06-04", 4)
        self.assertTrue(r["is_available"])
        self.assertEqual(r["nights"], 3)
        self.assertEqual(r["total_price"], 5000 + 7000 + 5000)

    def test_checkout_day_is_not_needed(self):
        server = FakeServer(make_calendar(blocked=["2027-06-04"]))
        self.assertTrue(self.check(server, "2027-06-01", "2027-06-04", 2)["is_available"])

    def test_blocked_offers_nearest_free_windows(self):
        server = FakeServer(make_calendar(blocked=blocked_range("2027-07-01", "2027-07-10")))
        r = self.check(server, "2027-07-03", "2027-07-06", 2)
        self.assertFalse(r["is_available"])
        self.assertTrue(r["alternatives"])
        self.assertLessEqual(len(r["alternatives"]), 3)
        blocked = set(blocked_range("2027-07-01", "2027-07-10"))
        for alt in r["alternatives"]:
            self.assertEqual(alt["nights"], 3)
            self.assertEqual(alt["total_price"], 15000)
            nights = blocked_range(alt["start_date"], alt["end_date"])
            self.assertFalse(blocked & set(nights))
        starts = [a["start_date"] for a in r["alternatives"]]
        self.assertIn("2027-06-28", starts)   # hemen öncesi
        self.assertIn("2027-07-10", starts)   # hemen sonrası

    def test_no_free_window_gives_empty_alternatives(self):
        server = FakeServer(make_calendar(blocked=list(make_calendar().keys())))
        r = self.check(server, "2027-07-03", "2027-07-06", 2)
        self.assertFalse(r["is_available"])
        self.assertEqual(r["alternatives"], [])

    def test_alternatives_never_in_the_past(self):
        server = FakeServer(make_calendar(blocked=blocked_range("2026-12-14", "2026-12-20")))
        r = self.check(server, "2026-12-15", "2026-12-18", 2)
        for alt in r["alternatives"]:
            self.assertGreaterEqual(alt["start_date"], TODAY.isoformat())

    def test_capacity_and_min_stay_come_from_villa(self):
        server = FakeServer()
        r = self.check(server, "2027-06-01", "2027-06-04", 7)
        self.assertFalse(r["is_available"])
        self.assertEqual(r["alternatives"], [])
        r = self.check(server, "2027-06-01", "2027-06-03", 2)
        self.assertFalse(r["is_available"])
        self.assertEqual(r["min_stay"], 3)
        # En az gece sayısına uzatılmış hali fiyatıyla önerilir
        self.assertEqual([(a["start_date"], a["end_date"], a["total_price"]) for a in r["alternatives"]],
                         [("2027-06-01", "2027-06-04", 15000)])

    def test_night_without_price_is_not_sold(self):
        server = FakeServer(make_calendar(prices={"2027-06-02": 0}))
        r = self.check(server, "2027-06-01", "2027-06-04", 2)
        self.assertFalse(r["is_available"])

    def test_partly_free_range_offers_a_shorter_stay(self):
        server = FakeServer(make_calendar(blocked=["2027-07-08", "2027-07-09"]))
        r = self.check(server, "2027-07-03", "2027-07-10", 2)
        self.assertFalse(r["is_available"])
        self.assertEqual((r["shorter_stay"]["start_date"], r["shorter_stay"]["end_date"]), ("2027-07-03", "2027-07-08"))
        self.assertEqual(r["shorter_stay"]["total_price"], 25000)

    def test_shorter_stay_respects_min_stay(self):
        server = FakeServer(make_calendar(blocked=["2027-07-05"]))
        self.assertNotIn("shorter_stay", self.check(server, "2027-07-03", "2027-07-06", 2))

    def test_beyond_calendar_is_an_error_not_a_guess(self):
        r = self.check(FakeServer(), "2028-01-01", "2028-01-05", 2)
        self.assertIn("error", r)

    def test_validation_runs_before_network(self):
        server = FakeServer()
        self.assertIn("error", self.check(server, "2026-12-01", "2026-12-05", 2))
        self.assertEqual(server.calls, [])

    def test_server_errors_are_reported_without_details(self):
        for status in (404, 500):
            with self.subTest(status=status):
                r = self.check(FakeServer(status=status), "2027-06-01", "2027-06-04", 2)
                self.assertIn("error", r)
                self.assertNotIn("api.example.com", r["error"])

    def test_network_failure(self):
        def boom(request):
            raise httpx.ConnectError("down")
        client = httpx.Client(transport=httpx.MockTransport(boom))
        b = OtelProjesiBackend("https://api.example.com", SLUG, client=client)
        with self.assertLogs("otel_backend", "ERROR"):
            r = b.check_reservation_status("2027-06-01", "2027-06-04", 2, today=TODAY)
        self.assertIn("error", r)

    def test_calendar_is_cached(self):
        now = [0.0]
        server = FakeServer()
        b = backend_for(server, clock=lambda: now[0])
        b.check_reservation_status("2027-06-01", "2027-06-04", 2, today=TODAY)
        b.check_reservation_status("2027-06-05", "2027-06-08", 2, today=TODAY)
        self.assertEqual(len(server.calls), 2)
        # Takvim 60 sn sonra yenilenir, villa bilgisi 10 dakika saklanır
        now[0] = 61
        b.check_reservation_status("2027-06-05", "2027-06-08", 2, today=TODAY)
        self.assertEqual(server.calls[2:], [f"/api/properties/{SLUG}/availability/"])
        now[0] = 601
        b.check_reservation_status("2027-06-05", "2027-06-08", 2, today=TODAY)
        self.assertEqual(len(server.calls), 5)


    def test_simultaneous_requests_share_one_fetch(self):
        server = FakeServer()
        original = server.handler

        def slow(request):
            time.sleep(0.05)
            return original(request)
        server.handler = slow
        b = backend_for(server)
        threads = [threading.Thread(target=b._load) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(server.calls), 2)

    def test_warm_up_runs_only_with_the_real_calendar(self):
        loaded = threading.Event()
        fake = mock.Mock(warm=mock.Mock(side_effect=lambda: loaded.set()))
        with mock.patch.object(availability_backend, "_backend", fake):
            availability_backend.warm_up()
            self.assertFalse(loaded.wait(0.05))
            with mock.patch.object(config, "AVAILABILITY_BACKEND", "otel"):
                availability_backend.warm_up()
                self.assertTrue(loaded.wait(2))


    def test_sleeping_server_gets_longer_only_in_the_background(self):
        seen = []

        def record(request):
            seen.append(request.extensions["timeout"]["read"])
            return original(request)
        server = FakeServer()
        original, server.handler = server.handler, record
        b = backend_for(server)
        b.warm()
        b._cache.clear()
        b._load()
        self.assertEqual(seen, [90.0, 90.0, b.timeout, b.timeout])


class _noop:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class BackendConfigTests(unittest.TestCase):
    def problems(self, **values):
        defaults = {"AVAILABILITY_BACKEND": "otel", "OTEL_API_BASE_URL": "https://api.example.com",
                    "OTEL_PROPERTY_SLUG": SLUG}
        defaults.update(values)
        with mock.patch.multiple(config, **defaults):
            return availability_backend.config_problems()

    def test_valid(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems(AVAILABILITY_BACKEND="mock", OTEL_API_BASE_URL=""), [])
        self.assertEqual(self.problems(OTEL_API_BASE_URL="http://localhost:8000"), [])

    def test_invalid(self):
        self.assertTrue(self.problems(OTEL_API_BASE_URL=""))
        self.assertTrue(self.problems(OTEL_API_BASE_URL="http://api.example.com"))
        self.assertTrue(self.problems(OTEL_PROPERTY_SLUG=""))
        self.assertTrue(self.problems(AVAILABILITY_BACKEND="redis"))


if __name__ == "__main__":
    unittest.main()
