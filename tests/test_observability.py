import importlib.util
import io
import json
import logging
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from server import observability
from server.intent import interpret
from server.seed import ZONE, seed
from server.store import SQLiteStore
from server.workflows import Workflows

GOAL = "Order 50 rice packets by tomorrow and remind customers with overdue payments."
CLOUD_VARS = ("K_SERVICE", "CLOUD_LOGGING")


class AuditTrail(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(Path(tmp.name) / "db")
        self.at = datetime(2026, 12, 12, 10, tzinfo=ZONE)
        self.service = Workflows(self.store, clock=lambda: self.at)
        seed(self.store, "sharma", lambda: self.at)

    def test_every_workflow_event_is_audited(self):
        with self.assertLogs("vyapaar.audit", "INFO") as logs:
            f = self.service.create(
                "sharma", "owner", GOAL, interpret(GOAL, self.at.date())
            )
            self.service.update("sharma", f["id"], "owner", "approve", f["version"])
            self.service.execute("sharma", f["id"])
        f = self.store.run(lambda t: t.get("sharma", "flows", f["id"]))
        fields = [r.json_fields for r in logs.records]
        self.assertEqual(
            fields,
            [
                {"shop": "sharma", "flow": f["id"], "seq": i, **e}
                for i, e in enumerate(f["events"])
            ],
        )
        self.assertEqual(fields[0]["actor"], "owner")
        self.assertEqual(fields[0]["message"], "Workflow created")
        self.assertEqual(fields[0]["at"], self.at.isoformat())
        self.assertEqual(fields[-1]["message"], "Execution finished")


class LoggingSetup(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(observability, "_configured", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def env(self, **values):
        clean = {k: v for k, v in os.environ.items() if k not in CLOUD_VARS}
        return patch.dict(os.environ, {**clean, **values}, clear=True)

    def test_cloud_run_attaches_cloud_logging(self):
        for values in ({"K_SERVICE": "vyapaar"}, {"CLOUD_LOGGING": "1"}):
            with self.subTest(values), self.env(**values):
                observability._configured = False
                client = MagicMock()
                with patch.object(logging, "basicConfig") as basic:
                    observability.setup_logging(lambda: client)
                client.setup_logging.assert_called_once_with(log_level=logging.INFO)
                basic.assert_not_called()

    def test_local_keeps_stdlib_logging(self):
        factory = MagicMock()
        with self.env(), patch.object(logging, "basicConfig") as basic:
            observability.setup_logging(factory)
            observability.setup_logging(factory)
        factory.assert_not_called()
        basic.assert_called_once()
        self.assertEqual(basic.call_args.kwargs["level"], "WARNING")

    @unittest.skipUnless(
        importlib.util.find_spec("google.cloud.logging"), "google-cloud-logging"
    )
    def test_structured_handler_writes_json_payload(self):
        from google.cloud.logging.handlers import StructuredLogHandler

        stream = io.StringIO()
        handler = StructuredLogHandler(stream=stream, project_id="demo-project")
        audit_log = observability.AUDIT
        audit_log.setLevel(logging.INFO)
        self.addCleanup(audit_log.setLevel, logging.NOTSET)
        with (
            patch.object(audit_log, "handlers", [handler]),
            patch.object(audit_log, "propagate", False),
        ):
            observability.audit(
                shop="sharma",
                flow="f1",
                seq=0,
                actor="owner",
                message="Owner approved plan",
                at="2026-12-12T10:00:00+05:30",
            )
        # The handler may first write a one-off instrumentation record.
        line = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(line["severity"], "INFO")
        self.assertEqual(line["shop"], "sharma")
        self.assertEqual(line["flow"], "f1")
        self.assertEqual(line["actor"], "owner")
        self.assertEqual(line["message"], "Owner approved plan")
        self.assertEqual(line["at"], "2026-12-12T10:00:00+05:30")
        labels = line["logging.googleapis.com/labels"]
        self.assertEqual((labels["shop"], labels["flow"]), ("sharma", "f1"))


if __name__ == "__main__":
    unittest.main()
