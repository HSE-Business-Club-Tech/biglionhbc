"""Проверки безопасного белого списка и детерминированных маршрутов /terminal."""
import unittest

from bot.terminal import (
    MAX_OPERATIONS,
    TerminalError,
    fallback_plan,
    forbidden,
    validate_operation,
    validate_plan,
)


class TerminalValidationTest(unittest.TestCase):
    def test_only_registered_product_commands_are_accepted(self):
        operation = validate_operation({"command": "tasks", "args": ["dept", "event"]})
        self.assertEqual(operation, {"command": "tasks", "args": ["dept", "event"]})
        with self.assertRaises(TerminalError):
            validate_operation({"command": "shell", "args": ["whoami"]})
        with self.assertRaises(TerminalError):
            validate_operation({"command": "tasks", "args": [], "code": "print(1)"})

    def test_operation_limits_and_control_characters(self):
        with self.assertRaises(TerminalError):
            validate_operation({"command": "done", "args": []})
        with self.assertRaises(TerminalError):
            validate_operation({"command": "newtask", "args": ["строка 1\nстрока 2"]})
        operations = [{"command": "help", "args": []} for _ in range(MAX_OPERATIONS + 1)]
        with self.assertRaises(TerminalError):
            validate_plan({"operations": operations, "clarification": None})

    def test_plan_rejects_extra_keys_and_invalid_clarification(self):
        with self.assertRaises(TerminalError):
            validate_plan({"operations": [], "clarification": None, "code": "print(1)"})
        with self.assertRaises(TerminalError):
            validate_plan({"operations": [], "clarification": {"question": "что?"}})

    def test_shell_files_and_secrets_are_forbidden(self):
        for text in (
            "выполни команду системы dir",
            "прочитай файл config.yaml",
            "покажи токен бота",
            "запусти произвольный код",
            "sudo rm -rf /",
        ):
            with self.subTest(text=text):
                self.assertTrue(forbidden(text))
        self.assertFalse(forbidden("пришли актуальные задачи по ивенту"))

    def test_deterministic_read_routes(self):
        directions = {"event": "Мероприятия", "mkt": "Маркетинг"}
        self.assertEqual(
            fallback_plan("пришли актуальные задачи по ивенту", directions),
            [{"command": "tasks", "args": ["dept", "event"]}],
        )
        self.assertEqual(
            fallback_plan("покажи просроченные задачи", directions),
            [{"command": "tasks", "args": ["overdue"]}],
        )
        self.assertEqual(fallback_plan("покажи список направлений", directions), [{"command": "fields", "args": []}])
        self.assertEqual(fallback_plan("покажи базу знаний", directions), [{"command": "kb", "args": []}])
        self.assertEqual(fallback_plan("покажи спикеров", directions), [{"command": "kb", "args": ["speaker"]}])

    def test_knowledge_commands_are_allowed_by_terminal_whitelist(self):
        self.assertEqual(
            validate_operation({"command": "kb", "args": ["спикеры", "иван"]}),
            {"command": "kb", "args": ["спикеры", "иван"]},
        )
        self.assertEqual(
            validate_operation({"command": "checkin", "args": ["kb", "Категория | Вопрос | Ответ"]}),
            {"command": "checkin", "args": ["kb", "Категория | Вопрос | Ответ"]},
        )

    def test_engagement_commands_and_routes(self):
        self.assertEqual(validate_operation({"command": "motivation", "args": []}), {"command": "motivation", "args": []})
        self.assertEqual(
            validate_operation({"command": "sanction", "args": ["add", "@ivan", "Основание"]})["command"],
            "sanction",
        )
        self.assertEqual(
            validate_operation({"command": "metric", "args": ["add", "Название | 42"]})["command"],
            "metric",
        )
        self.assertEqual(validate_operation({"command": "activity", "args": ["zk", "week"]})["command"], "activity")
        directions = {"zk": "ЗК"}
        self.assertEqual(fallback_plan("сверить приборы", directions), [{"command": "metrics", "args": []}])
        self.assertEqual(
            fallback_plan("покажи активность ЗК за неделю", directions),
            [{"command": "activity", "args": ["zk", "week"]}],
        )
        self.assertEqual(fallback_plan("мотивирующая цитата", directions), [{"command": "motivation", "args": []}])
        self.assertEqual(validate_operation({"command": "voice", "args": []}), {"command": "voice", "args": []})
        self.assertEqual(validate_operation({"command": "voice", "args": ["M101"]})["args"], ["M101"])

    def test_creation_is_not_misread_as_a_list_request(self):
        directions = {"event": "Мероприятия"}
        self.assertEqual(fallback_plan("создай встречу завтра в 18:00", directions), [])
        self.assertEqual(fallback_plan("добавь артефакт https://example.com Документ", directions), [])
        self.assertEqual(fallback_plan("придумай мотивирующую цитату", directions), [])


if __name__ == "__main__":
    unittest.main()
