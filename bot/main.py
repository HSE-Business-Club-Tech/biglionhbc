"""Бот Бизнес-клуба ВШЭ: один бот во всех рабочих чатах.

Что делает:
  * молча читает рабочие чаты и раз в N минут сам записывает поручения, встречи, мероприятия, решения и смену статусов;
    неуверенные записи помечает «проверить», спорные изменения откладывает на разбор;
  * /newtask — ручная постановка задачи свободным текстом;
  * ведёт три типа задач (стратегические проекты, операционные, регулярные циклы), отдельную доску главных
    руководителей с потоками (тим-лиды, руководители, Совет президентов, администрация университета);
  * ведёт календарь мероприятий и создаёт по шаблону задачи подготовки, напоминает о них;
  * собирает артефакты направлений (ссылки на Google-таблицы, документы, папки и т. п.);
  * разбирает итоги планёрки (/planerka);
  * напоминания, сводки и отчёты по лидам на текущем этапе отправляет только в чат главных руководителей;
  * встречи пишет в Яндекс Календарь через CalDAV, данные выгружает в дашборд.
"""
import asyncio
import io
import json
import logging
import os
import random
import re
import tempfile
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import yaml
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, WebAppInfo
from telegram.constants import ChatType
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from . import export as exporter
from .activity import activity_report, canonical_period, record_message, resolve_chat_ids
from .db import DB, now_iso
from .dashboard_api import DashboardAPIServer
from .engagement import (
    EngagementParseError, parse_metric_add, parse_metric_change, parse_motivation_add,
    parse_sanction_add, parse_sanction_change,
)
from .gcal import Calendar
from .invitations import InvitationMailer
from .knowledge import CheckinParseError, canonical_section, knowledge_matches, parse_kb_checkin, parse_speaker_checkin
from .llm import LLM, LLMTruncatedResponse
from .meetings import MeetingService, latest_followup, parse_meeting_text
from .metrics import dept_facts
from .miniapp_auth import MiniAppAuth
from .operations import ConflictError, ValidationError
from .product import parse_idea_change, parse_new_text, parse_project_change, parse_task_change, project_health, slugify
from .terminal import TerminalError, fallback_plan, forbidden, operation_text, validate_plan
from .voice import (
    ObjectStorage, SpeechKit, SpeechKitError, get_transcription, save_analysis, save_followup,
    save_transcription, voice_result,
)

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
IDEA_STATUS_RU = {"new": "новая", "discussing": "обсуждается", "implementing": "в реализации",
                  "implemented": "реализована", "paused": "отложена", "rejected": "отклонена"}
PROJECT_STATUS_RU = {"planned": "запланирован", "active": "активен", "paused": "на паузе",
                     "done": "завершён", "cancelled": "отменён"}
HEALTH_RU = {"green": "🟢", "yellow": "🟡", "red": "🔴"}

db = DB(CFG.get("db_path", str(ROOT / "data" / "club.db")))
db.seed(SEED)
DEPTS.update({d["code"]: d["name"] for d in db.q("SELECT code,name FROM directions WHERE state='active'")})
llm = LLM(CFG["llm"])
speechkit = SpeechKit(CFG.get("speechkit", {}), ObjectStorage(CFG.get("object_storage", {})))
VOICE_PENDING = set()
cal = Calendar(CFG.get("caldav", {}), CFG.get("timezone", "Europe/Moscow"))
mailer = InvitationMailer(CFG.get("smtp", {}), CFG.get("timezone", "Europe/Moscow"))
meeting_service = MeetingService(
    db, cal, mailer, CFG.get("timezone", "Europe/Moscow"), cfg=CFG.get("meetings", {}),
)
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
    return db.one(
        "SELECT * FROM people WHERE (lower(username)=? OR lower(name)=?) AND archived_at IS NULL", h, h,
    )


def people_str():
    return "; ".join(f'@{p["username"] or "-"} → {p["name"]}, {DEPTS.get(p["dept"], "—")}, {p["role"] or "member"}'
                     for p in db.q("SELECT * FROM people WHERE archived_at IS NULL")) or "—"


def depts_str():
    return ", ".join(f"{k} = {v}" for k, v in DEPTS.items())


def projects_str():
    projects = db.q("SELECT id,title FROM projects WHERE status NOT IN ('done','cancelled')")
    legacy = db.q("SELECT id,title FROM tasks WHERE kind='project' AND status NOT IN ('done','cancelled')")
    return "; ".join(f'{p["id"]} | {p["title"]}' for p in projects + legacy) or "—"


def events_str():
    return "; ".join(f'{e["id"]} | {e["title"]} | {e["date"] or e["month"] or "дата не задана"}'
                     for e in db.q("SELECT * FROM events WHERE status!='cancelled'")) or "—"


def tasks_str(tasks):
    return "\n".join(f'{t["id"]} | {t["title"]} | {t["owner"] or "—"} | {t["due"] or "—"} | {t["status"]}' for t in tasks)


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
def remember_person(user, dept=None):
    """Связывает ручную карточку с Telegram ID по username, не создавая дубль."""
    old = db.ops.get("person", user.id)
    if not old and user.username:
        with db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM people WHERE user_id<0 AND lower(username)=? AND archived_at IS NULL",
                (user.username.lower(),),
            ).fetchone()
            if row:
                before = db.ops._decode(db.ops.spec("person"), dict(row))
                conn.execute(
                    """UPDATE people SET user_id=?,username=?,name=?,updated_at=?,version=version+1
                       WHERE user_id=?""",
                    (user.id, user.username, user.full_name, now_iso(), before["user_id"]),
                )
                after = db.ops._decode(db.ops.spec("person"), dict(conn.execute(
                    "SELECT * FROM people WHERE user_id=?", (user.id,),
                ).fetchone()))
                db.ops._audit(
                    conn, "person", user.id, "update", user.id, "telegram:link",
                    before, after, after["version"],
                )
                return after
    if not old:
        return db.ops.create("person", {
            "user_id": user.id, "username": user.username, "name": user.full_name,
            "dept": dept, "role": "member",
        }, actor_id=user.id, source="telegram")
    if old["username"] != user.username or old["name"] != user.full_name:
        return db.ops.update(
            "person", user.id, {"username": user.username, "name": user.full_name},
            actor_id=user.id, source="telegram",
        )
    return old


async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.effective_message
    if not m or m.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if await handle_menu_text(m, ctx):
        return
    u = m.from_user
    if u and not u.is_bot:
        remember_person(u, chat_info(m.chat_id).get("dept"))
    if not db.ops.get("chat", m.chat_id):
        db.ops.create("chat", {
            "chat_id": m.chat_id, "title": m.chat.title, "kind": "unknown",
        }, actor_id=u.id if u else None, source="telegram")
    if u and not u.is_bot:
        kind = "voice" if getattr(m, "voice", None) else (
            "video_note" if getattr(m, "video_note", None) else "text"
        )
        record_message(
            db, chat_id=m.chat_id, message_id=m.message_id, user_id=u.id,
            ts=m.date.astimezone(TZ).isoformat(), kind=kind,
            reply_to=m.reply_to_message.message_id if m.reply_to_message else None,
        )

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
        if info["kind"] == "heads":
            open_t = db.open_tasks(board="heads") + db.open_tasks()[:30]
        else:
            open_t = db.open_tasks(info.get("dept")) if info.get("dept") else db.open_tasks()
        try:
            items = []
            regular = []
            for row in new:
                if re.match(r"^\s*#followup(?:\s|$)", row["text"] or "", re.IGNORECASE):
                    result = await analyze_transcript(row["text"])
                    for item in result.get("items", []):
                        if not item.get("evidence"):
                            item["evidence"] = [row["message_id"]]
                        items.append(item)
                else:
                    regular.append(row)
            if regular:
                lines = [f'{r["message_id"]} | {author(r["user_id"])} | {r["text"]}' for r in ctx_msgs]
                lines.append("--- НОВЫЕ ---")
                lines += [f'{r["message_id"]} | {author(r["user_id"])} | {r["text"]}' for r in regular]
                items.extend(await llm.extract(
                    chat_title=info.get("title"), chat_kind=info["kind"], dept=DEPTS.get(info.get("dept")),
                    depts=depts_str(), people=people_str(), projects=projects_str(), events=events_str(),
                    open_tasks=tasks_str(open_t[:60]), messages="\n".join(lines),
                ))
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


def suggest(chat_id, it, reason, followup_id=None):
    cur = db.x("INSERT INTO suggestions (chat_id,payload,created_at,followup_id) VALUES (?,?,?,?)", chat_id,
               json.dumps({"item": it, "reason": reason}, ensure_ascii=False), now_iso(), followup_id)
    return cur.lastrowid


def suggest_meeting(meeting_id, reason):
    meeting = db.ops.get("meeting", meeting_id)
    if meeting:
        suggest(meeting.get("chat_id"), {"type": "meeting_invitations", "meeting_id": meeting_id}, reason)


meeting_service.suggest = suggest_meeting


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
    if t == "meeting_invitations":
        return f'приглашения встречи {it.get("meeting_id")}'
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
        if conf >= AUTO_CONF:
            return apply_item(chat_id, it, source, message_id, author_id)
        suggest(chat_id, it, "не уверен в автоматическом изменении")
        return "отложено на проверку"

    if t == "meeting":
        if not it.get("start"):
            return ""
        if conf < REVIEW_CONF:
            suggest(chat_id, it, "не уверен, что встреча назначена")
            return "встреча отложена на проверку"
        if db.one("SELECT 1 FROM meetings WHERE title=? AND start=?", it["title"], it["start"]):
            return ""
        meeting = await meeting_service.create({
            "title": it["title"], "start": it["start"], "end": it.get("end"), "chat_id": chat_id,
            "participants": it.get("participants") or [], "dept": chat_info(chat_id).get("dept"),
            "delivery_chat_ids": [chat_id],
        }, actor_id=author_id, source=source)
        issues = [item for item in meeting.get("invitations") or [] if item.get("state") != "sent"]
        suffix = "; есть пункты на разбор" if issues or meeting.get("calendar_error") else ""
        return f'встреча {meeting["uid"]} сохранена{suffix}'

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


