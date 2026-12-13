"""Optional Gemini planning.

The planner interprets a request, consults specialists that call typed read-only
tools over a shop snapshot held in ADK session state, and proposes an Intent with
a short rationale. Agents cannot dispatch actions: the deterministic
``workflows.build`` still chooses the supplier and drafts reminders.
"""

import asyncio
import json
import logging
import os
from datetime import date, datetime, time, timedelta

from pydantic import BaseModel, ConfigDict, Field

from .intent import Intent

SNAPSHOT = "shop_snapshot"
RATIONALE_LIMIT = 500
QUOTA = (
    "Gemini's free quota is used up for now. Wait a minute and try again, "
    "or type the request more simply."
)
logger = logging.getLogger(__name__)


def quota_exhausted(error):
    """True when Gemini refused for quota: a 429 ClientError, or a wrapper caused by one."""
    while error is not None:
        if getattr(error, "code", None) == 429 or type(error).__name__ in (
            "ResourceExhausted",
            "_ResourceExhaustedError",
        ):
            return True
        error = error.__cause__ or error.__context__
    return False


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Intent
    rationale: str = ""


class WireIntent(Intent):
    # ADK stores output_schema results via model_dump() without JSON mode, so dates stay strings here.
    deadline: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD")


class WirePlan(Plan):
    intent: WireIntent


def snapshot(tx, shop, at):
    """Read-only view of one shop for the planner. Runs inside ``store.run``."""
    from .workflows import INVOICE_FIELDS, overdue

    offers = []
    for row in tx.items(shop, "offers"):
        if not row["active"]:
            continue
        # Mirrors workflows.quotes: an offer without expiry lasts until the next midnight.
        end = (
            row.get("expires")
            or datetime.combine(
                at.date() + timedelta(days=1), time.min, at.tzinfo
            ).isoformat()
        )
        if datetime.fromisoformat(end) <= at:
            continue
        offers.append(
            {
                "id": row["id"],
                "sku": row["sku"],
                "supplier": row["supplier"],
                "unit_paise": row["unit_paise"],
                "fees": row["fees"],
                "lead_days": row["lead_days"],
                "capacity": row["capacity"],
                "expires": end,
            }
        )
    return {
        "shop_date": at.date().isoformat(),
        "stock": [
            {k: row[k] for k in ("id", "name", "pack", "stock", "threshold")}
            for row in tx.items(shop, "stock")
        ],
        "offers": sorted(offers, key=lambda o: o["id"]),
        "overdue": sorted(
            (
                {k: inv[k] for k in INVOICE_FIELDS}
                for rows in overdue(tx, shop, at).values()
                for inv in rows
            ),
            key=lambda i: (i["customer"], i["id"]),
        ),
    }


def money(paise):
    return f"₹{paise / 100:,.2f}".removesuffix(".00")


# Pure tool logic over a snapshot. The ADK tools below only unwrap session state.


def stock_check(snap, sku):
    for row in snap["stock"]:
        if row["id"] == sku:
            return row | {
                "low": row["stock"] < row["threshold"],
                "shortfall": max(0, row["threshold"] - row["stock"]),
            }
    return {
        "error": f"Unknown SKU {sku!r}.",
        "known_skus": [row["id"] for row in snap["stock"]],
    }


def low_stock(snap):
    return {
        "items": [
            stock_check(snap, row["id"])
            for row in snap["stock"]
            if row["stock"] < row["threshold"]
        ]
    }


def quote_comparison(snap, sku, quantity, deadline=None):
    if not any(row["id"] == sku for row in snap["stock"]):
        return stock_check(snap, sku)
    if quantity < 1:
        return {"error": "Quantity must be at least 1."}
    if deadline is not None:
        try:
            deadline = date.fromisoformat(deadline).isoformat()
        except ValueError:
            return {"error": "Deadline must be an ISO date (YYYY-MM-DD)."}
    today = date.fromisoformat(snap["shop_date"])
    eligible, ineligible = [], []
    for offer in snap["offers"]:
        if offer["sku"] != sku:
            continue
        quote = {
            "offer": offer["id"],
            "supplier": offer["supplier"],
            "quantity": quantity,
            "total_paise": offer["unit_paise"] * quantity + offer["fees"],
            "eta": (today + timedelta(days=offer["lead_days"])).isoformat(),
            "expires": offer["expires"],
        }
        reasons = []
        if offer["capacity"] < quantity:
            reasons.append(
                f"Capacity {offer['capacity']} is below the quantity {quantity}."
            )
        if deadline is not None and quote["eta"] > deadline:
            reasons.append(
                f"Delivery on {quote['eta']} is after the deadline {deadline}."
            )
        if reasons:
            ineligible.append(quote | {"reasons": reasons})
        else:
            eligible.append(quote)

    def rank(q):
        # Same order as workflows.quotes: cheapest, then earliest delivery.
        return (q["total_paise"], q["eta"], q["offer"])

    eligible.sort(key=rank)
    ineligible.sort(key=rank)
    return {
        "sku": sku,
        "quantity": quantity,
        "deadline": deadline,
        "eligible": eligible,
        "ineligible": ineligible,
        "cheapest_eligible": eligible[0]["supplier"] if eligible else None,
    }


