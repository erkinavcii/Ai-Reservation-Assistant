"""Taleplerin otel-projesi paneline yazılması ve panel kararının okunması."""
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import httpx

import availability_backend
import config
import panel_sync
from notifier import format_request
from ops_store import BOOKING, OpsStore
from panel_sync import PanelSync
from prompts import request_status
from reply_guard import find_problems
from tests.helpers import NOW, Clock, FakeNotifier, make_agent, script, use_calendar
from tests.test_otel_backend import FakeServer, backend_for, blocked_range, make_calendar
from tests.test_requests import BOOK, guest

KEY = "k" * 40
PROBLEM = "Rezervasyonunuz onaylandı, görüşmek üzere!"


class FakePanel:
    """otel-projesi'nin assistant_api.py ucu gibi davranır."""

    def __init__(self):
        self.bookings = {}
        self.posts = []
        self.gets = 0
        self.down = False
        self.status = None      # sabit bir hata kodu
        self.price = None
        self.hold_hours = 0     # panelde "tarihleri hemen kapat" açıksa onay süresi
        self.refuse = False

    def handler(self, request):
        if self.down:
            raise httpx.ConnectTimeout("uyuyor", request=request)
        if request.headers["X-Assistant-Key"] != KEY:
            return httpx.Response(403, json={})
        if self.status:
            return httpx.Response(self.status, json={"check_in_date": ["Bu tarihlerde bu villa maalesef dolu."]})
        if request.method == "GET":
            self.gets += 1
            return httpx.Response(200, json=[self.bookings[r] for r in request.url.params.get_list("ref")
                                             if r in self.bookings])
        body = json.loads(request.content)
        self.posts.append(body)
        if self.refuse:
            return httpx.Response(400, json={"check_in_date": ["Bu tarihlerde bu villa maalesef dolu."]})
        existing = self.bookings.get(body["ref"])
        if existing and existing["status"] != "pending":
            return httpx.Response(409, json=existing)
        self.bookings[body["ref"]] = {
            "ref": body["ref"], "id": existing["id"] if existing else len(self.bookings) + 1, "status": "pending",
            "check_in_date": body["check_in_date"], "check_out_date": body["check_out_date"],
            "total_price": str(self.price or body["quoted_price"]),
            "hold_until": (datetime.fromtimestamp(NOW, timezone.utc) + timedelta(hours=self.hold_hours)).isoformat()
                          if self.hold_hours else None}
        return httpx.Response(200 if existing else 201, json=self.bookings[body["ref"]])

    def decide(self, status):
        for booking in self.bookings.values():
            booking["status"] = status


class PanelTestCase(unittest.TestCase):
    def setUp(self):
        use_calendar(self)
        self.panel = FakePanel()
        self.clock = Clock()

    def sync(self, store, notifier=None, key=KEY):
        return PanelSync(store, notifier or FakeNotifier(), "https://panel.example.com/", "deniz-villa", key,
                         client=httpx.Client(transport=httpx.MockTransport(self.panel.handler)),
                         clock=self.clock, run=lambda job: job())

    def agent(self, *steps):
        a = make_agent(script(*steps), clock=self.clock)
        a.panel = self.sync(a.store, a.notifier)
        return a

    def booked(self, *steps, message="Ben Ayşe Yılmaz, 1-5 nisan 4 kişi ayırın"):
        a, s = self.agent(BOOK, "Talebinizi ilettim, onay bekleniyor.", *steps), guest()
        a.process_message(s, message)
        return a, s

    def say(self, agent, session, text):
        self.clock.now += 120
        return agent.process_message(session, text)


