import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from bot.activity import record_message
from bot.db import DB
from bot.export import build_overview_summary, build_payload


class OverviewExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.seed = json.loads(Path("bot/seed.json").read_text(encoding="utf-8"))
        self.db.seed(self.seed)

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def test_summary_counts_team_and_compares_zk_weeks(self):
        self.db.ops.create("person", {"user_id": 1, "name": "Активный", "dept": "event", "status": "tasks"})
        self.db.ops.create("person", {"user_id": 2, "name": "На холде", "dept": "it", "status": "hold"})
        self.db.ops.create("person", {
            "user_id": 3, "name": "В архиве", "dept": "event", "status": "tasks",
            "archived_at": "2026-12-16T12:00:00+03:00",
        })
        self.db.ops.create("chat", {"chat_id": -1001, "title": "Чат ЗК", "kind": "focus", "dept": "zk"})
        self.db.ops.create("chat", {"chat_id": -1002, "title": "Другой чат", "kind": "team", "dept": "event"})
        for message_id, stamp in ((1, "2026-12-16T10:00:00+03:00"), (2, "2026-12-17T10:00:00+03:00"), (3, "2026-12-09T10:00:00+03:00")):
            self.assertTrue(record_message(
                self.db, chat_id=-1001, message_id=message_id, user_id=1, ts=stamp,
            ))
        self.assertTrue(record_message(
            self.db, chat_id=-1002, message_id=1, user_id=1, ts="2026-12-17T11:00:00+03:00",
        ))

        summary = build_overview_summary(self.db, [
            person for person in self.db.ops.list("person", limit=100) if not person.get("archived_at")
        ], today_value=date(2026, 12, 17))

        self.assertEqual(summary["team"], {"active": 2, "tasks": 1})
        self.assertEqual(summary["zk_messages"], {
            "connected": True, "current_week": 2, "previous_week": 1, "delta": 1,
        })
        self.assertEqual(build_payload(self.db, self.seed, [])["summary"], summary)

    def test_zk_summary_is_unknown_until_chat_is_bound(self):
        summary = build_overview_summary(self.db, [], today_value=date(2026, 12, 17))
        self.assertEqual(summary["team"], {"active": 0, "tasks": 0})
        self.assertEqual(summary["zk_messages"], {
            "connected": False, "current_week": None, "previous_week": None, "delta": None,
        })


if __name__ == "__main__":
    unittest.main()
