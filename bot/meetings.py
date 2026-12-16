"""Разбор встреч, приглашения, фоллоу-апы и контроль замыкания."""
import json
import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .db import now_iso
from .operations import ConflictError, ValidationError


HANDLE_RE = re.compile(r"(?<!\w)@[A-Za-z0-9_]+")
DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b")
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def parse_meeting_text(text, now, default_minutes=60):
    """Разбирает «Планёрка 15.12 18:00 @ivan @anna» без обращения к LLM."""
    date_match = DATE_RE.search(text)
    times = list(TIME_RE.finditer(text))
    if not date_match or not times:
        return {"error": "Укажите дату и время, например: /meeting Планёрка 15.12 18:00 @ivan @anna"}
    year = int(date_match.group(3)) if date_match.group(3) else now.year
    year = year + 2000 if year < 100 else year
    try:
        day = datetime(year, int(date_match.group(2)), int(date_match.group(1))).date()
        start = datetime.combine(day, time(int(times[0].group(1)), int(times[0].group(2))), tzinfo=now.tzinfo)
        if len(times) > 1:
            end = datetime.combine(day, time(int(times[1].group(1)), int(times[1].group(2))), tzinfo=now.tzinfo)
        else:
            end = start + timedelta(minutes=default_minutes)
    except ValueError:
        return {"error": "Не удалось распознать дату или время."}
    if end <= start:
        end += timedelta(days=1)
    title = DATE_RE.sub("", text)
    title = TIME_RE.sub("", title)
    title = HANDLE_RE.sub("", title)
    title = re.sub(r"\s+", " ", title).strip(" ,;—-")
    return {
        "title": title or "Встреча", "start": start.isoformat(timespec="minutes"),
        "end": end.isoformat(timespec="minutes"), "participants": HANDLE_RE.findall(text),
    }


def latest_followup(db, meeting_id):
    row = db.one(
        "SELECT * FROM followups WHERE meeting_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1", meeting_id,
    )
    if not row:
        return None
    for key in ("decisions", "tasks", "links", "recipients", "deliveries"):
        row[key] = json.loads(row[key]) if row.get(key) else []
    row["pending_review"] = row.get("pending_review") or 0
    return row


def closure_for(meeting, followup, now, reminder_hours=2, deadline_hours=24):
    if meeting["status"] == "cancelled":
        return "neutral", False
    if not meeting.get("end"):
        return meeting.get("closure_state") or "neutral", False
    end = datetime.fromisoformat(meeting["end"])
    if end.tzinfo is None:
        end = end.replace(tzinfo=now.tzinfo)
    elapsed = now - end.astimezone(now.tzinfo)
    if elapsed.total_seconds() < 0:
        return "neutral", False
    delivered = bool(
        followup and followup["state"] == "delivered" and not followup.get("pending_review")
    )
    if delivered:
        return "green", False
    overdue = elapsed >= timedelta(hours=deadline_hours)
    reminder = elapsed >= timedelta(hours=reminder_hours) and not meeting.get("followup_reminded_at")
    return ("red" if overdue else "yellow"), reminder


