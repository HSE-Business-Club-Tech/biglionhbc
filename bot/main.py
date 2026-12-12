"""Бот Бизнес-Клуба ВШЭ: один бот во всех рабочих чатах.

Что делает:
  * молча читает рабочие чаты и раз в N минут сам записывает поручения, встречи, мероприятия, решения и смену статусов;
    неуверенные записи помечает «проверить», спорные изменения откладывает на разбор руководству;
  * /newtask — ручная постановка задачи свободным текстом;
  * ведёт три типа задач (стратегические проекты, операционные, регулярные циклы), отдельную доску главных
    руководителей с потоками (тим-лиды, руководители, Совет президентов, администрация университета);
  * ведёт календарь мероприятий и создаёт по шаблону задачи подготовки, напоминает о них;
  * собирает артефакты направлений (ссылки на Google-таблицы, документы, папки и т. п.);
  * разбирает итоги планёрки (/planerka);
  * напоминания, сводки и отчёты по лидам на текущем этапе отправляет только в чат главных руководителей;
  * встречи пишет в Google Календарь, данные выгружает в дашборд.
"""
import json
import logging
import os
import re
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from telegram import Update
from telegram.constants import ChatType
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from . import export as exporter
from .db import DB, now_iso
from .gcal import Calendar
from .llm import LLM
from .metrics import dept_facts

log = logging.getLogger("clubbot")
ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)  # относительные пути в config.yaml — от корня проекта
CFG = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
TZ = ZoneInfo(CFG.get("timezone", "Europe/Moscow"))
SEED = json.loads((ROOT / "bot" / "seed.json").read_text(encoding="utf-8"))
DEPTS = {d["id"]: d["name"] for d in SEED["departments"]}
STREAMS = {s["id"]: s["name"] for s in SEED["streams"]}
KINDS = {"project": "проект", "ops": "операционная", "recurring": "регулярная"}
KIND_ALIASES = {"project": "project", "проект": "project", "ops": "ops", "опер": "ops", "операционная": "ops",
                "recurring": "recurring", "регуляр": "recurring", "регулярная": "recurring", "цикл": "recurring"}
STATUS_RU = {"backlog": "бэклог", "todo": "к работе", "doing": "в работе", "review": "на проверке", "done": "готово",
             "cancelled": "отменена"}
EVENT_STATUS = {"idea": "идея", "planned": "в плане", "confirmed": "подтверждено", "held": "прошло", "cancelled": "отменено"}

db = DB(CFG.get("db_path", str(ROOT / "data" / "club.db")))
db.seed(SEED)
llm = LLM(CFG["llm"])
cal = Calendar(CFG.get("google_calendar", {}), CFG.get("timezone", "Europe/Moscow"))
ADMINS = set(CFG.get("admins", []))
MIN_CONF = CFG.get("min_confidence", 0.6)          # ниже — бот игнорирует
REVIEW_CONF = CFG.get("review_confidence", 0.8)    # ниже — запись с пометкой «проверить»
AUTO_CONF = CFG.get("auto_status_confidence", 0.85)
HEADS_ONLY = CFG.get("notify", {}).get("heads_only", True)
LINK_RE = re.compile(r"https?://\S+")
ART_DOMAINS = CFG.get("artifacts", {}).get("domains", [
    "docs.google.com", "drive.google.com", "notion.so", "notion.site", "figma.com", "miro.com", "weeek.net", "disk.yandex.ru"])


# ---------- утилиты ----------
def today() -> date:
    return datetime.now(TZ).date()


def fmt_date(iso):
    if not iso:
        return "без срока"
    d = date.fromisoformat(iso[:10])
    months = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
    return f"{d.day} {months[d.month - 1]}"


def parse_date(s):
    """2026-12-20 | 20.12 | 20.12.2026"""
    s = (s or "").strip()
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?", s)
    if not m:
        return None
    y = int(m[3]) if m[3] else today().year
    y = y + 2000 if y < 100 else y
    d = date(y, int(m[2]), int(m[1]))
    if not m[3] and d < today() - timedelta(days=60):
        d = d.replace(year=d.year + 1)
    return d.isoformat()


def chat_info(chat_id):
    return db.one("SELECT * FROM chats WHERE chat_id=?", chat_id) or {"kind": "unknown", "dept": None, "title": ""}


def chat_of_kind(kind, dept=None):
    r = db.one("SELECT chat_id FROM chats WHERE kind=? AND (dept=? OR ? IS NULL)", kind, dept, dept)
    return r["chat_id"] if r else None


def person_by_handle(handle):
    if not handle:
        return None
    h = handle.lstrip("@").lower()
    return db.one("SELECT * FROM people WHERE lower(username)=? OR lower(name)=?", h, h)


def people_str():
    return "; ".join(f'@{p["username"] or "-"} → {p["name"]}, {DEPTS.get(p["dept"], "—")}, {p["role"] or "member"}'
                     for p in db.q("SELECT * FROM people")) or "—"


def depts_str():
    return ", ".join(f"{k} = {v}" for k, v in DEPTS.items())


def projects_str():
    return "; ".join(f'{t["id"]} | {t["title"]}' for t in db.q("SELECT id,title FROM tasks WHERE kind='project' AND status NOT IN ('done','cancelled')")) or "—"


def events_str():
    return "; ".join(f'{e["id"]} | {e["title"]} | {e["date"] or e["month"] or "дата не задана"}'
                     for e in db.q("SELECT * FROM events WHERE status!='cancelled'")) or "—"


def tasks_str(tasks):
    return "\n".join(f'{t["id"]} | {t["title"]} | {t["owner"] or "—"} | {t["due"] or "—"} | {t["status"]}' for t in tasks)


def is_manager(user_id):
    p = db.one("SELECT role FROM people WHERE user_id=?", user_id)
    return user_id in ADMINS or (p and p["role"] in ("head", "lead"))


def is_head(user_id):
    p = db.one("SELECT role FROM people WHERE user_id=?", user_id)
    return user_id in ADMINS or (p and p["role"] == "head")


def task_line(t):
    return f'{t["id"]} {t["title"]} — {t["owner"] or "без ответственного"}, {fmt_date(t["due"])}'


