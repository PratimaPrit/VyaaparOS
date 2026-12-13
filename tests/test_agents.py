import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from server import agents
from server.intent import Intent
from server.seed import ZONE, seed
from server.store import SQLiteStore
from server.workflows import Workflows, overdue, quotes, reminder


class Tools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(Path(tmp.name) / "db")
        self.at = datetime(2026, 12, 12, 10, tzinfo=ZONE)
        for shop in ["sharma", "mehta"]:
            seed(self.store, shop, lambda: self.at)

    def snap(self, shop="sharma"):
        return self.store.run(lambda tx: agents.snapshot(tx, shop, self.at))

    def mutate(self, kind, key, shop="sharma", **fields):
        def change(tx):
            row = tx.get(shop, kind, key) or {}
            row.update(fields)
            tx.put(shop, kind, key, row)

        self.store.run(change)

    def test_snapshot_survives_session_state_serialization(self):
        snap = self.snap()
        self.assertEqual(json.loads(json.dumps(snap)), snap)
        self.assertEqual(snap["shop_date"], "2026-12-12")

    def test_stock_tools(self):
        snap = self.snap()
        rice = agents.stock_check(snap, "rice-5kg")
        self.assertEqual((rice["stock"], rice["low"], rice["shortfall"]), (8, True, 2))
        self.assertFalse(agents.stock_check(snap, "atta-5kg")["low"])
        missing = agents.stock_check(snap, "ghee-1l")
        self.assertIn("error", missing)
        self.assertIn("rice-5kg", missing["known_skus"])
        self.assertEqual(
            [i["id"] for i in agents.low_stock(snap)["items"]],
            ["oil-1l", "rice-1kg", "rice-5kg"],
        )

    def test_quotes_rank_like_workflows(self):
        # Supplier C ties Supplier B on total but delivers later.
        self.mutate("offers", "rice-5kg-C", unit_paise=75000)
        self.mutate("offers", "dal-1kg-B", active=False)
        snap = self.snap()
        result = agents.quote_comparison(snap, "rice-5kg", 10)
        expected = self.store.run(lambda tx: quotes(tx, "sharma", "rice-5kg", 10, self.at))
        self.assertEqual(
            [(q["offer"], q["total_paise"], q["eta"]) for q in result["eligible"]],
            [(q["offer"], q["total"], q["eta"]) for q in expected],
        )
        self.assertEqual(
            [q["supplier"] for q in result["eligible"]],
            ["Supplier B", "Supplier C", "Supplier A"],
        )
        self.assertEqual(result["ineligible"], [])
        self.assertNotIn(
            "Supplier B",
            [q["supplier"] for q in agents.quote_comparison(snap, "dal-1kg", 1)["eligible"]],
        )

    def test_quote_ineligibility_reasons(self):
        self.mutate("offers", "rice-5kg-A", capacity=5)
        self.mutate("offers", "rice-5kg-B", expires="2026-12-12T09:00:00+05:30")
        snap = self.snap()
        result = agents.quote_comparison(snap, "rice-5kg", 10, "2026-12-13")
        self.assertEqual(result["eligible"], [])
        self.assertIsNone(result["cheapest_eligible"])
        reasons = {q["supplier"]: q["reasons"] for q in result["ineligible"]}
        # The expired quote is not offered at all, as in workflows.quotes.
        self.assertEqual(set(reasons), {"Supplier A", "Supplier C"})
        self.assertEqual(
            reasons["Supplier C"],
            ["Delivery on 2026-12-15 is after the deadline 2026-12-13."],
        )
        self.assertEqual(
            reasons["Supplier A"],
            ["Capacity 5 is below the quantity 10."],
        )
        relaxed = agents.quote_comparison(snap, "rice-5kg", 10, "2026-12-20")
        self.assertEqual(relaxed["cheapest_eligible"], "Supplier C")
        self.assertIn("error", agents.quote_comparison(snap, "rice-5kg", 10, "Friday"))
        self.assertIn("error", agents.quote_comparison(snap, "ghee-1l", 10))

    def test_overdue_grouping_and_reminder_preview(self):
        self.mutate(
            "invoices", "INV-2001", id="INV-2001", customer="C-01", name="Anita Verma",
            due="2026-12-01", balance=5000,
        )
        self.mutate("invoices", "INV-1002", balance=0)
        self.mutate(
            "invoices", "INV-2002", id="INV-2002", customer="C-03", name="Meera Singh",
            due="2026-12-20", balance=9900,
        )
        snap = self.snap()
        summary = agents.overdue_summary(snap)
        by_id = {c["customer"]: c for c in summary["customers"]}
        self.assertNotIn("C-02", by_id)
        self.assertEqual(summary["customer_count"], 11)
        self.assertEqual(by_id["C-01"]["invoices"], ["INV-1001", "INV-2001"])
        self.assertEqual(by_id["C-01"]["balance_paise"], 125000 + 5000)
        self.assertEqual(by_id["C-01"]["oldest_due"], "2026-12-01")
        self.assertEqual(by_id["C-03"]["invoices"], ["INV-1003"])
        totals = self.store.run(lambda tx: tx.overdue_totals("sharma", "2026-12-12"))
        self.assertEqual(summary["total_paise"], totals["balance"])

        groups = self.store.run(lambda tx: overdue(tx, "sharma", self.at))
        preview = agents.reminder_preview(snap, "anita verma")
        self.assertEqual(preview["customer"], "C-01")
        self.assertEqual(preview["text"], reminder(groups["C-01"])["text"])
        self.assertEqual(agents.reminder_preview(snap, "C-01"), preview)
        self.assertIn("error", agents.reminder_preview(snap, "C-02"))

    def test_snapshots_are_shop_scoped(self):
        self.mutate("stock", "rice-5kg", stock=500)
        self.mutate("offers", "rice-5kg-C", active=False)
        self.mutate(
            "invoices", "INV-9001", shop="mehta", id="INV-9001", customer="M-01",
            name="Mehta Customer", due="2026-12-01", balance=7700,
        )
        sharma, mehta = self.snap("sharma"), self.snap("mehta")
        self.assertEqual(agents.stock_check(mehta, "rice-5kg")["stock"], 8)
        self.assertEqual(agents.stock_check(sharma, "rice-5kg")["stock"], 500)
        self.assertIn(
            "Supplier C",
            [q["supplier"] for q in agents.quote_comparison(mehta, "rice-5kg", 1)["eligible"]],
        )
        self.assertNotIn(
            "Supplier C",
            [q["supplier"] for q in agents.quote_comparison(sharma, "rice-5kg", 1)["eligible"]],
        )
        self.assertIn("error", agents.reminder_preview(sharma, "M-01"))
        self.assertEqual(agents.reminder_preview(mehta, "M-01")["balance_paise"], 7700)

    def test_adk_tools_read_session_state(self):
        snap = self.snap()
        ctx = SimpleNamespace(state={agents.SNAPSHOT: snap})
        self.assertEqual(agents.check_stock("rice-5kg", ctx), agents.stock_check(snap, "rice-5kg"))
        self.assertEqual(agents.list_low_stock(ctx), agents.low_stock(snap))
        self.assertEqual(
            agents.compare_quotes("rice-5kg", 10, "2026-12-13", tool_context=ctx),
            agents.quote_comparison(snap, "rice-5kg", 10, "2026-12-13"),
        )
        self.assertEqual(agents.list_overdue(ctx), agents.overdue_summary(snap))
        self.assertEqual(agents.preview_reminder("C-04", ctx), agents.reminder_preview(snap, "C-04"))


