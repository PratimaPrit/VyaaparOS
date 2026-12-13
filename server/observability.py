"""Logging setup and structured audit records.

On Cloud Run (``K_SERVICE`` set) or with ``CLOUD_LOGGING=1``, the root logger is
attached to Cloud Logging through ``google.cloud.logging.Client().setup_logging()``.
On Cloud Run that selects ``StructuredLogHandler``, which writes JSON lines to
stdout that the Cloud Run agent ingests; elsewhere it selects the API-backed
``CloudLoggingHandler``. Extra fields go in ``extra={"json_fields": {...}}`` and
become ``jsonPayload`` fields. Local runs keep plain stdlib logging at
``LOG_LEVEL`` (default WARNING), so the demo output is unchanged.

Audit records are emitted to the ``vyapaar.audit`` logger. They are written while
the workflow transaction runs, so a Firestore transaction retry can repeat a record,
and a transaction that finally fails leaves records for events that were never
stored. ``(shop, flow, seq)`` identifies one workflow event: deduplicate on it and
check the flow document when exactness matters.
"""

import logging
import os

AUDIT = logging.getLogger("vyapaar.audit")
_configured = False


def cloud_logging_enabled():
    return bool(os.getenv("K_SERVICE")) or os.getenv("CLOUD_LOGGING") == "1"


def setup_logging(client_factory=None):
    """Configure process logging once. ``client_factory`` lets tests inject a fake client."""
    global _configured
    if _configured:
        return
    _configured = True
    if cloud_logging_enabled():
        if client_factory is None:
            from google.cloud import logging as cloud_logging

            client_factory = cloud_logging.Client
        client_factory().setup_logging(log_level=logging.INFO)
        return
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "WARNING").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def audit(*, shop, flow, seq, actor, message, at):
    """Emit one structured audit record for a workflow event."""
    AUDIT.info(
        message,
        extra={
            "json_fields": {
                "shop": shop,
                "flow": flow,
                "seq": seq,
                "actor": actor,
                "message": message,
                "at": at,
            },
            "labels": {"shop": shop, "flow": flow},
        },
    )