async def refresh_dashboard(ctx=None):
    try:
        await exporter.export(db, SEED, CFG, cal)
    except Exception as e:  # дашборд не должен ронять бота
        log.exception("export failed: %s", e)


async def notify_heads(bot, text):
    cid = chat_of_kind("heads")
    if cid:
        for i in range(0, len(text), 4000):
            await bot.send_message(cid, text[i:i + 4000], disable_web_page_preview=True)
    else:
        log.warning("чат руководителей не привязан (/bind heads), сообщение не отправлено")


# ---------- сбор сообщений и артефактов ----------
async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.effective_message
    if not m or m.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    u = m.from_user
    if u and not u.is_bot:
        old = db.ops.get("person", u.id)
        if not old:
            db.ops.create("person", {
                "user_id": u.id, "username": u.username, "name": u.full_name,
                "dept": chat_info(m.chat_id).get("dept"), "role": "member",
            }, actor_id=u.id, source="telegram")
        elif old["username"] != u.username or old["name"] != u.full_name:
            db.ops.update("person", u.id, {"username": u.username, "name": u.full_name}, actor_id=u.id, source="telegram")
    if not db.ops.get("chat", m.chat_id):
        db.ops.create("chat", {
            "chat_id": m.chat_id, "title": m.chat.title, "kind": "unknown",
        }, actor_id=u.id if u else None, source="telegram")

    text = m.text or m.caption
    if not text:
        return
    db.x("INSERT OR IGNORE INTO messages (chat_id,message_id,user_id,ts,text,reply_to) VALUES (?,?,?,?,?,?)",
         m.chat_id, m.message_id, u.id if u else None, m.date.astimezone(TZ).isoformat(), text,
         m.reply_to_message.message_id if m.reply_to_message else None)
    collect_artifacts(m.chat_id, text, author(u.id) if u else "?", actor_id=u.id if u else None)


def artifact_kind(url):
    if "spreadsheets" in url:
        return "Таблица"
    if "/document/" in url:
        return "Документ"
    if "/presentation/" in url:
        return "Презентация"
    if "/forms/" in url:
        return "Форма"
    if "drive.google.com" in url or "disk.yandex" in url:
        return "Папка/файл"
    for k, v in (("notion", "Notion"), ("figma", "Figma"), ("miro", "Miro"), ("weeek", "Weeek")):
        if k in url:
            return v
    return "Ссылка"


def collect_artifacts(chat_id, text, who, dept=None, title=None, auto=True, actor_id=None):
    """Ссылки на рабочие файлы из чатов департамента → список артефактов направления."""
    info = chat_info(chat_id)
    dept = dept or info.get("dept") or ("lead" if info["kind"] == "heads" else None)
    added = []
    for url in LINK_RE.findall(text):
        url = url.rstrip(").,>»")
        if auto and not any(d in url for d in ART_DOMAINS):
            continue
        if db.one("SELECT 1 FROM artifacts WHERE url=?", url):
            continue
        before = text.split(url)[0]
        before = LINK_RE.sub("", before.splitlines()[-1] if before.strip() else "").strip(" :-—–\t")
        t = title or before[:90] or artifact_kind(url)
        db.ops.create("artifact", {
            "dept": dept, "title": t, "url": url, "kind": artifact_kind(url), "auto": int(auto),
            "added_by": who, "chat_id": chat_id, "added_at": now_iso(), "source": "auto" if auto else "manual",
        }, actor_id=actor_id, source="auto" if auto else "manual")
        added.append(url)
    return added


def author(uid):
    p = db.one("SELECT username,name FROM people WHERE user_id=?", uid)
    return ("@" + p["username"]) if p and p["username"] else (p["name"] if p else "?")


async def process_batches(ctx: ContextTypes.DEFAULT_TYPE):
    """Раз в N минут: новые сообщения каждого чата → LLM → запись в трекер без сообщений в чат."""
    changed = False
    for ch in db.q("SELECT DISTINCT chat_id FROM messages WHERE processed=0"):
        cid = ch["chat_id"]
        info = chat_info(cid)
        if info["kind"] == "unknown" and not CFG.get("process_unbound_chats", False):
            continue
        new = db.q("SELECT * FROM messages WHERE chat_id=? AND processed=0 ORDER BY message_id LIMIT 80", cid)
        ctx_msgs = db.q("SELECT * FROM (SELECT * FROM messages WHERE chat_id=? AND processed=1 ORDER BY message_id DESC LIMIT 20) ORDER BY message_id", cid)
        lines = [f'{r["message_id"]} | {author(r["user_id"])} | {r["text"]}' for r in ctx_msgs]
        lines.append("--- НОВЫЕ ---")
        lines += [f'{r["message_id"]} | {author(r["user_id"])} | {r["text"]}' for r in new]
        if info["kind"] == "heads":
            open_t = db.open_tasks(board="heads") + db.open_tasks()[:30]
        else:
            open_t = db.open_tasks(info.get("dept")) if info.get("dept") else db.open_tasks()
        try:
            items = await llm.extract(chat_title=info.get("title"), chat_kind=info["kind"], dept=DEPTS.get(info.get("dept")),
                                      depts=depts_str(), people=people_str(), projects=projects_str(), events=events_str(),
                                      open_tasks=tasks_str(open_t[:60]), messages="\n".join(lines))
        except Exception as e:
            log.exception("extract failed: %s", e)
            continue
        db.x("UPDATE messages SET processed=1 WHERE chat_id=? AND message_id<=?", cid, new[-1]["message_id"])
        for it in items:
            if it.get("confidence", 0) < MIN_CONF:
                continue
            await auto_apply(cid, it, source="chat")
            changed = True
    if changed:
        await refresh_dashboard()


def suggest(chat_id, it, reason):
    db.x("INSERT INTO suggestions (chat_id,payload,created_at) VALUES (?,?,?)", chat_id,
         json.dumps({"item": it, "reason": reason}, ensure_ascii=False), now_iso())