class Agent(unittest.TestCase):
    def test_specialists_expose_read_only_tools(self):
        with patch.dict(os.environ, {"PLANNER_MODEL": "test-model"}):
            root = agents.make_agent()
        specialists = {t.agent.name: t.agent for t in root.tools}
        self.assertEqual(
            {name: [tool.name for tool in a.tools] for name, a in specialists.items()},
            {
                "inventory": ["check_stock", "list_low_stock"],
                "procurement": ["compare_quotes"],
                "finance": ["list_overdue"],
                "messaging": ["preview_reminder"],
            },
        )
        self.assertEqual({a.model for a in specialists.values()} | {root.model}, {"test-model"})
        # ADK injects tool_context; the model only sees the typed arguments.
        schema = specialists["procurement"].tools[0]._get_declaration().parameters_json_schema
        self.assertEqual(
            set(schema["properties"]), {"sku", "quantity", "deadline"}
        )
        self.assertEqual(schema["required"], ["sku", "quantity"])


class FakeEngine:
    def __init__(self, events):
        self.events, self.calls = events, []

    async def async_create_session(self, *, user_id, state):
        self.calls.append(("create", user_id, state))
        return {"id": "s-1", "user_id": user_id, "state": state}

    async def async_stream_query(self, *, user_id, session_id, message):
        self.calls.append(("query", user_id, session_id, json.loads(message)))
        for e in self.events:
            yield e

    async def async_delete_session(self, *, user_id, session_id):
        self.calls.append(("delete", user_id, session_id))