class WritingTests(PanelTestCase):
    def test_request_reaches_the_panel_with_what_the_owner_needs(self):
        a, _ = self.booked()
        body = self.panel.posts[0]
        self.assertEqual({k: body[k] for k in ("property", "guest_name", "guest_phone", "guest_email", "check_in_date",
                                               "check_out_date", "guests_count", "quoted_price")},
                         {"property": "deniz-villa", "guest_name": "Ayşe Yılmaz", "guest_phone": "+905551112233",
                          "guest_email": "", "check_in_date": "2027-04-01", "check_out_date": "2027-04-05",
                          "guests_count": 4, "quoted_price": 24000})
        saved = a.store.list_requests()[0]
        self.assertEqual((saved["panel_status"], saved["panel_id"], saved["status"]), ("pending", 1, "new"))

    def test_email_contact_goes_to_the_email_field(self):
        store = OpsStore(clock=self.clock)
        store.save_request("web", BOOKING, guest_name="Ann", contact="ann@example.com", total_price=1.0,
                           start_date="2027-04-01", end_date="2027-04-05", guest_count=2)
        self.sync(store).send_waiting()
        self.assertEqual((self.panel.posts[0]["guest_email"], self.panel.posts[0]["guest_phone"]), ("ann@example.com", ""))

    def test_changed_dates_update_the_same_panel_record(self):
        a, s = self.booked(("create_booking_request", {**BOOK[1], "end_date": "2027-04-06"}), "Güncelledim, onay bekleniyor.")
        self.say(a, s, "bir gün uzatalım")
        self.assertEqual(len(self.panel.bookings), 1)
        self.assertEqual([p["check_out_date"] for p in self.panel.posts], ["2027-04-05", "2027-04-06"])

    def test_sleeping_panel_does_not_lose_the_request(self):
        self.panel.down = True
        with self.assertLogs("panel_sync", "WARNING"):
            a, _ = self.booked()
        self.assertEqual(a.store.list_requests()[0]["panel_status"], "")
        self.panel.down = False
        a.panel.sync_once()
        a.panel.sync_once()
        self.assertEqual(len(self.panel.posts), 1)
        self.assertEqual(a.store.list_requests()[0]["panel_status"], "pending")

    def test_wrong_key_keeps_the_request_waiting(self):
        store = OpsStore(clock=self.clock)
        store.save_request("a", BOOKING, start_date="2027-04-01", end_date="2027-04-05", guest_count=2,
                           contact="+905551112233", guest_name="A", total_price=1.0)
        with self.assertLogs("panel_sync", "ERROR"):
            self.sync(store, key="x" * 40).send_waiting()
        self.assertEqual(len(store.unsent_to_panel("2026-12-27")), 1)

    def test_owner_hears_when_a_late_request_is_refused(self):
        """Panel uyurken misafire "iletildi" dendi; sonra panel kabul etmezse yetkili bilmeli."""
        self.panel.down = True
        with self.assertLogs("panel_sync", "WARNING"):
            a, _ = self.booked()
        self.panel.down, self.panel.refuse = False, True
        with self.assertLogs("panel_sync", "WARNING"):
            a.panel.sync_once()
        self.assertEqual(len(a.notifier.sent), 2)
        self.assertIn("Panele yazılamadı, elle ekleyin: Bu tarihlerde bu villa", format_request(a.notifier.sent[-1]))
        a.panel.sync_once()
        self.assertEqual(len(a.notifier.sent), 2)       # aynı talep tekrar tekrar bildirilmez

    def test_past_stays_are_not_sent(self):
        store = OpsStore(clock=self.clock)
        store.save_request("a", BOOKING, start_date="2026-12-01", end_date="2026-12-05", guest_name="A")
        self.sync(store).send_waiting()
        self.assertEqual(self.panel.posts, [])

    def test_change_after_the_decision_becomes_a_new_request(self):
        a, s = self.booked()
        self.panel.decide("confirmed")
        # Karar henüz okunmadan misafirin değişikliği gitti
        a.store.save_request(s.session_id, BOOKING, end_date="2027-04-06")
        a.panel.send_waiting()
        self.assertEqual([b["status"] for b in self.panel.bookings.values()], ["confirmed", "pending"])
        self.assertIn("Önceki talebi panelde #1", self.panel.posts[-1]["note"])

    def test_resending_a_decided_request_only_reads_the_decision(self):
        a, _ = self.booked()
        self.panel.decide("rejected")
        a.store._conn.execute("UPDATE requests SET panel_status=''")     # yanıt gelmeden süreç kapanmış
        a.panel.send_waiting()
        self.assertEqual(len(self.panel.bookings), 1)
        self.assertEqual(a.store.list_requests()[0]["status"], "done")

    def test_panel_price_wins(self):
        self.panel.price = 25000
        a, _ = self.booked()
        self.assertEqual(a.store.list_requests()[0]["total_price"], 25000)