# ---------- голосовые и планёрка ----------
def transcript_parts(text: str, limit=1800):
    """Делит расшифровку на части, чтобы JSON с поручениями не обрезался по лимиту токенов."""
    parts = []
    remaining = text.strip()
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = max(window.rfind("\n"), window.rfind(". "), window.rfind(" "))
        cut = limit if cut < limit // 2 else cut + 1
        parts.append(remaining[:cut].strip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        parts.append(remaining)
    return parts


def structured_followup(text: str) -> dict | None:
    """Читает маркированные поручения по именным блокам без перефразирования и подмены владельцев."""
    people = db.q("SELECT * FROM people WHERE archived_at IS NULL")
    known_names = {person["name"].casefold() for person in people if person.get("name")}
    for department in SEED["departments"]:
        for name in (department.get("lead") or "").split(","):
            name = name.strip()
            if name and name.casefold() not in known_names:
                people.append({"name": name, "username": None, "dept": department["id"], "role": "lead"})
                known_names.add(name.casefold())
    tasks, sections = [], set()
    section = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith("#followup"):
            section = None
            continue
        bullet = re.match(r"^[•·]\s*(.+?)\s*$", line)
        if bullet:
            if section is None:
                continue
            title = bullet.group(1)
            person = section["person"]
            is_all = section["label"].casefold() in ("для всех", "всем", "все лиды")
            owner = "все лиды" if is_all else (
                "@" + person["username"] if person and person["username"] else
                person["name"] if person else section["label"]
            )
            is_heads = is_all or bool(person and person["role"] == "head")
            task = {
                "type": "task", "title": title, "owner": owner,
                "kind": "ops", "board": "heads" if is_heads else "dept",
                "dept": "lead" if is_all else (person or {}).get("dept"),
                "confidence": 0.99,
            }
            if is_heads:
                task["stream"] = "leads"
            due_match = re.search(r"\bдо\s+(\d{1,2}\.\d{1,2}(?:\.\d{2,4})?)\b", title, re.IGNORECASE)
            if due_match:
                task["due"] = parse_date(due_match.group(1))
            tasks.append(task)
            sections.add(section["label"])
            continue
        if not re.match(r"^[^\w\s]", line):
            section = None
            continue
        label = re.sub(r"^[^\w]+", "", line).strip()
        if not label:
            section = None
            continue
        label_parts = label.casefold().replace("ё", "е").split()
        first = label_parts[0].split("-")[0]
        surname_initial = label_parts[1].strip(".")[:1] if len(label_parts) > 1 else ""
        matches = []
        for person in people:
            name_parts = person["name"].casefold().replace("ё", "е").split()
            if not name_parts or name_parts[0].split("-")[0] != first:
                continue
            if surname_initial and (len(name_parts) < 2 or not name_parts[-1].startswith(surname_initial)):
                continue
            matches.append(person)
        section = {"label": label, "person": matches[0] if len(matches) == 1 else None}
    if len(tasks) < 3 or len(sections) < 2:
        return None
    return {"summary": [f"По структуре фоллоу-апа записано поручений: {len(tasks)}."], "items": tasks}


async def analyze_transcript(text: str) -> dict:
    """Разбирает запись по частям; обрезанный LLM-ответ делится и запрашивается повторно."""
    structured = structured_followup(text)
    if structured is not None:
        return structured
    kwargs = {
        "depts": depts_str(), "people": people_str(), "projects": projects_str(),
        "events": events_str(), "open_tasks": tasks_str(db.open_tasks()[:80]),
    }

    async def analyze_part(part):
        try:
            return await llm.planerka(text=part, **kwargs)
        except LLMTruncatedResponse:
            if len(part) <= 450:
                raise
            smaller_parts = transcript_parts(part, limit=max(450, len(part) // 2))
            if len(smaller_parts) == 1:
                raise
            combined_part = {"summary": [], "items": []}
            for smaller in smaller_parts:
                result = await analyze_part(smaller)
                summary = result.get("summary") or []
                combined_part["summary"].extend([summary] if isinstance(summary, str) else summary)
                combined_part["items"].extend(result.get("items") or [])
            return combined_part

    combined = {"summary": [], "items": []}
    for part in transcript_parts(text):
        result = await analyze_part(part)
        summary = result.get("summary") or []
        combined["summary"].extend([summary] if isinstance(summary, str) else summary)
        combined["items"].extend(result.get("items") or [])
    return combined


async def maybe_schedule_long_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE, handler) -> bool:
    """Запускает длинное распознавание в фоне и не даёт создать дубликат задачи."""
    m = update.effective_message
    src = m.reply_to_message
    media = getattr(src, "voice", None) or getattr(src, "audio", None)
    if not media or get_transcription(db, src.chat_id, src.message_id):
        return False
    if not speechkit.is_long(getattr(media, "duration", None), getattr(media, "file_size", None)):
        return False
    key = (src.chat_id, src.message_id)
    if key in VOICE_PENDING:
        await m.reply_text("Эта длинная запись уже обрабатывается. Повторный запуск и списание не нужны.")
        return True
    VOICE_PENDING.add(key)
    await m.reply_text(
        "Длинная запись принята. Распознавание идёт в фоне: можно пользоваться другими командами. "
        "Результат придёт в этот чат, а полный текст будет приложен TXT-файлом."
    )

    async def run():
        try:
            await handler(update, ctx, _background=True)
        except Exception as exc:
            log.exception("long voice task failed: %s", exc)
            await m.reply_text("Не удалось обработать длинную запись. Повторите команду позже.")
        finally:
            VOICE_PENDING.discard(key)

    coroutine = run()
    application = getattr(ctx, "application", None)
    if application is not None:
        application.create_task(coroutine, update=update)
    else:  # изолированные smoke-тесты без Application
        asyncio.create_task(coroutine)
    return True


async def ensure_voice_transcription(m, src):
    """Возвращает существующий текст либо один раз скачивает и распознаёт запись."""
    row = get_transcription(db, src.chat_id, src.message_id)
    if row:
        return {**row, "voice_id": f'V{row["id"]}'}
    media = getattr(src, "voice", None) or getattr(src, "audio", None)
    if not media:
        raise SpeechKitError("Ответьте командой на голосовое или аудиосообщение Telegram.")
    long = speechkit.is_long(getattr(media, "duration", None), getattr(media, "file_size", None))
    await m.reply_text(
        "Загружаю длинную запись в приватное хранилище и запускаю асинхронный SpeechKit…"
        if long else "Расшифровываю запись через Yandex SpeechKit…"
    )
    with tempfile.TemporaryDirectory() as tmp:
        telegram_file = await media.get_file()
        path = Path(tmp) / "voice.ogg"
        await telegram_file.download_to_drive(path)
        text = await speechkit.transcribe(
            str(path), duration=getattr(media, "duration", None), file_size=getattr(media, "file_size", None),
        )
    return save_transcription(db, src, text)


def voice_body(row, analysis, cached=False):
    summary = analysis.get("summary") or []
    if isinstance(summary, str):
        summary = [summary]
    results = analysis.get("results") or []
    text = row["text"]
    if len(text) > 1400:
        text = text[:1400].rstrip() + "…\n[Показано начало; полная расшифровка приложена TXT-файлом.]"
    lines = [f'Расшифровка V{row["id"]}', text, "", "Итоги:"]
    lines += [f"• {item}" for item in summary] or ["• Краткая выжимка не получена"]
    lines += ["", "Записано и предложено:"]
    lines += results or ["• Новых поручений и решений не найдено"]
    if analysis.get("pending_review"):
        lines.append(f'На проверке: {analysis["pending_review"]}. Откройте /review.')
    lines.append("Поправить: /due, /owner, /kind, /stream, /drop с номером задачи.")
    if cached:
        lines.append("Показан сохранённый разбор: повторный SpeechKit, LLM и запись объектов не выполнялись.")
    return "\n".join(lines)[:4000]


async def send_voice_text_file(ctx, row, src):
    media = getattr(src, "voice", None) or getattr(src, "audio", None)
    is_long = bool(media and speechkit.is_long(
        getattr(media, "duration", None), getattr(media, "file_size", None),
    ))
    if len(row["text"]) <= 1400 and not is_long:
        return
    await ctx.bot.send_document(
        chat_id=row["chat_id"], document=io.BytesIO(row["text"].encode("utf-8")),
        filename=f'V{row["id"]}-rasshifrovka.txt', caption=f'Полная расшифровка V{row["id"]}',
    )


async def cmd_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE, _background=False):
    """/voice [M…] в ответ на голосовое; повтор использует сохранённый результат."""
    m = update.effective_message
    src = m.reply_to_message
    if not src or not (getattr(src, "voice", None) or getattr(src, "audio", None)):
        return await m.reply_text("Ответьте /voice на голосовое до 4 часов и 20 МБ. Для итогов встречи: /voice M101.")
    if not _background and await maybe_schedule_long_voice(update, ctx, cmd_voice):
        return
    if len(ctx.args) > 1 or (ctx.args and not re.fullmatch(r"M\d+", ctx.args[0], re.I)):
        return await m.reply_text("Формат: /voice или /voice M101 — только в ответ на голосовое.")
    meeting_id = ctx.args[0].upper() if ctx.args else None
    try:
        row = await ensure_voice_transcription(m, src)
    except SpeechKitError as exc:
        return await m.reply_text(str(exc))

    if meeting_id and row.get("followup_id"):
        return await m.reply_text(
            f'Расшифровка V{row["id"]} уже использована для фоллоу-апа {row["followup_id"]}. '
            "Повторная доставка и создание задач не выполнялись."
        )
    if not meeting_id and row.get("followup_id"):
        return await m.reply_text(f'Расшифровка V{row["id"]} уже разобрана в фоллоу-ап {row["followup_id"]}.')
    cached = voice_result(row)
    if cached is not None:
        if meeting_id:
            return await m.reply_text(
                f'Расшифровка V{row["id"]} уже разобрана без привязки к встрече. '
                f"Для {meeting_id} внесите итоги вручную через /followup, чтобы не дублировать задачи."
            )
        await m.reply_text(voice_body(row, cached, cached=True))
        await send_voice_text_file(ctx, row, src)
        return
    if meeting_id:
        followup = await process_followup(m, ctx.bot, meeting_id, row["text"])
        if followup:
            save_followup(db, row["id"], followup["id"])
        return followup

    try:
        res = await analyze_transcript(row["text"])
    except Exception as exc:
        log.exception("voice llm failed: %s", exc)
        return await m.reply_text(
            f'Расшифровка V{row["id"]} сохранена, но автоматический разбор не удался. '
            "Повторите /voice позже или используйте /terminal ответом на голосовое."
        )
    results, pending_review = [], 0
    for item in res.get("items", []):
        confidence = item.get("confidence", 1)
        if confidence < MIN_CONF:
            continue
        if confidence < REVIEW_CONF:
            sid = suggest(m.chat_id, item, "не уверен в пункте расшифровки")
            pending_review += 1
            results.append(f"• {describe(item)} — на проверке S{sid}")
            continue
        result = await auto_apply(m.chat_id, item, source="voice", author_id=m.from_user.id)
        if result:
            results.append(f"• {describe(item)} — {result}")
    analysis = {"summary": res.get("summary") or [], "results": results, "pending_review": pending_review}
    save_analysis(db, row["id"], analysis)
    await m.reply_text(voice_body(row, analysis))
    await send_voice_text_file(ctx, row, src)
    await refresh_dashboard()


async def cmd_planerka(update: Update, ctx: ContextTypes.DEFAULT_TYPE, _background=False):
    m = update.effective_message
    src = m.reply_to_message
    if not src:
        return await m.reply_text("Ответьте командой /planerka на сообщение с итогами планёрки, файл .txt или голосовое.")
    if not _background and await maybe_schedule_long_voice(update, ctx, cmd_planerka):
        return
    text = src.text or src.caption or ""
    if getattr(src, "voice", None) or getattr(src, "audio", None):
        try:
            row = await ensure_voice_transcription(m, src)
            text = row["text"]
            await send_voice_text_file(ctx, row, src)
        except SpeechKitError as exc:
            return await m.reply_text(str(exc))
    elif getattr(src, "document", None) and (src.document.file_name or "").endswith((".txt", ".md")):
        with tempfile.TemporaryDirectory() as tmp:
            telegram_file = await src.document.get_file()
            path = Path(tmp) / "planerka.txt"
            await telegram_file.download_to_drive(path)
            text = path.read_text(encoding="utf-8", errors="ignore")
    if not text.strip():
        return await m.reply_text("Не нашёл текста для разбора.")
    if ctx.args and re.fullmatch(r"M\d+", ctx.args[0].upper()):
        return await process_followup(m, ctx.bot, ctx.args[0].upper(), text)
    res = await analyze_transcript(text)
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


# ---------- люди, встречи и фоллоу-апы ----------
def meeting_line(meeting):
    start = datetime.fromisoformat(meeting["start"]).astimezone(TZ).strftime("%d.%m %H:%M") if meeting.get("start") else "без даты"
    health = {"neutral": "⚪", "yellow": "🟡", "red": "🔴", "green": "🟢"}.get(meeting.get("closure_state"), "⚪")
    status = {"planned": "запланирована", "done": "завершена", "cancelled": "отменена"}.get(meeting["status"], meeting["status"])
    return f'{health} {meeting["uid"]} · {meeting["title"]} — {start} · {status}'


def meeting_result_text(meeting):
    lines = [meeting_line(meeting)]
    if meeting.get("calendar_error"):
        lines.append("Календарь: " + meeting["calendar_error"])
    else:
        lines.append("Яндекс Календарь: событие создано")
    invitations = meeting.get("invitations") or []
    sent = [item["handle"] for item in invitations if item.get("state") == "sent"]
    waiting = [f'{item["handle"]} ({item.get("error") or item["state"]})' for item in invitations if item.get("state") != "sent"]
    lines.append("Приглашения отправлены: " + (", ".join(sent) if sent else "—"))
    if waiting:
        lines.append("Не отправлены: " + ", ".join(waiting))
        lines.append("Дополните email в карточке участника и примените пункт из /review.")
    return "\n".join(lines)


def followup_recipients(meeting):
    recipients = list(meeting.get("delivery_chat_ids") or [])
    if meeting.get("chat_id") is not None:
        recipients.append(meeting["chat_id"])
    heads = chat_of_kind("heads")
    if heads is not None:
        recipients.append(heads)
    return list(dict.fromkeys(recipients))


async def cmd_meeting(update: Update, ctx):
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text("Создать: /meeting Планёрка 15.12 18:00 @ivan @anna\nПеренести: /meeting M101 20.12 19:00\nОтменить: /meeting M101 отменить")
    first = ctx.args[0].upper()
    if re.fullmatch(r"M\d+", first):
        meeting = db.ops.get("meeting", first)
        if not meeting:
            return await m.reply_text("Встреча не найдена.")
        change = " ".join(ctx.args[1:])
        if change.lower().startswith(("чаты ", "доставка ")):
            chat_ids = [int(value) for value in re.findall(r"-?\d+", change)]
            if not chat_ids:
                return await m.reply_text("Укажите хотя бы один chat_id, например: /meeting M101 чаты -1001234567890")
            updated = db.ops.update("meeting", first, {"delivery_chat_ids": list(dict.fromkeys(chat_ids))},
                                    actor_id=m.from_user.id, source="command:meeting", expected_version=meeting["version"])
            return await m.reply_text(f'Чаты обязательной доставки для {first}: {", ".join(map(str, updated["delivery_chat_ids"]))}. '
                                      "Чат самой встречи и чат руководителей также сохраняются.")
        if "отмен" in change.lower():
            return await request_confirmation(
                m, "meeting_cancel", "meeting", first, {"status": "cancelled"}, meeting["version"],
                f'Отменить встречу {first} «{meeting["title"]}» и отправить отмену приглашённым?',
            )
        parsed = parse_meeting_text(change, datetime.now(TZ), cal.default_minutes)
        if parsed.get("error"):
            return await m.reply_text(parsed["error"])
        try:
            updated = await meeting_service.reschedule(first, parsed["start"], parsed["end"], actor_id=m.from_user.id)
        except Exception as exc:
            return await m.reply_text(f"Не удалось перенести событие в календаре: {exc}")
        await m.reply_text("Встреча перенесена.\n" + meeting_result_text(updated))
        await refresh_dashboard()
        return

    text = " ".join(ctx.args) or (m.reply_to_message.text if m.reply_to_message else "")
    parsed = parse_meeting_text(text, datetime.now(TZ), cal.default_minutes)
    if parsed.get("error"):
        return await m.reply_text(parsed["error"])
    dept_match = re.search(r"#([A-Za-z0-9_-]+)", text)
    dept = dept_match.group(1) if dept_match and dept_match.group(1) in DEPTS else chat_info(m.chat_id).get("dept")
    parsed["title"] = re.sub(r"#[A-Za-z0-9_-]+", "", parsed["title"]).strip()
    project = re.search(r"\bP\d+\b", text)
    parsed.update({
        "chat_id": m.chat_id, "dept": dept, "project_id": project.group(0) if project else None,
        "delivery_chat_ids": [m.chat_id],
    })
    meeting = await meeting_service.create(parsed, actor_id=m.from_user.id)
    await m.reply_text(meeting_result_text(meeting))
    await refresh_dashboard()


async def cmd_meetings(update: Update, ctx):
    meeting_service.sync(mark_reminders=False)
    filter_value = ctx.args[0].lower() if ctx.args else "upcoming"
    rows = db.ops.list("meeting", limit=100)
    now = datetime.now(TZ)
    if filter_value in ("overdue", "red"):
        rows = [item for item in rows if item.get("closure_state") == "red"]
    elif filter_value in ("open", "yellow"):
        rows = [item for item in rows if item.get("closure_state") in ("yellow", "red")]
    elif filter_value != "all":
        rows = [item for item in rows if item["status"] == "planned" and item.get("start") and datetime.fromisoformat(item["start"]).astimezone(TZ) >= now]
    await update.effective_message.reply_text("\n".join(meeting_line(item) for item in rows[:40]) or "Встреч по этому фильтру нет.")


async def process_followup(m, bot, meeting_id, text):
    meeting = db.ops.get("meeting", meeting_id)
    if not meeting:
        return await m.reply_text("Встреча не найдена.")
    if meeting["status"] == "cancelled":
        return await m.reply_text("Встреча отменена: фоллоу-ап не требуется.")
    followup = meeting_service.start_followup(meeting_id, text.strip(), followup_recipients(meeting), actor_id=m.from_user.id)
    try:
        res = await analyze_transcript(text)
    except Exception as exc:
        log.exception("followup llm failed: %s", exc)
        return await m.reply_text(f'Черновик {followup["id"]} сохранён, но автоматический разбор не удался. Повторите команду позже.')
    results, decisions, tasks = [], [], []
    pending_review = 0
    for item in res.get("items", []):
        confidence = item.get("confidence", 1)
        if confidence < MIN_CONF:
            continue
        if confidence < REVIEW_CONF:
            sid = suggest(m.chat_id, item, "не уверен в пункте фоллоу-апа", followup_id=followup["id"])
            pending_review += 1
            results.append(f'• {describe(item)} — на проверке S{sid}')
            continue
        result = await auto_apply(m.chat_id, item, source="followup", author_id=m.from_user.id)
        if result:
            results.append(f'• {describe(item)} — {result}')
        task_match = re.search(r"Записал (T\d+)", result or "")
        if task_match:
            tasks.append(f'{task_match.group(1)} · {item["title"]}')
        elif item.get("type") == "decision":
            decisions.append(item["title"])
    followup = meeting_service.finish_followup(followup["id"], decisions, tasks, pending_review, actor_id=m.from_user.id)
    followup = await meeting_service.deliver(bot, followup["id"], actor_id=m.from_user.id)
    state_ru = {"ready": "готов к доставке", "partial": "доставлен частично", "delivered": "доставлен", "error": "ошибка доставки"}
    body = [f'Фоллоу-ап {followup["id"]} для {meeting_id}: {state_ru.get(followup["state"], followup["state"])}.']
    body.extend(results or ["• Новых поручений и решений не найдено"])
    failed = [item for item in followup.get("deliveries") or [] if item.get("state") != "delivered"]
    if failed:
        body.append("Не доставлено: " + ", ".join(f'{item["chat_id"]} ({item.get("error") or item["state"]})' for item in failed))
    if pending_review:
        body.append(f"На проверке: {pending_review}. Зелёный статус появится после разбора и всех доставок.")
    await m.reply_text("\n".join(body)[:4000])
    await refresh_dashboard()
    return followup


async def cmd_followup(update: Update, ctx):
    m = update.effective_message
    meeting_id = ctx.args[0].upper() if ctx.args and re.fullmatch(r"M\d+", ctx.args[0].upper()) else None
    text_args = ctx.args[1:] if meeting_id else ctx.args
    text = " ".join(text_args) or ((m.reply_to_message.text or m.reply_to_message.caption or "") if m.reply_to_message else "")
    if not meeting_id:
        candidates = db.q(
            "SELECT uid FROM meetings WHERE chat_id=? AND status!='cancelled' ORDER BY end DESC LIMIT 2", m.chat_id,
        )
        if len(candidates) == 1:
            meeting_id = candidates[0]["uid"]
        else:
            return await m.reply_text("Укажите встречу: /followup M101 итоги встречи")
    if not text.strip():
        return await m.reply_text(f"Добавьте итоги: /followup {meeting_id} Решили… Поручения…")
    await process_followup(m, ctx.bot, meeting_id, text)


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
class ReplyRecorder:
    """Собирает ответы штатной команды, не скрывая её кнопки и параметры."""

    def __init__(self, message, from_user=None):
        self.message = message
        self.from_user = from_user or message.from_user
        self.replies = []

    def __getattr__(self, name):
        return getattr(self.message, name)

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


def terminal_handlers():
    # Ссылки разрешаются во время вызова, после загрузки всего модуля.
    return {
        "help": cmd_help, "tasks": cmd_tasks, "newtask": cmd_newtask, "task": cmd_task,
        "done": lambda u, c: cmd_set(u, c, "done"), "due": lambda u, c: cmd_set(u, c, "due"),
        "owner": lambda u, c: cmd_set(u, c, "owner"), "status": lambda u, c: cmd_set(u, c, "status"),
        "kind": lambda u, c: cmd_set(u, c, "kind"), "stream": lambda u, c: cmd_set(u, c, "stream"),
        "dept": lambda u, c: cmd_set(u, c, "dept"), "drop": lambda u, c: cmd_set(u, c, "drop"),
        "ok": lambda u, c: cmd_set(u, c, "ok"), "ideas": cmd_ideas, "idea": cmd_idea,
        "projects": cmd_projects, "project": cmd_project, "fields": cmd_fields, "newfield": cmd_newfield,
        "meetings": cmd_meetings, "meeting": cmd_meeting, "followup": cmd_followup, "voice": cmd_voice,
        "events": cmd_events, "event": cmd_event, "artifacts": cmd_artifacts, "artifact": cmd_artifact,
        "kb": cmd_kb, "checkin": cmd_checkin,
        "motivation": cmd_motivation, "sanction": cmd_sanction, "sanctions": cmd_sanctions,
        "metric": cmd_metric, "metrics": cmd_metrics, "activity": cmd_activity,
        "review": cmd_review, "coordinator": cmd_coordinator, "dashboard": cmd_dashboard, "history": cmd_history,
    }


def terminal_preflight(command, args):
    """Проверяет ссылки до выполнения цепочки, не дублируя прикладную логику."""
    first = args[0].upper() if args else ""
    if command in {"task", "done", "due", "owner", "status", "kind", "stream", "dept", "drop", "ok"}:
        if not re.fullmatch(r"T\d+", first) or not db.ops.get("task", first):
            return f"Задача {first or '—'} не найдена."
    elif command == "idea" and re.fullmatch(r"I\d+", first) and not db.ops.get("idea", first):
        return f"Идея {first} не найдена."
    elif command == "project" and first != "ADD" and not db.ops.get("project", first):
        return f"Проект {first or '—'} не найден."
    elif command == "meeting" and re.fullmatch(r"M\d+", first) and not db.ops.get("meeting", first):
        return f"Встреча {first} не найдена."
    elif command == "followup" and (not re.fullmatch(r"M\d+", first) or not db.ops.get("meeting", first)):
        return f"Встреча {first or '—'} не найдена."
    elif command == "voice" and first and (not re.fullmatch(r"M\d+", first) or not db.ops.get("meeting", first)):
        return f"Встреча {first} не найдена."
    elif command == "event" and len(args) >= 2 and args[0] in ("date", "status") and not db.ops.get("event", args[1].upper()):
        return f"Мероприятие {args[1].upper()} не найдено."
    elif command == "kb" and re.fullmatch(r"K\d+", first) and not db.ops.get("knowledge_item", first):
        return f"Материал {first} не найден."
    elif command == "checkin" and (not args or not canonical_section(args[0])):
        return "Неизвестный раздел /checkin. Доступны: speaker, kb, event, artifact, person."
    elif command == "motivation" and re.fullmatch(r"MO\d+", first) and not db.ops.get("motivation", first):
        return f"Материал мотивации {first} не найден."
    elif command == "sanction" and first != "ADD" and (not re.fullmatch(r"SN\d+", first) or not db.ops.get("sanction", first)):
        return f"Санкция {first or '—'} не найдена."
    elif command == "metric" and first != "ADD" and (not re.fullmatch(r"MT\d+", first) or not db.ops.get("metric", first)):
        return f"Метрика {first or '—'} не найдена."
    elif command == "history":
        try:
            entity, object_id = history_target(args)
        except (ValidationError, ValueError):
            return "Неизвестный объект истории."
        if not db.ops.get(entity, object_id):
            return f"Объект {object_id} не найден."
    if command == "tasks" and len(args) == 2:
        if args[0] != "dept" or args[1] not in DEPTS:
            return "Неизвестное направление. Используйте /fields."
    if command in {"ideas", "projects", "artifacts"} and args and args[0] not in DEPTS:
        return "Неизвестное направление. Используйте /fields."
    return None


def terminal_context():
    meetings = db.ops.list("meeting", limit=80)
    meeting_lines = [meeting_line(meeting) for meeting in meetings[:40]]
    return (
        f"Направления: {depts_str()}\nЛюди: {people_str()}\n"
        f"Проекты: {projects_str()}\nМероприятия: {events_str()}\n"
        f"Открытые задачи:\n{tasks_str(db.open_tasks()[:80]) or '—'}\n"
        f"Встречи:\n" + ("\n".join(meeting_lines) or "—")
    )[:24000]


def save_terminal_run(message, text, operations, status, error=None):
    route = json.dumps(operations, ensure_ascii=False)
    cursor = db.x(
        "INSERT INTO terminal_runs (chat_id,actor_id,original_text,route,status,error,created_at,finished_at) VALUES (?,?,?,?,?,?,?,?)",
        message.chat_id, message.from_user.id, text, route, status, error, now_iso(), now_iso(),
    )
    return cursor.lastrowid


def terminal_error_reply(text):
    return text.startswith((
        "Нет так", "Встреча не найдена", "Встреча отменена:", "Объект не найден", "Не понял",
        "Формат", "Укажите", "Добавьте", "Нужно", "Такое", "Такой", "Не удалось", "Некоррект", "Не знаю",
        "Неизвестный раздел", "Материал не найден", "Материал мотивации не найден", "Заполните поле", "Поле «",
        "Санкция не найдена", "Метрика не найдена", "Участник не найден", "Чат не найден", "Период:",
        "Изменение:", "Тип мотивации:", "Yandex SpeechKit", "SpeechKit", "Запись длиннее", "Аудиофайл",
        "Сначала ответьте /voice", "Ответьте /voice", "Расшифровка сохранена",
        "Пример", "Департаменты:", "Номер предложения", "Задача уже изменена",
    ))


async def run_terminal_operations(message, ctx, operations):
    completed = 0
    for index, operation in enumerate(operations):
        command, args = operation["command"], operation["args"]
        route = operation_text(operation)
        error = terminal_preflight(command, args)
        replies = []
        if not error:
            recorder = ReplyRecorder(message)
            try:
                await terminal_handlers()[command](
                    SimpleNamespace(effective_message=recorder), SimpleNamespace(args=args, bot=ctx.bot),
                )
                replies = recorder.replies
                if replies and terminal_error_reply(replies[-1][0]):
                    error = replies[-1][0].split("\n", 1)[0]
            except Exception as exc:
                log.exception("Terminal operation failed: %s", route)
                error = str(exc)[:300] or exc.__class__.__name__
        if error:
            body = f"Остановлено на {route}: {error}\nВыполнено операций перед ошибкой: {completed}. Следующие операции не выполнялись."
            if replies:
                await message.reply_text(f"Маршрут: {route}\n\n{replies[-1][0]}"[:4000], **replies[-1][1])
            await message.reply_text(body)
            return "partial" if completed else "failed", error
        completed += 1
        if not replies:
            replies = [("Готово.", {})]
        for text, kwargs in replies:
            await message.reply_text(f"Маршрут: {route}\n\n{text}"[:4000], **kwargs)
    return "done", None


async def cmd_terminal(update: Update, ctx):
    message = update.effective_message
    replied = message.reply_to_message
    text = " ".join(ctx.args) or ((replied.text or replied.caption or "") if replied else "")
    if replied and (getattr(replied, "voice", None) or getattr(replied, "audio", None)):
        transcription = get_transcription(db, replied.chat_id, replied.message_id)
        if not transcription:
            return await message.reply_text(
                "Сначала ответьте /voice на это голосовое. После сохранения расшифровки /terminal сможет использовать её текст."
            )
        text = " ".join(ctx.args) or transcription["text"]
    text = text.strip()
    if not text:
        return await message.reply_text(
            "Напишите запрос после /terminal или /t, например:\n"
            "• /terminal пришли актуальные задачи по ивенту\n"
            "• /t перенеси T12 на 20 декабря и назначь @ivan\n"
            "Можно также ответить /terminal на сообщение. Это продуктовый маршрутизатор, не системный shell.",
            reply_markup=menu_home_keyboard(),
        )
    if forbidden(text):
        error = "Запросы системного shell, файлов, секретов и произвольного кода не выполняются. Используйте продуктовые команды /help."
        save_terminal_run(message, "[запрос со служебными данными скрыт]", [], "rejected", error)
        return await message.reply_text(error)
    operations = fallback_plan(text, DEPTS)
    clarification = None
    if not operations:
        try:
            plan = await llm.terminal(text=text, context=terminal_context())
            operations = validate_plan(plan)
            clarification = plan.get("clarification")
        except (TerminalError, ValueError, TypeError) as exc:
            save_terminal_run(message, text, [], "rejected", str(exc))
            return await message.reply_text(f"Не удалось безопасно разобрать запрос: {exc}")
        except Exception as exc:
            log.exception("Terminal LLM failed: %s", exc)
            save_terminal_run(message, text, [], "failed", "Маршрутизатор временно недоступен")
            return await message.reply_text("Маршрутизатор временно недоступен. Повторите позже или используйте команду из /help.")
    if not operations:
        clarification = clarification or "Не понял, какую продуктовую операцию выполнить. Уточните объект и действие или откройте /help."
        save_terminal_run(message, text, [], "clarification", clarification)
        return await message.reply_text(str(clarification))
    status, error = await run_terminal_operations(message, ctx, operations)
    save_terminal_run(message, text, operations, status, error)


HELP_TEXT = (
    "Свободный ввод: /terminal запрос или коротко /t запрос. Например: /t пришли актуальные задачи по ивенту.\n"
    "Кнопки: /menu — главное меню; /start открывает тот же экран.\n\n"
    "Задачи: /newtask, /task T12 перенеси на 20.12 и назначь @ivan, "
    "/tasks [my|heads|overdue|all|dept event], /done, /due, /owner, /status, /kind, /stream, /dept, /drop, /ok\n"
    "Идеи и проекты: /idea, /ideas [event], /project add, /project P2 активен, /projects [event]\n"
    "Направления: /newfield Название [код], /fields\n"
    "Встречи: /meeting Планёрка 15.12 18:00 @ivan @anna, /meetings [open|overdue|all], /followup M101 итоги\n"
    "Итоги: /planerka [M101] в ответ на сообщение; /voice [M101] в ответ на голосовое до 4 часов и 20 МБ\n"
    "Мероприятия: /events, /event add Название 20.12 [open|partner|forum|zk|trip]\n"
    "Знания: /kb [запрос], /kb K101 [archive|active], /checkin kb Категория | Вопрос | Ответ | Источник\n"
    "Внесение: /checkin speaker Имя | Тема | Источник; также event, artifact; person — через дашборд\n"
    "Материалы: /artifact ссылка название [dept], /artifacts [dept]\n"
    "Мотивация: /motivation [тег], /motivation add quote | Автор | Текст | теги, /motivation list\n"
    "Санкции: /sanction add @ivan Основание | Мера | Комментарий | Доказательство, /sanction SN… закрыть, /sanctions [active|all]\n"
    "Метрики: /metrics, /metric add Название | Значение | Единица | Период | Источник | ссылки, /metric MT… значение …\n"
    "Активность: /activity [чат|код направления] [day|week|month|all] — аналитика, не KPI\n"
    "История и проверка: /history T12, /review, /apply S1, /reject S1\n"
    "Координация и настройка: /coordinator, /report, /approve 2027-01, /kr, /bind, /role, /dashboard\n"
    "Все команды доступны всем участникам. Отмена требует подтверждения кнопкой."
)


def menu_keyboard(rows):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=data) for label, data in row] for row in rows
    ])


