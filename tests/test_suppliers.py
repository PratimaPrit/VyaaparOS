import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from server import main
from server.store import SQLiteStore
from server.workflows import Workflows

GOAL = "Order 50 rice packets by tomorrow"


class Suppliers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(tmp.name + "/suppliers.db")
        self.service = Workflows(self.store)
        for p in (
            patch.object(main, "store", self.store),
            patch.object(main, "service", self.service),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.owner = self.session("sharma", "owner")
        self.admin = self.as_admin("sharma")

    def as_admin(self, shop):
        token = self.client.post("/api/demo-session", json={"role": "admin"}).json()["token"]
        settings = self.store.run(lambda tx: tx.get(shop, "settings", "shop"))
        return {"Authorization": "Bearer " + token, "X-Merchant-Id": settings["merchant_id"]}

    def session(self, shop, role):
        token = self.client.post(
            "/api/demo-session", json={"shop": shop, "role": role}
        ).json()["token"]
        return {"Authorization": "Bearer " + token}

    def plan(self):
        r = self.client.post(
            "/api/flows", headers=self.owner, json={"goal": GOAL}
        )
        self.assertEqual(r.status_code, 201)
        return r.json()

    def toggle(self, offer, active, headers=None):
        return self.client.post(
            f"/api/offers/{offer}/availability",
            headers=headers or self.admin,
            json={"active": active},
        )

    def flow(self, key):
        return self.client.get("/api/flows/" + key, headers=self.owner).json()

    def test_list_role_and_tenancy(self):
        staff = self.session("sharma", "staff")
        rows = self.client.get("/api/offers?sku=rice-1kg", headers=staff).json()
        self.assertEqual({r["supplier"] for r in rows}, {f"Supplier {c}" for c in "ABC"})
        self.assertTrue(all(r["sku"] == "rice-1kg" for r in rows))
        self.assertEqual(self.toggle("rice-1kg-B", False, staff).status_code, 403)
        r = self.toggle("rice-1kg-B", False, self.owner)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["detail"], "Only the admin can change supplier availability.")
        self.assertEqual(self.toggle("missing", False).status_code, 404)
        # Same id exists in mehta; changing it must not touch sharma's offer.
        other = self.session("mehta", "owner")
        self.assertEqual(self.toggle("rice-1kg-B", False, self.as_admin("mehta")).status_code, 200)
        offer = self.store.run(lambda tx: tx.get("sharma", "offers", "rice-1kg-B"))
        self.assertTrue(offer["active"])
        self.assertTrue(
            self.client.get("/api/offers", headers=other).json()[0]["id"]
        )

    def test_review_flow_reranked_to_next_supplier(self):
        f = self.plan()
        self.assertEqual(f["actions"]["order"]["payload"]["supplier"], "Supplier B")
        r = self.toggle("rice-1kg-B", False).json()
        self.assertEqual(r["affected"], [f["id"]])
        self.assertFalse(r["offer"]["active"])
        g = self.flow(f["id"])
        self.assertEqual(g["status"], "review")
        self.assertEqual(g["version"], f["version"] + 1)
        self.assertEqual(g["actions"]["order"]["payload"]["supplier"], "Supplier A")
        self.assertIn("Supplier B marked unavailable", g["events"][-1]["message"])
        # Re-enabling does not re-plan; the owner already sees a valid quote.
        self.assertEqual(self.toggle("rice-1kg-B", True).json()["affected"], [])

    def test_no_supplier_meets_deadline_asks_owner(self):
        f = self.plan()
        self.assertEqual(f["actions"]["order"]["payload"]["supplier"], "Supplier B")
        # The remaining offers cannot deliver by tomorrow.
        self.store.run(lambda tx: [
            tx.put("sharma", "offers", o, tx.get("sharma", "offers", o) | {"lead_days": 2})
            for o in ("rice-1kg-A", "rice-1kg-C")
        ])
        self.assertEqual(self.toggle("rice-1kg-B", False).json()["affected"], [f["id"]])
        g = self.flow(f["id"])
        self.assertEqual(g["status"], "clarification")
        self.assertNotIn("order", g["actions"])
        self.assertTrue(any(i.startswith("No available quote") for i in g["issues"]))

    def test_running_flow_requires_reapproval(self):
        f = self.plan()
        # Approve without the API's background execution to model the gap
        # between approval and dispatch.
        approved = self.service.update("sharma", f["id"], "owner", "approve", f["version"])
        self.assertEqual(approved["status"], "running")
        self.assertEqual(self.toggle("rice-1kg-B", False).json()["affected"], [])
        self.service.execute("sharma", f["id"])
        g = self.flow(f["id"])
        self.assertEqual(g["status"], "review")
        self.assertGreater(g["version"], approved["version"])
        self.assertEqual(g["approvals"][-1]["version"], approved["version"])
        self.assertIn(
            g["actions"]["order"]["payload"]["supplier"], {"Supplier A", "Supplier C"}
        )
        self.assertEqual(g["actions"]["order"]["status"], "draft")
        self.assertEqual(self.store.run(lambda tx: tx.items("sharma", "receipts")), [])


if __name__ == "__main__":
    unittest.main()
