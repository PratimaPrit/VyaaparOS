import copy
import hashlib
import logging
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException

from . import notify
from .intent import Intent
from .observability import audit
from .seed import now

log = logging.getLogger("vyapaar.workflow")
FINAL = {"submitted", "skipped", "delivered"}
LOCKED = FINAL | {"uncertain"}


def money(paise):
    return f"₹{paise / 100:,.2f}".removesuffix(".00")


def event(flow, at, actor, message, *, shop):
    flow["events"].append({"at": at.isoformat(), "actor": actor, "message": message})
    audit(
        shop=shop,
        flow=flow["id"],
        seq=len(flow["events"]) - 1,
        actor=actor,
        message=message,
        at=at.isoformat(),
    )


def confirmable(a):
    """Whether a receipt lookup settles a lost outcome: orders and confirmable channels."""
    return a["kind"] == "order" or notify.get(a["payload"]["channel"]).confirmable


def reconcilable(a):
    """An uncertain action that can be reconciled automatically."""
    return a["status"] == "uncertain" and confirmable(a)


def find(tx, shop, key):
    f = tx.get(shop, "flows", key)
    if not f:
        raise HTTPException(404, "This order or reminder was not found.")
    return f


def quotes(tx, shop, sku, qty, at):
    offered = []
    for row in tx.items(shop, "offers"):
        if row["sku"] != sku or not row["active"] or row["capacity"] < qty:
            continue
        end = (
            row.get("expires")
            or datetime.combine(
                at.date() + timedelta(days=1), time.min, at.tzinfo
            ).isoformat()
        )
        if datetime.fromisoformat(end) <= at:
            continue
        offered.append(
            {
                "offer": row["id"],
                "sku": sku,
                "supplier": row["supplier"],
                "qty": qty,
                "total": row["unit_paise"] * qty + row["fees"],
                "eta": (at.date() + timedelta(days=row["lead_days"])).isoformat(),
                "expires": end,
            }
        )
    return sorted(offered, key=lambda q: (q["total"], q["eta"], q["offer"]))


INVOICE_FIELDS = ("id", "name", "customer", "due", "balance")
FLOW_FIELDS = ("id", "goal", "created", "version", "status")


def overdue(tx, shop, at, customer=None):
    groups = defaultdict(list)
    rows = tx.items(shop, "invoices", fields=INVOICE_FIELDS + ("phone",), customer=customer)
    for inv in rows:
        if inv["balance"] > 0 and inv["due"] < at.date().isoformat():
            groups[inv["customer"]].append(inv)
    return groups


def reminder(rows, custom=None):
    rows = sorted(rows, key=lambda r: r["id"])
    total = sum(i["balance"] for i in rows)
    refs = ", ".join(i["id"] for i in rows)
    name = rows[0]["name"]
    return {
        "customer": rows[0]["customer"],
        "name": name,
        "invoices": [{"id": i["id"], "balance": i["balance"]} for i in rows],
        "balance": total,
        "text": custom
        or f"Hello {name}, {money(total)} is outstanding on {refs}. Please let us know when we can expect payment. Thank you.",
    }


def invoice_message(row, seller):
    balance = f"{row['balance'] / 100:,.2f}".removesuffix(".00")
    due = date.fromisoformat(row["due"]).strftime("%d %b %Y")
    return (
        f"Hello {row['name']}, INR {balance} is outstanding on invoice {row['id']} "
        f"from {seller}, due {due}. Please arrange payment. Thank you."
    )


def customer_phone(rows):
    return next((r["phone"] for r in rows if r.get("phone")), "")


def sms_preview(tx, shop, invoice_id, at):
    row = tx.get(shop, "invoices", invoice_id)
    if row is None:
        raise HTTPException(404, "Invoice not found.")
    settings = tx.get(shop, "settings", "shop") or {}
    return {
        "invoice": {k: row[k] for k in INVOICE_FIELDS},
        "phone": row.get("phone") or "",
        "text": invoice_message(row, settings.get("name", shop)),
        # Due today is already alertable: an unpaid counter bill is due the day it is issued.
        "eligible": row["balance"] > 0 and row["due"] <= at.date().isoformat(),
        "channel": notify.active().info(),
    }


