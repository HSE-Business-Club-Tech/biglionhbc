import hashlib
import hmac
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.dashboard_api import DashboardAPIServer
from bot.db import DB
from bot.miniapp_auth import MiniAppAuth, MiniAppAuthError


TOKEN = "test-miniapp-token"
NOW = 1_800_000_000


def signed_init_data(user_id=42, auth_date=NOW):
    fields = {
        "query_id": "test-query",
        "auth_date": str(auth_date),
        "user": json.dumps({"id": user_id, "first_name": "Иван", "username": "ivan"}, ensure_ascii=False),
    }
    data_check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(fields)


class MiniAppAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("person", {"user_id": 42, "username": "ivan", "name": "Иван"})
        self.auth = MiniAppAuth(self.db, TOKEN, clock=lambda: NOW)

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def test_valid_init_data_returns_known_club_member(self):
        principal = self.auth.authenticate(signed_init_data())
        self.assertEqual(principal, {"user_id": 42, "username": "ivan", "name": "Иван"})

    def test_tampered_and_stale_data_are_rejected(self):
        tampered = signed_init_data().replace("ivan", "changed")
        with self.assertRaises(MiniAppAuthError):
            self.auth.authenticate(tampered)
        with self.assertRaises(MiniAppAuthError):
            self.auth.authenticate(signed_init_data(auth_date=NOW - 24 * 60 * 60 - 1))

    def test_unknown_telegram_user_is_forbidden(self):
        with self.assertRaises(MiniAppAuthError) as caught:
            self.auth.authenticate(signed_init_data(user_id=404))
        self.assertEqual(caught.exception.status, 403)

    def test_archived_member_is_forbidden(self):
        self.db.ops.update("person", 42, {"archived_at": "2026-12-16T12:00:00+03:00"})
        with self.assertRaises(MiniAppAuthError) as caught:
            self.auth.authenticate(signed_init_data())
        self.assertEqual(caught.exception.status, 403)


class MiniAppHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("person", {"user_id": 42, "username": "ivan", "name": "Иван"})
        self.db.ops.create("direction", {"code": "event", "name": "Event"})
        self.task = self.db.ops.create("task", {
            "title": "Задача Mini App", "status": "todo", "dept": "event",
        })
        self.auth = MiniAppAuth(self.db, TOKEN, clock=lambda: NOW)
        self.server = DashboardAPIServer(
            self.db, SimpleNamespace(retry_invitations=AsyncMock()), host="127.0.0.1", port=0,
            mini_auth=self.auth,
        ).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.db.c.close()
        self.tmp.cleanup()

    def request(self, path, method="GET", data=None, init_data=None, headers=None):
        request_headers = {"Content-Type": "application/json", **(headers or {})}
        if init_data is not None:
            request_headers["X-Telegram-Init-Data"] = init_data
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers=request_headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_http_requires_valid_init_data(self):
        status, _ = self.request("/api/mini/tasks")
        self.assertEqual(status, 401)
        status, _ = self.request("/api/mini/tasks", init_data="auth_date=1&hash=bad")
        self.assertEqual(status, 401)

    def test_http_lists_tasks_for_club_member(self):
        status, payload = self.request("/api/mini/tasks", init_data=signed_init_data())
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["user_id"], 42)
        self.assertEqual(payload["tasks"][0]["id"], self.task["id"])
        self.assertEqual(payload["departments"], [{"code": "event", "name": "Event"}])

    def test_http_create_task_records_actor_and_read_back(self):
        data = {
            "title": "  Новая задача из Mini App  ", "dept": "event", "owner": " @ivan ",
            "due": "2027-02-01", "kind": "project", "status": "review", "note": " Контекст ",
        }
        status, _ = self.request("/api/mini/tasks", "POST", data)
        self.assertEqual(status, 401)
        status, payload = self.request("/api/mini/tasks", "POST", data, init_data=signed_init_data())
        self.assertEqual(status, 201)
        created = payload["task"]
        self.assertEqual(created["title"], "Новая задача из Mini App")
        self.assertEqual(created["owner"], "@ivan")
        self.assertEqual((created["kind"], created["status"], created["board"]), ("project", "review", "dept"))
        history = self.db.ops.history("task", created["id"])[0]
        self.assertEqual((history["source"], history["actor_id"]), ("miniapp:kanban", 42))
        status, read_back = self.request("/api/mini/tasks", init_data=signed_init_data())
        self.assertEqual(status, 200)
        restored = next(item for item in read_back["tasks"] if item["id"] == created["id"])
        self.assertEqual((restored["due"], restored["note"]), ("2027-02-01", "Контекст"))

    def test_http_update_records_miniapp_source_and_actor(self):
        status, payload = self.request(
            f"/api/mini/tasks/{self.task['id']}", "PUT", {"version": 1, "status": "doing"},
            init_data=signed_init_data(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["task"]["version"], 2)
        history = self.db.ops.history("task", self.task["id"])[0]
        self.assertEqual(history["source"], "miniapp:kanban")
        self.assertEqual(history["actor_id"], 42)

    def test_http_update_details_and_read_back(self):
        status, payload = self.request(
            f"/api/mini/tasks/{self.task['id']}", "PUT", {
                "version": 1, "title": "Обновлено в Mini App", "dept": "event",
                "owner": " @ivan ", "due": "2027-01-15", "kind": "project",
                "status": "review", "note": " Новый контекст ",
            }, init_data=signed_init_data(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["task"]["title"], "Обновлено в Mini App")
        self.assertEqual(payload["task"]["owner"], "@ivan")
        self.assertEqual(payload["task"]["version"], 2)
        status, read_back = self.request("/api/mini/tasks", init_data=signed_init_data())
        self.assertEqual(status, 200)
        task = read_back["tasks"][0]
        self.assertEqual((task["kind"], task["status"], task["note"]), ("project", "review", "Новый контекст"))
        history = self.db.ops.history("task", self.task["id"])[0]
        self.assertEqual((history["source"], history["actor_id"]), ("miniapp:kanban", 42))

    def test_http_conflict_returns_current_task(self):
        self.db.ops.update("task", self.task["id"], {"status": "review"}, expected_version=1)
        status, payload = self.request(
            f"/api/mini/tasks/{self.task['id']}", "PUT", {
                "version": 1, "title": "Задача Mini App", "dept": "event", "owner": None,
                "due": None, "kind": "ops", "status": "doing", "note": None,
            }, init_data=signed_init_data(),
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["current"]["status"], "review")


if __name__ == "__main__":
    unittest.main()
