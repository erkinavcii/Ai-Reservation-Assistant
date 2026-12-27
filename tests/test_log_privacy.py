import unittest
from unittest import mock

from log_utils import mask_id
from session_manager import ChatSession
from tests.helpers import make_agent, reply, tool_then_text, use_calendar


class LogPrivacyTests(unittest.TestCase):
    def test_mask_id(self):
        self.assertEqual(mask_id("wa:905551112233"), "wa:***2233")
        self.assertEqual(mask_id("+90 555 111 22 33"), "***2233")
        for name in ("sahibinden_ayse_yilmaz", "wa:TR.1a2b3c4d5e"):
            self.assertNotIn(name.split(":")[-1], mask_id(name))
        self.assertEqual(mask_id("ayse"), mask_id("ayse"))

    def test_number_and_message_never_reach_the_log(self):
        use_calendar(self)
        a = make_agent(tool_then_text({"start_date": "2027-04-01", "end_date": "2027-04-05", "guest_count": 2}))
        with self.assertLogs(level="DEBUG") as logs:
            a.process_message(ChatSession("wa:905551112233"), "Ben Ayşe, astımım var")
        text = "\n".join(logs.output)
        self.assertNotIn("905551112233", text)
        self.assertNotIn("Ayşe", text)
        self.assertIn("***2233", text)

    def test_content_logging_is_opt_in(self):
        a = make_agent(lambda m: reply(content="ok"))
        with mock.patch.dict("os.environ", {"LOG_MESSAGE_CONTENT": "true"}), self.assertLogs("agent") as logs:
            a.process_message(ChatSession("t"), "merhaba dünya")
        self.assertIn("merhaba dünya", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