def build_sms(tx, shop, f, at):
    scope = f["sms"]
    preview = sms_preview(tx, shop, scope["invoice_id"], at)
    row = preview["invoice"]
    payload = {
        "name": row["name"],
        "customer": row["customer"],
        "balance": row["balance"],
        "invoice_id": row["id"],
        "due": row["due"],
        "text": preview["text"],
        "phone": preview["phone"] or scope["phone"],
        "channel": scope["channel"],
    }
    f["actions"] = {
        "sms": {
            "kind": "reminder",
            "status": "draft" if preview["eligible"] else "skipped",
            "payload": payload,
            "attempts": 0,
            "receipt": None,
            "error": None,
        }
    }
    f["status"] = "review" if preview["eligible"] else "completed"
    f["note"] = (
        ""
        if preview["eligible"]
        else "Reminder skipped. This invoice no longer has an overdue balance."
    )
    f["version"] += 1


def build(tx, shop, f, at):
    if f.get("sms"):
        build_sms(tx, shop, f, at)
        return
    spec = f["intent"]
    actions = {}
    issues = []
    f["note"] = ""

    def add(key, kind, payload):
        prev = f["actions"].get(key)
        if prev and prev["status"] in LOCKED:
            actions[key] = prev
        else:
            actions[key] = {
                "kind": kind,
                "payload": payload,
                "status": "draft",
                "attempts": 0,
                "receipt": None,
                "error": None,
            }

    if not (spec["purchase"] or spec["reminders"]):
        issues.append("Choose a stock order, udhaar reminders, or both.")
    if spec["purchase"] and f["actions"].get("order", {}).get("status") not in LOCKED:
        product = tx.get(shop, "stock", spec["sku"]) if spec["sku"] else None
        for ok, msg in [
            (product, "Choose an item and pack size."),
            (spec["quantity"], "Enter the quantity."),
            (spec["deadline"], "Choose a delivery date."),
        ]:
            if not ok:
                issues.append(msg)
        if not issues:
            qty = (
                spec["quantity"]
                if spec["mode"] == "buy"
                else max(0, spec["quantity"] - product["stock"])
            )
            if qty:
                candidates = quotes(tx, shop, spec["sku"], qty, at)
                eligible = [q for q in candidates if q["eta"] <= spec["deadline"]]
                if eligible:
                    add("order", "order", eligible[0])
                else:
                    issues.append(
                        "No available quote meets the quantity and delivery date. Revise a constraint."
                    )
            else:
                f["note"] = "The current stock already meets the target."
    if spec["reminders"]:
        channel = notify.active()
        unreachable = []
        for customer, rows in sorted(overdue(tx, shop, at).items()):
            if customer in f["excluded"]:
                continue
            payload = reminder(rows, f["messages"].get(customer)) | {
                "channel": channel.name
            }
            if channel.address_field:
                # Only the phone is read: other address kinds need their own customer field.
                payload[channel.address_field] = customer_phone(rows)
                if not payload[channel.address_field]:
                    unreachable.append(payload["name"])
                    continue
            add("msg-" + customer, "reminder", payload)
        if unreachable:
            f["note"] = (
                f"No mobile number for {', '.join(unreachable)}, so no "
                f"{channel.medium} reminder is planned for them."
            )
    for k, a in f["actions"].items():
        if a["status"] in LOCKED:
            actions[k] = a
    if not actions and not issues:
        f["note"] = f.get("note") or "There are no overdue balances to remind."
    f.update(
        actions=actions,
        issues=issues,
        status="clarification"
        if issues
        else "review"
        if any(a["status"] == "draft" for a in actions.values())
        else "completed",
    )
    f["version"] += 1


