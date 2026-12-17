"""База знаний, календарная проекция мероприятий и безопасные вложения."""
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from bot.dashboard_api import DashboardAPIServer
from bot.dashboard_content import MAX_ATTACHMENT_BYTES, ActivityBoard, KnowledgeBase
from bot.db import DB
from bot.meetings import MeetingService
from bot.operations import ConflictError, NotFoundError, ValidationError


class KnowledgeBaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(str(Path(self.tmp.name) / "knowledge.db"))
        self.db.ops.create("direction", {"code": "event", "name": "Event"})
        self.knowledge = KnowledgeBase(self.db)

    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()

    def data(self, **changes):
        value = {
            "category": "Организация", "question": "Как оформить ивент?",
            "content": "Использовать актуальный шаблон Клуба.", "dept": "event",
            "source": "Регламент Event", "links": ["https://example.com/guide"],
        }
        value.update(changes)
        return value

    def test_create_edit_archive_and_audit(self):
        created = self.knowledge.create(self.data())["item"]
        self.assertEqual(created["state"], "active")
        updated = self.knowledge.update(created["id"], self.data(
            version=1, state="archive", question="Архивный регламент", links=[],
        ))["item"]
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["state"], "archive")
        self.assertEqual(self.db.ops.history("knowledge_item", created["id"])[0]["source"], "dashboard:knowledge")
        with self.assertRaises(ConflictError):
            self.knowledge.update(created["id"], self.data(version=1, state="active"))

    def test_validation(self):
        invalid = [
            self.data(question=""), self.data(content=None), self.data(dept="missing"),
            self.data(links=["javascript:alert(1)"]), self.data(links="https://example.com"),
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                self.knowledge.create(data)
        self.assertEqual(self.knowledge.payload()["items"], [])


class ContentHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(str(Path(self.tmp.name) / "content.db"))
        self.db.ops.create("direction", {"code": "event", "name": "Event"})
        self.meetings = {}
        for index, kind in enumerate(("open", "closed", "trip", "masterclass", "team"), start=1):
            self.meetings[kind] = self.db.ops.create("meeting", {
                "title": f"Встреча {kind}", "kind": kind, "start": f"2026-12-{index:02d}T18:00",
                "end": f"2026-12-{index:02d}T19:00", "participants": ["@ivan"] if kind == "open" else [],
                "comments": "Организационный комментарий", "status": "planned",
            })
        self.meetings["cancelled"] = self.db.ops.create("meeting", {
            "title": "Отменённый ивент", "kind": "open", "status": "cancelled",
        })
        service = MeetingService(
            self.db, SimpleNamespace(enabled=False, default_minutes=60), SimpleNamespace(),
        )
        self.server = DashboardAPIServer(
            self.db, service, host="127.0.0.1", port=0,
            attachment_root=Path(self.tmp.name) / "attachments",
        ).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.db.c.close()
        self.tmp.cleanup()

    def request(self, path, method="GET", data=None, origin=None, raw=False):
        headers = {"Content-Type": "application/octet-stream" if raw else "application/json"}
        if origin:
            headers["Origin"] = origin
        body = data if raw else (json.dumps(data).encode() if data is not None else None)
        request = urllib.request.Request(self.base + path, method=method, headers=headers, data=body)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                content = response.read()
                return response.status, json.loads(content) if not raw or method != "GET" else content
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def knowledge_data(self, **changes):
        value = {
            "category": "Документы", "question": "Шаблон договора",
            "content": "Актуальная версия и порядок согласования.", "dept": "event",
            "source": "Administration", "links": ["https://example.com/contract"],
        }
        value.update(changes)
        return value

    def test_activities_only_include_four_active_calendar_kinds(self):
        status, payload = self.request("/api/activities")
        self.assertEqual(status, 200)
        self.assertEqual({item["kind"] for item in payload["meetings"]}, {"open", "closed", "trip", "masterclass"})
        opened = next(item for item in payload["meetings"] if item["kind"] == "open")
        self.assertEqual(opened["participant_count"], 1)
        self.assertEqual(opened["comments"], "Организационный комментарий")
        self.assertEqual(opened["files"], [])

    def test_upload_download_and_meeting_binding(self):
        meeting_id = self.meetings["open"]["uid"]
        status, uploaded = self.request(
            f"/api/activities/{meeting_id}/files?filename=" + quote("Записи встречи.txt"),
            "POST", "Содержимое записей".encode(), raw=True,
        )
        self.assertEqual(status, 201)
        self.assertEqual(uploaded["file"]["title"], "Записи встречи.txt")
        status, content = self.request(uploaded["file"]["url"], raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(content.decode(), "Содержимое записей")
        status, payload = self.request("/api/activities")
        opened = next(item for item in payload["meetings"] if item["uid"] == meeting_id)
        self.assertEqual([item["title"] for item in opened["files"]], ["Записи встречи.txt"])
        artifact = self.db.ops.get("artifact", uploaded["file"]["id"])
        self.assertEqual((artifact["object_type"], artifact["object_id"]), ("meeting", meeting_id))

    def test_upload_rejects_cross_origin_unsafe_names_and_irrelevant_meeting(self):
        meeting_id = self.meetings["open"]["uid"]
        path = f"/api/activities/{meeting_id}/files?filename=notes.txt"
        status, _ = self.request(path, "POST", b"text", origin="https://attacker.example", raw=True)
        self.assertEqual(status, 403)
        status, _ = self.request(
            f"/api/activities/{meeting_id}/files?filename=" + quote("../secret.txt"),
            "POST", b"text", raw=True,
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            f"/api/activities/{self.meetings['team']['uid']}/files?filename=notes.txt",
            "POST", b"text", raw=True,
        )
        self.assertEqual(status, 404)
        status, _ = self.request("/api/attachments/..%2Fsecret.txt", raw=True)
        self.assertEqual(status, 404)
        self.assertEqual(self.db.q("SELECT * FROM artifacts"), [])

    def test_oversized_upload_is_rejected_before_writing(self):
        board = ActivityBoard(
            self.db, self.server.meetings, Path(self.tmp.name) / "attachments",
        )
        with self.assertRaises(ValidationError):
            board.upload(self.meetings["open"]["uid"], "large.pdf", b"x" * (MAX_ATTACHMENT_BYTES + 1))
        self.assertEqual(self.db.q("SELECT * FROM artifacts"), [])

    def test_artifact_description_edit_conflict_and_validation(self):
        artifact = self.db.ops.create("artifact", {
            "dept": "event", "title": "Регламент", "url": "https://example.com/guide",
        })
        path = f"/api/artifacts/{artifact['id']}"
        status, _ = self.request(
            path, "PUT", {"description": "Черновик", "version": 1}, origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        status, updated = self.request(path, "PUT", {"description": "  Актуальный регламент Клуба.  ", "version": 1})
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["description"], "Актуальный регламент Клуба.")
        self.assertEqual(updated["item"]["version"], 2)
        self.assertEqual(updated["item"]["title"], "Регламент")
        self.assertEqual(updated["item"]["url"], "https://example.com/guide")
        status, payload = self.request("/api/artifacts")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["description"], "Актуальный регламент Клуба.")
        status, conflict = self.request(path, "PUT", {"description": "Устаревшая правка", "version": 1})
        self.assertEqual(status, 409)
        self.assertEqual(conflict["current"]["version"], 2)
        status, _ = self.request(path, "PUT", {"description": "x" * 5001, "version": 2})
        self.assertEqual(status, 400)
        self.assertEqual(self.db.ops.get("artifact", artifact["id"])["description"], "Актуальный регламент Клуба.")

    def test_artifact_link_create_full_edit_delete_and_conflicts(self):
        data = {
            "dept": "event", "title": "  Регламент Event  ",
            "url": "https://example.com/guide", "description": "Первая версия",
        }
        status, _ = self.request("/api/artifacts", "POST", data, origin="https://attacker.example")
        self.assertEqual(status, 403)
        status, _ = self.request("/api/artifacts", "POST", {**data, "url": "javascript:alert(1)"})
        self.assertEqual(status, 400)
        status, created = self.request("/api/artifacts", "POST", data)
        self.assertEqual(status, 201)
        item = created["item"]
        self.assertEqual(item["title"], "Регламент Event")
        self.assertEqual(item["object_type"], "department")
        self.assertEqual(item["object_id"], "event")
        self.assertIsNone(item["file_name"])

        path = f"/api/artifacts/{item['id']}"
        status, updated = self.request(path, "PUT", {
            "title": "Новый регламент", "url": "https://example.com/new-guide",
            "description": "Актуальная редакция", "version": 1,
        })
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["version"], 2)
        self.assertEqual(updated["item"]["url"], "https://example.com/new-guide")
        status, conflict = self.request(path, "DELETE", {"version": 1})
        self.assertEqual(status, 409)
        self.assertEqual(conflict["current"]["version"], 2)
        status, deleted = self.request(path, "DELETE", {"version": 2})
        self.assertEqual(status, 200)
        self.assertEqual(deleted["item"]["title"], "Новый регламент")
        self.assertIsNone(self.db.ops.get("artifact", item["id"]))
        self.assertEqual(self.db.ops.history("artifact", item["id"])[0]["action"], "delete")

    def test_artifact_file_upload_download_replace_and_cleanup(self):
        query = "dept=event&title=" + quote("Презентация Клуба") + "&description=" + quote("Для партнёров") + "&filename=" + quote("Презентация.txt")
        status, created = self.request("/api/artifacts/files?" + query, "POST", "Первая редакция".encode(), raw=True)
        self.assertEqual(status, 201)
        item = created["item"]
        self.assertEqual(item["file_name"], "Презентация.txt")
        root = Path(self.tmp.name) / "attachments"
        first_path = root / item["url"].rsplit("/", 1)[1]
        self.assertEqual(first_path.read_text(encoding="utf-8"), "Первая редакция")
        status, content = self.request(item["url"], raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(content.decode(), "Первая редакция")

        path = f"/api/artifacts/{item['id']}"
        status, updated = self.request(path, "PUT", {
            "title": "Презентация для партнёров", "url": "",
            "description": "Файл сохраняется", "version": 1,
        })
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["url"], item["url"])
        self.assertEqual(updated["item"]["file_name"], "Презентация.txt")

        replace_query = "title=" + quote("Презентация для партнёров") + "&description=" + quote("Вторая редакция") + "&version=1&filename=notes.txt"
        status, conflict = self.request(path + "/files?" + replace_query, "PUT", b"conflict", raw=True)
        self.assertEqual(status, 409)
        self.assertTrue(first_path.exists())
        self.assertEqual(len(list(root.iterdir())), 1)

        replace_query = replace_query.replace("version=1", "version=2")
        status, replaced = self.request(path + "/files?" + replace_query, "PUT", "Вторая редакция".encode(), raw=True)
        self.assertEqual(status, 200)
        second = replaced["item"]
        second_path = root / second["url"].rsplit("/", 1)[1]
        self.assertFalse(first_path.exists())
        self.assertEqual(second_path.read_text(encoding="utf-8"), "Вторая редакция")
        self.assertEqual(second["version"], 3)

        status, linked = self.request(path, "PUT", {
            "title": "Внешняя презентация", "url": "https://example.com/deck",
            "description": "Теперь ссылка", "version": 3,
        })
        self.assertEqual(status, 200)
        self.assertFalse(second_path.exists())
        self.assertIsNone(linked["item"]["file_name"])
        status, _ = self.request(path, "DELETE", {"version": 4})
        self.assertEqual(status, 200)
        self.assertEqual(list(root.iterdir()), [])

    def test_artifact_file_validation_and_meeting_artifacts_are_separate(self):
        base = "/api/artifacts/files?dept=event&title=Document&description=&filename="
        status, _ = self.request(base + quote("../secret.txt"), "POST", b"text", raw=True)
        self.assertEqual(status, 400)
        status, _ = self.request(base + "malware.exe", "POST", b"text", raw=True)
        self.assertEqual(status, 400)
        status, _ = self.request(base + "notes.txt", "POST", b"text", origin="https://attacker.example", raw=True)
        self.assertEqual(status, 403)
        status, _ = self.request("/api/artifacts", "POST", {
            "dept": "missing", "title": "Документ", "url": "https://example.com", "description": "",
        })
        self.assertEqual(status, 400)

        meeting = self.db.ops.create("artifact", {
            "dept": "event", "title": "Записи", "url": "https://example.com/meeting-notes",
            "object_type": "meeting", "object_id": self.meetings["open"]["uid"],
        })
        status, payload = self.request("/api/artifacts")
        self.assertEqual(status, 200)
        self.assertNotIn(meeting["id"], [item["id"] for item in payload["items"]])
        path = f"/api/artifacts/{meeting['id']}"
        status, _ = self.request(path, "PUT", {"description": "Нельзя", "version": 1})
        self.assertEqual(status, 404)
        status, _ = self.request(path, "DELETE", {"version": 1})
        self.assertEqual(status, 404)

    def test_knowledge_http_crud_conflict_and_same_origin(self):
        status, _ = self.request("/api/knowledge", "POST", self.knowledge_data(), origin="https://attacker.example")
        self.assertEqual(status, 403)
        status, created = self.request("/api/knowledge", "POST", self.knowledge_data())
        self.assertEqual(status, 201)
        item = created["item"]
        self.db.ops.update("knowledge_item", item["id"], {"category": "Изменено из бота"}, expected_version=1)
        status, conflict = self.request(
            f"/api/knowledge/{item['id']}", "PUT", self.knowledge_data(version=1, state="archive"),
        )
        self.assertEqual(status, 409)
        self.assertEqual(conflict["current"]["version"], 2)
        status, updated = self.request(
            f"/api/knowledge/{item['id']}", "PUT", self.knowledge_data(version=2, state="archive"),
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["item"]["state"], "archive")
        status, payload = self.request("/api/knowledge")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["id"], item["id"])
        self.assertEqual(payload["items"][0]["state"], "archive")


if __name__ == "__main__":
    unittest.main()
