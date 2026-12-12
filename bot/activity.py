"""Фактическая статистика Telegram-сообщений без оценки людей и автоматических санкций."""
from __future__ import annotations

from datetime import date, datetime, timedelta


VOICE_KINDS = ("voice", "video_note")
PERIOD_DAYS = {"day": 0, "week": 6, "month": 29}
PERIOD_ALIASES = {
    "day": "day", "день": "day", "today": "day", "сегодня": "day",
    "week": "week", "неделя": "week", "неделю": "week",
    "month": "month", "месяц": "month",
    "all": "all", "всё": "all", "все": "all",
}


def record_message(
    db, *, chat_id: int, message_id: int, user_id: int, ts: str,
    kind: str = "text", reply_to: int | None = None,
) -> bool:
    """Сохраняет факт сообщения один раз и обновляет дневной агрегат."""
    cursor = db.x(
        "INSERT OR IGNORE INTO activity_events (chat_id,message_id,user_id,ts,kind,reply_to) VALUES (?,?,?,?,?,?)",
        chat_id, message_id, user_id, ts, kind, reply_to,
    )
    if cursor.rowcount != 1:
        return False
    rebuild_daily_stats(db, chat_id, ts[:10])
    return True


def rebuild_daily_stats(db, chat_id: int, period_start: str) -> None:
    """Материализует дневной срез; сырые события остаются источником истины."""
    with db.transaction() as conn:
        row = conn.execute(
            """SELECT COUNT(*) messages, COUNT(DISTINCT user_id) active_users,
                      SUM(CASE WHEN kind IN ('voice','video_note') THEN 1 ELSE 0 END) voices,
                      SUM(CASE WHEN reply_to IS NOT NULL THEN 1 ELSE 0 END) replies
               FROM activity_events WHERE chat_id=? AND substr(ts,1,10)=?""",
            (chat_id, period_start),
        ).fetchone()
        existing = conn.execute(
            "SELECT id FROM activity_stats WHERE chat_id=? AND period_start=?",
            (chat_id, period_start),
        ).fetchone()
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        values = (row["messages"] or 0, row["active_users"] or 0, row["voices"] or 0, row["replies"] or 0, stamp)
        if existing:
            conn.execute(
                """UPDATE activity_stats
                   SET messages=?,active_users=?,voices=?,replies=?,updated_at=?,version=version+1
                   WHERE id=?""",
                (*values, existing["id"]),
            )
            return
        max_id = conn.execute(
            "SELECT MAX(CAST(substr(id,2) AS INTEGER)) value FROM activity_stats WHERE id GLOB 'A[0-9]*'"
        ).fetchone()["value"] or 100
        conn.execute(
            """INSERT INTO activity_stats
               (id,chat_id,period_start,period_end,messages,active_users,voices,replies,payload,created_at,updated_at,version)
               VALUES (?,?,?,?,?,?,?,?,'{}',?,?,1)""",
            (f"A{max_id + 1}", chat_id, period_start, period_start, *values[:4], stamp, stamp),
        )


def canonical_period(value: str | None) -> str | None:
    return PERIOD_ALIASES.get((value or "week").strip().casefold())


def resolve_chat_ids(db, reference: str | None, current_chat_id: int | None = None) -> list[int] | None:
    """None означает все известные чаты; пустой список — неизвестный фильтр."""
    if not reference:
        if current_chat_id is not None and db.one("SELECT 1 FROM chats WHERE chat_id=?", current_chat_id):
            return [current_chat_id]
        return None
    value = reference.strip().casefold()
    if re_fullmatch_int(value):
        return [int(value)] if db.one("SELECT 1 FROM chats WHERE chat_id=?", int(value)) else []
    rows = db.q("SELECT * FROM chats")
    matches = [
        row["chat_id"] for row in rows
        if value in {
            str(row.get("dept") or "").casefold(), str(row.get("kind") or "").casefold(),
            str(row.get("title") or "").casefold(),
        }
    ]
    return list(dict.fromkeys(matches))


def re_fullmatch_int(value: str) -> bool:
    if not value:
        return False
    digits = value[1:] if value.startswith("-") else value
    return digits.isdigit()


def activity_report(
    db, chat_ids: list[int] | None, period: str = "week", *, today_value: date | None = None,
) -> dict:
    """Возвращает точные итоги за период и дневную динамику из уже сохранённых агрегатов."""
    current = today_value or date.today()
    start = None if period == "all" else (current - timedelta(days=PERIOD_DAYS[period])).isoformat()
    where, params = [], []
    if chat_ids is not None:
        if not chat_ids:
            return {"period": period, "start": start, "rows": [], "daily": []}
        where.append("e.chat_id IN (" + ",".join("?" for _ in chat_ids) + ")")
        params.extend(chat_ids)
    if start:
        where.append("e.ts>=?")
        params.append(start)
    clause = " WHERE " + " AND ".join(where) if where else ""
    rows = db.q(
        f"""SELECT e.chat_id,c.title,c.dept,c.kind,COUNT(*) messages,
                   COUNT(DISTINCT e.user_id) active_users,
                   SUM(CASE WHEN e.kind IN ('voice','video_note') THEN 1 ELSE 0 END) voices,
                   SUM(CASE WHEN e.reply_to IS NOT NULL THEN 1 ELSE 0 END) replies,
                   MAX(e.ts) updated_at
            FROM activity_events e LEFT JOIN chats c ON c.chat_id=e.chat_id
            {clause} GROUP BY e.chat_id ORDER BY messages DESC""",
        *params,
    )
    daily_where, daily_params = [], []
    if chat_ids is not None:
        daily_where.append("s.chat_id IN (" + ",".join("?" for _ in chat_ids) + ")")
        daily_params.extend(chat_ids)
    if start:
        daily_where.append("s.period_start>=?")
        daily_params.append(start)
    daily_clause = " WHERE " + " AND ".join(daily_where) if daily_where else ""
    daily = db.q(
        f"""SELECT s.chat_id,s.period_start,SUM(s.messages) messages,SUM(s.voices) voices,SUM(s.replies) replies
            FROM activity_stats s {daily_clause}
            GROUP BY s.chat_id,s.period_start ORDER BY s.period_start DESC,s.chat_id LIMIT 90""",
        *daily_params,
    )
    return {"period": period, "start": start, "rows": rows, "daily": daily}