def reply(author, text):
    return {"author": author, "content": {"parts": [{"text": text}]}}


class Planning(unittest.TestCase):
    snap = {"shop_date": "2026-12-12", "stock": [{"id": "rice-5kg", "name": "Rice", "pack": "5 kg bag", "stock": 8, "threshold": 10}], "offers": [], "overdue": []}

    def test_plan_runs_in_snapshot_session(self):
        answer = {
            "intent": {"purchase": True, "sku": "rice-5kg", "quantity": 10, "deadline": "2026-12-13"},
            "rationale": "Procurement saw  Supplier B as the cheapest\neligible quote.",
        }
        app = FakeEngine(
            [
                reply("procurement", "Supplier B is cheapest."),
                reply("vyapaar_planner", "```json\n" + json.dumps(answer) + "\n```"),
            ]
        )
        intent, rationale = asyncio.run(agents.plan("buy rice", self.snap, "sharma_u1", app))
        self.assertEqual(intent, Intent.model_validate(answer["intent"]))
        self.assertEqual(rationale, "Procurement saw Supplier B as the cheapest eligible quote.")
        self.assertEqual(app.calls[0], ("create", "sharma_u1", {agents.SNAPSHOT: self.snap}))
        self.assertEqual(app.calls[1][:3], ("query", "sharma_u1", "s-1"))
        self.assertEqual(app.calls[1][3]["catalog"], [{"id": "rice-5kg", "name": "Rice", "pack": "5 kg bag"}])
        self.assertEqual(app.calls[2], ("delete", "sharma_u1", "s-1"))

    def test_named_item_is_a_purchase_even_if_model_forgets(self):
        # Seen live: "मुझे 10 किलो तुवर दाल कल के लिए चाहिए" came back with sku and quantity but purchase false.
        answer = {"intent": {"purchase": False, "sku": "rice-5kg", "quantity": 10, "deadline": "2026-12-13"}, "rationale": ""}
        app = FakeEngine([reply("vyapaar_planner", json.dumps(answer))])
        intent, _ = asyncio.run(agents.plan("10 bag chawal kal tak", self.snap, "sharma_u1", app))
        self.assertTrue(intent.purchase)

    def test_quantity_alone_does_not_force_a_purchase(self):
        answer = {"intent": {"reminders": True, "quantity": 12}, "rationale": ""}
        app = FakeEngine([reply("vyapaar_planner", "```" + json.dumps(answer) + "```")])
        intent, _ = asyncio.run(agents.plan("remind 12 customers", self.snap, "sharma_u1", app))
        self.assertEqual((intent.purchase, intent.reminders), (False, True))

    def test_failing_session_cleanup_keeps_the_plan(self):
        answer = {"intent": {"reminders": True}, "rationale": ""}

        class Broken(FakeEngine):
            async def async_delete_session(self, *, user_id, session_id):
                raise RuntimeError("delete failed")

        app = Broken([reply("vyapaar_planner", json.dumps(answer))])
        with self.assertLogs("server.agents", "WARNING"):
            intent, _ = asyncio.run(agents.plan("remind", self.snap, "sharma_u1", app))
        self.assertTrue(intent.reminders)

    def test_invalid_answer_still_deletes_session(self):
        app = FakeEngine([reply("vyapaar_planner", '{"intent": {"purchase": true}, "send": true}')])
        with self.assertRaises(ValueError):
            asyncio.run(agents.plan("buy rice", self.snap, "sharma_u1", app))
        self.assertEqual(app.calls[-1][0], "delete")


