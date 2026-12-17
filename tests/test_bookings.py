"""Брони аудиторий: общий календарь, версии, аудит и HTTP API."""
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from bot.dashboard_api import DashboardAPIServer
from bot.db import DB
from bot.meetings import MeetingService


class BookingHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "bookings.db")
        self.db = DB(self.path)
        self.meeting = self.db.ops.create("meeting", {
            "title": "Открытый ивент", "kind": "open", "status": "planned",
            "start": "2026-12-20T18:00", "end": "2026-12-20T20:00",
        })
        self.cancelled_meeting = self.db.ops.create("meeting", {
            "title": "Отменённая встреча", "status": "cancelled",
        })
        service = MeetingService(
            self.db, SimpleNamespace(enabled=False, default_minutes=60), SimpleNamespace(),
        )
        self.server = DashboardAPIServer(self.db, service, host="127.0.0.1", port=0).start()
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
            "title": "Открытый ивент", "venue": "КЦ", "room": "Аудитория 301",
            "start": "2026-12-20T17:00", "end": "2026-12-20T21:00",
            "meeting_id": self.meeting["uid"], "comments": "Нужны рассадка и проектор",
        }
        value.update(changes)
        return value

    def test_create_edit_calendar_read_back_and_cancel(self):
        status, created = self.request("/api/bookings", "POST", self.data())
        self.assertEqual(status, 201)
        booking = created["booking"]
        self.assertEqual(booking["venue"], "КЦ")
        self.assertEqual(booking["status"], "active")

        status, calendar = self.request("/api/calendar")
        self.assertEqual(status, 200)
        self.assertEqual(calendar["bookings"][0]["id"], booking["id"])
        self.assertEqual(calendar["bookings"][0]["meeting_title"], "Открытый ивент")

        status, updated = self.request(
            f"/api/bookings/{booking['id']}", "PUT", self.data(
                version=booking["version"], room="Переговорная 2", comments="Прийти за 30 минут",
            ),
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["booking"]["version"], 2)
        self.assertEqual(updated["booking"]["room"], "Переговорная 2")

        status, _ = self.request(
            f"/api/bookings/{booking['id']}", "DELETE", {"version": 1},
        )
        self.assertEqual(status, 409)
        status, deleted = self.request(
            f"/api/bookings/{booking['id']}", "DELETE", {"version": 2},
        )
        self.assertEqual(status, 200)
        self.assertEqual(deleted["booking"]["status"], "cancelled")
        status, payload = self.request("/api/bookings")
        self.assertEqual(status, 200)
        self.assertEqual(payload["bookings"], [])
        stored = self.db.ops.get("room_booking", booking["id"])
        self.assertEqual(stored["status"], "cancelled")
        self.assertEqual(
            self.db.ops.history("room_booking", booking["id"])[0]["source"],
            "dashboard:booking_delete",
        )

    def test_validation_and_meeting_binding(self):
        invalid = (
            self.data(title=""), self.data(venue=""), self.data(room=""),
            self.data(end="2026-12-20T17:00"), self.data(meeting_id=self.cancelled_meeting["uid"]),
            self.data(comments="x" * 5001),
        )
        for data in invalid:
            with self.subTest(data=data) as context:
                status, _ = self.request("/api/bookings", "POST", data)
                self.assertEqual(status, 400)
        status, _ = self.request("/api/bookings", "POST", self.data(meeting_id="M9999"))
        self.assertEqual(status, 404)
        self.assertEqual(self.db.ops.list("room_booking"), [])

    def test_same_origin_and_schema_version(self):
        status, _ = self.request(
            "/api/bookings", "POST", self.data(), origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        created = self.db.ops.create("room_booking", {
            **self.data(), "status": "active",
        })
        status, _ = self.request(
            f"/api/bookings/{created['id']}", "PUT", self.data(version=1),
            origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            f"/api/bookings/{created['id']}", "DELETE", {"version": 1},
            origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.db.ops.get("room_booking", created["id"])["version"], 1)
        self.assertEqual(self.db.one("PRAGMA user_version")["user_version"], 11)
        self.db.c.close()
        self.db = DB(self.path)
        self.assertEqual(self.db.ops.get("room_booking", created["id"])["room"], "Аудитория 301")


if __name__ == "__main__":
    unittest.main()
