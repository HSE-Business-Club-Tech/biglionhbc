"""Изолированные проверки SpeechKit без сети и реальных ключей."""
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from bot.voice import SpeechKit, SpeechKitError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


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

    async def test_missing_key_and_limits_do_not_call_network(self):
        with patch("urllib.request.urlopen") as urlopen:
            with self.assertRaisesRegex(SpeechKitError, "не настроен"):
                await SpeechKit({}).transcribe(str(self.audio))
            with self.assertRaisesRegex(SpeechKitError, "длиннее 30 секунд"):
                await SpeechKit(self.cfg).transcribe(str(self.audio), duration=31)
            with self.assertRaisesRegex(SpeechKitError, "больше 1 МБ"):
                await SpeechKit(self.cfg).transcribe(str(self.audio), file_size=1_048_577)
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


if __name__ == "__main__":
    unittest.main()