def overdue_customers(snap):
    groups = {}
    for inv in snap["overdue"]:
        groups.setdefault(inv["customer"], []).append(inv)
    return {
        cid: sorted(rows, key=lambda i: i["id"]) for cid, rows in sorted(groups.items())
    }


def overdue_summary(snap):
    customers = [
        {
            "customer": cid,
            "name": rows[0]["name"],
            "invoices": [i["id"] for i in rows],
            "balance_paise": sum(i["balance"] for i in rows),
            "oldest_due": min(i["due"] for i in rows),
        }
        for cid, rows in overdue_customers(snap).items()
    ]
    return {
        "customers": customers,
        "customer_count": len(customers),
        "total_paise": sum(c["balance_paise"] for c in customers),
    }


def reminder_preview(snap, customer):
    wanted = customer.strip().casefold()
    for cid, rows in overdue_customers(snap).items():
        if wanted in (cid.casefold(), rows[0]["name"].casefold()):
            total = sum(i["balance"] for i in rows)
            refs = ", ".join(i["id"] for i in rows)
            name = rows[0]["name"]
            # Mirrors workflows.reminder; the deterministic build drafts the real message.
            return {
                "customer": cid,
                "name": name,
                "invoices": [{"id": i["id"], "balance_paise": i["balance"]} for i in rows],
                "balance_paise": total,
                "text": f"Hello {name}, {money(total)} is outstanding on {refs}. "
                "Please let us know when we can expect payment. Thank you.",
            }
    return {"error": f"No overdue balance for customer {customer!r}."}


# ADK function tools. ``tool_context`` is injected by ADK and hidden from the model.


def check_stock(sku: str, tool_context) -> dict:
    """Returns current stock, reorder threshold and shortfall for one catalog SKU."""
    return stock_check(tool_context.state[SNAPSHOT], sku)


def list_low_stock(tool_context) -> dict:
    """Lists catalog items whose stock is below their reorder threshold."""
    return low_stock(tool_context.state[SNAPSHOT])


def compare_quotes(
    sku: str,
    quantity: int,
    deadline: str | None = None,
    tool_context=None,
) -> dict:
    """Ranks active supplier quotes for buying `quantity` units of `sku`.

    Args:
      sku: Catalog SKU, for example rice-5kg.
      quantity: Units to buy.
      deadline: Latest acceptable delivery date as YYYY-MM-DD, if the request sets one.

    Returns eligible quotes ranked cheapest first, then earliest delivery, and
    ineligible quotes with the reasons they fail.
    """
    return quote_comparison(
        tool_context.state[SNAPSHOT], sku, quantity, deadline
    )


def list_overdue(tool_context) -> dict:
    """Lists customers with overdue invoices and their total overdue balance in paise."""
    return overdue_summary(tool_context.state[SNAPSHOT])


def preview_reminder(customer: str, tool_context) -> dict:
    """Previews the payment reminder for one overdue customer (ID like C-03, or name). Does not send it."""
    return reminder_preview(tool_context.state[SNAPSHOT], customer)


SPECIALISTS = {
    "inventory": (
        "Identify the catalog SKU, pack size, quantity, and buy versus target-stock intent. "
        "Use check_stock and list_low_stock to read current stock levels.",
        (check_stock, list_low_stock),
    ),
    "procurement": (
        "Extract the local delivery deadline. "
        "Use compare_quotes to see which suppliers fit the quantity and deadline, and why others do not.",
        (compare_quotes,),
    ),
    "finance": (
        "Identify whether the requester wants to follow up on overdue invoices. "
        "Use list_overdue to read per-customer overdue totals.",
        (list_overdue,),
    ),
    "messaging": (
        "Determine whether drafting customer reminders is part of this request. "
        "Use preview_reminder to see what a reminder would say. You cannot send messages.",
        (preview_reminder,),
    ),
}


