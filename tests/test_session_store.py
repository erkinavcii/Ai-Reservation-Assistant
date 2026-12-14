import os
import sqlite3
import tempfile
from contextlib import closing
import unittest
from unittest import mock

import config
import session_manager as sm
from agent import ReservationAgent
from session_manager import SessionManager
from session_store import SQLiteSessionStore
from tests.helpers import FakeClient, reply


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class PersistentSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "nested", "sessions.db")
        self.stores = []

    def tearDown(self):
        for store in self.stores:
            store.close()
        self.tmp.cleanup()

    def manager(self, **kwargs):
        store = SQLiteSessionStore(self.path)
        self.stores.append(store)
        return SessionManager(store=store, **kwargs)

    def agent(self, text="Merhaba, hangi tarihler?"):
        a = ReservationAgent.__new__(ReservationAgent)
        a.client = FakeClient(lambda messages: reply(content=text))
        return a

    def test_conversation_survives_restart(self):
        first = self.manager()
        with mock.patch("builtins.print"):
            self.agent().process_message(first.get_or_create_session("wa:905551112233"), "4 kişiyiz, Temmuz'da gelmek istiyoruz")
        session = first.get_or_create_session("wa:905551112233")
        session.state["guest_count"] = 4
        session.save()

        restarted = self.manager()
        loaded = restarted.get_or_create_session("wa:905551112233")
        self.assertEqual([m["role"] for m in loaded.messages], ["system", "user", "assistant"])
        self.assertEqual(loaded.messages[1]["content"], "4 kişiyiz, Temmuz'da gelmek istiyoruz")
        self.assertEqual(loaded.state["guest_count"], 4)

    def test_saved_even_when_llm_fails(self):
        first = self.manager()
        a = ReservationAgent.__new__(ReservationAgent)
        a.client = FakeClient(lambda m: (_ for _ in ()).throw(RuntimeError("down")))
        with mock.patch("builtins.print"):
            a.process_message(first.get_or_create_session("s"), "selam")
        self.assertEqual(self.manager().get_or_create_session("s").messages[-1]["content"], "selam")

    def test_clear_and_delete_are_persisted(self):
        first = self.manager()
        s = first.get_or_create_session("a")
        s.add_message("user", "x")
        s.save()
        s.clear()
        self.assertEqual(self.manager().get_or_create_session("a").messages, [])

        b = first.get_or_create_session("b")
        b.add_message("user", "y")
        b.save()
        first.delete_session("b")
        self.assertEqual(self.manager().get_or_create_session("b").messages, [])

    def test_old_conversations_expire(self):
        clock = Clock()
        first = self.manager(retention_seconds=30 * 86400, clock=clock)
        s = first.get_or_create_session("eski")
        s.add_message("user", "x")
        s.last_activity = clock.now
        s.save()

        clock.now += 31 * 86400
        later = self.manager(retention_seconds=30 * 86400, clock=clock)
        self.assertEqual(later.get_or_create_session("eski").messages, [])
        # Saklama süresi dolan kayıt veritabanından da silinir
        with closing(sqlite3.connect(self.path)) as conn, conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions WHERE session_id='eski'").fetchone()[0], 0)

    def test_corrupt_row_starts_fresh(self):
        self.manager()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO sessions VALUES ('bozuk', '{not json', '{}', 1)")
        with self.assertLogs("session_store", "ERROR"):
            self.assertEqual(self.manager().get_or_create_session("bozuk").messages, [])

    def test_store_failure_does_not_break_chat(self):
        m = SessionManager(store=mock.Mock(load=mock.Mock(return_value=None),
                                           save=mock.Mock(side_effect=sqlite3.OperationalError("disk full"))))
        with self.assertLogs("session_manager", "ERROR"), mock.patch("builtins.print"):
            self.assertEqual(self.agent("tamam").process_message(m.get_or_create_session("s"), "selam"), "tamam")

    def test_turkish_text_round_trips(self):
        s = self.manager().get_or_create_session("t")
        s.add_message("user", "Çeşme'de şöyle güzel bir hafta 🌊")
        s.save()
        self.assertEqual(self.manager().get_or_create_session("t").messages[0]["content"],
                         "Çeşme'de şöyle güzel bir hafta 🌊")


class FactoryTests(unittest.TestCase):
    def test_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.db")
            with mock.patch.multiple(config, SESSION_STORE="sqlite", SESSION_DB_PATH=path, SESSION_RETENTION_DAYS=30):
                m = sm.create_session_manager()
                self.assertIsInstance(m.store, SQLiteSessionStore)
                self.assertEqual(m.retention_seconds, 30 * 86400)
                m.store.close()
            with mock.patch.multiple(config, SESSION_STORE="memory", SESSION_RETENTION_DAYS=0):
                m = sm.create_session_manager()
                self.assertIsNone(m.store)
                self.assertIsNone(m.retention_seconds)
            with mock.patch.multiple(config, SESSION_STORE="redis"):
                with self.assertRaises(ValueError):
                    sm.create_session_manager()


if __name__ == "__main__":
    unittest.main()
