"""База знаний и мероприятия дашборда поверх общей предметной модели."""
from __future__ import annotations

import mimetypes
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse

from .db import now_iso
from .operations import NotFoundError, ValidationError

ACTIVITY_KIND_LABELS = {
    "open": "Открытый ивент", "closed": "Закрытый ивент",
    "trip": "Поездка", "masterclass": "Мастер-класс",
}
ACTIVITY_KINDS = tuple(ACTIVITY_KIND_LABELS)
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
ATTACHMENT_NAME_RE = re.compile(r"[A-Za-z0-9_-]{10,64}\.[a-z0-9]{1,10}")
ALLOWED_ATTACHMENT_SUFFIXES = {
    ".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt",
    ".ppt", ".pptx", ".xls", ".xlsx", ".csv", ".png", ".jpg", ".jpeg", ".webp",
}


class UploadTooLargeError(ValidationError):
    """Загруженный файл превышает согласованный лимит."""


def _optional_text(data, field, limit):
    value = data.get(field)
    if value is not None and not isinstance(value, str):
        raise ValidationError(f"Поле {field} должно быть строкой.")
    result = value.strip() if isinstance(value, str) else ""
    if len(result) > limit:
        raise ValidationError(f"Поле {field} должно быть не длиннее {limit} символов.")
    return result or None


class KnowledgeBase:
    editable_fields = {"category", "question", "content", "dept", "source", "links"}

    def __init__(self, db):
        self.db = db

    def payload(self):
        items = self.db.ops.list("knowledge_item", limit=1000)
        items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        directions = [
            {"code": item["code"], "name": item["name"]}
            for item in self.db.ops.list("direction", limit=500)
            if item.get("state") == "active"
        ]
        return {"items": items, "directions": directions}

    def _values(self, data):
        question = _optional_text(data, "question", 500)
        content = _optional_text(data, "content", 30000)
        if not question or not content:
            raise ValidationError("Заполните название и содержание материала.")
        dept = _optional_text(data, "dept", 80)
        if dept:
            direction = self.db.ops.get("direction", dept)
            if not direction or direction.get("state") != "active":
                raise ValidationError("Выберите активное направление или оставьте поле пустым.")
        links = data.get("links")
        if not isinstance(links, list) or len(links) > 20:
            raise ValidationError("Ссылки должны быть списком не более чем из 20 адресов.")
        normalized_links = []
        for link in links:
            if not isinstance(link, str) or len(link.strip()) > 2048:
                raise ValidationError("Некорректная ссылка на материал.")
            link = link.strip()
            parsed = urlparse(link)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValidationError("Ссылки должны начинаться с http:// или https://.")
            if link not in normalized_links:
                normalized_links.append(link)
        return {
            "category": _optional_text(data, "category", 120),
            "question": question,
            "content": content,
            "dept": dept,
            "source": _optional_text(data, "source", 2000),
            "links": normalized_links,
        }

    def create(self, data):
        if not isinstance(data, dict) or set(data) != self.editable_fields:
            raise ValidationError("Передайте все поля нового материала.")
        item = self.db.ops.create(
            "knowledge_item", {**self._values(data), "state": "active"},
            source="dashboard:knowledge",
        )
        return {"item": item}

    def update(self, item_id, data):
        if not isinstance(data, dict) or set(data) != self.editable_fields | {"version", "state"}:
            raise ValidationError("Передайте актуальную версию и все поля материала.")
        version = data.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValidationError("Укажите актуальную версию материала.")
        state = data.get("state")
        if state not in ("active", "archive"):
            raise ValidationError("Выберите состояние «Активен» или «Архив».")
        item = self.db.ops.update(
            "knowledge_item", item_id,
            {**self._values(data), "state": state},
            source="dashboard:knowledge", expected_version=version,
        )
        return {"item": item}


def _version(data):
    version = data.get("version") if isinstance(data, dict) else None
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValidationError("Укажите актуальную версию артефакта.")
    return version


def _attachment_values(filename, content):
    if not isinstance(filename, str) or not filename.strip():
        raise ValidationError("Укажите имя файла.")
    filename = filename.strip()
    if (
        len(filename) > 180 or filename in (".", "..")
        or "/" in filename or "\\" in filename
        or any(ord(char) < 32 for char in filename)
    ):
        raise ValidationError("Небезопасное имя файла.")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_ATTACHMENT_SUFFIXES:
        raise ValidationError("Поддерживаются документы, таблицы, презентации, PDF, текст и изображения.")
    if not isinstance(content, bytes) or not content:
        raise ValidationError("Выберите непустой файл.")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise UploadTooLargeError("Файл превышает ограничение 20 МБ.")
    return filename, suffix


