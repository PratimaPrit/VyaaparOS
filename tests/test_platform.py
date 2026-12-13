import base64
import stat
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount

from server import main


def chunks(size, step=64 * 1024):
    """A body without Content-Length, so only the counted-bytes guard can stop it."""
    for start in range(0, size, step):
        yield b"x" * min(step, size - start)


class BodyLimit(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)  # no lifespan: nothing touches the store

    def test_oversized_api_body_is_rejected_before_auth(self):
        r = self.client.post(
            "/api/bills", content=b"{" + b" " * 200_000 + b"}",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r.status_code, 413)
        self.assertIn("64 KB", r.json()["detail"])

    def test_streamed_body_is_counted(self):
        r = self.client.post(
            "/api/flows", content=chunks(200_000),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r.status_code, 413)
        r = self.client.post(
            "/api/invoices/capture", content=chunks(13 * 1024 * 1024),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r.status_code, 413)

    def test_capture_allows_photos_up_to_its_limit(self):
        token = self.client.post("/api/demo-session", json={}).json()["token"]
        owner = {"Authorization": "Bearer " + token}
        image = base64.b64encode(b"\0" * (1536 * 1024)).decode()  # ~2 MB of base64
        r = self.client.post(
            "/api/invoices/capture", headers=owner,
            json={"image": image, "mime_type": "text/plain"},
        )
        # The body reached the handler, which rejected the type, not the size.
        self.assertEqual(r.status_code, 422)
        self.assertIn("JPEG", r.json()["detail"])
        r = self.client.post(
            "/api/invoices/capture", headers=owner,
            json={"image": "A" * (13 * 1024 * 1024), "mime_type": "image/jpeg"},
        )
        self.assertEqual(r.status_code, 413)

    def test_get_is_unaffected(self):
        r = self.client.request("GET", "/api/config", content=b"x" * 200_000)
        self.assertEqual(r.status_code, 200)


class Config(unittest.TestCase):
    def test_auth_mode_fails_closed(self):
        self.assertEqual(main.runtime_config({}), (False, "sqlite"))
        self.assertEqual(main.runtime_config({"AUTH_MODE": " Firebase "}), (True, "firestore"))
        self.assertEqual(main.runtime_config({"K_SERVICE": "vyapaar"}), (True, "firestore"))
        for env in (
            {"AUTH_MODE": "demoo"},
            {"AUTH_MODE": ""},
            {"AUTH_MODE": "firebase", "STORE": "postgres"},
            {"AUTH_MODE": "demo", "STORE": "firestore"},
            {"K_SERVICE": "vyapaar", "AUTH_MODE": "demo"},
        ):
            with self.subTest(env=env), self.assertRaises(RuntimeError):
                main.runtime_config(env)

    def test_session_key_is_private_and_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            key = main.session_key(data)
            self.assertEqual(stat.S_IMODE((data / "session.key").stat().st_mode), 0o600)
            self.assertEqual(main.session_key(data), key)


class Shell(unittest.TestCase):
    def test_shell_revalidates_and_hashed_assets_keep_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "assets").mkdir()
            (root / "index.html").write_text("<!doctype html>")
            (root / "sw.js").write_text("")
            (root / "assets" / "index-abc123.js").write_text("")
            app = Starlette(routes=[Mount("/", main.Shell(directory=root, html=True))])
            with TestClient(app) as client:
                for path in ("/", "/index.html", "/sw.js"):
                    with self.subTest(path=path):
                        r = client.get(path)
                        self.assertEqual(r.status_code, 200)
                        self.assertEqual(r.headers["cache-control"], "no-cache")
                r = client.get("/assets/index-abc123.js")
                self.assertEqual(r.status_code, 200)
                self.assertNotIn("cache-control", r.headers)


if __name__ == "__main__":
    unittest.main()
