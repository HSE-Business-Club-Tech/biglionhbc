"""Изолированные smoke-тесты прикладных функций и Telegram-команд."""
import importlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


class FakeUser:
    def __init__(self, user_id):
        self.id = user_id
        self.username = f"user{user_id}"
        self.full_name = f"Участник {user_id}"
        self.is_bot = False


class FakeMessage:
    def __init__(self, user_id):
        self.from_user = FakeUser(user_id)
        self.chat_id = -999
        self.message_id = 1
        self.chat = SimpleNamespace(title="Тестовый чат", type="private")
        self.reply_to_message = None
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class FakeQuery:
    def __init__(self, data, user_id):
        self.data = data
        self.from_user = FakeUser(user_id)
        self.answers = []
        self.edits = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text):
        self.edits.append(text)


def command(message, args):
    return SimpleNamespace(effective_message=message), SimpleNamespace(args=args)


class MainSmokeTest(unittest.IsolatedAsyncioTestCase):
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

    async def test_direction_idea_project_and_history_commands(self):
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            message = FakeMessage(10)
            update, ctx = command(message, ["Стратегические", "партнёрства", "strategy"])
            await self.main.cmd_newfield(update, ctx)
            self.assertEqual(self.main.db.ops.get("direction", "strategy")["name"], "Стратегические партнёрства")

            update, ctx = command(message, ["Запустить", "подкаст", "#strategy"])
            await self.main.cmd_idea(update, ctx)
            idea = self.main.db.ops.list("idea", dept="strategy")[0]
            self.assertEqual(idea["text"], "Запустить подкаст")

            update, ctx = command(message, [idea["id"], "в", "реализацию"])
            await self.main.cmd_idea(update, ctx)
            updated = self.main.db.ops.get("idea", idea["id"])
            self.assertEqual(updated["status"], "implementing")
            project = self.main.db.ops.get("project", updated["project_id"])
            self.assertEqual(project["title"], "Запустить подкаст")
            self.assertEqual(project["dept"], "strategy")

            update, ctx = command(message, [idea["id"]])
            await self.main.cmd_history(update, ctx)
            self.assertIn("История", message.replies[-1][0])
            self.assertIn("implementing", message.replies[-1][0])

    async def test_task_commands_are_open_to_any_participant(self):
        tid = self.main.db.add_task(title="Чужая задача", owner="@other", owner_user_id=1, actor_id=1)
        message = FakeMessage(999)
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            update, ctx = command(message, [tid, "перенеси", "на", "21.12", "и", "назначь", "@newowner"])
            await self.main.cmd_task(update, ctx)
            task = self.main.db.ops.get("task", tid)
            self.assertEqual(task["due"], "2026-12-21")
            self.assertEqual(task["owner"], "@newowner")

            update, ctx = command(message, [tid, "doing"])
            await self.main.cmd_set(update, ctx, "status")
            self.assertEqual(self.main.db.ops.get("task", tid)["status"], "doing")
            self.assertEqual(self.main.db.ops.history("task", tid)[0]["actor_id"], 999)

    async def test_email_and_meeting_commands_use_only_named_participant(self):
        self.main.db.ops.create("person", {
            "user_id": 4242, "username": "meetingivan", "name": "Иван", "email": None,
        })
        message = FakeMessage(999)
        update, ctx = command(message, ["@meetingivan", "ivan@example.ru"])
        await self.main.cmd_email(update, ctx)
        self.assertEqual(self.main.db.ops.get("person", 4242)["email"], "ivan@example.ru")

        calendar = SimpleNamespace(
            enabled=True, default_minutes=60,
            create=AsyncMock(return_value=("https://caldav.test/M101.ics", "https://caldav.test/M101.ics")),
        )
        mailer = SimpleNamespace(send=AsyncMock(return_value=[{
            "handle": "@meetingivan", "email": "ivan@example.ru", "state": "sent", "error": None,
        }]))
        with patch.object(self.main.meeting_service, "calendar", calendar), \
             patch.object(self.main.meeting_service, "mailer", mailer), \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            update, ctx = command(message, ["Планёрка", "15.12", "18:00", "@meetingivan"])
            await self.main.cmd_meeting(update, ctx)
        meeting = self.main.db.one("SELECT * FROM meetings WHERE title='Планёрка'")
        self.assertEqual(meeting["participants"], '["@meetingivan"]')
        self.assertEqual(calendar.create.await_count, 1)
        recipients = mailer.send.await_args.args[1]
        self.assertEqual([item["email"] for item in recipients], ["ivan@example.ru"])

    async def test_confirmation_checks_initiator_and_current_version(self):
        tid = self.main.db.add_task(title="Задача на отмену", actor_id=1)
        message = FakeMessage(10)
        update, ctx = command(message, [tid])
        await self.main.cmd_set(update, ctx, "drop")
        self.assertEqual(self.main.db.ops.get("task", tid)["status"], "todo")
        markup = message.replies[-1][1]["reply_markup"]
        token = markup.inline_keyboard[0][0].callback_data.split(":")[1]

        stranger = FakeQuery(f"confirm:{token}:yes", 11)
        await self.main.handle_confirmation(SimpleNamespace(callback_query=stranger), SimpleNamespace())
        self.assertTrue(stranger.answers[0][1])
        self.assertEqual(self.main.db.ops.get("task", tid)["status"], "todo")

        self.main.db.ops.update("task", tid, {"title": "Уже изменённая задача"}, actor_id=12)
        stale = FakeQuery(f"confirm:{token}:yes", 10)
        await self.main.handle_confirmation(SimpleNamespace(callback_query=stale), SimpleNamespace())
        self.assertIn("актуальная версия", stale.edits[0])
        self.assertEqual(self.main.db.ops.get("task", tid)["status"], "todo")

        second = self.main.db.add_task(title="Подтверждённая отмена", actor_id=1)
        message = FakeMessage(10)
        update, ctx = command(message, [second])
        await self.main.cmd_set(update, ctx, "drop")
        markup = message.replies[-1][1]["reply_markup"]
        token = markup.inline_keyboard[0][0].callback_data.split(":")[1]
        confirmed = FakeQuery(f"confirm:{token}:yes", 10)
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.handle_confirmation(SimpleNamespace(callback_query=confirmed), SimpleNamespace())
        self.assertEqual(self.main.db.ops.get("task", second)["status"], "cancelled")
        self.assertEqual(self.main.db.ops.history("task", second)[0]["source"], "confirm:task_update")


if __name__ == "__main__":
    unittest.main()
