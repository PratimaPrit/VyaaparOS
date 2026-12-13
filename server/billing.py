"""Counter bills: the owner records what a customer took; stock goes down and an invoice is written."""

import re
from collections import Counter
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from .capture import customer_for
from .workflows import INVOICE_FIELDS

# Dashboard projection for the Billing view: totals need the line items.
BILL_FIELDS = INVOICE_FIELDS + ("issued", "items", "source", "paid_at", "paid_amount", "phone", "created")
# Seeded demo invoices are INV-1001..INV-1012; counter bills continue after them.
SEEDED_LAST = 1012


class BillItem(BaseModel):
    sku: str = Field(pattern=r"^[a-z0-9-]{1,60}$")
    quantity: int = Field(default=0, ge=0, le=100_000)  # sealed packs
    loose: int = Field(default=0, ge=0, le=100_000_000)  # grams or ml, for items sold loose
    unit_paise: int = Field(ge=0, le=100_000_000)  # per pack, or per kg/L when loose

    @model_validator(mode="after")
    def one_amount(self):
        if (self.quantity > 0) == (self.loose > 0):
            raise ValueError("Give each line either a pack quantity or a loose amount.")
        return self


def line_total(item):
    """Paise for one invoice line. A loose quantity (kg or L, to the gram) rounds half up."""
    quantity, rate = item["quantity"], item["unit_paise"]
    if quantity == int(quantity):
        return int(quantity) * rate
    return (round(quantity * 1000) * rate + 500) // 1000


def measure(amount, unit):
    """1500, "kg" -> "1.5 kg"."""
    return f"{amount / 1000:g} {unit}"


def available(row):
    """Grams (or ml) on hand for an item sold loose: sealed packs plus the open one."""
    return row["stock"] * row["pack_size"] + row.get("loose", 0)


def take(row, packs, loose):
    """Stock row after selling sealed packs, then a loose amount from the open pack,
    opening as many sealed packs as that needs."""
    if not row.get("pack_size"):
        return row | {"stock": row["stock"] - packs}
    stock, opened = row["stock"] - packs, row.get("loose", 0)
    if loose > opened:
        opening = -(-(loose - opened) // row["pack_size"])
        stock -= opening
        opened += opening * row["pack_size"]
    return row | {"stock": stock, "loose": opened - loose}


class BillRequest(BaseModel):
    request_id: UUID
    customer: str | None = Field(default=None, pattern=r"^C-\d+$")
    name: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=35)
    items: list[BillItem] = Field(min_length=1, max_length=50)
    paid: bool


def next_invoice_id(rows):
    """Next counter-bill number. Only bills drive the counter, so a captured `INV-99999` cannot
    hijack it; an id already taken (for example by a captured invoice) is skipped."""
    numbers = [
        int(m.group(1))
        for r in rows
        if r.get("source") == "bill" and (m := re.fullmatch(r"INV-(\d+)", r.get("id") or ""))
    ]
    taken = {r["id"] for r in rows}
    n = max(numbers, default=SEEDED_LAST) + 1
    while f"INV-{n:04}" in taken:
        n += 1
    return f"INV-{n:04}"


def create_bill(tx, shop, uid, body, name, phone, at):
    """Write one bill as an invoice and decrement stock; a repeated request_id returns the first bill.

    All reads happen before any write so the function is valid as a Firestore transaction.
    """
    key = body.request_id.hex
    done = tx.get(shop, "bill_requests", key)
    if done is not None:
        return tx.get(shop, "invoices", done["invoice"])
    settings = tx.get(shop, "settings", "shop") or {}
    rows = tx.items(
        shop, "invoices", fields=("id", "customer", "name", "phone", "source", "created", "issued")
    )
    if body.customer:
        customer = body.customer
    elif name:
        customer = customer_for(rows, phone)
    else:
        raise HTTPException(422, "Pick a customer or enter the new customer's name.")
    # Newest first, so an existing customer keeps their latest name and phone.
    known = sorted(
        (r for r in rows if r.get("customer") == customer),
        key=lambda r: (r.get("created") or "", r.get("issued") or "", r["id"]),
        reverse=True,
    )
    if body.customer:
        if not known:
            raise HTTPException(422, f"Customer {customer} was not found. Pick a customer from the list.")
        name = known[0]["name"]
    phone = phone or next((r["phone"] for r in known if r.get("phone")), "")
    packs, loose = Counter(), Counter()
    for item in body.items:
        packs[item.sku] += item.quantity
        loose[item.sku] += item.loose
    stock = {sku: tx.get(shop, "stock", sku) for sku in packs}
    for sku in packs:
        row = stock[sku]
        if row is None:
            raise HTTPException(422, f"Unknown item {sku}. Pick an item from the inventory.")
        label = f"{row['name']} ({row['pack']})"
        if loose[sku] and not row.get("pack_size"):
            raise HTTPException(422, f"{label} is sold by the pack only.")
        if packs[sku] > row["stock"]:
            raise HTTPException(409, f"Only {row['stock']} left of {label}.")
        if loose[sku] and packs[sku] * row["pack_size"] + loose[sku] > available(row):
            left = measure(available(row), row["loose_unit"])
            raise HTTPException(409, f"Only {left} left of {label}.")
    invoice_id = next_invoice_id(rows)
    today = at.date().isoformat()
    items = []
    for item in body.items:
        row = stock[item.sku]
        line = {"sku": item.sku, "description": row["name"], "unit_paise": item.unit_paise}
        if item.loose:
            line |= {"pack": "Loose", "quantity": item.loose / 1000, "unit": row["loose_unit"]}
        else:
            line |= {"pack": row["pack"], "quantity": item.quantity}
        items.append(line)
    total = sum(line_total(i) for i in items)
    if not total:
        raise HTTPException(422, "The bill total is ₹0. Add a price.")
    invoice = {
        "id": invoice_id,
        "customer": customer,
        "name": name,
        "phone": phone,
        "issued": today,
        "due": today,
        "seller": settings.get("name", shop),
        "items": items,
        "balance": 0 if body.paid else total,
        "source": "bill",
        "created": at.isoformat(),
        "created_by": uid,
        **({"paid_at": at.isoformat()} if body.paid else {}),
    }
    for sku in packs:
        tx.put(shop, "stock", sku, take(stock[sku], packs[sku], loose[sku]))
    tx.put(shop, "invoices", invoice_id, invoice)
    tx.put(shop, "bill_requests", key, {"invoice": invoice_id, "created": at.isoformat()})
    return invoice


def mark_paid(tx, shop, invoice_id, at):
    """Settle an unpaid invoice in full (payment taken at the counter)."""
    invoice = tx.get(shop, "invoices", invoice_id)
    if invoice is None:
        raise HTTPException(404, "Invoice not found.")
    if invoice["balance"] <= 0:
        raise HTTPException(409, f"Invoice {invoice_id} is already paid.")
    invoice = invoice | {"balance": 0, "paid_at": at.isoformat(), "paid_amount": invoice["balance"]}
    tx.put(shop, "invoices", invoice_id, invoice)
    return invoice
