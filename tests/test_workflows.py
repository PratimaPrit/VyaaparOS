import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException

from server.intent import interpret
from server.seed import ZONE, seed
from server.store import SQLiteStore
from server.workflows import Gateway, Workflows

GOAL = "Order 50 rice packets by tomorrow and remind customers with overdue payments."


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(Path(tmp.name) / "db")
        self.at = datetime(2026, 12, 12, 10, tzinfo=ZONE)
        self.service = Workflows(self.store, clock=lambda: self.at)
        for shop in ["sharma", "mehta"]:
            seed(self.store, shop, lambda: self.at)

    def create(self, text=GOAL):
        return self.service.create(
            "sharma", "owner", text, interpret(text, self.at.date())
        )

    def mutate(self, kind, key, **fields):
        def change(tx):
            row = tx.get("sharma", kind, key)
            row.update(fields)
            tx.put("sharma", kind, key, row)

        self.store.run(change)

    def approve(self, f):
        self.service.update("sharma", f["id"], "owner", "approve", f["version"])

    def execute(self, f):
        self.service.execute("sharma", f["id"])
        return self.store.run(lambda t: t.get("sharma", "flows", f["id"]))

    def receipts(self):
        return self.store.run(lambda t: t.items("sharma", "receipts"))

    def test_languages_and_clarification(self):
        expected = self.create()["intent"]
        for text in [
            "कल तक ५० चावल पैकेट मंगाओ और बकाया की याद दिलाओ",
            "Kal tak 50 chawal packets order karo aur bakaya ka reminder bhejo",
        ]:
            self.assertEqual(self.create(text)["intent"], expected)
        f = self.create("Order 50 rice by tomorrow")
        self.assertEqual(f["status"], "clarification")
        self.assertIn("Choose an item and pack size.", f["issues"])

    def test_combined(self):
        f = self.create()
        self.assertEqual(self.receipts(), [])
        self.assertEqual(f["actions"]["order"]["payload"]["total"], 850000)
        self.approve(f)
        f = self.execute(f)
        self.assertEqual(f["status"], "completed")
        self.assertEqual(len(self.receipts()), 13)

    def test_deadline(self):
        for offer in ("rice-1kg-A", "rice-1kg-B", "rice-1kg-C"):
            self.mutate("offers", offer, lead_days=2)
        f = self.create()
        self.assertEqual(f["status"], "clarification")
        self.assertNotIn("order", f["actions"])
        self.assertTrue(any(i.startswith("No available quote") for i in f["issues"]))

    def test_expired_quote(self):
        f = self.create()
        self.approve(f)
        self.mutate("offers", "rice-1kg-B", expires=self.at.isoformat())
        f = self.execute(f)
        self.assertEqual(f["status"], "review")
        self.assertEqual(f["actions"]["order"]["payload"]["supplier"], "Supplier A")
        self.assertEqual(self.receipts(), [])
        self.approve(f)
        self.assertEqual(self.execute(f)["status"], "completed")

    def test_edit_invalidates_stale_approval(self):
        f = self.create()
        spec = f["intent"] | {"quantity": 40}
        new = self.service.update(
            "sharma",
            f["id"],
            "owner",
            "edit",
            1,
            {
                "intent": spec,
                "excluded": ["C-01"],
                "messages": {"C-02": "Please check your balance."},
            },
        )
        self.assertNotIn("msg-C-01", new["actions"])
        self.assertEqual(
            new["actions"]["msg-C-02"]["payload"]["text"], "Please check your balance."
        )
        with self.assertRaises(HTTPException):
            self.approve(f)
        self.assertEqual(self.receipts(), [])

    def test_crash_after_provider_commit_and_concurrent_resume(self):
        f = self.create()
        self.approve(f)
        self.approve(f)
        k, a, _, _ = self.store.run(lambda t: self.service._claim(t, "sharma", f["id"]))
        receipt = self.service.gateway.submit(
            "sharma", a["key"], a["kind"], a["payload"]
        )
        self.at += timedelta(minutes=1)
        new = Workflows(SQLiteStore(self.store.path), clock=lambda: self.at)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: new.execute("sharma", f["id"]), range(3)))
        self.assertEqual(self.execute(f)["actions"][k]["receipt"]["id"], receipt["id"])
        self.assertEqual(len(self.receipts()), 13)

    def test_partial_retries(self):
        class Failing(Gateway):
            def submit(self, shop, key, kind, payload):
                if payload.get("customer") in ["C-01", "C-02"]:
                    raise ConnectionRefusedError()
                return super().submit(shop, key, kind, payload)

        self.service.gateway = Failing(self.store)
        f = self.create()
        self.approve(f)
        f = self.execute(f)
        self.assertEqual(f["status"], "partial")
        self.assertEqual(len(self.receipts()), 11)
        self.service.gateway = Gateway(self.store)
        self.service.update("sharma", f["id"], "owner", "retry", f["version"])
        self.assertEqual(self.execute(f)["status"], "completed")
        self.assertEqual(len(self.receipts()), 13)

    def test_settlement(self):
        f = self.create()
        self.approve(f)
        self.mutate("invoices", "INV-1001", balance=0)
        f = self.execute(f)
        self.assertEqual(f["actions"]["msg-C-01"]["status"], "skipped")
        self.assertEqual(len(self.receipts()), 12)

    def test_target_stock_and_cancellation(self):
        f = self.create("Bring stock to 50 rice packets by tomorrow")
        self.assertEqual(f["actions"]["order"]["payload"]["qty"], 32)
        f = self.service.update("sharma", f["id"], "owner", "cancel", f["version"])
        self.assertEqual(f["status"], "cancelled")
        self.assertEqual(self.receipts(), [])

    def stock(self, sku="rice-1kg"):
        return self.store.run(lambda t: t.get("sharma", "stock", sku))["stock"]

    def test_receive_adds_stock_once(self):
        f = self.create("Order 50 rice packets by tomorrow")
        with self.assertRaises(HTTPException) as early:
            self.service.receive("sharma", f["id"], "owner", f["version"])
        self.assertEqual(early.exception.status_code, 409)
        self.approve(f)
        f = self.execute(f)
        before = self.stock()
        f = self.service.receive("sharma", f["id"], "owner", f["version"])
        self.assertEqual(self.stock(), before + 50)
        order = f["actions"]["order"]
        self.assertEqual(
            (order["received_qty"], order["received_at"]), (50, self.at.isoformat())
        )
        self.assertTrue(f["events"][-1]["message"].startswith("Goods received: +50 Rice"))
        with self.assertRaises(HTTPException) as again:
            self.service.receive("sharma", f["id"], "owner", f["version"])
        self.assertEqual(
            (again.exception.status_code, again.exception.detail),
            (409, "Goods already received."),
        )
        self.assertEqual(self.stock(), before + 50)

    def test_uncertain_order_retry_adopts_receipt(self):
        class Lost(Gateway):
            def submit(self, shop, key, kind, payload):
                receipt = super().submit(shop, key, kind, payload)
                if kind == "order":
                    raise RuntimeError("connection reset after commit")
                return receipt

        self.service.gateway = Lost(self.store)
        f = self.create()
        self.approve(f)
        f = self.execute(f)
        self.assertEqual(f["actions"]["order"]["status"], "uncertain")
        self.assertEqual(f["status"], "partial")
        stored = self.store.run(lambda t: t.items("sharma", "receipts"))
        po = next(r for r in stored if r["kind"] == "order")
        self.service.gateway = Gateway(self.store)
        # Terms changing meanwhile must not re-plan a dispatched order into a second PO.
        self.mutate("offers", "rice-1kg-B", active=False)
        self.service.update("sharma", f["id"], "owner", "retry", f["version"])
        f = self.execute(f)
        self.assertEqual(f["status"], "completed")
        self.assertEqual(f["actions"]["order"]["receipt"]["id"], po["id"])
        orders = self.store.run(lambda t: t.items("sharma", "purchase_orders"))
        self.assertEqual(len(orders), 1)

    def test_twilio_uncertain_is_not_retried(self):
        f = self.create()
        self.approve(f)
        f = self.execute(f)
        flow = self.store.run(lambda t: t.get("sharma", "flows", f["id"]))
        flow["actions"]["msg-C-01"].update(status="uncertain")
        flow["actions"]["msg-C-01"]["payload"]["channel"] = "twilio"
        flow["status"] = "partial"
        self.store.run(lambda t: t.put("sharma", "flows", f["id"], flow))
        with self.assertRaises(HTTPException) as no:
            self.service.update("sharma", f["id"], "owner", "retry", f["version"])
        self.assertEqual(no.exception.status_code, 409)

    def test_changed_balance_preserves_successful_order(self):
        f = self.create()
        self.approve(f)
        self.mutate("invoices", "INV-1001", balance=12100)
        f = self.execute(f)
        self.assertEqual(f["actions"]["order"]["status"], "submitted")
        self.assertEqual(f["status"], "review")
        self.approve(f)
        f = self.execute(f)
        self.assertEqual(len(self.receipts()), 13)