def menu_home_keyboard():
    return menu_keyboard([
        [("Терминал", "menu:ask:terminal"), ("Задачи", "menu:cat:tasks")],
        [("Идеи и проекты", "menu:cat:ideas"), ("Встречи", "menu:cat:meetings")],
        [("Мероприятия", "menu:cat:events"), ("Материалы", "menu:cat:materials")],
        [("Координатор", "menu:cat:coordinator"), ("Метрики", "menu:cat:metrics")],
        [("Ещё", "menu:cat:more")],
        [("Дашборд", "menu:read:dashboard")],
    ])


def menu_nav(back=None):
    row = []
    if back:
        row.append(("← Назад", back))
    row.append(("Главное меню", "menu:home"))
    return menu_keyboard([row])


async def cmd_menu(update: Update, ctx):
    await update.effective_message.reply_text(
        "Главное меню «Большого Льва». Выберите раздел или напишите запрос через «Терминал».",
        reply_markup=menu_home_keyboard(),
    )


async def cmd_help(update: Update, ctx):
    await update.effective_message.reply_text(HELP_TEXT, reply_markup=menu_home_keyboard())


MENU_PENDING = {}
MENU_PAGE_SIZE = 8
MENU_PROMPTS = {
    "terminal": ("Введите запрос свободным текстом. Например: «пришли актуальные задачи по ивенту».", []),
    "newtask": ("Опишите новую задачу: что сделать, @исполнитель, срок и #направление.", []),
    "idea": ("Напишите текст идеи и при необходимости #направление.", []),
    "project": ("Напишите название проекта, #направление, срок и @ответственный.", ["add"]),
    "meeting": ("Укажите встречу: название, дату, время и @участников.", []),
    "followup": ("Внесите итоги в формате: M101 Решили… Поручили…", []),
    "event": ("Укажите название мероприятия, дату и тип: open, partner, forum, zk или trip.", ["add"]),
    "artifact": ("Отправьте ссылку, название материала и при необходимости код направления.", []),
    "checkin": ("Укажите раздел и данные: kb Категория | Вопрос | Ответ | Источник или speaker Имя | Тема | Источник. Также доступны event и artifact.", []),
    "newfield": ("Напишите название нового направления и необязательный код латиницей.", []),
    "motivation_add": ("Добавьте готовый материал: quote | Автор | Текст | теги. Для кружка используйте /motivation add video_note | Автор | file_id.", ["add"]),
    "sanction_add": ("Укажите: @участник Основание | Мера | Комментарий | Доказательство. Активность чатов не используется автоматически.", ["add"]),
    "metric_add": ("Укажите: Название | Значение | Единица | Период | Источник | https://…", ["add"]),
}


