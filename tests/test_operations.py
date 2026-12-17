"""Проверки предметной модели без Telegram, сети и production-конфигурации."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from bot.db import DB
from bot.operations import ConflictError, ValidationError


SEED = {
    "departments": [{"id": "event", "name": "Мероприятия"}],
    "tasks": [],
    "events": [],
}


class OperationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "club.db")
        self.db = DB(self.path)
        self.db.seed(SEED)

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def test_task_audit_due_history_and_version_conflict(self):
        tid = self.db.add_task(
            actor_id=7, title="Подготовить смету", due="2026-12-20", source="command", dept="event",
        )
        self.assertEqual(tid, "T101")
        created = self.db.ops.get("task", tid)
        self.assertEqual(created["version"], 1)
        self.assertEqual(created["created_by"], 7)

        updated = self.db.ops.update(
            "task", tid, {"due": "2026-12-21"}, actor_id=8, source="command:due", expected_version=1,
        )
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["updated_by"], 8)
        self.assertEqual(updated["due_history"], [{"from": "2026-12-20", "to": "2026-12-21", "at": updated["due_history"][0]["at"]}])

        history = self.db.ops.history("task", tid)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["changes"]["due"], {"from": "2026-12-20", "to": "2026-12-21"})
        self.assertEqual(history[0]["actor_id"], 8)
        self.assertEqual(history[1]["action"], "create")
        self.assertIsNone(history[1]["before"])

        with self.assertRaises(ConflictError) as caught:
            self.db.ops.update("task", tid, {"title": "Старая карточка"}, expected_version=1)
        self.assertEqual(caught.exception.current["title"], "Подготовить смету")
        self.assertEqual(self.db.ops.get("task", tid)["title"], "Подготовить смету")
        self.assertEqual(len(self.db.ops.history("task", tid)), 2)

    def test_done_state_and_noop_update(self):
        task = self.db.ops.create("task", {"title": "Задача"}, actor_id=7)
        done = self.db.ops.update(
            "task", task["id"], {"status": "done"}, actor_id=7, expected_version=task["version"],
        )
        self.assertIsNotNone(done["done_at"])
        reopened = self.db.ops.update("task", task["id"], {"status": "todo"}, actor_id=7)
        self.assertIsNone(reopened["done_at"])
        unchanged = self.db.ops.update(
            "task", task["id"], {"title": "Задача"}, actor_id=7, expected_version=reopened["version"],
        )
        self.assertEqual(unchanged["version"], reopened["version"])
        self.assertEqual(len(self.db.ops.history("task", task["id"])), 3)

    def test_all_model_entities_support_create_update_and_history(self):
        cases = {
            "direction": ({"code": "strategy", "name": "Стратегия"}, {"description": "Новое направление"}),
            "person": ({"user_id": 1, "name": "Иван"}, {"email": "ivan@example.ru"}),
            "chat": ({"chat_id": -100, "title": "Чат"}, {"mode": "full"}),
            "idea": ({"text": "Новая идея"}, {"status": "discussing"}),
            "project": ({"title": "Новый проект"}, {"status": "active"}),
            "task": ({"title": "Новая задача"}, {"status": "doing"}),
            "recurring_process": ({"title": "Сводка", "schedule": "weekly:MON"}, {"state": "paused"}),
            "meeting": ({"title": "Планёрка"}, {"status": "done"}),
            "followup": ({"meeting_id": "M1", "summary": "Итоги"}, {"state": "ready"}),
            "event": ({"title": "Форум"}, {"status": "confirmed"}),
            "knowledge_item": ({"question": "Как оформить?", "content": "По шаблону"}, {"category": "Документы"}),
            "artifact": ({"url": "https://example.com/doc"}, {"title": "Документ"}),
            "motivation": ({"kind": "quote", "text": "Вперёд"}, {"active": 0}),
            "sanction": ({"user_id": 1, "reason": "Основание"}, {"state": "closed"}),
            "metric": ({"name": "Участники", "value": "10"}, {"value": "12"}),
            "activity": ({"chat_id": -100, "period_start": "2026-12-01"}, {"messages": 20}),
        }
        for entity, (create_data, update_data) in cases.items():
            with self.subTest(entity=entity):
                created = self.db.ops.create(entity, create_data, actor_id=42, source="test")
                object_id = created[self.db.ops.spec(entity).id_field]
                self.assertEqual(created["version"], 1)
                updated = self.db.ops.update(
                    entity, object_id, update_data, actor_id=43, source="test", expected_version=1,
                )
                self.assertEqual(updated["version"], 2)
                history = self.db.ops.history(entity, object_id)
                self.assertEqual([item["action"] for item in history], ["update", "create"])
                self.assertEqual(history[0]["actor_id"], 43)

    def test_delete_checks_version_and_preserves_audit_snapshot(self):
        artifact = self.db.ops.create("artifact", {
            "title": "Регламент", "url": "https://example.com/guide",
        }, actor_id=42, source="test")
        self.db.ops.update(
            "artifact", artifact["id"], {"title": "Актуальный регламент"}, expected_version=1,
        )
        with self.assertRaises(ConflictError):
            self.db.ops.delete("artifact", artifact["id"], expected_version=1)
        deleted = self.db.ops.delete(
            "artifact", artifact["id"], actor_id=44, source="test:delete", expected_version=2,
        )
        self.assertEqual(deleted["title"], "Актуальный регламент")
        self.assertIsNone(self.db.ops.get("artifact", artifact["id"]))
        history = self.db.ops.history("artifact", artifact["id"])
        self.assertEqual(history[0]["action"], "delete")
        self.assertEqual(history[0]["actor_id"], 44)
        self.assertEqual(history[0]["source"], "test:delete")
        self.assertEqual(history[0]["before"]["title"], "Актуальный регламент")
        self.assertIsNone(history[0]["after"])

    def test_json_fields_filters_and_validation(self):
        idea = self.db.ops.create("idea", {
            "text": "Пригласить спикера", "dept": "event", "comments": [{"text": "Обсудить"}],
        })
        self.assertEqual(idea["comments"], [{"text": "Обсудить"}])
        self.assertEqual(self.db.ops.list("idea", dept="event")[0]["id"], idea["id"])
        with self.assertRaises(ValidationError):
            self.db.ops.create("idea", {"text": "Идея", "unknown": True})
        with self.assertRaises(ValidationError):
            self.db.ops.update("idea", idea["id"], {"status": "unknown"})
        with self.assertRaises(ValidationError):
            self.db.ops.create("project", {"description": "Без названия"})

    def test_sequence_accounts_for_seed_ids(self):
        self.db.x(
            """INSERT INTO tasks (id,title,status,confirmed,kind,board,needs_review,due_history,created_at,updated_at,version)
               VALUES ('T200','Стратегическая задача','todo',1,'project','dept',0,'[]','2026-12-01','2026-12-01',1)"""
        )
        tid = self.db.add_task(title="Следующая задача")
        self.assertEqual(tid, "T201")

    def test_reopen_is_idempotent_and_seed_directions_remain(self):
        self.db.c.close()
        self.db = DB(self.path)
        self.db.seed(SEED)
        self.assertEqual(self.db.ops.get("direction", "event")["name"], "Мероприятия")
        self.assertEqual(self.db.one("PRAGMA user_version")["user_version"], 12)


class LegacyMigrationTest(unittest.TestCase):
    def test_legacy_tables_are_extended_without_data_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "legacy.db")
            conn = sqlite3.connect(path)
            conn.executescript("""
                CREATE TABLE tasks (
                  id TEXT PRIMARY KEY, title TEXT, dept TEXT, owner TEXT, owner_user_id INTEGER,
                  status TEXT DEFAULT 'todo', confirmed INTEGER DEFAULT 0, due TEXT, kr TEXT,
                  source TEXT, chat_id INTEGER, message_id INTEGER, recurring TEXT, kind TEXT DEFAULT 'ops',
                  board TEXT DEFAULT 'dept', stream TEXT, event_id TEXT, project_id TEXT,
                  confidence REAL, needs_review INTEGER DEFAULT 0, note TEXT, created_at TEXT, done_at TEXT,
                  due_history TEXT DEFAULT '[]'
                );
                CREATE TABLE meetings (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, start TEXT, end TEXT,
                  chat_id INTEGER, participants TEXT, calendar_event_id TEXT, calendar_url TEXT
                );
                INSERT INTO tasks (id,title,status,created_at) VALUES ('T9','Старая задача','doing','2026-12-01');
                INSERT INTO meetings (title,start) VALUES ('Старая встреча','2026-12-10T18:00');
            """)
            conn.commit()
            conn.close()

            db = DB(path)
            try:
                task = db.ops.get("task", "T9")
                self.assertEqual(task["title"], "Старая задача")
                self.assertEqual(task["version"], 1)
                self.assertEqual(task["updated_at"], "2026-12-01")
                meeting = db.ops.get("meeting", "M1")
                self.assertEqual(meeting["title"], "Старая встреча")
                self.assertEqual(meeting["status"], "planned")
                db.ops.update("task", "T9", {"status": "done"}, actor_id=5)
                self.assertEqual(db.ops.get("task", "T9")["version"], 2)
            finally:
                db.c.close()


if __name__ == "__main__":
    unittest.main()
