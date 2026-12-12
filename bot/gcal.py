"""Яндекс Календарь через CalDAV.

Историческое имя файла сохранено для совместимости импортов. Сетевое подключение
создаётся только при вызове операции, поэтому тесты и локальный импорт не ходят в сеть.
Приглашения участникам отправляет отдельный SMTP-модуль, а не CalDAV-сервер.
"""
import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


class Calendar:
    def __init__(self, cfg: dict, tz: str):
        self.cfg = cfg or {}
        self.tz = ZoneInfo(tz)
        self.enabled = all(self.cfg.get(key) for key in ("url", "user", "password", "calendar"))
        self.default_minutes = self.cfg.get("default_duration_min", 60)
        if not self.enabled:
            logging.getLogger("clubbot").warning("Яндекс CalDAV не настроен: встречи сохраняются только локально")

    def _dt(self, value) -> datetime:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
        return result.replace(tzinfo=self.tz) if result.tzinfo is None else result.astimezone(self.tz)

    def _calendar(self):
        import caldav

        client = caldav.DAVClient(
            url=self.cfg["url"], username=self.cfg["user"], password=self.cfg["password"],
        )
        calendars = client.principal().calendars()
        wanted = self.cfg["calendar"].casefold()
        for calendar in calendars:
            if (calendar.name or "").casefold() == wanted:
                return calendar
        raise RuntimeError(f'Календарь «{self.cfg["calendar"]}» не найден в Яндекс-аккаунте.')

    def _create(self, title, start, end, description, uid=None):
        starts = self._dt(start)
        ends = self._dt(end) if end else starts + timedelta(minutes=self.default_minutes)
        event = self._calendar().save_event(
            uid=uid, dtstart=starts, dtend=ends, summary=title, description=description or "",
        )
        return str(event.url), str(event.url)

    async def create(self, title, start, end=None, description="", uid=None):
        if not self.enabled:
            return None, None
        return await asyncio.to_thread(self._create, title, start, end, description, uid)

    def _event(self, event_id=None, uid=None):
        import caldav

        calendar = self._calendar()
        if event_id:
            event = caldav.Event(client=calendar.client, url=event_id, parent=calendar)
            event.load()
            return event
        if uid:
            return calendar.event_by_uid(uid)
        raise ValueError("Для изменения события нужен URL или UID.")

    def _update(self, event_id, uid, title, start, end, description):
        event = self._event(event_id, uid)
        starts = self._dt(start)
        ends = self._dt(end) if end else starts + timedelta(minutes=self.default_minutes)
        component = event.icalendar_component
        component["SUMMARY"] = title
        component["DESCRIPTION"] = description or ""
        component["DTSTART"].dt = starts
        component["DTEND"].dt = ends
        event.save()
        return str(event.url), str(event.url)

    async def update(self, event_id, uid, title, start, end=None, description=""):
        if not self.enabled:
            return event_id, event_id
        return await asyncio.to_thread(self._update, event_id, uid, title, start, end, description)

    def _delete(self, event_id, uid):
        self._event(event_id, uid).delete()

    async def delete(self, event_id=None, uid=None):
        if not self.enabled or not (event_id or uid):
            return
        await asyncio.to_thread(self._delete, event_id, uid)

    @staticmethod
    def _iso(value):
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    def _upcoming(self, days):
        now = datetime.now(self.tz)
        events = self._calendar().date_search(start=now, end=now + timedelta(days=days), expand=False)
        result = []
        for event in events:
            component = event.icalendar_component
            starts = component.get("DTSTART")
            ends = component.get("DTEND")
            if not starts:
                continue
            result.append({
                "title": str(component.get("SUMMARY", "")),
                "start": self._iso(starts.dt),
                "end": self._iso(ends.dt) if ends else None,
                "calendar_url": str(event.url),
            })
        return sorted(result, key=lambda item: item["start"])

    async def upcoming(self, days=14):
        if not self.enabled:
            return []
        return await asyncio.to_thread(self._upcoming, days)
