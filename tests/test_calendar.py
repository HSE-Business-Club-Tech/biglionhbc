"""Живой календарь дашборда: CRUD, CalDAV, приглашения и фоллоу-апы без сети."""
import json
import sqlite3
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from bot.dashboard_api import CALENDAR_KIND_LABELS, DashboardAPIServer, DashboardCalendar, MiniMeetings
from bot.db import DB
from bot.meetings import MeetingService
from bot.operations import ConflictError, ValidationError


class FakeCalendar:
    def __init__(self):
        self.enabled = True
        self.default_minutes = 60
        self.created = []
        self.updated = []
        self.deleted = []

    async def create(self, title, start, end=None, description="", uid=None):
        self.created.append({"title": title, "start": start, "end": end, "description": description, "uid": uid})
        return f"https://caldav.test/{uid}.ics", f"https://caldav.test/{uid}.ics"

    async def update(self, event_id, uid, title, start, end=None, description=""):
        self.updated.append({
            "event_id": event_id, "uid": uid, "title": title, "start": start, "end": end,
            "description": description,
        })
        return event_id, event_id

    async def delete(self, event_id, uid):
        self.deleted.append({"event_id": event_id, "uid": uid})


class FakeMailer:
    def __init__(self):
        self.calls = []

    async def send(self, meeting, recipients, method="REQUEST", sequence=0):
        self.calls.append({
            "meeting": meeting["uid"], "recipients": [item["email"] for item in recipients], "method": method,
        })
        return [{**item, "state": "sent", "error": None} for item in recipients]


class CalendarTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(str(Path(self.tmp.name) / "calendar.db"))
        self.db.ops.create("person", {
            "user_id": 42, "username": "ivan", "name": "Иван", "email": "ivan@example.ru",
        })
        self.db.ops.create("person", {
            "user_id": 43, "username": "anna", "name": "Анна", "email": "anna@example.ru",
        })
        self.db.ops.create("chat", {"chat_id": -1001, "title": "Руководители", "kind": "heads"})
        self.calendar = FakeCalendar()
        self.mailer = FakeMailer()
        self.service = MeetingService(self.db, self.calendar, self.mailer)
        self.board = DashboardCalendar(self.db, MiniMeetings(self.db, self.service))

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def data(self, **changes):
        value = {
            "title": "Планёрка лидов", "kind": "leads",
            "start": "2026-12-20T18:00", "end": "2026-12-20T19:00",
            "participants": ["@ivan"], "comments": "Повестка в рабочем документе",
            "delivery_chat_ids": [-1001],
        }
        value.update(changes)
        return value

    async def test_all_calendar_types_and_single_shared_payload(self):
        for index, kind in enumerate(CALENDAR_KIND_LABELS, start=1):
            with self.subTest(kind=kind):
                result = await self.board.create(self.data(
                    title=f"Встреча {kind}", kind=kind, start=f"2026-12-{index:02d}T18:00",
                    end=f"2026-12-{index:02d}T19:00", participants=[], delivery_chat_ids=[],
                ))
                self.assertEqual(result["meeting"]["kind"], kind)
                self.assertIn(CALENDAR_KIND_LABELS[kind], self.calendar.created[-1]["description"])
        payload = self.board.payload()
        self.assertEqual(len(payload["meetings"]), len(CALENDAR_KIND_LABELS))
        self.assertEqual(len(payload["kinds"]), 11)

    async def test_update_calendar_people_comments_and_invitations(self):
        created = (await self.board.create(self.data()))["meeting"]
        updated = (await self.board.update(created["uid"], self.data(
            version=created["version"], title="Встреча с администрацией", kind="admin",
            start="2026-12-22T10:00", end="2026-12-22T11:30", participants=["@ivan", "@anna"],
            comments="Подготовить вопросы и фоллоу-ап",
        )))["meeting"]
        self.assertEqual(updated["kind"], "admin")
        self.assertEqual(updated["comments"], "Подготовить вопросы и фоллоу-ап")
        self.assertEqual(updated["participants"], ["@ivan", "@anna"])
        self.assertEqual(len(self.calendar.updated), 1)
        self.assertIn("Тип: Встреча с администрацией", self.calendar.updated[0]["description"])
        self.assertIn("Подготовить вопросы", self.calendar.updated[0]["description"])
        self.assertEqual(self.mailer.calls[-1]["recipients"], ["ivan@example.ru", "anna@example.ru"])
        self.assertTrue(all(item["source"] == "dashboard:calendar" for item in self.db.ops.history("meeting", created["uid"])))

        calls = len(self.mailer.calls)
        comment_only = (await self.board.update(created["uid"], self.data(
            version=updated["version"], title=updated["title"], kind="admin",
            start="2026-12-22T10:00", end="2026-12-22T11:30", participants=["@ivan", "@anna"],
            comments="Только уточнили комментарий",
        )))["meeting"]
        self.assertEqual(comment_only["comments"], "Только уточнили комментарий")
        self.assertEqual(len(self.mailer.calls), calls)

    async def test_validation_conflict_and_cancelled_meeting(self):
        created = (await self.board.create(self.data()))["meeting"]
        for data in (
            self.data(kind="unknown"), self.data(end="2026-12-20T18:00"),
            self.data(participants=["ivan"]), self.data(comments="x" * 10001),
            self.data(delivery_chat_ids=[-999]),
        ):
            with self.subTest(data=data), self.assertRaises(ValidationError):
                await self.board.create(data)
        with self.assertRaises(ConflictError):
            await self.board.update(created["uid"], self.data(version=created["version"] - 1))
        self.assertEqual(self.calendar.updated, [], "Устаревшая форма не должна менять CalDAV")
        self.db.ops.update("meeting", created["uid"], {"status": "cancelled"}, expected_version=created["version"])
        with self.assertRaises(ValidationError):
            await self.board.update(created["uid"], self.data(version=created["version"] + 1))

    async def test_delete_checks_version_then_cancels_caldav_and_invitations(self):
        created = (await self.board.create(self.data()))["meeting"]
        initial_calls = len(self.mailer.calls)
        with self.assertRaises(ConflictError):
            await self.board.cancel(created["uid"], {"version": created["version"] + 1})
        self.assertEqual(self.calendar.deleted, [])
        self.assertEqual(len(self.mailer.calls), initial_calls)

        result = await self.board.cancel(created["uid"], {"version": created["version"]})
        cancelled = result["meeting"]
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["closure_state"], "neutral")
        self.assertEqual(self.calendar.deleted, [{
            "event_id": created["calendar_event_id"], "uid": created["uid"],
        }])
        self.assertEqual(self.mailer.calls[-1]["method"], "CANCEL")
        self.assertEqual(self.mailer.calls[-1]["recipients"], ["ivan@example.ru"])
        stored = self.db.ops.get("meeting", created["uid"])
        self.assertEqual(stored["status"], "cancelled")
        self.assertEqual(self.db.ops.history("meeting", created["uid"])[0]["source"], "dashboard:calendar_delete")

    async def test_dashboard_followup_uses_existing_shared_service(self):
        created = (await self.board.create(self.data()))["meeting"]
        result = self.board.save_followup(created["uid"], {
            "version": 0, "summary": "Обсудили календарь Клуба",
            "decisions": ["Вести единый календарь"], "tasks": ["Иван проверяет приглашения"], "state": "ready",
        })
        self.assertEqual(result["meeting"]["followup"]["id"], result["followup"]["id"])
        self.assertEqual(result["followup"]["recipients"], [-1001])
        self.assertEqual(self.db.ops.history("followup", result["followup"]["id"])[0]["source"], "dashboard:followup")


class CalendarHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(str(Path(self.tmp.name) / "http.db"))
        self.db.ops.create("chat", {"chat_id": -1001, "title": "Руководители", "kind": "heads"})
        self.service = MeetingService(
            self.db, SimpleNamespace(enabled=False, default_minutes=60), SimpleNamespace(),
        )
        self.service.now = lambda: datetime(2026, 12, 16, 12, tzinfo=ZoneInfo("Europe/Moscow"))
        self.server = DashboardAPIServer(self.db, self.service, host="127.0.0.1", port=0).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.db.c.close()
        self.tmp.cleanup()

    def request(self, path, method="GET", data=None, origin=None):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        request = urllib.request.Request(
            self.base + path, method=method, headers=headers,
            data=json.dumps(data).encode() if data is not None else None,
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def data(self, **changes):
        value = {
            "title": "Общекомандная планёрка", "kind": "team",
            "start": "2026-12-20T18:00", "end": "2026-12-20T19:00",
            "participants": [], "comments": "Тестовая встреча", "delivery_chat_ids": [-1001],
        }
        value.update(changes)
        return value

    def test_create_edit_read_back_and_same_origin(self):
        status, created = self.request("/api/calendar", "POST", self.data())
        self.assertEqual(status, 201)
        meeting = created["meeting"]
        self.assertEqual(meeting["kind"], "team")
        status, payload = self.request("/api/calendar")
        self.assertEqual(status, 200)
        self.assertEqual(payload["meetings"][0]["comments"], "Тестовая встреча")
        status, updated = self.request(f"/api/calendar/{meeting['uid']}", "PUT", self.data(
            version=meeting["version"], title="1-1 с координатором", kind="one_on_one", comments="Новый комментарий",
        ))
        self.assertEqual(status, 200)
        self.assertEqual(updated["meeting"]["kind"], "one_on_one")
        status, payload = self.request("/api/calendar")
        stored = next(item for item in payload["meetings"] if item["uid"] == meeting["uid"])
        self.assertEqual(stored["title"], "1-1 с координатором")
        self.assertEqual(stored["comments"], "Новый комментарий")

        status, _ = self.request("/api/calendar", "POST", self.data(), origin="https://attacker.example")
        self.assertEqual(status, 403)
        status, _ = self.request(
            f"/api/calendar/{meeting['uid']}", "PUT", self.data(version=99), origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            f"/api/calendar/{meeting['uid']}", "DELETE", {"version": updated["meeting"]["version"]},
            origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            f"/api/calendar/{meeting['uid']}", "DELETE", {"version": updated["meeting"]["version"] + 1},
        )
        self.assertEqual(status, 409)
        status, deleted = self.request(
            f"/api/calendar/{meeting['uid']}", "DELETE", {"version": updated["meeting"]["version"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(deleted["meeting"]["status"], "cancelled")
        status, payload = self.request("/api/calendar")
        self.assertEqual(status, 200)
        self.assertEqual(payload["meetings"][0]["status"], "cancelled")
        self.assertEqual(self.db.ops.get("meeting", meeting["uid"])["status"], "cancelled")
        self.assertEqual(len(self.db.ops.list("meeting")), 1)


class CalendarMigrationTest(unittest.TestCase):
    def test_existing_titles_are_classified_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "legacy.db")
            connection = sqlite3.connect(path)
            connection.executescript("""
                CREATE TABLE meetings (
                  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, start TEXT, end TEXT,
                  chat_id INTEGER, participants TEXT, calendar_event_id TEXT, calendar_url TEXT
                );
                INSERT INTO meetings(title) VALUES ('Планерка лидов');
                INSERT INTO meetings(title) VALUES ('Встреча с администрацией ВШЭ');
                INSERT INTO meetings(title) VALUES ('Партнёрский звонок');
            """)
            connection.commit()
            connection.close()
            db = DB(path)
            try:
                kinds = [item["kind"] for item in db.ops.list("meeting")]
                self.assertEqual(kinds, ["leads", "admin", "team"])
                db.ops.update("meeting", "M3", {"kind": "partner_call"}, expected_version=1)
            finally:
                db.c.close()
            reopened = DB(path)
            try:
                self.assertEqual(reopened.ops.get("meeting", "M3")["kind"], "partner_call")
                self.assertEqual(reopened.one("PRAGMA user_version")["user_version"], 12)
            finally:
                reopened.c.close()


if __name__ == "__main__":
    unittest.main()
