import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException

from server.intent import interpret
from server.seed import ZONE, seed
from server.store import SQLiteStore
from server.workflows import MockProvider, Workflows

GOAL = "Order 50 rice packets by tomorrow under ₹10,000 and remind customers with overdue payments."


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
            "कल तक ५० चावल पैकेट ₹१०००० में मंगाओ और बकाया की याद दिलाओ",
            "Kal tak 50 chawal packets ₹10000 mein order karo aur bakaya ka reminder bhejo",
        ]:
            self.assertEqual(self.create(text)["intent"], expected)
        f = self.create("Order 50 rice under ₹10,000 by tomorrow")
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
        self.assertEqual(
            f["intent"]["budget"] - f["actions"]["order"]["payload"]["total"], 150000
        )

    def test_budget_deadline(self):
        self.mutate("offers", "rice-1kg-B", unit_paise=20000, fees=100)
        self.mutate("offers", "rice-1kg-A", lead_days=2)
        f = self.create()
        self.assertEqual(f["status"], "clarification")
        self.assertNotIn("order", f["actions"])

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
        receipt = self.service.provider.submit(
            "sharma", a["key"], a["kind"], a["payload"]
        )
        self.at += timedelta(minutes=1)
        new = Workflows(SQLiteStore(self.store.path), clock=lambda: self.at)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda _: new.execute("sharma", f["id"]), range(3)))
        self.assertEqual(self.execute(f)["actions"][k]["receipt"]["id"], receipt["id"])
        self.assertEqual(len(self.receipts()), 13)

    def test_partial_retries(self):
        class Failing(MockProvider):
            def submit(self, shop, key, kind, payload):
                if payload.get("customer") in ["C-01", "C-02"]:
                    raise ConnectionRefusedError()
                return super().submit(shop, key, kind, payload)

        self.service.provider = Failing(self.store)
        f = self.create()
        self.approve(f)
        f = self.execute(f)
        self.assertEqual(f["status"], "partial")
        self.assertEqual(len(self.receipts()), 11)
        self.service.provider = MockProvider(self.store)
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
        f = self.create("Bring stock to 50 rice packets by tomorrow under ₹10000")
        self.assertEqual(f["actions"]["order"]["payload"]["qty"], 32)
        f = self.service.update("sharma", f["id"], "owner", "cancel", f["version"])
        self.assertEqual(f["status"], "cancelled")
        self.assertEqual(self.receipts(), [])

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