def menu_category(category):
    categories = {
        "tasks": ("Задачи", [
            [("Мои задачи", "menu:tasks:my:0"), ("Все задачи", "menu:tasks:all:0")],
            [("Просроченные", "menu:tasks:overdue:0"), ("Доска руководства", "menu:tasks:heads:0")],
            [("Новая задача", "menu:ask:newtask")],
        ]),
        "ideas": ("Идеи и проекты", [
            [("Доска идей", "menu:list:ideas:0"), ("Активные проекты", "menu:list:projects:0")],
            [("Добавить идею", "menu:ask:idea"), ("Новый проект", "menu:ask:project")],
        ]),
        "meetings": ("Встречи", [
            [("Ближайшие", "menu:list:meetings:0"), ("Без закрытых итогов", "menu:read:meetings_open")],
            [("Создать встречу", "menu:ask:meeting"), ("Внести итоги", "menu:ask:followup")],
            [("Разобрать голосовое", "menu:read:voice_hint")],
        ]),
        "events": ("Мероприятия", [
            [("Список и подготовка", "menu:list:events:0")],
            [("Новое мероприятие", "menu:ask:event")],
        ]),
        "materials": ("Знания, материалы и направления", [
            [("База знаний", "menu:list:kb:0"), ("Добавить через /checkin", "menu:ask:checkin")],
            [("Артефакты", "menu:list:artifacts:0"), ("Добавить артефакт", "menu:ask:artifact")],
            [("Направления", "menu:list:fields:0"), ("Новое направление", "menu:ask:newfield")],
        ]),
        "coordinator": ("Координатор", [
            [("Панель координатора", "menu:read:coordinator")],
            [("Предложения на проверке", "menu:read:review")],
        ]),
        "metrics": ("Метрики и активность", [
            [("Сверить приборы", "menu:read:metrics"), ("Активность чатов", "menu:read:activity")],
            [("Добавить метрику", "menu:ask:metric_add")],
        ]),
        "more": ("Ещё", [
            [("Мотивация", "menu:read:motivation"), ("Добавить мотивацию", "menu:ask:motivation_add")],
            [("Активные санкции", "menu:read:sanctions"), ("Внести санкцию", "menu:ask:sanction_add")],
            [("Справка по командам", "menu:read:help"), ("Пользователи", "menu:read:users")],
            [("История объекта", "menu:read:history_hint"), ("Дашборд", "menu:read:dashboard")],
        ]),
    }
    if category not in categories:
        return None
    title, rows = categories[category]
    rows = rows + [[("Главное меню", "menu:home")]]
    return title + ". Выберите действие:", menu_keyboard(rows)


def menu_page_nav(prefix, page, total, back):
    pages = max(1, (total + MENU_PAGE_SIZE - 1) // MENU_PAGE_SIZE)
    row = []
    if page > 0:
        row.append(("←", f"{prefix}:{page - 1}"))
    if page + 1 < pages:
        row.append(("→", f"{prefix}:{page + 1}"))
    rows = [row] if row else []
    rows.append([("Назад", back), ("Главное меню", "menu:home")])
    return menu_keyboard(rows)


def menu_task_rows(filter_value, user_id):
    if filter_value == "my":
        return db.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND owner_user_id=? ORDER BY due", user_id)
    if filter_value == "heads":
        return db.open_tasks(board="heads")
    if filter_value == "overdue":
        return [task for task in db.open_tasks() if task.get("due") and task["due"] < today().isoformat()]
    return db.open_tasks()


def menu_task_text(task, notice=None):
    lines = [
        f'{task["id"]} · {task["title"]}',
        f'Статус: {STATUS_RU.get(task["status"], task["status"])}',
        f'Ответственный: {task.get("owner") or "не назначен"}',
        f'Срок: {fmt_date(task.get("due"))}',
        f'Направление: {DEPTS.get(task.get("dept"), "не выбрано")}',
        f'Тип: {KINDS.get(task.get("kind"), task.get("kind"))}',
    ]
    if task.get("project_id"):
        lines.append("Проект: " + task["project_id"])
    if notice:
        lines.insert(0, notice)
    lines.append("Выберите новый статус или вернитесь к списку:")
    return "\n".join(lines)


def menu_task_markup(task, filter_value, page):
    statuses = [("backlog", "Бэклог"), ("todo", "К работе"), ("doing", "В работе"),
                ("review", "На проверке"), ("done", "Готово")]
    rows = []
    for index in range(0, len(statuses), 2):
        row = []
        for status, label in statuses[index:index + 2]:
            if status != task["status"]:
                row.append((label, f'menu:status:{task["id"]}:{task["version"]}:{status}:{filter_value}:{page}'))
        if row:
            rows.append(row)
    rows.append([("← К списку", f"menu:tasks:{filter_value}:{page}"), ("Главное меню", "menu:home")])
    return menu_keyboard(rows)


async def menu_show_task(query, task_id, filter_value, page, notice=None):
    task = db.ops.get("task", task_id)
    if not task:
        return await query.edit_message_text("Задача не найдена.", reply_markup=menu_nav("menu:cat:tasks"))
    await query.edit_message_text(
        menu_task_text(task, notice), reply_markup=menu_task_markup(task, filter_value, page),
    )


async def menu_tasks(query, filter_value, page):
    rows = menu_task_rows(filter_value, query.from_user.id)
    start = page * MENU_PAGE_SIZE
    current = rows[start:start + MENU_PAGE_SIZE]
    labels = {"my": "Мои задачи", "heads": "Доска руководства", "overdue": "Просроченные", "all": "Все открытые задачи"}
    text = f'{labels.get(filter_value, "Задачи")} · {len(rows)}'
    if current:
        text += "\nНажмите на задачу, чтобы открыть карточку и изменить статус."
    else:
        text += "\nЗдесь пока пусто."
    buttons = [[(f'{task["id"]} · {task["title"][:48]}', f'menu:task:{task["id"]}:{filter_value}:{page}')] for task in current]
    navigation = menu_page_nav(f"menu:tasks:{filter_value}", page, len(rows), "menu:cat:tasks").inline_keyboard
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons + list(navigation)))


def menu_generic_list(kind):
    if kind == "ideas":
        return "Доска идей", [idea_line(item) for item in db.ops.list("idea", limit=100)]
    if kind == "projects":
        rows = [item for item in db.ops.list("project", limit=100) if item["status"] not in ("done", "cancelled")]
        return "Активные проекты", [project_line(item) for item in rows]
    if kind == "meetings":
        meeting_service.sync(mark_reminders=False)
        now = datetime.now(TZ)
        rows = [item for item in db.ops.list("meeting", limit=100)
                if item["status"] == "planned" and item.get("start") and datetime.fromisoformat(item["start"]).astimezone(TZ) >= now]
        return "Ближайшие встречи", [meeting_line(item) for item in rows]
    if kind == "events":
        rows = db.q("SELECT * FROM events WHERE status!='cancelled' ORDER BY COALESCE(date,month||'-28','9999')")
        lines = []
        for event in rows:
            prep = db.q("SELECT status FROM tasks WHERE event_id=? AND status!='cancelled'", event["id"])
            done = sum(1 for task in prep if task["status"] == "done")
            lines.append(f'{event["id"]} · {event["title"]} — {fmt_date(event["date"]) if event["date"] else event["month"] or "дата не задана"} · подготовка {done}/{len(prep)}')
        return "Мероприятия", lines
    if kind == "kb":
        rows = [item for item in db.ops.list("knowledge_item", limit=100) if item.get("state") == "active"]
        rows.reverse()
        return "База знаний", [knowledge_line(item) for item in rows]
    if kind == "artifacts":
        rows = db.q("SELECT * FROM artifacts ORDER BY added_at DESC LIMIT 100")
        return "Артефакты", [f'{item["kind"]}: {item["title"]} — {item["url"]}' for item in rows]
    if kind == "fields":
        rows = db.ops.list("direction", limit=100)
        return "Направления", [f'{item["code"]} · {item["name"]}' + (" · архив" if item["state"] == "archive" else "") for item in rows]
    return None


async def menu_list(query, kind, page):
    result = menu_generic_list(kind)
    if not result:
        return await query.edit_message_text("Раздел не найден.", reply_markup=menu_home_keyboard())
    title, lines = result
    start = page * MENU_PAGE_SIZE
    current = lines[start:start + MENU_PAGE_SIZE]
    text = f"{title} · {len(lines)}\n\n" + ("\n".join(current) or "Пока пусто.")
    back = "menu:cat:materials" if kind in ("artifacts", "fields", "kb") else ("menu:cat:events" if kind == "events" else "menu:cat:ideas")
    if kind == "meetings":
        back = "menu:cat:meetings"
    await query.edit_message_text(
        text[:4000], reply_markup=menu_page_nav(f"menu:list:{kind}", page, len(lines), back),
    )


