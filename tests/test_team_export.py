import json
import tempfile
import unittest
from pathlib import Path

from bot.db import DB
from bot.export import build_payload


class TeamExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.seed = json.loads(Path("bot/seed.json").read_text(encoding="utf-8"))
        self.db.seed(self.seed)

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def test_member_counts_include_additional_directions_and_exclude_archive(self):
        self.db.ops.create("person", {
            "user_id": 1, "name": "Основное и дополнительное", "dept": "event", "departments": ["it"],
        })
        self.db.ops.create("person", {
            "user_id": 2, "name": "Только IT", "dept": "it",
        })
        self.db.ops.create("person", {
            "user_id": 3, "name": "Ушедший", "dept": "event", "archived_at": "2026-12-16T12:00:00+03:00",
        })
        payload = build_payload(self.db, self.seed, [])
        counts = {item["id"]: item["member_count"] for item in payload["departments"]}
        self.assertEqual(counts["event"], 1)
        self.assertEqual(counts["it"], 2)
        self.assertEqual(counts["brand"], 0)

    def test_international_department_has_its_lead(self):
        payload = build_payload(self.db, self.seed, [])
        department = next(item for item in payload["departments"] if item["id"] == "intl")
        self.assertEqual(department["name"], "International")
        self.assertEqual(department["lead"], "Полина Негробова")
        self.assertEqual(department["member_count"], 0)
        self.assertIsNotNone(self.db.ops.get("direction", "intl"))


if __name__ == "__main__":
    unittest.main()
