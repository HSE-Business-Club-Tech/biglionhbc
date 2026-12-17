"""Бронирования аудиторий и пространств в общем календаре Клуба."""
from __future__ import annotations

from .operations import ValidationError


class RoomBookings:
    """CRUD броней с версиями и аудитом, без обращения к внешним сервисам."""

    editable_fields = {"title", "venue", "room", "start", "end", "meeting_id", "comments"}

    def __init__(self, db, mini_meetings):
        self.db = db
        self.mini = mini_meetings

    @staticmethod
    def _text(data, field, label, limit, *, required=False):
        value = data.get(field)
        if not isinstance(value, str):
            if required or value is not None:
                raise ValidationError(f"Поле «{label}» должно быть строкой.")
            return None
        value = value.strip()
        if required and not value:
            raise ValidationError(f"Заполните поле «{label}».")
        if len(value) > limit:
            raise ValidationError(f"Поле «{label}» должно быть не длиннее {limit} символов.")
        return value or None

    def _datetime(self, value, field):
        if not isinstance(value, str) or not value.strip():
            raise ValidationError("Укажите начало и окончание брони.")
        return self.mini._meeting_datetime(value, field)

    def _values(self, data):
        if not isinstance(data, dict) or set(data) != self.editable_fields:
            raise ValidationError("Передайте название, пространство, аудиторию, даты, встречу и комментарий.")
        start = self._datetime(data.get("start"), "начало брони")
        end = self._datetime(data.get("end"), "окончание брони")
        if end <= start:
            raise ValidationError("Окончание брони должно быть позже начала.")
        meeting_id = data.get("meeting_id")
        if meeting_id in (None, ""):
            meeting_id = None
        elif not isinstance(meeting_id, str):
            raise ValidationError("Некорректная связанная встреча.")
        else:
            meeting = self.db.ops.require("meeting", meeting_id)
            if meeting.get("status") == "cancelled":
                raise ValidationError("Нельзя привязать бронь к отменённой встрече.")
        return {
            "title": self._text(data, "title", "Назначение", 200, required=True),
            "venue": self._text(data, "venue", "Пространство", 120, required=True),
            "room": self._text(data, "room", "Аудитория", 120, required=True),
            "start": start.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes"),
            "meeting_id": meeting_id,
            "comments": self._text(data, "comments", "Комментарий", 5000),
        }

    @staticmethod
    def _version(data):
        if not isinstance(data, dict) or set(data) != {"version"}:
            raise ValidationError("Передайте актуальную версию брони.")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию брони.")
        return version

    def payload(self):
        bookings = self.db.ops.list("room_booking", limit=1000, status="active")
        meetings = {
            item["uid"]: item["title"]
            for item in self.db.ops.list("meeting", limit=1000)
        }
        return {
            "bookings": [
                {**item, "meeting_title": meetings.get(item.get("meeting_id"))}
                for item in bookings
            ]
        }

    def create(self, data):
        created = self.db.ops.create(
            "room_booking", {**self._values(data), "status": "active"},
            source="dashboard:booking",
        )
        return {"booking": created}

    def update(self, booking_id, data):
        if not isinstance(data, dict) or set(data) != self.editable_fields | {"version"}:
            raise ValidationError("Передайте актуальную версию и все редактируемые поля брони.")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию брони.")
        current = self.db.ops.require("room_booking", booking_id)
        if current.get("status") != "active":
            raise ValidationError("Отменённую бронь нельзя редактировать.")
        updated = self.db.ops.update(
            "room_booking", booking_id,
            self._values({key: data[key] for key in self.editable_fields}),
            source="dashboard:booking", expected_version=version,
        )
        return {"booking": updated}

    def cancel(self, booking_id, data):
        version = self._version(data)
        updated = self.db.ops.update(
            "room_booking", booking_id, {"status": "cancelled"},
            source="dashboard:booking_delete", expected_version=version,
        )
        return {"booking": updated}
