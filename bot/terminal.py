"""Белый список операций /terminal и детерминированные маршруты чтения.

Модуль не выполняет произвольный текст: он только проверяет JSON-план от LLM.
Исполнение находится в bot.main и повторно использует штатные обработчики команд.
"""
from __future__ import annotations

import re


class TerminalError(ValueError):
    """Некорректный или небезопасный план операций."""


# command: (минимум аргументов, максимум аргументов)
COMMAND_LIMITS = {
    "help": (0, 0), "tasks": (0, 2), "newtask": (1, 200), "task": (2, 200),
    "done": (1, 1), "due": (2, 2), "owner": (2, 2), "status": (2, 2),
    "kind": (2, 2), "stream": (2, 2), "dept": (2, 2), "drop": (1, 1), "ok": (1, 1),
    "ideas": (0, 1), "idea": (1, 200), "projects": (0, 1), "project": (1, 200),
    "fields": (0, 0), "newfield": (1, 60),
    "meetings": (0, 1), "meeting": (1, 300), "followup": (2, 400), "voice": (0, 1),
    "events": (0, 0), "event": (1, 200), "artifacts": (0, 1), "artifact": (2, 100),
    "kb": (0, 100), "checkin": (2, 400),
    "motivation": (0, 400), "sanction": (1, 400), "sanctions": (0, 1),
    "metric": (1, 400), "metrics": (0, 0), "activity": (0, 2),
    "review": (0, 0), "coordinator": (0, 0), "dashboard": (0, 0), "history": (1, 2),
}
MAX_OPERATIONS = 5
MAX_PLAN_CHARS = 8000
FORBIDDEN_RE = re.compile(
    r"(?:\b(?:shell|bash|powershell|sudo|cmd\.exe|rm\s+-rf|api[_ -]?key|config\.yaml)\b|"
    r"секрет|токен|парол|файлов(?:ая|ой|ую)\s+систем|произвольн(?:ый|ого)\s+код|"
    r"выполни\s+(?:код|команду\s+системы)|прочитай\s+файл)",
    re.IGNORECASE,
)


def forbidden(text: str) -> bool:
    return bool(FORBIDDEN_RE.search(text or ""))


def operation_text(operation: dict) -> str:
    return "/" + " ".join([operation["command"], *operation.get("args", [])]).strip()


def validate_operation(operation) -> dict:
    if not isinstance(operation, dict) or set(operation) - {"command", "args"}:
        raise TerminalError("Каждая операция должна содержать только command и args.")
    command = operation.get("command")
    args = operation.get("args", [])
    if not isinstance(command, str) or command not in COMMAND_LIMITS:
        raise TerminalError(f"Операция /{command or '?'} не входит в разрешённый реестр.")
    if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
        raise TerminalError("Аргументы операции должны быть списком строк.")
    minimum, maximum = COMMAND_LIMITS[command]
    if not minimum <= len(args) <= maximum:
        raise TerminalError(f"Некорректное число аргументов для /{command}.")
    if any(len(arg) > 4000 or re.search(r"[\x00-\x1f\x7f]", arg) for arg in args):
        raise TerminalError("Аргументы содержат недопустимые символы или слишком длинные значения.")
    normalized = {"command": command, "args": [arg.strip() for arg in args]}
    if any(not arg for arg in normalized["args"]):
        raise TerminalError("Пустые аргументы не допускаются.")
    return normalized


def validate_plan(plan) -> list[dict]:
    if not isinstance(plan, dict) or set(plan) - {"operations", "clarification"} or not isinstance(plan.get("operations"), list):
        raise TerminalError("Маршрутизатор вернул некорректный план.")
    clarification = plan.get("clarification")
    if clarification is not None and (not isinstance(clarification, str) or len(clarification) > 1000):
        raise TerminalError("Некорректное уточнение маршрутизатора.")
    operations = plan["operations"]
    if len(operations) > MAX_OPERATIONS:
        raise TerminalError(f"За один запрос можно выполнить не более {MAX_OPERATIONS} операций.")
    normalized = [validate_operation(operation) for operation in operations]
    if sum(len(operation_text(operation)) for operation in normalized) > MAX_PLAN_CHARS:
        raise TerminalError("План слишком длинный.")
    return normalized


