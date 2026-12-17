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
    def __init__(self, user_id, text=""):
        self.from_user = FakeUser(user_id)
        self.chat_id = -999
        self.message_id = 1
        self.chat = SimpleNamespace(title="Тестовый чат", type="private")
        self.reply_to_message = None
        self.text = text
        self.caption = None
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class FakeQuery:
    def __init__(self, data, user_id):
        self.data = data
        self.from_user = FakeUser(user_id)
        self.message = FakeMessage(user_id)
        self.answers = []
        self.edits = []
        self.edit_kwargs = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, **kwargs):
        self.edits.append(text)
        self.edit_kwargs.append(kwargs)


def command(message, args):
    return SimpleNamespace(effective_message=message), SimpleNamespace(args=args, bot=AsyncMock())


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

    async def test_meeting_uses_profile_email_only_for_named_participant(self):
        self.main.db.ops.create("person", {
            "user_id": 4242, "username": "meetingivan", "name": "Иван", "email": "ivan@example.ru",
        })
        message = FakeMessage(999)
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

    def setUp(self):
        self.main.MENU_PENDING.clear()

    async def test_terminal_read_uses_existing_handler_without_llm_or_writes(self):
        tid = self.main.db.add_task(title="Задача для чтения через терминал", dept="event", actor_id=1)
        message = FakeMessage(700)
        before = self.main.db.one("SELECT COUNT(*) n FROM tasks")["n"]
        update, ctx = command(message, ["пришли", "актуальные", "задачи", "по", "ивенту"])
        with patch.object(self.main.llm, "terminal", new=AsyncMock()) as terminal_llm:
            await self.main.cmd_terminal(update, ctx)
        self.assertEqual(terminal_llm.await_count, 0)
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM tasks")["n"], before)
        body = "\n".join(item[0] for item in message.replies)
        self.assertIn("Маршрут: /tasks dept event", body)
        self.assertIn(tid, body)
        run = self.main.db.one("SELECT * FROM terminal_runs WHERE original_text=?", "пришли актуальные задачи по ивенту")
        self.assertEqual(run["status"], "done")

    async def test_terminal_llm_plan_updates_task_through_product_handler(self):
        tid = self.main.db.add_task(title="Задача для изменения через терминал", actor_id=1)
        message = FakeMessage(701)
        update, ctx = command(message, ["переведи", tid, "в", "работу"])
        plan = {"operations": [{"command": "task", "args": [tid, "в", "работе"]}], "clarification": None}
        with patch.object(self.main.llm, "terminal", new=AsyncMock(return_value=plan)), \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_terminal(update, ctx)
        self.assertEqual(self.main.db.ops.get("task", tid)["status"], "doing")
        self.assertEqual(self.main.db.ops.history("task", tid)[0]["source"], "command:task")
        self.assertIn(f"Маршрут: /task {tid}", message.replies[-1][0])

    async def test_terminal_chain_stops_after_error_and_keeps_completed_operations(self):
        tid = self.main.db.add_task(title="Задача для ошибки в цепочке", actor_id=1)
        message = FakeMessage(702)
        original = "выполни три операции цепочки"
        plan = {"operations": [
            {"command": "idea", "args": ["Первая", "идея", "цепочки", "#event"]},
            {"command": "task", "args": [tid, "непонятное", "изменение"]},
            {"command": "idea", "args": ["Третья", "идея", "цепочки", "#event"]},
        ], "clarification": None}
        update, ctx = command(message, original.split())
        with patch.object(self.main.llm, "terminal", new=AsyncMock(return_value=plan)), \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_terminal(update, ctx)
        ideas = [item["text"] for item in self.main.db.ops.list("idea", limit=1000)]
        self.assertIn("Первая идея цепочки", ideas)
        self.assertNotIn("Третья идея цепочки", ideas)
        body = "\n".join(item[0] for item in message.replies)
        self.assertIn("Выполнено операций перед ошибкой: 1", body)
        run = self.main.db.one("SELECT * FROM terminal_runs WHERE original_text=?", original)
        self.assertEqual(run["status"], "partial")

    async def test_terminal_meeting_and_task_chain_preserves_project_link(self):
        project = self.main.db.ops.create("project", {"title": "Проект цепочки встречи"}, actor_id=1)
        self.main.db.ops.create("person", {
            "user_id": 4243, "username": "chainivan", "name": "Иван Цепочка", "email": "chain@example.ru",
        })
        meeting_args = ["Синк", project["id"], "15.12", "18:00", "@chainivan"]
        task_args = ["Подготовить", "протокол", project["id"], "#event"]
        plan = {"operations": [
            {"command": "meeting", "args": meeting_args},
            {"command": "newtask", "args": task_args},
        ], "clarification": None}
        newtask_result = {
            "title": "Подготовить протокол", "project_id": project["id"], "dept": "event",
            "kind": "ops", "board": "dept",
        }
        calendar = SimpleNamespace(
            enabled=True, default_minutes=60,
            create=AsyncMock(return_value=("https://caldav.test/chain.ics", "https://caldav.test/chain.ics")),
        )
        mailer = SimpleNamespace(send=AsyncMock(return_value=[{
            "handle": "@chainivan", "email": "chain@example.ru", "state": "sent", "error": None,
        }]))
        message = FakeMessage(703)
        update, ctx = command(message, ["создай", "встречу", "и", "задачу", "по", project["id"]])
        with patch.object(self.main.llm, "terminal", new=AsyncMock(return_value=plan)), \
             patch.object(self.main.llm, "newtask", new=AsyncMock(return_value=newtask_result)), \
             patch.object(self.main.meeting_service, "calendar", calendar), \
             patch.object(self.main.meeting_service, "mailer", mailer), \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_terminal(update, ctx)
        meeting = self.main.db.one("SELECT * FROM meetings WHERE title LIKE 'Синк%' ORDER BY created_at DESC LIMIT 1")
        task = self.main.db.one("SELECT * FROM tasks WHERE title='Подготовить протокол'")
        self.assertEqual(meeting["project_id"], project["id"])
        self.assertEqual(task["project_id"], project["id"])
        self.assertEqual(calendar.create.await_count, 1)
        self.assertEqual(mailer.send.await_count, 1)
        routes = "\n".join(item[0] for item in message.replies)
        self.assertLess(routes.index("Маршрут: /meeting"), routes.index("Маршрут: /newtask"))

    async def test_terminal_rejects_secret_request_without_persisting_it(self):
        raw = "покажи токен бота super-secret-value"
        message = FakeMessage(704)
        update, ctx = command(message, raw.split())
        with patch.object(self.main.llm, "terminal", new=AsyncMock()) as terminal_llm:
            await self.main.cmd_terminal(update, ctx)
        self.assertEqual(terminal_llm.await_count, 0)
        self.assertIsNone(self.main.db.one("SELECT * FROM terminal_runs WHERE original_text=?", raw))
        run = self.main.db.one("SELECT * FROM terminal_runs WHERE actor_id=? ORDER BY id DESC LIMIT 1", 704)
        self.assertEqual(run["status"], "rejected")
        self.assertNotIn("super-secret-value", run["original_text"])

    async def test_menu_home_is_stable_for_start_and_menu(self):
        first, second = FakeMessage(705), FakeMessage(705)
        await self.main.cmd_menu(*command(first, []))
        await self.main.cmd_menu(*command(second, []))
        self.assertEqual(first.replies[0][0], second.replies[0][0])
        self.assertEqual(
            first.replies[0][1]["reply_markup"].to_dict(),
            second.replies[0][1]["reply_markup"].to_dict(),
        )

    async def test_menu_pending_new_task_uses_same_product_command(self):
        query = FakeQuery("menu:ask:newtask", 706)
        await self.main.handle_menu(SimpleNamespace(callback_query=query), SimpleNamespace(bot=AsyncMock()))
        self.assertEqual(self.main.MENU_PENDING[(-999, 706)], "newtask")
        message = FakeMessage(706, "Подготовить презентацию из меню #event")
        result = {"title": "Подготовить презентацию из меню", "dept": "event", "kind": "ops", "board": "dept"}
        with patch.object(self.main.llm, "newtask", new=AsyncMock(return_value=result)) as newtask_llm, \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.on_private_message(SimpleNamespace(effective_message=message), SimpleNamespace(bot=AsyncMock()))
        self.assertEqual(newtask_llm.await_args.kwargs["text"], message.text)
        self.assertIsNotNone(self.main.db.one("SELECT * FROM tasks WHERE title=?", result["title"]))
        self.assertNotIn((-999, 706), self.main.MENU_PENDING)

    async def test_menu_lists_have_pagination(self):
        for index in range(9):
            self.main.db.ops.create("idea", {"text": f"Идея пагинации {index}", "dept": "event"}, actor_id=1)
        first = FakeQuery("menu:list:ideas:0", 707)
        await self.main.handle_menu(SimpleNamespace(callback_query=first), SimpleNamespace(bot=AsyncMock()))
        markup = first.edit_kwargs[-1]["reply_markup"]
        callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
        self.assertIn("menu:list:ideas:1", callbacks)
        second = FakeQuery("menu:list:ideas:1", 707)
        await self.main.handle_menu(SimpleNamespace(callback_query=second), SimpleNamespace(bot=AsyncMock()))
        callbacks = [button.callback_data for row in second.edit_kwargs[-1]["reply_markup"].inline_keyboard for button in row]
        self.assertIn("menu:list:ideas:0", callbacks)

    async def test_menu_stale_status_button_does_not_overwrite_task(self):
        tid = self.main.db.add_task(title="Задача устаревшей кнопки", actor_id=1)
        task = self.main.db.ops.get("task", tid)
        self.main.db.ops.update("task", tid, {"title": "Новое название"}, actor_id=2, expected_version=task["version"])
        query = FakeQuery(f"menu:status:{tid}:{task['version']}:doing:all:0", 708)
        await self.main.handle_menu(SimpleNamespace(callback_query=query), SimpleNamespace(bot=AsyncMock()))
        current = self.main.db.ops.get("task", tid)
        self.assertEqual(current["title"], "Новое название")
        self.assertEqual(current["status"], "todo")
        self.assertIn("Карточка уже изменена", query.edits[-1])

    async def test_menu_status_button_updates_task_and_audit(self):
        tid = self.main.db.add_task(title="Задача рабочей кнопки", actor_id=1)
        task = self.main.db.ops.get("task", tid)
        query = FakeQuery(f"menu:status:{tid}:{task['version']}:doing:all:0", 709)
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.handle_menu(SimpleNamespace(callback_query=query), SimpleNamespace(bot=AsyncMock()))
        self.assertEqual(self.main.db.ops.get("task", tid)["status"], "doing")
        history = self.main.db.ops.history("task", tid)[0]
        self.assertEqual(history["source"], "menu:status")
        self.assertEqual(history["actor_id"], 709)
        self.assertIn("Статус обновлён", query.edits[-1])

    async def test_checkin_kb_creates_searches_deduplicates_and_archives(self):
        message = FakeMessage(710)
        args = [
            "kb", "Партнёры", "|", "Как", "согласовать", "спикера?", "|",
            "Через", "куратора", "и", "форму", "https://example.com/form.", "|",
            "Регламент", "v2", "#event",
        ]
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_checkin(*command(message, args))
        item = self.main.db.one("SELECT * FROM knowledge_items WHERE question=?", "Как согласовать спикера?")
        self.assertIsNotNone(item)
        saved = self.main.db.ops.get("knowledge_item", item["id"])
        self.assertEqual(saved["category"], "Партнёры")
        self.assertEqual(saved["source"], "Регламент v2")
        self.assertEqual(saved["links"], ["https://example.com/form"])
        self.assertEqual(saved["dept"], "event")
        self.assertEqual(saved["author_user_id"], 710)
        history = self.main.db.ops.history("knowledge_item", item["id"])
        self.assertEqual(history[0]["action"], "create")
        self.assertEqual(history[0]["source"], "command:checkin:kb")
        self.assertEqual(history[0]["actor_id"], 710)

        search = FakeMessage(710)
        await self.main.cmd_kb(*command(search, ["КАК", "СОГЛАСОВАТЬ", "#event"]))
        self.assertIn(item["id"], search.replies[-1][0])
        self.assertIn("Партнёры", search.replies[-1][0])

        before = self.main.db.one("SELECT COUNT(*) n FROM knowledge_items")["n"]
        duplicate = FakeMessage(710)
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()) as refresh:
            await self.main.cmd_checkin(*command(duplicate, args))
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM knowledge_items")["n"], before)
        self.assertEqual(refresh.await_count, 0)
        self.assertIn("Такой материал уже есть", duplicate.replies[-1][0])

        archive = FakeMessage(710)
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_kb(*command(archive, [item["id"], "archive"]))
        archived = self.main.db.ops.get("knowledge_item", item["id"])
        self.assertEqual(archived["state"], "archive")
        self.assertEqual(archived["version"], saved["version"] + 1)
        self.assertEqual(
            self.main.db.ops.history("knowledge_item", item["id"])[0]["source"],
            "command:kb",
        )
        self.assertIn("Состояние: архив", archive.replies[-1][0])
        hidden = FakeMessage(710)
        await self.main.cmd_kb(*command(hidden, ["согласовать", "спикера"]))
        self.assertNotIn(item["id"], hidden.replies[-1][0])
        included = FakeMessage(710)
        await self.main.cmd_kb(*command(included, ["all", "согласовать", "спикера"]))
        self.assertIn(item["id"], included.replies[-1][0])

    async def test_checkin_speaker_uses_speaker_category(self):
        message = FakeMessage(711)
        args = ["speaker", "Иван", "Тестовый", "|", "AI", "в", "образовании", "|", "Рекомендация", "#mkt"]
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_checkin(*command(message, args))
        item = self.main.db.one("SELECT * FROM knowledge_items WHERE question=?", "Иван Тестовый")
        self.assertIsNotNone(item)
        self.assertEqual(item["category"], "Спикеры")
        saved = self.main.db.ops.get("knowledge_item", item["id"])
        self.assertEqual(saved["content"], "AI в образовании")
        self.assertEqual(saved["dept"], "mkt")
        speakers = FakeMessage(711)
        await self.main.cmd_kb(*command(speakers, ["speaker", "тестовый"]))
        self.assertIn(item["id"], speakers.replies[-1][0])

    async def test_checkin_invalid_input_and_person_do_not_write(self):
        knowledge_before = self.main.db.one("SELECT COUNT(*) n FROM knowledge_items")["n"]
        people_before = self.main.db.one("SELECT COUNT(*) n FROM people")["n"]
        unknown = FakeMessage(712)
        await self.main.cmd_checkin(*command(unknown, ["unknown", "данные"]))
        self.assertIn("Запись не размещена", unknown.replies[-1][0])
        incomplete = FakeMessage(712)
        await self.main.cmd_checkin(*command(incomplete, ["kb", "Только", "категория"]))
        self.assertIn("Формат:", incomplete.replies[-1][0])
        person = FakeMessage(712)
        await self.main.cmd_checkin(*command(person, ["person", "Новый", "участник", "new@example.com"]))
        self.assertIn("ничего не изменила", person.replies[-1][0])
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM knowledge_items")["n"], knowledge_before)
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM people")["n"], people_before)

    async def test_checkin_routes_event_and_artifact_to_existing_handlers(self):
        message = FakeMessage(713)
        with patch.object(self.main, "cmd_event", new=AsyncMock()) as event_handler, \
             patch.object(self.main, "cmd_artifact", new=AsyncMock()) as artifact_handler:
            update, ctx = command(message, ["event", "Открытая", "лекция", "20.12", "open"])
            await self.main.cmd_checkin(update, ctx)
            self.assertEqual(event_handler.await_args.args[1].args, ["add", "Открытая", "лекция", "20.12", "open"])
            update, ctx = command(message, ["artifact", "https://example.com/doc", "Регламент", "event"])
            await self.main.cmd_checkin(update, ctx)
            self.assertEqual(
                artifact_handler.await_args.args[1].args,
                ["https://example.com/doc", "Регламент", "event"],
            )
        self.assertIsNone(self.main.db.one("SELECT * FROM events WHERE title=?", "Открытая лекция"))

    async def test_terminal_knowledge_fallback_does_not_call_llm_or_write(self):
        item = self.main.db.ops.create("knowledge_item", {
            "category": "Общее", "question": "Материал для терминала", "content": "Тестовый ответ",
        }, actor_id=1)
        before = self.main.db.one("SELECT COUNT(*) n FROM knowledge_items")["n"]
        message = FakeMessage(714)
        update, ctx = command(message, ["покажи", "базу", "знаний"])
        with patch.object(self.main.llm, "terminal", new=AsyncMock()) as terminal_llm:
            await self.main.cmd_terminal(update, ctx)
        self.assertEqual(terminal_llm.await_count, 0)
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM knowledge_items")["n"], before)
        self.assertIn(item["id"], message.replies[-1][0])
        self.assertIn("Маршрут: /kb", message.replies[-1][0])

    async def test_menu_lists_knowledge_and_pending_checkin_uses_product_command(self):
        item = self.main.db.ops.create("knowledge_item", {
            "category": "Документы", "question": "Материал для меню", "content": "Ответ из меню",
        }, actor_id=1)
        listing = FakeQuery("menu:list:kb:0", 715)
        await self.main.handle_menu(SimpleNamespace(callback_query=listing), SimpleNamespace(bot=AsyncMock()))
        self.assertIn(item["id"], listing.edits[-1])
        self.assertIn("Документы", listing.edits[-1])

        query = FakeQuery("menu:ask:checkin", 715)
        await self.main.handle_menu(SimpleNamespace(callback_query=query), SimpleNamespace(bot=AsyncMock()))
        self.assertEqual(self.main.MENU_PENDING[(-999, 715)], "checkin")
        message = FakeMessage(715, "kb Программа | Где шаблон из меню? | В документах | Справочник")
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            handled = await self.main.on_private_message(
                SimpleNamespace(effective_message=message), SimpleNamespace(bot=AsyncMock()),
            )
        self.assertIsNone(handled)
        saved = self.main.db.one("SELECT * FROM knowledge_items WHERE question=?", "Где шаблон из меню?")
        self.assertIsNotNone(saved)
        self.assertEqual(saved["category"], "Программа")
        self.assertNotIn((-999, 715), self.main.MENU_PENDING)

    async def test_motivation_library_random_quote_disable_and_existing_video_note(self):
        message = FakeMessage(720)
        args = ["add", "quote", "|", "Спикер", "Теста", "|", "Делайте", "важное", "видимым", "|", "команда,фокус"]
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_motivation(*command(message, args))
        item = self.main.db.one("SELECT * FROM motivations WHERE text=?", "Делайте важное видимым")
        self.assertIsNotNone(item)
        saved = self.main.db.ops.get("motivation", item["id"])
        self.assertEqual(saved["author_name"], "Спикер Теста")
        self.assertEqual(saved["tags"], ["команда", "фокус"])
        self.assertEqual(self.main.db.ops.history("motivation", item["id"])[0]["actor_id"], 720)

        random_message = FakeMessage(720)
        with patch.object(self.main.random, "choice", return_value=saved):
            await self.main.cmd_motivation(*command(random_message, []))
        self.assertIn("Делайте важное видимым", random_message.replies[-1][0])
        self.assertIn("Спикер Теста", random_message.replies[-1][0])

        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_motivation(*command(FakeMessage(720), [item["id"], "off"]))
        disabled = self.main.db.ops.get("motivation", item["id"])
        self.assertEqual(disabled["active"], 0)
        self.assertEqual(disabled["version"], 2)

        video = self.main.db.ops.create("motivation", {
            "kind": "video_note", "author_name": "Лид", "file_id": "existing-video-file-id", "active": 1,
        }, actor_id=1)
        video_message = FakeMessage(720)
        video_message.reply_video_note = AsyncMock()
        with patch.object(self.main.random, "choice", return_value=video):
            await self.main.cmd_motivation(*command(video_message, []))
        video_message.reply_video_note.assert_awaited_once_with("existing-video-file-id")

    async def test_sanction_add_close_and_confirmed_cancel(self):
        self.main.db.ops.create("person", {
            "user_id": 7200, "username": "sanctionivan", "name": "Иван Санкция",
        })
        before = self.main.db.one("SELECT COUNT(*) n FROM sanctions")["n"]
        unknown = FakeMessage(721)
        await self.main.cmd_sanction(*command(unknown, ["add", "@missingperson", "Основание"]))
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM sanctions")["n"], before)
        self.assertIn("не найден", unknown.replies[-1][0])

        message = FakeMessage(721)
        args = ["add", "@sanctionivan", "Пропуск", "планёрки", "|", "Предупреждение", "|",
                "Первый", "случай", "|", "https://example.com/evidence"]
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_sanction(*command(message, args))
        item = self.main.db.one("SELECT * FROM sanctions WHERE user_id=?", 7200)
        self.assertIsNotNone(item)
        self.assertEqual(item["state"], "active")
        self.assertEqual(item["reason"], "Пропуск планёрки")
        self.assertEqual(item["measure"], "Предупреждение")
        self.assertEqual(item["author_user_id"], 721)
        self.assertIsNotNone(item["date"])

        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_sanction(*command(FakeMessage(721), [item["id"], "закрыть,", "замечание", "устранено"]))
        closed = self.main.db.ops.get("sanction", item["id"])
        self.assertEqual(closed["state"], "closed")
        self.assertIn("замечание устранено", closed["comment"])
        self.assertEqual(self.main.db.ops.history("sanction", item["id"])[0]["source"], "command:sanction")

        cancel_message = FakeMessage(721)
        await self.main.cmd_sanction(*command(cancel_message, [item["id"], "отменить", "внесено", "ошибочно"]))
        markup = cancel_message.replies[-1][1]["reply_markup"]
        token = markup.inline_keyboard[0][0].callback_data.split(":")[1]
        confirmed = FakeQuery(f"confirm:{token}:yes", 721)
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.handle_confirmation(SimpleNamespace(callback_query=confirmed), SimpleNamespace())
        cancelled = self.main.db.ops.get("sanction", item["id"])
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(self.main.db.ops.history("sanction", item["id"])[0]["source"], "confirm:sanction_cancel")

    async def test_metric_add_update_dashboard_and_export(self):
        message = FakeMessage(722)
        args = ["add", "Активные", "участники", "теста", "|", "42", "|", "человек", "|",
                "2026-12", "|", "Отчёт", "|", "https://example.com/metric"]
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_metric(*command(message, args))
        item = self.main.db.one("SELECT * FROM metrics WHERE name=?", "Активные участники теста")
        self.assertIsNotNone(item)
        saved = self.main.db.ops.get("metric", item["id"])
        self.assertEqual(saved["value"], "42")
        self.assertEqual(saved["unit"], "человек")
        self.assertEqual(saved["links"], ["https://example.com/metric"])

        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_metric(*command(FakeMessage(722), [item["id"], "значение", "45"]))
        updated = self.main.db.ops.get("metric", item["id"])
        self.assertEqual(updated["value"], "45")
        self.assertEqual(updated["version"], 2)
        self.assertEqual(self.main.db.ops.history("metric", item["id"])[0]["actor_id"], 722)

        overview = FakeMessage(722)
        with patch.object(self.main.meeting_service, "sync", return_value={}):
            await self.main.cmd_metrics(*command(overview, []))
        self.assertIn("Активные участники теста: 45 человек", overview.replies[-1][0])
        self.assertIn("Обновление источников", overview.replies[-1][0])
        self.assertIn("https://example.com/metric", overview.replies[-1][0])
        payload = self.main.exporter.build_payload(self.main.db, self.main.SEED, [])
        for key in ("motivations", "sanctions", "metrics", "activity"):
            self.assertIn(key, payload)
        self.assertIn(item["id"], [metric["id"] for metric in payload["metrics"]])

    def test_remember_person_links_manual_card_without_duplicate(self):
        manual = self.main.db.ops.create("person", {
            "user_id": -987654, "username": "user987654", "name": "Черновая карточка",
            "dept": "event", "position": "Координатор",
        })
        linked = self.main.remember_person(FakeUser(987654))
        self.assertEqual(linked["user_id"], 987654)
        self.assertEqual(linked["position"], "Координатор")
        self.assertIsNone(self.main.db.ops.get("person", manual["user_id"]))
        self.assertEqual(self.main.db.ops.history("person", 987654)[0]["source"], "telegram:link")

    async def test_activity_collection_and_zk_report_do_not_create_sanctions(self):
        self.main.db.ops.create("chat", {
            "chat_id": -100777, "title": "Тестовый чат ЗК", "kind": "focus", "dept": "zk",
        })
        before_sanctions = self.main.db.one("SELECT COUNT(*) n FROM sanctions")["n"]

        def group_message(user_id, message_id, text=None, voice=False):
            message = FakeMessage(user_id, text)
            message.chat_id = -100777
            message.message_id = message_id
            message.chat = SimpleNamespace(title="Тестовый чат ЗК", type="group")
            message.date = self.main.datetime.now(self.main.TZ)
            message.voice = SimpleNamespace(file_id="voice-id") if voice else None
            message.video_note = None
            return message

        first = group_message(730, 1, "Обсуждаем программу")
        await self.main.on_message(SimpleNamespace(effective_message=first), SimpleNamespace(bot=AsyncMock()))
        second = group_message(731, 2, voice=True)
        second.reply_to_message = SimpleNamespace(message_id=1)
        await self.main.on_message(SimpleNamespace(effective_message=second), SimpleNamespace(bot=AsyncMock()))
        await self.main.on_message(SimpleNamespace(effective_message=second), SimpleNamespace(bot=AsyncMock()))
        events = self.main.db.q("SELECT * FROM activity_events WHERE chat_id=?", -100777)
        self.assertEqual(len(events), 2)
        self.assertEqual([event["kind"] for event in events], ["text", "voice"])
        self.assertIsNone(self.main.db.one("SELECT * FROM messages WHERE chat_id=? AND message_id=2", -100777))

        report = FakeMessage(732)
        await self.main.cmd_activity(*command(report, ["zk", "week"]))
        body = report.replies[-1][0]
        self.assertIn("Тестовый чат ЗК", body)
        self.assertIn("Сообщения: 2", body)
        self.assertIn("участники: 2", body)
        self.assertIn("голосовые/кружки: 1", body)
        self.assertIn("ответы: 1", body)
        self.assertIn("не KPI", body)
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM sanctions")["n"], before_sanctions)

    async def test_menu_metric_pending_and_new_categories(self):
        query = FakeQuery("menu:ask:metric_add", 733)
        await self.main.handle_menu(SimpleNamespace(callback_query=query), SimpleNamespace(bot=AsyncMock()))
        self.assertEqual(self.main.MENU_PENDING[(-999, 733)], "metric_add")
        message = FakeMessage(733, "Метрика из меню | 51 | единиц | 2026-12 | Отчёт | https://example.com/menu-metric")
        with patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.on_private_message(SimpleNamespace(effective_message=message), SimpleNamespace(bot=AsyncMock()))
        self.assertIsNotNone(self.main.db.one("SELECT * FROM metrics WHERE name=?", "Метрика из меню"))
        self.assertNotIn((-999, 733), self.main.MENU_PENDING)
        metrics_title, metrics_markup = self.main.menu_category("metrics")
        self.assertIn("Метрики", metrics_title)
        callbacks = [button.callback_data for row in metrics_markup.inline_keyboard for button in row]
        self.assertIn("menu:read:metrics", callbacks)
        self.assertIn("menu:read:activity", callbacks)
        _, more_markup = self.main.menu_category("more")
        more_callbacks = [button.callback_data for row in more_markup.inline_keyboard for button in row]
        self.assertIn("menu:read:motivation", more_callbacks)
        self.assertIn("menu:read:sanctions", more_callbacks)

    @staticmethod
    def voice_source(message_id, user_id=740):
        download = SimpleNamespace(
            download_to_drive=AsyncMock(side_effect=lambda path: Path(path).write_bytes(b"OggS" + b"voice")),
        )
        media = SimpleNamespace(
            duration=12, file_size=100, file_unique_id=f"voice-unique-{message_id}",
            get_file=AsyncMock(return_value=download),
        )
        return SimpleNamespace(
            chat_id=-999, message_id=message_id, from_user=FakeUser(user_id),
            voice=media, audio=None, text=None, caption=None,
        )

    async def test_voice_transcribes_analyzes_and_cached_repeat_does_not_duplicate(self):
        source = self.voice_source(8801)
        llm_result = {
            "summary": ["Назначена задача и есть сомнительное решение"],
            "items": [
                {"type": "task", "title": "Задача из голосового теста", "dept": "event", "confidence": 0.95},
                {"type": "decision", "title": "Сомнительное решение из голосового", "confidence": 0.7},
            ],
        }
        with patch.object(self.main.speechkit, "transcribe", new=AsyncMock(return_value="Текст голосового теста")) as transcribe, \
             patch.object(self.main.llm, "planerka", new=AsyncMock(return_value=llm_result)) as planerka, \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            first = FakeMessage(740)
            first.reply_to_message = source
            await self.main.cmd_voice(*command(first, []))
            row = self.main.db.one("SELECT * FROM voice_transcriptions WHERE chat_id=? AND message_id=?", -999, 8801)
            self.assertEqual(row["text"], "Текст голосового теста")
            self.assertIsNotNone(row["analysis_json"])
            task = self.main.db.one("SELECT * FROM tasks WHERE title=?", "Задача из голосового теста")
            self.assertEqual(task["source"], "voice")
            self.assertIn("на проверке S", first.replies[-1][0])
            self.assertEqual(transcribe.await_count, 1)
            self.assertEqual(planerka.await_count, 1)
            tasks_count = self.main.db.one("SELECT COUNT(*) n FROM tasks")["n"]
            decisions_count = self.main.db.one("SELECT COUNT(*) n FROM decisions")["n"]

            repeated = FakeMessage(740)
            repeated.reply_to_message = source
            await self.main.cmd_voice(*command(repeated, []))
            self.assertEqual(transcribe.await_count, 1)
            self.assertEqual(planerka.await_count, 1)
            self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM tasks")["n"], tasks_count)
            self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM decisions")["n"], decisions_count)
            self.assertIn("повторный SpeechKit, LLM и запись объектов не выполнялись", repeated.replies[-1][0])

    async def test_voice_followup_is_saved_and_not_delivered_twice(self):
        source = self.voice_source(8802)
        self.main.save_transcription(self.main.db, source, "Итоги конкретной встречи")
        with patch.object(self.main, "process_followup", new=AsyncMock(return_value={"id": "F990"})) as followup:
            first = FakeMessage(741)
            first.reply_to_message = source
            await self.main.cmd_voice(*command(first, ["M999"]))
            row = self.main.db.one("SELECT * FROM voice_transcriptions WHERE message_id=?", 8802)
            self.assertEqual(row["followup_id"], "F990")
            repeated = FakeMessage(741)
            repeated.reply_to_message = source
            await self.main.cmd_voice(*command(repeated, ["M999"]))
            self.assertEqual(followup.await_count, 1)
            self.assertIn("Повторная доставка", repeated.replies[-1][0])

    async def test_terminal_uses_saved_voice_text_and_requires_voice_first(self):
        source = self.voice_source(8803, user_id=742)
        self.main.save_transcription(self.main.db, source, "пришли актуальные задачи")
        message = FakeMessage(742)
        message.reply_to_message = source
        with patch.object(self.main.llm, "terminal", new=AsyncMock()) as terminal_llm:
            await self.main.cmd_terminal(*command(message, []))
        self.assertEqual(terminal_llm.await_count, 0)
        self.assertIn("Маршрут: /tasks", message.replies[-1][0])
        run = self.main.db.one("SELECT * FROM terminal_runs WHERE actor_id=? ORDER BY id DESC LIMIT 1", 742)
        self.assertEqual(run["original_text"], "пришли актуальные задачи")

        missing = FakeMessage(742)
        missing.reply_to_message = self.voice_source(8804, user_id=742)
        with patch.object(self.main.llm, "terminal", new=AsyncMock()) as terminal_llm:
            await self.main.cmd_terminal(*command(missing, []))
        self.assertEqual(terminal_llm.await_count, 0)
        self.assertIn("Сначала ответьте /voice", missing.replies[-1][0])

    async def test_voice_llm_failure_keeps_transcript_and_menu_has_hint(self):
        source = self.voice_source(8805, user_id=743)
        message = FakeMessage(743)
        message.reply_to_message = source
        with patch.object(self.main.speechkit, "transcribe", new=AsyncMock(return_value="Сохранить текст при ошибке")), \
             patch.object(self.main.llm, "planerka", new=AsyncMock(side_effect=RuntimeError("test error"))):
            await self.main.cmd_voice(*command(message, []))
        row = self.main.db.one("SELECT * FROM voice_transcriptions WHERE message_id=?", 8805)
        self.assertEqual(row["text"], "Сохранить текст при ошибке")
        self.assertIsNone(row["analysis_json"])
        self.assertIn("сохранена, но автоматический разбор не удался", message.replies[-1][0])

        _, markup = self.main.menu_category("meetings")
        callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
        self.assertIn("menu:read:voice_hint", callbacks)
        query = FakeQuery("menu:read:voice_hint", 743)
        await self.main.handle_menu(SimpleNamespace(callback_query=query), SimpleNamespace(bot=AsyncMock()))
        self.assertIn("/voice M101", query.edits[-1])

    async def test_long_voice_runs_in_background_and_sends_full_text_file(self):
        source = self.voice_source(8900)
        source.voice.duration = 65
        message = FakeMessage(744)
        message.reply_to_message = source
        update, ctx = command(message, [])
        tasks = []
        ctx.application = SimpleNamespace(create_task=lambda coroutine, update=None: tasks.append(coroutine))
        transcript = "Длинная расшифровка встречи. " * 100
        with patch.object(self.main.speechkit, "transcribe", new=AsyncMock(return_value=transcript)) as transcribe:
            await self.main.cmd_voice(update, ctx)
            self.assertEqual(transcribe.await_count, 0)
            self.assertEqual(len(tasks), 1)
            self.assertIn("в фоне", message.replies[0][0])
            with patch.object(self.main.llm, "planerka", new=AsyncMock(return_value={"summary": ["Готово"], "items": []})), \
                 patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
                await tasks.pop()
        self.assertEqual(transcribe.await_count, 1)
        row = self.main.db.one("SELECT * FROM voice_transcriptions WHERE message_id=?", 8900)
        self.assertEqual(row["text"], transcript.strip())
        self.assertIsNotNone(row["analysis_json"])
        self.assertIn("Показано начало", message.replies[-1][0])
        self.assertEqual(ctx.bot.send_document.await_count, 1)
        self.assertNotIn((source.chat_id, source.message_id), self.main.VOICE_PENDING)

    async def test_long_voice_short_text_gets_txt_and_repeat_uses_cache(self):
        source = self.voice_source(8901)
        source.voice.duration = 45
        message = FakeMessage(745)
        message.reply_to_message = source
        update, ctx = command(message, [])
        tasks = []
        ctx.application = SimpleNamespace(create_task=lambda coroutine, update=None: tasks.append(coroutine))
        with patch.object(self.main.speechkit, "transcribe", new=AsyncMock(return_value="Короткая расшифровка длинной записи")) as transcribe, \
             patch.object(self.main.llm, "planerka", new=AsyncMock(return_value={"summary": [], "items": []})) as planerka, \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
            await self.main.cmd_voice(update, ctx)
            await tasks.pop()
            self.assertEqual(ctx.bot.send_document.await_count, 1)
            repeated = FakeMessage(745)
            repeated.reply_to_message = source
            repeated_update, repeated_ctx = command(repeated, [])
            await self.main.cmd_voice(repeated_update, repeated_ctx)
            self.assertEqual(transcribe.await_count, 1)
            self.assertEqual(planerka.await_count, 1)
            self.assertEqual(repeated_ctx.bot.send_document.await_count, 1)
            self.assertIn("Показан сохранённый разбор", repeated.replies[-1][0])
        self.assertEqual(self.main.db.one("SELECT COUNT(*) n FROM voice_transcriptions WHERE message_id=?", 8901)["n"], 1)

    async def test_long_voice_planerka_sends_txt_without_transcribing_again(self):
        source = self.voice_source(8902)
        source.voice.duration = 45
        message = FakeMessage(746)
        message.reply_to_message = source
        update, ctx = command(message, [])
        tasks = []
        ctx.application = SimpleNamespace(create_task=lambda coroutine, update=None: tasks.append(coroutine))
        with patch.object(self.main.speechkit, "transcribe", new=AsyncMock(return_value="Текст длинной планёрки")) as transcribe:
            await self.main.cmd_voice(update, ctx)
            with patch.object(self.main.llm, "planerka", new=AsyncMock(return_value={"summary": [], "items": []})), \
                 patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
                await tasks.pop()
            self.assertEqual(ctx.bot.send_document.await_count, 1)
            planerka_message = FakeMessage(746)
            planerka_message.reply_to_message = source
            planerka_update, planerka_ctx = command(planerka_message, [])
            with patch.object(self.main.llm, "planerka", new=AsyncMock(return_value={"summary": [], "items": []})), \
                 patch.object(self.main, "notify_heads", new=AsyncMock()), \
                 patch.object(self.main, "refresh_dashboard", new=AsyncMock()):
                await self.main.cmd_planerka(planerka_update, planerka_ctx)
            self.assertEqual(transcribe.await_count, 1)
            self.assertEqual(planerka_ctx.bot.send_document.await_count, 1)

    async def test_dashboard_command_adds_only_https_miniapp_button(self):
        dashboard_url = "https://dashboard.example.ru/"
        miniapp_url = "https://dashboard.example.ru/mini/"
        message = FakeMessage(747)
        with patch.dict(self.main.CFG, {"dashboard": {"url": dashboard_url, "miniapp_url": miniapp_url}}):
            await self.main.cmd_dashboard(*command(message, []))
        text, kwargs = message.replies[-1]
        self.assertIn(dashboard_url, text)
        self.assertIn("канбан задач", text)
        button = kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "Открыть Mini App")
        self.assertEqual(button.web_app.url, miniapp_url)

        for index, invalid_url in enumerate(("", "http://dashboard.example.ru/mini/"), start=748):
            with self.subTest(miniapp_url=invalid_url):
                plain_message = FakeMessage(index)
                with patch.dict(self.main.CFG, {"dashboard": {"url": dashboard_url, "miniapp_url": invalid_url}}):
                    await self.main.cmd_dashboard(*command(plain_message, []))
                plain_text, plain_kwargs = plain_message.replies[-1]
                self.assertEqual(plain_text, dashboard_url)
                self.assertNotIn("reply_markup", plain_kwargs)

    async def test_followup_batch_uses_planerka_analysis_and_keeps_evidence(self):
        chat_id = -987654
        message_id = 46001
        text = "#followup 15.12 | Планёрка лидов\n• Выполнить отдельное поручение"
        self.main.db.x("UPDATE messages SET processed=1 WHERE processed=0")
        self.main.db.ops.create("chat", {"chat_id": chat_id, "title": "Тест фоллоу-апа", "kind": "heads"})
        self.main.db.x(
            "INSERT INTO messages (chat_id,message_id,user_id,ts,text,processed) VALUES (?,?,?,?,?,0)",
            chat_id, message_id, 1, "2026-12-17T20:54:41+03:00", text,
        )
        analysis = {"summary": [], "items": [{
            "type": "task", "title": "Поручение из автоматического фоллоу-апа", "dept": "event",
            "board": "dept", "confidence": 0.95,
        }]}
        with patch.object(self.main, "analyze_transcript", new=AsyncMock(return_value=analysis)) as analyze, \
             patch.object(self.main.llm, "extract", new=AsyncMock()) as regular_extract, \
             patch.object(self.main, "refresh_dashboard", new=AsyncMock()) as refresh:
            await self.main.process_batches(SimpleNamespace())
        analyze.assert_awaited_once_with(text)
        regular_extract.assert_not_awaited()
        refresh.assert_awaited_once()
        task = self.main.db.one("SELECT * FROM tasks WHERE title=?", "Поручение из автоматического фоллоу-апа")
        self.assertEqual(task["board"], "dept")
        self.assertEqual(task["source"], "chat")
        self.assertEqual(task["message_id"], message_id)
        self.assertEqual(self.main.db.one(
            "SELECT processed FROM messages WHERE chat_id=? AND message_id=?", chat_id, message_id,
        )["processed"], 1)

    async def test_structured_followup_preserves_section_owners_without_llm(self):
        text = """#followup 15.12 | Планёрка лидов

🐝 Лиза
• Посмотреть лонглист Speakers
• Отправить 5–7 приглашений спикерам

🐙 Вика
• Провести онбординг трёх новичков

💻 Инсаф
• Посчитать стоимость Яндекс.Клауда до 10.01 и отметить Диму К.

🚗 Полина Н.
• Собрать прототип платформы
"""
        people = [
            {"name": "Лиза Ходус", "username": None, "dept": "lead", "role": "head"},
            {"name": "Вика Гливина", "username": None, "dept": "event", "role": "lead"},
            {"name": "Инсаф Мингазов", "username": None, "dept": "it", "role": "lead"},
        ]
        with patch.object(self.main.db, "q", return_value=people), \
             patch.object(self.main.llm, "planerka", new=AsyncMock()) as planerka:
            result = await self.main.analyze_transcript(text)
        planerka.assert_not_awaited()
        self.assertEqual(len(result["items"]), 5)
        self.assertEqual(result["items"][0]["owner"], "Лиза Ходус")
        self.assertEqual(result["items"][0]["dept"], "lead")
        self.assertEqual(result["items"][2]["owner"], "Вика Гливина")
        self.assertEqual(result["items"][2]["dept"], "event")
        self.assertEqual(result["items"][3]["owner"], "Инсаф Мингазов")
        self.assertEqual(result["items"][3]["due"], "2027-01-10")
        self.assertEqual(result["items"][4]["owner"], "Полина Негробова")
        self.assertEqual(result["items"][4]["dept"], "intl")

    async def test_planerka_typed_arrays_are_normalized_to_items(self):
        real_llm = object.__new__(self.main.LLM)
        real_llm.planerka_model = "full-model"
        real_llm._json = AsyncMock(return_value={
            "tasks": [{"title": "Задача из typed-массива", "dept": "event", "confidence": 0.9}],
            "decisions": [{"title": "Решение из typed-массива", "confidence": 0.9}],
            "meetings": [], "events": [], "status_updates": [], "summary": ["Итог"],
        })
        result = await real_llm.planerka(text="Текст", depts="", people="", projects="", events="", open_tasks="")
        self.assertEqual([item["type"] for item in result["items"]], ["task", "decision"])
        self.assertEqual(result["items"][0]["title"], "Задача из typed-массива")
        self.assertEqual(result["summary"], ["Итог"])
        prompt = real_llm._json.await_args.args[0]
        self.assertIn('"tasks"', prompt)
        self.assertIn("ИЗ ТЕКСТА ПЛАНЁРКИ", prompt)
        self.assertEqual(real_llm._json.await_args.kwargs["model"], "full-model")

    async def test_planerka_uses_full_model_without_changing_chat_extraction(self):
        with patch("bot.llm.AsyncOpenAI"):
            real_llm = self.main.LLM({"api_key": "test", "model": "gpt://folder/aliceai-llm-flash"})
        self.assertEqual(real_llm.planerka_model, "gpt://folder/aliceai-llm")
        real_llm._json = AsyncMock(return_value={"items": [], "tasks": [], "summary": []})
        await real_llm.extract(chat_title="Чат", chat_kind="team", dept="event", depts="", people="",
                               projects="", events="", open_tasks="", messages="")
        self.assertNotIn("model", real_llm._json.await_args.kwargs)
        await real_llm.planerka(text="Текст", depts="", people="", projects="", events="", open_tasks="")
        self.assertEqual(real_llm._json.await_args.kwargs["model"], "gpt://folder/aliceai-llm")

    async def test_truncated_planerka_response_is_split_and_retried(self):
        text = "Поручение первое. Поручение второе. " * 35
        response = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content='{"items":['), finish_reason="length",
        )])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=AsyncMock(return_value=response),
        )))
        real_llm = object.__new__(self.main.LLM)
        real_llm.model = "test"
        real_llm.client = client
        with self.assertRaises(self.main.LLMTruncatedResponse):
            await real_llm._json("test")

        call_count = 0

        async def fake_planerka(**kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise self.main.LLMTruncatedResponse("length")
            index = call_count - 1
            return {"summary": [f"Часть {index}"], "items": [{"type": "task", "title": f"Задача {index}"}]}

        with patch.object(self.main.llm, "planerka", new=AsyncMock(side_effect=fake_planerka)) as planerka:
            analysis = await self.main.analyze_transcript(text)
        self.assertGreater(planerka.await_count, 2)
        self.assertEqual([item["title"] for item in analysis["items"]], [f"Задача {i}" for i in range(1, planerka.await_count)])
        self.assertEqual(analysis["summary"], [f"Часть {i}" for i in range(1, planerka.await_count)])

    def test_transcript_parts_preserve_all_words(self):
        text = "Первый фрагмент. Второй фрагмент. Третий фрагмент. " * 500
        parts = self.main.transcript_parts(text, limit=1000)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(part) <= 1000 for part in parts))
        self.assertEqual(" ".join(" ".join(parts).split()), " ".join(text.split()))

    def test_transcript_parts_default_limit_prevents_large_json_answers(self):
        text = "#followup | Планёрка\n" + "".join(f"• Выполнить поручение номер {i}\n" for i in range(100))
        parts = self.main.transcript_parts(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(part) <= 1800 for part in parts))
        self.assertEqual(" ".join(" ".join(parts).split()), " ".join(text.split()))


if __name__ == "__main__":
    unittest.main()
