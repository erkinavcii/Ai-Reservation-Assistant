import unittest
from unittest import mock

import config
from session_manager import ChatSession
from tests.helpers import reply, tool_call
from tests.test_agent import make_agent

DEEPSEEK = "https://api.deepseek.com"


class ModelNameTests(unittest.TestCase):
    def test_retired_names_are_replaced(self):
        for name in config.RETIRED_DEEPSEEK_MODELS:
            with self.subTest(name=name), self.assertLogs("config", "WARNING"):
                self.assertEqual(config.resolve_model(name, DEEPSEEK), "deepseek-flash")

    def test_current_and_foreign_names_are_kept(self):
        self.assertEqual(config.resolve_model("deepseek-v4-pro", DEEPSEEK), "deepseek-v4-pro")
        # Başka bir sağlayıcı kendi sunucusunda aynı adı kullanabilir.
        self.assertEqual(config.resolve_model("deepseek-chat", "https://llm.example.com/v1"), "deepseek-chat")
        self.assertEqual(config.resolve_model("x", "https://notdeepseek.com"), "x")

    def test_default_model_is_not_retired(self):
        self.assertNotIn(config.DEFAULT_MODEL, config.RETIRED_DEEPSEEK_MODELS)


class ProblemTests(unittest.TestCase):
    def test_missing_key_is_reported(self):
        for key in ("", config.PLACEHOLDER_API_KEY, "your_deepseek_api_key_here"):
            with self.subTest(key=key), mock.patch.object(config, "LLM_API_KEY", key):
                self.assertEqual(len(config.llm_problems()), 1)
        with mock.patch.object(config, "LLM_API_KEY", "sk-real"):
            self.assertEqual(config.llm_problems(), [])


class RequestOptionTests(unittest.TestCase):
    def options(self, **values):
        with mock.patch.multiple(config, **values):
            return config.llm_request_options()

    def test_thinking_is_off_by_default_on_deepseek(self):
        o = self.options(LLM_BASE_URL=DEEPSEEK, LLM_THINKING="disabled")
        self.assertEqual(o["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertIn("temperature", o)
        self.assertGreater(o["max_tokens"], 0)

    def test_thinking_enabled_has_no_token_cap(self):
        o = self.options(LLM_BASE_URL=DEEPSEEK, LLM_THINKING="enabled")
        self.assertEqual(o["extra_body"], {"thinking": {"type": "enabled"}})
        self.assertNotIn("max_tokens", o)

    def test_other_providers_get_no_deepseek_field(self):
        self.assertNotIn("extra_body", self.options(LLM_BASE_URL="https://llm.example.com/v1"))


@mock.patch("builtins.print")
class ReasoningTests(unittest.TestCase):
    def test_reasoning_is_sent_back_after_a_tool_call(self, _):
        def responder(messages):
            if messages[-1]["role"] == "user":
                return reply(tool_calls=[tool_call("c1", "check_reservation_status", {})],
                             reasoning_content="önce takvime bakayım")
            return reply(content="tamam", reasoning_content="bitti")
        a = make_agent(responder)
        s = ChatSession("t")
        a.process_message(s, "selam")
        self.assertEqual(a.client.requests[1][2]["reasoning_content"], "önce takvime bakayım")
        self.assertEqual(s.messages[-1]["reasoning_content"], "bitti")

    def test_no_empty_reasoning_field(self, _):
        a = make_agent(lambda m: reply(content="selam"))
        s = ChatSession("t")
        a.process_message(s, "selam")
        self.assertNotIn("reasoning_content", s.messages[-1])


if __name__ == "__main__":
    unittest.main()
