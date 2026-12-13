import tempfile
import unittest
from datetime import date
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfReader

from server import main
from server.invoice_pdf import invoice_pdf
from server.seed import seed
from server.store import SQLiteStore


class InvoiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = SQLiteStore(directory.name + "/invoices.db")

    def test_demo_upgrade_preserves_balances_and_is_repeatable(self):
        old = {
            "id": "INV-1001",
            "customer": "C-01",
            "name": "Anita Verma",
            "due": "2026-12-11",
            "balance": 25000,
        }

        def old_shop(tx):
            tx.put("sharma", "settings", "shop", {"name": "Sharma Kirana Store"})
            tx.put("sharma", "invoices", old["id"], old)
            tx.put("sharma", "invoices", "CUSTOM-1", old | {"id": "CUSTOM-1"})

        self.store.run(old_shop)
        seed(self.store, "sharma")

        def invoice():
            return self.store.run(lambda tx: tx.get("sharma", "invoices", old["id"]))

        updated = invoice()
        self.assertEqual(updated["balance"], 25000)
        self.assertEqual(updated["issued"], "2026-11-27")
        seed(self.store, "sharma")
        self.assertEqual(updated, invoice())
        self.assertNotIn(
            "items", self.store.run(lambda tx: tx.get("sharma", "invoices", "CUSTOM-1"))
        )
        pdf = invoice_pdf(updated, "Sharma Kirana Store", date(2026, 12, 13))
        text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
        for field in [
            "Anita Verma",
            "Sharma Kirana Store",
            "INV-1001",
            "27 Nov 2026",
            "11 Dec 2026",
            "Wheat flour",
            "5 kg bag",
            "Sunflower oil",
            "1,250.00",
            "1,000.00",
            "250.00",
            "Overdue",
        ]:
            self.assertIn(field, text)

    def test_pdf_access_and_all_demo_totals(self):
        with patch.object(main, "store", self.store), TestClient(main.app) as client:

            def auth(shop):
                token = client.post(
                    "/api/demo-session", json={"shop": shop, "role": "staff"}
                ).json()["token"]
                return {"Authorization": "Bearer " + token}

            sharma, mehta = auth("sharma"), auth("mehta")
            for row in client.get("/api/dashboard", headers=sharma).json()["invoices"]:
                self.assertEqual(
                    row["balance"],
                    sum(i["quantity"] * i["unit_paise"] for i in row["items"]),
                )
            url = "/api/invoices/INV-1001/pdf"
            self.assertIn(client.get(url).status_code, [401, 403])
            response = client.get(url, headers=sharma)
            self.assertEqual(response.headers["content-type"], "application/pdf")
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertTrue(response.content.startswith(b"%PDF-"))
            self.store.run(
                lambda tx: tx.put(
                    "sharma",
                    "invoices",
                    "ONLY-SHARMA",
                    {
                        "id": "ONLY-SHARMA",
                        "customer": "C-15",
                        "name": "Other Buyer",
                        "due": "2026-11-13",
                        "balance": 20000,
                    },
                )
            )
            url = "/api/invoices/ONLY-SHARMA/pdf"
            self.assertEqual(client.get(url, headers=mehta).status_code, 404)
            text = (
                PdfReader(BytesIO(client.get(url, headers=sharma).content))
                .pages[0]
                .extract_text()
            )
            self.assertIn("no item breakdown", text)
            self.assertIn("200.00", text)
