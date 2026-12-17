"""SQLite-хранилище и идемпотентные миграции предметной модели."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .operations import ENTITIES, Operations

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
  chat_id INTEGER PRIMARY KEY,
  title TEXT,
  kind TEXT,            -- heads | leads | dept_team | dept_heads | focus
  dept TEXT             -- id департамента (для dept_team / dept_heads / focus)
);
CREATE TABLE IF NOT EXISTS people (
  user_id INTEGER PRIMARY KEY,
  username TEXT,
  name TEXT,
  dept TEXT,
  role TEXT             -- информационная роль, не уровень доступа
);
CREATE TABLE IF NOT EXISTS messages (
  chat_id INTEGER, message_id INTEGER, user_id INTEGER, ts TEXT, text TEXT,
  reply_to INTEGER, processed INTEGER DEFAULT 0,
  PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  title TEXT, dept TEXT, owner TEXT, owner_user_id INTEGER,
  status TEXT DEFAULT 'todo',      -- backlog | todo | doing | review | done
  confirmed INTEGER DEFAULT 0,
  due TEXT, kr TEXT,
  source TEXT,                     -- strategy | chat | planerka
  chat_id INTEGER, message_id INTEGER,
  recurring TEXT,                  -- weekly | weekly:MON | monthly:1 | NULL
  kind TEXT DEFAULT 'ops',         -- project | ops | recurring
  board TEXT DEFAULT 'dept',       -- dept | heads (доска главных руководителей)
  stream TEXT,                     -- для board=heads: leads | heads | council | univ
  event_id TEXT, project_id TEXT,
  confidence REAL, needs_review INTEGER DEFAULT 0, note TEXT,
  created_at TEXT, done_at TEXT,
  due_history TEXT DEFAULT '[]'    -- переносы срока (для оценки)
);
CREATE TABLE IF NOT EXISTS meetings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT, start TEXT, end TEXT, chat_id INTEGER, participants TEXT,
  calendar_event_id TEXT, calendar_url TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT, chat_id INTEGER, text TEXT, owner TEXT, due TEXT, task_id TEXT
);
CREATE TABLE IF NOT EXISTS suggestions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER, payload TEXT, created_at TEXT, state TEXT DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, title TEXT, date TEXT, month TEXT, kind TEXT, dept TEXT,
  status TEXT,                     -- idea | planned | confirmed | held | cancelled
  place TEXT, note TEXT, src INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dept TEXT, title TEXT, url TEXT UNIQUE, kind TEXT, auto INTEGER DEFAULT 0,
  added_by TEXT, chat_id INTEGER, added_at TEXT
);
CREATE TABLE IF NOT EXISTS reminders_sent (
  task_id TEXT, kind TEXT, day TEXT, PRIMARY KEY (task_id, kind, day)
);
CREATE TABLE IF NOT EXISTS lead_reports (
  month TEXT, dept TEXT, payload TEXT, PRIMARY KEY (month, dept)
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""

MODEL_SCHEMA = """
CREATE TABLE IF NOT EXISTS directions (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  state TEXT NOT NULL DEFAULT 'active',
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ideas (
  id TEXT PRIMARY KEY,
  text TEXT NOT NULL,
  dept TEXT,
  author_user_id INTEGER,
  status TEXT NOT NULL DEFAULT 'new',
  comments TEXT NOT NULL DEFAULT '[]',
  project_id TEXT,
  task_id TEXT,
  event_id TEXT,
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  dept TEXT,
  description TEXT,
  owner TEXT,
  owner_user_id INTEGER,
  due TEXT,
  status TEXT NOT NULL DEFAULT 'planned',
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS recurring_processes (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  dept TEXT,
  owner TEXT,
  owner_user_id INTEGER,
  schedule TEXT NOT NULL,
  checklist TEXT NOT NULL DEFAULT '[]',
  relative_due TEXT,
  state TEXT NOT NULL DEFAULT 'active',
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS followups (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL,
  summary TEXT NOT NULL,
  decisions TEXT NOT NULL DEFAULT '[]',
  tasks TEXT NOT NULL DEFAULT '[]',
  links TEXT NOT NULL DEFAULT '[]',
  recipients TEXT NOT NULL DEFAULT '[]',
  deliveries TEXT NOT NULL DEFAULT '[]',
  state TEXT NOT NULL DEFAULT 'draft',
  pending_review INTEGER NOT NULL DEFAULT 0,
  author_user_id INTEGER,
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS knowledge_items (
  id TEXT PRIMARY KEY,
  category TEXT,
  question TEXT NOT NULL,
  content TEXT NOT NULL,
  dept TEXT,
  source TEXT,
  links TEXT NOT NULL DEFAULT '[]',
  author_user_id INTEGER,
  state TEXT NOT NULL DEFAULT 'active',
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS room_bookings (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  venue TEXT NOT NULL,
  room TEXT NOT NULL,
  start TEXT NOT NULL,
  end TEXT NOT NULL,
  meeting_id TEXT,
  comments TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  created_by INTEGER,
  updated_by INTEGER,
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_room_bookings_schedule ON room_bookings(status, start);
CREATE INDEX IF NOT EXISTS idx_room_bookings_meeting ON room_bookings(meeting_id);
CREATE TABLE IF NOT EXISTS motivations (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  author_name TEXT,
  text TEXT,
  file_id TEXT,
  tags TEXT NOT NULL DEFAULT '[]',
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sanctions (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  date TEXT,
  reason TEXT NOT NULL,
  measure TEXT,
  comment TEXT,
  evidence TEXT,
  state TEXT NOT NULL DEFAULT 'active',
  author_user_id INTEGER,
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS metrics (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  value TEXT NOT NULL,
  unit TEXT,
  period TEXT,
  source TEXT,
  links TEXT NOT NULL DEFAULT '[]',
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS activity_stats (
  id TEXT PRIMARY KEY,
  chat_id INTEGER NOT NULL,
  period_start TEXT NOT NULL,
  period_end TEXT,
  messages INTEGER,
  active_users INTEGER,
  voices INTEGER,
  replies INTEGER,
  payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT,
  updated_at TEXT,
  version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS activity_events (
  chat_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'text',
  reply_to INTEGER,
  PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_activity_events_period ON activity_events(chat_id, ts);
CREATE INDEX IF NOT EXISTS idx_activity_daily ON activity_stats(chat_id, period_start);
CREATE TABLE IF NOT EXISTS confirmations (
  token TEXT PRIMARY KEY,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  expected_version INTEGER NOT NULL,
  initiator_id INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS terminal_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  actor_id INTEGER NOT NULL,
  original_text TEXT NOT NULL,
  route TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_terminal_runs_actor ON terminal_runs(actor_id, id);
CREATE TABLE IF NOT EXISTS voice_transcriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  user_id INTEGER,
  file_unique_id TEXT,
  duration REAL,
  text TEXT NOT NULL,
  analysis_json TEXT,
  followup_id TEXT,
  analyzed_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_voice_transcriptions_created ON voice_transcriptions(chat_id, id);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  action TEXT NOT NULL,
  actor_id INTEGER,
  source TEXT NOT NULL,
  changes TEXT,
  before TEXT,
  after TEXT,
  version INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_object ON audit_log(entity_type, entity_id, id);
CREATE INDEX IF NOT EXISTS idx_ideas_dept ON ideas(dept, status);
CREATE INDEX IF NOT EXISTS idx_projects_dept ON projects(dept, status);
CREATE INDEX IF NOT EXISTS idx_followups_meeting ON followups(meeting_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_meetings_uid ON meetings(uid);
"""

# Добавление колонки через ALTER TABLE не затрагивает существующие записи.
COLUMN_MIGRATIONS = {
    "chats": {
        "mode": "TEXT DEFAULT 'commands'", "created_at": "TEXT", "updated_at": "TEXT",
        "version": "INTEGER NOT NULL DEFAULT 1",
    },
    "people": {
        "email": "TEXT", "roles": "TEXT DEFAULT '[]'", "departments": "TEXT DEFAULT '[]'",
        "contacts": "TEXT", "notes": "TEXT", "created_at": "TEXT", "updated_at": "TEXT",
        "position": "TEXT", "phone": "TEXT", "education_program": "TEXT", "birth_date": "TEXT",
        "status": "TEXT NOT NULL DEFAULT 'tasks'", "archived_at": "TEXT",
        "version": "INTEGER NOT NULL DEFAULT 1",
    },
    "tasks": {
        "created_by": "INTEGER", "updated_by": "INTEGER", "updated_at": "TEXT",
        "version": "INTEGER NOT NULL DEFAULT 1",
    },
    "meetings": {
        "uid": "TEXT", "dept": "TEXT", "project_id": "TEXT", "status": "TEXT DEFAULT 'planned'",
        "kind": "TEXT NOT NULL DEFAULT 'team'", "comments": "TEXT",
        "closure_state": "TEXT DEFAULT 'neutral'", "invitations": "TEXT DEFAULT '[]'",
        "delivery_chat_ids": "TEXT DEFAULT '[]'", "followup_reminded_at": "TEXT", "calendar_error": "TEXT",
        "created_by": "INTEGER", "updated_by": "INTEGER",
        "created_at": "TEXT", "updated_at": "TEXT", "version": "INTEGER NOT NULL DEFAULT 1",
    },
    "suggestions": {
        "followup_id": "TEXT",
    },
    "events": {
        "created_by": "INTEGER", "updated_by": "INTEGER", "updated_at": "TEXT",
        "version": "INTEGER NOT NULL DEFAULT 1",
    },
    "artifacts": {
        "description": "TEXT", "file_name": "TEXT", "object_type": "TEXT", "object_id": "TEXT", "source": "TEXT",
        "created_at": "TEXT", "updated_at": "TEXT", "version": "INTEGER NOT NULL DEFAULT 1",
    },
}

# Эти таблицы создаются в MODEL_SCHEMA, поэтому расширяем их после основного скрипта.
MODEL_COLUMN_MIGRATIONS = {
    "followups": {"pending_review": "INTEGER NOT NULL DEFAULT 0"},
}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        self._migrate()
        self.ops = Operations(self)

    def _migrate(self):
        previous_version = self.c.execute("PRAGMA user_version").fetchone()[0]
        for table, columns in COLUMN_MIGRATIONS.items():
            existing = {r["name"] for r in self.c.execute(f"PRAGMA table_info({table})")}
            for name, declaration in columns.items():
                if name not in existing:
                    self.c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        self.c.executescript(MODEL_SCHEMA)
        for table, columns in MODEL_COLUMN_MIGRATIONS.items():
            existing = {r["name"] for r in self.c.execute(f"PRAGMA table_info({table})")}
            for name, declaration in columns.items():
                if name not in existing:
                    self.c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        self.c.execute("UPDATE meetings SET uid='M'||id WHERE uid IS NULL")
        self.c.execute("UPDATE artifacts SET created_at=added_at WHERE created_at IS NULL")
        self.c.execute("UPDATE tasks SET updated_at=created_at WHERE updated_at IS NULL")
        self.c.execute("UPDATE events SET updated_at=created_at WHERE updated_at IS NULL")
        if previous_version < 9:
            # SQLite lower() не обрабатывает кириллицу, поэтому нормализуем названия в Python.
            # Тип существующей записи определяем только один раз, не перезаписывая ручные правки.
            for row in self.c.execute("SELECT uid,title FROM meetings").fetchall():
                title = (row["title"] or "").casefold().replace("ё", "е")
                kind = "admin" if "администрац" in title else (
                    "leads" if "планерк" in title and "лид" in title else "team"
                )
                self.c.execute("UPDATE meetings SET kind=? WHERE uid=?", (kind, row["uid"]))
        self.c.execute("PRAGMA user_version=12")
        self.c.commit()

    @contextmanager
    def transaction(self):
        """Единая транзакция для изменения объекта и записи аудита."""
        with self.lock:
            self.c.execute("BEGIN IMMEDIATE")
            try:
                yield self.c
            except Exception:
                self.c.rollback()
                raise
            else:
                self.c.commit()

    # --- общие ---
    def q(self, sql, *a):
        with self.lock:
            return [dict(r) for r in self.c.execute(sql, a).fetchall()]

    def one(self, sql, *a):
        with self.lock:
            r = self.c.execute(sql, a).fetchone()
            return dict(r) if r else None

    def x(self, sql, *a):
        with self.lock:
            cur = self.c.execute(sql, a)
            self.c.commit()
            return cur

    def kv_get(self, k, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r["v"]) if r else default

    def kv_set(self, k, v):
        self.x("INSERT OR REPLACE INTO kv VALUES (?,?)", k, json.dumps(v, ensure_ascii=False))

    # --- seed из стратегии ---
    def seed(self, seed: dict):
        # Направления синхронизируются и для баз, которые были заполнены раньше.
        for d in seed.get("departments", []):
            self.x(
                "INSERT OR IGNORE INTO directions (code,name,description,state,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                d["id"], d["name"], d.get("description"), "active", now_iso(), now_iso(),
            )
        if self.kv_get("seeded"):
            return
        for t in seed["tasks"]:
            self.x(
                """INSERT OR IGNORE INTO tasks (id,title,dept,owner,status,confirmed,due,kr,source,recurring,kind,board,stream,event_id,note,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                t["id"], t["title"], t["dept"], t.get("owner"), t["status"], int(bool(t.get("confirmed"))), t.get("due"), t.get("kr"),
                t.get("source", "strategy"), t.get("recurring"), t.get("kind", "project"), t.get("board", "dept"), t.get("stream"),
                t.get("event_id"), t.get("note"), now_iso(),
            )
        for e in seed.get("events", []):
            self.x("INSERT OR IGNORE INTO events (id,title,date,month,kind,dept,status,place,note,src,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   e["id"], e["title"], e.get("date"), e.get("month"), e.get("kind"), e.get("dept"), e.get("status"),
                   e.get("place"), e.get("note"), e.get("src"), now_iso())
        self.kv_set("seeded", True)

    # --- задачи: совместимые методы делегируют единому слою ---
    def next_task_id(self) -> str:
        n = self.kv_get("task_seq", 100) + 1
        self.kv_set("task_seq", n)
        return f"T{n}"

    def add_task(self, actor_id=None, **f) -> str:
        data = {key: value for key, value in f.items() if key in ENTITIES["task"].fields or key == "id"}
        data["kind"] = f.get("kind") or ("recurring" if f.get("recurring") else "ops")
        source = f.get("source", "chat")
        obj = self.ops.create("task", data, actor_id=actor_id, source=source)
        return obj["id"]

    def next_event_id(self) -> str:
        n = self.kv_get("event_seq", 100) + 1
        self.kv_set("event_seq", n)
        return f"E{n}"

    def update_task(self, tid: str, actor_id=None, source="manual", expected_version=None, **f):
        if not self.ops.get("task", tid):
            return False
        f["confirmed"] = 1
        f.setdefault("needs_review", 0)
        self.ops.update(
            "task", tid, f, actor_id=actor_id, source=source, expected_version=expected_version,
        )
        return True

    def open_tasks(self, dept=None, board=None):
        if board:
            return self.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND board=? ORDER BY due", board)
        if dept:
            return self.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND dept=? ORDER BY due", dept)
        return self.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') ORDER BY due")
