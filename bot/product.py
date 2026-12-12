"""Текстовые правила команд направлений, идей, проектов и задач."""
from __future__ import annotations

import re
from datetime import date, timedelta


DATE_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}(?:\.\d{2,4})?)\b")
OWNER_RE = re.compile(r"(?<!\w)@[A-Za-z0-9_]+")

TASK_STATUS = {
    "backlog": "backlog", "бэклог": "backlog",
    "todo": "todo", "к работе": "todo",
    "doing": "doing", "в работе": "doing",
    "review": "review", "на проверке": "review",
    "done": "done", "готово": "done", "завершена": "done", "завершить": "done", "выполнена": "done",
    "cancelled": "cancelled", "отменена": "cancelled", "отменить": "cancelled",
}
IDEA_STATUS = {
    "новая": "new", "new": "new",
    "обсуждается": "discussing", "обсудить": "discussing", "discussing": "discussing",
    "в реализации": "implementing", "в реализацию": "implementing", "реализуется": "implementing",
    "implementing": "implementing",
    "реализована": "implemented", "реализовано": "implemented", "implemented": "implemented",
    "отложена": "paused", "отложить": "paused", "paused": "paused",
    "отклонена": "rejected", "отклонить": "rejected", "rejected": "rejected",
}
PROJECT_STATUS = {
    "запланирован": "planned", "planned": "planned",
    "активен": "active", "активный": "active", "запустить": "active", "active": "active",
    "на паузе": "paused", "приостановить": "paused", "paused": "paused",
    "завершён": "done", "завершен": "done", "завершить": "done", "done": "done",
    "отменён": "cancelled", "отменен": "cancelled", "отменить": "cancelled", "cancelled": "cancelled",
}
KIND_ALIASES = {
    "project": "project", "проект": "project", "ops": "ops", "опер": "ops", "операционная": "ops",
    "recurring": "recurring", "регуляр": "recurring", "регулярная": "recurring",
}
STREAM_ALIASES = {
    "лиды": "leads", "leads": "leads", "рук": "heads", "heads": "heads",
    "совет": "council", "council": "council", "вуз": "univ", "univ": "univ", "администрация": "univ",
}

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify(text: str) -> str:
    value = "".join(TRANSLIT.get(ch, ch) for ch in text.lower())
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value[:40].strip("-")


def status_from_text(text: str, aliases: dict[str, str]) -> str | None:
    lowered = text.lower()
    for label in sorted(aliases, key=len, reverse=True):
        if re.search(r"(?<![\w-])" + re.escape(label) + r"(?![\w-])", lowered):
            return aliases[label]
    if "отмен" in lowered and "cancelled" in aliases.values():
        return "cancelled"
    if "реализац" in lowered and "implementing" in aliases.values():
        return "implementing"
    return None


def dept_from_text(text: str, depts: dict[str, str]) -> str | None:
    match = re.search(r"#([A-Za-z0-9_-]+)", text)
    if match and match.group(1) in depts:
        return match.group(1)
    match = re.search(r"(?:направление|департамент)\s+([A-Za-z0-9_-]+)", text, re.I)
    return match.group(1) if match and match.group(1) in depts else None


def linked_id(text: str, kind: str, prefix: str) -> str | None:
    match = re.search(rf"\b{kind}\s+({prefix}\d+)\b", text, re.I)
    return match.group(1).upper() if match else None


def parse_new_text(text: str, depts: dict[str, str], parse_date) -> dict:
    """Общие поля для новой идеи/проекта; оставшийся текст становится названием."""
    dept = dept_from_text(text, depts)
    owner_match = OWNER_RE.search(text)
    owner = owner_match.group(0) if owner_match else None
    date_match = DATE_RE.search(text)
    due = parse_date(date_match.group(0)) if date_match else None
    title = re.sub(r"#[A-Za-z0-9_-]+", "", text)
    title = OWNER_RE.sub("", title)
    if date_match:
        title = re.sub(r"\b(?:до|срок)\s+" + re.escape(date_match.group(0)), "", title, flags=re.I)
        title = title.replace(date_match.group(0), "")
    title = re.sub(r"\s+", " ", title).strip(" ,;—-")
    return {"title": title, "dept": dept, "owner": owner, "due": due}


def parse_task_change(text: str, depts: dict[str, str], parse_date) -> dict:
    changes = {}
    status = status_from_text(text, TASK_STATUS)
    if status:
        changes["status"] = status
    date_match = DATE_RE.search(text)
    if date_match:
        due = parse_date(date_match.group(0))
        if due:
            changes["due"] = due
    owner_match = OWNER_RE.search(text)
    if owner_match:
        changes["owner"] = owner_match.group(0)
    dept = dept_from_text(text, depts)
    if dept:
        changes["dept"] = dept
    lowered = text.lower()
    for label, kind in KIND_ALIASES.items():
        if re.search(rf"\bтип\s+{re.escape(label)}\b", lowered):
            changes["kind"] = kind
            break
    for label, stream in STREAM_ALIASES.items():
        if re.search(rf"\bпоток\s+{re.escape(label)}\b", lowered):
            changes["board"], changes["stream"] = "heads", stream
            break
    project_id = linked_id(text, "проект", "P")
    if project_id:
        changes["project_id"] = project_id
    title = re.search(r"\bназвание\s+[«\"]?([^»\"]+)", text, re.I)
    if title:
        changes["title"] = title.group(1).strip()
    return changes


def parse_idea_change(text: str, depts: dict[str, str]) -> dict:
    changes = {}
    status = status_from_text(text, IDEA_STATUS)
    if status:
        changes["status"] = status
    for field, kind, prefix in (("project_id", "проект", "P"), ("task_id", "задача", "T"), ("event_id", "мероприятие", "E")):
        value = linked_id(text, kind, prefix)
        if value:
            changes[field] = value
    dept = dept_from_text(text, depts)
    if dept:
        changes["dept"] = dept
    new_text = re.search(r"\bтекст\s+[«\"]?([^»\"]+)", text, re.I)
    if new_text:
        changes["text"] = new_text.group(1).strip()
    return changes


def parse_project_change(text: str, depts: dict[str, str], parse_date) -> dict:
    changes = {}
    status = status_from_text(text, PROJECT_STATUS)
    if status:
        changes["status"] = status
    date_match = DATE_RE.search(text)
    if date_match:
        due = parse_date(date_match.group(0))
        if due:
            changes["due"] = due
    owner_match = OWNER_RE.search(text)
    if owner_match:
        changes["owner"] = owner_match.group(0)
    dept = dept_from_text(text, depts)
    if dept:
        changes["dept"] = dept
    for field, label in (("title", "название"), ("description", "описание")):
        match = re.search(rf"\b{label}\s+[«\"]?([^»\"]+)", text, re.I)
        if match:
            changes[field] = match.group(1).strip()
    return changes


def project_health(project: dict, today: date) -> str:
    if project.get("status") in ("done", "cancelled"):
        return "green"
    due = date.fromisoformat(project["due"]) if project.get("due") else None
    if due and due < today:
        return "red"
    if due and due <= today + timedelta(days=7):
        return "yellow"
    return "green"