def _dept(text: str, directions: dict[str, str]) -> str | None:
    lowered = text.casefold()
    for code, name in directions.items():
        if re.search(rf"(?<!\w)#{re.escape(code)}(?!\w)", lowered):
            return code
        if name and name.casefold() in lowered:
            return code
    aliases = {"ивент": "event", "мероприят": "event", "маркетинг": "mkt", "зк": "zk"}
    for word, code in aliases.items():
        if word in lowered and code in directions:
            return code
    return None


def fallback_plan(text: str, directions: dict[str, str]) -> list[dict]:
    """Маршруты чтения, которые не требуют обращения к LLM."""
    lowered = (text or "").strip().casefold()
    if not lowered:
        return []
    dept = _dept(lowered, directions)
    if "актуальн" in lowered and "задач" in lowered or "пришли" in lowered and "задач" in lowered:
        args = ["my"] if "мои" in lowered or "мне" in lowered else (["dept", dept] if dept else [])
        return [{"command": "tasks", "args": args}]
    if "просроч" in lowered and "задач" in lowered:
        return [{"command": "tasks", "args": ["overdue"]}]
    if "проект" in lowered and any(word in lowered for word in ("активн", "покажи", "список")):
        return [{"command": "projects", "args": [dept] if dept else []}]
    if "иде" in lowered and any(word in lowered for word in ("покажи", "список", "доска")):
        return [{"command": "ideas", "args": [dept] if dept else []}]
    if "встреч" in lowered and any(word in lowered for word in (
        "покажи", "список", "ближайш", "актуальн", "какие", "когда", "без итог", "без фоллоу", "незакрыт", "просроч",
    )):
        args = ["open"] if any(word in lowered for word in ("без итог", "без фоллоу", "незакрыт")) else []
        return [{"command": "meetings", "args": args}]
    if "мероприят" in lowered and any(word in lowered for word in ("покажи", "список", "ближайш")):
        return [{"command": "events", "args": []}]
    if "сверить приборы" in lowered or "что горит" in lowered:
        return [{"command": "metrics", "args": []}]
    if "панель координатора" in lowered:
        return [{"command": "coordinator", "args": []}]
    if "активност" in lowered and "чат" in lowered or lowered.startswith("покажи активность"):
        period = "month" if "месяц" in lowered else ("day" if "сегодня" in lowered or "день" in lowered else "week")
        return [{"command": "activity", "args": [dept, period] if dept else [period]}]
    if "санкци" in lowered and any(word in lowered for word in ("покажи", "список", "реестр")):
        return [{"command": "sanctions", "args": ["all"] if "все" in lowered else ["active"]}]
    if lowered in ("мотивация", "пришли мотивацию", "случайная цитата", "мотивирующая цитата", "случайный кружок"):
        return [{"command": "motivation", "args": []}]
    if "проверк" in lowered or "разбор" in lowered:
        return [{"command": "review", "args": []}]
    if "направлен" in lowered and "список" in lowered:
        return [{"command": "fields", "args": []}]
    if lowered in ("база знаний", "покажи базу знаний", "список знаний", "спикеры", "покажи спикеров"):
        return [{"command": "kb", "args": ["speaker"] if "спикер" in lowered else []}]
    if ("артефакт" in lowered or "материал" in lowered) and any(word in lowered for word in ("покажи", "список", "найди", "какие")):
        return [{"command": "artifacts", "args": [dept] if dept else []}]
    if "дашборд" in lowered:
        return [{"command": "dashboard", "args": []}]
    if lowered in ("помощь", "справка", "что ты умеешь"):
        return [{"command": "help", "args": []}]
    return []