async def menu_read(query, ctx, action):
    command = {"meetings_open": "meetings", "history_hint": "help"}.get(action, action)
    if action == "users":
        text = "Карточки участников редактируются в дашборде, вкладка «Пользователи». Там можно указать email, роль, направления, контакты и примечания. Отдельной команды /email нет."
        return await query.edit_message_text(text, reply_markup=menu_nav("menu:cat:more"))
    if action == "history_hint":
        text = "Чтобы посмотреть историю, отправьте /history T12, /history I4, /history P2 или /history field event."
        return await query.edit_message_text(text, reply_markup=menu_nav("menu:cat:more"))
    if action == "voice_hint":
        text = ("Ответьте /voice на голосовое OggOpus до 4 часов и 20 МБ. Длинная запись обрабатывается в фоне, "
                "полный текст придёт TXT-файлом. Бот сохранит расшифровку и разберёт итоги и задачи. "
                "Для конкретной встречи используйте /voice M101. Затем можно ответить /terminal на то же голосовое: "
                "сохранённый текст будет использован без повторного распознавания.")
        return await query.edit_message_text(text, reply_markup=menu_nav("menu:cat:meetings"))
    args = ["open"] if action == "meetings_open" else []
    recorder = ReplyRecorder(query.message, from_user=query.from_user)
    await terminal_handlers()[command](
        SimpleNamespace(effective_message=recorder), SimpleNamespace(args=args, bot=ctx.bot),
    )
    text = "\n\n".join(item[0] for item in recorder.replies) or "Пока пусто."
    if action == "meetings_open":
        back = "menu:cat:meetings"
    elif action in ("coordinator", "review"):
        back = "menu:cat:coordinator"
    elif action in ("metrics", "activity"):
        back = "menu:cat:metrics"
    else:
        back = "menu:cat:more"
    await query.edit_message_text(text[:4000], reply_markup=menu_nav(back), disable_web_page_preview=True)


async def handle_menu(update: Update, ctx):
    query = update.callback_query
    data = query.data or ""
    await query.answer()
    if data == "menu:home":
        MENU_PENDING.pop((query.message.chat_id, query.from_user.id), None)
        return await query.edit_message_text(
            "Главное меню «Большого Льва». Выберите раздел или напишите запрос через «Терминал».",
            reply_markup=menu_home_keyboard(),
        )
    if data == "menu:cancel":
        MENU_PENDING.pop((query.message.chat_id, query.from_user.id), None)
        return await query.edit_message_text("Ввод отменён.", reply_markup=menu_home_keyboard())
    parts = data.split(":")
    if len(parts) == 3 and parts[1] == "cat":
        result = menu_category(parts[2])
        if result:
            return await query.edit_message_text(result[0], reply_markup=result[1])
    if len(parts) == 3 and parts[1] == "ask" and parts[2] in MENU_PROMPTS:
        action = parts[2]
        MENU_PENDING[(query.message.chat_id, query.from_user.id)] = action
        prompt = MENU_PROMPTS[action][0] + "\nСледующее сообщение будет обработано как это действие. Кнопка «Отмена» очищает ввод."
        return await query.edit_message_text(prompt, reply_markup=menu_keyboard([[("Отмена", "menu:cancel"), ("Главное меню", "menu:home")]]))
    if len(parts) == 4 and parts[1] == "tasks":
        return await menu_tasks(query, parts[2], max(0, int(parts[3])))
    if len(parts) == 5 and parts[1] == "task":
        return await menu_show_task(query, parts[2].upper(), parts[3], max(0, int(parts[4])))
    if len(parts) == 7 and parts[1] == "status":
        task_id, version, status = parts[2].upper(), int(parts[3]), parts[4]
        task = db.ops.get("task", task_id)
        if not task:
            return await query.edit_message_text("Задача не найдена.", reply_markup=menu_nav("menu:cat:tasks"))
        if task["version"] != version:
            return await menu_show_task(query, task_id, parts[5], int(parts[6]), "Карточка уже изменена. Показано актуальное состояние; повторите действие при необходимости.")
        if status not in STATUS_RU or status == "cancelled":
            return await menu_show_task(query, task_id, parts[5], int(parts[6]), "Этот статус недоступен кнопкой. Для отмены используйте /drop с подтверждением.")
        if status != task["status"]:
            try:
                db.update_task(task_id, actor_id=query.from_user.id, source="menu:status", expected_version=version, status=status)
            except ConflictError:
                return await menu_show_task(query, task_id, parts[5], int(parts[6]), "Карточка уже изменена. Повторите действие с актуальной версии.")
            if status == "done":
                spawn_next_recurring(task_id, actor_id=query.from_user.id)
            await refresh_dashboard()
        return await menu_show_task(query, task_id, parts[5], int(parts[6]), "Статус обновлён.")
    if len(parts) == 4 and parts[1] == "list":
        return await menu_list(query, parts[2], max(0, int(parts[3])))
    if len(parts) == 3 and parts[1] == "read":
        return await menu_read(query, ctx, parts[2])
    return await query.edit_message_text("Эта кнопка устарела. Откройте главное меню.", reply_markup=menu_home_keyboard())


async def handle_menu_text(message, ctx):
    action = MENU_PENDING.get((message.chat_id, message.from_user.id))
    if not action or not message.text:
        return False
    if message.text.strip().casefold() in ("отмена", "cancel"):
        MENU_PENDING.pop((message.chat_id, message.from_user.id), None)
        await message.reply_text("Ввод отменён.", reply_markup=menu_home_keyboard())
        return True
    MENU_PENDING.pop((message.chat_id, message.from_user.id), None)
    args = MENU_PROMPTS[action][1] + message.text.split()
    if action == "terminal":
        await cmd_terminal(SimpleNamespace(effective_message=message), SimpleNamespace(args=args, bot=ctx.bot))
    else:
        handler_action = {
            "motivation_add": "motivation", "sanction_add": "sanction", "metric_add": "metric",
        }.get(action, action)
        await terminal_handlers()[handler_action](
            SimpleNamespace(effective_message=message), SimpleNamespace(args=args, bot=ctx.bot),
        )
    return True


async def on_private_message(update: Update, ctx):
    if await handle_menu_text(update.effective_message, ctx):
        return
    await update.effective_message.reply_text(
        "Для свободного запроса используйте /terminal или выберите действие в меню.",
        reply_markup=menu_home_keyboard(),
    )


async def cmd_bind(update: Update, ctx):
    """/bind heads | leads | team <dept> | dept_heads <dept> | focus <dept|название>"""
    m = update.effective_message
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
    if len(ctx.args) < 2:
        return await m.reply_text("Формат: /role @username lead <dept> | head | member <dept>")
    p = person_by_handle(ctx.args[0])
    if not p:
        return await m.reply_text("Не знаю этого человека: пусть напишет что-нибудь в любом рабочем чате.")
    dept = ctx.args[2] if len(ctx.args) > 2 else p["dept"]
    db.ops.update("person", p["user_id"], {"role": ctx.args[1], "dept": dept}, actor_id=m.from_user.id, source="command")
    await m.reply_text(f'{ctx.args[0]}: {ctx.args[1]} · {DEPTS.get(dept, "—")}')
    await refresh_dashboard()


# ---------- направления, идеи и проекты ----------
async def cmd_newfield(update: Update, ctx):
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text("Формат: /newfield Название направления [код]")
    supplied_code = ctx.args[-1] if len(ctx.args) > 1 and re.fullmatch(r"[a-z][a-z0-9_-]{1,39}", ctx.args[-1]) else None
    name = " ".join(ctx.args[:-1] if supplied_code else ctx.args).strip()
    code = supplied_code or slugify(name)
    if not name or not code:
        return await m.reply_text("Нужно понятное название и код латиницей, например: /newfield Стратегические партнёрства strategy")
    existing = db.ops.get("direction", code) or db.one("SELECT * FROM directions WHERE lower(name)=lower(?)", name)
    if existing:
        return await m.reply_text(f'Такое направление уже есть: {existing["code"]} · {existing["name"]}. Уточните название или код.')
    direction = db.ops.create("direction", {"code": code, "name": name}, actor_id=m.from_user.id, source="command:newfield")
    DEPTS[code] = name
    await m.reply_text(f'Направление создано: {direction["code"]} · {direction["name"]}.')
    await refresh_dashboard()


async def cmd_fields(update: Update, ctx):
    rows = db.ops.list("direction", limit=100)
    lines = [f'{d["code"]} · {d["name"]}' + (" · архив" if d["state"] == "archive" else "") for d in rows]
    await update.effective_message.reply_text("\n".join(lines) or "Направлений пока нет.")


def idea_line(idea):
    links = ", ".join(idea.get(key) for key in ("project_id", "task_id", "event_id") if idea.get(key))
    return (f'{idea["id"]} · {idea["text"]} — {IDEA_STATUS_RU.get(idea["status"], idea["status"])}'
            f' · {DEPTS.get(idea.get("dept"), "без направления")}' + (f' · {links}' if links else ""))


async def cmd_idea(update: Update, ctx):
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text("Формат: /idea Текст идеи #event · изменение: /idea I4 статус обсуждается")
    first = ctx.args[0].upper()
    if not re.fullmatch(r"I\d+", first):
        parsed = parse_new_text(" ".join(ctx.args), DEPTS, parse_date)
        if not parsed["title"]:
            return await m.reply_text("Добавьте текст идеи.")
        idea = db.ops.create("idea", {
            "text": parsed["title"], "dept": parsed["dept"] or chat_info(m.chat_id).get("dept"),
        }, actor_id=m.from_user.id, source="command:idea")
        await m.reply_text("Идея записана:\n" + idea_line(idea))
        await refresh_dashboard()
        return

    idea = db.ops.get("idea", first)
    if not idea:
        return await m.reply_text("Нет такой идеи.")
    text = " ".join(ctx.args[1:])
    changes = parse_idea_change(text, DEPTS)
    if not changes:
        return await m.reply_text("Не понял изменение. Примеры: /idea I4 обсуждается · /idea I4 в реализацию · /idea I4 проект P2")
    for field, entity in (("project_id", "project"), ("task_id", "task"), ("event_id", "event")):
        if changes.get(field) and not db.ops.get(entity, changes[field]):
            return await m.reply_text(f'Объект {changes[field]} не найден.')
    created_project = None
    if changes.get("status") == "implementing" and not any(idea.get(key) for key in ("project_id", "task_id")) and not changes.get("project_id") and not changes.get("task_id"):
        created_project = db.ops.create("project", {
            "title": idea["text"], "dept": changes.get("dept") or idea.get("dept"), "status": "active",
        }, actor_id=m.from_user.id, source="command:idea")
        changes["project_id"] = created_project["id"]
    updated = db.ops.update(
        "idea", first, changes, actor_id=m.from_user.id, source="command:idea", expected_version=idea["version"],
    )
    suffix = f' Создан проект {created_project["id"]}.' if created_project else ""
    await m.reply_text("Идея обновлена:\n" + idea_line(updated) + suffix)
    await refresh_dashboard()


async def cmd_ideas(update: Update, ctx):
    m = update.effective_message
    dept = ctx.args[0] if ctx.args and ctx.args[0] in DEPTS else chat_info(m.chat_id).get("dept")
    rows = db.ops.list("idea", limit=100, **({"dept": dept} if dept else {}))
    await m.reply_text("\n".join(idea_line(i) for i in rows[:40]) or "Идей пока нет.")


def project_line(project):
    health = HEALTH_RU[project_health(project, today())]
    return (f'{health} {project["id"]} · {project["title"]} — {PROJECT_STATUS_RU.get(project["status"], project["status"])}'
            f' · {DEPTS.get(project.get("dept"), "без направления")} · {project.get("owner") or "без ответственного"}'
            f' · {fmt_date(project.get("due"))}')


async def cmd_project(update: Update, ctx):
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text("Формат: /project add Название #event до 20.12 @ivan · изменение: /project P2 статус активен")
    if ctx.args[0].lower() == "add":
        parsed = parse_new_text(" ".join(ctx.args[1:]), DEPTS, parse_date)
        if not parsed["title"]:
            return await m.reply_text("Добавьте название проекта.")
        person = person_by_handle(parsed["owner"])
        project = db.ops.create("project", {
            "title": parsed["title"], "dept": parsed["dept"] or chat_info(m.chat_id).get("dept"),
            "due": parsed["due"], "owner": parsed["owner"], "owner_user_id": (person or {}).get("user_id"),
        }, actor_id=m.from_user.id, source="command:project")
        await m.reply_text("Проект создан:\n" + project_line(project))
        await refresh_dashboard()
        return

    pid = ctx.args[0].upper()
    project = db.ops.get("project", pid)
    if not project:
        return await m.reply_text("Нет такого проекта.")
    changes = parse_project_change(" ".join(ctx.args[1:]), DEPTS, parse_date)
    if not changes:
        return await m.reply_text("Не понял изменение. Примеры: /project P2 активен · /project P2 до 01.04 @ivan · /project P2 на паузе")
    if "owner" in changes:
        person = person_by_handle(changes["owner"])
        changes["owner_user_id"] = (person or {}).get("user_id")
    if changes.get("status") == "cancelled":
        return await request_confirmation(m, "project_update", "project", pid, changes, project["version"], f'Отменить проект {pid} «{project["title"]}»?')
    updated = db.ops.update(
        "project", pid, changes, actor_id=m.from_user.id, source="command:project", expected_version=project["version"],
    )
    await m.reply_text("Проект обновлён:\n" + project_line(updated))
    await refresh_dashboard()