def describe(it):
    t = it.get("type")
    if t == "status_update":
        tk = db.one("SELECT * FROM tasks WHERE id=?", it.get("task_id")) or {}
        ch = []
        if it.get("new_status"):
            ch.append("статус → " + STATUS_RU.get(it["new_status"], it["new_status"]))
        if it.get("new_due"):
            ch.append("срок → " + fmt_date(it["new_due"]))
        if it.get("new_owner"):
            ch.append("ответственный → " + it["new_owner"])
        return f'{it.get("task_id")} «{tk.get("title", "?")}»: ' + ", ".join(ch)
    if t == "meeting":
        return f'встреча «{it["title"]}» {(it.get("start") or "").replace("T", " ")}'
    return f'{t}: {it.get("title")}'


async def auto_apply(chat_id, it, source, message_id=None, author_id=None):
    """Применяет распознанный элемент сам. Возвращает короткий текст результата."""
    t = it.get("type")
    conf = it.get("confidence", 1.0)
    ev = it.get("evidence") or []
    if author_id is None and ev:
        r = db.one("SELECT user_id FROM messages WHERE chat_id=? AND message_id=?", chat_id, ev[0])
        author_id = r["user_id"] if r else None

    if t == "status_update":
        tk = db.one("SELECT * FROM tasks WHERE id=?", it.get("task_id"))
        if not tk:
            return ""
        trusted = author_id is not None and (author_id == tk["owner_user_id"] or is_manager(author_id))
        if conf >= AUTO_CONF and (trusted or source == "planerka"):
            return apply_item(chat_id, it, source, message_id, author_id)
        suggest(chat_id, it, "не уверен или изменение не от исполнителя/лида")
        return "отложено на проверку"

    if t == "meeting":
        if not it.get("start"):
            return ""
        if conf < REVIEW_CONF:
            suggest(chat_id, it, "не уверен, что встреча назначена")
            return "встреча отложена на проверку"
        if db.one("SELECT 1 FROM meetings WHERE title=? AND start=?", it["title"], it["start"]):
            return ""
        desc = f'Участники: {", ".join(it.get("participants") or [])}\nИз чата: {chat_info(chat_id).get("title")}'
        eid, url = await cal.create(it["title"], it["start"], it.get("end"), desc)
        db.ops.create("meeting", {
            "title": it["title"], "start": it["start"], "end": it.get("end"), "chat_id": chat_id,
            "participants": it.get("participants") or [], "calendar_event_id": eid, "calendar_url": url,
            "dept": chat_info(chat_id).get("dept"),
        }, actor_id=author_id, source=source)
        return "встреча в календаре"

    if t == "event":
        return upsert_event(it, actor_id=author_id, source=source)

    return apply_item(chat_id, it, source, message_id, author_id)


def apply_item(chat_id, it, source, message_id=None, author_id=None):
    info = chat_info(chat_id)
    t = it.get("type")
    owner = it.get("owner")
    op = person_by_handle(owner)
    dept = it.get("dept") if it.get("dept") in DEPTS else (info.get("dept") or (op or {}).get("dept"))
    if t == "task":
        board = it.get("board") if it.get("board") in ("dept", "heads") else ("heads" if info["kind"] == "heads" else "dept")
        stream = it.get("stream") if it.get("stream") in STREAMS else None
        if board == "heads":
            stream = stream or "heads"
            dept = dept or "lead"
        kind = it.get("kind") if it.get("kind") in KINDS else ("recurring" if it.get("recurring") else "ops")
        if kind == "recurring" and not it.get("recurring"):
            it["recurring"] = "weekly"
        dup = db.one("SELECT id FROM tasks WHERE lower(title)=lower(?) AND status NOT IN ('done','cancelled')", it["title"])
        if dup:
            return f'Уже есть {dup["id"]}.'
        conf = it.get("confidence", 1.0)
        tid = db.add_task(actor_id=author_id, title=it["title"], dept=dept, owner=owner, owner_user_id=(op or {}).get("user_id"),
                          due=it.get("due"), kr=it.get("kr"), source=source, chat_id=chat_id,
                          message_id=message_id or (it.get("evidence") or [None])[0], recurring=it.get("recurring"),
                          kind=kind, board=board, stream=stream, event_id=it.get("event_id"), project_id=it.get("project_id"),
                          confidence=conf, needs_review=source == "chat" and conf < REVIEW_CONF)
        db.x("INSERT INTO decisions (date,chat_id,text,owner,due,task_id) VALUES (?,?,?,?,?,?)",
             today().isoformat(), chat_id, it["title"], owner, it.get("due"), tid)
        return f"Записал {tid}."
    if t == "decision":
        db.x("INSERT INTO decisions (date,chat_id,text) VALUES (?,?,?)", today().isoformat(), chat_id, it["title"])
        return "Решение в журнале."
    if t == "status_update" and it.get("task_id"):
        f = {}
        if it.get("new_status") in STATUS_RU:
            f["status"] = it["new_status"]
        if it.get("new_due"):
            f["due"] = it["new_due"]
        if it.get("new_owner"):
            np = person_by_handle(it["new_owner"])
            f["owner"] = it["new_owner"]
            f["owner_user_id"] = (np or {}).get("user_id")
        db.update_task(it["task_id"], actor_id=author_id, source=source, **f)
        if f.get("status") == "done":
            spawn_next_recurring(it["task_id"], actor_id=author_id)
        return f'Обновил {it["task_id"]}.'
    return ""


def spawn_next_recurring(tid, actor_id=None):
    t = db.one("SELECT * FROM tasks WHERE id=?", tid)
    if not t or not t["recurring"]:
        return
    kind, _, arg = t["recurring"].partition(":")
    d = date.fromisoformat(t["due"]) if t["due"] else today()
    if kind == "weekly":
        nd = d + timedelta(days=7)
    elif kind == "monthly":
        nd = date(d.year + (d.month == 12), d.month % 12 + 1, min(int(arg or d.day), 28))
    else:
        return
    db.add_task(actor_id=actor_id, title=t["title"], dept=t["dept"], owner=t["owner"], owner_user_id=t["owner_user_id"], due=nd.isoformat(),
                kr=t["kr"], source=t["source"], chat_id=t["chat_id"], recurring=t["recurring"], kind="recurring",
                board=t["board"], stream=t["stream"], event_id=t["event_id"], project_id=t["project_id"])


