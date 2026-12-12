"""Изолированные проверки CalDAV, приглашений и замыкания встреч без сети."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from icalendar import Event as IcalEvent

from bot.db import DB
from bot.gcal import Calendar
from bot.invitations import InvitationMailer
from bot.meetings import MeetingService, closure_for, latest_followup, parse_meeting_text


TZ = ZoneInfo("Europe/Moscow")
SEED = {"departments": [{"id": "event", "name": "Мероприятия"}], "tasks": [], "events": []}


class FakeCalendar:
    def __init__(self):
        self.enabled = True
        self.default_minutes = 60
        self.created = []
        self.updated = []
        self.deleted = []

    async def create(self, title, start, end=None, description="", uid=None):
        self.created.append({"title": title, "start": start, "end": end, "uid": uid})
        return f"https://caldav.test/{uid}.ics", f"https://caldav.test/{uid}.ics"

    async def update(self, event_id, uid, title, start, end=None, description=""):
        self.updated.append({"event_id": event_id, "uid": uid, "start": start, "end": end})
        return event_id, event_id

    async def delete(self, event_id=None, uid=None):
        self.deleted.append(uid)


class FakeMailer:
    def __init__(self):
        self.calls = []

    async def send(self, meeting, recipients, method="REQUEST", sequence=0):
        self.calls.append({
            "meeting": meeting["uid"], "recipients": [item["email"] for item in recipients], "method": method,
        })
        return [{**item, "state": "sent", "error": None} for item in recipients]


class FakeBot:
    def __init__(self, failures=None):
        self.failures = set(failures or [])
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id in self.failures:
            raise RuntimeError("chat unavailable")
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=len(self.sent))


class MeetingServiceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(str(Path(self.tmp.name) / "club.db"))
        self.db.seed(SEED)
        self.calendar = FakeCalendar()
        self.mailer = FakeMailer()
        self.reviews = []
        self.service = MeetingService(
            self.db, self.calendar, self.mailer, suggest=lambda mid, reason: self.reviews.append((mid, reason)),
        )

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def person(self, user_id, username, email=None):
        self.db.ops.create("person", {
            "user_id": user_id, "username": username, "name": username.title(), "email": email,
        })

    def meeting(self, start="2026-12-12T10:00:00+03:00", end="2026-12-12T11:00:00+03:00"):
        return self.db.ops.create("meeting", {
            "title": "Планёрка", "start": start, "end": end, "chat_id": -100,
            "participants": [], "delivery_chat_ids": [-100],
        })

    async def test_create_and_retry_invites_only_missing_recipient(self):
        self.person(1, "ivan", "ivan@example.ru")
        self.person(2, "anna")
        meeting = await self.service.create({
            "title": "Партнёрская встреча", "start": "2026-12-15T18:00:00+03:00",
            "end": "2026-12-15T19:00:00+03:00", "participants": ["@ivan", "@anna"], "chat_id": -100,
        }, actor_id=7)
        self.assertEqual(len(self.calendar.created), 1)
        self.assertEqual(self.mailer.calls[0]["recipients"], ["ivan@example.ru"])
        states = {item["handle"]: item["state"] for item in meeting["invitations"]}
        self.assertEqual(states, {"@ivan": "sent", "@anna": "missing_email"})
        self.assertIn("@anna", self.reviews[0][1])

        anna = self.db.ops.get("person", 2)
        self.db.ops.update("person", 2, {"email": "anna@example.ru"}, expected_version=anna["version"])
        retried = await self.service.retry_invitations(meeting["uid"], actor_id=7)
        self.assertEqual(len(self.calendar.created), 1)
        self.assertEqual(self.mailer.calls[-1]["recipients"], ["anna@example.ru"])
        self.assertTrue(all(item["state"] == "sent" for item in retried["invitations"]))

    async def test_two_hour_reminder_twenty_four_hour_red_and_cancel(self):
        meeting = self.meeting()
        result = self.service.sync(datetime(2026, 12, 12, 13, 0, tzinfo=TZ))
        self.assertEqual(result["reminders"], [meeting["uid"]])
        self.assertEqual(self.db.ops.get("meeting", meeting["uid"])["closure_state"], "yellow")
        second = self.service.sync(datetime(2026, 12, 12, 14, 0, tzinfo=TZ))
        self.assertEqual(second["reminders"], [])
        self.service.sync(datetime(2026, 12, 13, 12, 0, tzinfo=TZ))
        self.assertEqual(self.db.ops.get("meeting", meeting["uid"])["closure_state"], "red")

        cancelled, results = await self.service.cancel(meeting["uid"], actor_id=8)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(results, [])
        self.assertEqual(self.service.sync(datetime(2026, 12, 14, 12, 0, tzinfo=TZ))["reminders"], [])

    async def test_partial_delivery_then_green_only_after_review_resolution(self):
        meeting = self.meeting()
        followup = self.service.start_followup(meeting["uid"], "Решили запустить проект", [-100, -200], actor_id=7)
        followup = self.service.finish_followup(followup["id"], ["Запустить проект"], ["T101 · Подготовить план"], 1, actor_id=7)
        bot = FakeBot(failures={-200})
        partial = await self.service.deliver(bot, followup["id"], actor_id=7)
        self.assertEqual(partial["state"], "partial")
        self.assertEqual(len(bot.sent), 1)
        self.service.sync(datetime(2026, 12, 12, 12, 0, tzinfo=TZ), mark_reminders=False)
        self.assertEqual(self.db.ops.get("meeting", meeting["uid"])["closure_state"], "yellow")

        bot.failures.clear()
        delivered = await self.service.deliver(bot, followup["id"], actor_id=7)
        self.assertEqual(delivered["state"], "delivered")
        self.service.sync(datetime(2026, 12, 12, 12, 30, tzinfo=TZ), mark_reminders=False)
        self.assertEqual(self.db.ops.get("meeting", meeting["uid"])["closure_state"], "yellow")
        self.service.resolve_review(followup["id"], actor_id=7)
        self.service.sync(datetime(2026, 12, 12, 12, 31, tzinfo=TZ), mark_reminders=False)
        self.assertEqual(self.db.ops.get("meeting", meeting["uid"])["closure_state"], "green")

    async def test_reschedule_resets_reminder_and_updates_calendar(self):
        meeting = await self.service.create({
            "title": "Переносимая встреча", "start": "2026-12-12T10:00:00+03:00",
            "end": "2026-12-12T11:00:00+03:00", "participants": [],
        })
        self.service.sync(datetime(2026, 12, 12, 12, 0, tzinfo=TZ))
        moved = await self.service.reschedule(
            meeting["uid"], "2026-12-20T18:00:00+03:00", "2026-12-20T19:00:00+03:00", actor_id=7,
        )
        self.assertIsNone(moved["followup_reminded_at"])
        self.assertEqual(moved["closure_state"], "neutral")
        self.assertEqual(len(self.calendar.updated), 1)
        self.assertEqual(self.service.sync(datetime(2026, 12, 13, 12, 0, tzinfo=TZ))["reminders"], [])


class ParsingAndCalendarTest(unittest.TestCase):
    def test_parse_meeting_text(self):
        parsed = parse_meeting_text("Планёрка 15.12 18:00 19:30 @ivan @anna", datetime(2026, 12, 12, tzinfo=TZ))
        self.assertEqual(parsed["title"], "Планёрка")
        self.assertEqual(parsed["start"], "2026-12-15T18:00+03:00")
        self.assertEqual(parsed["end"], "2026-12-15T19:30+03:00")
        self.assertEqual(parsed["participants"], ["@ivan", "@anna"])

    def test_caldav_create_and_update_use_uid_and_aware_datetimes(self):
        calendar = Calendar({
            "url": "https://caldav.test", "user": "user", "password": "secret", "calendar": "Club",
        }, "Europe/Moscow")
        calls = []
        fake_calendar = SimpleNamespace(save_event=lambda **kwargs: calls.append(kwargs) or SimpleNamespace(url="https://event"))
        with patch.object(calendar, "_calendar", return_value=fake_calendar):
            calendar._create("Встреча", "2026-12-15T18:00", "2026-12-15T19:00", "Описание", "M101")
        self.assertEqual(calls[0]["uid"], "M101")
        self.assertEqual(calls[0]["dtstart"].utcoffset().total_seconds(), 10800)

        component = IcalEvent()
        component.add("summary", "Встреча")
        component.add("dtstart", datetime(2026, 12, 15, 18, 0, tzinfo=TZ))
        component.add("dtend", datetime(2026, 12, 15, 19, 0, tzinfo=TZ))
        fake_event = SimpleNamespace(icalendar_component=component, url="https://event", save=lambda: None)
        with patch.object(calendar, "_event", return_value=fake_event):
            calendar._update("https://event", "M101", "Новое название", "2026-12-20T18:00", "2026-12-20T19:00", "")
        self.assertEqual(str(component["SUMMARY"]), "Новое название")
        self.assertEqual(component["DTSTART"].dt.day, 20)


class InvitationMailerTest(unittest.IsolatedAsyncioTestCase):
    async def test_smtp_sends_individual_messages_only_to_selected_people(self):
        sent = []

        class FakeSMTP:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def login(self, user, password):
                pass

            def send_message(self, message, from_addr, to_addrs):
                sent.append((message, to_addrs))

        mailer = InvitationMailer({
            "host": "smtp.test", "user": "club@example.ru", "password": "secret", "from": "club@example.ru",
        })
        meeting = {
            "uid": "M101", "title": "Встреча", "start": "2026-12-15T18:00:00+03:00",
            "end": "2026-12-15T19:00:00+03:00",
        }
        recipients = [
            {"handle": "@ivan", "name": "Иван", "email": "ivan@example.ru"},
            {"handle": "@anna", "name": "Анна", "email": "anna@example.ru"},
        ]
        with patch("bot.invitations.smtplib.SMTP_SSL", FakeSMTP):
            result = await mailer.send(meeting, recipients)
        self.assertTrue(all(item["state"] == "sent" for item in result))
        self.assertEqual([item[1] for item in sent], [["ivan@example.ru"], ["anna@example.ru"]])
        self.assertNotIn("other@example.ru", sent[0][0].as_string())
        self.assertIn('method="REQUEST"', sent[0][0].as_string())
        ics = sent[0][0].get_payload()[1].get_payload(decode=True).decode("utf-8")
        self.assertIn("METHOD:REQUEST", ics)
        self.assertTrue(all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n")))


if __name__ == "__main__":
    unittest.main()
