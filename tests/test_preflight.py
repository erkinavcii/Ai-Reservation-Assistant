"""Canlıya geçiş kontrolü: hiçbir yere yazmadan eksikleri söylemeli."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import httpx

import availability_backend
import config
import preflight
from preflight import MISSING, OK, WARNING
from tests.test_otel_backend import FakeServer, backend_for
from whatsapp_app import WhatsAppSettings

KEY = "k" * 40


def client(status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append((request.method, request.url.path))
        return httpx.Response(status, json=[])
    return httpx.Client(transport=httpx.MockTransport(handler))


class PreflightTests(unittest.TestCase):
    def set(self, **values):
        patch = mock.patch.multiple(config, **values)
        patch.start()
        self.addCleanup(patch.stop)

    def connect(self, server):
        self.set(AVAILABILITY_BACKEND="otel", OTEL_API_BASE_URL="https://api.example.com",
                 OTEL_PROPERTY_SLUG="deniz-villa", OTEL_ASSISTANT_KEY=KEY)
        patch = mock.patch.object(availability_backend, "_backend", backend_for(server))
        patch.start()
        self.addCleanup(patch.stop)

    def test_model(self):
        self.set(LLM_API_KEY=config.PLACEHOLDER_API_KEY)
        self.assertEqual(preflight.check_model().state, MISSING)
        self.set(LLM_API_KEY="sk-test")
        create = mock.Mock()
        fake = NS(chat=NS(completions=NS(create=create)))
        self.assertEqual(preflight.check_model(fake).state, OK)
        create.side_effect = RuntimeError("sk-test geçersiz")
        result = preflight.check_model(fake)
        self.assertEqual(result.state, MISSING)
        self.assertNotIn("sk-test", result.detail)

    def test_profile(self):
        facts = {"Giriş ve çıkış": "14:00", "Evcil hayvan": "Hayır", "Havuz": "Var"}
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "property.json")
            self.set(PROPERTY_PROFILE_PATH=path)
            self.assertEqual(preflight.check_profile().state, MISSING)
            for data, state in (({"facts": {}}, WARNING), ({"facts": facts}, MISSING), ([], MISSING),
                                ({"facts": facts, "privacy_url": "https://example.com/p"}, OK)):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                self.assertEqual(preflight.check_profile().state, state, data)

    def test_calendar(self):
        self.assertIn("deneme takvimini", preflight.check_calendar().detail)
        self.connect(FakeServer())
        with mock.patch.object(availability_backend._backend, "_today", return_value=__import__("datetime").date(2026, 12, 14)):
            result = preflight.check_calendar()
        self.assertEqual(result.state, OK)
        self.assertIn("Deniz Villa: en fazla 6 kişi, en az 3 gece, 365 boş gece", result.detail)

    def test_unreachable_calendar(self):
        self.connect(FakeServer(status=500))
        self.assertEqual(preflight.check_calendar().state, MISSING)

    def test_panel(self):
        self.assertEqual(preflight.check_panel(client()).state, WARNING)
        self.connect(FakeServer())
        for status, state, text in ((200, OK, ""), (403, MISSING, "aynı değil"), (404, MISSING, "yayında değil"),
                                    (500, MISSING, "500")):
            result = preflight.check_panel(client(status))
            self.assertEqual(result.state, state)
            self.assertIn(text, result.detail)

    def test_owner_is_messaged_only_when_asked(self):
        self.assertEqual(preflight.check_owner(client()).state, MISSING)
        self.set(OWNER_NOTIFY="telegram", OWNER_TELEGRAM_BOT_TOKEN="123:abc", OWNER_TELEGRAM_CHAT_ID="1")
        seen = []
        self.assertEqual(preflight.check_owner(client(seen=seen)).state, OK)
        self.assertEqual(seen, [("GET", "/bot123:abc/getChat")])
        preflight.check_owner(client(seen=seen), send=True)
        self.assertEqual(seen[-1], ("POST", "/bot123:abc/sendMessage"))
        self.assertEqual(preflight.check_owner(client(400)).state, MISSING)

    def test_whatsapp(self):
        base = dict(enabled=True, verify_token="v", app_secret="s", access_token="t", phone_number_id="1")
        for settings, status, state in ((WhatsAppSettings(), 200, MISSING),
                                        (WhatsAppSettings(**base, dry_run=True), 200, WARNING),
                                        (WhatsAppSettings(**base, allowed_numbers=frozenset({"905"})), 200, WARNING),
                                        (WhatsAppSettings(**base), 200, OK), (WhatsAppSettings(**base), 401, MISSING)):
            self.assertEqual(preflight.check_whatsapp(client(status), settings).state, state)

    def test_report_names_the_first_missing_step(self):
        results = [preflight.Result(OK, "Model"), preflight.Result(WARNING, "Villa"), preflight.Result(MISSING, "Takvim", "x"),
                   preflight.Result(MISSING, "WhatsApp")]
        self.assertTrue(preflight.report(results).endswith("Sıradaki adım: Takvim"))
        self.assertTrue(preflight.report(results[:2]).endswith("Eksik yok."))

    def test_render_file_holds_no_secret_and_knows_every_setting(self):
        """render.yaml'da yazılı ayarlar koddakiyle aynı adı taşımalı, gizli olanlar boş olmalı."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "render.yaml"), encoding="utf-8") as f:
            lines = [line.split("#")[0].strip() for line in f]
        settings = {lines[i][len("- key: "):]: lines[i + 1] for i, line in enumerate(lines) if line.startswith("- key: ")}
        code = "".join(Path(root, name).read_text(encoding="utf-8") for name in ("config.py", "whatsapp_app.py"))
        for name, value in settings.items():
            self.assertIn(f'"{name}"', code)
            if any(word in name for word in ("KEY", "TOKEN", "SECRET", "CHAT_ID", "NUMBER", "URL", "SLUG", "JSON")):
                self.assertIn(value, ("sync: false", "generateValue: true"), name)

    def test_nothing_is_written_anywhere(self):
        self.connect(FakeServer())
        self.set(OWNER_NOTIFY="telegram", OWNER_TELEGRAM_BOT_TOKEN="1:a", OWNER_TELEGRAM_CHAT_ID="1")
        seen = []
        with mock.patch.object(preflight, "check_model", return_value=preflight.Result(OK, "")):
            results = preflight.run_checks(client(seen=seen))
        self.assertEqual(len(results), 6)
        self.assertEqual({method for method, _ in seen}, {"GET"})


if __name__ == "__main__":
    unittest.main()
