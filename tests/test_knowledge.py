"""Изолированные проверки разбора /checkin и поиска по базе знаний."""
import unittest

from bot.knowledge import (
    CheckinParseError,
    canonical_section,
    knowledge_matches,
    parse_kb_checkin,
    parse_speaker_checkin,
)


class KnowledgeParsingTest(unittest.TestCase):
    def setUp(self):
        self.directions = {"event": "Мероприятия", "mkt": "Маркетинг"}

    def test_section_aliases(self):
        self.assertEqual(canonical_section(" База "), "kb")
        self.assertEqual(canonical_section("спикеры"), "speaker")
        self.assertEqual(canonical_section("участник"), "person")
        self.assertIsNone(canonical_section("неизвестно"))

    def test_kb_pipe_format_extracts_source_links_and_direction(self):
        result = parse_kb_checkin(
            "Партнёры | Как пригласить спикера? | Заполнить форму https://example.com/form. "
            "и согласовать с куратором | Регламент v2 | #event",
            self.directions,
        )
        self.assertEqual(result["category"], "Партнёры")
        self.assertEqual(result["question"], "Как пригласить спикера?")
        self.assertIn("Заполнить форму", result["content"])
        self.assertEqual(result["source"], "Регламент v2")
        self.assertEqual(result["links"], ["https://example.com/form"])
        self.assertEqual(result["dept"], "event")

    def test_kb_uses_default_source_and_rejects_incomplete_input(self):
        result = parse_kb_checkin("Общее | Где шаблон? | В документах", self.directions)
        self.assertEqual(result["source"], "Telegram /checkin kb")
        self.assertIsNone(result["dept"])
        with self.assertRaises(CheckinParseError):
            parse_kb_checkin("Общее | Где шаблон?", self.directions)
        with self.assertRaises(CheckinParseError):
            parse_kb_checkin("Общее |  | Ответ", self.directions)

    def test_speaker_formats_and_category(self):
        full = parse_speaker_checkin(
            "Иван Иванов | Искусственный интеллект в образовании | https://example.com/profile #mkt",
            self.directions,
        )
        self.assertEqual(full["category"], "Спикеры")
        self.assertEqual(full["question"], "Иван Иванов")
        self.assertEqual(full["dept"], "mkt")
        self.assertEqual(full["links"], ["https://example.com/profile"])
        short = parse_speaker_checkin("Анна Петрова, стратегические партнёрства", self.directions)
        self.assertEqual(short["question"], "Анна Петрова")
        self.assertEqual(short["content"], "стратегические партнёрства")
        with self.assertRaises(CheckinParseError):
            parse_speaker_checkin("Иван Иванов", self.directions)

    def test_search_requires_every_term_and_ignores_case(self):
        item = {
            "category": "Спикеры",
            "question": "Иван Иванов",
            "content": "Искусственный интеллект в образовании",
            "source": "Рекомендация партнёра",
            "dept": "event",
            "links": ["https://example.com/profile"],
        }
        self.assertTrue(knowledge_matches(item, ["ИВАН", "образовании"]))
        self.assertTrue(knowledge_matches(item, ["example.com", "event"]))
        self.assertFalse(knowledge_matches(item, ["Иван", "маркетинг"]))


if __name__ == "__main__":
    unittest.main()
