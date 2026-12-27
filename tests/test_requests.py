"""Rezervasyon talebi, yetkiliye devir ve bildirim."""
import json
import os
import tempfile
import unittest
from unittest import mock

import httpx

import config
import notifier
from ops_store import BOOKING, HANDOFF, OpsStore
from session_manager import ChatSession
from tests.helpers import Clock, make_agent, script, use_calendar

STAY = {"start_date": "2027-04-01", "end_date": "2027-04-05", "guest_count": 4}
BOOK = ("create_booking_request", {**STAY, "guest_name": "Ayşe Yılmaz"})


def guest(name="wa:905551112233", phone="905551112233"):
    s = ChatSession(name)
    s.state["notice_sent"] = True
    if phone:
        s.state["phone"] = phone
    return s


class BookingRequestTests(unittest.TestCase):
    def setUp(self):
        use_calendar(self)

    def result(self, agent):
        return json.loads([m for m in agent.client.requests[-1] if m["role"] == "tool"][-1]["content"])

    def test_request_is_saved_with_the_calendar_price(self):
        a = make_agent(script(("check_reservation_status", STAY), "Müsait. Adınız nedir?",
                              BOOK, "Talebinizi yetkiliye ilettim, onay bekleniyor."))
        s = guest()
        a.process_message(s, "1-5 Nisan 4 kişi")
        text = a.process_message(s, "Tamam yapalım, Ayşe Yılmaz")
        self.assertIn("onay bekleniyor", text)
        self.assertIn("toplam 24.000 TL", text)
        self.assertEqual(len(a.notifier.sent), 1)
        r = a.store.list_requests()[0]
        self.assertEqual((r["kind"], r["status"], r["guest_name"], r["contact"], r["total_price"], r["guest_count"]),
                         (BOOKING, "new", "Ayşe Yılmaz", "+905551112233", 24000, 4))

    def test_invented_name_is_rejected(self):
        a = make_agent(script(BOOK, "Adınızı yazar mısınız?"))
        a.process_message(guest(), "rezervasyon yapalım 1-5 nisan 4 kişi")
        self.assertIn("adını", self.result(a)["error"])
        self.assertEqual(a.store.list_requests(), [])

    def test_web_guest_must_leave_a_contact(self):
        call = ("create_booking_request", {**BOOK[1], "phone": "0555 111 22 33"})
        a = make_agent(script(call, "Telefonunuz?", call, "Talebiniz iletildi."))
        s = guest("web-1", phone=None)
        a.process_message(s, "Ben Ayşe Yılmaz, 1-5 nisan 4 kişi ayırtmak istiyorum")
        self.assertIn("telefonunu", self.result(a)["error"])      # numarayı misafir yazmadı
        a.process_message(s, "0555 111 22 33")
        self.assertEqual(a.store.list_requests()[0]["contact"], "0555 111 22 33")

    def test_busy_dates_cannot_be_requested(self):
        a = make_agent(script(("create_booking_request", {"start_date": "2027-08-03", "end_date": "2027-08-08",
                                                          "guest_count": 4, "guest_name": "Ayşe"}), "Maalesef dolu."))
        a.process_message(guest(), "Ayşe ben, 3-8 ağustos 4 kişi ayır")
        self.assertIn("Talep açılmadı", self.result(a)["error"])
        self.assertTrue(self.result(a)["alternatives"])
        self.assertEqual(a.store.list_requests(), [])

    def test_changed_dates_update_the_same_request(self):
        later = ("create_booking_request", {**BOOK[1], "end_date": "2027-04-06"})
        a = make_agent(script(BOOK, "Talebiniz iletildi.", later, "Güncelledim, onay bekleniyor.", later, "Aynen duruyor."))
        s = guest()
        for message in ("Ben Ayşe, 1-5 nisan 4 kişi", "bir gün uzatalım", "tamam mı?"):
            a.process_message(s, message)
        requests = a.store.list_requests()
        self.assertEqual([(r["end_date"], r["total_price"]) for r in requests], [("2027-04-06", 30000)])
        self.assertEqual(len(a.notifier.sent), 2)        # değişmeyen talep yeniden bildirilmez

    def test_second_guest_is_told_about_a_pending_request(self):
        a = make_agent(script(BOOK, "Talebiniz iletildi.", ("check_reservation_status", STAY), "Müsait ama başka talep var."))
        a.process_message(guest(), "Ben Ayşe, 1-5 nisan 4 kişi")
        a.process_message(guest("wa:905559998877", "905559998877"), "1-5 nisan 4 kişi")
        self.assertIn("başka bir talep", self.result(a)["note"])
        self.assertNotIn("Ayşe", json.dumps(a.client.requests[-1], ensure_ascii=False))   # başkasının bilgisi sızmaz

    def test_cancellation_goes_to_staff(self):
        a = make_agent(script(("notify_staff", {"reason": "cancel_or_change", "note": "Nisan rezervasyonunu iptal etmek istiyor"}),
                              "İptal isteğinizi yetkiliye ilettim."))
        a.process_message(guest(), "rezervasyonumu iptal edin")
        self.assertEqual([(r["reason"], r["contact"]) for r in a.notifier.sent], [("cancel_or_change", "+905551112233")])

    def test_unknown_reason_becomes_a_question(self):
        a = make_agent(script(("notify_staff", {"reason": "refund_now", "note": "x" * 1000}), "İlettim."))
        a.process_message(guest(), "paramı iade et")
        self.assertEqual(a.notifier.sent[0]["reason"], "question")
        self.assertEqual(len(a.notifier.sent[0]["note"]), 300)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = OpsStore(clock=self.clock, retention_days=30)

    def test_open_topic_is_repeated_after_six_hours(self):
        first = self.store.save_request("s", HANDOFF, reason="system_error")
        self.assertTrue(first["changed"])
        self.assertFalse(self.store.save_request("s", HANDOFF, reason="system_error")["changed"])
        self.clock.now += 7 * 3600
        again = self.store.save_request("s", HANDOFF, reason="system_error")
        self.assertEqual((again["id"], again["changed"]), (first["id"], True))

    def test_closed_request_opens_a_new_one(self):
        first = self.store.save_request("s", BOOKING, start_date="2027-04-01", end_date="2027-04-05")
        self.assertTrue(self.store.set_status(first["id"], "done"))
        self.assertNotEqual(self.store.save_request("s", BOOKING, start_date="2027-05-01", end_date="2027-05-05")["id"], first["id"])
        self.assertFalse(self.store.set_status(999, "done"))
        with self.assertRaises(ValueError):
            self.store.set_status(first["id"], "onaylandı")

    def test_stats_show_what_the_assistant_brought_in(self):
        for guest in ("a", "a", "b"):
            self.store.add_message(guest)
        won = self.store.save_request("a", BOOKING, start_date="2027-04-01", end_date="2027-04-05", total_price=24000)
        self.store.save_request("b", BOOKING, start_date="2027-05-01", end_date="2027-05-05", total_price=30000)
        self.store.set_status(won["id"], "confirmed")
        stats = self.store.stats()
        self.assertEqual((stats["guests"], stats["messages"]), (2, 3))
        self.assertEqual({r["status"]: r["total_price"] for r in stats["requests"]}, {"confirmed": 24000, "new": 30000})
        self.assertEqual(self.store.competing_requests("c", "2027-04-01", "2027-04-05"), 0)   # kapanmış talep yarışmaz

    def test_message_counts_are_deleted_with_the_guest_and_after_the_retention_period(self):
        now = [1_800_000_000.0]
        store = OpsStore(retention_days=180, clock=lambda: now[0])
        store.add_message("a")
        store.add_message("b")
        store.delete_session_requests("a")
        self.assertEqual(store.stats()["guests"], 1)
        now[0] += 181 * 86400
        store.add_message("c")
        self.assertEqual(store.stats(days=365)["guests"], 1)   # b'nin kaydı silindi, yalnız c kaldı

    def test_competing_requests_only_overlapping_recent_and_open(self):
        self.store.save_request("a", BOOKING, start_date="2027-04-01", end_date="2027-04-05")
        count = self.store.competing_requests
        self.assertEqual(count("b", "2027-04-04", "2027-04-08"), 1)
        self.assertEqual(count("b", "2027-04-05", "2027-04-08"), 0)      # çıkış günü çakışmaz
        self.assertEqual(count("a", "2027-04-01", "2027-04-05"), 0)      # kendi talebi
        self.clock.now += 49 * 3600
        self.assertEqual(count("b", "2027-04-04", "2027-04-08"), 0)

    def test_old_requests_are_deleted(self):
        self.store.save_request("a", BOOKING, guest_name="Ayşe")
        self.clock.now += 31 * 86400
        self.store.save_request("b", BOOKING, guest_name="Ali")
        self.assertEqual([r["guest_name"] for r in self.store.list_requests()], ["Ali"])

    def test_shared_file_and_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x", "ops.db")
            one, two = OpsStore(path), OpsStore(path)
            one.save_request("a", BOOKING, guest_name="Ayşe")
            self.assertEqual(two.list_requests("new")[0]["guest_name"], "Ayşe")
            self.assertEqual(two.list_requests("done"), [])
            self.assertEqual(two.delete_session_requests("a"), 1)
            one.close()
            two.close()

    def test_unknown_column_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.save_request("a", BOOKING, **{"id=1; --": 1})


