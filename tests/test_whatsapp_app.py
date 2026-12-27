import hashlib
import hmac
import json
import threading
import time
import unittest

import httpx
from fastapi.testclient import TestClient

from session_manager import SessionManager
from whatsapp_app import MessageBatcher, Recipient, WhatsAppSender, WhatsAppSettings, create_app, split_text, to_whatsapp

SECRET = "app-secret"
SETTINGS = WhatsAppSettings(
    enabled=True, verify_token="verify-me", app_secret=SECRET,
    access_token="token", phone_number_id="123", batch_seconds=0,
)


class FakeAgent:
    def __init__(self, answer="cevap"):
        self.answer = answer
        self.calls = []

    def process_message(self, session, text):
        self.calls.append((session.session_id, text))
        return self.answer


class FakeSender:
    def __init__(self):
        self.sent = []
        self.read = []

    def send_text(self, to, text):
        self.sent.append((to.phone or to.user_id, text))

    def mark_read(self, message_id):
        self.read.append(message_id)


def text_message(msg_id="wamid.1", sender="905551112233", body="15-18 Temmuz 4 kişi müsait mi?"):
    return {"from": sender, "id": msg_id, "type": "text", "text": {"body": body}}


def owner_message(to="905551112233", **extra):
    """Yetkilinin telefondaki WhatsApp Business uygulamasından yazdığı mesaj."""
    echo = {"from": "902520000000", "to": to, "id": "wamid.echo", "type": "text", "text": {"body": "Merhaba, tesisten yazıyorum"}, **extra}
    return {"object": "whatsapp_business_account", "entry": [{"id": "x", "changes": [
        {"field": "smb_message_echoes", "value": {"messaging_product": "whatsapp", "message_echoes": [echo]}}]}]}


def payload(*messages, statuses=None):
    value = {"messaging_product": "whatsapp", "messages": list(messages)}
    if statuses:
        value = {"messaging_product": "whatsapp", "statuses": statuses}
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "x", "changes": [{"field": "messages", "value": value}]}]}


def signed(body: bytes, secret=SECRET):
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            "Content-Type": "application/json"}