def _write_attachment(attachment_root, filename, content):
    filename, suffix = _attachment_values(filename, content)
    attachment_root.mkdir(parents=True, exist_ok=True)
    stored_name = secrets.token_urlsafe(18) + suffix
    target = attachment_root / stored_name
    with target.open("xb") as output:
        output.write(content)
    return filename, target, "/api/attachments/" + stored_name


def _stored_attachment_name(url):
    prefix = "/api/attachments/"
    if not isinstance(url, str) or not url.startswith(prefix):
        return None
    stored_name = url[len(prefix):]
    return stored_name if ATTACHMENT_NAME_RE.fullmatch(stored_name) else None


def _remove_attachment(attachment_root, url):
    stored_name = _stored_attachment_name(url)
    if not stored_name:
        return
    target = (attachment_root / stored_name).resolve()
    if target.parent == attachment_root:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            # Запись уже сохранена: не сообщаем пользователю ложный откат операции.
            pass


def _external_url(value):
    if value is not None and not isinstance(value, str):
        raise ValidationError("Ссылка должна быть строкой.")
    url = value.strip() if isinstance(value, str) else ""
    if not url:
        return None
    if len(url) > 2048:
        raise ValidationError("Ссылка должна быть не длиннее 2048 символов.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValidationError("Ссылка должна начинаться с http:// или https://.")
    return url


class ArtifactBoard:
    """Ссылки и файлы направлений с версионным CRUD и безопасным хранением."""

    def __init__(self, db, attachment_root):
        self.db = db
        self.attachment_root = Path(attachment_root).resolve()

    def payload(self):
        items = self.db.q(
            """SELECT * FROM artifacts
               WHERE dept IS NOT NULL AND (object_type IS NULL OR object_type='department')
               ORDER BY added_at DESC,id DESC LIMIT 5000"""
        )
        return {"items": items, "max_file_bytes": MAX_ATTACHMENT_BYTES}

    def _item(self, artifact_id):
        item = self.db.ops.require("artifact", artifact_id)
        if item.get("object_type") not in (None, "department") or not item.get("dept"):
            raise NotFoundError("Артефакт направления не найден.")
        return item

    def _department(self, dept):
        if not isinstance(dept, str):
            raise ValidationError("Выберите направление.")
        direction = self.db.ops.get("direction", dept.strip())
        if not direction or direction.get("state") != "active":
            raise ValidationError("Выберите активное направление.")
        return dept.strip()

    @staticmethod
    def _title_description(title, description):
        title = _optional_text({"title": title}, "title", 200)
        if not title:
            raise ValidationError("Укажите название артефакта.")
        return title, _optional_text({"description": description}, "description", 5000)

    def create(self, data):
        if not isinstance(data, dict) or set(data) != {"dept", "title", "url", "description"}:
            raise ValidationError("Передайте направление, название, ссылку и описание.")
        dept = self._department(data.get("dept"))
        title, description = self._title_description(data.get("title"), data.get("description"))
        url = _external_url(data.get("url"))
        if not url:
            raise ValidationError("Добавьте ссылку или выберите файл.")
        item = self.db.ops.create("artifact", {
            "dept": dept, "title": title, "url": url, "description": description,
            "kind": "Материал", "auto": 0, "added_by": "Дашборд", "added_at": now_iso(),
            "object_type": "department", "object_id": dept, "source": "dashboard:artifacts",
        }, source="dashboard:artifacts")
        return {"item": item}

    def create_file(self, dept, title, description, filename, content):
        dept = self._department(dept)
        title, description = self._title_description(title, description)
        original_name, target, url = _write_attachment(self.attachment_root, filename, content)
        try:
            item = self.db.ops.create("artifact", {
                "dept": dept, "title": title, "url": url, "description": description,
                "file_name": original_name, "kind": "Файл", "auto": 0, "added_by": "Дашборд",
                "added_at": now_iso(), "object_type": "department", "object_id": dept,
                "source": "dashboard:artifacts",
            }, source="dashboard:artifacts")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return {"item": item}

    def update(self, artifact_id, data):
        current = self._item(artifact_id)
        version = _version(data)
        if set(data) == {"description", "version"}:
            values = {"description": _optional_text(data, "description", 5000)}
        elif set(data) == {"title", "url", "description", "version"}:
            title, description = self._title_description(data.get("title"), data.get("description"))
            url = _external_url(data.get("url"))
            old_file = _stored_attachment_name(current.get("url"))
            if not url and not old_file:
                raise ValidationError("Добавьте ссылку или выберите файл.")
            values = {
                "title": title, "description": description,
                "url": url or current["url"], "file_name": current.get("file_name") if not url else None,
                "kind": "Файл" if not url and old_file else "Материал",
                "object_type": "department", "object_id": current["dept"],
            }
        else:
            raise ValidationError("Передайте поля артефакта и актуальную версию.")
        item = self.db.ops.update(
            "artifact", artifact_id, values,
            source="dashboard:artifacts", expected_version=version,
        )
        if item["url"] != current.get("url"):
            _remove_attachment(self.attachment_root, current.get("url"))
        return {"item": item}

    def update_file(self, artifact_id, title, description, version, filename, content):
        current = self._item(artifact_id)
        version = _version({"version": version})
        title, description = self._title_description(title, description)
        original_name, target, url = _write_attachment(self.attachment_root, filename, content)
        try:
            item = self.db.ops.update("artifact", artifact_id, {
                "title": title, "description": description, "url": url, "file_name": original_name,
                "kind": "Файл", "object_type": "department", "object_id": current["dept"],
            }, source="dashboard:artifacts", expected_version=version)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        _remove_attachment(self.attachment_root, current.get("url"))
        return {"item": item}

    def delete(self, artifact_id, data):
        current = self._item(artifact_id)
        if not isinstance(data, dict) or set(data) != {"version"}:
            raise ValidationError("Передайте актуальную версию артефакта.")
        item = self.db.ops.delete(
            "artifact", artifact_id, source="dashboard:artifacts", expected_version=_version(data),
        )
        _remove_attachment(self.attachment_root, current.get("url"))
        return {"item": item}


class ActivityBoard:
    """Проекция четырёх типов календаря и файлы их рабочих записей."""

    def __init__(self, db, mini_meetings, attachment_root):
        self.db = db
        self.mini = mini_meetings
        self.attachment_root = Path(attachment_root).resolve()

    def _meeting(self, meeting_id):
        meeting = self.db.ops.require("meeting", meeting_id)
        if meeting.get("kind") not in ACTIVITY_KINDS or meeting.get("status") == "cancelled":
            raise NotFoundError("Мероприятие не найдено в этом разделе.")
        return meeting

    @staticmethod
    def _file_payload(row):
        return {
            "id": row["id"], "title": row.get("title") or "Файл записей",
            "url": row["url"], "kind": row.get("kind") or "Файл",
            "added_at": row.get("added_at"), "version": row.get("version") or 1,
        }

    def payload(self):
        files = self.db.q(
            "SELECT * FROM artifacts WHERE object_type='meeting' ORDER BY added_at DESC,id DESC"
        )
        by_meeting = {}
        for row in files:
            by_meeting.setdefault(row.get("object_id"), []).append(self._file_payload(row))
        meetings = []
        for meeting in self.db.ops.list("meeting", limit=1000):
            if meeting.get("kind") not in ACTIVITY_KINDS or meeting.get("status") == "cancelled":
                continue
            meetings.append({
                **self.mini._payload(meeting),
                "participant_count": len(meeting.get("participants") or []),
                "files": by_meeting.get(meeting["uid"], []),
            })
        return {
            "meetings": meetings,
            "kinds": [{"id": kind, "label": ACTIVITY_KIND_LABELS[kind]} for kind in ACTIVITY_KINDS],
            "max_file_bytes": MAX_ATTACHMENT_BYTES,
        }

    def upload(self, meeting_id, filename, content):
        meeting = self._meeting(meeting_id)
        original_name, target, url = _write_attachment(self.attachment_root, filename, content)
        try:
            artifact = self.db.ops.create("artifact", {
                "dept": meeting.get("dept"), "title": original_name, "url": url,
                "file_name": original_name, "kind": "Записи встречи", "auto": 0, "added_by": "Дашборд",
                "added_at": now_iso(), "object_type": "meeting", "object_id": meeting_id,
                "source": "dashboard:activities",
            }, source="dashboard:activities")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return {"file": self._file_payload(artifact)}

    def download(self, stored_name):
        if not ATTACHMENT_NAME_RE.fullmatch(stored_name):
            raise NotFoundError("Файл не найден.")
        row = self.db.one(
            "SELECT * FROM artifacts WHERE url=? AND object_type IN ('meeting','department')",
            "/api/attachments/" + stored_name,
        )
        if not row:
            raise NotFoundError("Файл не найден.")
        target = (self.attachment_root / stored_name).resolve()
        if target.parent != self.attachment_root or not target.is_file():
            raise NotFoundError("Файл не найден на сервере.")
        filename = row.get("file_name") or row.get("title") or stored_name
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return target, filename, content_type
