import json
import tempfile
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.dashboard_api import DashboardAPIServer, TaskBoard, UserDirectory
from bot.db import DB, now_iso
from bot.operations import ConflictError, ValidationError


class DirectoryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("direction", {"code": "event", "name": "Мероприятия"})
        self.db.ops.create("person", {
            "user_id": 42, "username": "ivan", "name": "Иван", "email": None, "departments": [],
        })
        self.db.ops.create("person", {
            "user_id": 43, "username": "anna", "name": "Анна", "email": "anna@example.ru", "departments": [],
        })
        self.retry = AsyncMock()
        self.directory = UserDirectory(self.db, SimpleNamespace(retry_invitations=self.retry))

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    async def test_search_and_update_use_operations_audit(self):
        payload = self.directory.payload("анна")
        self.assertEqual([user["username"] for user in payload["users"]], ["anna"])
        result = await self.directory.update_user(42, {
            "version": 1, "name": "Иван Петров", "email": "IVAN@EXAMPLE.RU",
            "dept": "event", "departments": ["event"], "role": "lead", "contacts": "+7 900", "notes": "Координатор",
        })
        user = result["user"]
        self.assertEqual(user["email"], "ivan@example.ru")
        self.assertEqual(user["dept"], "event")
        self.assertEqual(user["departments"], ["event"])
        self.assertEqual(user["version"], 2)
        history = self.db.ops.history("person", 42)
        self.assertEqual(history[0]["source"], "dashboard:users")
        self.retry.assert_not_awaited()

    async def test_invalid_email_and_unknown_direction_are_rejected(self):
        with self.assertRaises(ValidationError):
            await self.directory.update_user(42, {"version": 1, "email": "not-an-email"})
        with self.assertRaises(ValidationError):
            await self.directory.update_user(42, {"version": 1, "dept": "missing"})
        self.assertEqual(self.db.ops.get("person", 42)["version"], 1)

    async def test_stale_version_returns_conflict(self):
        self.db.ops.update("person", 42, {"name": "Новое имя"}, expected_version=1)
        with self.assertRaises(ConflictError):
            await self.directory.update_user(42, {"version": 1, "name": "Старая правка"})

    async def test_email_update_retries_only_waiting_meeting_and_closes_review(self):
        meeting = self.db.ops.create("meeting", {
            "title": "Планёрка", "participants": ["@ivan"], "status": "planned",
            "invitations": [{"handle": "@ivan", "state": "missing_email", "error": "Нет email"}],
        })
        other = self.db.ops.create("meeting", {
            "title": "Другая встреча", "participants": ["@anna"], "status": "planned",
            "invitations": [{"handle": "@anna", "state": "sent", "email": "anna@example.ru"}],
        })
        self.db.x(
            "INSERT INTO suggestions (chat_id,payload,created_at,state) VALUES (?,?,?,?)", None,
            json.dumps({"item": {"type": "meeting_invitations", "meeting_id": meeting["uid"]}}), now_iso(), "open",
        )

        async def retry(meeting_id, actor_id=None, source="review:meeting"):
            current = self.db.ops.require("meeting", meeting_id)
            return self.db.ops.update("meeting", meeting_id, {
                "invitations": [{"handle": "@ivan", "state": "sent", "email": "ivan@example.ru"}],
            }, source=source, expected_version=current["version"])

        self.retry.side_effect = retry
        result = await self.directory.update_user(42, {"version": 1, "email": "ivan@example.ru"})
        self.assertEqual(result["invitations"], [{"meeting_id": meeting["uid"], "ok": True, "error": None}])
        self.retry.assert_awaited_once_with(meeting["uid"], source="dashboard:users")
        self.assertEqual(self.db.one("SELECT state FROM suggestions")["state"], "done")
        self.assertEqual(self.db.ops.get("meeting", other["uid"])["version"], 1)

    def test_schema_and_manual_member_creation(self):
        self.assertEqual(self.db.one("PRAGMA user_version")["user_version"], 12)
        result = self.directory.create_user({
            "name": "  Новый участник  ", "username": "@New_Member", "dept": "event",
            "position": "Координатор", "email": "NEW@EXAMPLE.RU", "phone": "+7 (900) 123-45-67",
            "education_program": "Менеджмент", "birth_date": "2004-02-29", "status": "hold",
        })
        user = result["user"]
        self.assertEqual(user["user_id"], -1)
        self.assertEqual(user["name"], "Новый участник")
        self.assertEqual(user["username"], "new_member")
        self.assertEqual(user["role"], "member")
        self.assertEqual(user["status"], "hold")
        self.assertIsNone(user["archived_at"])
        second = self.directory.create_user({"name": "Второй", "dept": "event"})["user"]
        self.assertEqual(second["user_id"], -2)
        self.assertEqual(second["status"], "tasks")
        self.assertEqual(self.db.ops.history("person", -1)[0]["source"], "dashboard:team")

    async def test_team_fields_archive_and_restore(self):
        result = await self.directory.update_user(42, {
            "version": 1, "position": "Координатор", "phone": "+7 900 123-45-67",
            "education_program": "Бизнес-информатика", "birth_date": "2003-12-16", "status": "hold",
        })
        self.assertEqual(result["user"]["position"], "Координатор")
        self.assertEqual(result["user"]["birth_date"], "2003-12-16")
        self.assertEqual(result["user"]["status"], "hold")
        archived = await self.directory.update_user(42, {"version": 2, "archived": True})
        self.assertTrue(archived["user"]["archived_at"])
        self.assertEqual(archived["user"]["version"], 3)
        restored = await self.directory.update_user(42, {"version": 3, "archived": False})
        self.assertIsNone(restored["user"]["archived_at"])
        history = self.db.ops.history("person", 42)
        self.assertEqual(history[0]["source"], "dashboard:team")

    def test_delete_user_uses_version_and_audit(self):
        invalid = [None, {}, {"version": True}, {"version": 0}, {"version": 1, "name": "Лишнее поле"}]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.directory.delete_user(42, data)
        result = self.directory.delete_user(42, {"version": 1})
        self.assertEqual(result["user"]["name"], "Иван")
        self.assertIsNone(self.db.ops.get("person", 42))
        history = self.db.ops.history("person", 42)
        self.assertEqual(history[0]["action"], "delete")
        self.assertEqual(history[0]["source"], "dashboard:team")

    async def test_invalid_team_fields_and_duplicate_username_are_rejected(self):
        invalid = [
            {"version": 1, "birth_date": "2023-02-29"},
            {"version": 1, "birth_date": "16.12.2003"},
            {"version": 1, "status": "away"},
            {"version": 1, "phone": "abc"},
            {"version": 1, "username": "anna"},
            {"version": 1, "archived": "yes"},
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                await self.directory.update_user(42, data)
        self.assertEqual(self.db.ops.get("person", 42)["version"], 1)
        with self.assertRaises(ValidationError):
            self.directory.create_user({"name": "Без направления"})
        with self.assertRaises(ValidationError):
            self.directory.create_user({"name": "Дубль", "dept": "event", "username": "ivan"})


class TaskBoardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("direction", {"code": "event", "name": "Event"})
        self.task = self.db.ops.create("task", {"title": "Подготовить планёрку", "status": "todo"})
        self.board = TaskBoard(self.db)

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def test_create_task_uses_shared_operations_and_audit(self):
        result = self.board.create({
            "title": "  Подготовить афишу  ", "dept": "event", "owner": " Анна ",
            "due": "2026-12-20", "kind": "project", "status": "backlog", "note": " Два варианта ",
        })
        task = result["task"]
        self.assertEqual(task["title"], "Подготовить афишу")
        self.assertEqual(task["owner"], "Анна")
        self.assertEqual(task["note"], "Два варианта")
        self.assertEqual(task["board"], "dept")
        self.assertEqual(task["kind"], "project")
        self.assertTrue(task["confirmed"])
        history = self.db.ops.history("task", task["id"])
        self.assertEqual(history[0]["source"], "dashboard:kanban")
        self.assertEqual(history[0]["action"], "create")

    def test_create_task_rejects_invalid_fields(self):
        invalid = [
            {"title": "", "dept": "event"},
            {"title": "Задача", "dept": "missing"},
            {"title": "Задача", "dept": "event", "due": "20.12.2026"},
            {"title": "Задача", "dept": "event", "due": 0},
            {"title": "Задача", "dept": "event", "kind": "recurring"},
            {"title": "Задача", "dept": "event", "status": "cancelled"},
            {"title": "Задача", "dept": "event", "unknown": "поле"},
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.board.create(data)
        self.assertEqual(len(self.db.ops.list("task")), 1)

    def details(self, **overrides):
        data = {
            "version": 1, "title": "Обновлённая задача", "dept": "event", "owner": " Анна ",
            "due": "2026-12-25", "kind": "project", "status": "done", "note": " Новый контекст ",
        }
        data.update(overrides)
        return data

    def test_update_details_uses_shared_operations_and_audit(self):
        result = self.board.update(self.task["id"], self.details())
        task = result["task"]
        self.assertEqual(task["title"], "Обновлённая задача")
        self.assertEqual(task["dept"], "event")
        self.assertEqual(task["owner"], "Анна")
        self.assertEqual(task["due"], "2026-12-25")
        self.assertEqual(task["kind"], "project")
        self.assertEqual(task["status"], "done")
        self.assertEqual(task["note"], "Новый контекст")
        self.assertEqual(task["version"], 2)
        self.assertTrue(task["done_at"])
        history = self.db.ops.history("task", self.task["id"])
        self.assertEqual(history[0]["source"], "dashboard:kanban")
        self.assertEqual(history[0]["changes"]["title"], {
            "from": "Подготовить планёрку", "to": "Обновлённая задача",
        })

    def test_update_details_rejects_invalid_fields(self):
        invalid = [
            {key: value for key, value in self.details().items() if key != "note"},
            self.details(unknown="поле"),
            self.details(title=""),
            self.details(dept="missing"),
            self.details(due="25.12.2026"),
            self.details(kind="recurring"),
            self.details(status="cancelled"),
            self.details(version=True),
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.board.update(self.task["id"], data)
        current = self.db.ops.get("task", self.task["id"])
        self.assertEqual((current["title"], current["version"]), ("Подготовить планёрку", 1))

    def test_update_details_stale_version_returns_current_task(self):
        self.db.ops.update("task", self.task["id"], {"title": "Правка из Telegram"}, expected_version=1)
        with self.assertRaises(ConflictError) as caught:
            self.board.update(self.task["id"], self.details())
        self.assertEqual(caught.exception.current["title"], "Правка из Telegram")
        self.assertEqual(caught.exception.current["version"], 2)

    def test_update_status_uses_versions_and_audit(self):
        result = self.board.update_status(self.task["id"], {"version": 1, "status": "doing"})
        self.assertEqual(result["task"]["status"], "doing")
        self.assertEqual(result["task"]["version"], 2)
        history = self.db.ops.history("task", self.task["id"])
        self.assertEqual(history[0]["source"], "dashboard:kanban")
        self.assertEqual(history[0]["changes"]["status"], {"from": "todo", "to": "doing"})

    def test_done_timestamp_is_set_and_cleared(self):
        done = self.board.update_status(self.task["id"], {"version": 1, "status": "done"})["task"]
        self.assertTrue(done["done_at"])
        reopened = self.board.update_status(self.task["id"], {"version": 2, "status": "backlog"})["task"]
        self.assertIsNone(reopened["done_at"])
        self.assertEqual(reopened["version"], 3)

    def test_invalid_status_or_version_preserves_task(self):
        invalid = [
            {"version": 1, "status": "cancelled"},
            {"version": True, "status": "doing"},
            {"version": 0, "status": "doing"},
            {"version": 1, "status": "doing", "title": "Лишнее поле"},
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.board.update_status(self.task["id"], data)
        current = self.db.ops.get("task", self.task["id"])
        self.assertEqual((current["status"], current["version"]), ("todo", 1))

    def test_stale_version_returns_current_task(self):
        self.db.ops.update("task", self.task["id"], {"status": "review"}, expected_version=1)
        with self.assertRaises(ConflictError) as caught:
            self.board.update_status(self.task["id"], {"version": 1, "status": "doing"})
        self.assertEqual(caught.exception.current["status"], "review")
        self.assertEqual(caught.exception.current["version"], 2)


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("person", {"user_id": 42, "username": "ivan", "name": "Иван"})
        self.db.ops.create("direction", {"code": "event", "name": "Event"})
        self.task = self.db.ops.create("task", {"title": "Задача канбана", "status": "todo"})
        self.server = DashboardAPIServer(
            self.db, SimpleNamespace(retry_invitations=AsyncMock()), host="127.0.0.1", port=0,
        ).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.db.c.close()
        self.tmp.cleanup()

    def request(self, path, method="GET", data=None, headers=None):
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_http_list_and_update(self):
        status, payload = self.request("/api/users")
        self.assertEqual(status, 200)
        self.assertEqual(payload["users"][0]["username"], "ivan")
        status, payload = self.request("/api/users/42", "PUT", {"version": 1, "email": "ivan@example.ru"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["email"], "ivan@example.ru")
        self.assertEqual(self.db.ops.get("person", 42)["version"], 2)

    def test_http_create_edit_archive_and_restore_manual_member(self):
        status, payload = self.request("/api/users", "POST", {
            "name": "Ручной участник", "username": "@manual_member", "dept": "event",
            "position": "Координатор", "birth_date": "2004-01-01",
        })
        self.assertEqual(status, 201)
        user_id = payload["user"]["user_id"]
        self.assertLess(user_id, 0)
        status, payload = self.request(f"/api/users/{user_id}", "PUT", {
            "version": 1, "phone": "+7 900 000-00-00", "status": "hold",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["status"], "hold")
        status, payload = self.request(f"/api/users/{user_id}", "PUT", {"version": 2, "archived": True})
        self.assertEqual(status, 200)
        self.assertTrue(payload["user"]["archived_at"])
        status, payload = self.request(f"/api/users/{user_id}", "PUT", {"version": 3, "archived": False})
        self.assertEqual(status, 200)
        self.assertIsNone(payload["user"]["archived_at"])
        status, payload = self.request("/api/users")
        stored = next(user for user in payload["users"] if user["user_id"] == user_id)
        self.assertEqual(stored["position"], "Координатор")
        self.assertEqual(stored["phone"], "+7 900 000-00-00")

    def test_http_delete_user_and_read_back(self):
        status, payload = self.request("/api/users", "POST", {
            "name": "Удаляемый участник", "dept": "event", "role": "lead",
            "contacts": "Дополнительный контакт", "notes": "Примечание",
        })
        self.assertEqual(status, 201)
        user_id = payload["user"]["user_id"]
        self.assertEqual(payload["user"]["role"], "lead")
        status, payload = self.request(f"/api/users/{user_id}", "DELETE", {"version": 1})
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["name"], "Удаляемый участник")
        status, payload = self.request("/api/users")
        self.assertEqual(status, 200)
        self.assertNotIn(user_id, [user["user_id"] for user in payload["users"]])
        status, payload = self.request(f"/api/users/{user_id}", "DELETE", {"version": 1})
        self.assertEqual(status, 404)

    def test_http_create_user_rejects_cross_origin_write(self):
        status, payload = self.request(
            "/api/users", "POST", {"name": "Чужой участник", "dept": "event"},
            {"Origin": "https://attacker.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(len(self.db.ops.list("person")), 1)

    def test_http_rejects_cross_origin_write(self):
        status, payload = self.request(
            "/api/users/42", "PUT", {"version": 1, "name": "Чужая правка"}, {"Origin": "https://attacker.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.db.ops.get("person", 42)["name"], "Иван")

    def test_http_tasks_list_and_update(self):
        status, payload = self.request("/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual(payload["tasks"][0]["id"], self.task["id"])
        self.assertEqual(payload["tasks"][0]["version"], 1)
        status, payload = self.request(f"/api/tasks/{self.task['id']}", "PUT", {"version": 1, "status": "doing"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["task"]["status"], "doing")
        self.assertEqual(payload["task"]["version"], 2)
        self.assertEqual(self.db.ops.history("task", self.task["id"])[0]["source"], "dashboard:kanban")

    def test_http_update_task_details_and_read_back(self):
        status, payload = self.request(f"/api/tasks/{self.task['id']}", "PUT", {
            "version": 1, "title": "Задача после редактирования", "dept": "event", "owner": "Иван",
            "due": "2026-12-28", "kind": "project", "status": "review", "note": "Проверить материалы",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["task"]["title"], "Задача после редактирования")
        self.assertEqual(payload["task"]["version"], 2)
        status, payload = self.request("/api/tasks")
        self.assertEqual(status, 200)
        task = next(item for item in payload["tasks"] if item["id"] == self.task["id"])
        self.assertEqual(task["dept"], "event")
        self.assertEqual(task["status"], "review")
        self.assertEqual(task["note"], "Проверить материалы")

    def test_http_create_task_and_read_back(self):
        status, payload = self.request("/api/tasks", "POST", {
            "title": "Новая задача из дашборда", "dept": "event", "owner": "Иван",
            "due": "2026-12-22", "kind": "ops", "status": "todo", "note": "Проверка",
        })
        self.assertEqual(status, 201)
        created = payload["task"]
        self.assertEqual(created["dept"], "event")
        status, payload = self.request("/api/tasks")
        self.assertEqual(status, 200)
        self.assertIn(created["id"], [task["id"] for task in payload["tasks"]])

    def test_http_create_task_rejects_cross_origin_write(self):
        status, payload = self.request(
            "/api/tasks", "POST", {"title": "Чужая задача", "dept": "event"},
            {"Origin": "https://attacker.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(len(self.db.ops.list("task")), 1)

    def test_http_task_rejects_cross_origin_write(self):
        status, payload = self.request(
            f"/api/tasks/{self.task['id']}", "PUT", {"version": 1, "status": "doing"},
            {"Origin": "https://attacker.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.db.ops.get("task", self.task["id"])["status"], "todo")

    def test_http_task_conflict_returns_current_task(self):
        self.db.ops.update("task", self.task["id"], {"status": "review"}, expected_version=1)
        status, payload = self.request(f"/api/tasks/{self.task['id']}", "PUT", {"version": 1, "status": "doing"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["current"]["status"], "review")
        self.assertEqual(payload["current"]["version"], 2)
        self.assertEqual(self.db.ops.get("task", self.task["id"])["status"], "review")

    def test_http_task_rejects_invalid_status(self):
        status, payload = self.request(f"/api/tasks/{self.task['id']}", "PUT", {"version": 1, "status": "cancelled"})
        self.assertEqual(status, 400)
        self.assertEqual(self.db.ops.get("task", self.task["id"])["version"], 1)


if __name__ == "__main__":
    unittest.main()
