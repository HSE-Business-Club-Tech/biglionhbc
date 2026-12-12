import json
import tempfile
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.dashboard_api import DashboardAPIServer, UserDirectory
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


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("person", {"user_id": 42, "username": "ivan", "name": "Иван"})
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

    def test_http_rejects_cross_origin_write(self):
        status, payload = self.request(
            "/api/users/42", "PUT", {"version": 1, "name": "Чужая правка"}, {"Origin": "https://attacker.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.db.ops.get("person", 42)["name"], "Иван")


if __name__ == "__main__":
    unittest.main()