# ---------- мероприятия ----------
def upsert_event(it, actor_id=None, source="chat"):
    eid = it.get("event_id")
    e = db.one("SELECT * FROM events WHERE id=?", eid) if eid else None
    new_date = it.get("date")
    if not e:
        if not it.get("title"):
            return ""
        event = db.ops.create("event", {
            "title": it["title"], "date": new_date, "month": it.get("month") or (new_date or "")[:7] or None,
            "kind": it.get("event_kind") or "open", "dept": it.get("dept") or "event",
            "status": it.get("event_status") or "planned",
            "note": "проверить: записано ботом из чата" if it.get("confidence", 1) < REVIEW_CONF else None,
        }, actor_id=actor_id, source=source)
        eid = event["id"]
        if new_date:
            plan_event_tasks(eid, actor_id=actor_id)
        return f"Мероприятие {eid} в календаре."
    f = {}
    if it.get("event_status") in EVENT_STATUS:
        f["status"] = it["event_status"]
    if it.get("month") and not new_date:
        f["month"] = it["month"]
    if new_date and new_date != e["date"]:
        set_event_date(eid, new_date, actor_id=actor_id, source=source, extra=f)
    elif f:
        db.ops.update("event", eid, f, actor_id=actor_id, source=source)
    return f"Мероприятие {eid} обновлено."


def plan_event_tasks(eid, actor_id=None):
    """Создаёт задачи подготовки по шаблону типа мероприятия (seed.json → event_templates)."""
    e = db.one("SELECT * FROM events WHERE id=?", eid)
    if not e or not e["date"] or db.one("SELECT 1 FROM tasks WHERE event_id=? AND source='template'", eid):
        return 0
    tpl = SEED["event_templates"].get(e["kind"] or "open", SEED["event_templates"]["open"])
    d = date.fromisoformat(e["date"])
    soonest = today() + timedelta(days=2)
    for step in tpl:
        due = d + timedelta(days=step["offset"])
        note = f'шаблон: {step["offset"]:+d} дн.'
        if due < soonest and step["offset"] < 0:  # мероприятие назначено поздно: не создаём задачи сразу просроченными
            due, note = min(soonest, d), note + ", срок сжат"
        db.add_task(actor_id=actor_id, title=f'{e["title"]}: {step["title"].lower()}', dept=step["dept"], due=due.isoformat(),
                    source="template", kind="ops", board="dept", event_id=eid, note=note)
    return len(tpl)


def set_event_date(eid, new_date, actor_id=None, source="command", extra=None):
    e = db.one("SELECT * FROM events WHERE id=?", eid)
    old = e["date"]
    changes = dict(extra or {})
    changes.update({"date": new_date, "month": new_date[:7]})
    if e["note"] and "дат" in e["note"]:
        changes["note"] = None
    db.ops.update("event", eid, changes, actor_id=actor_id, source=source)
    if not old:
        return plan_event_tasks(eid, actor_id=actor_id)
    delta = date.fromisoformat(new_date) - date.fromisoformat(old)
    for t in db.q("SELECT * FROM tasks WHERE event_id=? AND source='template' AND status NOT IN ('done','cancelled') AND due IS NOT NULL", eid):
        db.update_task(t["id"], actor_id=actor_id, source=source, due=(date.fromisoformat(t["due"]) + delta).isoformat())
    return 0


