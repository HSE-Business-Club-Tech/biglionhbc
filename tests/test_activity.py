"""Проверки фактической активности чатов без Telegram и сети."""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from bot.activity import activity_report, canonical_period, record_message, resolve_chat_ids
from bot.db import DB


SEED = {"departments": [{"id": "zk", "name": "ЗК"}], "tasks": [], "events": []}


class ActivityStatsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(str(Path(self.tmp.name) / "activity.db"))
        self.db.seed(SEED)
        self.db.ops.create("chat", {"chat_id": -1001, "title": "Чат ЗК", "kind": "focus", "dept": "zk"})
        self.db.ops.create("chat", {"chat_id": -1002, "title": "Другой чат", "kind": "team", "dept": "event"})

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def test_daily_aggregation_deduplicates_messages_and_separates_chats(self):
        self.assertTrue(record_message(
            self.db, chat_id=-1001, message_id=1, user_id=10,
            ts="2026-12-12T10:00:00+03:00", reply_to=None,
        ))
        self.assertTrue(record_message(
            self.db, chat_id=-1001, message_id=2, user_id=11,
            ts="2026-12-12T10:05:00+03:00", kind="voice", reply_to=1,
        ))
        self.assertFalse(record_message(
            self.db, chat_id=-1001, message_id=2, user_id=11,
            ts="2026-12-12T10:05:00+03:00", kind="voice", reply_to=1,
        ))
        record_message(
            self.db, chat_id=-1002, message_id=1, user_id=12,
            ts="2026-12-12T11:00:00+03:00",
        )
        record_message(
            self.db, chat_id=-1001, message_id=3, user_id=10,
            ts="2026-12-11T09:00:00+03:00",
        )
        chat_ids = resolve_chat_ids(self.db, "zk")
        self.assertEqual(chat_ids, [-1001])
        report = activity_report(self.db, chat_ids, "week", today_value=date(2026, 12, 12))
        self.assertEqual(len(report["rows"]), 1)
        row = report["rows"][0]
        self.assertEqual(row["messages"], 3)
        self.assertEqual(row["active_users"], 2)
        self.assertEqual(row["voices"], 1)
        self.assertEqual(row["replies"], 1)
        self.assertNotIn(-1002, [item["chat_id"] for item in report["daily"]])
        daily = self.db.one("SELECT * FROM activity_stats WHERE chat_id=-1001 AND period_start='2026-12-12'")
        self.assertEqual(daily["messages"], 2)
        self.assertEqual(daily["active_users"], 2)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM sanctions")["n"], 0)

    def test_periods_and_unknown_chat(self):
        self.assertEqual(canonical_period("неделю"), "week")
        self.assertEqual(canonical_period("месяц"), "month")
        self.assertEqual(canonical_period(None), "week")
        self.assertEqual(resolve_chat_ids(self.db, "unknown"), [])
        empty = activity_report(self.db, [], "week", today_value=date(2026, 12, 12))
        self.assertEqual(empty["rows"], [])
        self.assertEqual(self.db.one("PRAGMA user_version")["user_version"], 12)


if __name__ == "__main__":
    unittest.main()
