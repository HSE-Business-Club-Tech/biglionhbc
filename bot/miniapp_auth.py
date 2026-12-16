"""Проверка Telegram Mini App initData и принадлежности пользователя Клубу."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


class MiniAppAuthError(Exception):
    def __init__(self, message="Не удалось подтвердить запуск через Telegram.", status=401):
        super().__init__(message)
        self.status = status


class MiniAppAuth:
    """Проверяет подпись, свежесть initData и наличие пользователя в Клубе."""

    def __init__(self, db, bot_token, max_age_seconds=24 * 60 * 60, clock=time.time):
        self.db = db
        self.bot_token = bot_token or ""
        self.max_age_seconds = int(max_age_seconds)
        self.clock = clock

    def authenticate(self, init_data):
        if not self.bot_token:
            raise MiniAppAuthError("Проверка Mini App не настроена на сервере.", status=503)
        if not isinstance(init_data, str) or not init_data or len(init_data) > 16 * 1024:
            raise MiniAppAuthError()
        try:
            pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
        except ValueError as exc:
            raise MiniAppAuthError() from exc
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise MiniAppAuthError()
            fields[key] = value
        received_hash = fields.pop("hash", None)
        if not received_hash:
            raise MiniAppAuthError()

        data_check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
        secret = hmac.new(b"WebAppData", self.bot_token.encode("utf-8"), hashlib.sha256).digest()
        expected = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            raise MiniAppAuthError()

        try:
            auth_date = int(fields.get("auth_date", ""))
        except (TypeError, ValueError) as exc:
            raise MiniAppAuthError() from exc
        age = int(self.clock()) - auth_date
        if age > self.max_age_seconds or age < -300:
            raise MiniAppAuthError("Сессия запуска устарела. Откройте Mini App из Telegram заново.")

        try:
            user = json.loads(fields.get("user", ""))
        except (TypeError, ValueError) as exc:
            raise MiniAppAuthError() from exc
        user_id = user.get("id") if isinstance(user, dict) else None
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id < 1:
            raise MiniAppAuthError()
        person = self.db.one(
            "SELECT user_id,username,name FROM people WHERE user_id=? AND archived_at IS NULL", user_id,
        )
        if not person:
            raise MiniAppAuthError(
                "Бот пока не знает этого пользователя. Сначала напишите сообщение в рабочем чате Клуба.",
                status=403,
            )
        return {
            "user_id": user_id,
            "username": user.get("username") or person["username"],
            "name": user.get("first_name") or person["name"],
        }
