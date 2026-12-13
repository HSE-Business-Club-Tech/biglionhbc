"""Изолированные проверки SpeechKit без сети и реальных ключей."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from bot.voice import ObjectStorage, SpeechKit, SpeechKitError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class FakeStorage:
    configured = True
    prefix = "voice"

    def __init__(self):
        self.uploads = []
        self.deleted = []

    def upload(self, path, key):
        self.uploads.append((path, key))
        return f"https://storage.yandexcloud.net/test-bucket/{key}"

    def delete(self, key):
        self.deleted.append(key)


class SpeechKitTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audio = Path(self.tmp.name) / "voice.ogg"
        self.audio.write_bytes(b"OggS" + b"test-audio")
        self.cfg = {"api_key": "test-secret-key", "timeout_sec": 1}

    def tearDown(self):
        self.tmp.cleanup()

    async def test_api_key_ogg_request_and_result(self):
        with patch("urllib.request.urlopen", return_value=FakeResponse({"result": "  текст встречи  "})) as urlopen:
            text = await SpeechKit(self.cfg).transcribe(str(self.audio), duration=12, file_size=100)
        self.assertEqual(text, "текст встречи")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Api-Key test-secret-key")
        self.assertEqual(request.data, self.audio.read_bytes())
        self.assertIn("format=oggopus", request.full_url)
        self.assertIn("lang=ru-RU", request.full_url)
        self.assertNotIn("folderId", request.full_url)

    async def test_missing_key_and_long_limits_do_not_call_network(self):
        with patch("urllib.request.urlopen") as urlopen:
            with self.assertRaisesRegex(SpeechKitError, "не настроен"):
                await SpeechKit({}).transcribe(str(self.audio))
            with self.assertRaisesRegex(SpeechKitError, "Object Storage"):
                await SpeechKit(self.cfg).transcribe(str(self.audio), duration=31)
            with self.assertRaisesRegex(SpeechKitError, "Object Storage"):
                await SpeechKit(self.cfg).transcribe(str(self.audio), file_size=1_048_577)
            with self.assertRaisesRegex(SpeechKitError, "длиннее 4 часов"):
                await SpeechKit(self.cfg, FakeStorage()).transcribe(str(self.audio), duration=14_401)
            with self.assertRaisesRegex(SpeechKitError, "20 МБ"):
                await SpeechKit(self.cfg, FakeStorage()).transcribe(str(self.audio), file_size=20_971_521)
        self.assertEqual(urlopen.call_count, 0)

    async def test_rejects_non_ogg_and_empty_result(self):
        self.audio.write_bytes(b"not-ogg")
        with self.assertRaisesRegex(SpeechKitError, "OggOpus"):
            await SpeechKit(self.cfg).transcribe(str(self.audio))
        self.audio.write_bytes(b"OggS" + b"test-audio")
        with patch("urllib.request.urlopen", return_value=FakeResponse({"result": "  "})):
            with self.assertRaisesRegex(SpeechKitError, "не нашёл речь"):
                await SpeechKit(self.cfg).transcribe(str(self.audio))

    async def test_http_and_api_errors_are_safe(self):
        error = urllib.error.HTTPError(self.audio.as_uri(), 403, "Forbidden", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(SpeechKitError) as caught:
                await SpeechKit(self.cfg).transcribe(str(self.audio))
        self.assertIn("ai.speechkit-stt.user", str(caught.exception))
        self.assertNotIn("test-secret-key", str(caught.exception))
        with patch("urllib.request.urlopen", return_value=FakeResponse({"error_code": 400, "error_message": "bad"})):
            with self.assertRaisesRegex(SpeechKitError, "не смог распознать"):
                await SpeechKit(self.cfg).transcribe(str(self.audio))

    async def test_long_audio_uses_private_storage_polls_and_deletes_object(self):
        storage = FakeStorage()
        responses = [
            FakeResponse({"done": False, "id": "operation-1"}),
            FakeResponse({"done": False, "id": "operation-1"}),
            FakeResponse({
                "done": True,
                "response": {"chunks": [
                    {"alternatives": [{"text": "Первый фрагмент."}]},
                    {"alternatives": [{"text": "Второй фрагмент."}]},
                ]},
            }),
        ]
        cfg = {**self.cfg, "poll_interval_sec": 0}
        with patch("urllib.request.urlopen", side_effect=responses) as urlopen:
            text = await SpeechKit(cfg, storage).transcribe(str(self.audio), duration=65, file_size=100)
        self.assertEqual(text, "Первый фрагмент.\nВторой фрагмент.")
        self.assertEqual(len(storage.uploads), 1)
        self.assertEqual(storage.deleted, [storage.uploads[0][1]])
        self.assertEqual(urlopen.call_count, 3)
        start_request = urlopen.call_args_list[0].args[0]
        body = json.loads(start_request.data)
        self.assertEqual(body["audio"]["uri"], f"https://storage.yandexcloud.net/test-bucket/{storage.uploads[0][1]}")
        self.assertEqual(body["config"]["specification"]["audioEncoding"], "OGG_OPUS")
        self.assertTrue(body["config"]["specification"]["literature_text"])
        self.assertEqual(start_request.get_header("Authorization"), "Api-Key test-secret-key")

    async def test_long_audio_deletes_object_after_recognition_error(self):
        storage = FakeStorage()
        responses = [
            FakeResponse({"done": False, "id": "operation-2"}),
            FakeResponse({"done": True, "error": {"code": 500, "message": "internal"}}),
        ]
        with patch("urllib.request.urlopen", side_effect=responses):
            with self.assertRaisesRegex(SpeechKitError, "код 500"):
                await SpeechKit(self.cfg, storage).transcribe(str(self.audio), duration=65, file_size=100)
        self.assertEqual(storage.deleted, [storage.uploads[0][1]])

    async def test_long_audio_auth_error_does_not_expose_secret(self):
        storage = FakeStorage()
        error = urllib.error.HTTPError(self.audio.as_uri(), 403, "Forbidden", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(SpeechKitError) as caught:
                await SpeechKit(self.cfg, storage).transcribe(str(self.audio), duration=65, file_size=100)
        self.assertIn("storage.editor", str(caught.exception))
        self.assertNotIn("test-secret-key", str(caught.exception))
        self.assertEqual(storage.deleted, [storage.uploads[0][1]])


class ObjectStorageTest(unittest.TestCase):
    def setUp(self):
        self.storage = ObjectStorage({
            "bucket": "club-bucket",
            "access_key_id": "test-access-key",
            "secret_access_key": "test-storage-secret",
            "region": "ru-central1",
        })

    @patch("bot.voice.datetime")
    def test_upload_uses_sigv4_and_canonical_uri(self, datetime_mock):
        datetime_mock.now.return_value = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "voice.ogg"
            audio.write_bytes(b"OggS test")
            with patch("urllib.request.urlopen", return_value=FakeResponse({})) as urlopen:
                uri = self.storage.upload(audio, "voice/test file#1.ogg")
        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://storage.yandexcloud.net/club-bucket/voice/test%20file%231.ogg",
        )
        self.assertEqual(uri, request.full_url)
        self.assertEqual(request.method, "PUT")
        self.assertEqual(request.data, b"OggS test")
        payload_hash = hashlib.sha256(b"OggS test").hexdigest()
        canonical_headers = (
            "content-type:audio/ogg\n"
            "host:storage.yandexcloud.net\n"
            f"x-amz-content-sha256:{payload_hash}\n"
            "x-amz-date:20261213T120000Z\n"
        )
        canonical_request = "\n".join([
            "PUT", "/club-bucket/voice/test%20file%231.ogg", "", canonical_headers,
            "content-type;host;x-amz-content-sha256;x-amz-date", payload_hash,
        ])
        scope = "20261213/ru-central1/s3/aws4_request"
        string_to_sign = "\n".join([
            "AWS4-HMAC-SHA256", "20261213T120000Z", scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ])

        def sign(key, value):
            return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()

        date_key = sign(b"AWS4test-storage-secret", "20261213")
        region_key = sign(date_key, "ru-central1")
        service_key = sign(region_key, "s3")
        signing_key = sign(service_key, "aws4_request")
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256,
        ).hexdigest()
        authorization = request.get_header("Authorization")
        self.assertIn(f"Credential=test-access-key/{scope}", authorization)
        self.assertIn(f"Signature={signature}", authorization)
        self.assertNotIn("test-storage-secret", authorization)

    def test_delete_has_no_body_and_errors_hide_secret(self):
        with patch("urllib.request.urlopen", return_value=FakeResponse({})) as urlopen:
            self.storage.delete("voice/test file.ogg")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.method, "DELETE")
        self.assertIsNone(request.data)
        self.assertEqual(
            request.full_url,
            "https://storage.yandexcloud.net/club-bucket/voice/test%20file.ogg",
        )
        self.assertNotIn("test-storage-secret", request.get_header("Authorization"))
        error = urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.storage.delete("voice/test file.ogg")
        self.assertNotIn("test-storage-secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
