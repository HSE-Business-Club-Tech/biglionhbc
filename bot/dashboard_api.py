"""HTTP API раздела «Команда» дашборда.

Использует общий Operations-слой бота: версии, аудит и блокировки SQLite сохраняются.
В production сервер запускается внутри bot.main и доступен только через nginx.
Отдельный запуск модуля нужен локальному предпросмотру serve.mjs и не запускает polling.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import yaml

from .bookings import RoomBookings
from .dashboard_content import (
    MAX_ATTACHMENT_BYTES, ActivityBoard, ArtifactBoard, KnowledgeBase, UploadTooLargeError,
)
from .db import DB
from .export import task_payloads
from .gcal import Calendar
from .invitations import InvitationMailer
from .meetings import MeetingService, latest_followup
from .miniapp_auth import MiniAppAuth, MiniAppAuthError
from .operations import ConflictError, NotFoundError, ValidationError

log = logging.getLogger("clubbot.dashboard")
ROOT = Path(__file__).resolve().parent.parent
EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
TEXT_FIELDS = {
    "name": 200,
    "email": 254,
    "dept": 80,
    "role": 80,
    "contacts": 2000,
    "notes": 5000,
    "position": 200,
    "phone": 40,
    "education_program": 300,
    "birth_date": 10,
}
LIST_FIELDS = {"departments", "roles"}
TEAM_FIELDS = {"position", "phone", "education_program", "birth_date", "status", "archived"}
CREATE_FIELDS = set(TEXT_FIELDS) | LIST_FIELDS | {"username", "status"}


def _text(value, field):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"Поле {field} должно быть строкой.")
    result = value.strip()
    if len(result) > TEXT_FIELDS[field]:
        raise ValidationError(f"Поле {field} слишком длинное.")
    return result or None


def _string_list(value, field):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 50:
        raise ValidationError(f"Поле {field} должно быть списком не более чем из 50 значений.")
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 80:
            raise ValidationError(f"Некорректное значение в поле {field}.")
        if item.strip() not in result:
            result.append(item.strip())
    return result


def _username(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("Telegram username должен быть строкой.")
    result = value.strip().lstrip("@").lower()
    if not result:
        return None
    if not re.fullmatch(r"[a-z0-9_]{1,32}", result):
        raise ValidationError("Username может содержать латинские буквы, цифры и подчёркивание.")
    return result


class UserDirectory:
    def __init__(self, db: DB, meeting_service: MeetingService):
        self.db = db
        self.meeting_service = meeting_service

    def payload(self, search=""):
        users = self.db.ops.list("person", limit=5000)
        needle = (search or "").strip().casefold()
        if needle:
            users = [user for user in users if needle in " ".join(str(user.get(key) or "") for key in (
                "name", "username", "email", "dept", "role", "contacts", "notes",
                "position", "phone", "education_program",
            )).casefold()]
        directions = [item for item in self.db.ops.list("direction", limit=500) if item.get("state") == "active"]
        return {"users": users, "directions": directions}

    def _validate_directions(self, changes):
        codes = set()
        if "dept" in changes and changes["dept"]:
            codes.add(changes["dept"])
        codes.update(changes.get("departments") or [])
        for code in codes:
            direction = self.db.ops.get("direction", code)
            if not direction or direction.get("state") != "active":
                raise ValidationError(f"Неизвестное или архивное направление: {code}")

    def _validate_username(self, username, user_id=None):
        if not username:
            return
        duplicates = self.db.q(
            "SELECT user_id FROM people WHERE lower(username)=? AND archived_at IS NULL", username,
        )
        if any(item["user_id"] != user_id for item in duplicates):
            raise ValidationError("Этот Telegram username уже указан у другого активного участника.")

    def _values(self, data):
        changes = {}
        for field in TEXT_FIELDS:
            if field in data:
                changes[field] = _text(data[field], field)
        for field in LIST_FIELDS:
            if field in data:
                changes[field] = _string_list(data[field], field)
        if "username" in data:
            changes["username"] = _username(data["username"])
        if changes.get("email"):
            changes["email"] = changes["email"].lower()
            if not EMAIL_RE.fullmatch(changes["email"]):
                raise ValidationError("Введите корректный email или оставьте поле пустым.")
        if changes.get("phone") and not re.fullmatch(r"[0-9+()\-\s]{3,40}", changes["phone"]):
            raise ValidationError("Телефон может содержать цифры, пробелы и символы + ( ) -.")
        if changes.get("birth_date"):
            try:
                changes["birth_date"] = datetime.strptime(changes["birth_date"], "%Y-%m-%d").date().isoformat()
            except ValueError as exc:
                raise ValidationError("Дата рождения должна быть реальной датой в формате ГГГГ-ММ-ДД.") from exc
        if "status" in data and data["status"] not in ("tasks", "hold"):
            raise ValidationError("Выберите статус «бомбит задачи» или «на холде».")
        if "status" in data:
            changes["status"] = data["status"]
        self._validate_directions(changes)
        return changes

    def create_user(self, data):
        if not isinstance(data, dict) or set(data) - CREATE_FIELDS:
            raise ValidationError("Некорректные данные нового участника.")
        values = self._values(data)
        if not values.get("name"):
            raise ValidationError("Укажите имя участника.")
        if not values.get("dept"):
            raise ValidationError("Выберите основное направление участника.")
        self._validate_username(values.get("username"))
        values["role"] = values.get("role") or "member"
        values["status"] = values.get("status") or "tasks"
        with self.db.lock:
            row = self.db.one("SELECT COALESCE(MIN(user_id),0) AS value FROM people WHERE user_id<0")
            user_id = min(-1, row["value"] - 1)
            created = self.db.ops.create(
                "person", {"user_id": user_id, **values}, source="dashboard:team",
            )
        return {"user": created, "invitations": []}

    async def update_user(self, user_id, data):
        if not isinstance(data, dict) or isinstance(data.get("version"), bool):
            raise ValidationError("Некорректные данные карточки.")
        version = data.get("version")
        if not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию карточки.")
        current = self.db.ops.require("person", user_id)
        changes = self._values(data)
        if "username" in changes:
            self._validate_username(changes["username"], user_id=user_id)
        if "archived" in data:
            if not isinstance(data["archived"], bool):
                raise ValidationError("Поле archived должно быть логическим значением.")
            changes["archived_at"] = (
                datetime.now().astimezone().isoformat(timespec="seconds") if data["archived"] else None
            )
        source = "dashboard:team" if set(data) & TEAM_FIELDS else "dashboard:users"
        updated = self.db.ops.update(
            "person", user_id, changes, source=source, expected_version=version,
        )
        retries = await self._retry_missing_invitations(current, updated)
        return {"user": updated, "invitations": retries}

    def delete_user(self, user_id, data):
        if not isinstance(data, dict) or set(data) != {"version"} or isinstance(data.get("version"), bool):
            raise ValidationError("Передайте актуальную версию карточки.")
        version = data.get("version")
        if not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию карточки.")
        deleted = self.db.ops.delete(
            "person", user_id, source="dashboard:team", expected_version=version,
        )
        return {"user": deleted}

    async def _retry_missing_invitations(self, previous, updated):
        username = (updated.get("username") or "").casefold()
        if updated.get("archived_at") or not username or not updated.get("email"):
            return []
        results = []
        for meeting in self.db.ops.list("meeting", limit=5000):
            if meeting.get("status") == "cancelled":
                continue
            waiting = [item for item in meeting.get("invitations") or []
                       if (item.get("handle") or "").lstrip("@").casefold() == username
                       and item.get("state") != "sent"]
            if not waiting:
                continue
            try:
                retried = await self.meeting_service.retry_invitations(
                    meeting["uid"], source="dashboard:users",
                )
                issues = [item for item in retried.get("invitations") or [] if item.get("state") != "sent"]
                if retried.get("calendar_error"):
                    issues.append({"error": retried["calendar_error"]})
                ok = not issues
                results.append({
                    "meeting_id": meeting["uid"], "ok": ok,
                    "error": None if ok else "; ".join(item.get("error") or item.get("state", "ошибка") for item in issues),
                })
                if ok:
                    self._close_meeting_reviews(meeting["uid"])
            except Exception as exc:  # карточка уже сохранена; ошибка доставки возвращается отдельно
                log.warning("Invitation retry for %s failed: %s", meeting["uid"], exc)
                results.append({"meeting_id": meeting["uid"], "ok": False, "error": str(exc)[:300]})
        return results

    def _close_meeting_reviews(self, meeting_id):
        for suggestion in self.db.q("SELECT id,payload FROM suggestions WHERE state='open'"):
            try:
                item = json.loads(suggestion["payload"]).get("item", {})
            except (TypeError, ValueError):
                continue
            if item.get("type") == "meeting_invitations" and item.get("meeting_id") == meeting_id:
                self.db.x("UPDATE suggestions SET state='done' WHERE id=?", suggestion["id"])


class TaskBoard:
    """Живой канбан: чтение и редактирование задач через общий Operations."""

    statuses = ("backlog", "todo", "doing", "review", "done")
    editable_fields = {"title", "dept", "owner", "due", "kind", "status", "note"}

    def __init__(self, db: DB):
        self.db = db

    def payload(self):
        departments = [
            {"code": item["code"], "name": item["name"]}
            for item in self.db.ops.list("direction", limit=500)
            if item.get("state") == "active"
        ]
        return {"tasks": task_payloads(self.db), "departments": departments}

    @staticmethod
    def _version(data):
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию задачи.")
        return version

    def _values(self, data):
        if not isinstance(data, dict) or set(data) - self.editable_fields:
            raise ValidationError("Некорректные данные задачи.")
        title = data.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 500:
            raise ValidationError("Название задачи должно содержать от 1 до 500 символов.")
        dept = data.get("dept")
        direction = self.db.ops.get("direction", dept) if isinstance(dept, str) else None
        if not direction or direction.get("state") != "active":
            raise ValidationError("Выберите активное направление.")
        owner = data.get("owner")
        if owner is not None and (not isinstance(owner, str) or len(owner.strip()) > 200):
            raise ValidationError("Ответственный должен быть строкой не длиннее 200 символов.")
        note = data.get("note")
        if note is not None and (not isinstance(note, str) or len(note.strip()) > 2000):
            raise ValidationError("Примечание должно быть строкой не длиннее 2000 символов.")
        due = data.get("due")
        if due is not None and not isinstance(due, str):
            raise ValidationError("Некорректный срок задачи.")
        if due:
            try:
                datetime.strptime(due, "%Y-%m-%d")
            except ValueError as exc:
                raise ValidationError("Срок задачи должен быть в формате ГГГГ-ММ-ДД.") from exc
        kind = data.get("kind") or "ops"
        if kind not in {"ops", "project"}:
            raise ValidationError("Задача может быть операционной или проектной.")
        status = data.get("status") or "todo"
        if status not in self.statuses:
            raise ValidationError("Выберите один из пяти рабочих статусов.")
        return {
            "title": title.strip(), "dept": dept, "owner": owner.strip() if owner else None,
            "due": due or None, "kind": kind, "status": status,
            "note": note.strip() if note else None,
        }

    def update(self, task_id, data, source="dashboard:kanban", actor_id=None):
        if isinstance(data, dict) and not set(data) - {"version", "status"}:
            return self.update_status(task_id, data, source=source, actor_id=actor_id)
        return self.update_details(task_id, data, source=source, actor_id=actor_id)

    def update_status(self, task_id, data, source="dashboard:kanban", actor_id=None):
        if not isinstance(data, dict) or set(data) - {"version", "status"}:
            raise ValidationError("Некорректные данные задачи.")
        version = self._version(data)
        status = data.get("status")
        if status not in self.statuses:
            raise ValidationError("Перетаскивание поддерживает только пять рабочих статусов.")
        task = self.db.ops.update(
            "task", task_id, {"status": status}, source=source, actor_id=actor_id,
            expected_version=version,
        )
        return {"task": task}

    def update_details(self, task_id, data, source="dashboard:kanban", actor_id=None):
        if not isinstance(data, dict) or set(data) != self.editable_fields | {"version"}:
            raise ValidationError("Передайте версию и все редактируемые поля задачи.")
        version = self._version(data)
        current = self.db.ops.require("task", task_id)
        if current.get("kind") == "recurring":
            raise ValidationError("Регулярные циклы редактируются через бота.")
        values = self._values({key: data[key] for key in self.editable_fields})
        task = self.db.ops.update(
            "task", task_id, values, source=source, actor_id=actor_id,
            expected_version=version,
        )
        return {"task": task}

    def create(self, data, source="dashboard:kanban", actor_id=None):
        values = self._values(data)
        created = self.db.ops.create("task", {
            **values, "board": "dept", "confirmed": 1,
        }, source=source, actor_id=actor_id)
        task = next(item for item in task_payloads(self.db) if item["id"] == created["id"])
        return {"task": task}


class MiniMeetings:
    """Создание встреч и ручное редактирование фоллоу-апов для Telegram Mini App."""

    def __init__(self, db: DB, meeting_service: MeetingService):
        self.db = db
        self.meeting_service = meeting_service

    @staticmethod
    def _items(value, field):
        if not isinstance(value, list) or len(value) > 100:
            raise ValidationError(f"Поле {field} должно быть списком не более чем из 100 пунктов.")
        result = []
        for item in value:
            if not isinstance(item, str) or len(item.strip()) > 2000:
                raise ValidationError(f"Некорректный пункт в поле {field}.")
            if item.strip():
                result.append(item.strip())
        return result

    @staticmethod
    def _participants(value):
        if not isinstance(value, list) or len(value) > 50:
            raise ValidationError("Участники должны быть списком не более чем из 50 Telegram-ников.")
        result = []
        for handle in value:
            if not isinstance(handle, str) or not re.fullmatch(r"@[A-Za-z0-9_]{1,32}", handle):
                raise ValidationError("Участник должен быть указан как @username.")
            normalized = "@" + handle[1:].lower()
            if normalized not in result:
                result.append(normalized)
        return result

    def _delivery_chat_ids(self, value):
        if not isinstance(value, list) or len(value) > 50:
            raise ValidationError("Чаты доставки должны быть списком не более чем из 50 значений.")
        result = []
        for chat_id in value:
            if isinstance(chat_id, bool) or not isinstance(chat_id, int):
                raise ValidationError("Некорректный идентификатор чата доставки.")
            if not self.db.ops.get("chat", chat_id):
                raise ValidationError(f"Чат {chat_id} не привязан к боту.")
            if chat_id not in result:
                result.append(chat_id)
        return result

    def _meeting_datetime(self, value, field):
        if not isinstance(value, str) or not value.strip():
            raise ValidationError("Укажите начало и окончание встречи.")
        try:
            result = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError(f"Некорректные дата и время: {field}.") from exc
        if result.tzinfo is None:
            result = result.replace(tzinfo=self.meeting_service.tz)
        return result.astimezone(self.meeting_service.tz)

    def _chat_payload(self, meeting):
        chats = {row["chat_id"]: row["title"] for row in self.db.q("SELECT chat_id,title FROM chats")}
        return [
            {"chat_id": chat_id, "title": chats.get(chat_id) or str(chat_id)}
            for chat_id in self.meeting_service.recipients_for(meeting)
        ]

    def _payload(self, meeting):
        return {
            **meeting,
            "followup": latest_followup(self.db, meeting["uid"]),
            "recipient_chats": self._chat_payload(meeting),
        }

    def payload(self):
        self.meeting_service.sync(now=self.meeting_service.now(), mark_reminders=False)
        meetings = self.db.ops.list("meeting", limit=1000)
        people = [
            {
                "user_id": person["user_id"], "username": person["username"],
                "name": person.get("name") or person["username"], "email": person.get("email"),
            }
            for person in self.db.ops.list("person", limit=5000)
            if person.get("username") and not person.get("archived_at")
        ]
        chats = [
            {"chat_id": chat["chat_id"], "title": chat.get("title") or str(chat["chat_id"]), "kind": chat.get("kind")}
            for chat in self.db.ops.list("chat", limit=500)
        ]
        return {
            "meetings": [self._payload(meeting) for meeting in meetings],
            "people": people,
            "delivery_chats": chats,
            "default_delivery_chat_ids": self.meeting_service.recipients_for({}),
        }

    async def create(self, data, actor_id):
        fields = {"title", "start", "end", "participants", "delivery_chat_ids"}
        if not isinstance(data, dict) or set(data) != fields:
            raise ValidationError("Передайте название, начало, окончание, участников и чаты доставки.")
        title = data.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise ValidationError("Название встречи должно содержать от 1 до 200 символов.")
        start = self._meeting_datetime(data.get("start"), "начало")
        end = self._meeting_datetime(data.get("end"), "окончание")
        if end <= start:
            raise ValidationError("Окончание встречи должно быть позже начала.")
        if end - start > timedelta(days=7):
            raise ValidationError("Встреча не может длиться больше 7 суток.")
        created = await self.meeting_service.create(
            {
                "title": title.strip(),
                "start": start.isoformat(timespec="minutes"),
                "end": end.isoformat(timespec="minutes"),
                "participants": self._participants(data.get("participants")),
                "delivery_chat_ids": self._delivery_chat_ids(data.get("delivery_chat_ids")),
            },
            actor_id=actor_id,
            source="miniapp:meeting",
        )
        return {"meeting": self._payload(created)}

    def save_followup(self, meeting_id, data, actor_id):
        fields = {"version", "summary", "decisions", "tasks", "state"}
        if not isinstance(data, dict) or set(data) != fields:
            raise ValidationError("Передайте версию, итоги, решения, поручения и состояние фоллоу-апа.")
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary.strip()) > 20000:
            raise ValidationError("Итоги должны содержать от 1 до 20000 символов.")
        followup = self.meeting_service.save_followup(
            meeting_id,
            summary=summary,
            decisions=self._items(data.get("decisions"), "decisions"),
            tasks=self._items(data.get("tasks"), "tasks"),
            state=data.get("state"),
            expected_version=data.get("version"),
            actor_id=actor_id,
            source="miniapp:followup",
        )
        return {
            "meeting": self._payload(self.db.ops.require("meeting", meeting_id)),
            "followup": followup,
        }


CALENDAR_KIND_LABELS = {
    "open": "Открытый ивент",
    "closed": "Закрытый ивент",
    "partner_event": "Партнёрский ивент",
    "masterclass": "Мастер-класс",
    "leads": "Планёрка лидов",
    "team": "Общекомандная планёрка",
    "admin": "Встреча с администрацией",
    "interview": "Собеседование",
    "partner_call": "Партнёрский звонок",
    "trip": "Поездка",
    "one_on_one": "1-1",
}


class DashboardCalendar:
    """Единый живой календарь дашборда поверх встреч, CalDAV и фоллоу-апов."""

    editable_fields = {"title", "start", "end", "kind", "participants", "comments", "delivery_chat_ids"}

    def __init__(self, db: DB, mini: MiniMeetings):
        self.db = db
        self.mini = mini
        self.meeting_service = mini.meeting_service

    def payload(self):
        return {
            **self.mini.payload(),
            "kinds": [{"id": kind, "label": label} for kind, label in CALENDAR_KIND_LABELS.items()],
        }

    def _values(self, data):
        if not isinstance(data, dict) or set(data) != self.editable_fields:
            raise ValidationError("Передайте название, тип, даты, участников, комментарии и чаты доставки.")
        title = data.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise ValidationError("Название встречи должно содержать от 1 до 200 символов.")
        kind = data.get("kind")
        if kind not in CALENDAR_KIND_LABELS:
            raise ValidationError("Выберите один из поддержанных типов встречи.")
        comments = data.get("comments")
        if comments is not None and (not isinstance(comments, str) or len(comments.strip()) > 10000):
            raise ValidationError("Комментарии должны быть строкой не длиннее 10000 символов.")
        start = self.mini._meeting_datetime(data.get("start"), "начало")
        end = self.mini._meeting_datetime(data.get("end"), "окончание")
        if end <= start:
            raise ValidationError("Окончание встречи должно быть позже начала.")
        if end - start > timedelta(days=7):
            raise ValidationError("Встреча не может длиться больше 7 суток.")
        return {
            "title": title.strip(), "kind": kind,
            "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes"),
            "participants": self.mini._participants(data.get("participants")),
            "comments": comments.strip() if isinstance(comments, str) and comments.strip() else None,
            "delivery_chat_ids": self.mini._delivery_chat_ids(data.get("delivery_chat_ids")),
        }

    async def create(self, data, actor_id=None):
        created = await self.meeting_service.create(
            self._values(data), actor_id=actor_id, source="dashboard:calendar",
        )
        return {"meeting": self.mini._payload(created)}

    async def update(self, meeting_id, data, actor_id=None):
        if not isinstance(data, dict) or set(data) != self.editable_fields | {"version"}:
            raise ValidationError("Передайте актуальную версию и все редактируемые поля встречи.")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию встречи.")
        updated = await self.meeting_service.update(
            meeting_id, self._values({key: data[key] for key in self.editable_fields}), version,
            actor_id=actor_id, source="dashboard:calendar",
        )
        return {"meeting": self.mini._payload(updated)}

    async def cancel(self, meeting_id, data, actor_id=None):
        if not isinstance(data, dict) or set(data) != {"version"}:
            raise ValidationError("Передайте актуальную версию встречи.")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию встречи.")
        updated, _ = await self.meeting_service.cancel(
            meeting_id, actor_id=actor_id, expected_version=version,
            source="dashboard:calendar_delete",
        )
        return {"meeting": self.mini._payload(updated)}

    def save_followup(self, meeting_id, data, actor_id=None):
        fields = {"version", "summary", "decisions", "tasks", "state"}
        if not isinstance(data, dict) or set(data) != fields:
            raise ValidationError("Передайте версию, итоги, решения, поручения и состояние фоллоу-апа.")
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary.strip()) > 20000:
            raise ValidationError("Итоги должны содержать от 1 до 20000 символов.")
        followup = self.meeting_service.save_followup(
            meeting_id,
            summary=summary,
            decisions=self.mini._items(data.get("decisions"), "decisions"),
            tasks=self.mini._items(data.get("tasks"), "tasks"),
            state=data.get("state"),
            expected_version=data.get("version"),
            actor_id=actor_id,
            source="dashboard:followup",
        )
        return {
            "meeting": self.mini._payload(self.db.ops.require("meeting", meeting_id)),
            "followup": followup,
        }


class DashboardAPIServer:
    def __init__(
        self, db, meeting_service, host="127.0.0.1", port=8081, directory=None, board=None,
        mini_auth=None, attachment_root=None,
    ):
        self.directory = directory or UserDirectory(db, meeting_service)
        self.board = board or TaskBoard(db)
        self.meetings = MiniMeetings(db, meeting_service)
        self.calendar = DashboardCalendar(db, self.meetings)
        self.bookings = RoomBookings(db, self.meetings)
        self.knowledge = KnowledgeBase(db)
        attachments = Path(attachment_root or ROOT / "data" / "attachments").resolve()
        self.artifacts = ArtifactBoard(db, attachments)
        self.activities = ActivityBoard(db, self.meetings, attachments)
        self.mini_auth = mini_auth
        api = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "BigLionDashboard/1.0"

            def log_message(self, fmt, *args):
                log.info("dashboard API: " + fmt, *args)

            def _json(self, code, payload):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _origin_allowed(self):
                origin = self.headers.get("Origin")
                return not origin or urlparse(origin).netloc == self.headers.get("Host", "")

            def _body(self):
                length = int(self.headers.get("Content-Length", "0"))
                if length > 64 * 1024:
                    raise ValidationError("Слишком большой запрос.")
                return json.loads(self.rfile.read(length) or b"{}")

            def _raw_body(self, limit):
                length = int(self.headers.get("Content-Length", "0"))
                if length > limit:
                    raise UploadTooLargeError("Файл превышает ограничение 20 МБ.")
                content = self.rfile.read(length)
                if len(content) != length:
                    raise ValidationError("Файл передан не полностью. Повторите загрузку.")
                return content

            def _attachment(self, stored_name):
                target, filename, content_type = api.download_attachment(stored_name)
                body = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Disposition",
                    "attachment; filename=download" + target.suffix + "; filename*=UTF-8''" + quote(filename),
                )
                self.end_headers()
                self.wfile.write(body)

            def _mini_principal(self):
                if not api.mini_auth:
                    raise MiniAppAuthError("Mini App не настроен на сервере.", status=503)
                return api.mini_auth.authenticate(self.headers.get("X-Telegram-Init-Data", ""))

            def do_GET(self):
                try:
                    parsed = urlparse(self.path)
                    if parsed.path == "/api/health":
                        return self._json(200, {"ok": True})
                    if parsed.path == "/api/mini/tasks":
                        user = self._mini_principal()
                        return self._json(200, {**api.task_payload(), "user": user})
                    if parsed.path == "/api/mini/meetings":
                        user = self._mini_principal()
                        return self._json(200, {**api.meetings_payload(), "user": user})
                    if parsed.path == "/api/tasks":
                        return self._json(200, api.task_payload())
                    if parsed.path == "/api/calendar":
                        return self._json(200, api.calendar_payload())
                    if parsed.path == "/api/bookings":
                        return self._json(200, api.bookings_payload())
                    if parsed.path == "/api/knowledge":
                        return self._json(200, api.knowledge_payload())
                    if parsed.path == "/api/artifacts":
                        return self._json(200, api.artifacts_payload())
                    if parsed.path == "/api/activities":
                        return self._json(200, api.activities_payload())
                    attachment_match = re.fullmatch(r"/api/attachments/([^/]+)", parsed.path)
                    if attachment_match:
                        return self._attachment(attachment_match.group(1))
                    if parsed.path == "/api/users":
                        search = parse_qs(parsed.query).get("search", [""])[0]
                        return self._json(200, api.payload(search))
                    return self._json(404, {"error": "Раздел не найден."})
                except MiniAppAuthError as exc:
                    return self._json(exc.status, {"error": str(exc)})
                except NotFoundError as exc:
                    return self._json(404, {"error": str(exc)})
                except Exception:
                    log.exception("Dashboard GET failed")
                    return self._json(500, {"error": "Не удалось загрузить данные дашборда."})

            def do_POST(self):
                try:
                    if not self._origin_allowed():
                        return self._json(403, {"error": "Запрос с другого источника отклонён."})
                    parsed = urlparse(self.path)
                    path = parsed.path
                    query = parse_qs(parsed.query)
                    upload_match = re.fullmatch(r"/api/activities/(M\d+)/files", path)
                    if upload_match:
                        result = api.upload_activity_file(
                            upload_match.group(1), query.get("filename", [""])[0],
                            self._raw_body(MAX_ATTACHMENT_BYTES),
                        )
                    elif path == "/api/artifacts/files":
                        result = api.create_artifact_file(
                            query.get("dept", [""])[0], query.get("title", [""])[0],
                            query.get("description", [""])[0], query.get("filename", [""])[0],
                            self._raw_body(MAX_ATTACHMENT_BYTES),
                        )
                    elif path == "/api/artifacts":
                        result = api.create_artifact(self._body())
                    elif path == "/api/tasks":
                        result = api.create_task(self._body())
                    elif path == "/api/calendar":
                        result = api.create_calendar_meeting(self._body())
                    elif path == "/api/bookings":
                        result = api.create_booking(self._body())
                    elif path == "/api/knowledge":
                        result = api.create_knowledge_item(self._body())
                    elif path == "/api/users":
                        result = api.create_user(self._body())
                    elif path == "/api/mini/tasks":
                        principal = self._mini_principal()
                        result = api.create_mini_task(self._body(), principal["user_id"])
                    elif path == "/api/mini/meetings":
                        principal = self._mini_principal()
                        result = api.create_mini_meeting(self._body(), principal["user_id"])
                    else:
                        return self._json(404, {"error": "Раздел не найден."})
                    return self._json(201, result)
                except MiniAppAuthError as exc:
                    return self._json(exc.status, {"error": str(exc)})
                except UploadTooLargeError as exc:
                    return self._json(413, {"error": str(exc)})
                except ConflictError as exc:
                    return self._json(409, {"error": str(exc), "current": exc.current})
                except (ValidationError, NotFoundError) as exc:
                    code = 404 if isinstance(exc, NotFoundError) else 400
                    return self._json(code, {"error": str(exc)})
                except (ValueError, TypeError, json.JSONDecodeError):
                    return self._json(400, {"error": "Некорректный JSON-запрос."})
                except Exception:
                    log.exception("Dashboard POST failed")
                    return self._json(500, {"error": "Не удалось создать объект."})

            def do_PUT(self):
                try:
                    if not self._origin_allowed():
                        return self._json(403, {"error": "Запрос с другого источника отклонён."})
                    parsed = urlparse(self.path)
                    path = parsed.path
                    query = parse_qs(parsed.query)
                    task_match = re.fullmatch(r"/api/tasks/(T\d+)", path)
                    calendar_match = re.fullmatch(r"/api/calendar/(M\d+)", path)
                    calendar_followup_match = re.fullmatch(r"/api/calendar/(M\d+)/followup", path)
                    booking_match = re.fullmatch(r"/api/bookings/(B\d+)", path)
                    knowledge_match = re.fullmatch(r"/api/knowledge/(K\d+)", path)
                    artifact_file_match = re.fullmatch(r"/api/artifacts/(\d+)/files", path)
                    artifact_match = re.fullmatch(r"/api/artifacts/(\d+)", path)
                    mini_task_match = re.fullmatch(r"/api/mini/tasks/(T\d+)", path)
                    mini_followup_match = re.fullmatch(r"/api/mini/meetings/(M\d+)/followup", path)
                    user_match = re.fullmatch(r"/api/users/(-?\d+)", path)
                    if calendar_followup_match:
                        result = api.update_calendar_followup(calendar_followup_match.group(1), self._body())
                    elif calendar_match:
                        result = api.update_calendar_meeting(calendar_match.group(1), self._body())
                    elif booking_match:
                        result = api.update_booking(booking_match.group(1), self._body())
                    elif knowledge_match:
                        result = api.update_knowledge_item(knowledge_match.group(1), self._body())
                    elif artifact_file_match:
                        result = api.update_artifact_file(
                            int(artifact_file_match.group(1)), query.get("title", [""])[0],
                            query.get("description", [""])[0], int(query.get("version", [""])[0]),
                            query.get("filename", [""])[0], self._raw_body(MAX_ATTACHMENT_BYTES),
                        )
                    elif artifact_match:
                        result = api.update_artifact(int(artifact_match.group(1)), self._body())
                    elif mini_task_match:
                        principal = self._mini_principal()
                        result = api.update_mini_task(
                            mini_task_match.group(1), self._body(), principal["user_id"],
                        )
                    elif mini_followup_match:
                        principal = self._mini_principal()
                        result = api.update_mini_followup(
                            mini_followup_match.group(1), self._body(), principal["user_id"],
                        )
                    elif task_match:
                        result = api.update_task(task_match.group(1), self._body())
                    elif user_match:
                        result = api.update(int(user_match.group(1)), self._body())
                    else:
                        return self._json(404, {"error": "Объект не найден."})
                    return self._json(200, result)
                except MiniAppAuthError as exc:
                    return self._json(exc.status, {"error": str(exc)})
                except UploadTooLargeError as exc:
                    return self._json(413, {"error": str(exc)})
                except ConflictError as exc:
                    return self._json(409, {"error": str(exc), "current": exc.current})
                except (ValidationError, NotFoundError) as exc:
                    code = 404 if isinstance(exc, NotFoundError) else 400
                    return self._json(code, {"error": str(exc)})
                except (ValueError, TypeError, json.JSONDecodeError):
                    return self._json(400, {"error": "Некорректный JSON-запрос."})
                except Exception:
                    log.exception("Dashboard PUT failed")
                    return self._json(500, {"error": "Не удалось сохранить изменение."})

            def do_DELETE(self):
                try:
                    if not self._origin_allowed():
                        return self._json(403, {"error": "Запрос с другого источника отклонён."})
                    path = urlparse(self.path).path
                    calendar_match = re.fullmatch(r"/api/calendar/(M\d+)", path)
                    booking_match = re.fullmatch(r"/api/bookings/(B\d+)", path)
                    artifact_match = re.fullmatch(r"/api/artifacts/(\d+)", path)
                    user_match = re.fullmatch(r"/api/users/(-?\d+)", path)
                    if calendar_match:
                        result = api.delete_calendar_meeting(calendar_match.group(1), self._body())
                    elif booking_match:
                        result = api.delete_booking(booking_match.group(1), self._body())
                    elif artifact_match:
                        result = api.delete_artifact(int(artifact_match.group(1)), self._body())
                    elif user_match:
                        result = api.delete_user(int(user_match.group(1)), self._body())
                    else:
                        return self._json(404, {"error": "Объект не найден."})
                    return self._json(200, result)
                except ConflictError as exc:
                    return self._json(409, {"error": str(exc), "current": exc.current})
                except (ValidationError, NotFoundError) as exc:
                    code = 404 if isinstance(exc, NotFoundError) else 400
                    return self._json(code, {"error": str(exc)})
                except (ValueError, TypeError, json.JSONDecodeError):
                    return self._json(400, {"error": "Некорректный JSON-запрос."})
                except Exception:
                    log.exception("Dashboard DELETE failed")
                    return self._json(500, {"error": "Не удалось удалить объект."})

        self.httpd = ThreadingHTTPServer((host, int(port)), Handler)
        self.httpd.daemon_threads = True
        self.thread = None

    @property
    def host(self):
        return self.httpd.server_address[0]

    @property
    def port(self):
        return self.httpd.server_address[1]

    def payload(self, search=""):
        return self.directory.payload(search)

    def update(self, user_id, data):
        return asyncio.run(self.directory.update_user(user_id, data))

    def create_user(self, data):
        return self.directory.create_user(data)

    def delete_user(self, user_id, data):
        return self.directory.delete_user(user_id, data)

    def task_payload(self):
        return self.board.payload()

    def update_task(self, task_id, data):
        return self.board.update(task_id, data)

    def create_task(self, data):
        return self.board.create(data)

    def create_mini_task(self, data, actor_id):
        return self.board.create(data, source="miniapp:kanban", actor_id=actor_id)

    def update_mini_task(self, task_id, data, actor_id):
        return self.board.update(
            task_id, data, source="miniapp:kanban", actor_id=actor_id,
        )

    def meetings_payload(self):
        return self.meetings.payload()

    def create_mini_meeting(self, data, actor_id):
        return asyncio.run(self.meetings.create(data, actor_id))

    def update_mini_followup(self, meeting_id, data, actor_id):
        return self.meetings.save_followup(meeting_id, data, actor_id)

    def calendar_payload(self):
        return {**self.calendar.payload(), **self.bookings.payload()}

    def bookings_payload(self):
        return self.bookings.payload()

    def create_booking(self, data):
        return self.bookings.create(data)

    def update_booking(self, booking_id, data):
        return self.bookings.update(booking_id, data)

    def delete_booking(self, booking_id, data):
        return self.bookings.cancel(booking_id, data)

    def create_calendar_meeting(self, data):
        return asyncio.run(self.calendar.create(data))

    def update_calendar_meeting(self, meeting_id, data):
        return asyncio.run(self.calendar.update(meeting_id, data))

    def update_calendar_followup(self, meeting_id, data):
        return self.calendar.save_followup(meeting_id, data)

    def delete_calendar_meeting(self, meeting_id, data):
        return asyncio.run(self.calendar.cancel(meeting_id, data))

    def knowledge_payload(self):
        return self.knowledge.payload()

    def create_knowledge_item(self, data):
        return self.knowledge.create(data)

    def update_knowledge_item(self, item_id, data):
        return self.knowledge.update(item_id, data)

    def artifacts_payload(self):
        return self.artifacts.payload()

    def create_artifact(self, data):
        return self.artifacts.create(data)

    def create_artifact_file(self, dept, title, description, filename, content):
        return self.artifacts.create_file(dept, title, description, filename, content)

    def update_artifact(self, artifact_id, data):
        return self.artifacts.update(artifact_id, data)

    def update_artifact_file(self, artifact_id, title, description, version, filename, content):
        return self.artifacts.update_file(artifact_id, title, description, version, filename, content)

    def delete_artifact(self, artifact_id, data):
        return self.artifacts.delete(artifact_id, data)

    def activities_payload(self):
        return self.activities.payload()

    def upload_activity_file(self, meeting_id, filename, content):
        return self.activities.upload(meeting_id, filename, content)

    def download_attachment(self, stored_name):
        return self.activities.download(stored_name)

    def start(self):
        if self.thread and self.thread.is_alive():
            return self
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="dashboard-api", daemon=True)
        self.thread.start()
        log.info("Dashboard users API: http://%s:%s", self.host, self.port)
        return self

    def stop(self):
        if self.thread and self.thread.is_alive():
            self.httpd.shutdown()
            self.thread.join(timeout=5)
        self.httpd.server_close()


def main():
    parser = argparse.ArgumentParser(description="Локальный API дашборда дашборда")
    parser.add_argument("--host", default=os.environ.get("DASHBOARD_API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("DASHBOARD_API_PORT", "8081")))
    parser.add_argument("--db-path", default=os.environ.get("DASHBOARD_DB_PATH"))
    parser.add_argument("--attachment-root", default=os.environ.get("DASHBOARD_ATTACHMENT_ROOT"))
    parser.add_argument("--no-network", action="store_true", help="Запретить CalDAV и SMTP для безопасной проверки")
    args = parser.parse_args()
    os.chdir(ROOT)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    db = DB(args.db_path or cfg.get("db_path", str(ROOT / "data" / "club.db")))
    db.seed(json.loads((ROOT / "bot" / "seed.json").read_text(encoding="utf-8")))
    tz = cfg.get("timezone", "Europe/Moscow")
    caldav_cfg = {} if args.no_network else cfg.get("caldav", {})
    smtp_cfg = {} if args.no_network else cfg.get("smtp", {})
    service = MeetingService(
        db, Calendar(caldav_cfg, tz), InvitationMailer(smtp_cfg, tz), tz, cfg=cfg.get("meetings", {}),
    )
    mini_auth = MiniAppAuth(db, os.environ.get("MINIAPP_TELEGRAM_TOKEN") or cfg.get("telegram_token"))
    server = DashboardAPIServer(
        db, service, args.host, args.port, mini_auth=mini_auth, attachment_root=args.attachment_root,
    ).start()
    print(f"API дашборда: http://{server.host}:{server.port}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()


if __name__ == "__main__":
    main()