class WhatsAppWebhookTests(unittest.TestCase):
    def setUp(self):
        self.make()

    def make(self, settings=SETTINGS):
        self.agent = FakeAgent()
        self.sender = FakeSender()
        self.sessions = SessionManager()
        self.client = TestClient(create_app(settings, agent=self.agent,
                                            session_manager=self.sessions, sender=self.sender))

    def post(self, data, headers=None):
        body = json.dumps(data).encode()
        return self.client.post("/whatsapp/webhook", content=body,
                                headers=headers if headers is not None else signed(body))

    def test_subscription_verification(self):
        ok = self.client.get("/whatsapp/webhook", params={
            "hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
        self.assertEqual((ok.status_code, ok.text), (200, "42"))
        bad = self.client.get("/whatsapp/webhook", params={
            "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "42"})
        self.assertEqual(bad.status_code, 403)

    def test_text_message_is_answered(self):
        r = self.post(payload(text_message()))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.agent.calls, [("wa:905551112233", "15-18 Temmuz 4 kişi müsait mi?")])
        self.assertEqual(self.sender.sent, [("905551112233", "cevap")])

    def test_bad_or_missing_signature_is_rejected(self):
        body = json.dumps(payload(text_message())).encode()
        for headers in ({}, signed(body, secret="baska"), {"X-Hub-Signature-256": "sha256=00"}):
            with self.subTest(headers=headers):
                r = self.client.post("/whatsapp/webhook", content=body, headers=headers)
                self.assertEqual(r.status_code, 401)
        self.assertEqual(self.agent.calls, [])
        self.assertEqual(self.sender.sent, [])

    def test_retried_message_is_handled_once(self):
        self.post(payload(text_message()))
        self.post(payload(text_message()))
        self.assertEqual(len(self.agent.calls), 1)

    def test_status_updates_are_ignored(self):
        r = self.post(payload(statuses=[{"id": "wamid.1", "status": "read"}]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.agent.calls, [])

    def test_non_text_gets_polite_notice_without_llm(self):
        self.post(payload({"from": "905551112233", "id": "wamid.2", "type": "audio", "audio": {"id": "a"}}))
        self.assertEqual(self.agent.calls, [])
        self.assertEqual(len(self.sender.sent), 1)
        self.assertIn("yazılı", self.sender.sent[0][1])

    def test_reactions_get_no_answer(self):
        self.post(payload({"from": "905551112233", "id": "wamid.3", "type": "reaction", "reaction": {"emoji": "👍"}}))
        self.assertEqual((self.agent.calls, self.sender.sent), ([], []))

    def test_guest_with_a_username_and_no_number_is_answered(self):
        self.post(payload({"from_user_id": "TR.13491208655302741918", "id": "wamid.4", "type": "text", "text": {"body": "merhaba"}}))
        self.assertEqual(self.agent.calls, [("wa:TR.13491208655302741918", "merhaba")])
        self.assertEqual(self.sender.sent, [("TR.13491208655302741918", "cevap")])

    def test_conversation_continues_when_the_number_appears_later(self):
        first = {"from_user_id": "TR.1", "id": "wamid.5", "type": "text", "text": {"body": "merhaba"}}
        self.post(payload(first))
        self.post(payload({**first, "id": "wamid.6", "from": "905551112233"}))
        self.assertEqual({s for s, _ in self.agent.calls}, {"wa:TR.1"})
        self.assertEqual(self.sessions.get_or_create_session("wa:TR.1").contact(), "+905551112233")

    def test_empty_answer_is_not_sent(self):
        self.agent.answer = ""
        self.post(payload(text_message()))
        self.assertEqual((len(self.agent.calls), self.sender.sent), (1, []))

    def test_assistant_stays_silent_after_the_owner_writes(self):
        self.post(payload(text_message("wamid.a")))
        self.post(owner_message())
        self.post(payload(text_message("wamid.b")))
        self.assertEqual(len(self.agent.calls), 1)
        self.post(payload(text_message("wamid.c", "905559998877")))      # diğer misafir etkilenmez
        self.assertEqual(len(self.agent.calls), 2)
        self.sessions.get_or_create_session("wa:905551112233").state["paused_until"] = time.time() - 1
        self.post(payload(text_message("wamid.d")))
        self.assertEqual(len(self.agent.calls), 3)

    def test_owner_message_finds_a_username_session_by_number(self):
        self.post(payload({**text_message("wamid.a"), "from_user_id": "TR.1"}))
        self.post(owner_message())
        self.post(payload({**text_message("wamid.b"), "from_user_id": "TR.1"}))
        self.assertEqual(len(self.agent.calls), 1)

    def test_owner_deleting_a_message_does_not_pause(self):
        self.post(owner_message(type="revoke"))
        self.post(payload(text_message()))
        self.assertEqual(len(self.agent.calls), 1)

    def test_malformed_payloads_are_ignored(self):
        for data in ([], {}, {"entry": ["x"]}, {"entry": [{"changes": [None, {"value": "x"}]}]}):
            with self.subTest(data=data):
                self.assertEqual(self.post(data).status_code, 200)
        self.assertEqual(self.agent.calls, [])

    def test_allowed_numbers_limit_replies(self):
        settings = WhatsAppSettings(**{**SETTINGS.__dict__, "allowed_numbers": frozenset({"905551112233"})})
        self.make(settings)
        self.post(payload(text_message("wamid.a", "905550000000"), text_message("wamid.b")))
        self.assertEqual([to for to, _ in self.sender.sent], ["905551112233"])

    def test_agent_failure_does_not_break_webhook(self):
        def boom(session, text):
            raise RuntimeError("down")
        self.agent.process_message = boom
        with self.assertLogs("whatsapp", "ERROR"):
            r = self.post(payload(text_message()))
        self.assertEqual(r.status_code, 200)

    def test_each_number_has_its_own_session(self):
        self.post(payload(text_message("wamid.a", "905550000001"), text_message("wamid.b", "905550000002")))
        self.assertEqual({s for s, _ in self.agent.calls}, {"wa:905550000001", "wa:905550000002"})


class BatcherTests(unittest.TestCase):
    def test_quick_messages_are_answered_once(self):
        done, seen = threading.Event(), []
        batcher = MessageBatcher(0.05, lambda key, items: (seen.append((key, items)), done.set()))
        for text in ("merhaba", "15-18 temmuz", "4 kişi"):
            batcher.add("a", text)
        self.assertTrue(done.wait(2))
        self.assertEqual(seen, [("a", ["merhaba", "15-18 temmuz", "4 kişi"])])

    def test_endless_typing_is_cut_at_max_wait(self):
        done, seen = threading.Event(), []
        batcher = MessageBatcher(30, lambda key, items: (seen.append(items), done.set()), max_wait=0.05)
        batcher.add("a", 1)
        batcher.add("a", 2)
        self.assertTrue(done.wait(2))
        self.assertEqual(seen, [[1, 2]])

    def test_pending_messages_are_answered_on_shutdown(self):
        seen = []
        batcher = MessageBatcher(30, lambda key, items: seen.append((key, items)))
        batcher.add("a", 1)
        batcher.add("b", 2)
        batcher.flush_all()
        self.assertEqual(seen, [("a", [1]), ("b", [2])])


class FormatTests(unittest.TestCase):
    def test_markdown_becomes_whatsapp_format(self):
        self.assertEqual(to_whatsapp("## Fiyat\n**24.000 TL** toplam\n\n\n\n[Harita](https://example.com/a)"),
                         "*Fiyat*\n*24.000 TL* toplam\n\nHarita: https://example.com/a")

    def test_long_text_is_split_without_losing_words(self):
        text = " ".join(f"kelime{i}" for i in range(2000))
        parts = split_text(text, 500)
        self.assertTrue(all(len(p) <= 500 for p in parts))
        self.assertEqual(" ".join(parts), text)
        self.assertEqual("".join(split_text("x" * 1200, 500)), "x" * 1200)
        self.assertEqual(split_text("kısa"), ["kısa"])


GUEST = Recipient(phone="905551112233")


class SenderTests(unittest.TestCase):
    def sender(self, handler, settings=SETTINGS):
        return WhatsAppSender(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))

    def test_sends_cloud_api_request(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})

        sender = self.sender(handler)
        sender.send_text(GUEST, "x" * 5000)
        self.assertEqual(seen[0].url.path, "/v23.0/123/messages")
        self.assertEqual(seen[0].headers["Authorization"], "Bearer token")
        bodies = [json.loads(r.content) for r in seen]
        self.assertEqual([len(b["text"]["body"]) for b in bodies], [4096, 904])
        self.assertEqual(bodies[0]["to"], "905551112233")

        sender.send_text(Recipient(user_id="TR.1"), "selam")
        body = json.loads(seen[-1].content)
        self.assertEqual(body["recipient"], "TR.1")
        self.assertNotIn("to", body)

        sender.mark_read("wamid.1")
        body = json.loads(seen[-1].content)
        self.assertEqual((body["status"], body["message_id"]), ("read", "wamid.1"))

    def test_mark_read_failure_is_harmless(self):
        def boom(request):
            raise httpx.ConnectError("down")
        with self.assertLogs("whatsapp", "WARNING"):
            self.sender(boom).mark_read("wamid.1")

    def test_dry_run_sends_nothing(self):
        def handler(request):
            raise AssertionError("dry run'da istek gitmemeli")
        settings = WhatsAppSettings(**{**SETTINGS.__dict__, "dry_run": True})
        sender = WhatsAppSender(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
        with self.assertLogs("whatsapp", "INFO"):
            sender.send_text(GUEST, "merhaba")

    def test_settings_problems(self):
        self.assertTrue(WhatsAppSettings().problems())
        self.assertEqual(SETTINGS.problems(), [])
        missing = WhatsAppSettings(enabled=True, verify_token="v", app_secret="s")
        self.assertEqual(len(missing.problems()), 2)
        dry = WhatsAppSettings(enabled=True, verify_token="v", app_secret="s", dry_run=True)
        self.assertEqual(dry.problems(), [])


if __name__ == "__main__":
    unittest.main()
