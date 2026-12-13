import base64
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from server import agents, capture, main
from server.store import SQLiteStore
from server.workflows import Workflows

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
OFFLINE = {"CAPTURE_MODEL": "", "PLANNER_MODEL": "", "AGENT_ENGINE_RESOURCE": ""}


class FakePhotos:
    def __init__(self):
        self.saved = {}

    def put(self, shop, data, mime_type):
        ref = f"{len(self.saved):032x}.{capture.CAPTURE_TYPES[mime_type]}"
        self.saved[shop, ref] = (data, mime_type)
        return ref

    def get(self, shop, ref):
        return self.saved.get((shop, ref))

    def exists(self, shop, ref):
        return (shop, ref) in self.saved


def extraction(**changes):
    fields = {
        "customer": "Kavita  Sharma",
        "invoice_number": "INV/2077",
        "issued": "2026-11-20",
        "due": "2026-12-01",
        "items": [
            capture.ExtractedItem(
                description="Toor dal", pack="1 kg packet", quantity=2,
                unit_paise=13500, confidence="high",
            ),
            capture.ExtractedItem(
                description="Sugar", pack="1 kg packet", quantity=1,
                unit_paise=4800, confidence="high",
            ),
        ],
        "balance_paise": 31800,
        "phone": "98765 43210",
        "confidence": capture.FieldConfidence(
            customer="high", invoice_number="high", issued="high",
            due="high", balance="high", phone="high",
        ),
        "notes": "",
    }
    return capture.Extraction(**(fields | changes))


class Review(unittest.TestCase):
    today = date(2026, 12, 12)

    def test_arithmetic_mismatch_and_bad_dates_are_low(self):
        result = capture.review(
            extraction(balance_paise=40000, due="31/02/2026"), self.today
        )
        draft, confidence = result["draft"], result["confidence"]
        self.assertEqual(confidence["balance"], "low")
        self.assertEqual([confidence["items.0"], confidence["items.1"]], ["low", "low"])
        self.assertEqual(confidence["due"], "low")
        self.assertEqual(draft["due"], "")
        self.assertEqual(confidence["id"], "low")  # "/" is not allowed in a filed id
        self.assertEqual(draft["id"], "INV-2077")
        self.assertEqual(draft["name"], "Kavita Sharma")
        self.assertEqual(draft["phone"], "+919876543210")
        self.assertEqual(confidence["phone"], "high")
        self.assertTrue(any("₹318.00" in n and "₹400.00" in n for n in result["notes"]))

    def test_short_indian_mobile_is_low(self):
        for phone in ("+91 98765 4321", "+91 12345 67890"):
            with self.subTest(phone=phone):
                result = capture.review(extraction(invoice_number="INV-2077", phone=phone), self.today)
                self.assertEqual(result["confidence"]["phone"], "low")

    def test_consistent_invoice_stays_high(self):
        result = capture.review(extraction(invoice_number="INV-2077"), self.today)
        self.assertEqual(set(result["confidence"].values()), {"high"})
        self.assertEqual(result["draft"]["balance"], 31800)


class CaptureApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(tmp.name + "/capture.db")
        self.photos = FakePhotos()
        for patcher in (
            patch.object(main, "store", self.store),
            patch.object(main, "service", Workflows(self.store)),
            patch.object(main, "photos", self.photos),
            patch.dict(os.environ, OFFLINE),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def auth(self, shop, role):
        token = self.client.post(
            "/api/demo-session", json={"shop": shop, "role": role}
        ).json()["token"]
        return {"Authorization": "Bearer " + token}

    def upload(self, headers, data=PNG, mime_type="image/png"):
        return self.client.post(
            "/api/invoices/capture",
            headers=headers,
            json={"image": base64.b64encode(data).decode(), "mime_type": mime_type},
        )

    def test_unconfigured_model_and_bad_input(self):
        staff = self.auth("sharma", "staff")
        response = self.upload(staff)
        self.assertEqual(response.status_code, 503)
        self.assertIn("CAPTURE_MODEL", response.json()["detail"])
        self.assertEqual(self.upload(staff, mime_type="application/pdf").status_code, 422)
        self.assertEqual(self.upload(staff, data=b"GIF89a....").status_code, 422)
        self.assertEqual(
            self.upload(staff, data=PNG + b"\x00" * capture.MAX_PHOTO_BYTES).status_code,
            422,
        )
        self.assertEqual(self.photos.saved, {})

    def test_quota_and_concurrency_limit(self):
        from google.genai.errors import ClientError

        staff = self.auth("sharma", "staff")

        def exhausted(*args):
            raise ClientError(429, {"error": {"message": "Resource exhausted"}})

        with (
            patch.dict(os.environ, {"CAPTURE_MODEL": "capture-model"}),
            patch.object(capture, "generate", exhausted),
        ):
            response = self.upload(staff)
        self.assertEqual((response.status_code, response.json()["detail"]), (429, agents.QUOTA))

        with capture.slot("sharma"), capture.slot("sharma"):
            response = self.upload(staff)
            self.assertEqual(response.status_code, 429)
            self.assertIn("Another invoice photo", response.json()["detail"])
            # Other shops are not blocked by sharma's captures.
            self.assertEqual(self.upload(self.auth("mehta", "staff")).status_code, 503)
        self.assertEqual(capture._busy, {})

    def test_capture_confirm_and_remind(self):
        owner, staff = self.auth("sharma", "owner"), self.auth("sharma", "staff")
        mehta = self.auth("mehta", "owner")
        today = main.now().date()
        due = (today - timedelta(days=4)).isoformat()
        calls = []

        def fake(image_bytes, mime_type, text, model_name):
            calls.append((image_bytes, mime_type, model_name))
            return extraction(balance_paise=30000)

        with (
            patch.dict(os.environ, {"CAPTURE_MODEL": "capture-model"}),
            patch.object(capture, "generate", fake),
        ):
            response = self.upload(staff)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(calls, [(PNG, "image/png", "capture-model")])
        self.assertEqual(result["confidence"]["balance"], "low")
        self.assertEqual(result["draft"]["customer"], "")
        self.assertIn(("sharma", result["photo"]), self.photos.saved)

        invoice = {
            **result["draft"],
            "issued": (today - timedelta(days=20)).isoformat(),
            "due": due,
            "balance": 31800,
            "photo": result["photo"],
        }
        self.assertEqual(
            self.client.post("/api/invoices", headers=staff, json=invoice).status_code, 403
        )
        saved = self.client.post("/api/invoices", headers=owner, json=invoice)
        self.assertEqual(saved.status_code, 201, saved.text)
        self.assertEqual(saved.json()["customer"], "C-13")
        self.assertEqual(saved.json()["source"], "capture")
        self.assertEqual(
            self.client.post("/api/invoices", headers=owner, json=invoice).status_code, 409
        )
        # Customers are matched by mobile only: same mobile files under the same customer
        # even with another name, and a namesake of C-01 without a mobile is a new customer.
        repeat = self.client.post(
            "/api/invoices",
            headers=owner,
            json=invoice | {"id": "INV-2078", "name": " anita verma ", "photo": None},
        )
        self.assertEqual(repeat.json()["customer"], "C-13")
        namesake = self.client.post(
            "/api/invoices",
            headers=owner,
            json=invoice | {"id": "INV-2079", "name": "Anita Verma", "phone": "", "photo": None},
        )
        self.assertEqual(namesake.json()["customer"], "C-14")

        photo = "/api/invoices/INV-2077/photo"
        self.assertEqual(self.client.get(photo, headers=staff).content, PNG)
        self.assertEqual(self.client.get(photo, headers=mehta).status_code, 404)
        self.assertEqual(
            self.client.get("/api/invoices/INV-2078/photo", headers=owner).status_code, 404
        )
        self.assertEqual(
            self.client.get("/api/invoices/INV-2077/pdf", headers=owner).status_code, 200
        )

        dashboard = self.client.get("/api/dashboard?overview=true", headers=owner).json()
        before = 12 * 1250 * 100 + 185 * 100 * sum(range(12))
        self.assertEqual(dashboard["overdue"]["balance"], before + 3 * 31800)
        flow = self.client.post(
            "/api/flows", headers=staff, json={"goal": "Remind overdue customers"}
        ).json()
        reminder = flow["actions"]["msg-C-13"]["payload"]
        self.assertEqual(reminder["name"], "Kavita Sharma")
        # INV-2078 shares C-13's mobile, so one reminder covers both invoices.
        self.assertEqual(
            reminder["invoices"],
            [{"id": "INV-2077", "balance": 31800}, {"id": "INV-2078", "balance": 31800}],
        )
