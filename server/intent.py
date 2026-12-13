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
    deadline: date | None = None

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, v):
        if v and not re.fullmatch(r"[a-zA-Z0-9-]+", v):
            raise ValueError("Invalid SKU")
        return v


ALIASES = {
    "rice": r"\b(?:rice|chawal|chaawal)\b|चावल",
    "atta": r"\b(?:wheat|flour|atta)\b|आटा|आटे",
    "dal": r"\b(?:dal|daal)\b|दाल",
    "oil": r"\b(?:oil|tel)\b|तेल",
    "sugar": r"\b(?:sugar|cheeni)\b|चीनी",
}
SKUS = {"atta": "atta-5kg", "dal": "dal-1kg", "oil": "oil-1l", "sugar": "sugar-1kg"}
# Pack sizes by product, keyed by (amount, unit) so a stated weight equal to one pack picks it.
PACKS = {
    "rice": {(5, "kg"): "rice-5kg", (1, "kg"): "rice-1kg"},
    "atta": {(5, "kg"): "atta-5kg"},
    "dal": {(1, "kg"): "dal-1kg"},
    "oil": {(1, "l"): "oil-1l"},
    "sugar": {(1, "kg"): "sugar-1kg"},
}
NUMBERS = {
    "fifty": "50",
    "pachaas": "50",
    "pachas": "50",
    "पचास": "50",
}
UNITS = r"kgs?|kilos?|kilograms?|किलो|litres?|liters?|ltrs?|l"
UNIT = rf"(?:{UNITS})(?![a-z])"
BUY = (
    r"\b(?:order\w*|buy|purchase|restock|replenish|mang[wv]a\w*|mangao|kharid\w*|khareed\w*"
    r"|chahiye|chaiye)\b|मंगा|खरीद|चाहिए|ऑर्डर"
)
STATUS = r"\b(?:status|track|tracking|where|kahan|kab aayega)\b"
REMIND = (
    r"\b(?:remind\w*|yaad|payments?|udh?aar|udhar|baa?ki|b[aá]ka?ya|pending|dues|overdue"
    r"|collect\w*)\b|उधार|बकाया|याद|पेमेंट|रिमाइंड"
)
WEEKDAYS = [
    r"\bmonday\b|\bsom[vw]aa?r\b|सोमवार",
    r"\btuesday\b|\bmangal[vw]aa?r\b|मंगलवार",
    r"\bwednesday\b|\bbudh[vw]aa?r\b|बुधवार",
    r"\bthursday\b|\b(?:guru|brihaspati)[vw]aa?r\b|गुरुवार|बृहस्पतिवार",
    r"\bfriday\b|\bshukra?[vw]aa?r\b|शुक्रवार",
    r"\bsaturday\b|\bshani[vw]aa?r\b|शनिवार",
    r"\bsunday\b|\bravi[vw]aa?r\b|रविवार",
]


def interpret(text, today):
    t = "".join(
        str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text.lower()
    )
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    for word, num in NUMBERS.items():
        t = t.replace(word, num)
    reminders = bool(re.search(REMIND, t))
    products = [k for k, pat in ALIASES.items() if re.search(pat, t)]
    product = products[0] if len(products) == 1 else None
    purchase = bool(products) or bool(re.search(BUY, t) and not re.search(STATUS, t))
    sku = SKUS.get(product)
    # A number with a weight unit is a weight, not a pack count (the owner is asked).
    weights = {
        (int(n), "l" if u.startswith("l") else "kg")
        for n, u in re.findall(rf"(?<!\d)(\d+)\s*({UNIT})", t)
    }
    if product:
        packs = [PACKS[product][w] for w in weights if w in PACKS[product]]
        if len(packs) == 1:
            sku = packs[0]
        elif product == "rice" and not weights and re.search(r"packets?|p[ae]cket|पैकेट", t):
            sku = "rice-1kg"
    q = re.search(
        r"(\d+)\s*(?:(?:rice|chawal|चावल|के|ka|के चावल)\s+){0,3}(?:packet|pack\b|bag|bottle|पैकेट|बैग|बोरी|बोतल)",
        t,
    )
    if not q:
        q = re.search(r"(?:order|buy|restock|order karo|खरीदो)\s+(\d+)\b(?!\s*" + UNIT + ")", t)
    quantity = int(q[1]) if q and 0 < int(q[1]) <= 100000 else None
    if len(products) > 1:
        # Two items in one request: ask rather than silently dropping one.
        sku = quantity = None
    deadline = None
    explicit = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t)
    weekday = next((i for i, pat in enumerate(WEEKDAYS) if re.search(pat, t)), None)
    if explicit:
        try:
            deadline = date.fromisoformat(explicit[1])
        except ValueError:
            pass
    elif re.search(r"\bparso\w*\b|day after tomorrow|परसों", t):
        deadline = today + timedelta(days=2)
    elif re.search(r"tomorrow|\bkal\b|कल", t):
        deadline = today + timedelta(days=1)
    elif re.search(r"today|\baaj\b|आज", t):
        deadline = today
    elif weekday is not None:
        deadline = today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 1)
    return Intent(
        purchase=purchase,
        reminders=reminders,
        sku=sku,
        quantity=quantity,
        mode="target"
        if re.search(r"target|stock (?:level )?to|bring .*stock to", t)
        else "buy",
        deadline=deadline,
    )
