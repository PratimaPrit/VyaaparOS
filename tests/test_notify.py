import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from server import notify
from server.intent import interpret
from server.notify import registry
from server.seed import ZONE, seed
from server.store import SQLiteStore
from server.workflows import Workflows

GOAL = "Remind customers with overdue payments"


class WhatsApp(notify.Channel):
    """A new channel as a future plugin would add it: no workflow code changes."""

    name = "whatsapp-test"
    medium = "WhatsApp"
    provider = "Test BSP"

    def __init__(self):
        self.sent = []

    def deliver(self, message):
        self.sent.append(message)
        return {"id": "WA-" + str(len(self.sent)), "status": "submitted"}


class Channels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(Path(tmp.name) / "db")
        self.at = datetime(2026, 12, 12, 10, tzinfo=ZONE)
        self.service = Workflows(self.store, clock=lambda: self.at)
        seed(self.store, "sharma", lambda: self.at)
        self.channel = WhatsApp()
        patcher = patch.dict(registry._channels)
        patcher.start()
        self.addCleanup(patcher.stop)
        notify.register(self.channel)
        self.use(self.channel.name)

    def use(self, name):
        env = patch.dict(os.environ, {"SMS_MODE": name})
        env.start()
        self.addCleanup(env.stop)

    def phone(self, invoice, number):
        def change(tx):
            row = tx.get("sharma", "invoices", invoice)
            tx.put("sharma", "invoices", invoice, row | {"phone": number})

        self.store.run(change)

    def plan(self):
        return self.service.create("sharma", "owner", GOAL, interpret(GOAL, self.at.date()))

    def test_registered_channel_receives_reminders_for_reachable_customers(self):
        self.phone("INV-1001", "+919876543210")
        f = self.plan()
        self.assertEqual(list(f["actions"]), ["msg-C-01"])
        self.assertTrue(f["note"].startswith("No mobile number for Rajesh Patel,"), f["note"])
        self.assertIn("WhatsApp reminder", f["note"])
        self.service.update("sharma", f["id"], "owner", "approve", f["version"])
        self.service.execute("sharma", f["id"])
        f = self.store.run(lambda t: t.get("sharma", "flows", f["id"]))
        action = f["actions"]["msg-C-01"]
        self.assertEqual(
            (action["status"], action["receipt"]["id"], action["receipt"]["provider"]),
            ("submitted", "WA-1", "whatsapp-test"),
        )
        [message] = self.channel.sent
        self.assertEqual(message.to, "+919876543210")
        self.assertEqual(message.text, action["payload"]["text"])

    def test_live_channel_switched_off_after_planning_blocks_approval(self):
        self.phone("INV-1001", "+919876543210")
        f = self.plan()
        self.use("demo")
        with self.assertRaises(HTTPException) as blocked:
            self.service.update("sharma", f["id"], "owner", "approve", f["version"])
        self.assertEqual(blocked.exception.status_code, 409)
        self.assertEqual(self.channel.sent, [])

    def test_changed_mobile_number_replans_before_sending(self):
        self.phone("INV-1001", "+919876543210")
        f = self.plan()
        self.service.update("sharma", f["id"], "owner", "approve", f["version"])
        self.phone("INV-1001", "+919811111111")
        self.service.execute("sharma", f["id"])
        f = self.store.run(lambda t: t.get("sharma", "flows", f["id"]))
        self.assertEqual(f["status"], "review")
        self.assertEqual(f["actions"]["msg-C-01"]["payload"]["phone"], "+919811111111")
        self.assertEqual(self.channel.sent, [])

    def test_lost_outcome_on_unconfirmable_channel_is_left_for_the_owner(self):
        self.phone("INV-1001", "+919876543210")
        self.channel.deliver = lambda message: (_ for _ in ()).throw(notify.Unconfirmed())
        f = self.plan()
        self.service.update("sharma", f["id"], "owner", "approve", f["version"])
        self.service.execute("sharma", f["id"])
        f = self.store.run(lambda t: t.get("sharma", "flows", f["id"]))
        self.assertEqual(f["actions"]["msg-C-01"]["status"], "uncertain")
        with self.assertRaises(HTTPException) as no:
            self.service.update("sharma", f["id"], "owner", "retry", f["version"])
        self.assertEqual(no.exception.status_code, 409)

    def test_duplicate_or_unknown_channel_names_are_refused(self):
        with self.assertRaises(ValueError):
            notify.register(WhatsApp())
        with self.assertRaises(HTTPException) as unknown:
            notify.get("pigeon")
        self.assertEqual(unknown.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
