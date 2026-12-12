"""Разбор /checkin и поиск по базе знаний без обращения к LLM."""
from __future__ import annotations

import re


URL_RE = re.compile(r"https?://[^\s|]+", re.IGNORECASE)
SECTION_ALIASES = {
    "kb": "kb", "knowledge": "kb", "знание": "kb", "знания": "kb", "база": "kb",
    "speaker": "speaker", "speakers": "speaker", "спикер": "speaker", "спикеры": "speaker",
    "event": "event", "мероприятие": "event", "событие": "event",
    "artifact": "artifact", "artefact": "artifact", "артефакт": "artifact", "материал": "artifact",
    "person": "person", "user": "person", "человек": "person", "участник": "person",
}


class CheckinParseError(ValueError):
    """Недостаточно данных для однозначного размещения записи."""


def canonical_section(value: str) -> str | None:
    return SECTION_ALIASES.get((value or "").strip().casefold())


def _clean_dept(text: str, directions: dict[str, str]) -> tuple[str, str | None]:
    dept = None

    def replace(match):
        nonlocal dept
        code = match.group(1)
        if code in directions and dept is None:
            dept = code
            return " "
        return match.group(0)

    cleaned = re.sub(r"#([A-Za-z0-9_-]+)", replace, text)
    return cleaned, dept


def _links(text: str) -> list[str]:
    result = []
    for match in URL_RE.findall(text):
        url = match.rstrip(").,;>»")
        if url not in result:
            result.append(url)
    return result[:20]


def _required(value: str, label: str, limit: int) -> str:
    result = value.strip()
    if not result:
        raise CheckinParseError(f"Заполните поле «{label}».")
    if len(result) > limit:
        raise CheckinParseError(f"Поле «{label}» слишком длинное: максимум {limit} символов.")
    return result


def parse_kb_checkin(text: str, directions: dict[str, str]) -> dict:
    cleaned, dept = _clean_dept(text, directions)
    parts = [part.strip() for part in cleaned.split("|")]
    if len(parts) < 3:
        raise CheckinParseError(
            "Формат: /checkin kb Категория | Вопрос | Ответ | Источник (необязательно) | #event"
        )
    source = parts[3] if len(parts) > 3 and parts[3] else "Telegram /checkin kb"
    return {
        "category": _required(parts[0], "категория", 100),
        "question": _required(parts[1], "вопрос", 300),
        "content": _required(parts[2], "ответ", 12000),
        "source": _required(source, "источник", 500),
        "links": _links(text),
        "dept": dept,
    }


def parse_speaker_checkin(text: str, directions: dict[str, str]) -> dict:
    cleaned, dept = _clean_dept(text, directions)
    if "|" in cleaned:
        parts = [part.strip() for part in cleaned.split("|")]
        if len(parts) < 2:
            raise CheckinParseError("Укажите имя спикера и информацию о нём.")
        name, details = parts[0], parts[1]
        source = parts[2] if len(parts) > 2 and parts[2] else "Telegram /checkin speaker"
    else:
        parts = cleaned.split(",", 1)
        if len(parts) < 2:
            raise CheckinParseError(
                "Формат: /checkin speaker Имя | Тема и полезная информация | Источник (необязательно) | #event"
            )
        name, details = parts
        source = "Telegram /checkin speaker"
    return {
        "category": "Спикеры",
        "question": _required(name, "имя спикера", 200),
        "content": _required(details, "информация о спикере", 12000),
        "source": _required(source, "источник", 500),
        "links": _links(text),
        "dept": dept,
    }


def knowledge_matches(item: dict, terms: list[str]) -> bool:
    haystack = " ".join(str(item.get(key) or "") for key in (
        "category", "question", "content", "dept", "source",
    )) + " " + " ".join(item.get("links") or [])
    haystack = haystack.casefold()
    return all(term.casefold() in haystack for term in terms if term)