class NotifierTests(unittest.TestCase):
    REQUEST = {"id": 7, "session_id": "wa:905551112233", "kind": "booking", "reason": "", "guest_name": "Ayşe",
               "contact": "+905551112233", "language": "tr", "start_date": "2027-04-01", "end_date": "2027-04-05",
               "guest_count": 4, "total_price": 24000.0, "note": "", "changed": True, "notified": 0}

    def deliver(self, handler, **settings):
        seen = []

        def capture(request):
            seen.append(request)
            return handler(request)
        store = mock.Mock()
        n = notifier.OwnerNotifier(store, client=httpx.Client(transport=httpx.MockTransport(capture)), run=lambda job: job())
        with mock.patch.multiple(config, **settings):
            n.notify(self.REQUEST)
        return seen, store

    def test_telegram(self):
        seen, store = self.deliver(lambda r: httpx.Response(200, json={"ok": True}), OWNER_NOTIFY="telegram",
                                   OWNER_TELEGRAM_BOT_TOKEN="1:abc", OWNER_TELEGRAM_CHAT_ID="42")
        body = json.loads(seen[0].content)
        self.assertEqual((seen[0].url.host, body["chat_id"]), ("api.telegram.org", "42"))
        for part in ("talebi #7", "2027-04-01 – 2027-04-05", "24.000 TL", "Ayşe", "+905551112233"):
            self.assertIn(part, body["text"])
        store.mark_notified.assert_called_once_with(7)

    def test_webhook(self):
        seen, _ = self.deliver(lambda r: httpx.Response(204), OWNER_NOTIFY="webhook", OWNER_WEBHOOK_URL="https://example.com/h")
        body = json.loads(seen[0].content)
        self.assertEqual(body["request"]["guest_name"], "Ayşe")
        self.assertNotIn("session_id", body["request"])

    def test_failures_are_logged_without_the_token(self):
        def boom(request):
            raise httpx.ConnectError("https://api.telegram.org/bot1:abc/ failed")
        for handler in (boom, lambda r: httpx.Response(500)):
            with self.assertLogs("notifier", "ERROR") as logs:
                _, store = self.deliver(handler, OWNER_NOTIFY="telegram", OWNER_TELEGRAM_BOT_TOKEN="1:abc",
                                        OWNER_TELEGRAM_CHAT_ID="42")
            self.assertNotIn("1:abc", "".join(logs.output))
            store.mark_notified.assert_not_called()

    def test_log_mode_sends_nothing(self):
        with self.assertLogs("notifier", "WARNING"):
            seen, store = self.deliver(lambda r: self.fail("istek gitmemeli"), OWNER_NOTIFY="log")
        self.assertEqual(seen, [])
        store.mark_notified.assert_not_called()

    def test_config_problems(self):
        for settings, ok in (({"OWNER_NOTIFY": "log"}, True), ({"OWNER_NOTIFY": "sms"}, False),
                             ({"OWNER_NOTIFY": "telegram", "OWNER_TELEGRAM_BOT_TOKEN": ""}, False),
                             ({"OWNER_NOTIFY": "webhook", "OWNER_WEBHOOK_URL": "http://example.com"}, False),
                             ({"OWNER_NOTIFY": "webhook", "OWNER_WEBHOOK_URL": "https://example.com"}, True)):
            with self.subTest(settings=settings), mock.patch.multiple(config, **settings):
                self.assertEqual(notifier.config_problems() == [], ok)


if __name__ == "__main__":
    unittest.main()
