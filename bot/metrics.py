"""Метрики для ежемесячного отчёта по лидам и направлениям (только факты из трекера)."""
import json
from datetime import date, datetime


def month_bounds(month: str):
    y, m = map(int, month.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1)
    return start.isoformat(), end.isoformat()


def dept_facts(db, dept: str, month: str) -> dict:
    start, end = month_bounds(month)
    tasks = db.q("SELECT * FROM tasks WHERE dept=? AND status!='cancelled'", dept)
    done = [t for t in tasks if t["done_at"] and start <= t["done_at"][:10] < end]
    due_in_month = [t for t in tasks if t["due"] and start <= t["due"] < end]
    on_time = [t for t in due_in_month if t["status"] == "done" and t["done_at"] and t["done_at"][:10] <= t["due"]]
    today = date.today().isoformat()
    overdue_open = [t for t in tasks if t["status"] not in ("done", "cancelled") and t["due"] and t["due"] < min(end, today)
                    and (t["confirmed"] or t["source"] != "strategy")]
    need_status = [t for t in tasks if t["source"] == "strategy" and not t["confirmed"] and t["status"] not in ("done", "cancelled")]
    moved = [t for t in tasks if any(start <= h["at"][:10] < end for h in json.loads(t["due_history"] or "[]"))]
    created = [t for t in tasks if t["source"] != "strategy" and t["created_at"] and start <= t["created_at"][:10] < end]
    no_owner = [t for t in tasks if t["status"] not in ("done", "cancelled") and not t["owner"]]
    stale = [t for t in tasks if t["status"] in ("todo", "doing") and t["source"] != "strategy"
             and t["created_at"] and t["created_at"][:10] < start]
    by_kr = {}
    for t in done:
        if t["kr"]:
            by_kr[t["kr"]] = by_kr.get(t["kr"], 0) + 1
    return {
        "done": len(done),
        "done_titles": [t["title"] for t in done][:15],
        "due_in_month": len(due_in_month),
        "on_time_pct": round(100 * len(on_time) / len(due_in_month)) if due_in_month else None,
        "overdue_open": len(overdue_open),
        "overdue_titles": [f'{t["title"]} (срок {t["due"]}, {t["owner"] or "без ответственного"})' for t in overdue_open][:10],
        "due_moved": len(moved),
        "new_tasks": len(created),
        "no_owner": len(no_owner),
        "stale_from_prev_months": len(stale),
        "done_by_kr": by_kr,
        "strategy_tasks_without_status": len(need_status),
    }
