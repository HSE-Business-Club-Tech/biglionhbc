"""SQLite-хранилище: сообщения, задачи, встречи, решения, люди, чаты."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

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
  role TEXT             -- head | lead | member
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
CREATE TABLE IF NOT EXISTS suggestions (      -- то, что бот не применил сам: разбирается в чате руководителей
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


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        self.c.commit()

    # --- общие ---
    def q(self, sql, *a):
        return [dict(r) for r in self.c.execute(sql, a).fetchall()]

    def one(self, sql, *a):
        r = self.c.execute(sql, a).fetchone()
        return dict(r) if r else None

    def x(self, sql, *a):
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

    # --- задачи ---
    def next_task_id(self) -> str:
        n = self.kv_get("task_seq", 100) + 1
        self.kv_set("task_seq", n)
        return f"T{n}"

    def add_task(self, **f) -> str:
        tid = f.get("id") or self.next_task_id()
        kind = f.get("kind") or ("recurring" if f.get("recurring") else "ops")
        self.x(
            """INSERT INTO tasks (id,title,dept,owner,owner_user_id,status,confirmed,due,kr,source,chat_id,message_id,recurring,
                                kind,board,stream,event_id,project_id,confidence,needs_review,note,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            tid, f["title"], f.get("dept"), f.get("owner"), f.get("owner_user_id"), f.get("status", "todo"), 1,
            f.get("due"), f.get("kr"), f.get("source", "chat"), f.get("chat_id"), f.get("message_id"), f.get("recurring"),
            kind, f.get("board") or "dept", f.get("stream"), f.get("event_id"), f.get("project_id"),
            f.get("confidence"), int(bool(f.get("needs_review"))), f.get("note"), now_iso(),
        )
        return tid

    def next_event_id(self) -> str:
        n = self.kv_get("event_seq", 100) + 1
        self.kv_set("event_seq", n)
        return f"E{n}"

    def update_task(self, tid: str, **f):
        t = self.one("SELECT * FROM tasks WHERE id=?", tid)
        if not t:
            return False
        if "due" in f and f["due"] and t["due"] and f["due"] != t["due"]:
            hist = json.loads(t["due_history"] or "[]")
            hist.append({"from": t["due"], "to": f["due"], "at": now_iso()})
            f["due_history"] = json.dumps(hist)
        if f.get("status") == "done" and t["status"] != "done":
            f["done_at"] = now_iso()
        f["confirmed"] = 1
        f.setdefault("needs_review", 0)
        sets = ",".join(f"{k}=?" for k in f)
        self.x(f"UPDATE tasks SET {sets} WHERE id=?", *f.values(), tid)
        return True

    def open_tasks(self, dept=None, board=None):
        if board:
            return self.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND board=? ORDER BY due", board)
        if dept:
            return self.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND dept=? ORDER BY due", dept)
        return self.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') ORDER BY due")