async def cmd_projects(update: Update, ctx):
    m = update.effective_message
    dept = ctx.args[0] if ctx.args and ctx.args[0] in DEPTS else chat_info(m.chat_id).get("dept")
    rows = db.ops.list("project", limit=100, **({"dept": dept} if dept else {}))
    rows = [p for p in rows if p["status"] not in ("done", "cancelled")]
    await m.reply_text("\n".join(project_line(p) for p in rows[:40]) or "Активных проектов нет.")


async def cmd_tasks(update: Update, ctx):
    m = update.effective_message
    info = chat_info(m.chat_id)
    arg = ctx.args[0] if ctx.args else ""
    if ctx.args[:1] == ["dept"] and len(ctx.args) == 2:
        arg = ctx.args[1]
    if arg == "my" or (not arg and m.chat.type == ChatType.PRIVATE):
        ts = db.q("SELECT * FROM tasks WHERE status NOT IN ('done','cancelled') AND owner_user_id=? ORDER BY due", m.from_user.id)
    elif arg == "heads" or (info["kind"] == "heads" and not arg):
        ts = db.open_tasks(board="heads")
    elif arg == "all":
        ts = db.open_tasks()
    else:
        ts = db.open_tasks(arg if arg in DEPTS else info.get("dept"))
    if arg == "overdue":
        ts = [task for task in db.open_tasks() if task.get("due") and task["due"] < today().isoformat()]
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
    if field == "drop":
        return await request_confirmation(m, "task_update", "task", tid, {"status": "cancelled"}, t["version"], f'Отменить задачу {tid} «{t["title"]}»?')

    def save(**fields):
        return db.update_task(tid, actor_id=m.from_user.id, source=f"command:{field}", expected_version=t["version"], **fields)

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
        if arg == "cancelled":
            return await request_confirmation(m, "task_update", "task", tid, {"status": "cancelled"}, t["version"], f'Отменить задачу {tid} «{t["title"]}»?')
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


async def cmd_task(update: Update, ctx):
    """/task T12 перенеси на 20.12 и назначь @ivan"""
    m = update.effective_message
    if len(ctx.args) < 2:
        return await m.reply_text("Формат: /task T12 перенеси на 20.12 и назначь @ivan")
    tid = ctx.args[0].upper()
    task = db.ops.get("task", tid)
    if not task:
        return await m.reply_text("Нет такой задачи.")
    changes = parse_task_change(" ".join(ctx.args[1:]), DEPTS, parse_date)
    if not changes:
        return await m.reply_text("Не понял изменение. Можно менять статус, срок, исполнителя, направление, тип, поток и проект.")
    if "owner" in changes:
        person = person_by_handle(changes["owner"])
        changes["owner_user_id"] = (person or {}).get("user_id")
    if changes.get("kind") == "recurring" and not task.get("recurring"):
        changes["recurring"] = "weekly"
    if changes.get("status") == "cancelled":
        return await request_confirmation(m, "task_update", "task", tid, changes, task["version"], f'Отменить задачу {tid} «{task["title"]}»?')
    try:
        db.update_task(tid, actor_id=m.from_user.id, source="command:task", expected_version=task["version"], **changes)
    except ConflictError:
        return await m.reply_text("Задача уже изменена другим участником. Откройте её заново и повторите изменение.")
    if changes.get("status") == "done":
        spawn_next_recurring(tid, actor_id=m.from_user.id)
    updated = db.ops.get("task", tid)
    await m.reply_text(f'{tid} обновлена: {updated["title"]}\nСтатус: {STATUS_RU[updated["status"]]} · {updated["owner"] or "без ответственного"} · {fmt_date(updated["due"])}')
    await refresh_dashboard()


