"""Единые прикладные операции, версии объектов и журнал изменений.

Telegram, дашборд и Mini App должны вызывать этот слой вместо самостоятельной
записи в таблицы. Класс не содержит проверок ролей: они относятся к интерфейсу,
а в целевой модели Клуба роли информационные.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class ModelError(ValueError):
    """Базовая ошибка прикладной операции."""


class ValidationError(ModelError):
    """Некорректные или неполные данные."""


class NotFoundError(ModelError):
    """Объект не найден."""


class ConflictError(ModelError):
    """Клиент пытается изменить устаревшую версию объекта."""

    def __init__(self, entity: str, object_id: Any, current: dict[str, Any]):
        super().__init__(
            f"Объект {entity}:{object_id} уже изменён. "
            f"Актуальная версия: {current['version']}."
        )
        self.entity = entity
        self.object_id = object_id
        self.current = current


@dataclass(frozen=True)
class EntitySpec:
    table: str
    id_field: str = "id"
    prefix: str | None = None
    auto_id: bool = True
    sequence_key: str | None = None
    fields: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    defaults: dict[str, Any] = field(default_factory=dict)
    json_fields: tuple[str, ...] = ()
    choices: dict[str, tuple[str, ...]] = field(default_factory=dict)
    order_by: str = "created_at"


TASK_STATUSES = ("backlog", "todo", "doing", "review", "done", "cancelled")
MEETING_KINDS = (
    "open", "closed", "partner_event", "masterclass", "leads", "team", "admin",
    "interview", "partner_call", "trip", "one_on_one",
)

ENTITIES: dict[str, EntitySpec] = {
    "direction": EntitySpec(
        table="directions", id_field="code", auto_id=False,
        fields=("name", "description", "state"), required=("name",),
        defaults={"state": "active"}, choices={"state": ("active", "archive")},
        order_by="code",
    ),
    "person": EntitySpec(
        table="people", id_field="user_id", auto_id=False,
        fields=(
            "username", "name", "dept", "role", "email", "roles", "departments", "contacts", "notes",
            "position", "phone", "education_program", "birth_date", "status", "archived_at",
        ),
        json_fields=("roles", "departments"),
        defaults={"roles": [], "departments": [], "status": "tasks"},
        choices={"status": ("tasks", "hold")}, order_by="name",
    ),
    "chat": EntitySpec(
        table="chats", id_field="chat_id", auto_id=False,
        fields=("title", "kind", "dept", "mode"), defaults={"mode": "commands"},
        choices={"mode": ("commands", "full", "delivery")}, order_by="title",
    ),
    "idea": EntitySpec(
        table="ideas", prefix="I", fields=(
            "text", "dept", "author_user_id", "status", "comments", "project_id", "task_id", "event_id",
        ),
        required=("text",), defaults={"status": "new", "comments": []}, json_fields=("comments",),
        choices={"status": ("new", "discussing", "implementing", "implemented", "paused", "rejected")},
    ),
    "project": EntitySpec(
        table="projects", prefix="P", fields=(
            "title", "dept", "description", "owner", "owner_user_id", "due", "status",
        ),
        required=("title",), defaults={"status": "planned"},
        choices={"status": ("planned", "active", "paused", "done", "cancelled")}, order_by="due",
    ),
    "task": EntitySpec(
        table="tasks", prefix="T", sequence_key="task_seq", fields=(
            "title", "dept", "owner", "owner_user_id", "status", "confirmed", "due", "kr", "source",
            "chat_id", "message_id", "recurring", "kind", "board", "stream", "event_id", "project_id",
            "confidence", "needs_review", "note", "done_at", "due_history", "created_by", "updated_by",
        ),
        required=("title",), defaults={
            "status": "todo", "confirmed": 1, "source": "manual", "kind": "ops", "board": "dept",
            "needs_review": 0, "due_history": [],
        },
        json_fields=("due_history",), choices={
            "status": TASK_STATUSES, "kind": ("project", "ops", "recurring"), "board": ("dept", "heads"),
        },
        order_by="due",
    ),
    "recurring_process": EntitySpec(
        table="recurring_processes", prefix="R", fields=(
            "title", "dept", "owner", "owner_user_id", "schedule", "checklist", "relative_due", "state",
        ),
        required=("title", "schedule"), defaults={"state": "active", "checklist": []}, json_fields=("checklist",),
        choices={"state": ("active", "paused", "archive")},
    ),
    "meeting": EntitySpec(
        table="meetings", id_field="uid", prefix="M", sequence_key="meeting_seq", fields=(
            "title", "start", "end", "kind", "comments", "chat_id", "participants",
            "calendar_event_id", "calendar_url", "dept", "project_id", "status", "closure_state",
            "invitations", "delivery_chat_ids", "followup_reminded_at", "calendar_error", "created_by", "updated_by",
        ),
        required=("title",), defaults={
            "kind": "team", "participants": [], "status": "planned", "closure_state": "neutral",
            "invitations": [], "delivery_chat_ids": [],
        },
        json_fields=("participants", "invitations", "delivery_chat_ids"), choices={
            "kind": MEETING_KINDS, "status": ("planned", "done", "cancelled"),
            "closure_state": ("neutral", "yellow", "green", "red"),
        },
        order_by="start",
    ),
    "room_booking": EntitySpec(
        table="room_bookings", prefix="B", fields=(
            "title", "venue", "room", "start", "end", "meeting_id", "comments", "status",
            "created_by", "updated_by",
        ),
        required=("title", "venue", "room", "start", "end"),
        defaults={"status": "active"}, choices={"status": ("active", "cancelled")},
        order_by="start",
    ),
    "followup": EntitySpec(
        table="followups", prefix="F", fields=(
            "meeting_id", "summary", "decisions", "tasks", "links", "recipients", "deliveries", "state",
            "pending_review", "author_user_id",
        ),
        required=("meeting_id", "summary"), defaults={
            "decisions": [], "tasks": [], "links": [], "recipients": [], "deliveries": [], "state": "draft",
            "pending_review": 0,
        },
        json_fields=("decisions", "tasks", "links", "recipients", "deliveries"),
        choices={"state": ("missing", "draft", "ready", "partial", "delivered", "error")},
    ),
    "event": EntitySpec(
        table="events", prefix="E", sequence_key="event_seq", fields=(
            "title", "date", "month", "kind", "dept", "status", "place", "note", "src", "created_by", "updated_by",
        ),
        required=("title",), defaults={"status": "planned", "kind": "open"},
        choices={"status": ("idea", "planned", "confirmed", "held", "cancelled")}, order_by="date",
    ),
    "knowledge_item": EntitySpec(
        table="knowledge_items", prefix="K", fields=(
            "category", "question", "content", "dept", "source", "links", "author_user_id", "state",
        ),
        required=("question", "content"), defaults={"links": [], "state": "active"}, json_fields=("links",),
        choices={"state": ("active", "archive")},
    ),
    "artifact": EntitySpec(
        table="artifacts", prefix=None, fields=(
            "dept", "title", "url", "description", "file_name", "kind", "auto", "added_by", "chat_id", "added_at", "object_type", "object_id", "source",
        ),
        required=("url",), defaults={"auto": 0}, order_by="added_at",
    ),
    "motivation": EntitySpec(
        table="motivations", prefix="MO", fields=("kind", "author_name", "text", "file_id", "tags", "active"),
        required=("kind",), defaults={"tags": [], "active": 1}, json_fields=("tags",),
        choices={"kind": ("quote", "text", "image", "video_note")},
    ),
    "sanction": EntitySpec(
        table="sanctions", prefix="SN", fields=(
            "user_id", "date", "reason", "measure", "comment", "evidence", "state", "author_user_id",
        ),
        required=("user_id", "reason"), defaults={"state": "active"},
        choices={"state": ("active", "closed", "cancelled")}, order_by="date",
    ),
    "metric": EntitySpec(
        table="metrics", prefix="MT", fields=("name", "value", "unit", "period", "source", "links"),
        required=("name", "value"), defaults={"links": []}, json_fields=("links",), order_by="name",
    ),
    "activity": EntitySpec(
        table="activity_stats", prefix="A", fields=(
            "chat_id", "period_start", "period_end", "messages", "active_users", "voices", "replies", "payload",
        ),
        required=("chat_id", "period_start"), defaults={"payload": {}}, json_fields=("payload",),
        order_by="period_start",
    ),
}


class Operations:
    """Транзакционные CRUD-операции с оптимистичным контролем версий."""

    def __init__(self, db):
        self.db = db

    def spec(self, entity: str) -> EntitySpec:
        try:
            return ENTITIES[entity]
        except KeyError as exc:
            raise ValidationError(f"Неизвестный тип объекта: {entity}") from exc

    def get(self, entity: str, object_id: Any) -> dict[str, Any] | None:
        spec = self.spec(entity)
        row = self.db.one(f"SELECT * FROM {spec.table} WHERE {spec.id_field}=?", object_id)
        return self._decode(spec, row) if row else None

    def require(self, entity: str, object_id: Any) -> dict[str, Any]:
        obj = self.get(entity, object_id)
        if obj is None:
            raise NotFoundError(f"Объект не найден: {entity}:{object_id}")
        return obj

    def list(self, entity: str, limit: int = 100, **filters: Any) -> list[dict[str, Any]]:
        spec = self.spec(entity)
        unknown = set(filters) - set(spec.fields)
        if unknown:
            raise ValidationError(f"Неизвестные поля фильтра: {', '.join(sorted(unknown))}")
        where, params = [], []
        for key, value in filters.items():
            where.append(f"{key}=?")
            params.append(self._encode_value(spec, key, value))
        sql = f"SELECT * FROM {spec.table}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY {spec.order_by} IS NULL, {spec.order_by} LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        return [self._decode(spec, row) for row in self.db.q(sql, *params)]

    def create(
        self, entity: str, data: dict[str, Any], *, actor_id: int | None = None, source: str = "manual",
    ) -> dict[str, Any]:
        spec = self.spec(entity)
        values = dict(spec.defaults)
        values.update(data)
        object_id = values.pop(spec.id_field, None)
        self._set_author(spec, values, actor_id, creating=True)
        self._validate(spec, values)
        timestamp = _now_iso()

        with self.db.transaction() as conn:
            if object_id is None and spec.auto_id and spec.prefix:
                object_id = self._next_id(conn, entity, spec)
            if object_id is None and not spec.auto_id:
                raise ValidationError(f"Нужно указать {spec.id_field}.")
            columns = list(values)
            params = [self._encode_value(spec, key, values[key]) for key in columns]
            if object_id is not None:
                columns.insert(0, spec.id_field)
                params.insert(0, object_id)
            columns.extend(("created_at", "updated_at", "version"))
            params.extend((timestamp, timestamp, 1))
            placeholders = ",".join("?" for _ in columns)
            try:
                cur = conn.execute(
                    f"INSERT INTO {spec.table} ({','.join(columns)}) VALUES ({placeholders})", params,
                )
            except sqlite3.IntegrityError as exc:
                raise ValidationError(f"Не удалось создать {entity}: объект уже существует или данные некорректны.") from exc
            if object_id is None:
                object_id = cur.lastrowid
            after = self._decode(spec, dict(conn.execute(
                f"SELECT * FROM {spec.table} WHERE {spec.id_field}=?", (object_id,),
            ).fetchone()))
            self._audit(conn, entity, object_id, "create", actor_id, source, None, after, 1)
        return after

    def update(
        self, entity: str, object_id: Any, data: dict[str, Any], *, actor_id: int | None = None,
        source: str = "manual", expected_version: int | None = None,
    ) -> dict[str, Any]:
        spec = self.spec(entity)
        values = dict(data)
        values.pop(spec.id_field, None)
        self._set_author(spec, values, actor_id, creating=False)
        self._validate(spec, values, partial=True)

        with self.db.transaction() as conn:
            row = conn.execute(f"SELECT * FROM {spec.table} WHERE {spec.id_field}=?", (object_id,)).fetchone()
            if not row:
                raise NotFoundError(f"Объект не найден: {entity}:{object_id}")
            before = self._decode(spec, dict(row))
            if expected_version is not None and int(expected_version) != before["version"]:
                raise ConflictError(entity, object_id, before)

            if entity == "task":
                self._task_side_effects(before, values)
            timestamp = _now_iso()
            changed = {}
            for key, value in values.items():
                encoded = self._encode_value(spec, key, value)
                current = self._encode_value(spec, key, before.get(key))
                if encoded != current:
                    changed[key] = value
            if not changed:
                return before

            changed["updated_at"] = timestamp
            assignments = ",".join(f"{key}=?" for key in changed)
            params = [self._encode_value(spec, key, value) for key, value in changed.items()]
            params.extend((object_id, before["version"]))
            cur = conn.execute(
                f"UPDATE {spec.table} SET {assignments},version=version+1 WHERE {spec.id_field}=? AND version=?", params,
            )
            if cur.rowcount != 1:
                current = self.get(entity, object_id)
                raise ConflictError(entity, object_id, current or before)
            after = self._decode(spec, dict(conn.execute(
                f"SELECT * FROM {spec.table} WHERE {spec.id_field}=?", (object_id,),
            ).fetchone()))
            self._audit(conn, entity, object_id, "update", actor_id, source, before, after, after["version"])
        return after

    def delete(
        self, entity: str, object_id: Any, *, actor_id: int | None = None,
        source: str = "manual", expected_version: int | None = None,
    ) -> dict[str, Any]:
        """Удалить объект с оптимистичной проверкой версии и записью аудита."""
        spec = self.spec(entity)
        with self.db.transaction() as conn:
            row = conn.execute(f"SELECT * FROM {spec.table} WHERE {spec.id_field}=?", (object_id,)).fetchone()
            if not row:
                raise NotFoundError(f"Объект не найден: {entity}:{object_id}")
            before = self._decode(spec, dict(row))
            if expected_version is not None and int(expected_version) != before["version"]:
                raise ConflictError(entity, object_id, before)
            cur = conn.execute(
                f"DELETE FROM {spec.table} WHERE {spec.id_field}=? AND version=?",
                (object_id, before["version"]),
            )
            if cur.rowcount != 1:
                current = self.get(entity, object_id)
                raise ConflictError(entity, object_id, current or before)
            self._audit(
                conn, entity, object_id, "delete", actor_id, source,
                before, None, before["version"],
            )
        return before

    def history(self, entity: str, object_id: Any, limit: int = 100) -> list[dict[str, Any]]:
        self.spec(entity)
        rows = self.db.q(
            """SELECT * FROM audit_log WHERE entity_type=? AND entity_id=?
               ORDER BY id DESC LIMIT ?""", entity, str(object_id), max(1, min(int(limit), 1000)),
        )
        for row in rows:
            for key in ("changes", "before", "after"):
                row[key] = json.loads(row[key]) if row[key] else None
        return rows

    def _validate(self, spec: EntitySpec, values: dict[str, Any], partial: bool = False) -> None:
        unknown = set(values) - set(spec.fields)
        if unknown:
            raise ValidationError(f"Неизвестные поля: {', '.join(sorted(unknown))}")
        if not partial:
            missing = [key for key in spec.required if values.get(key) in (None, "")]
            if missing:
                raise ValidationError(f"Не заполнены обязательные поля: {', '.join(missing)}")
        for key, choices in spec.choices.items():
            if key in values and values[key] is not None and values[key] not in choices:
                raise ValidationError(f"Недопустимое значение {key}: {values[key]}")

    @staticmethod
    def _set_author(spec: EntitySpec, values: dict[str, Any], actor_id: int | None, creating: bool) -> None:
        if actor_id is None:
            return
        if "author_user_id" in spec.fields and creating:
            values.setdefault("author_user_id", actor_id)
        if "created_by" in spec.fields and creating:
            values.setdefault("created_by", actor_id)
        if "updated_by" in spec.fields and not creating:
            values["updated_by"] = actor_id

    @staticmethod
    def _task_side_effects(before: dict[str, Any], values: dict[str, Any]) -> None:
        if "due" in values and values["due"] and before.get("due") and values["due"] != before["due"]:
            history = list(before.get("due_history") or [])
            history.append({"from": before["due"], "to": values["due"], "at": _now_iso()})
            values["due_history"] = history
        if values.get("status") == "done" and before.get("status") != "done":
            values["done_at"] = _now_iso()
        elif "status" in values and values["status"] != "done" and before.get("status") == "done":
            values["done_at"] = None

    @staticmethod
    def _encode_value(spec: EntitySpec, key: str, value: Any) -> Any:
        if key in spec.json_fields and value is not None:
            return json.dumps(value, ensure_ascii=False)
        return value

    @staticmethod
    def _decode(spec: EntitySpec, row: dict[str, Any]) -> dict[str, Any]:
        result = dict(row)
        for key in spec.json_fields:
            if result.get(key) is not None and isinstance(result[key], str):
                result[key] = json.loads(result[key])
        return result

    @staticmethod
    def _next_id(conn: sqlite3.Connection, entity: str, spec: EntitySpec) -> str:
        key = spec.sequence_key or f"{entity}_seq"
        row = conn.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        sequence = json.loads(row["v"]) if row else 100
        max_existing = 0
        for item in conn.execute(f"SELECT {spec.id_field} FROM {spec.table}").fetchall():
            value = str(item[0] or "")
            if value.startswith(spec.prefix) and value[len(spec.prefix):].isdigit():
                max_existing = max(max_existing, int(value[len(spec.prefix):]))
        sequence = max(int(sequence), max_existing, 100) + 1
        conn.execute(
            "INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(sequence, ensure_ascii=False)),
        )
        return f"{spec.prefix}{sequence}"

    @staticmethod
    def _audit(
        conn: sqlite3.Connection, entity: str, object_id: Any, action: str, actor_id: int | None,
        source: str, before: dict[str, Any] | None, after: dict[str, Any] | None, version: int,
    ) -> None:
        changes = None
        if before is not None and after is not None:
            changes = {
                key: {"from": before.get(key), "to": value}
                for key, value in after.items()
                if before.get(key) != value
            }
        dump = lambda value: json.dumps(value, ensure_ascii=False) if value is not None else None
        conn.execute(
            """INSERT INTO audit_log
               (entity_type,entity_id,action,actor_id,source,changes,before,after,version,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (entity, str(object_id), action, actor_id, source, dump(changes), dump(before), dump(after), version, _now_iso()),
        )
