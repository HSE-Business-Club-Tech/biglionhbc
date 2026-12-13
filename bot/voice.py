"""Голосовые Telegram → Yandex SpeechKit и локальные расшифровки.

Короткие OggOpus (до 30 секунд и 1 МБ) распознаются синхронно. Более длинные
записи временно загружаются в приватный Object Storage и обрабатываются через
асинхронный API v2. Временные аудио удаляются, текст остаётся в SQLite.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from .db import now_iso

log = logging.getLogger(__name__)


class SpeechKitError(RuntimeError):
    """Ошибка распознавания, безопасная для показа пользователю."""


class ObjectStorage:
    """Приватный S3-бакет и подпись AWS Signature V4 без внешних зависимостей."""

    def __init__(self, cfg: dict):
        self.bucket = (cfg.get("bucket") or "").strip()
        self.access_key_id = (cfg.get("access_key_id") or "").strip()
        self.secret_access_key = (cfg.get("secret_access_key") or "").strip()
        self.endpoint = (cfg.get("endpoint") or "https://storage.yandexcloud.net").rstrip("/")
        self.region = cfg.get("region") or "ru-central1"
        self.prefix = (cfg.get("prefix") or "voice").strip("/")
        self.timeout = float(cfg.get("timeout_sec", 60))

    @property
    def configured(self) -> bool:
        return bool(self.bucket and self.access_key_id and self.secret_access_key)

    def _request(self, method: str, key: str, body: bytes = b"", content_type: str | None = None):
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        host = urllib.parse.urlsplit(self.endpoint).netloc
        canonical_uri = f"/{urllib.parse.quote(self.bucket, safe='')}/{urllib.parse.quote(key, safe='/')}"
        payload_hash = hashlib.sha256(body).hexdigest()
        headers = {
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type:
            headers["content-type"] = content_type
        signed_names = sorted(headers)
        canonical_headers = "".join(f"{name}:{headers[name].strip()}\n" for name in signed_names)
        signed_headers = ";".join(signed_names)
        canonical_request = "\n".join([
            method, canonical_uri, "", canonical_headers, signed_headers, payload_hash,
        ])
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join([
            "AWS4-HMAC-SHA256", amz_date, scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ])

        def sign(secret: bytes, value: str) -> bytes:
            return hmac.new(secret, value.encode("utf-8"), hashlib.sha256).digest()

        date_key = sign(("AWS4" + self.secret_access_key).encode("utf-8"), date_stamp)
        region_key = sign(date_key, self.region)
        service_key = sign(region_key, "s3")
        signing_key = sign(service_key, "aws4_request")
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256,
        ).hexdigest()
        request_headers = {
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}"
            ),
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type:
            request_headers["Content-Type"] = content_type
        request = urllib.request.Request(
            self.endpoint + canonical_uri,
            data=body if method != "DELETE" else None,
            headers=request_headers,
            method=method,
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            response.read()
        return self.endpoint + canonical_uri

    def upload(self, path: Path, key: str) -> str:
        return self._request("PUT", key, path.read_bytes(), "audio/ogg")

    def delete(self, key: str):
        self._request("DELETE", key)


class SpeechKit:
    def __init__(self, cfg: dict, storage: ObjectStorage | None = None):
        self.api_key = (cfg.get("api_key") or "").strip()
        self.url = cfg.get("url") or "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize"
        self.async_url = cfg.get("async_url") or "https://transcribe.api.cloud.yandex.net/speech/stt/v2/longRunningRecognize"
        self.operation_url = cfg.get("operation_url") or "https://operation.api.cloud.yandex.net/operations"
        self.language = cfg.get("language", "ru-RU")
        self.max_duration = float(cfg.get("max_duration_sec", 30))
        self.max_bytes = int(cfg.get("max_bytes", 1_048_576))
        self.max_long_duration = float(cfg.get("max_long_duration_sec", 4 * 3600))
        # Стандартный Telegram Bot API не позволяет боту скачивать файлы больше 20 МБ.
        self.max_long_bytes = int(cfg.get("max_long_bytes", 20 * 1024 * 1024))
        self.timeout = float(cfg.get("timeout_sec", 45))
        self.poll_interval = float(cfg.get("poll_interval_sec", 5))
        self.max_wait = float(cfg.get("max_wait_sec", 3600))
        self.storage = storage

    def is_long(self, duration=None, file_size=None) -> bool:
        return bool(
            (duration is not None and float(duration) > self.max_duration)
            or (file_size is not None and int(file_size) > self.max_bytes)
        )

    def _validate(self, path: Path, duration=None, file_size=None):
        if not self.api_key or self.api_key.startswith(("123456", "AQVN...")):
            raise SpeechKitError(
                "Yandex SpeechKit не настроен: добавьте speechkit.api_key в config.yaml. "
                "Сервисному аккаунту нужна роль ai.speechkit-stt.user."
            )
        if duration is not None and float(duration) > self.max_long_duration:
            raise SpeechKitError("Запись длиннее 4 часов и не поддерживается SpeechKit.")
        if file_size is not None and int(file_size) > self.max_long_bytes:
            raise SpeechKitError(
                "Аудиофайл больше 20 МБ: стандартный Telegram Bot API не позволяет боту его скачать."
            )
        size = path.stat().st_size
        if size > self.max_long_bytes:
            raise SpeechKitError(
                "Аудиофайл больше 20 МБ: стандартный Telegram Bot API не позволяет боту его скачать."
            )
        with path.open("rb") as audio:
            if audio.read(4) != b"OggS":
                raise SpeechKitError("Сейчас поддерживаются голосовые и аудиофайлы в формате OggOpus.")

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

    def _json_request(self, url: str, payload: dict | None = None) -> dict:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={
                "Authorization": f"Api-Key {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST" if payload is not None else "GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            suffix = ""
            if exc.code in (401, 403):
                suffix = " Проверьте роли ai.speechkit-stt.user и storage.editor и область API-ключа."
            raise SpeechKitError(f"Yandex SpeechKit вернул HTTP {exc.code}.{suffix}") from None
        except (urllib.error.URLError, TimeoutError):
            raise SpeechKitError("Асинхронный SpeechKit временно недоступен. Повторите команду позже.") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SpeechKitError("Асинхронный SpeechKit вернул некорректный ответ.") from None

    def _start_long(self, uri: str) -> str:
        payload = self._json_request(self.async_url, {
            "config": {"specification": {
                "languageCode": self.language,
                "model": "general",
                "literature_text": True,
                "audioEncoding": "OGG_OPUS",
            }},
            "audio": {"uri": uri},
        })
        operation_id = payload.get("id")
        if not operation_id:
            raise SpeechKitError("SpeechKit не вернул идентификатор асинхронного распознавания.")
        return operation_id

    @staticmethod
    def _long_text(operation: dict) -> str:
        if operation.get("error"):
            code = operation["error"].get("code", "без кода")
            raise SpeechKitError(f"Асинхронное распознавание завершилось ошибкой (код {code}).")
        chunks = (operation.get("response") or {}).get("chunks") or []
        parts = []
        for chunk in chunks:
            alternatives = chunk.get("alternatives") or []
            if alternatives and (alternatives[0].get("text") or "").strip():
                parts.append(alternatives[0]["text"].strip())
        text = "\n".join(parts).strip()
        if not text:
            raise SpeechKitError("SpeechKit не нашёл речь в записи. Расшифровка не сохранена.")
        return text

    async def _transcribe_long(self, path: Path) -> str:
        if not self.storage or not self.storage.configured:
            raise SpeechKitError(
                "Для записей дольше 30 секунд или больше 1 МБ нужен приватный Object Storage. "
                "Заполните секцию object_storage в config.yaml и назначьте сервисному аккаунту роль storage.editor."
            )
        key = f"{self.storage.prefix}/{uuid.uuid4().hex}.ogg"
        try:
            try:
                uri = await asyncio.to_thread(self.storage.upload, path, key)
            except Exception:
                raise SpeechKitError(
                    "Не удалось загрузить аудио в Object Storage. Проверьте бакет, статический ключ и роль storage.editor."
                ) from None
            try:
                operation_id = await asyncio.to_thread(self._start_long, uri)
                deadline = time.monotonic() + self.max_wait
                while True:
                    operation = await asyncio.to_thread(
                        self._json_request, f"{self.operation_url}/{urllib.parse.quote(operation_id)}",
                    )
                    if operation.get("done"):
                        return self._long_text(operation)
                    if time.monotonic() >= deadline:
                        raise SpeechKitError(
                            "Распознавание заняло больше часа и было остановлено. Повторите команду позже."
                        )
                    await asyncio.sleep(self.poll_interval)
            finally:
                try:
                    await asyncio.to_thread(self.storage.delete, key)
                except Exception as exc:
                    # Правило жизненного цикла бакета удалит такой объект автоматически.
                    log.warning("Не удалось удалить временное голосовое из Object Storage: %s", type(exc).__name__)
        except SpeechKitError:
            raise
        except Exception:
            raise SpeechKitError("Не удалось завершить асинхронное распознавание. Повторите команду позже.") from None

    async def transcribe(self, path: str, *, duration=None, file_size=None) -> str:
        audio_path = Path(path)
        self._validate(audio_path, duration=duration, file_size=file_size)
        actual_size = audio_path.stat().st_size
        if not self.is_long(duration, file_size) and actual_size <= self.max_bytes:
            return await asyncio.to_thread(self._request, audio_path)
        return await self._transcribe_long(audio_path)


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
