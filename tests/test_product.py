"""Проверки текстового разбора продуктовых команд."""
import unittest
from datetime import date

from bot.product import parse_idea_change, parse_new_text, parse_project_change, parse_task_change, project_health, slugify


def parse_date(value):
    if value.startswith("20") and "-" in value:
        return value
    day, month = value.split(".")[:2]
    return f"2026-{int(month):02d}-{int(day):02d}"


class ProductParsingTest(unittest.TestCase):
    def test_slug_and_new_project_fields(self):
        self.assertEqual(slugify("Стратегические партнёрства"), "strategicheskie-partnerstva")
        parsed = parse_new_text("Форум 2027 #event до 01.04 @ivan", {"event": "Мероприятия"}, parse_date)
        self.assertEqual(parsed, {"title": "Форум 2027", "dept": "event", "owner": "@ivan", "due": "2026-04-01"})

    def test_task_multiple_changes(self):
        parsed = parse_task_change("перенеси на 21.12 и назначь @anna", {}, parse_date)
        self.assertEqual(parsed["due"], "2026-12-21")
        self.assertEqual(parsed["owner"], "@anna")
        parsed = parse_task_change("в работе, тип проект, направление event, проект P12", {"event": "Мероприятия"}, parse_date)
        self.assertEqual(parsed["status"], "doing")
        self.assertEqual(parsed["kind"], "project")
        self.assertEqual(parsed["dept"], "event")
        self.assertEqual(parsed["project_id"], "P12")

    def test_idea_and_project_changes(self):
        idea = parse_idea_change("в реализацию проект P7 #event", {"event": "Мероприятия"})
        self.assertEqual(idea, {"status": "implementing", "project_id": "P7", "dept": "event"})
        project = parse_project_change("на паузе до 20.12 @ivan", {}, parse_date)
        self.assertEqual(project, {"status": "paused", "due": "2026-12-20", "owner": "@ivan"})

    def test_project_health(self):
        today = date(2026, 12, 12)
        self.assertEqual(project_health({"status": "active", "due": "2026-12-11"}, today), "red")
        self.assertEqual(project_health({"status": "active", "due": "2026-12-15"}, today), "yellow")
        self.assertEqual(project_health({"status": "active", "due": "2026-12-30"}, today), "green")
        self.assertEqual(project_health({"status": "done", "due": "2026-12-01"}, today), "green")


if __name__ == "__main__":
    unittest.main()
