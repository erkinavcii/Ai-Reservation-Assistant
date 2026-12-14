import hashlib
import hmac
import json
import unittest

import httpx
from fastapi.testclient import TestClient

from session_manager import SessionManager
from whatsapp_app import WhatsAppSender, WhatsAppSettings, create_app, mask_number

SECRET = "app-secret"
SETTINGS = WhatsAppSettings(
    enabled=True, verify_token="verify-me", app_secret=SECRET,
    access_token="token", phone_number_id="123",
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

    def send_text(self, to, text):
        self.sent.append((to, text))


def text_message(msg_id="wamid.1", sender="905551112233", body="15-18 Temmuz 4 kişi müsait mi?"):
    return {"from": sender, "id": msg_id, "type": "text", "text": {"body": body}}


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


class SenderTests(unittest.TestCase):
    def test_sends_cloud_api_request(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})

        sender = WhatsAppSender(SETTINGS, client=httpx.Client(transport=httpx.MockTransport(handler)))
        sender.send_text("905551112233", "x" * 5000)
        req = seen[0]
        self.assertEqual(req.url.path, "/v23.0/123/messages")
        self.assertEqual(req.headers["Authorization"], "Bearer token")
        body = json.loads(req.content)
        self.assertEqual(body["to"], "905551112233")
        self.assertEqual(len(body["text"]["body"]), 4096)

    def test_dry_run_sends_nothing(self):
        def handler(request):
            raise AssertionError("dry run'da istek gitmemeli")
        settings = WhatsAppSettings(**{**SETTINGS.__dict__, "dry_run": True})
        sender = WhatsAppSender(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
        with self.assertLogs("whatsapp", "INFO"):
            sender.send_text("905551112233", "merhaba")

    def test_settings_problems(self):
        self.assertTrue(WhatsAppSettings().problems())
        self.assertEqual(SETTINGS.problems(), [])
        missing = WhatsAppSettings(enabled=True, verify_token="v", app_secret="s")
        self.assertEqual(len(missing.problems()), 2)
        dry = WhatsAppSettings(enabled=True, verify_token="v", app_secret="s", dry_run=True)
        self.assertEqual(dry.problems(), [])

    def test_mask_number(self):
        self.assertEqual(mask_number("+90 555 111 2233"), "***2233")


if __name__ == "__main__":
    unittest.main()
