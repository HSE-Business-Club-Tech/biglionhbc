"""Разбор команд мотивации, санкций и метрик без обращения к LLM."""
from __future__ import annotations

import re


URL_RE = re.compile(r"https?://[^\s|,]+", re.IGNORECASE)
MOTIVATION_KINDS = {
    "quote": "quote", "цитата": "quote",
    "text": "text", "текст": "text",
    "image": "image", "photo": "image", "изображение": "image", "фото": "image",
    "video_note": "video_note", "video": "video_note", "кружок": "video_note", "видео": "video_note",
}
SANCTION_STATE_ALIASES = {
    "active": "active", "активна": "active", "активные": "active", "вернуть": "active",
    "closed": "closed", "закрыта": "closed", "закрытые": "closed", "закрыть": "closed",
    "cancelled": "cancelled", "отменена": "cancelled", "отменённые": "cancelled", "отменить": "cancelled",
}
METRIC_FIELD_ALIASES = {
    "name": "name", "название": "name",
    "value": "value", "значение": "value",
    "unit": "unit", "единица": "unit", "единицы": "unit",
    "period": "period", "период": "period",
    "source": "source", "источник": "source",
    "links": "links", "ссылки": "links", "ссылка": "links",
}


class EngagementParseError(ValueError):
    """Недостаточно данных для однозначного изменения."""


def _parts(text: str) -> list[str]:
    return [part.strip() for part in (text or "").split("|")]


def _required(value: str, label: str, limit: int) -> str:
    value = (value or "").strip()
    if not value:
        raise EngagementParseError(f"Заполните поле «{label}».")
    if len(value) > limit:
        raise EngagementParseError(f"Поле «{label}» слишком длинное: максимум {limit} символов.")
    return value


def _links(text: str) -> list[str]:
    result = []
    for match in URL_RE.findall(text or ""):
        url = match.rstrip(").,;>»")
        if url not in result:
            result.append(url)
    return result[:20]


def parse_motivation_add(text: str, *, media_file_id: str | None = None) -> dict:
    """Формат: тип | автор/спикер | текст или file_id | теги."""
    parts = _parts(text)
    if len(parts) < 2:
        raise EngagementParseError(
            "Формат: /motivation add quote | Автор | Текст | теги; для кружка можно ответить на готовое видео."
        )
    kind = MOTIVATION_KINDS.get(parts[0].casefold())
    if not kind:
        raise EngagementParseError("Тип мотивации: quote, text, image или video_note.")
    author = _required(parts[1], "автор/спикер", 200)
    content = parts[2] if len(parts) > 2 else ""
    tags = []
    if len(parts) > 3 and parts[3]:
        tags = [item.strip().lstrip("#") for item in parts[3].split(",") if item.strip()][:20]
    data = {"kind": kind, "author_name": author, "tags": tags, "active": 1}
    if kind in ("quote", "text"):
        data["text"] = _required(content, "текст", 4000)
    else:
        data["file_id"] = _required(media_file_id or content, "file_id или готовое медиа", 500)
    return data


def parse_sanction_add(text: str) -> dict:
    """Формат: @user Основание | мера | комментарий | доказательство/ссылка."""
    handle, separator, remainder = (text or "").strip().partition(" ")
    if not separator or not re.fullmatch(r"@[A-Za-z0-9_]{3,64}|\d+", handle):
        raise EngagementParseError("Формат: /sanction add @ivan Основание | Мера | Комментарий | Доказательство")
    parts = _parts(remainder)
    return {
        "handle": handle,
        "reason": _required(parts[0], "основание", 2000),
        "measure": (parts[1] if len(parts) > 1 else "")[:1000] or None,
        "comment": (parts[2] if len(parts) > 2 else "")[:4000] or None,
        "evidence": (parts[3] if len(parts) > 3 else "")[:4000] or None,
    }


def parse_sanction_change(text: str) -> dict:
    action, _, note = (text or "").strip().partition(" ")
    key = action.casefold().strip(",:;")
    note = note.strip().lstrip(",:; ")
    if key in ("закрыть", "закрыта", "close", "closed"):
        return {"state": "closed", "note": note}
    if key in ("отменить", "отменена", "cancel", "cancelled"):
        return {"state": "cancelled", "note": note}
    if key in ("вернуть", "активна", "active", "reopen"):
        return {"state": "active", "note": note}
    fields = {
        "основание": "reason", "reason": "reason",
        "мера": "measure", "measure": "measure",
        "комментарий": "comment", "comment": "comment",
        "доказательство": "evidence", "evidence": "evidence",
    }
    field = fields.get(key)
    if not field:
        raise EngagementParseError(
            "Изменение: /sanction SN… закрыть [комментарий], отменить [комментарий], "
            "основание …, мера …, комментарий … или доказательство …"
        )
    return {"field": field, "value": _required(note, action, 4000)}


def parse_metric_add(text: str) -> dict:
    """Формат: название | значение | единица | период | источник | ссылки."""
    parts = _parts(text)
    if len(parts) < 2:
        raise EngagementParseError(
            "Формат: /metric add Название | Значение | Единица | Период | Источник | https://…"
        )
    return {
        "name": _required(parts[0], "название", 300),
        "value": _required(parts[1], "значение", 200),
        "unit": (parts[2] if len(parts) > 2 else "")[:100] or None,
        "period": (parts[3] if len(parts) > 3 else "")[:100] or None,
        "source": (parts[4] if len(parts) > 4 and parts[4] else "Telegram /metric")[:500],
        "links": _links(text),
    }


def parse_metric_change(text: str) -> dict:
    field_name, _, value = (text or "").strip().partition(" ")
    field = METRIC_FIELD_ALIASES.get(field_name.casefold().strip(",:;"))
    if not field:
        raise EngagementParseError(
            "Изменение: /metric MT… значение …, название …, единица …, период …, источник … или ссылки https://…"
        )
    value = _required(value, field_name, 4000)
    return {field: _links(value) if field == "links" else value}