# ---------- подтверждения опасных действий ----------
async def request_confirmation(m, action, object_type, object_id, payload, expected_version, prompt):
    token = uuid.uuid4().hex[:16]
    db.x(
        """INSERT INTO confirmations
           (token,action,object_type,object_id,payload,expected_version,initiator_id,created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        token, action, object_type, str(object_id), json.dumps(payload, ensure_ascii=False), expected_version, m.from_user.id, now_iso(),
    )
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Подтвердить", callback_data=f"confirm:{token}:yes"),
        InlineKeyboardButton("Не выполнять", callback_data=f"confirm:{token}:no"),
    ]])
    await m.reply_text(prompt, reply_markup=keyboard)


async def handle_confirmation(update: Update, ctx):
    query = update.callback_query
    try:
        _, token, decision = query.data.split(":", 2)
    except (ValueError, AttributeError):
        return await query.answer("Некорректная кнопка.", show_alert=True)
    pending = db.one("SELECT * FROM confirmations WHERE token=? AND state='open'", token)
    if not pending:
        return await query.answer("Эта кнопка уже использована или устарела.", show_alert=True)
    if query.from_user.id != pending["initiator_id"]:
        return await query.answer("Подтвердить действие может только тот, кто его запросил.", show_alert=True)
    if decision == "no":
        db.x("UPDATE confirmations SET state='cancelled' WHERE token=?", token)
        await query.answer()
        return await query.edit_message_text("Действие не выполнено, объект не изменён.")
    if decision != "yes":
        return await query.answer("Некорректное действие.", show_alert=True)

    entity = pending["object_type"]
    object_id = pending["object_id"]
    current = db.ops.get(entity, object_id)
    if not current:
        db.x("UPDATE confirmations SET state='stale' WHERE token=?", token)
        await query.answer()
        return await query.edit_message_text("Объект больше не существует. Действие не выполнено.")
    if current["version"] != pending["expected_version"]:
        db.x("UPDATE confirmations SET state='stale' WHERE token=?", token)
        await query.answer()
        return await query.edit_message_text(
            f'Объект уже изменён: актуальная версия {current["version"]}. Проверьте его и повторите команду.'
        )
    if pending["action"] == "meeting_cancel":
        try:
            updated, cancel_results = await meeting_service.cancel(object_id, actor_id=query.from_user.id)
        except Exception as exc:
            await query.answer("Отмена не выполнена", show_alert=True)
            return await query.edit_message_text(f"Не удалось отменить событие в календаре: {exc}. Повторите после восстановления доступа.")
        db.x("UPDATE confirmations SET state='done' WHERE token=?", token)
        failed = [item for item in cancel_results if item.get("state") != "sent"]
        await query.answer("Встреча отменена")
        text = f'Встреча {object_id} отменена, событие удалено из календаря.'
        if failed:
            text += " Не всем участникам удалось отправить письмо об отмене: " + ", ".join(item["handle"] for item in failed)
        await query.edit_message_text(text)
        await refresh_dashboard()
        return
    try:
        updated = db.ops.update(
            entity, object_id, json.loads(pending["payload"]), actor_id=query.from_user.id,
            source=f'confirm:{pending["action"]}', expected_version=pending["expected_version"],
        )
    except ConflictError:
        db.x("UPDATE confirmations SET state='stale' WHERE token=?", token)
        await query.answer()
        return await query.edit_message_text("Версия объекта изменилась. Действие не выполнено.")
    db.x("UPDATE confirmations SET state='done' WHERE token=?", token)
    await query.answer("Готово")
    title = updated.get("title") or updated.get("text") or object_id
    await query.edit_message_text(f'Действие подтверждено: {object_id} · {title}.')
    await refresh_dashboard()


# ---------- история ----------
HISTORY_PREFIXES = {
    "T": "task", "I": "idea", "P": "project", "R": "recurring_process", "M": "meeting", "F": "followup",
    "E": "event", "K": "knowledge_item", "MO": "motivation", "SN": "sanction", "MT": "metric", "A": "activity",
}
HISTORY_ALIASES = {"field": "direction", "direction": "direction", "person": "person", "chat": "chat", "artifact": "artifact"}
HISTORY_FIELDS = {
    "title": "название", "text": "текст", "status": "статус", "state": "состояние", "due": "срок",
    "owner": "ответственный", "owner_user_id": "ID ответственного", "dept": "направление", "kind": "тип",
    "project_id": "проект", "task_id": "задача", "event_id": "мероприятие", "email": "email",
    "role": "роль", "mode": "режим", "description": "описание", "content": "содержание", "value": "значение",
}


def history_value(value):
    if value is None:
        return "—"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    else:
        value = str(value)
    return value[:90] + ("…" if len(value) > 90 else "")


def history_target(args):
    if len(args) >= 2:
        entity = HISTORY_ALIASES.get(args[0].lower(), args[0].lower())
        db.ops.spec(entity)
        object_id = args[1]
        if entity in ("person", "chat", "artifact"):
            object_id = int(object_id)
        return entity, object_id
    value = args[0].upper()
    match = re.fullmatch(r"([A-Z]+)(\d+)", value)
    if not match or match.group(1) not in HISTORY_PREFIXES:
        raise ValidationError("Неизвестный ID")
    return HISTORY_PREFIXES[match.group(1)], value


async def cmd_history(update: Update, ctx):
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text("Формат: /history T12 · /history I4 · /history P2 · /history field event")
    try:
        entity, object_id = history_target(ctx.args)
    except (ValidationError, ValueError):
        return await m.reply_text("Не понял объект. Примеры: /history T12, /history I4, /history field event")
    obj = db.ops.get(entity, object_id)
    if not obj:
        return await m.reply_text("Объект не найден.")
    rows = db.ops.history(entity, object_id, limit=10)
    if not rows:
        return await m.reply_text("Для этого объекта пока нет записей истории. Начальные данные seed не журналируются.")
    title = obj.get("title") or obj.get("text") or obj.get("name") or object_id
    lines = [f"История {object_id} · {title}"]
    for row in rows:
        actor = author(row["actor_id"]) if row["actor_id"] else "система"
        if actor == "?" and row["actor_id"]:
            actor = f'user_id {row["actor_id"]}'
        stamp = datetime.fromisoformat(row["created_at"]).astimezone(TZ).strftime("%d.%m %H:%M")
        if row["action"] == "create":
            lines.append(f'• {stamp} · {actor}: создание ({row["source"]})')
            continue
        changes = []
        for field, change in (row["changes"] or {}).items():
            if field in ("updated_at", "updated_by", "version", "due_history"):
                continue
            label = HISTORY_FIELDS.get(field, field)
            changes.append(f'{label}: {history_value(change["from"])} → {history_value(change["to"])}')
        lines.append(f'• {stamp} · {actor}: ' + ("; ".join(changes) or "служебное обновление"))
    await m.reply_text("\n".join(lines))


# ---------- база знаний и внесение информации ----------
def knowledge_line(item):
    dept = DEPTS.get(item.get("dept"), "без направления")
    return f'{item["id"]} · {item["category"] or "Общее"} · {item["question"]} — {dept}'


def knowledge_card(item):
    lines = [
        f'{item["id"]} · {item["category"] or "Общее"}',
        item["question"],
        "",
        item["content"],
        "",
        f'Направление: {DEPTS.get(item.get("dept"), "не выбрано")}',
        f'Источник: {item.get("source") or "не указан"}',
        f'Состояние: {"архив" if item.get("state") == "archive" else "активен"} · версия {item["version"]}',
    ]
    if item.get("links"):
        lines.append("Ссылки: " + ", ".join(item["links"]))
    return "\n".join(lines)


def duplicate_knowledge(data):
    question = data["question"].strip().casefold()
    category = data["category"].strip().casefold()
    for item in db.ops.list("knowledge_item", limit=1000):
        if (item.get("state") == "active" and (item.get("category") or "").strip().casefold() == category
                and item["question"].strip().casefold() == question):
            return item
    return None


async def cmd_kb(update: Update, ctx):
    """/kb [запрос] · /kb K101 · /kb K101 archive|active"""
    m = update.effective_message
    args = list(ctx.args)
    if args and re.fullmatch(r"K\d+", args[0], re.I):
        item_id = args[0].upper()
        item = db.ops.get("knowledge_item", item_id)
        if not item:
            return await m.reply_text("Материал не найден.")
        if len(args) > 1:
            states = {"archive": "archive", "архив": "archive", "active": "active", "активен": "active", "вернуть": "active"}
            state = states.get(args[1].casefold())
            if not state or len(args) != 2:
                return await m.reply_text("Формат: /kb K101 или /kb K101 archive|active")
            if state != item["state"]:
                item = db.ops.update(
                    "knowledge_item", item_id, {"state": state}, actor_id=m.from_user.id,
                    source="command:kb", expected_version=item["version"],
                )
                await refresh_dashboard()
        return await m.reply_text(knowledge_card(item)[:4000], disable_web_page_preview=True)

    include_archived = bool(args and args[0].casefold() == "all")
    if include_archived:
        args = args[1:]
    if args and args[0].casefold() in ("speaker", "speakers", "спикер", "спикеры"):
        args[0] = "Спикеры"
    dept = None
    terms = []
    for arg in args:
        if arg.startswith("#") and arg[1:] in DEPTS:
            dept = arg[1:]
        else:
            terms.append(arg)
    rows = db.ops.list("knowledge_item", limit=1000)
    rows.reverse()
    rows = [item for item in rows if (include_archived or item.get("state") == "active")
            and (not dept or item.get("dept") == dept) and knowledge_matches(item, terms)]
    if not rows:
        return await m.reply_text("По базе знаний ничего не найдено. Добавить: /checkin kb Категория | Вопрос | Ответ | Источник")
    text = f'База знаний · найдено {len(rows)}\n' + "\n".join(knowledge_line(item) for item in rows[:30])
    if len(rows) > 30:
        text += f"\n… ещё {len(rows) - 30}. Уточните запрос."
    text += "\nОткрыть карточку: /kb K…"
    await m.reply_text(text[:4000], disable_web_page_preview=True)


async def cmd_checkin(update: Update, ctx):
    """/checkin speaker|kb|event|artifact|person <данные>"""
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text(
            "Формат: /checkin speaker|kb|event|artifact|person данные\n"
            "Знание: /checkin kb Категория | Вопрос | Ответ | Источник\n"
            "Спикер: /checkin speaker Имя | Тема и информация | Источник"
        )
    section = canonical_section(ctx.args[0])
    if not section:
        return await m.reply_text("Неизвестный раздел /checkin. Доступны: speaker, kb, event, artifact, person. Запись не размещена.")
    data_args = list(ctx.args[1:])
    if section == "person":
        return await m.reply_text(
            "Карточки участников редактируются в дашборде, вкладка «Пользователи», чтобы не дублировать ввод через чат. "
            "Откройте /dashboard. Команда /checkin person ничего не изменила."
        )
    if not data_args:
        return await m.reply_text(f"Добавьте данные после /checkin {ctx.args[0]}. Запись не размещена.")
    if section == "event":
        return await cmd_event(update, SimpleNamespace(args=["add", *data_args], bot=ctx.bot))
    if section == "artifact":
        return await cmd_artifact(update, SimpleNamespace(args=data_args, bot=ctx.bot))

    text = " ".join(data_args)
    try:
        data = parse_kb_checkin(text, DEPTS) if section == "kb" else parse_speaker_checkin(text, DEPTS)
    except CheckinParseError as exc:
        return await m.reply_text(str(exc))
    data["dept"] = data["dept"] or chat_info(m.chat_id).get("dept")
    existing = duplicate_knowledge(data)
    if existing:
        return await m.reply_text("Такой материал уже есть:\n" + knowledge_card(existing)[:3500], disable_web_page_preview=True)
    item = db.ops.create(
        "knowledge_item", data, actor_id=m.from_user.id, source=f"command:checkin:{section}",
    )
    await m.reply_text("Материал добавлен в базу знаний:\n" + knowledge_card(item)[:3500], disable_web_page_preview=True)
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
    if not a:
        return await m.reply_text("Формат:\n/event add Лекторий с Альфой 20.12 open\n/event date E2 18.12\n/event status E2 confirmed|held|cancelled")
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
        event = db.ops.get("event", eid)
        if not event:
            return await m.reply_text("Нет такого мероприятия.")
        if a[2] == "cancelled":
            return await request_confirmation(m, "event_update", "event", eid, {"status": "cancelled"}, event["version"], f'Отменить мероприятие {eid} «{event["title"]}»?')
        db.ops.update("event", eid, {"status": a[2]}, actor_id=m.from_user.id, source="command", expected_version=event["version"])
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
    await update.effective_message.reply_text(review_text() or "Проверять нечего.")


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
    if not ctx.args:
        return await m.reply_text("Формат: /apply S1 или /reject S1")
    try:
        sid = int(ctx.args[0].lstrip("Ss"))
    except ValueError:
        return await m.reply_text("Номер предложения должен выглядеть как S1.")
    s = db.one("SELECT * FROM suggestions WHERE id=? AND state='open'", sid)
    if not s:
        return await m.reply_text("Нет такого пункта.")
    res = "Отклонено."
    if accept:
        it = json.loads(s["payload"])["item"]
        if it.get("type") == "meeting_invitations":
            meeting = await meeting_service.retry_invitations(it["meeting_id"], actor_id=m.from_user.id)
            res = meeting_result_text(meeting)
        else:
            it["confidence"] = 1.0
            res = await auto_apply(s["chat_id"], it, source="chat", author_id=m.from_user.id) or "Готово."
    db.x("UPDATE suggestions SET state=? WHERE id=?", "done" if accept else "rejected", sid)
    if s.get("followup_id"):
        meeting_service.resolve_review(s["followup_id"], actor_id=m.from_user.id)
    await m.reply_text(res)
    await refresh_dashboard()


async def cmd_kr(update: Update, ctx):
    """/kr KR2.4 15800 [комментарий] — фактическое значение ключевого результата."""
    m = update.effective_message
    if len(ctx.args) < 2:
        return await m.reply_text("Формат: /kr KR2.4 15800 комментарий")
    vals = db.kv_get("kr_values", {})
    v = ctx.args[1].replace(" ", "")
    vals[ctx.args[0].upper()] = {"value": float(v) if v.replace(".", "").isdigit() else v,
                                 "note": " ".join(ctx.args[2:]) or f"обновил @{m.from_user.username} {fmt_date(today().isoformat())}"}
    db.kv_set("kr_values", vals)
    await m.reply_text("Записал значение.")
    await refresh_dashboard()


async def cmd_dashboard(update: Update, ctx):
    dashboard_cfg = CFG.get("dashboard", {})
    dashboard_url = dashboard_cfg.get("url") or "Ссылка на дашборд не задана в config.yaml"
    miniapp_url = str(dashboard_cfg.get("miniapp_url") or "").strip()
    text = dashboard_url
    kwargs = {}
    if miniapp_url.startswith("https://"):
        text += "\n\nMini App: канбан задач в Telegram."
        kwargs["reply_markup"] = InlineKeyboardMarkup([[
            InlineKeyboardButton("Открыть Mini App", web_app=WebAppInfo(url=miniapp_url)),
        ]])
    await update.effective_message.reply_text(text, **kwargs)


async def cmd_report(update: Update, ctx):
    month = ctx.args[0] if ctx.args else (today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    await monthly_reports(ctx, month=month)


async def cmd_approve(update: Update, ctx):
    m = update.effective_message
    if not ctx.args:
        return await m.reply_text("Формат: /approve 2027-01")
    for r in db.q("SELECT * FROM lead_reports WHERE month=?", ctx.args[0]):
        p = json.loads(r["payload"])
        p["approved"] = True
        db.x("UPDATE lead_reports SET payload=? WHERE month=? AND dept=?", json.dumps(p, ensure_ascii=False), r["month"], r["dept"])
    await m.reply_text("Отчёт опубликован на дашборде.")
    await refresh_dashboard()


# ---------- мотивация, санкции, метрики и активность ----------
def motivation_line(item):
    content = item.get("text") or item.get("file_id") or "—"
    tags = ", ".join("#" + tag for tag in (item.get("tags") or [])) or "без тегов"
    state = "активна" if item.get("active") else "отключена"
    return f'{item["id"]} · {item["kind"]} · {item.get("author_name") or "автор не указан"} — {content[:100]} · {tags} · {state}'


def media_file_id(message, kind):
    replied = message.reply_to_message
    if not replied:
        return None
    if kind == "video_note" and getattr(replied, "video_note", None):
        return replied.video_note.file_id
    if kind == "image" and getattr(replied, "photo", None):
        return replied.photo[-1].file_id
    return None


async def cmd_motivation(update: Update, ctx):
    """/motivation · add · list · MO… on|off."""
    m = update.effective_message
    args = list(ctx.args)
    if args and args[0].casefold() == "add":
        kind_hint = args[1].casefold() if len(args) > 1 else ""
        canonical_kind = {"кружок": "video_note", "video_note": "video_note", "video": "video_note",
                          "фото": "image", "image": "image", "photo": "image"}.get(kind_hint)
        supplied_media = media_file_id(m, canonical_kind) if canonical_kind else None
        try:
            data = parse_motivation_add(" ".join(args[1:]), media_file_id=supplied_media)
        except EngagementParseError as exc:
            return await m.reply_text(str(exc))
        item = db.ops.create("motivation", data, actor_id=m.from_user.id, source="command:motivation_add")
        await m.reply_text("Материал добавлен в библиотеку:\n" + motivation_line(item))
        await refresh_dashboard()
        return
    if args and re.fullmatch(r"MO\d+", args[0], re.I):
        item = db.ops.get("motivation", args[0].upper())
        if not item:
            return await m.reply_text("Материал мотивации не найден.")
        if len(args) == 2 and args[1].casefold() in ("on", "off", "вкл", "выкл"):
            active = int(args[1].casefold() in ("on", "вкл"))
            item = db.ops.update(
                "motivation", item["id"], {"active": active}, actor_id=m.from_user.id,
                source="command:motivation", expected_version=item["version"],
            )
            await refresh_dashboard()
        elif len(args) != 1:
            return await m.reply_text("Формат: /motivation MO… [on|off]")
        return await m.reply_text(motivation_line(item))
    if args and args[0].casefold() in ("list", "список"):
        rows = db.ops.list("motivation", limit=1000)
        if len(args) == 1 or args[1].casefold() != "all":
            rows = [item for item in rows if item.get("active")]
        rows.reverse()
        text = "Библиотека мотивации\n" + ("\n".join(motivation_line(item) for item in rows[:30]) or "Пока пусто.")
        return await m.reply_text(text[:4000])

    requested_tags = {arg.casefold().lstrip("#") for arg in args}
    rows = [item for item in db.ops.list("motivation", limit=1000)
            if item.get("active") and requested_tags.issubset({tag.casefold() for tag in item.get("tags") or []})]
    if not rows:
        return await m.reply_text(
            "Активных материалов пока нет. Добавьте готовую цитату или кружок: "
            "/motivation add quote | Автор | Текст | теги"
        )
    item = random.choice(rows)
    attribution = f'— {item["author_name"]}' if item.get("author_name") else ""
    if item["kind"] == "image":
        return await m.reply_photo(item["file_id"], caption=attribution or None)
    if item["kind"] == "video_note":
        return await m.reply_video_note(item["file_id"])
    prefix = "«" + item["text"] + "»" if item["kind"] == "quote" else item["text"]
    await m.reply_text(f"{prefix}\n{attribution}\n{item['id']}")


SANCTION_STATE_RU = {"active": "активна", "closed": "закрыта", "cancelled": "отменена"}


def sanction_line(item):
    person = author(item["user_id"])
    lines = [
        f'{item["id"]} · {person} · {SANCTION_STATE_RU.get(item["state"], item["state"])}',
        f'Дата: {item.get("date") or "не указана"} · Основание: {item["reason"]}',
    ]
    if item.get("measure"):
        lines.append("Мера: " + item["measure"])
    if item.get("comment"):
        lines.append("Комментарий: " + item["comment"])
    if item.get("evidence"):
        lines.append("Доказательство: " + item["evidence"])
    return "\n".join(lines)


def with_sanction_note(item, note):
    if not note:
        return item.get("comment")
    return (item.get("comment") + "\n" + note) if item.get("comment") else note


async def cmd_sanction(update: Update, ctx):
    m = update.effective_message
    args = list(ctx.args)
    if args and args[0].casefold() == "add":
        try:
            data = parse_sanction_add(" ".join(args[1:]))
        except EngagementParseError as exc:
            return await m.reply_text(str(exc))
        handle = data.pop("handle")
        person = db.ops.get("person", int(handle)) if handle.isdigit() else person_by_handle(handle)
        if not person:
            return await m.reply_text(
                "Участник не найден в справочнике. Он должен хотя бы раз написать в рабочем чате; "
                "новая карточка и санкция автоматически не созданы."
            )
        item = db.ops.create("sanction", {
            **data, "user_id": person["user_id"], "date": today().isoformat(), "state": "active",
        }, actor_id=m.from_user.id, source="command:sanction_add")
        await m.reply_text("Санкция внесена:\n" + sanction_line(item))
        await refresh_dashboard()
        return
    if not args or not re.fullmatch(r"SN\d+", args[0], re.I):
        return await m.reply_text(
            "Формат: /sanction add @ivan Основание | Мера | Комментарий | Доказательство\n"
            "Изменение: /sanction SN… закрыть [комментарий]. Реестр: /sanctions active"
        )
    item = db.ops.get("sanction", args[0].upper())
    if not item:
        return await m.reply_text("Санкция не найдена.")
    if len(args) == 1:
        return await m.reply_text(sanction_line(item))
    try:
        change = parse_sanction_change(" ".join(args[1:]))
    except EngagementParseError as exc:
        return await m.reply_text(str(exc))
    if "field" in change:
        payload = {change["field"]: change["value"]}
    else:
        payload = {"state": change["state"], "comment": with_sanction_note(item, change["note"])}
    if payload.get("state") == "cancelled":
        return await request_confirmation(
            m, "sanction_cancel", "sanction", item["id"], payload, item["version"],
            f'Отменить санкцию {item["id"]} для {author(item["user_id"])}? Запись и история сохранятся.',
        )
    updated = db.ops.update(
        "sanction", item["id"], payload, actor_id=m.from_user.id,
        source="command:sanction", expected_version=item["version"],
    )
    await m.reply_text("Санкция обновлена:\n" + sanction_line(updated))
    await refresh_dashboard()


async def cmd_sanctions(update: Update, ctx):
    args = list(ctx.args)
    state = "active"
    person = None
    if args and args[0].casefold() in ("all", "все", "всё"):
        state = None
    elif args and args[0].startswith("@"):
        person = person_by_handle(args[0])
        if not person:
            return await update.effective_message.reply_text("Участник не найден в справочнике.")
        state = None
    elif args:
        state = {"active": "active", "активные": "active", "closed": "closed", "закрытые": "closed",
                 "cancelled": "cancelled", "отменённые": "cancelled"}.get(args[0].casefold())
        if not state:
            return await update.effective_message.reply_text("Фильтр: /sanctions [active|closed|cancelled|all|@ivan]")
    rows = db.ops.list("sanction", limit=1000)
    rows = [item for item in rows if (state is None or item["state"] == state)
            and (person is None or item["user_id"] == person["user_id"])]
    rows.reverse()
    text = "Реестр санкций · " + (state or "все") + "\n\n"
    text += "\n\n".join(sanction_line(item) for item in rows[:15]) or "Записей нет."
    text += "\n\nАктивность чатов автоматически санкции не создаёт."
    await update.effective_message.reply_text(text[:4000])


def metric_line(item):
    value = f'{item["value"]} {item.get("unit") or ""}'.strip()
    updated = fmt_timestamp(item.get("updated_at"))
    return (f'{item["id"]} · {item["name"]}: {value}'
            f' · период {item.get("period") or "не указан"}'
            f' · источник {item.get("source") or "не указан"} · обновлено {updated}')


async def cmd_metric(update: Update, ctx):
    m = update.effective_message
    args = list(ctx.args)
    if args and args[0].casefold() == "add":
        try:
            data = parse_metric_add(" ".join(args[1:]))
        except EngagementParseError as exc:
            return await m.reply_text(str(exc))
        item = db.ops.create("metric", data, actor_id=m.from_user.id, source="command:metric_add")
        await m.reply_text("Метрика добавлена:\n" + metric_line(item))
        if item.get("links"):
            await m.reply_text("Связанные материалы: " + ", ".join(item["links"]), disable_web_page_preview=True)
        await refresh_dashboard()
        return
    if not args or not re.fullmatch(r"MT\d+", args[0], re.I):
        return await m.reply_text(
            "Формат: /metric add Название | Значение | Единица | Период | Источник | https://…\n"
            "Изменение: /metric MT… значение … · Обзор: /metrics"
        )
    item = db.ops.get("metric", args[0].upper())
    if not item:
        return await m.reply_text("Метрика не найдена.")
    if len(args) == 1:
        text = metric_line(item)
        if item.get("links"):
            text += "\nМатериалы: " + ", ".join(item["links"])
        return await m.reply_text(text, disable_web_page_preview=True)
    try:
        payload = parse_metric_change(" ".join(args[1:]))
    except EngagementParseError as exc:
        return await m.reply_text(str(exc))
    if payload.get("links") == []:
        return await m.reply_text("Добавьте хотя бы одну HTTP(S)-ссылку. Метрика не изменена.")
    item = db.ops.update(
        "metric", item["id"], payload, actor_id=m.from_user.id,
        source="command:metric", expected_version=item["version"],
    )
    await m.reply_text("Метрика обновлена:\n" + metric_line(item))
    await refresh_dashboard()


def fmt_timestamp(value):
    if not value:
        return "время не указано"
    try:
        return datetime.fromisoformat(value).astimezone(TZ).strftime("%d.%m %H:%M")
    except (ValueError, TypeError):
        return str(value)


def metrics_text():
    meeting_service.sync(mark_reminders=False)
    current = today()
    tasks = db.open_tasks()
    overdue = [task for task in tasks if task.get("due") and task["due"] < current.isoformat()]
    projects = [item for item in db.ops.list("project", limit=200) if item["status"] == "active"]
    meetings = db.ops.list("meeting", limit=200)
    problematic = []
    for meeting in meetings:
        followup = latest_followup(db, meeting["id"])
        if (meeting.get("closure_state") in ("yellow", "red") or meeting.get("calendar_error")
                or (followup and followup.get("state") in ("partial", "error"))):
            problematic.append(meeting)
    events = db.q(
        "SELECT * FROM events WHERE date BETWEEN ? AND ? AND status NOT IN ('held','cancelled') ORDER BY date",
        current.isoformat(), (current + timedelta(days=30)).isoformat(),
    )
    lines = [f'Сверить приборы · {datetime.now(TZ):%d.%m.%Y %H:%M}']
    lines.append(f"\nЗадачи: актуальных {len(tasks)}, просрочено {len(overdue)}.")
    lines += [f'• 🔴 {task_line(task)}' for task in overdue[:8]]
    lines.append(f"\nАктивные проекты ({len(projects)}):")
    lines += [f'• {HEALTH_RU[project_health(project, current)]} {project["id"]} · {project["title"]}'
              for project in projects[:10]] or ["• Нет"]
    lines.append(f"\nВстречи с незакрытыми итогами или ошибками ({len(problematic)}):")
    lines += [f'• {meeting_line(meeting)}' for meeting in problematic[:10]] or ["• Нет"]
    lines.append(f"\nМероприятия на 30 дней ({len(events)}):")
    for event in events[:8]:
        prep = db.q("SELECT status FROM tasks WHERE event_id=? AND status!='cancelled'", event["id"])
        done = sum(1 for task in prep if task["status"] == "done")
        lines.append(f'• {event["id"]} · {event["title"]} — {fmt_date(event["date"])} · подготовка {done}/{len(prep)}')
    if not events:
        lines.append("• Нет")
    metrics = db.ops.list("metric", limit=1000)
    metrics.reverse()
    lines.append(f"\nКлубные метрики ({len(metrics)}):")
    for metric in metrics[:15]:
        lines.append("• " + metric_line(metric))
        if metric.get("links"):
            lines.append("  Материалы: " + ", ".join(metric["links"]))
    if not metrics:
        lines.append("• Пока не добавлены: /metric add Название | Значение | Единица | Период | Источник | ссылки")
    source_times = []
    for label, table in (("задачи", "tasks"), ("встречи", "meetings"), ("мероприятия", "events"), ("метрики", "metrics")):
        row = db.one(f"SELECT MAX(updated_at) value FROM {table}")
        source_times.append(f'{label} — {fmt_timestamp(row["value"] if row else None)}')
    lines.append("\nОбновление источников: " + "; ".join(source_times))
    return "\n".join(lines)


async def cmd_metrics(update: Update, ctx):
    await update.effective_message.reply_text(metrics_text()[:4000], disable_web_page_preview=True)


async def cmd_activity(update: Update, ctx):
    m = update.effective_message
    args = list(ctx.args)
    if len(args) > 2:
        return await m.reply_text("Формат: /activity [чат|код направления] [day|week|month|all]")
    first_period = canonical_period(args[0]) if args else None
    reference = None if first_period else (args[0] if args else None)
    period_arg = args[1] if len(args) > 1 else (args[0] if first_period else None)
    period = canonical_period(period_arg)
    if not period:
        return await m.reply_text("Период: day, week, month или all. Статистика не изменена.")
    current_chat = m.chat_id if m.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP) else None
    chat_ids = resolve_chat_ids(db, reference, current_chat)
    if chat_ids == []:
        return await m.reply_text("Чат не найден. Используйте chat_id, точное название или код привязанного направления.")
    report = activity_report(db, chat_ids, period, today_value=today())
    labels = {"day": "сегодня", "week": "7 дней", "month": "30 дней", "all": "весь период"}
    lines = [f'Активность чатов · {labels[period]}' + (f' · с {report["start"]}' if report["start"] else "")]
    for row in report["rows"]:
        title = row.get("title") or str(row["chat_id"])
        dept = f' · {row["dept"]}' if row.get("dept") else ""
        lines.append(
            f'\n{title}{dept}\n'
            f'Сообщения: {row["messages"]} · участники: {row["active_users"]} · '
            f'голосовые/кружки: {row["voices"] or 0} · ответы: {row["replies"] or 0}\n'
            f'Последнее сообщение: {fmt_timestamp(row["updated_at"])}'
        )
    if not report["rows"]:
        lines.append("\nДанных за выбранный период пока нет. Учитываются только сообщения, полученные ботом после добавления в чат.")
    if report["daily"]:
        lines.append("\nДинамика по дням:")
        for row in report["daily"][:14]:
            lines.append(f'• {row["period_start"]} · чат {row["chat_id"]}: {row["messages"]} сообщений, '
                         f'{row["voices"] or 0} голосовых, {row["replies"] or 0} ответов')
    lines.append("\nЭто аналитика вовлечённости, а не KPI эффективности и не основание для автоматических санкций.")
    await m.reply_text("\n".join(lines)[:4000])


# ---------- регулярные задания ----------
def coordinator_text():
    meeting_service.sync(mark_reminders=False)
    d0 = today()
    overdue = [task for task in db.open_tasks() if task.get("due") and task["due"] < d0.isoformat()]
    problematic = [m for m in db.ops.list("meeting", limit=200) if m.get("closure_state") in ("yellow", "red")]
    week_end = datetime.now(TZ) + timedelta(days=7)
    upcoming = [
        m for m in db.ops.list("meeting", limit=200)
        if m["status"] == "planned" and m.get("start") and datetime.now(TZ) <= datetime.fromisoformat(m["start"]).astimezone(TZ) <= week_end
    ]
    events = db.q(
        "SELECT * FROM events WHERE date BETWEEN ? AND ? AND status NOT IN ('held','cancelled') ORDER BY date",
        d0.isoformat(), (d0 + timedelta(days=30)).isoformat(),
    )
    lines = [f'Панель координатора · обновлено {datetime.now(TZ):%d.%m %H:%M}']
    lines.append(f"\nПросроченные задачи ({len(overdue)}):")
    lines += [f'• {task_line(task)}' for task in overdue[:15]] or ["• Нет"]
    lines.append(f"\nВстречи без закрытого фоллоу-апа ({len(problematic)}):")
    lines += [f'• {meeting_line(meeting)}' for meeting in problematic[:15]] or ["• Нет"]
    lines.append(f"\nВстречи на 7 дней ({len(upcoming)}):")
    lines += [f'• {meeting_line(meeting)}' for meeting in upcoming[:10]] or ["• Нет"]
    lines.append(f"\nМероприятия на 30 дней ({len(events)}):")
    lines += [f'• {event["title"]} — {fmt_date(event["date"])}' for event in events[:10]] or ["• Нет"]
    return "\n".join(lines)


async def cmd_coordinator(update: Update, ctx):
    await update.effective_message.reply_text(coordinator_text()[:4000])


async def meeting_watch(ctx: ContextTypes.DEFAULT_TYPE):
    result = meeting_service.sync()
    for meeting_id in result["reminders"]:
        meeting = db.ops.get("meeting", meeting_id)
        text = f'🟡 {meeting_id} «{meeting["title"]}» завершилась более 2 часов назад, но фоллоу-ап не закрыт. Внесите итоги: /followup {meeting_id} …'
        recipients = [meeting.get("chat_id"), chat_of_kind("heads")]
        delivered = False
        for chat_id in dict.fromkeys(item for item in recipients if item is not None):
            try:
                await ctx.bot.send_message(chat_id, text)
                delivered = True
            except Exception as exc:
                log.warning("meeting reminder to %s failed: %s", chat_id, exc)
        if not delivered:
            current = db.ops.get("meeting", meeting_id)
            db.ops.update("meeting", meeting_id, {"followup_reminded_at": None}, source="scheduler:reminder_retry",
                          expected_version=current["version"])
    if result["changed"]:
        await refresh_dashboard()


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
    meeting_service.sync(mark_reminders=False)
    problematic_meetings = [m for m in db.ops.list("meeting", limit=100) if m.get("closure_state") in ("yellow", "red")]
    if problematic_meetings:
        lines.append("\nВстречи без закрытого фоллоу-апа:")
        lines += [f"  {meeting_line(meeting)}" for meeting in problematic_meetings[:10]]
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
        lead = db.one("SELECT * FROM people WHERE role='lead' AND dept=? AND archived_at IS NULL", dept)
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
    cmds = {"help": cmd_help, "start": cmd_menu, "menu": cmd_menu, "terminal": cmd_terminal, "t": cmd_terminal,
            "planerka": cmd_planerka, "newtask": cmd_newtask, "task": cmd_task,
            "bind": cmd_bind, "role": cmd_role, "tasks": cmd_tasks, "newfield": cmd_newfield, "fields": cmd_fields,
            "idea": cmd_idea, "ideas": cmd_ideas, "project": cmd_project, "projects": cmd_projects,
            "meeting": cmd_meeting, "meetings": cmd_meetings, "followup": cmd_followup, "voice": cmd_voice,
            "coordinator": cmd_coordinator,
            "history": cmd_history, "events": cmd_events, "event": cmd_event, "artifact": cmd_artifact,
            "artifacts": cmd_artifacts, "kb": cmd_kb, "checkin": cmd_checkin,
            "motivation": cmd_motivation, "sanction": cmd_sanction, "sanctions": cmd_sanctions,
            "metric": cmd_metric, "metrics": cmd_metrics, "activity": cmd_activity,
            "review": cmd_review, "kr": cmd_kr, "dashboard": cmd_dashboard,
            "report": cmd_report, "approve": cmd_approve,
            "apply": lambda u, c: cmd_apply(u, c, True), "reject": lambda u, c: cmd_apply(u, c, False)}
    for f in ("done", "due", "owner", "status", "kind", "stream", "dept", "drop", "ok"):
        cmds[f] = (lambda fld: (lambda u, c: cmd_set(u, c, fld)))(f)
    for name, fn in cmds.items():
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(handle_confirmation, pattern=r"^confirm:"))
    app.add_handler(CallbackQueryHandler(handle_menu, pattern=r"^menu:"))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, on_private_message))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.COMMAND, on_message))

    j = app.job_queue
    s = CFG.get("schedule", {})
    j.run_repeating(process_batches, interval=60 * s.get("batch_minutes", 10), first=30)
    j.run_repeating(meeting_watch, interval=60 * s.get("meeting_check_minutes", 5), first=45)
    j.run_repeating(refresh_dashboard, interval=60 * s.get("export_minutes", 30), first=60)
    j.run_daily(daily_reminders, time=time(s.get("reminder_hour", 10), 0, tzinfo=TZ))
    j.run_daily(weekly_digest, time=time(s.get("digest_hour", 10), 0, tzinfo=TZ), days=(s.get("digest_weekday", 1),))
    j.run_monthly(monthly_reports, when=time(11, 0, tzinfo=TZ), day=1)

    dashboard_cfg = CFG.get("dashboard", {})
    api_server = None
    try:
        api_server = DashboardAPIServer(
            db, meeting_service,
            host=os.environ.get("DASHBOARD_API_HOST", dashboard_cfg.get("api_host", "127.0.0.1")),
            port=int(os.environ.get("DASHBOARD_API_PORT", dashboard_cfg.get("api_port", 8081))),
            mini_auth=MiniAppAuth(db, CFG["telegram_token"]),
        ).start()
    except Exception:
        # Ошибка дополнительного интерфейса не должна останавливать Telegram-бота.
        log.exception("Dashboard users API did not start")
    try:
        app.run_polling(allowed_updates=Update.ALL_TYPES)
    finally:
        if api_server:
            api_server.stop()


if __name__ == "__main__":
    main()
