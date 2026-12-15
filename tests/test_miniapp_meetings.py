import hashlib
import hmac
import json
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from bot.dashboard_api import DashboardAPIServer
from bot.db import DB
from bot.meetings import MeetingService
from bot.miniapp_auth import MiniAppAuth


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


class MiniAppMeetingsHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(self.tmp.name + "/test.db")
        self.db.ops.create("person", {"user_id": 42, "username": "ivan", "name": "Иван"})
        self.db.ops.create("chat", {"chat_id": -1001, "title": "Фокус-группа", "kind": "focus"})
        self.db.ops.create("chat", {"chat_id": -1002, "title": "Руководители", "kind": "heads"})
        self.meeting = self.db.ops.create("meeting", {
            "title": "Планёрка команды",
            "start": "2026-12-15T18:00:00+03:00",
            "end": "2026-12-15T19:00:00+03:00",
            "chat_id": -1001,
            "participants": ["@ivan"],
            "invitations": [{"handle": "@ivan", "state": "sent", "email": "ivan@example.ru"}],
            "status": "done",
            "closure_state": "yellow",
        })
        self.service = MeetingService(
            self.db,
            SimpleNamespace(enabled=False, default_minutes=60),
            SimpleNamespace(),
            "Europe/Moscow",
        )
        self.service.now = lambda: datetime(2026, 12, 15, 20, tzinfo=ZoneInfo("Europe/Moscow"))
        self.server = DashboardAPIServer(
            self.db, self.service, host="127.0.0.1", port=0,
            mini_auth=MiniAppAuth(self.db, TOKEN, clock=lambda: NOW),
        ).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.db.c.close()
        self.tmp.cleanup()

    def request(self, path, method="GET", data=None, signed=True):
        headers = {"Content-Type": "application/json"}
        if signed:
            headers["X-Telegram-Init-Data"] = signed_init_data()
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def save_data(self, **changes):
        data = {
            "version": 0,
            "summary": "Обсудили запуск и распределили работу.",
            "decisions": ["Запускаем пилот"],
            "tasks": ["Иван подготавливает план"],
            "state": "ready",
        }
        data.update(changes)
        return data

    def create_data(self, **changes):
        data = {
            "title": "Новая партнёрская встреча",
            "start": "2026-12-16T18:00",
            "end": "2026-12-16T19:30",
            "participants": ["@ivan"],
            "delivery_chat_ids": [-1001],
        }
        data.update(changes)
        return data

    def test_list_returns_meeting_followup_and_recipient_chats(self):
        status, payload = self.request("/api/mini/meetings")
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["user_id"], 42)
        meeting = payload["meetings"][0]
        self.assertEqual(meeting["uid"], self.meeting["uid"])
        self.assertIsNone(meeting["followup"])
        self.assertEqual(
            meeting["recipient_chats"],
            [{"chat_id": -1001, "title": "Фокус-группа"}, {"chat_id": -1002, "title": "Руководители"}],
        )
        self.assertEqual(meeting["invitations"][0]["state"], "sent")

    def test_create_followup_records_actor_without_sending_or_creating_tasks(self):
        status, payload = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT", self.save_data(),
        )
        self.assertEqual(status, 200)
        followup = payload["followup"]
        self.assertEqual(followup["version"], 1)
        self.assertEqual(followup["state"], "ready")
        self.assertEqual(followup["recipients"], [-1001, -1002])
        self.assertEqual([item["state"] for item in followup["deliveries"]], ["pending", "pending"])
        self.assertEqual(payload["meeting"]["followup"]["id"], followup["id"])
        history = self.db.ops.history("followup", followup["id"])[0]
        self.assertEqual(history["source"], "miniapp:followup")
        self.assertEqual(history["actor_id"], 42)
        self.assertEqual(self.db.q("SELECT * FROM tasks"), [])

    def test_changed_content_resets_delivery_but_preserves_review_count(self):
        _, created = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT", self.save_data(),
        )
        followup = created["followup"]
        self.db.ops.update("followup", followup["id"], {
            "state": "delivered",
            "deliveries": [{"chat_id": -1001, "state": "delivered"}, {"chat_id": -1002, "state": "delivered"}],
            "pending_review": 2,
        }, expected_version=1)
        status, payload = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT",
            self.save_data(version=2, summary="Новая редакция итогов"),
        )
        self.assertEqual(status, 200)
        updated = payload["followup"]
        self.assertEqual(updated["version"], 3)
        self.assertEqual(updated["state"], "ready")
        self.assertEqual(updated["pending_review"], 2)
        self.assertTrue(all(item["state"] == "pending" for item in updated["deliveries"]))

    def test_noop_preserves_delivered_state_and_version(self):
        _, created = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT", self.save_data(),
        )
        followup = created["followup"]
        delivered = self.db.ops.update("followup", followup["id"], {
            "state": "delivered",
            "deliveries": [{"chat_id": -1001, "state": "delivered"}, {"chat_id": -1002, "state": "delivered"}],
        }, expected_version=1)
        status, payload = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT", self.save_data(version=2),
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["followup"]["version"], 2)
        self.assertEqual(payload["followup"]["state"], "delivered")
        self.assertEqual(payload["followup"]["deliveries"], delivered["deliveries"])

    def test_stale_followup_returns_conflict_without_overwrite(self):
        self.request(f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT", self.save_data())
        status, payload = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT",
            self.save_data(summary="Устаревшая редакция"),
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["current"]["version"], 1)
        self.assertNotEqual(payload["current"]["summary"], "Устаревшая редакция")

    def test_cancelled_meeting_and_invalid_payload_are_rejected(self):
        cancelled = self.db.ops.create("meeting", {"title": "Отменённая", "status": "cancelled"})
        status, _ = self.request(
            f"/api/mini/meetings/{cancelled['uid']}/followup", "PUT", self.save_data(),
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            f"/api/mini/meetings/{self.meeting['uid']}/followup", "PUT",
            self.save_data(decisions="не список"),
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.db.q("SELECT * FROM followups"), [])

    def test_create_meeting_uses_shared_calendar_mailer_actor_and_options(self):
        ivan = self.db.ops.get("person", 42)
        self.db.ops.update("person", 42, {"email": "ivan@example.ru"}, expected_version=ivan["version"])
        self.db.ops.create("person", {"user_id": 43, "username": "anna", "name": "Анна"})
        reviews = []
        self.service.suggest = lambda meeting_id, reason: reviews.append((meeting_id, reason))

        class FakeCalendar:
            enabled = True
            default_minutes = 60

            def __init__(self):
                self.created = []

            async def create(self, title, start, end=None, description="", uid=None):
                self.created.append({"title": title, "start": start, "end": end, "uid": uid})
                return f"https://caldav.test/{uid}.ics", f"https://caldav.test/{uid}.ics"

        class FakeMailer:
            def __init__(self):
                self.calls = []

            async def send(self, meeting, recipients, method="REQUEST", sequence=0):
                self.calls.append([item["email"] for item in recipients])
                return [{**item, "state": "sent", "error": None} for item in recipients]

        calendar = FakeCalendar()
        mailer = FakeMailer()
        self.service.calendar = calendar
        self.service.mailer = mailer
        status, payload = self.request(
            "/api/mini/meetings", "POST", self.create_data(participants=["@ivan", "@anna"]),
        )
        self.assertEqual(status, 201)
        meeting = payload["meeting"]
        self.assertEqual(meeting["created_by"], 42)
        self.assertEqual(meeting["start"], "2026-12-16T18:00+03:00")
        self.assertEqual(meeting["end"], "2026-12-16T19:30+03:00")
        self.assertEqual(meeting["participants"], ["@ivan", "@anna"])
        self.assertIsNone(meeting["calendar_error"])
        self.assertEqual(len(calendar.created), 1)
        self.assertEqual(mailer.calls, [["ivan@example.ru"]])
        self.assertEqual(
            {item["handle"]: item["state"] for item in meeting["invitations"]},
            {"@ivan": "sent", "@anna": "missing_email"},
        )
        self.assertEqual(len(reviews), 1)
        self.assertIn("@anna", reviews[0][1])
        self.assertEqual(
            [item["chat_id"] for item in meeting["recipient_chats"]], [-1001, -1002],
        )
        history = self.db.ops.history("meeting", meeting["uid"])
        self.assertEqual(len(history), 2)
        self.assertTrue(all(item["source"] == "miniapp:meeting" for item in history))
        self.assertTrue(all(item["actor_id"] == 42 for item in history))

        status, options = self.request("/api/mini/meetings")
        self.assertEqual(status, 200)
        self.assertEqual(
            {person["username"] for person in options["people"]}, {"ivan", "anna"},
        )
        self.assertEqual(options["default_delivery_chat_ids"], [-1002])
        self.assertEqual(
            {chat["chat_id"] for chat in options["delivery_chats"]}, {-1001, -1002},
        )

    def test_create_meeting_validates_fields_chats_dates_and_signature(self):
        invalid_payloads = [
            self.create_data(title=""),
            self.create_data(end="2026-12-16T18:00"),
            self.create_data(participants=["ivan"]),
            self.create_data(delivery_chat_ids=[-999]),
            self.create_data(chat_id=-1001),
        ]
        for data in invalid_payloads:
            status, _ = self.request("/api/mini/meetings", "POST", data)
            self.assertEqual(status, 400)
        status, _ = self.request("/api/mini/meetings", "POST", self.create_data(), signed=False)
        self.assertEqual(status, 401)
        self.assertEqual(len(self.db.q("SELECT * FROM meetings")), 1)

    def test_meetings_require_telegram_signature(self):
        status, _ = self.request("/api/mini/meetings", signed=False)
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
