"""Персональные календарные приглашения через клубную Яндекс Почту."""
import asyncio
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from zoneinfo import ZoneInfo


def _escape(value):
    return str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _utc(value, tz):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _fold_line(line, limit=75):
    """RFC 5545: строки не длиннее 75 октетов, продолжение начинается с пробела."""
    parts, current = [], ""
    for char in line:
        if current and len((current + char).encode("utf-8")) > limit:
            parts.append(current)
            current = " " + char
        else:
            current += char
    parts.append(current)
    return "\r\n".join(parts)


def build_ics(meeting, recipients, organizer, tz_name="Europe/Moscow", method="REQUEST", sequence=0):
    """Один UID связывает событие CalDAV и письма; список ATTENDEE не является рассылкой."""
    tz = ZoneInfo(tz_name)
    lines = [
        "BEGIN:VCALENDAR", "PRODID:-//HSE Business Club//Big Lion//RU", "VERSION:2.0",
        "CALSCALE:GREGORIAN", f"METHOD:{method}", "BEGIN:VEVENT",
        f'UID:{meeting["uid"]}@biglionhbc', f"DTSTAMP:{_utc(datetime.now(timezone.utc).isoformat(), tz)}",
        f'DTSTART:{_utc(meeting["start"], tz)}', f'DTEND:{_utc(meeting["end"], tz)}',
        f'SUMMARY:{_escape(meeting["title"])}',
        f'DESCRIPTION:{_escape(meeting.get("description") or "Встреча Бизнес-клуба ВШЭ")}',
        f'ORGANIZER;CN={_escape(organizer)}:mailto:{organizer}', f"SEQUENCE:{sequence}",
    ]
    if method == "CANCEL":
        lines.append("STATUS:CANCELLED")
    for person in recipients:
        lines.append(
            f'ATTENDEE;CN={_escape(person.get("name") or person["handle"])};RSVP=TRUE:mailto:{person["email"]}'
        )
    lines.extend(["END:VEVENT", "END:VCALENDAR"])
    return "\r\n".join(_fold_line(line) for line in lines) + "\r\n"


class InvitationMailer:
    def __init__(self, cfg, tz_name="Europe/Moscow"):
        self.cfg = cfg or {}
        self.tz_name = tz_name
        self.enabled = all(self.cfg.get(key) for key in ("host", "user", "password", "from"))

    def _send_one(self, meeting, recipient, recipients, method, sequence):
        organizer = self.cfg["from"]
        ics = build_ics(meeting, recipients, organizer, self.tz_name, method, sequence)
        message = EmailMessage()
        message["Subject"] = ("Отмена: " if method == "CANCEL" else "Приглашение: ") + meeting["title"]
        message["From"] = formataddr((self.cfg.get("from_name", "Бизнес-клуб ВШЭ · Большой Лев"), organizer))
        message["To"] = recipient["email"]
        message.set_content(
            f'{meeting["title"]}\n{meeting["start"]}\n\nКалендарное приглашение во вложении.'
            if method != "CANCEL" else f'Встреча «{meeting["title"]}» отменена.'
        )
        message.add_attachment(
            ics.encode("utf-8"), maintype="text", subtype="calendar",
            params={"method": method, "charset": "utf-8"}, filename="invite.ics",
        )
        with smtplib.SMTP_SSL(self.cfg["host"], int(self.cfg.get("port", 465)), timeout=30) as smtp:
            smtp.login(self.cfg["user"], self.cfg["password"])
            smtp.send_message(message, from_addr=organizer, to_addrs=[recipient["email"]])

    async def send(self, meeting, recipients, method="REQUEST", sequence=0):
        """Отправляет отдельное письмо каждому явно переданному получателю."""
        results = []
        for recipient in recipients:
            if not self.enabled:
                results.append({**recipient, "state": "error", "error": "SMTP не настроен"})
                continue
            try:
                await asyncio.to_thread(self._send_one, meeting, recipient, recipients, method, sequence)
                results.append({**recipient, "state": "sent", "error": None})
            except Exception as exc:
                results.append({**recipient, "state": "error", "error": str(exc)[:300]})
        return results
