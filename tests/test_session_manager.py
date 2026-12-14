import unittest

from session_manager import ChatSession, MAX_HISTORY_MESSAGES
from tests.helpers import assert_valid_history


class TrimTests(unittest.TestCase):
    def _tool_turn(self, s, i):
        s.add_message("user", f"soru {i}")
        s.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "x", "arguments": "{}"}}]})
        s.append({"role": "tool", "tool_call_id": f"c{i}", "name": "x", "content": "{}"})
        s.add_message("assistant", f"cevap {i}")

    def test_long_conversation_with_tools_stays_valid(self):
        s = ChatSession("t")
        s.messages.append({"role": "system", "content": "p"})
        for i in range(50):
            self._tool_turn(s, i)
            assert_valid_history(s.messages)
        self.assertEqual(s.messages[0]["role"], "system")
        self.assertEqual(s.messages[1]["role"], "user")
        self.assertLessEqual(len(s.messages) - 1, MAX_HISTORY_MESSAGES)
        self.assertEqual(s.messages[-1]["content"], "cevap 49")

    def test_rejects_non_dict_messages(self):
        with self.assertRaises(TypeError):
            ChatSession("t").append(object())

    def test_clear(self):
        s = ChatSession("t")
        s.add_message("user", "x")
        s.state["guest_count"] = 3
        s.clear()
        self.assertEqual(s.messages, [])
        self.assertIsNone(s.state["guest_count"])


if __name__ == "__main__":
    unittest.main()
