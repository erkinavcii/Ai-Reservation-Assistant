import unittest
from unittest import mock

from fastapi.testclient import TestClient

import config
import main

BODY = {"session_id": "905551112233", "message": "merhaba"}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        patches = [
            mock.patch.object(config, "API_AUTH_TOKEN", "test-token"),
            mock.patch.object(config, "ALLOW_NO_AUTH", False),
            mock.patch.object(main.agent, "process_message", return_value="cevap"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_health_is_open(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_chat_requires_key(self):
        self.assertEqual(self.client.post("/chat", json=BODY).status_code, 401)
        self.assertEqual(self.client.post("/chat", json=BODY, headers={"X-API-Key": "wrong"}).status_code, 401)

    def test_chat_with_key(self):
        r = self.client.post("/chat", json=BODY, headers={"X-API-Key": "test-token"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["response"], "cevap")

    def test_clear_requires_key(self):
        self.assertEqual(self.client.post("/session/clear", json={"session_id": "x"}).status_code, 401)
        r = self.client.post("/session/clear", json={"session_id": "x"}, headers={"X-API-Key": "test-token"})
        self.assertEqual(r.status_code, 200)

    def test_no_token_configured_rejects(self):
        with mock.patch.object(config, "API_AUTH_TOKEN", ""):
            self.assertEqual(self.client.post("/chat", json=BODY).status_code, 503)

    def test_internal_error_is_not_leaked(self):
        with mock.patch.object(main.agent, "process_message", side_effect=RuntimeError("gizli-ic-detay")), \
                self.assertLogs("reservation_api", "ERROR"):
            r = self.client.post("/chat", json=BODY, headers={"X-API-Key": "test-token"})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("gizli-ic-detay", r.text)

    def test_oversized_message_rejected(self):
        body = dict(BODY, message="a" * 5000)
        r = self.client.post("/chat", json=body, headers={"X-API-Key": "test-token"})
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
