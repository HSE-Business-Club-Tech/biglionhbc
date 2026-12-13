"""Короткие голосовые Telegram → Yandex SpeechKit API v1 и локальные расшифровки.

Синхронный API принимает OggOpus до 30 секунд и 1 МБ. Аудио не сохраняется:
на диске остаётся только текст в SQLite. Повторное использование текста не вызывает API.
"""
from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .db import now_iso


class SpeechKitError(RuntimeError):
    """Ошибка распознавания, безопасная для показа пользователю."""


class SpeechKit:
    def __init__(self, cfg: dict):
        self.api_key = (cfg.get("api_key") or "").strip()
        self.url = cfg.get("url") or "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize"
        self.language = cfg.get("language", "ru-RU")
        self.max_duration = float(cfg.get("max_duration_sec", 30))
        self.max_bytes = int(cfg.get("max_bytes", 1_048_576))
        self.timeout = float(cfg.get("timeout_sec", 45))

    def _validate(self, path: Path, duration=None, file_size=None):
        if not self.api_key or self.api_key.startswith(("123456", "AQVN...")):
            raise SpeechKitError(
                "Yandex SpeechKit не настроен: добавьте speechkit.api_key в config.yaml. "
                "Сервисному аккаунту нужна роль ai.speechkit-stt.user."
            )
        if duration is not None and float(duration) > self.max_duration:
            raise SpeechKitError(
                f"Запись длиннее {int(self.max_duration)} секунд. Сейчас поддерживаются только короткие "
                "голосовые OggOpus; длинные записи через Object Storage подключаются отдельно."
            )
        if file_size is not None and int(file_size) > self.max_bytes:
            raise SpeechKitError("Аудиофайл больше 1 МБ и не поддерживается синхронным SpeechKit API.")
        size = path.stat().st_size
        if size > self.max_bytes:
            raise SpeechKitError("Аудиофайл больше 1 МБ и не поддерживается синхронным SpeechKit API.")
        with path.open("rb") as audio:
            if audio.read(4) != b"OggS":
                raise SpeechKitError("SpeechKit API v1 принимает здесь только голосовые в формате OggOpus.")

    def _request(self, path: Path) -> str:
        query = urllib.parse.urlencode({"lang": self.language, "format": "oggopus", "topic": "general"})
        request = urllib.request.Request(
            self.url + ("&" if "?" in self.url else "?") + query,
            data=path.read_bytes(),
            headers={
                "Authorization": f"Api-Key {self.api_key}",
                "Content-Type": "application/octet-stream",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            suffix = ""
            if exc.code in (401, 403):
                suffix = " Проверьте роль ai.speechkit-stt.user и область действия API-ключа."
            raise SpeechKitError(f"Yandex SpeechKit вернул HTTP {exc.code}.{suffix}") from None
        except (urllib.error.URLError, TimeoutError):
            raise SpeechKitError("Yandex SpeechKit временно недоступен. Повторите команду позже.") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SpeechKitError("Yandex SpeechKit вернул некорректный ответ.") from None
        if payload.get("error_code") is not None:
            raise SpeechKitError("Yandex SpeechKit не смог распознать запись. Проверьте формат и попробуйте снова.")
        text = payload.get("result")
        if not isinstance(text, str) or not text.strip():
            raise SpeechKitError("SpeechKit не нашёл речь в записи. Расшифровка не сохранена.")
        return text.strip()

    async def transcribe(self, path: str, *, duration=None, file_size=None) -> str:
        audio_path = Path(path)
        self._validate(audio_path, duration=duration, file_size=file_size)
        return await asyncio.to_thread(self._request, audio_path)


def get_transcription(db, chat_id: int, message_id: int):
    return db.one(
        "SELECT * FROM voice_transcriptions WHERE chat_id=? AND message_id=?", chat_id, message_id,
    )


def save_transcription(db, source, text: str):
    """Идемпотентно сохраняет текст исходного Telegram-сообщения."""
    media = source.voice or source.audio
    db.x(
        """INSERT OR IGNORE INTO voice_transcriptions
           (chat_id,message_id,user_id,file_unique_id,duration,text,created_at)
           VALUES (?,?,?,?,?,?,?)""",
        source.chat_id, source.message_id,
        source.from_user.id if getattr(source, "from_user", None) else None,
        getattr(media, "file_unique_id", None), getattr(media, "duration", None),
        text.strip(), now_iso(),
    )
    row = get_transcription(db, source.chat_id, source.message_id)
    return {**row, "voice_id": f'V{row["id"]}'}


def save_analysis(db, voice_row_id: int, analysis: dict):
    db.x(
        "UPDATE voice_transcriptions SET analysis_json=?, analyzed_at=? WHERE id=?",
        json.dumps(analysis, ensure_ascii=False), now_iso(), voice_row_id,
    )


def save_followup(db, voice_row_id: int, followup_id: str):
    db.x(
        "UPDATE voice_transcriptions SET followup_id=?, analyzed_at=? WHERE id=?",
        followup_id, now_iso(), voice_row_id,
    )


def voice_result(row) -> dict | None:
    if not row or not row.get("analysis_json"):
        return None
    return json.loads(row["analysis_json"])
