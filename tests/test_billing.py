import tempfile
import unittest
import uuid
from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfReader

from server import main
from server.intent import interpret
from server.seed import seed
from server.store import SQLiteStore
from server.workflows import Workflows


class Billing(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = SQLiteStore(directory.name + "/billing.db")
        for p in (
            patch.object(main, "store", self.store),
            patch.object(main, "service", Workflows(self.store)),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.owner = self.session("sharma", "owner")

    def session(self, shop, role):
        token = self.client.post(
            "/api/demo-session", json={"shop": shop, "role": role}
        ).json()["token"]
        return {"Authorization": "Bearer " + token}

    def stock(self, sku, shop="sharma"):
        return self.store.run(lambda tx: tx.get(shop, "stock", sku))["stock"]

    def bill(self, headers=None, **body):
        body = {"request_id": str(uuid.uuid4()), "name": "Kiran Mehra", "paid": True,
                "items": [{"sku": "rice-1kg", "quantity": 3, "unit_paise": 17000}]} | body
        return self.client.post("/api/bills", headers=headers or self.owner, json=body)

    def dashboard(self):
        return self.client.get("/api/dashboard?billing=true", headers=self.owner).json()

    def bag(self, sku="rice-5kg"):
        row = self.store.run(lambda tx: tx.get("sharma", "stock", sku))
        return row["stock"], row["loose"]

    def test_loose_sale_uses_the_open_bag_before_opening_another(self):
        self.assertEqual(self.bag(), (8, 0))
        r = self.bill(items=[{"sku": "rice-5kg", "loose": 1500, "unit_paise": 15000}], paid=False)
        self.assertEqual(r.status_code, 201, r.text)
        line = r.json()["items"][0]
        self.assertEqual(
            (line["quantity"], line["unit"], line["pack"], r.json()["balance"]),
            (1.5, "kg", "Loose", 22500),
        )
        self.assertEqual(self.bag(), (7, 3500))
        # 3.5 kg come out of the open bag, 0.5 kg from a newly opened one; a sealed bag sells too.
        r = self.bill(items=[
            {"sku": "rice-5kg", "loose": 4000, "unit_paise": 15000},
            {"sku": "rice-5kg", "quantity": 1, "unit_paise": 75000},
        ])
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.bag(), (5, 4500))
        pdf = self.client.get(f"/api/invoices/{r.json()['id']}/pdf", headers=self.owner)
        text = "".join(p.extract_text() for p in PdfReader(BytesIO(pdf.content)).pages)
        for expected in ("4 kg", "150.00 / kg", "600.00", "1,350.00"):
            self.assertIn(expected, text)

    def test_loose_amounts_round_to_the_paisa_and_respect_stock(self):
        r = self.bill(items=[{"sku": "atta-5kg", "loose": 333, "unit_paise": 14999}], paid=False)
        self.assertEqual(r.json()["balance"], 4995)  # 0.333 kg x ₹149.99 = ₹49.95 (half up)
        r = self.bill(items=[{"sku": "rice-5kg", "loose": 40001, "unit_paise": 15000}])
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "Only 40 kg left of Rice (5 kg bag)."))
        r = self.bill(items=[{"sku": "dal-1kg", "loose": 500, "unit_paise": 13500}])
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "Toor dal (1 kg packet) is sold by the pack only."))
        r = self.bill(items=[{"sku": "rice-5kg", "quantity": 1, "loose": 500, "unit_paise": 15000}])
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.bag(), (8, 0))

    def test_paid_bill_decrements_stock_and_is_not_overdue(self):
        before = self.dashboard()["overdue"]
        r = self.bill(items=[
            {"sku": "rice-1kg", "quantity": 3, "unit_paise": 17000},
            {"sku": "dal-1kg", "quantity": 2, "unit_paise": 14000},
        ])
        self.assertEqual(r.status_code, 201, r.text)
        bill = r.json()
        self.assertEqual(bill["id"], "INV-1013")
        self.assertEqual(bill["balance"], 0)
        self.assertEqual(bill["source"], "bill")
        self.assertIn("paid_at", bill)
        today = main.now().date().isoformat()
        self.assertEqual((bill["issued"], bill["due"]), (today, today))
        self.assertEqual(
            [(i["sku"], i["description"], i["quantity"], i["unit_paise"]) for i in bill["items"]],
            [("rice-1kg", "Rice", 3, 17000), ("dal-1kg", "Toor dal", 2, 14000)],
        )
        self.assertEqual((self.stock("rice-1kg"), self.stock("dal-1kg")), (15, 24))
        data = self.dashboard()
        self.assertEqual(data["overdue"], before)
        row = next(i for i in data["invoices"] if i["id"] == bill["id"])
        self.assertEqual(len(row["items"]), 2)
        self.assertEqual(self.stock("rice-1kg", "mehta"), 18)

    def test_unpaid_bill_is_receivable_and_alertable(self):
        bill = self.bill(paid=False).json()
        self.assertEqual(bill["balance"], 51000)
        self.assertNotIn("paid_at", bill)
        self.assertEqual(self.stock("rice-1kg"), 15)
        rows = self.client.get("/api/dashboard?summary=true", headers=self.owner).json()["invoices"]
        self.assertEqual(next(i for i in rows if i["id"] == bill["id"])["balance"], 51000)
        preview = self.client.get(f"/api/invoices/{bill['id']}/sms", headers=self.owner).json()
        self.assertTrue(preview["eligible"])

    def test_insufficient_stock_changes_nothing(self):
        before = self.dashboard()
        r = self.bill(items=[
            {"sku": "dal-1kg", "quantity": 1, "unit_paise": 13500},
            {"sku": "rice-5kg", "quantity": 9, "unit_paise": 75000},
        ])
        self.assertEqual(r.status_code, 409)
        self.assertIn("Only 8 left", r.json()["detail"])
        after = self.dashboard()
        self.assertEqual((after["stock"], after["invoices"]), (before["stock"], before["invoices"]))
        r = self.bill(items=[{"sku": "nope", "quantity": 1, "unit_paise": 100}])
        self.assertEqual(r.status_code, 422)

    def test_roles_and_tenancy(self):
        staff = self.session("sharma", "staff")
        self.assertEqual(self.bill(headers=staff).status_code, 403)
        self.assertEqual(self.stock("rice-1kg"), 18)
        self.assertEqual(self.client.post("/api/invoices/INV-1001/paid", headers=staff).status_code, 403)
        mehta = self.session("mehta", "owner")
        bill = self.bill(paid=False).json()
        self.assertEqual(self.client.post(f"/api/invoices/{bill['id']}/paid", headers=mehta).status_code, 404)

    def test_mark_paid_once(self):
        url = "/api/invoices/INV-1001/paid"
        r = self.client.post(url, headers=self.owner)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["balance"], 0)
        self.assertIn("paid_at", r.json())
        self.assertEqual(self.client.post(url, headers=self.owner).status_code, 409)
        preview = self.client.get("/api/invoices/INV-1001/sms", headers=self.owner).json()
        self.assertFalse(preview["eligible"])

    def test_repeated_request_id_bills_once(self):
        request_id = str(uuid.uuid4())
        first = self.bill(request_id=request_id, paid=False).json()
        again = self.bill(request_id=request_id, paid=False)
        self.assertEqual(again.json(), first)
        self.assertEqual(self.stock("rice-1kg"), 15)
        ids = [i["id"] for i in self.dashboard()["invoices"]]
        self.assertEqual(ids.count(first["id"]), 1)
        self.assertNotIn("INV-1014", ids)

    def test_customer_allocation(self):
        self.assertEqual(self.bill(name="Kiran Mehra", phone="98765").status_code, 422)
        # A plain 10-digit Indian mobile is accepted and stored with +91.
        new = self.bill(name="  kiran   Mehra ", phone="98765 43210").json()
        self.assertEqual((new["customer"], new["name"], new["phone"]), ("C-13", "kiran Mehra", "+919876543210"))
        # Same mobile in any format is the same customer, whatever name is typed.
        again = self.bill(name="Kiran M", phone="+91-98765-43210").json()
        self.assertEqual((again["customer"], again["phone"]), ("C-13", "+919876543210"))
        # Names can repeat: the same name without that mobile is a different customer.
        namesake = self.bill(name="Kiran Mehra").json()
        self.assertEqual((namesake["customer"], namesake["phone"]), ("C-14", ""))
        existing = self.bill(customer="C-02", name="").json()
        self.assertEqual((existing["customer"], existing["name"]), ("C-02", "Rajesh Patel"))
        self.assertEqual(self.bill(customer="C-99").status_code, 422)
        self.assertEqual(self.bill(name="").status_code, 422)

    def test_receive_goods_then_bill(self):
        text = "Order 50 rice packets by tomorrow"
        f = main.service.create("sharma", "owner-uid", text, interpret(text, main.now().date()))
        r = self.client.post(f"/api/flows/{f['id']}/approve", headers=self.owner, json={"version": f["version"]})
        self.assertEqual(r.status_code, 200, r.text)
        f = self.client.get(f"/api/flows/{f['id']}", headers=self.owner).json()
        self.assertEqual(f["actions"]["order"]["status"], "submitted")
        url, body = f"/api/flows/{f['id']}/receive", {"version": f["version"]}
        self.assertEqual(self.client.post(url, headers=self.session("sharma", "staff"), json=body).status_code, 403)
        self.assertEqual(self.client.post(url, headers=self.session("mehta", "owner"), json=body).status_code, 404)
        self.assertEqual(self.stock("rice-1kg"), 18)
        r = self.client.post(url, headers=self.owner, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["actions"]["order"]["received_qty"], 50)
        self.assertEqual(self.stock("rice-1kg"), 68)
        again = self.client.post(url, headers=self.owner, json=body)
        self.assertEqual((again.status_code, again.json()["detail"]), (409, "Goods already received."))
        self.assertEqual(self.stock("rice-1kg"), 68)
        sold = self.bill(items=[{"sku": "rice-1kg", "quantity": 60, "unit_paise": 17000}])
        self.assertEqual(sold.status_code, 201, sold.text)
        self.assertEqual(self.stock("rice-1kg"), 8)

    def test_numbering_skips_captured_ids(self):
        def captured(tx):
            for invoice_id in ("INV-99999", "INV-1013"):
                tx.put("sharma", "invoices", invoice_id, {
                    "id": invoice_id, "customer": "C-01", "name": "Asha Verma", "phone": "",
                    "issued": "2026-01-01", "due": "2026-01-01", "balance": 100, "source": "capture",
                })

        self.store.run(captured)
        self.assertEqual(self.bill().json()["id"], "INV-1014")
        self.assertEqual(self.bill().json()["id"], "INV-1015")

    def test_zero_total_and_bad_sku_rejected(self):
        r = self.bill(items=[{"sku": "rice-1kg", "quantity": 2, "unit_paise": 0}])
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "The bill total is ₹0. Add a price."))
        self.assertEqual(self.stock("rice-1kg"), 18)
        self.assertEqual(self.bill(items=[{"sku": "Rice 1kg", "quantity": 1, "unit_paise": 100}]).status_code, 422)

    def test_mark_paid_keeps_paid_amount(self):
        bill = self.bill(paid=False).json()
        r = self.client.post(f"/api/invoices/{bill['id']}/paid", headers=self.owner)
        self.assertEqual((r.json()["balance"], r.json()["paid_amount"]), (0, 51000))
        seeded = self.client.post("/api/invoices/INV-1001/paid", headers=self.owner).json()
        self.assertGreater(seeded["paid_amount"], 0)
        row = next(i for i in self.dashboard()["invoices"] if i["id"] == "INV-1001")
        self.assertEqual(row["paid_amount"], seeded["paid_amount"])
        self.assertIn("created", next(i for i in self.dashboard()["invoices"] if i["id"] == bill["id"]))

    def test_bill_pdf_renders(self):
        bill = self.bill(paid=False).json()
        r = self.client.get(f"/api/invoices/{bill['id']}/pdf", headers=self.owner)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        text = PdfReader(BytesIO(r.content)).pages[0].extract_text()
        for field in ["Kiran Mehra", "Sharma Kirana Store", bill["id"], "Rice", "1 kg packet", "510.00"]:
            self.assertIn(field, text)


