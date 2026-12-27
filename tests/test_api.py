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

    def test_internal_state_is_not_returned(self):
        r = self.client.post("/chat", json=BODY, headers={"X-API-Key": "test-token"})
        self.assertEqual(set(r.json()["extracted_state"]), set(main.PUBLIC_STATE_KEYS))

    def test_requests_and_stats(self):
        headers = {"X-API-Key": "test-token"}
        for path in ("/requests", "/stats"):
            self.assertEqual(self.client.get(path).status_code, 401)
        saved = main.agent.store.save_request("api-test", "booking", guest_name="Ayşe")
        self.assertIn(saved["id"], [r["id"] for r in self.client.get("/requests?status=new", headers=headers).json()])
        url = f"/requests/{saved['id']}/status"
        self.assertEqual(self.client.post(url, json={"status": "done"}).status_code, 401)
        self.assertEqual(self.client.post(url, json={"status": "onaylandı"}, headers=headers).status_code, 422)
        self.assertEqual(self.client.post(url, json={"status": "done"}, headers=headers).status_code, 200)
        self.assertEqual(self.client.post("/requests/99999/status", json={"status": "done"}, headers=headers).status_code, 404)
        self.assertEqual(self.client.get("/stats?days=7", headers=headers).json()["days"], 7)

    def test_clear_deletes_requests_only_when_asked(self):
        headers = {"X-API-Key": "test-token"}
        main.agent.store.save_request("silinecek", "booking", guest_name="Ali")
        r = self.client.post("/session/clear", json={"session_id": "silinecek"}, headers=headers)
        self.assertEqual(r.json()["deleted_requests"], 0)
        r = self.client.post("/session/clear", json={"session_id": "silinecek", "delete_requests": True}, headers=headers)
        self.assertEqual(r.json()["deleted_requests"], 1)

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