class Gateway:
    """Hands approved actions to the outside world: purchase orders to the
    (simulated) supplier desk, reminders to the notifier. Receipts are keyed by
    the action's idempotency key."""

    def __init__(self, store, notifier=None):
        self.store = store
        self.notifier = notifier or notify.Notifier(store)

    def lookup(self, shop, key):
        return self.store.run(lambda tx: tx.get(shop, "receipts", key))

    def submit(self, shop, key, kind, payload):
        if kind == "reminder":
            return self.notifier.send(shop, key, kind, payload)

        def place(tx):
            existing = tx.get(shop, "receipts", key)
            if existing:
                return existing
            ref = "PO-" + key[:10].upper()
            receipt = {
                "id": ref,
                "status": "submitted",
                "kind": kind,
                "key": key,
                "provider": "demo",
            }
            tx.put(shop, "purchase_orders", ref, {"id": ref, **payload})
            tx.put(shop, "receipts", key, receipt)
            return receipt

        return self.store.run(place)


class Workflows:
    def __init__(self, store, gateway=None, clock=now):
        self.store = store
        self.gateway = gateway or Gateway(store)
        self.clock = clock

    def create(
        self,
        shop,
        actor,
        text,
        intent,
        *,
        sms=None,
        request_id=None,
        expected=None,
        approve=False,
        rationale=None,
    ):
        at = self.clock()

        def make(tx):
            key = request_id or uuid.uuid4().hex
            if request_id:
                existing = tx.get(shop, "flows", key)
                if existing:
                    if existing.get("sms") != sms or existing["requested_by"] != actor:
                        raise HTTPException(409, "Reminder request has changed.")
                    return existing
            f = {
                "id": key,
                "goal": text,
                "created": at.isoformat(),
                "requested_by": actor,
                "version": 0,
                "intent": intent.model_dump(mode="json"),
                "actions": {},
                "events": [],
                "approvals": [],
                "excluded": [],
                "messages": {},
                "note": "",
                "issues": [],
            }
            if sms:
                f["sms"] = sms
            build(tx, shop, f, at)
            event(f, at, actor, "Workflow created", shop=shop)
            if rationale:
                event(f, at, "planner", rationale, shop=shop)
            if sms and approve and f["status"] == "review":
                payload = f["actions"]["sms"]["payload"]
                if expected == (payload["text"], payload["customer"], payload["phone"]):
                    self._queue(f, shop, actor, at, "approve")
                else:
                    event(
                        f,
                        at,
                        "system",
                        "Invoice or recipient changed. Review the updated SMS.",
                        shop=shop,
                    )
            tx.put(shop, "flows", f["id"], f)
            return f

        return self.store.run(make)

    def update(self, shop, key, actor, op, version, changes=None):
        at = self.clock()

        def change(tx):
            f = find(tx, shop, key)
            if version != f["version"]:
                raise HTTPException(
                    409, "This plan changed. Refresh and review the latest version."
                )
            allowed = {
                "edit": {"review", "clarification"},
                "cancel": {"review", "clarification"},
                "approve": {"review"},
                "retry": {"partial", "failed"},
            }
            if op == "approve" and f["status"] == "running":
                return f
            if f["status"] not in allowed[op]:
                raise HTTPException(409, "This was changed just now. Reload to see the latest.")
            if op == "edit":
                if f.get("sms"):
                    raise HTTPException(
                        409, "The SMS is based on the selected invoice."
                    )
                data = changes or {}
                f["intent"] = Intent.model_validate(data["intent"]).model_dump(
                    mode="json"
                )
                f.update(
                    excluded=data.get("excluded", []),
                    messages=data.get("messages", {}),
                    note="",
                )
                build(tx, shop, f, at)
                event(f, at, actor, data.get("reason") or "Plan edited", shop=shop)
            elif op == "cancel":
                f["status"] = (
                    "partial"
                    if any(a["status"] in LOCKED for a in f["actions"].values())
                    else "cancelled"
                )
                for a in f["actions"].values():
                    if a["status"] == "draft":
                        a["status"] = "cancelled"
                event(f, at, actor, "Remaining draft actions cancelled", shop=shop)
            else:
                self._queue(f, shop, actor, at, op)
            tx.put(shop, "flows", key, f)
            return f

        return self.store.run(change)

    @staticmethod
    def _queue(f, shop, actor, at, op):
        key, version = f["id"], f["version"]
        keys = [
            k
            for k, a in f["actions"].items()
            if (
                a["status"] == "draft"
                if op == "approve"
                else a["status"] == "failed" or reconcilable(a)
            )
        ]
        if not keys:
            raise HTTPException(409, "No eligible actions.")
        for k in keys:
            a = f["actions"][k]
            if a["kind"] == "reminder":
                notify.prepare(a["payload"]["channel"], "", a["payload"])
        for k in keys:
            a = f["actions"][k]
            if a["status"] == "uncertain":
                # Dispatched before: look up its receipt and resubmit only under the same key.
                a["reconcile"] = True
            a.update(status="pending", error=None)
            if op == "approve":
                a["key"] = hashlib.sha256(
                    f"{shop}/{key}/{k}/{version}".encode()
                ).hexdigest()
        if op == "approve":
            f["approvals"].append(
                {
                    "actor": actor,
                    "at": at.isoformat(),
                    "version": version,
                    "actions": {
                        k: copy.deepcopy(f["actions"][k]["payload"]) for k in keys
                    },
                }
            )
        f["status"] = "running"
        event(
            f,
            at,
            actor,
            "Owner approved plan" if op == "approve" else "Retry requested",
            shop=shop,
        )

    def _claim(self, tx, shop, key):
        f = find(tx, shop, key)
        at = self.clock()
        if f["status"] != "running":
            return None
        for k in sorted(f["actions"], key=lambda k: (k != "order", k)):
            a = f["actions"][k]
            recovering = a["status"] == "sending"
            if recovering and datetime.fromisoformat(a["lease"]) > at:
                continue
            if not recovering and a["status"] != "pending":
                continue
            payload = a["payload"]
            # A previously dispatched action must be reconciled before any new plan is made.
            if not recovering and not a.get("reconcile"):
                if a["kind"] == "order":
                    spec = f["intent"]
                    stock = tx.get(shop, "stock", payload["sku"])
                    qty = (
                        spec["quantity"]
                        if spec["mode"] == "buy"
                        else max(0, spec["quantity"] - stock["stock"])
                    )
                    valid = (
                        payload in quotes(tx, shop, payload["sku"], qty, at)
                        and payload["eta"] <= spec["deadline"]
                    )
                elif f.get("sms"):
                    current = sms_preview(tx, shop, payload["invoice_id"], at)
                    if not current["eligible"]:
                        a["status"] = "skipped"
                        event(
                            f,
                            at,
                            "system",
                            "Invoice is no longer overdue. SMS skipped.",
                            shop=shop,
                        )
                        tx.put(shop, "flows", key, f)
                        return "again"
                    valid = (
                        current["text"] == payload["text"]
                        and current["invoice"]["customer"] == payload["customer"]
                        and (current["phone"] or f["sms"]["phone"]) == payload["phone"]
                    )
                else:
                    rows = overdue(tx, shop, at, payload["customer"]).get(
                        payload["customer"], []
                    )
                    if not rows:
                        a["status"] = "skipped"
                        event(
                            f,
                            at,
                            "system",
                            f"{payload['name']} no longer has an overdue balance",
                            shop=shop,
                        )
                        tx.put(shop, "flows", key, f)
                        return "again"
                    field = notify.get(payload["channel"]).address_field
                    valid = sorted(
                        (r["id"], r["balance"]) for r in payload["invoices"]
                    ) == sorted((r["id"], r["balance"]) for r in rows) and (
                        not field or payload[field] == customer_phone(rows)
                    )
                if not valid:
                    # Drain existing claims before replacing their plan revision.
                    if any(b["status"] == "sending" for b in f["actions"].values()):
                        continue
                    if a["kind"] == "reminder":
                        f["messages"].pop(payload["customer"], None)
                    build(tx, shop, f, at)
                    event(
                        f,
                        at,
                        "system",
                        "Business terms changed. Review the revised plan.",
                        shop=shop,
                    )
                    tx.put(shop, "flows", key, f)
                    return None
            token = uuid.uuid4().hex
            a.update(
                status="sending",
                lease=(at + timedelta(seconds=30)).isoformat(),
                claim=token,
                attempts=a["attempts"] + 1,
            )
            tx.put(shop, "flows", key, f)
            return k, a, token, recovering
        statuses = [a["status"] for a in f["actions"].values()]
        if all(s not in {"pending", "sending"} for s in statuses):
            f["status"] = (
                "completed"
                if all(s in FINAL for s in statuses)
                else "partial"
                if any(s in FINAL for s in statuses)
                else "failed"
            )
            event(f, at, "system", "Execution finished", shop=shop)
            tx.put(shop, "flows", key, f)
        return None

    def execute(self, shop, key):
        while True:
            job = self.store.run(lambda tx: self._claim(tx, shop, key))
            if job is None:
                return
            if job == "again":
                continue
            k, a, token, recovering = job
            receipt = None
            error = None
            try:
                receipt = self.gateway.lookup(shop, a["key"])
                if not receipt and recovering:
                    if confirmable(a):
                        state = "pending"
                    else:
                        channel = notify.get(a["payload"]["channel"])
                        state = "uncertain"
                        error = (
                            f"Check {channel.provider}'s message log before "
                            f"sending another {channel.medium}."
                        )
                else:
                    receipt = receipt or self.gateway.submit(
                        shop, a["key"], a["kind"], a["payload"]
                    )
                    state = receipt["status"]
            except TimeoutError:
                try:
                    receipt = self.gateway.lookup(shop, a["key"])
                except Exception:
                    log.exception("Receipt lookup failed for %s", a["key"])
                    receipt = None
                state = receipt["status"] if receipt else "uncertain"
                error = (
                    None
                    if receipt
                    else "Submission outcome unknown. Check the provider receipt."
                )
            except ConnectionRefusedError:
                state = "failed"
                error = "Provider rejected the submission before accepting it."
            except Exception:
                log.exception("Provider outcome unknown for action %s", a["key"])
                state = "uncertain"
                error = "Receipt unavailable. Reconcile before retrying."

            self._record_result(shop, key, k, token, state, receipt, error)

    def _record_result(self, shop, key, k, token, state, receipt, error):
        def finish(tx):
            f = find(tx, shop, key)
            item = f["actions"][k]
            if item.get("claim") != token:
                return
            item.pop("reconcile", None)
            item.update(status=state, receipt=receipt, error=error)
            event(
                f,
                self.clock(),
                "system",
                f"{k} · {state}" + (f" · {receipt['id']}" if receipt else ""),
                shop=shop,
            )
            tx.put(shop, "flows", key, f)

        self.store.run(finish)

    def receive(self, shop, key, actor, version):
        """Book a delivered purchase order into stock, once."""
        at = self.clock()

        def change(tx):
            f = find(tx, shop, key)
            a = f["actions"].get("order")
            if a and a.get("received_at"):
                raise HTTPException(409, "Goods already received.")
            if version != f["version"]:
                raise HTTPException(
                    409, "This plan changed. Refresh and review the latest version."
                )
            if not a or a["status"] not in {"submitted", "delivered"}:
                raise HTTPException(
                    409, "There is no submitted purchase order to receive."
                )
            qty, sku = a["payload"]["qty"], a["payload"]["sku"]
            product = tx.get(shop, "stock", sku)
            if product is None:
                raise HTTPException(404, "Stock item not found.")
            tx.put(shop, "stock", sku, product | {"stock": product["stock"] + qty})
            a.update(received_at=at.isoformat(), received_qty=qty)
            event(
                f,
                at,
                actor,
                f"Goods received: +{qty} {product['name']} ({product['pack']})",
                shop=shop,
            )
            tx.put(shop, "flows", key, f)
            return f

        return self.store.run(change)