# ---------- планёрка ----------
async def cmd_planerka(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.effective_message
    src = m.reply_to_message
    if not src:
        return await m.reply_text("Ответьте командой /planerka на сообщение с итогами планёрки, файл .txt или голосовое.")
    text = src.text or src.caption or ""
    with tempfile.TemporaryDirectory() as tmp:
        if src.voice or src.audio:
            f = await (src.voice or src.audio).get_file()
            path = Path(tmp) / "a.ogg"
            await f.download_to_drive(path)
            await m.reply_text("Расшифровываю запись…")
            text = await llm.transcribe(str(path))
        elif src.document and (src.document.file_name or "").endswith((".txt", ".md")):
            f = await src.document.get_file()
            path = Path(tmp) / "p.txt"
            await f.download_to_drive(path)
            text = path.read_text(encoding="utf-8", errors="ignore")
    if not text.strip():
        return await m.reply_text("Не нашёл текста для разбора.")
    res = await llm.planerka(text=text[:60000], depts=depts_str(), people=people_str(), projects=projects_str(),
                             events=events_str(), open_tasks=tasks_str(db.open_tasks()[:80]))
    results = []
    for it in res.get("items", []):
        if it.get("confidence", 1) < MIN_CONF:
            continue
        r = await auto_apply(m.chat_id, it, source="planerka", author_id=m.from_user.id)
        if r:
            results.append(f"• {describe(it)} — {r}")
    summary = res.get("summary") or []
    if isinstance(summary, str):
        summary = [summary]
    body = "Итоги планёрки\n" + "\n".join(f"• {s}" for s in summary) + "\n\nЗаписано:\n" + ("\n".join(results) or "—")
    body += "\n\nПоправить: /due, /owner, /kind, /stream, /drop с номером задачи."
    await notify_heads(ctx.bot, body)
    if chat_info(m.chat_id)["kind"] != "heads":
        await m.reply_text(f"Разобрал, записано пунктов: {len(results)}.")
    await refresh_dashboard()


# ---------- ручная постановка ----------
async def cmd_newtask(update: Update, ctx):
    """/newtask Подготовить смету Форума @ivan до 20.12 #проект — или ответом на сообщение."""
    m = update.effective_message
    text = " ".join(ctx.args) or (m.reply_to_message.text if m.reply_to_message else "")
    if not text.strip():
        return await m.reply_text(
            "Формат: /newtask что сделать @кто до 20.12 [#проект|#опер|#регуляр] [#лиды|#рук|#совет|#вуз]\n"
            "Можно ответить /newtask на сообщение с поручением.")
    info = chat_info(m.chat_id)
    try:
        it = await llm.newtask(text=text, chat_kind=info["kind"], dept=DEPTS.get(info.get("dept")), depts=depts_str(),
                               people=people_str(), projects=projects_str(), events=events_str())
    except Exception as e:
        log.exception("newtask llm failed: %s", e)
        it = {"title": text[:120]}
    it["type"] = "task"
    it["confidence"] = 1.0
    res = apply_item(m.chat_id, it, source="manual", message_id=m.message_id, author_id=m.from_user.id)
    tid = res.split()[-1].rstrip(".")
    t = db.one("SELECT * FROM tasks WHERE id=?", tid)
    if not t:
        return await m.reply_text(res)
    where = f'доска руководства · {STREAMS.get(t["stream"], "")}' if t["board"] == "heads" else DEPTS.get(t["dept"], "направление не определено")
    await m.reply_text(f'{res[:-1]}: «{t["title"]}»\n{KINDS[t["kind"]]} · {where} · {t["owner"] or "без ответственного"} · {fmt_date(t["due"])}\n'
                       f'Поправить: /due {tid} 20.12 · /owner {tid} @ivan · /kind {tid} проект · /stream {tid} вуз · /drop {tid}')
    await refresh_dashboard()


# ---------- команды ----------
async def cmd_help(update: Update, ctx):
    await update.effective_message.reply_text(
        "Задачи: /newtask, /tasks [my|heads], /done T1, /due T1 20.12, /owner T1 @ivan, /status T1 doing, "
        "/kind T1 проект|опер|регуляр, /stream T1 лиды|рук|совет|вуз, /dept T1 mkt, /drop T1, /ok T1 (проверено)\n"
        "Мероприятия: /events, /event add Название 20.12 [open|partner|forum|zk|trip], /event date E2 18.12, /event status E2 confirmed\n"
        "Артефакты: /artifact ссылка название [dept], /artifacts [dept]\n"
        "Руководство: /review, /apply S1, /reject S1, /report, /approve 2027-01, /kr KR2.4 15800\n"
        "Настройка: /bind, /role, /dashboard")


async def cmd_bind(update: Update, ctx):
    """/bind heads | leads | team <dept> | dept_heads <dept> | focus <dept|название>"""
    m = update.effective_message
    if m.from_user.id not in ADMINS:
        return await m.reply_text("Привязывать чаты могут только администраторы бота.")
    if not ctx.args:
        return await m.reply_text("Формат: /bind heads | leads | team <dept> | dept_heads <dept> | focus <dept>\nДепартаменты: " + depts_str())
    kind = ctx.args[0]
    dept = ctx.args[1] if len(ctx.args) > 1 else None
    data = {"title": m.chat.title, "kind": kind, "dept": dept}
    if db.ops.get("chat", m.chat_id):
        db.ops.update("chat", m.chat_id, data, actor_id=m.from_user.id, source="command")
    else:
        db.ops.create("chat", {"chat_id": m.chat_id, **data}, actor_id=m.from_user.id, source="command")
    await m.reply_text(f"Чат привязан: {kind}{' · ' + DEPTS.get(dept, dept) if dept else ''}.")


async def cmd_role(update: Update, ctx):
    """/role @username lead <dept> | head | member <dept>"""
    m = update.effective_message
    if m.from_user.id not in ADMINS:
        return
    if len(ctx.args) < 2:
        return await m.reply_text("Формат: /role @username lead <dept> | head | member <dept>")
    p = person_by_handle(ctx.args[0])
    if not p:
        return await m.reply_text("Не знаю этого человека: пусть напишет что-нибудь в любом рабочем чате.")
    dept = ctx.args[2] if len(ctx.args) > 2 else p["dept"]
    db.ops.update("person", p["user_id"], {"role": ctx.args[1], "dept": dept}, actor_id=m.from_user.id, source="command")
    await m.reply_text(f'{ctx.args[0]}: {ctx.args[1]} · {DEPTS.get(dept, "—")}')
    await refresh_dashboard()


async def cmd_tasks(update: Update, ctx):
    m = update.effective_message
    info = chat_info(m.chat_id)
    arg = ctx.args[0] if ctx.args else ""
    if arg == "my":
        ts = db.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND owner_user_id=? ORDER BY due", m.from_user.id)
    elif arg == "heads" or (info["kind"] == "heads" and not arg):
        ts = db.open_tasks(board="heads")
    else:
        ts = db.open_tasks(arg if arg in DEPTS else info.get("dept"))
    if not ts:
        return await m.reply_text("Открытых задач нет.")
    lines = [f'{t["id"]} · {t["title"]} — {t["owner"] or "без ответственного"}, {fmt_date(t["due"])}, {STATUS_RU[t["status"]]}' for t in ts[:40]]
    await m.reply_text("\n".join(lines))


STREAM_ALIASES = {"лиды": "leads", "leads": "leads", "рук": "heads", "heads": "heads", "совет": "council", "council": "council",
                  "вуз": "univ", "univ": "univ", "администрация": "univ"}


async def cmd_set(update: Update, ctx, field):
    m = update.effective_message
    usage = {"done": "/done T105", "due": "/due T105 20.12", "owner": "/owner T105 @ivan", "status": "/status T105 doing|review|todo",
             "kind": "/kind T105 проект|опер|регуляр", "stream": "/stream T105 лиды|рук|совет|вуз|нет", "dept": "/dept T105 mkt",
             "drop": "/drop T105", "ok": "/ok T105"}[field]
    if len(ctx.args) < (1 if field in ("done", "drop", "ok") else 2):
        return await m.reply_text(usage)
    tid = ctx.args[0].upper()
    t = db.one("SELECT * FROM tasks WHERE id=?", tid)
    if not t:
        return await m.reply_text("Нет такой задачи.")
    if not (is_manager(m.from_user.id) or t["owner_user_id"] == m.from_user.id):
        return await m.reply_text("Менять задачу может исполнитель, лид или руководство.")
    if t["board"] == "heads" and not is_head(m.from_user.id) and t["owner_user_id"] != m.from_user.id:
        return await m.reply_text("Задачи доски руководства меняют главные руководители.")
    def save(**fields):
        return db.update_task(tid, actor_id=m.from_user.id, source=f"command:{field}", **fields)

    arg = ctx.args[1] if len(ctx.args) > 1 else None
    if field == "done":
        save(status="done")
        spawn_next_recurring(tid, actor_id=m.from_user.id)
    elif field == "due":
        d = parse_date(arg)
        if not d:
            return await m.reply_text("Не понял дату. Пример: /due T105 20.12")
        save(due=d)
    elif field == "owner":
        p = person_by_handle(arg)
        save(owner=arg, owner_user_id=(p or {}).get("user_id"))
    elif field == "status":
        if arg not in STATUS_RU:
            return await m.reply_text(usage)
        save(status=arg)
    elif field == "kind":
        k = KIND_ALIASES.get(arg.lower())
        if not k:
            return await m.reply_text(usage)
        save(kind=k, recurring=t["recurring"] or ("weekly" if k == "recurring" else None))
    elif field == "stream":
        if arg.lower() in ("нет", "none", "dept"):
            save(board="dept", stream=None)
        else:
            s = STREAM_ALIASES.get(arg.lower())
            if not s:
                return await m.reply_text(usage)
            save(board="heads", stream=s)
    elif field == "dept":
        if arg not in DEPTS:
            return await m.reply_text("Департаменты: " + depts_str())
        save(dept=arg)
    elif field == "drop":
        save(status="cancelled")
    elif field == "ok":
        save()
    await m.reply_text(f"{tid} обновлена.")
    await refresh_dashboard()


async def cmd_events(update: Update, ctx):
    rows = db.q("SELECT * FROM events WHERE status!='cancelled' ORDER BY COALESCE(date, month||'-28', '9999')")
    lines = []
    for e in rows:
        prep = db.q("SELECT status FROM tasks WHERE event_id=? AND status!='cancelled'", e["id"])
        done = sum(1 for p in prep if p["status"] == "done")
        when = fmt_date(e["date"]) if e["date"] else (e["month"] or "дата не задана")
        lines.append(f'{e["id"]} · {e["title"]} — {when}, {EVENT_STATUS.get(e["status"], e["status"])}, подготовка {done}/{len(prep)}')
    await update.effective_message.reply_text("\n".join(lines) or "Мероприятий нет.")


async def cmd_event(update: Update, ctx):
    """/event add Название 20.12 [kind] · /event date E2 18.12 · /event status E2 confirmed"""
    m = update.effective_message
    a = ctx.args
    if not is_manager(m.from_user.id) or not a:
        return await m.reply_text("Формат (лиды и руководство):\n/event add Лекторий с Альфой 20.12 open\n/event date E2 18.12\n/event status E2 confirmed|held|cancelled")
    if a[0] == "add" and len(a) >= 3:
        kind = a[-1] if a[-1] in SEED["event_templates"] else "open"
        rest = a[1:-1] if kind == a[-1] else a[1:]
        d = parse_date(rest[-1])
        title = " ".join(rest[:-1] if d else rest)
        res = upsert_event({"title": title, "date": d, "event_kind": kind, "event_status": "planned", "dept": "event"},
                           actor_id=m.from_user.id, source="command")
        n = db.one("SELECT COUNT(*) n FROM tasks WHERE event_id=(SELECT id FROM events WHERE title=? ORDER BY created_at DESC LIMIT 1)", title)["n"]
        await m.reply_text(f"{res} Задач подготовки по шаблону: {n}. Ответственных назначьте: /owner T… @ivan")
    elif a[0] == "date" and len(a) == 3:
        d = parse_date(a[2])
        if not d or not db.one("SELECT 1 FROM events WHERE id=?", a[1].upper()):
            return await m.reply_text("Пример: /event date E2 18.12")
        n = set_event_date(a[1].upper(), d, actor_id=m.from_user.id, source="command")
        await m.reply_text(f"Дата {a[1].upper()}: {fmt_date(d)}." + (f" Создано задач подготовки: {n}." if n else " Сроки задач подготовки сдвинуты."))
    elif a[0] == "status" and len(a) == 3 and a[2] in EVENT_STATUS:
        eid = a[1].upper()
        if not db.ops.get("event", eid):
            return await m.reply_text("Нет такого мероприятия.")
        db.ops.update("event", eid, {"status": a[2]}, actor_id=m.from_user.id, source="command")
        await m.reply_text("Статус обновлён.")
    else:
        return await m.reply_text("Не понял. /help")
    await refresh_dashboard()


async def cmd_artifact(update: Update, ctx):
    """/artifact https://… Название [dept]"""
    m = update.effective_message
    a = ctx.args
    if not a or not LINK_RE.match(a[0]):
        return await m.reply_text("Формат: /artifact ссылка Название [dept]. Ссылки на Google-документы из чатов направлений бот собирает сам.")
    dept = a[-1] if len(a) > 2 and a[-1] in DEPTS else None
    title = " ".join(a[1:-1] if dept else a[1:]) or None
    who = author(m.from_user.id)
    added = collect_artifacts(m.chat_id, a[0], who, dept=dept, title=title, auto=False, actor_id=m.from_user.id)
    if not added:  # уже был — обновляем название/направление
        artifact = db.one("SELECT * FROM artifacts WHERE url=?", a[0])
        if artifact:
            changes = {"auto": 0}
            if title is not None:
                changes["title"] = title
            if dept is not None:
                changes["dept"] = dept
            db.ops.update("artifact", artifact["id"], changes, actor_id=m.from_user.id, source="command")
    await m.reply_text("Артефакт сохранён.")
    await refresh_dashboard()


async def cmd_artifacts(update: Update, ctx):
    m = update.effective_message
    dept = ctx.args[0] if ctx.args else chat_info(m.chat_id).get("dept")
    rows = db.q("SELECT * FROM artifacts WHERE dept=? OR ? IS NULL ORDER BY added_at DESC", dept, dept)
    await m.reply_text("\n".join(f'{r["kind"]}: {r["title"]} — {r["url"]}' for r in rows[:40]) or "Пока пусто.", disable_web_page_preview=True)


async def cmd_review(update: Update, ctx):
    m = update.effective_message
    if chat_info(m.chat_id)["kind"] != "heads":
        return
    await m.reply_text(review_text() or "Проверять нечего.")


def review_text():
    sug = db.q("SELECT * FROM suggestions WHERE state='open' ORDER BY id")
    rev = db.q("SELECT * FROM tasks WHERE needs_review=1 AND status NOT IN ('done','cancelled')")
    lines = []
    if sug:
        lines.append("Бот не стал применять сам (/apply S… или /reject S…):")
        lines += [f'  S{s["id"]} · {describe(json.loads(s["payload"])["item"])}' for s in sug[:15]]
    if rev:
        lines.append("Записано, но бот не уверен (/ok T… или /drop T…):")
        lines += [f"  {task_line(t)}" for t in rev[:15]]
    return "\n".join(lines)


async def cmd_apply(update: Update, ctx, accept=True):
    m = update.effective_message
    if not is_head(m.from_user.id) or not ctx.args:
        return
    sid = int(ctx.args[0].lstrip("Ss"))
    s = db.one("SELECT * FROM suggestions WHERE id=? AND state='open'", sid)
    if not s:
        return await m.reply_text("Нет такого пункта.")
    res = "Отклонено."
    if accept:
        it = json.loads(s["payload"])["item"]
        it["confidence"] = 1.0
        res = await auto_apply(s["chat_id"], it, source="chat", author_id=m.from_user.id) or "Готово."
    db.x("UPDATE suggestions SET state=? WHERE id=?", "done" if accept else "rejected", sid)
    await m.reply_text(res)
    await refresh_dashboard()


async def cmd_kr(update: Update, ctx):
    """/kr KR2.4 15800 [комментарий] — фактическое значение ключевого результата."""
    m = update.effective_message
    if not is_manager(m.from_user.id) or len(ctx.args) < 2:
        return await m.reply_text("Формат: /kr KR2.4 15800 комментарий (лиды и руководство)")
    vals = db.kv_get("kr_values", {})
    v = ctx.args[1].replace(" ", "")
    vals[ctx.args[0].upper()] = {"value": float(v) if v.replace(".", "").isdigit() else v,
                                 "note": " ".join(ctx.args[2:]) or f"обновил @{m.from_user.username} {fmt_date(today().isoformat())}"}
    db.kv_set("kr_values", vals)
    await m.reply_text("Записал значение.")
    await refresh_dashboard()


async def cmd_dashboard(update: Update, ctx):
    await update.effective_message.reply_text(CFG["dashboard"].get("url", "Ссылка на дашборд не задана в config.yaml"))


async def cmd_report(update: Update, ctx):
    m = update.effective_message
    if chat_info(m.chat_id)["kind"] != "heads":
        return await m.reply_text("Отчёты доступны только в чате главных руководителей.")
    month = ctx.args[0] if ctx.args else (today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    await monthly_reports(ctx, month=month)


async def cmd_approve(update: Update, ctx):
    m = update.effective_message
    if chat_info(m.chat_id)["kind"] != "heads" or not ctx.args:
        return await m.reply_text("Формат (в чате руководителей): /approve 2027-01")
    for r in db.q("SELECT * FROM lead_reports WHERE month=?", ctx.args[0]):
        p = json.loads(r["payload"])
        p["approved"] = True
        db.x("UPDATE lead_reports SET payload=? WHERE month=? AND dept=?", json.dumps(p, ensure_ascii=False), r["month"], r["dept"])
    await m.reply_text("Отчёт опубликован на дашборде.")
    await refresh_dashboard()


# ---------- регулярные задания ----------
def daily_text(d0=None):
    """Одно утреннее сообщение в чат руководителей: сроки, просрочки, циклы, мероприятия, проверка."""
    d0 = d0 or today()
    by = {"over": [], "d0": [], "d1": [], "d2": [], "cycle": []}
    for t in db.open_tasks():
        if not t["due"]:
            continue
        if t["source"] == "strategy" and not t["confirmed"]:
            continue  # задачи стратегии без статуса — в еженедельной сводке
        delta = (date.fromisoformat(t["due"]) - d0).days
        if t["kind"] == "recurring" and delta in (0, 1):
            by["cycle"].append(t)
        elif delta < 0:
            by["over"].append((delta, t))
        elif delta <= 2:
            by[f"d{delta}"].append(t)
    lines = [f"Напоминания · {fmt_date(d0.isoformat())}"]
    if by["over"]:
        lines.append("\nПросрочено:")
        lines += [f"  {task_line(t)} · {-dl} дн." + (" · обсудить на планёрке" if dl <= -3 else "")
                  for dl, t in sorted(by["over"], key=lambda x: x[0])[:20]]
    for k, name in (("d0", "Сегодня срок"), ("d1", "Завтра"), ("d2", "Через 2 дня")):
        if by[k]:
            lines.append(f"\n{name}:")
            lines += [f"  {task_line(t)}" for t in by[k]]
    if by["cycle"]:
        lines.append("\nРегулярные циклы:")
        lines += [f"  {task_line(t)}" for t in by["cycle"]]
    marks = set(SEED.get("event_reminders", [30, 14, 7, 3, 1]))
    ev_lines = []
    for e in db.q("SELECT * FROM events WHERE date IS NOT NULL AND status NOT IN ('held','cancelled')"):
        left = (date.fromisoformat(e["date"]) - d0).days
        if left in marks or left == 0:
            prep = db.q("SELECT * FROM tasks WHERE event_id=? AND status!='cancelled' ORDER BY due", e["id"])
            done = sum(1 for p in prep if p["status"] == "done")
            late = [p for p in prep if p["status"] != "done" and p["due"] and p["due"] < d0.isoformat()]
            nxt = [p for p in prep if p["status"] != "done" and p["due"] and p["due"] >= d0.isoformat()][:2]
            when = "сегодня" if left == 0 else f"через {left} дн."
            ev_lines.append(f'  {e["title"]} — {when} ({fmt_date(e["date"])}): подготовка {done}/{len(prep)}'
                            + (f", просрочено {len(late)}" if late else ""))
            ev_lines += [f"    · далее: {task_line(p)}" for p in nxt]
    if ev_lines:
        lines.append("\nМероприятия:")
        lines += ev_lines
    rv = review_text()
    if rv:
        lines.append("\n" + rv)
    return "\n".join(lines) if len(lines) > 1 else ""


async def daily_reminders(ctx: ContextTypes.DEFAULT_TYPE):
    text = daily_text()
    if text:
        await notify_heads(ctx.bot, text)
    if not HEADS_ONLY:  # следующий этап: исполнителям в рабочие чаты
        d0 = today()
        for t in db.open_tasks():
            if t["due"] and t["chat_id"] and (date.fromisoformat(t["due"]) - d0).days in (0, 1) and t["confirmed"]:
                if not db.one("SELECT 1 FROM reminders_sent WHERE task_id=? AND kind='team' AND day=?", t["id"], d0.isoformat()):
                    await ctx.bot.send_message(t["chat_id"], f"Срок {fmt_date(t['due'])}: {task_line(t)}. Готово? /done {t['id']}")
                    db.x("INSERT OR IGNORE INTO reminders_sent VALUES (?,?,?)", t["id"], "team", d0.isoformat())


def weekly_text(d0=None):
    d0 = d0 or today()
    week = d0 + timedelta(days=7)
    lines = [f"Сводка к планёрке · {fmt_date(d0.isoformat())}"]
    heads = db.open_tasks(board="heads")
    if heads:
        lines.append("\nДоска руководства:")
        for sid, name in STREAMS.items():
            ts = [t for t in heads if t["stream"] == sid]
            over = [t for t in ts if t["due"] and t["due"] < d0.isoformat() and t["confirmed"]]
            if ts:
                lines.append(f"  {name}: открыто {len(ts)}, просрочено {len(over)}")
    for dept, name in DEPTS.items():
        ts = [t for t in db.open_tasks(dept) if t["board"] == "dept"]
        over = [t for t in ts if t["due"] and t["due"] < d0.isoformat() and (t["confirmed"] or t["source"] != "strategy")]
        soon = [t for t in ts if t["due"] and d0.isoformat() <= t["due"] <= week.isoformat()]
        if not (over or soon):
            continue
        noown = [t for t in ts if not t["owner"]]
        lines.append(f"\n{name}: просрочено {len(over)}, на неделе {len(soon)}, без ответственного {len(noown)}")
        lines += [f"  • {task_line(t)}" for t in (over + soon)[:5]]
    evs = db.q("SELECT * FROM events WHERE date BETWEEN ? AND ? AND status NOT IN ('cancelled','held')", d0.isoformat(), (d0 + timedelta(days=30)).isoformat())
    if evs:
        lines.append("\nМероприятия в ближайшие 30 дней:")
        lines += [f'  • {e["title"]} — {fmt_date(e["date"])}' for e in evs]
    unconf = db.q("SELECT * FROM tasks WHERE source='strategy' AND confirmed=0 AND status NOT IN ('done','cancelled') AND due IS NOT NULL AND due<=?",
                  (d0 + timedelta(days=30)).isoformat())
    if unconf:
        lines.append("\nНужен статус по задачам стратегии:")
        lines += [f'  • {t["id"]} {t["title"]} ({DEPTS.get(t["dept"])}, {fmt_date(t["due"])})' for t in unconf[:10]]
    lines.append("\nДашборд: " + CFG["dashboard"].get("url", "—"))
    return "\n".join(lines)


async def weekly_digest(ctx: ContextTypes.DEFAULT_TYPE):
    text = weekly_text()
    await notify_heads(ctx.bot, text)
    if not HEADS_ONLY and chat_of_kind("leads"):
        await ctx.bot.send_message(chat_of_kind("leads"), text[:4000], disable_web_page_preview=True)


async def monthly_reports(ctx: ContextTypes.DEFAULT_TYPE, month=None):
    month = month or (today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    heads = chat_of_kind("heads")
    if not heads:
        return
    await ctx.bot.send_message(heads, f"Черновики отчётов по направлениям за {month}. Проверьте и опубликуйте на дашборде: /approve {month}")
    for dept, name in DEPTS.items():
        facts = dept_facts(db, dept, month)
        lead = db.one("SELECT * FROM people WHERE role='lead' AND dept=?", dept)
        lead_name = (lead["name"] if lead else None) or "не указан"
        krs = [kr["id"] + " " + kr["title"] for o in SEED["objectives"] for kr in o["krs"] if kr["dept"] == dept]
        text = await llm.report(month=month, dept=name, lead=lead_name, facts=json.dumps(facts, ensure_ascii=False), krs="; ".join(krs) or "—")
        payload = {"month": month, "dept": dept, "lead": lead_name, "on_time_pct": facts["on_time_pct"],
                   "overdue": facts["overdue_open"], "done": facts["done"],
                   "kr_progress": ", ".join(f"{k}: {v}" for k, v in facts["done_by_kr"].items()) or "—",
                   "summary": text.split("\n")[0][:300], "full": text, "approved": False}
        db.x("INSERT OR REPLACE INTO lead_reports VALUES (?,?,?)", month, dept, json.dumps(payload, ensure_ascii=False))
        await ctx.bot.send_message(heads, f"{name} · лид: {lead_name}\n\n{text}"[:4000])


# ---------- запуск ----------
def main():
    logging.basicConfig(level=logging.INFO)
    # URL Telegram API содержит токен: не писать HTTP-запросы в логи.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = Application.builder().token(CFG["telegram_token"]).build()
    cmds = {"help": cmd_help, "start": cmd_help, "planerka": cmd_planerka, "newtask": cmd_newtask, "bind": cmd_bind,
            "role": cmd_role, "tasks": cmd_tasks, "events": cmd_events, "event": cmd_event, "artifact": cmd_artifact,
            "artifacts": cmd_artifacts, "review": cmd_review, "kr": cmd_kr, "dashboard": cmd_dashboard,
            "report": cmd_report, "approve": cmd_approve,
            "apply": lambda u, c: cmd_apply(u, c, True), "reject": lambda u, c: cmd_apply(u, c, False)}
    for f in ("done", "due", "owner", "status", "kind", "stream", "dept", "drop", "ok"):
        cmds[f] = (lambda fld: (lambda u, c: cmd_set(u, c, fld)))(f)
    for name, fn in cmds.items():
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.COMMAND, on_message))

    j = app.job_queue
    s = CFG.get("schedule", {})
    j.run_repeating(process_batches, interval=60 * s.get("batch_minutes", 10), first=30)
    j.run_repeating(refresh_dashboard, interval=60 * s.get("export_minutes", 30), first=60)
    j.run_daily(daily_reminders, time=time(s.get("reminder_hour", 10), 0, tzinfo=TZ))
    j.run_daily(weekly_digest, time=time(s.get("digest_hour", 10), 0, tzinfo=TZ), days=(s.get("digest_weekday", 1),))
    j.run_monthly(monthly_reports, when=time(11, 0, tzinfo=TZ), day=1)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