class HeldDatesTests(PanelTestCase):
    """Panelde "Asistanın aldığı tarihleri hemen kapat" açıkken."""

    def result(self, agent):
        return json.loads([m for m in agent.client.requests[-1] if m["role"] == "tool"][-1]["content"])

    def test_guest_is_told_the_dates_are_held_only_when_they_are(self):
        held = "Tarihleri sizin için ayırdım, yetkili onaylayacak."
        self.panel.hold_hours = 24
        a, s = self.agent(BOOK, held), guest()
        self.assertIn("ayırdım", a.process_message(s, "Ben Ayşe Yılmaz, 1-5 nisan 4 kişi ayırın"))
        self.assertIn("28.12 12:00 saatine kadar misafir için ayrıldı", self.result(a)["status"])
        self.assertIn("28.12.2026 12:00 saatine kadar kapalı", format_request(a.notifier.sent[0]))

        self.panel = FakePanel()                    # anahtar kapalı
        a, s = self.agent(BOOK, held, "Talebiniz onay bekliyor."), guest()
        with self.assertLogs("agent", "WARNING"):
            self.assertNotIn("ayırdım", a.process_message(s, "Ben Ayşe Yılmaz, 1-5 nisan 4 kişi ayırın"))
        self.assertIn("Yer ayrılmadı", self.result(a)["status"])

    def test_prompt_follows_the_holding_period(self):
        self.panel.hold_hours = 24
        a, s = self.booked("Bekliyor.", "Bekliyor.")
        self.say(a, s, "durum?")
        self.assertIn("geceler 28.12 12:00 saatine kadar misafir için ayrıldı", a.client.requests[-1][0]["content"])
        self.clock.now += 25 * 3600
        self.panel.bookings[next(iter(self.panel.bookings))]["hold_until"] = None
        self.say(a, s, "durum?")
        self.assertIn("yer ayrılmış değil", a.client.requests[-1][0]["content"])

    def test_dates_taken_a_moment_ago(self):
        self.panel.refuse = True
        a, s = self.agent(BOOK, "Maalesef az önce doldu, başka tarih bakalım mı?"), guest()
        with self.assertLogs("panel_sync", "WARNING"):
            a.process_message(s, "Ben Ayşe Yılmaz, 1-5 nisan 4 kişi ayırın")
        self.assertIn("Talep açılmadı: Bu tarihlerde bu villa maalesef dolu.", self.result(a)["error"])
        self.assertEqual((a.store.list_requests(), a.notifier.sent), ([], []))

    def test_refused_change_keeps_the_earlier_request(self):
        a, s = self.booked(("create_booking_request", {**BOOK[1], "end_date": "2027-04-06"}), "O gün dolu.")
        before = a.store.list_requests()
        self.panel.refuse = True
        with self.assertLogs("panel_sync", "WARNING"):
            self.say(a, s, "bir gün uzatalım")
        self.assertIn("önceki talebi aynen duruyor", self.result(a)["error"])
        self.assertEqual(a.store.list_requests(), before)
        self.assertEqual(len(a.notifier.sent), 1)

    def test_guest_can_extend_over_their_own_held_nights(self):
        """Takvim kendi gecelerini dolu gösterse de misafir uzatabilmeli; başkası alamamalı."""
        server = FakeServer(make_calendar(blocked=blocked_range("2027-04-01", "2027-04-05")))
        backend = backend_for(server)
        backend._today = lambda: date(2026, 12, 27)
        own = (date(2027, 4, 1), date(2027, 4, 5))
        ask = ("2027-04-01", "2027-04-06", 4)
        self.assertFalse(backend.check_reservation_status(*ask)["is_available"])
        mine = backend.check_reservation_status(*ask, own_stay=own)
        self.assertEqual((mine["is_available"], mine["total_price"]), (True, 25000))

        use_calendar(self, backend)
        self.panel.hold_hours = 24
        later = ("create_booking_request", {**BOOK[1], "end_date": "2027-04-06"})
        a, s = self.agent(later, "Uzattım, onay bekleniyor."), guest()
        a.store.save_request(s.session_id, BOOKING, guest_name="Ayşe Yılmaz", contact="+905551112233", guest_count=4,
                             start_date="2027-04-01", end_date="2027-04-05", total_price=20000)
        a.panel.send_waiting()
        self.say(a, s, "Ayşe ben, 6 nisana kadar uzatalım, 4 kişi")
        self.assertEqual([p["check_out_date"] for p in self.panel.posts], ["2027-04-05", "2027-04-06"])

    def test_new_hold_clears_the_cached_calendar(self):
        backend = backend_for(FakeServer())
        backend.calendar()
        with mock.patch.object(availability_backend, "_backend", backend):
            availability_backend.forget_calendar()
        backend.calendar()
        self.assertEqual(len(backend._client._transport.handler.__self__.calls), 2)