class MeetingService:
    def __init__(self, db, calendar, mailer, tz_name="Europe/Moscow", suggest=None, cfg=None):
        self.db = db
        self.calendar = calendar
        self.mailer = mailer
        self.tz = ZoneInfo(tz_name)
        self.suggest = suggest
        self.cfg = cfg or {}

    def now(self):
        return datetime.now(self.tz)

    def _description(self, meeting):
        people = ", ".join(meeting.get("participants") or []) or "не указаны"
        labels = {
            "open": "Открытый ивент", "closed": "Закрытый ивент", "partner_event": "Партнёрский ивент",
            "masterclass": "Мастер-класс", "leads": "Планёрка лидов", "team": "Общекомандная планёрка",
            "admin": "Встреча с администрацией", "interview": "Собеседование",
            "partner_call": "Партнёрский звонок", "trip": "Поездка", "one_on_one": "1-1",
        }
        kind = labels.get(meeting.get("kind") or "team", "Общекомандная планёрка")
        comments = (meeting.get("comments") or "").strip()
        return (
            f"Тип: {kind}\nУчастники: {people}\n"
            + (f"Комментарии: {comments}\n" if comments else "")
            + f"Бизнес-клуб ВШЭ · Большой Лев\nID: {meeting['uid']}"
        )

    def _people(self, handles):
        known, missing = [], []
        for handle in dict.fromkeys(handles):
            person = self.db.one(
                "SELECT * FROM people WHERE lower(username)=? AND archived_at IS NULL",
                handle.lstrip("@").lower(),
            )
            if person and person.get("email"):
                known.append({
                    "handle": handle, "user_id": person["user_id"], "name": person.get("name"),
                    "email": person["email"],
                })
            else:
                missing.append({"handle": handle, "state": "missing_email", "error": "Нет email в справочнике"})
        return known, missing

    def _review(self, meeting_id, reason):
        if self.suggest:
            self.suggest(meeting_id, reason)

    def _invitation_issues(self, meeting):
        issues = [item for item in meeting.get("invitations") or [] if item.get("state") != "sent"]
        if meeting.get("calendar_error"):
            issues.append({"handle": "Календарь", "error": meeting["calendar_error"]})
        return issues

    async def create(self, data, actor_id=None, source="command:meeting"):
        values = dict(data)
        if values.get("start"):
            start = datetime.fromisoformat(values["start"])
            if start.tzinfo is None:
                start = start.replace(tzinfo=self.tz)
            values["start"] = start.isoformat(timespec="minutes")
            if not values.get("end"):
                values["end"] = (start + timedelta(minutes=self.calendar.default_minutes)).isoformat(timespec="minutes")
        meeting = self.db.ops.create("meeting", {
            **values, "invitations": [], "delivery_chat_ids": values.get("delivery_chat_ids") or [],
        }, actor_id=actor_id, source=source)
        return await self._setup_calendar_and_invitations(meeting, actor_id, source, resend=False)

    async def _setup_calendar_and_invitations(self, meeting, actor_id, source, resend):
        changes = {}
        if not meeting.get("calendar_event_id") and self.calendar.enabled:
            try:
                event_id, url = await self.calendar.create(
                    meeting["title"], meeting["start"], meeting["end"], self._description(meeting), uid=meeting["uid"],
                )
                changes.update(calendar_event_id=event_id, calendar_url=url, calendar_error=None)
            except Exception as exc:
                changes["calendar_error"] = str(exc)[:300]
        elif not self.calendar.enabled:
            changes["calendar_error"] = "Яндекс CalDAV не настроен"
        meeting.update(changes)

        recipients, missing = self._people(meeting.get("participants") or [])
        previous = {item["handle"]: item for item in meeting.get("invitations") or []}
        if resend:
            to_send = recipients
        else:
            to_send = [person for person in recipients if previous.get(person["handle"], {}).get("state") != "sent"]
        sent = []
        if to_send and not meeting.get("calendar_error"):
            sent = await self.mailer.send(meeting, to_send, sequence=meeting.get("version", 1))
        elif to_send:
            sent = [{**person, "state": "error", "error": "Событие не создано в календаре"} for person in to_send]
        results = {(item["handle"]): item for item in sent}
        invitations = []
        for handle in dict.fromkeys(meeting.get("participants") or []):
            if handle in results:
                invitations.append(results[handle])
            elif handle in previous and previous[handle].get("state") == "sent":
                invitations.append(previous[handle])
            else:
                invitations.append(next(item for item in missing if item["handle"] == handle))
        changes["invitations"] = invitations
        updated = self.db.ops.update(
            "meeting", meeting["uid"], changes, actor_id=actor_id, source=source,
            expected_version=meeting["version"],
        )
        issues = self._invitation_issues(updated)
        if issues:
            reason = "; ".join(f'{item["handle"]}: {item.get("error") or item["state"]}' for item in issues)
            self._review(updated["uid"], reason)
        return updated

    async def retry_invitations(self, meeting_id, actor_id=None, source="review:meeting"):
        meeting = self.db.ops.require("meeting", meeting_id)
        return await self._setup_calendar_and_invitations(meeting, actor_id, source, resend=False)

    async def update(
        self, meeting_id, data, expected_version, actor_id=None, source="dashboard:calendar",
    ):
        """Обновить встречу, CalDAV и приглашения как единый рабочий объект."""
        meeting = self.db.ops.require("meeting", meeting_id)
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
            raise ValidationError("Укажите актуальную версию встречи.")
        if expected_version != meeting["version"]:
            # Не меняем внешний календарь, если форма уже устарела.
            raise ConflictError("meeting", meeting_id, meeting)
        if meeting.get("status") == "cancelled":
            raise ValidationError("Отменённую встречу нельзя редактировать.")
        allowed = {"title", "start", "end", "kind", "comments", "participants", "delivery_chat_ids"}
        if not isinstance(data, dict) or set(data) - allowed:
            raise ValidationError("Некорректные поля встречи.")
        changes = dict(data)
        for field in ("start", "end"):
            if field not in changes:
                continue
            value = datetime.fromisoformat(changes[field])
            if value.tzinfo is None:
                value = value.replace(tzinfo=self.tz)
            changes[field] = value.astimezone(self.tz).isoformat(timespec="minutes")
        candidate = {**meeting, **changes}
        start = datetime.fromisoformat(candidate["start"])
        end = datetime.fromisoformat(candidate["end"])
        if end <= start:
            raise ValidationError("Окончание встречи должно быть позже начала.")
        if end - start > timedelta(days=7):
            raise ValidationError("Встреча не может длиться больше 7 суток.")

        schedule_changed = any(candidate.get(field) != meeting.get(field) for field in ("start", "end"))
        delivery_changed = any(
            candidate.get(field) != meeting.get(field) for field in ("title", "start", "end", "participants")
        )
        if schedule_changed:
            changes.update(status="planned", closure_state="neutral", followup_reminded_at=None)

        if self.calendar.enabled and meeting.get("calendar_event_id"):
            event_id, url = await self.calendar.update(
                meeting["calendar_event_id"], meeting["uid"], candidate["title"],
                candidate["start"], candidate["end"], self._description(candidate),
            )
            changes.update(calendar_event_id=event_id, calendar_url=url, calendar_error=None)

        updated = self.db.ops.update(
            "meeting", meeting_id, changes, actor_id=actor_id, source=source,
            expected_version=expected_version,
        )
        if delivery_changed or not updated.get("calendar_event_id"):
            return await self._setup_calendar_and_invitations(
                updated, actor_id, source, resend=delivery_changed,
            )
        return updated

    async def reschedule(self, meeting_id, start, end, actor_id=None):
        meeting = self.db.ops.require("meeting", meeting_id)
        return await self.update(
            meeting_id, {"start": start, "end": end}, meeting["version"],
            actor_id=actor_id, source="command:meeting",
        )

    async def cancel(
        self, meeting_id, actor_id=None, expected_version=None, source="confirm:meeting_cancel",
    ):
        meeting = self.db.ops.require("meeting", meeting_id)
        if expected_version is not None:
            if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1:
                raise ValidationError("Укажите актуальную версию встречи.")
            if meeting["version"] != expected_version:
                raise ConflictError("meeting", meeting_id, meeting)
        if meeting["status"] == "cancelled":
            raise ValidationError("Встреча уже отменена.")
        if self.calendar.enabled and meeting.get("calendar_event_id"):
            await self.calendar.delete(meeting["calendar_event_id"], meeting["uid"])
        recipients = [
            item for item in meeting.get("invitations") or []
            if item.get("state") == "sent" and item.get("email")
        ]
        cancel_results = await self.mailer.send(meeting, recipients, method="CANCEL") if recipients else []
        updated = self.db.ops.update("meeting", meeting_id, {
            "status": "cancelled", "closure_state": "neutral", "followup_reminded_at": None,
        }, actor_id=actor_id, source=source, expected_version=meeting["version"])
        return updated, cancel_results

    def recipients_for(self, meeting):
        """Обязательные чаты итогов: настройки встречи, её чат и чат руководителей."""
        recipients = list(meeting.get("delivery_chat_ids") or [])
        if meeting.get("chat_id") is not None:
            recipients.append(meeting["chat_id"])
        heads = self.db.one("SELECT chat_id FROM chats WHERE kind='heads'")
        if heads:
            recipients.append(heads["chat_id"])
        return list(dict.fromkeys(recipients))

    def save_followup(
        self, meeting_id, summary, decisions, tasks, state, expected_version,
        actor_id=None, source="miniapp:followup",
    ):
        """Сохранить ручную редакцию итогов без разбора ИИ и отправки сообщений."""
        meeting = self.db.ops.require("meeting", meeting_id)
        if meeting["status"] == "cancelled":
            raise ValidationError("Встреча отменена: фоллоу-ап не требуется.")
        summary = summary.strip() if isinstance(summary, str) else ""
        if not summary:
            raise ValidationError("Введите текст итогов встречи.")
        if state not in ("draft", "ready"):
            raise ValidationError("Фоллоу-ап можно сохранить черновиком или готовым к доставке.")
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise ValidationError("Укажите актуальную версию фоллоу-апа.")

        existing = latest_followup(self.db, meeting_id)
        if existing and existing["version"] != expected_version:
            raise ConflictError("followup", existing["id"], existing)
        if not existing and expected_version != 0:
            raise ValidationError("Фоллоу-ап ещё не создан. Обновите карточку встречи.")

        recipients = self.recipients_for(meeting)
        content_changed = not existing or any(
            existing.get(field) != value for field, value in (
                ("summary", summary), ("decisions", decisions), ("tasks", tasks),
                ("recipients", recipients),
            )
        )
        editor_state = "draft" if existing and existing["state"] == "draft" else "ready"
        if existing and not content_changed and state == editor_state:
            return existing

        deliveries = (
            [{"chat_id": chat_id, "state": "pending"} for chat_id in recipients]
            if content_changed else existing.get("deliveries") or []
        )
        data = {
            "meeting_id": meeting_id, "summary": summary, "decisions": decisions, "tasks": tasks,
            "recipients": recipients, "deliveries": deliveries,
            "links": re.findall(r"https?://\S+", summary), "state": state,
            "pending_review": existing.get("pending_review", 0) if existing else 0,
        }
        if existing:
            updated = self.db.ops.update(
                "followup", existing["id"], data, actor_id=actor_id, source=source,
                expected_version=existing["version"],
            )
        else:
            updated = self.db.ops.create(
                "followup", data, actor_id=actor_id, source=source,
            )
        self.sync(now=self.now(), mark_reminders=False)
        return updated

    def start_followup(self, meeting_id, summary, recipients, actor_id=None):
        meeting = self.db.ops.require("meeting", meeting_id)
        recipients = list(dict.fromkeys(int(chat_id) for chat_id in recipients if chat_id is not None))
        existing = latest_followup(self.db, meeting_id)
        data = {
            "meeting_id": meeting_id, "summary": summary, "recipients": recipients,
            "deliveries": [{"chat_id": chat_id, "state": "pending"} for chat_id in recipients],
            "decisions": [], "tasks": [], "links": re.findall(r"https?://\S+", summary),
            "pending_review": 0, "state": "draft", "author_user_id": actor_id,
        }
        if existing:
            return self.db.ops.update(
                "followup", existing["id"], data, actor_id=actor_id, source="command:followup",
                expected_version=existing["version"],
            )
        return self.db.ops.create("followup", data, actor_id=actor_id, source="command:followup")

    def finish_followup(self, followup_id, decisions, tasks, pending_review, actor_id=None):
        followup = self.db.ops.require("followup", followup_id)
        return self.db.ops.update("followup", followup_id, {
            "decisions": decisions, "tasks": tasks, "pending_review": pending_review, "state": "ready",
        }, actor_id=actor_id, source="command:followup", expected_version=followup["version"])

    @staticmethod
    def followup_text(meeting, followup):
        lines = [f'Фоллоу-ап {meeting["uid"]} · {meeting["title"]}', "", followup["summary"]]
        if followup.get("decisions"):
            lines.extend(["", "Решения:"] + [f'• {item}' for item in followup["decisions"]])
        if followup.get("tasks"):
            lines.extend(["", "Поручения:"] + [f'• {item}' for item in followup["tasks"]])
        return "\n".join(lines)

    async def deliver(self, bot, followup_id, actor_id=None):
        followup = self.db.ops.require("followup", followup_id)
        meeting = self.db.ops.require("meeting", followup["meeting_id"])
        deliveries = []
        for item in followup.get("deliveries") or []:
            if item.get("state") == "delivered":
                deliveries.append(item)
                continue
            try:
                sent = await bot.send_message(
                    item["chat_id"], self.followup_text(meeting, followup)[:4000], disable_web_page_preview=True,
                )
                deliveries.append({
                    **item, "state": "delivered", "delivered_at": now_iso(),
                    "message_id": getattr(sent, "message_id", None), "error": None,
                })
            except Exception as exc:
                deliveries.append({**item, "state": "error", "error": str(exc)[:300]})
        states = {item["state"] for item in deliveries}
        if not deliveries:
            state = "ready"
        elif states == {"delivered"}:
            state = "delivered"
        elif "delivered" in states:
            state = "partial"
        elif "error" in states:
            state = "error"
        else:
            state = "ready"
        updated = self.db.ops.update("followup", followup_id, {
            "deliveries": deliveries, "state": state,
        }, actor_id=actor_id, source="delivery:telegram", expected_version=followup["version"])
        self.sync(now=self.now(), mark_reminders=False)
        return updated

    def resolve_review(self, followup_id, actor_id=None):
        followup = self.db.ops.require("followup", followup_id)
        if not followup.get("pending_review"):
            return followup
        updated = self.db.ops.update("followup", followup_id, {
            "pending_review": max(0, followup["pending_review"] - 1),
        }, actor_id=actor_id, source="review:followup", expected_version=followup["version"])
        self.sync(now=self.now(), mark_reminders=False)
        return updated

    def sync(self, now=None, mark_reminders=True):
        now = now or self.now()
        reminder_hours = self.cfg.get("reminder_hours", 2)
        deadline_hours = self.cfg.get("deadline_hours", 24)
        reminders, changed = [], []
        for meeting in self.db.ops.list("meeting", limit=1000):
            if meeting["status"] == "cancelled":
                continue
            followup = latest_followup(self.db, meeting["uid"])
            closure, reminder = closure_for(meeting, followup, now, reminder_hours, deadline_hours)
            ended = False
            if meeting.get("end"):
                end = datetime.fromisoformat(meeting["end"])
                if end.tzinfo is None:
                    end = end.replace(tzinfo=self.tz)
                ended = end.astimezone(self.tz) <= now
            status = "done" if ended else "planned"
            values = {}
            if meeting.get("closure_state") != closure:
                values["closure_state"] = closure
            if meeting.get("status") != status:
                values["status"] = status
            if reminder:
                reminders.append(meeting["uid"])
                if mark_reminders:
                    values["followup_reminded_at"] = now.isoformat(timespec="seconds")
            if values:
                changed.append(self.db.ops.update(
                    "meeting", meeting["uid"], values, actor_id=None, source="scheduler:meeting_closure",
                    expected_version=meeting["version"],
                ))
        return {"changed": changed, "reminders": reminders}
