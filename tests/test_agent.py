import json
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

import agent
from session_manager import ChatSession
from tests.helpers import FakeClient, reply, tool_call


def make_agent(responder):
    a = agent.ReservationAgent.__new__(agent.ReservationAgent)
    a.client = FakeClient(responder)
    return a


def tool_then_text(arguments, name="check_reservation_status"):
    counter = {"n": 0}

    def responder(messages):
        if messages[-1]["role"] == "user":
            counter["n"] += 1
            return reply(tool_calls=[tool_call(f"c{counter['n']}", name, arguments)])
        return reply(content="tamam")
    return responder


@mock.patch("builtins.print")
class AgentTests(unittest.TestCase):
    def test_many_turns_with_tool_calls_do_not_break_session(self, _):
        a = make_agent(tool_then_text({"start_date": "2099-09-01", "end_date": "2099-09-04", "guest_count": 2}))
        s = ChatSession("t")
        for i in range(40):
            self.assertEqual(a.process_message(s, f"mesaj {i}"), "tamam")
        self.assertEqual(s.state["guest_count"], 2)

    def _last_tool_payload(self, a):
        last = a.client.requests[-1]
        return json.loads([m for m in last if m["role"] == "tool"][-1]["content"])

    def test_malformed_arguments_return_error_to_model(self, _):
        a = make_agent(tool_then_text("{bozuk json"))
        self.assertEqual(a.process_message(ChatSession("t"), "selam"), "tamam")
        self.assertIn("error", self._last_tool_payload(a))

    def test_missing_guest_count_returns_error(self, _):
        a = make_agent(tool_then_text({"start_date": "2099-09-01", "end_date": "2099-09-04"}))
        a.process_message(ChatSession("t"), "selam")
        self.assertIn("error", self._last_tool_payload(a))

    def test_unknown_tool_gets_a_reply(self, _):
        a = make_agent(tool_then_text({}, name="book_now"))
        self.assertEqual(a.process_message(ChatSession("t"), "selam"), "tamam")
        self.assertIn("Bilinmeyen", self._last_tool_payload(a)["error"])

    def test_backend_exception_is_reported_not_raised(self, _):
        a = make_agent(tool_then_text({"start_date": "2099-09-01", "end_date": "2099-09-04", "guest_count": 2}))
        with mock.patch("availability_backend.check_reservation_status", side_effect=RuntimeError("down")):
            self.assertEqual(a.process_message(ChatSession("t"), "selam"), "tamam")
        self.assertIn("error", self._last_tool_payload(a))

    def test_llm_failure_gives_generic_message(self, _):
        def boom(messages):
            raise RuntimeError("baglanti koptu")
        a = make_agent(boom)
        text = a.process_message(ChatSession("t"), "selam")
        self.assertIn("baglanti sorunu", text)
        self.assertNotIn(".env", text)

    def test_tool_loop_is_bounded(self, _):
        a = make_agent(lambda m: reply(tool_calls=[tool_call(f"c{len(m)}", "check_reservation_status",
                                                             {"start_date": "2099-09-01", "end_date": "2099-09-04", "guest_count": 2})]))
        text = a.process_message(ChatSession("t"), "selam")
        self.assertIn("aksaklik", text)
        self.assertLessEqual(len(a.client.requests), 5)

    def test_prompt_uses_istanbul_date(self, _):
        today = datetime.now(ZoneInfo("Europe/Istanbul")).strftime("%Y-%m-%d")
        self.assertIn(f"Bugünün Tarihi: {today}", agent.get_system_prompt())


if __name__ == "__main__":
    unittest.main()