class DecisionTests(PanelTestCase):
    def prompt(self, agent):
        return agent.client.requests[-1][0]["content"]

    def test_guest_hears_that_the_owner_confirmed(self):
        a, s = self.booked("Rezervasyonunuz onaylandı. 1-5 Nisan, toplam 24.000 TL.")
        self.panel.decide("confirmed")
        self.clock.now += 24 * 3600          # söylenen fiyatın geçerliliği doldu
        text = self.say(a, s, "Onaylandı mı?")
        self.assertIn("onaylandı", text)
        self.assertIn("Durum: yetkili onayladı", self.prompt(a))
        self.assertEqual(a.store.stats()["requests"][0]["status"], "confirmed")

    def test_unconfirmed_request_cannot_be_called_confirmed(self):
        a, s = self.booked(PROBLEM, PROBLEM)
        with self.assertLogs("agent", "WARNING"):
            text = self.say(a, s, "Onaylandı mı?")
        self.assertNotIn("onaylandı", text)

    def test_old_confirmation_does_not_cover_a_new_request(self):
        later = ("create_booking_request", {**BOOK[1], "start_date": "2027-05-01", "end_date": "2027-05-05"})
        a, s = self.booked(later, PROBLEM, "Yeni talebiniz onay bekliyor.")
        self.panel.decide("confirmed")
        with self.assertLogs("agent", "WARNING"):
            text = self.say(a, s, "1-5 mayıs için de ayırın")
        self.assertIn("onay bekliyor", text)
        self.assertEqual([r["status"] for r in a.store.list_requests()], ["new", "confirmed"])

    def test_rejected_and_cancelled_are_told_apart(self):
        for decision, expected in (("rejected", "onaylamadı"), ("cancelled", "iptal edildi")):
            with self.subTest(decision):
                self.panel = FakePanel()
                a, s = self.booked("Maalesef.")
                self.panel.decide(decision)
                self.say(a, s, "Ne oldu?")
                self.assertIn(expected, self.prompt(a))
                self.assertEqual(a.store.list_requests()[0]["status"], "done")

    def test_status_is_not_asked_on_every_message(self):
        a, s = self.booked("Bekliyor.", "Bekliyor.")
        self.say(a, s, "durum?")
        a.process_message(s, "peki?")
        self.assertEqual(self.panel.gets, 1)

    def test_conversation_goes_on_when_the_panel_is_down(self):
        a, s = self.booked("Talebiniz onay bekliyor.")
        self.panel.down = True
        with self.assertLogs("panel_sync", "WARNING"):
            self.assertIn("onay bekliyor", self.say(a, s, "Onaylandı mı?"))

    def test_decision_taken_back_and_deleted_record(self):
        a, _ = self.booked()
        for status, local in (("confirmed", "confirmed"), ("pending", "new"), ("confirmed", "confirmed")):
            self.panel.decide(status)
            a.panel.sync_once()
            self.assertEqual(a.store.list_requests()[0]["status"], local)
        self.panel.bookings.clear()
        a.panel.sync_once()
        saved = a.store.list_requests()[0]
        self.assertEqual((saved["status"], request_status(saved, self.clock())), ("done", "closed"))

    def test_past_stay_is_not_in_the_prompt(self):
        saved = {"end_date": "2026-12-01", "panel_status": "confirmed", "panel_hold_until": "", "status": "confirmed"}
        self.assertEqual(request_status(saved, NOW), "")
        self.assertEqual(request_status(None, NOW), "")