class PriceBackfill(unittest.TestCase):
    def test_backfill_is_idempotent_and_preserves_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteStore(tmp + "/seed.db")

            def old_shop(tx):
                tx.put("sharma", "settings", "shop", {"name": "Sharma Kirana Store", "sample_sales_version": 1})
                tx.put("sharma", "stock", "rice-1kg", {"id": "rice-1kg", "name": "Rice", "pack": "1 kg packet", "stock": 4, "threshold": 35})
                tx.put("sharma", "stock", "dal-1kg", {"id": "dal-1kg", "name": "Toor dal", "pack": "1 kg packet", "stock": 2, "threshold": 15, "price": 15000})
                tx.put("sharma", "stock", "custom", {"id": "custom", "name": "Soap", "pack": "1 bar", "stock": 9, "threshold": 1})

            store.run(old_shop)

            def rows():
                return {r["id"]: r for r in store.run(lambda tx: tx.items("sharma", "stock"))}

            seed(store, "sharma")
            first = rows()
            self.assertEqual(first["rice-1kg"], {"id": "rice-1kg", "name": "Rice", "pack": "1 kg packet", "stock": 4, "threshold": 35, "price": 17000})
            self.assertEqual(first["dal-1kg"]["price"], 15000)
            self.assertNotIn("price", first["custom"])
            seed(store, "sharma")
            self.assertEqual(rows(), first)
            seed(store, "mehta")
            self.assertEqual(store.run(lambda tx: tx.get("mehta", "stock", "oil-1l"))["price"], 14500)


if __name__ == "__main__":
    unittest.main()
