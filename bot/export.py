"""Выгрузка данных в dashboard/data.js и (опционально) публикация в GitHub."""
import asyncio
import json
import subprocess
from datetime import date, datetime
from pathlib import Path

from .db import DB, now_iso


def task_payloads(db: DB, chats: dict | None = None) -> list[dict]:
    """Единое представление задач для статического экспорта и живого API."""
    if chats is None:
        chats = {c["chat_id"]: c["title"] for c in db.q("SELECT * FROM chats")}
    return [
        {k: t[k] for k in ("id", "title", "dept", "owner", "status", "due", "kr", "source", "recurring", "kind", "board",
                           "stream", "event_id", "project_id", "note")}
        | {"confirmed": bool(t["confirmed"]), "needs_review": bool(t["needs_review"]), "chat": chats.get(t["chat_id"]),
           "done_at": t["done_at"], "version": t["version"], "updated_at": t["updated_at"]}
        for t in db.q("SELECT * FROM tasks WHERE status!='cancelled' ORDER BY due")
    ]


def build_overview_summary(db: DB, active_people: list, today_value: date | None = None) -> dict:
    """Небольшие агрегаты сводки без выгрузки персональных данных и текстов сообщений."""
    current = today_value or date.today()
    current_start = current.fromordinal(current.toordinal() - 6).isoformat()
    previous_start = current.fromordinal(current.toordinal() - 13).isoformat()
    previous_end = current.fromordinal(current.toordinal() - 7).isoformat()
    current_end = current.isoformat()
    chat_ids = [
        row["chat_id"] for row in db.q("SELECT chat_id FROM chats WHERE kind='focus' OR dept='zk'")
    ]
    zk_messages = {"connected": False, "current_week": None, "previous_week": None, "delta": None}
    if chat_ids:
        placeholders = ",".join("?" for _ in chat_ids)

        def total(start, end):
            row = db.one(
                f"""SELECT COALESCE(SUM(messages),0) value FROM activity_stats
                    WHERE chat_id IN ({placeholders}) AND period_start BETWEEN ? AND ?""",
                *chat_ids, start, end,
            )
            return row["value"]

        current_week = total(current_start, current_end)
        previous_week = total(previous_start, previous_end)
        zk_messages = {
            "connected": True, "current_week": current_week,
            "previous_week": previous_week, "delta": current_week - previous_week,
        }
    return {
        "team": {
            "active": len(active_people),
            "tasks": sum(1 for person in active_people if person.get("status") == "tasks"),
        },
        "zk_messages": zk_messages,
    }


def build_payload(db: DB, seed: dict, meetings_upcoming: list, mode: str = "live") -> dict:
    depts = json.loads(json.dumps(seed["departments"]))
    active_people = [p for p in db.ops.list("person", limit=5000) if not p.get("archived_at")]
    leads = {p["dept"]: p["name"] or ("@" + p["username"] if p["username"] else None)
             for p in active_people if p.get("role") == "lead"}
    for d in depts:
        d["lead"] = leads.get(d["id"], d.get("lead"))
        d["member_count"] = sum(
            1 for person in active_people
            if person.get("dept") == d["id"] or d["id"] in (person.get("departments") or [])
        )

    chats = {c["chat_id"]: c["title"] for c in db.q("SELECT * FROM chats")}
    tasks = task_payloads(db, chats)
    src = {e["id"]: e.get("src") for e in seed.get("events", [])}
    events = [{k: e[k] for k in ("id", "title", "date", "month", "kind", "dept", "status", "place", "note")} | {"src": e["src"] or src.get(e["id"])}
              for e in db.q("SELECT * FROM events WHERE status!='cancelled'")]
    artifacts = [{k: a[k] for k in ("id", "dept", "title", "url", "description", "file_name", "kind", "added_by", "added_at", "version")} | {"auto": bool(a["auto"]), "chat": chats.get(a["chat_id"])}
                 for a in db.q("SELECT * FROM artifacts ORDER BY added_at DESC")]
    decisions = [
        {"date": d["date"], "chat": chats.get(d["chat_id"], ""), "text": d["text"], "owner": d["owner"], "due": d["due"], "task_id": d["task_id"]}
        for d in db.q("SELECT * FROM decisions ORDER BY date DESC LIMIT 60")
    ]
    reports = [json.loads(r["payload"]) for r in db.q("SELECT * FROM lead_reports")]
    directions = db.ops.list("direction", limit=500)
    ideas = db.ops.list("idea", limit=500)
    knowledge = db.ops.list("knowledge_item", limit=1000)
    motivations = db.ops.list("motivation", limit=1000)
    sanctions = db.ops.list("sanction", limit=1000)
    metrics = db.ops.list("metric", limit=1000)
    activity = db.ops.list("activity", limit=1000)
    projects = db.ops.list("project", limit=500)
    meeting_records = db.ops.list("meeting", limit=500)
    followups = db.ops.list("followup", limit=500)
    objectives = json.loads(json.dumps(seed["objectives"]))
    kr_values = db.kv_get("kr_values", {})
    for o in objectives:
        for kr in o["krs"]:
            if kr["id"] in kr_values:
                kr["current"] = kr_values[kr["id"]]["value"]
                kr["current_note"] = kr_values[kr["id"]].get("note", "обновлено в чате")

    return {
        "meta": {"updated_at": now_iso(), "mode": mode, "source": seed["source"], "year": seed["year"]},
        "streams": seed["streams"],
        "kinds": seed["kinds"],
        "events": events,
        "open_events_target": seed.get("open_events_target"),
        "event_templates": seed["event_templates"],
        "event_reminders": seed.get("event_reminders", [30, 14, 7, 3, 1]),
        "artifacts": artifacts,
        "departments": depts,
        "directions": directions,
        "ideas": ideas,
        "knowledge": knowledge,
        "motivations": motivations,
        "sanctions": sanctions,
        "metrics": metrics,
        "activity": activity,
        "projects": projects,
        "objectives": objectives,
        "milestones": seed["milestones"],
        "tasks": tasks,
        "meetings": meeting_records or meetings_upcoming,
        "calendar_events": meetings_upcoming,
        "followups": followups,
        "decisions": decisions,
        "lead_reports": reports,
        "first_report": seed["first_report"],
        "summary": build_overview_summary(db, active_people),
    }


async def export(db: DB, seed: dict, cfg: dict, cal) -> None:
    out_dir = Path(cfg["dashboard"]["dir"])
    meetings = await cal.upcoming(21)
    payload = build_payload(db, seed, meetings)
    (out_dir / "data.js").write_text(
        "window.CLUB_DATA = " + json.dumps(payload, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8"
    )
    if cfg["dashboard"].get("git_push"):
        await asyncio.to_thread(_git_push, out_dir)


def _git_push(out_dir: Path):
    def run(*a):
        return subprocess.run(["git", *a], cwd=out_dir, capture_output=True, text=True)
    run("add", "data.js")
    if run("diff", "--cached", "--quiet").returncode != 0:
        run("commit", "-m", f"dashboard: обновление {datetime.now():%Y-%m-%d %H:%M}")
        run("push")
