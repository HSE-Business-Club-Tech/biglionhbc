"""Изолированный smoke-test существующих прикладных функций бота."""
import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class MainSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cfg = {
            "timezone": "Europe/Moscow",
            "db_path": str(root / "club.db"),
            "llm": {"api_key": "test", "model": "test-model"},
            "google_calendar": {},
            "dashboard": {"dir": str(root / "dashboard"), "url": ""},
            "admins": [],
            "notify": {"heads_only": True},
        }
        with patch("yaml.safe_load", return_value=cfg):
            cls.main = importlib.import_module("bot.main")

    @classmethod
    def tearDownClass(cls):
        cls.main.db.c.close()
        cls.tmp.cleanup()

    def test_manual_task_uses_operations_and_audit(self):
        result = self.main.apply_item(-999, {
            "type": "task", "title": "Smoke-test задача", "dept": "event", "confidence": 1.0,
        }, source="manual", author_id=123)
        tid = result.split()[-1].rstrip(".")
        task = self.main.db.ops.get("task", tid)
        self.assertEqual(task["created_by"], 123)
        history = self.main.db.ops.history("task", tid)
        self.assertEqual(history[0]["actor_id"], 123)
        self.assertEqual(history[0]["source"], "manual")

    def test_event_uses_operations_and_audit(self):
        result = self.main.upsert_event({
            "title": "Smoke-test мероприятие", "event_kind": "open", "event_status": "planned", "dept": "event",
        }, actor_id=456, source="command")
        eid = result.split()[1]
        event = self.main.db.ops.get("event", eid)
        self.assertEqual(event["created_by"], 456)
        history = self.main.db.ops.history("event", eid)
        self.assertEqual(history[0]["actor_id"], 456)
        self.assertEqual(history[0]["source"], "command")


if __name__ == "__main__":
    unittest.main()
