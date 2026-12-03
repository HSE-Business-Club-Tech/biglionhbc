"""Google Календарь: создание событий через сервисный аккаунт.

Календарь клуба нужно расшарить на e-mail сервисного аккаунта с правом «Вносить изменения в мероприятия».
Приглашать участников по e-mail сервисный аккаунт без делегирования домена не может,
поэтому участники пишутся в описание, а ссылка на событие уходит в чат.
"""
import asyncio
from datetime import datetime, timedelta

from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]


class Calendar:
    def __init__(self, cfg: dict, tz: str):
        import logging, os
        self.tz = tz
        self.enabled = bool(cfg.get("calendar_id")) and os.path.exists(cfg.get("service_account_file", ""))
        if not self.enabled:
            logging.getLogger("clubbot").warning("Google Календарь не подключён: нет calendar_id или файла сервисного аккаунта")
            return
        creds = service_account.Credentials.from_service_account_file(cfg["service_account_file"], scopes=SCOPES)
        self.api = build("calendar", "v3", credentials=creds, cache_discovery=False)
        self.calendar_id = cfg["calendar_id"]
        self.default_minutes = cfg.get("default_duration_min", 60)

    def _create(self, title, start, end, description):
        s = datetime.fromisoformat(start)
        e = datetime.fromisoformat(end) if end else s + timedelta(minutes=self.default_minutes)
        body = {
            "summary": title,
            "description": description,
            "start": {"dateTime": s.isoformat(), "timeZone": self.tz},
            "end": {"dateTime": e.isoformat(), "timeZone": self.tz},
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 60}, {"method": "popup", "minutes": 15}]},
        }
        ev = self.api.events().insert(calendarId=self.calendar_id, body=body).execute()
        return ev["id"], ev.get("htmlLink")

    async def create(self, title, start, end=None, description=""):
        if not self.enabled:
            return None, None
        return await asyncio.to_thread(self._create, title, start, end, description)

    def _upcoming(self, days):
        now = datetime.utcnow()
        r = self.api.events().list(
            calendarId=self.calendar_id, timeMin=now.isoformat() + "Z",
            timeMax=(now + timedelta(days=days)).isoformat() + "Z", singleEvents=True, orderBy="startTime", maxResults=50,
        ).execute()
        return [
            {"title": e.get("summary", ""), "start": e["start"].get("dateTime", e["start"].get("date")),
             "end": e["end"].get("dateTime", e["end"].get("date")), "calendar_url": e.get("htmlLink")}
            for e in r.get("items", [])
        ]

    async def upcoming(self, days=14):
        if not self.enabled:
            return []
        return await asyncio.to_thread(self._upcoming, days)