def make_agent():
    from google.adk.agents import Agent
    from google.adk.tools import FunctionTool
    from google.adk.tools.agent_tool import AgentTool

    model = os.environ["PLANNER_MODEL"]
    specialists = [
        AgentTool(
            agent=Agent(
                name=name,
                model=model,
                description=task,
                instruction=task
                + " Your tools are read-only views of this shop. Call each tool at most once, then reply in one or two "
                "sentences with what it showed; never claim anything was ordered or sent.",
                tools=[FunctionTool(fn) for fn in tools],
            )
        )
        for name, (task, tools) in SPECIALISTS.items()
    ]
    return Agent(
        name="vyapaar_planner",
        model=model,
        tools=specialists,
        output_schema=WirePlan,
        instruction="Interpret the shop request in English, Hindi or Hinglish. Decide which facts you need, then "
        "consult every relevant specialist at most once, all in the same turn, and inspect their results. Do not "
        "consult a specialist again; answer right after their replies. Always include shop_date in each request you "
        "send a specialist. Resolve relative dates yourself against shop_date (today/aaj = shop_date, tomorrow/kal = "
        "shop_date + 1 day, parso = + 2 days); a deadline is never before shop_date. "
        "Use only the supplied catalog. Leave ambiguous fields null so the owner is asked. "
        "Spoken requests may repeat or correct themselves; when a detail is stated more than once, the last value wins. "
        "If the request is not about buying stock or reminding customers with overdue payments, set purchase and "
        "reminders to false and do not consult any specialist. "
        "You only propose a plan: you cannot place orders or send reminders, and the deterministic workflow chooses "
        "the supplier and drafts messages before the owner approves. Never claim an order or reminder was sent. "
        'Return only a JSON object {"intent": <object matching the schema below>, "rationale": <one or two sentences '
        "citing what the specialists found, such as the cheapest eligible supplier and total or how many customers "
        "are overdue>}. Intent schema: " + json.dumps(Intent.model_json_schema()),
    )


class LocalApp:
    """In-process ADK runner exposing the Agent Engine session/query surface used by `plan`.

    vertexai's AdkApp forces GOOGLE_GENAI_USE_VERTEXAI=1 process-wide, which breaks Gemini API
    keys for every other client in the server, so it is used only for Agent Engine deployment.
    """

    def __init__(self, agent):
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService

        self.sessions = InMemorySessionService()
        self.runner = Runner(app_name="vyapaar", agent=agent, session_service=self.sessions)

    async def async_create_session(self, *, user_id, state):
        session = await self.sessions.create_session(
            app_name="vyapaar", user_id=user_id, state=state
        )
        return {"id": session.id}

    async def async_stream_query(self, *, user_id, session_id, message):
        from google.genai import types

        content = types.Content(role="user", parts=[types.Part(text=message)])
        async for event in self.runner.run_async(
            user_id=user_id, session_id=session_id, new_message=content
        ):
            yield event

    async def async_delete_session(self, *, user_id, session_id):
        await self.sessions.delete_session(
            app_name="vyapaar", user_id=user_id, session_id=session_id
        )


def engine():
    """The deployed Agent Engine when configured, otherwise an in-process ADK runner."""
    resource = os.getenv("AGENT_ENGINE_RESOURCE")
    if resource:
        import vertexai

        client = vertexai.Client(
            project=os.environ["GOOGLE_CLOUD_PROJECT"],
            location=os.environ["GOOGLE_CLOUD_LOCATION"],
        )
        return client.agent_engines.get(name=resource)
    return LocalApp(make_agent())


async def plan(text, snap, actor, app=None):
    """Returns the validated Intent and a short planner rationale."""
    app = app or engine()
    message = json.dumps(
        {
            "request": text,
            "catalog": [
                {k: row[k] for k in ("id", "name", "pack")} for row in snap["stock"]
            ],
            "shop_date": snap["shop_date"],
        },
        ensure_ascii=False,
    )
    session = await app.async_create_session(user_id=actor, state={SNAPSHOT: snap})
    answer = ""
    try:
        async for event in app.async_stream_query(
            user_id=actor, session_id=session["id"], message=message
        ):
            if not isinstance(event, dict):
                event = event.model_dump(exclude_none=True)
            if event.get("author") != "vyapaar_planner":
                continue
            for part in event.get("content", {}).get("parts", []):
                if part.get("text") and not part.get("thought"):
                    answer = part["text"]
    finally:
        # A failing or slow cleanup must never cost a good plan.
        try:
            await asyncio.wait_for(
                app.async_delete_session(user_id=actor, session_id=session["id"]), 5
            )
        except Exception:
            logger.warning("Planner session cleanup failed", exc_info=True)
    answer = answer.strip()
    if answer.startswith("```"):
        # Strip ```json … ``` fences, including a single-line fence.
        answer = answer[3:].removesuffix("```")
        if answer[:4].lower() == "json":
            answer = answer[4:]
        answer = answer.strip()
    result = Plan.model_validate_json(answer)
    if result.intent.sku:
        # Naming an item means buying it (same rule as the offline interpreter);
        # the model sometimes fills it but leaves purchase false.
        result.intent.purchase = True
    if result.intent.deadline and result.intent.deadline < date.fromisoformat(snap["shop_date"]):
        # A past deadline is a misread date; leave it unset so the owner is asked.
        result.intent.deadline = None
    return result.intent, " ".join(result.rationale.split())[:RATIONALE_LIMIT]
