"""Offline interpreter for the demo catalog. Ambiguous constraints require review."""

import re
import unicodedata
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purchase: bool = False
    reminders: bool = False
    sku: str | None = Field(None, max_length=60)
    quantity: int | None = Field(None, ge=1, le=100000)
    mode: Literal["buy", "target"] = "buy"
    budget: int | None = Field(
        None, ge=0, le=10**12, description="Maximum total in integer INR paise"
    )
    deadline: date | None = None

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, v):
        if v and not re.fullmatch(r"[a-zA-Z0-9-]+", v):
            raise ValueError("Invalid SKU")
        return v


ALIASES = {
    "rice": r"rice|chawal|chaawal|चावल",
    "atta": r"wheat|flour|atta|आटा|आटे",
    "dal": r"dal|daal|दाल",
    "oil": r"oil|tel|तेल",
    "sugar": r"sugar|cheeni|चीनी",
}
NUMBERS = {
    "fifty": "50",
    "pachaas": "50",
    "pachas": "50",
    "पचास": "50",
    "ten thousand": "10000",
    "das hazaar": "10000",
    "das hazar": "10000",
    "दस हजार": "10000",
    "दस हज़ार": "10000",
}


def interpret(text, today):
    t = "".join(
        str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text.lower()
    )
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    for word, num in NUMBERS.items():
        t = t.replace(word, num)
    reminders = bool(
        re.search(
            r"remind|overdue|dues|बकाया|रिमाइंड|याद दिल|baki|b[aá]ka?ya|yaad dila", t
        )
    )
    product = next((k for k, pat in ALIASES.items() if re.search(pat, t)), None)
    purchase = bool(
        product or re.search(r"order|purchase|restock|replenish|खरीद|मंगा|ऑर्डर", t)
    )
    sku = {
        "atta": "atta-5kg",
        "dal": "dal-1kg",
        "oil": "oil-1l",
        "sugar": "sugar-1kg",
    }.get(product)
    if product == "rice":
        if re.search(r"5\s*(?:kg|किलो)", t):
            sku = "rice-5kg"
        elif re.search(r"1\s*(?:kg|किलो)|packets?|p[ae]cket|पैकेट", t):
            sku = "rice-1kg"
    q = re.search(
        r"(\d+)\s*(?:(?:rice|chawal|चावल|के|ka|के चावल)\s+){0,3}(?:packet|pack\b|bag|bottle|पैकेट|बैग|बोरी|बोतल)",
        t,
    )
    if not q:
        q = re.search(r"(?:order|buy|restock|order karo|खरीदो)\s+(\d+)\b", t)
    amount = re.search(
        r"(?:₹|rs\.?\s*|inr\s*|under\s*|budget(?: of)?\s*|maximum\s*)\s*(\d+(?:\.\d{1,2})?)",
        t,
    )
    if not amount:
        amount = re.search(r"(\d+(?:\.\d{1,2})?)\s*(?:rupees|rupay|rupaye|रुपये|रुपए)", t)
    from decimal import Decimal

    deadline = None
    explicit = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t)
    if explicit:
        try:
            deadline = date.fromisoformat(explicit[1])
        except ValueError:
            pass
    elif re.search(r"tomorrow|\bkal\b|कल", t):
        deadline = today + timedelta(days=1)
    elif re.search(r"today|\baaj\b|आज", t):
        deadline = today
    return Intent(
        purchase=purchase,
        reminders=reminders,
        sku=sku,
        quantity=int(q[1]) if q and 0 < int(q[1]) <= 100000 else None,
        mode="target"
        if re.search(r"target|stock (?:level )?to|bring .*stock to", t)
        else "buy",
        budget=int(Decimal(amount[1]) * 100)
        if amount and Decimal(amount[1]) <= 10**10
        else None,
        deadline=deadline,
    )