class Rationale(unittest.TestCase):
    def test_create_records_planner_rationale(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteStore(Path(tmp) / "db")
            at = datetime(2026, 12, 12, 10, tzinfo=ZONE)
            seed(store, "sharma", lambda: at)
            service = Workflows(store, clock=lambda: at)
            f = service.create(
                "sharma", "u1", "Remind overdue", Intent(reminders=True),
                rationale="Finance found 12 overdue customers.",
            )
            self.assertEqual(
                [(e["actor"], e["message"]) for e in f["events"]],
                [("u1", "Workflow created"), ("planner", "Finance found 12 overdue customers.")],
            )
            plain = service.create("sharma", "u1", "Remind overdue", Intent(reminders=True))
            self.assertEqual([e["actor"] for e in plain["events"]], ["u1"])


class Route(unittest.TestCase):
    def test_flows_route_uses_planner_snapshot_and_falls_back(self):
        from fastapi.testclient import TestClient

        from server import main

        seen = []

        async def fake_plan(text, snap, actor):
            seen.append((snap, actor))
            return Intent(reminders=True), "Finance found overdue customers."

        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteStore(tmp + "/api.db")
            with (
                patch.object(main, "store", store),
                patch.object(main, "service", Workflows(store)),
                TestClient(main.app) as client,
            ):
                token = client.post("/api/demo-session", json={"shop": "mehta", "role": "staff"}).json()["token"]
                headers = {"Authorization": "Bearer " + token}
                env = {k: v for k, v in os.environ.items() if k not in ("PLANNER_MODEL", "AGENT_ENGINE_RESOURCE")}
                with patch.dict(os.environ, env, clear=True):
                    f = client.post("/api/flows", headers=headers, json={"goal": "Remind overdue customers"}).json()
                self.assertEqual([e["actor"] for e in f["events"]], [f["requested_by"]])
                with (
                    patch.dict(os.environ, {"PLANNER_MODEL": "test-model"}),
                    patch.object(agents, "plan", fake_plan),
                ):
                    f = client.post("/api/flows", headers=headers, json={"goal": "Dues yaad dilao"}).json()
                last = f["events"][-1]
                self.assertEqual(
                    (last["actor"], last["message"]),
                    ("planner", "Finance found overdue customers."),
                )
                snap, actor = seen[0]
                self.assertTrue(actor.startswith("mehta_"))
                self.assertEqual(len(snap["overdue"]), 12)

                async def off_topic(text, snap, actor):
                    return Intent(), "Not a purchase or reminder request."

                # Off-topic requests get one fixed answer and never become a plan, with or without the planner.
                with patch.dict(os.environ, {"PLANNER_MODEL": "test-model"}), patch.object(agents, "plan", off_topic):
                    r = client.post("/api/flows", headers=headers, json={"goal": "Aaj mausam kaisa hai?"})
                self.assertEqual((r.status_code, r.json()["detail"]), (422, main.OUT_OF_SCOPE))
                with patch.dict(os.environ, env, clear=True):
                    r = client.post("/api/flows", headers=headers, json={"goal": "Cricket ka score kya hai?"})
                self.assertEqual((r.status_code, r.json()["detail"]), (422, main.OUT_OF_SCOPE))
                flows = store.run(lambda tx: tx.items("mehta", "flows"))
                self.assertEqual(len(flows), 2)

                from google.genai.errors import ClientError

                real_plan = agents.plan

                async def exhausted(text, snap, actor):
                    raise RuntimeError("model call failed") from ClientError(429, {"error": {}})

                async def garbled(text, snap, actor):
                    return await real_plan(text, snap, actor, FakeEngine([reply("vyapaar_planner", "Sure!")]))

                async def broken(text, snap, actor):
                    raise RuntimeError("boom")

                for fake, code, detail in (
                    (exhausted, 429, agents.QUOTA),
                    (garbled, 422, main.UNPARSEABLE),
                    (broken, 503, "The planner is unavailable. Please retry."),
                ):
                    with patch.dict(os.environ, {"PLANNER_MODEL": "test-model"}), patch.object(agents, "plan", fake):
                        r = client.post("/api/flows", headers=headers, json={"goal": "Dues yaad dilao"})
                    self.assertEqual((r.status_code, r.json()["detail"]), (code, detail))


if __name__ == "__main__":
    unittest.main()
