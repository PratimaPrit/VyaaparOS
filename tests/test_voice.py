import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai import types
from starlette.websockets import WebSocketDisconnect

from server import main
from server.store import SQLiteStore
from server.workflows import Workflows

AUDIO = b"\x01\x00\xff\x7f" * 240


def content(**fields):
    return types.LiveServerMessage(server_content=types.LiveServerContent(**fields))


class FakeSession:
    def __init__(self):
        self.sent = []
        self.turns = [
            [
                content(input_transcription=types.Transcription(text="20 rice-5kg")),
                content(output_transcription=types.Transcription(text="20 bags of rice?")),
                content(
                    model_turn=types.Content(
                        parts=[
                            types.Part(
                                inline_data=types.Blob(
                                    data=AUDIO, mime_type="audio/pcm;rate=24000"
                                )
                            )
                        ]
                    )
                ),
                content(turn_complete=True),
            ]
        ]

    async def send_realtime_input(self, **kwargs):
        self.sent.append(kwargs)

    async def receive(self):
        if not self.turns:
            await asyncio.Event().wait()  # a live session blocks until the next turn
        for message in self.turns.pop(0):
            yield message


class FakeLive:
    def __init__(self, session):
        self.session = session
        self.calls = []

    def connect(self, model, config):
        self.calls.append((model, config))
        live = self

        class Connection:
            async def __aenter__(self):
                return live.session

            async def __aexit__(self, *exc):
                return False

        return Connection()


class Voice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = SQLiteStore(tmp.name + "/voice.db")
        self.session = FakeSession()
        self.live = FakeLive(self.session)
        live = self.live

        class FakeClient:
            def __init__(self, *args, **kwargs):
                self.aio = type("Aio", (), {"live": live})()

        for p in (
            patch.object(main, "store", store),
            patch.object(main, "service", Workflows(store)),
            patch("google.genai.Client", FakeClient),
            patch.dict(os.environ, {"LIVE_MODEL": "live-test-model", "LIVE_VOICE": "hi-IN:Kore"}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def token(self):
        return self.client.post(
            "/api/demo-session", json={"shop": "sharma", "role": "staff"}
        ).json()["token"]

    def test_reply_audio_and_transcripts_reach_browser(self):
        with self.client.websocket_connect("/api/voice") as ws:
            ws.send_json({"token": self.token()})
            self.assertEqual(ws.receive_json(), {"ready": True})
            ws.send_bytes(b"\x00\x00" * 160)
            self.assertEqual(ws.receive_json(), {"text": "20 rice-5kg"})
            self.assertEqual(ws.receive_json(), {"reply": "20 bags of rice?"})
            self.assertEqual(ws.receive_json(), {"rate": 24000})
            self.assertEqual(ws.receive_bytes(), AUDIO)
            self.assertEqual(ws.receive_json(), {"turn_complete": True})
            ws.send_text("end")
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        model, config = self.live.calls[0]
        self.assertEqual(model, "live-test-model")
        self.assertIn("output_audio_transcription", config)
        self.assertIn("owner approves", config["system_instruction"])
        vad = config["realtime_input_config"]["automatic_activity_detection"]
        self.assertEqual(vad["end_of_speech_sensitivity"], "END_SENSITIVITY_LOW")
        self.assertGreaterEqual(vad["silence_duration_ms"], 1000)
        self.assertEqual(
            config["speech_config"],
            {
                "language_code": "hi-IN",
                "voice_config": {"prebuilt_voice_config": {"voice_name": "Kore"}},
            },
        )
        self.assertEqual(self.session.sent[0]["audio"].mime_type, "audio/pcm;rate=16000")
        self.assertEqual(self.session.sent[-1], {"audio_stream_end": True})

    def test_bad_token_closes_socket(self):
        with self.assertNoLogs(main.logger, "WARNING"), self.client.websocket_connect("/api/voice") as ws:
            ws.send_json({"token": "forged"})
            self.assertIn("error", ws.receive_json())
            with self.assertRaises(WebSocketDisconnect) as closed:
                ws.receive_json()
            self.assertEqual(closed.exception.code, 1008)
        self.assertEqual(self.live.calls, [])

    def test_missing_live_model_is_reported(self):
        with patch.dict(os.environ, {"LIVE_MODEL": ""}):
            with self.client.websocket_connect("/api/voice") as ws:
                ws.send_json({"token": self.token()})
                self.assertIn("LIVE_MODEL", ws.receive_json()["error"])
                with self.assertRaises(WebSocketDisconnect) as closed:
                    ws.receive_json()
                self.assertEqual(closed.exception.code, 1008)
        self.assertEqual(self.live.calls, [])

    def test_garbage_first_frame_is_refused_without_traceback(self):
        for frame in ("not json", "[1, 2]", '{"token": 5}'):
            with self.assertNoLogs(main.logger, "WARNING"):
                with self.client.websocket_connect("/api/voice") as ws:
                    ws.send_text(frame)
                    self.assertIn("error", ws.receive_json())
                    with self.assertRaises(WebSocketDisconnect) as closed:
                        ws.receive_json()
                    self.assertEqual(closed.exception.code, 1008)
        self.assertEqual(self.live.calls, [])

    def test_second_session_for_same_user_is_refused(self):
        token = self.token()
        with self.client.websocket_connect("/api/voice") as first:
            first.send_json({"token": token})
            self.assertEqual(first.receive_json(), {"ready": True})
            with self.client.websocket_connect("/api/voice") as second:
                second.send_json({"token": token})
                self.assertIn("another tab", second.receive_json()["error"])
                with self.assertRaises(WebSocketDisconnect) as closed:
                    second.receive_json()
                self.assertEqual(closed.exception.code, 1008)
            first.send_text("end")
        self.assertEqual(len(self.live.calls), 1)
        # The slot is free again once the first session ends.
        self.session.turns = []
        with self.client.websocket_connect("/api/voice") as ws:
            ws.send_json({"token": token})
            self.assertEqual(ws.receive_json(), {"ready": True})

    def test_oversized_frame_closes_with_1009(self):
        self.session.turns = []
        with self.client.websocket_connect("/api/voice") as ws:
            ws.send_json({"token": self.token()})
            self.assertEqual(ws.receive_json(), {"ready": True})
            ws.send_bytes(b"\x00" * (main.VOICE_MAX_FRAME + 1))
            with self.assertRaises(WebSocketDisconnect) as closed:
                ws.receive_json()
            self.assertEqual(closed.exception.code, 1009)
        self.assertEqual(self.session.sent, [])

    def test_end_before_any_reply_waits_for_turn_complete(self):
        ended = asyncio.Event()
        session = self.session
        sent = session.send_realtime_input

        async def send(**kwargs):
            await sent(**kwargs)
            if kwargs.get("audio_stream_end"):
                ended.set()

        async def receive():
            # Gemini has said nothing yet when Stop is pressed; the transcript comes after.
            await ended.wait()
            yield content(input_transcription=types.Transcription(text="20 rice-5kg"))
            yield content(turn_complete=True)
            await asyncio.Event().wait()

        session.send_realtime_input = send
        session.receive = receive
        with self.client.websocket_connect("/api/voice") as ws:
            ws.send_json({"token": self.token()})
            self.assertEqual(ws.receive_json(), {"ready": True})
            ws.send_bytes(b"\x00\x00" * 160)
            ws.send_text("end")
            self.assertEqual(ws.receive_json(), {"text": "20 rice-5kg"})
            self.assertEqual(ws.receive_json(), {"turn_complete": True})
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()


if __name__ == "__main__":
    unittest.main()