class GuardTests(unittest.TestCase):
    def test_only_the_real_decision_can_be_told(self):
        for text, status, ok in (
            ("Rezervasyonunuz onaylandı.", "confirmed", True),
            ("Rezervasyonunuz onaylandı.", "pending", False),
            ("Rezervasyonunuz onaylandı.", "cancelled", False),
            ("Your booking is confirmed!", "confirmed", True),
            ("Ваше бронирование подтверждено.", "confirmed", True),
            ("Rezervasyonunuz iptal edildi.", "cancelled", True),
            ("Rezervasyonunuz iptal edildi.", "confirmed", False),
            ("Rezervasyonunuz onaylandı. Ödemeniz alındı.", "confirmed", False),
            ("Your payment is confirmed.", "confirmed", False),
            ("Bu tarihleri sizin için ayırdım.", "held", True),
            ("Bu tarihleri sizin için ayırdım.", "pending", False),
            ("Tarihleriniz ayrıldı.", "", False),
            ("Müsait ama yer ayrılmış değil.", "pending", True),
            ("The dates are held for you until tomorrow.", "held", True),
            ("I've reserved the villa for you.", "pending", False),
            ("The villa is not reserved for you yet.", "pending", True),
            ("Я забронировал эти даты для вас.", "pending", False),
            ("Rezervasyonunuz onaylandı.", "held", False),
        ):
            with self.subTest(text=text, status=status):
                self.assertEqual(find_problems(text, [], request_status=status) == [], ok)


class SettingsTests(unittest.TestCase):
    def test_problems_and_when_it_is_on(self):
        for backend, key, problem_count, on in (("otel", KEY, 0, True), ("otel", "", 0, False),
                                                ("otel", "kisa", 1, False), ("mock", KEY, 1, False)):
            with self.subTest(backend=backend, key=key), mock.patch.multiple(
                    config, AVAILABILITY_BACKEND=backend, OTEL_ASSISTANT_KEY=key,
                    OTEL_API_BASE_URL="https://panel.example.com", OTEL_PROPERTY_SLUG="deniz-villa"):
                self.assertEqual(len(panel_sync.config_problems()), problem_count)
                self.assertEqual(panel_sync.create_panel_sync(OpsStore(), FakeNotifier()) is not None, on)

    def test_agent_alone_never_writes_to_the_panel(self):
        """evaluate.py ve terminal denemesi, canlı ayarlar doluyken de panele yazmamalı."""
        with mock.patch.multiple(config, AVAILABILITY_BACKEND="otel", OTEL_ASSISTANT_KEY=KEY,
                                 OTEL_API_BASE_URL="https://panel.example.com", OTEL_PROPERTY_SLUG="deniz-villa"):
            self.assertIsNone(make_agent(script()).panel)

    def test_old_database_gets_the_new_columns(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "ops.db")
            old = OpsStore(path)
            for column in ("panel_ref", "panel_id", "panel_status"):
                old._conn.execute(f"ALTER TABLE requests DROP COLUMN {column}")
            old._conn.execute("INSERT INTO requests (created_at, updated_at, session_id, kind, guest_name) "
                              "VALUES (1, 1, 'a', 'booking', 'Ayşe')")
            old.close()
            store = OpsStore(path)
            self.assertEqual(store.list_requests()[0]["panel_status"], "")
            self.assertEqual(store.unsent_to_panel("2026-12-27"), [])
            store.close()


if __name__ == "__main__":
    unittest.main()
