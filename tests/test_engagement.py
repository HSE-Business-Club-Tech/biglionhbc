"""Изолированные проверки форматов мотивации, санкций и метрик."""
import unittest

from bot.engagement import (
    EngagementParseError,
    parse_metric_add,
    parse_metric_change,
    parse_motivation_add,
    parse_sanction_add,
    parse_sanction_change,
)


class EngagementParsingTest(unittest.TestCase):
    def test_motivation_quote_tags_and_existing_media(self):
        quote = parse_motivation_add("цитата | Иван Петров | Делайте важное видимым | команда, #фокус")
        self.assertEqual(quote["kind"], "quote")
        self.assertEqual(quote["author_name"], "Иван Петров")
        self.assertEqual(quote["text"], "Делайте важное видимым")
        self.assertEqual(quote["tags"], ["команда", "фокус"])
        self.assertEqual(quote["active"], 1)
        video = parse_motivation_add("кружок | Лид команды", media_file_id="telegram-file-id")
        self.assertEqual(video["kind"], "video_note")
        self.assertEqual(video["file_id"], "telegram-file-id")
        with self.assertRaises(EngagementParseError):
            parse_motivation_add("quote | Автор")
        with self.assertRaises(EngagementParseError):
            parse_motivation_add("video_note | Автор")

    def test_sanction_add_and_changes(self):
        created = parse_sanction_add(
            "@ivan Пропуск планёрки | Предупреждение | Первый случай | https://example.com/evidence"
        )
        self.assertEqual(created["handle"], "@ivan")
        self.assertEqual(created["reason"], "Пропуск планёрки")
        self.assertEqual(created["measure"], "Предупреждение")
        self.assertEqual(created["comment"], "Первый случай")
        self.assertEqual(created["evidence"], "https://example.com/evidence")
        self.assertEqual(
            parse_sanction_change("закрыть, замечание устранено"),
            {"state": "closed", "note": "замечание устранено"},
        )
        self.assertEqual(parse_sanction_change("мера Новая мера"), {"field": "measure", "value": "Новая мера"})
        self.assertEqual(parse_sanction_change("отменить внесено ошибочно")["state"], "cancelled")
        with self.assertRaises(EngagementParseError):
            parse_sanction_add("@unknown")
        with self.assertRaises(EngagementParseError):
            parse_sanction_change("непонятное действие")

    def test_metric_add_update_and_links(self):
        metric = parse_metric_add(
            "Активные участники | 42 | человек | 2026-12 | Отчёт | https://example.com/report"
        )
        self.assertEqual(metric["name"], "Активные участники")
        self.assertEqual(metric["value"], "42")
        self.assertEqual(metric["unit"], "человек")
        self.assertEqual(metric["period"], "2026-12")
        self.assertEqual(metric["source"], "Отчёт")
        self.assertEqual(metric["links"], ["https://example.com/report"])
        self.assertEqual(parse_metric_change("значение 45"), {"value": "45"})
        self.assertEqual(
            parse_metric_change("ссылки https://example.com/new"),
            {"links": ["https://example.com/new"]},
        )
        with self.assertRaises(EngagementParseError):
            parse_metric_add("Только название")
        with self.assertRaises(EngagementParseError):
            parse_metric_change("неизвестное поле 1")


if __name__ == "__main__":
    unittest.main()
