"""Invoice photo capture: Gemini field extraction, deterministic checks, private photo storage."""

import base64
import binascii
import os
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .phone import normalize_phone

CAPTURE_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
}
EXT_TYPES = {ext: mime for mime, ext in CAPTURE_TYPES.items()}
MAX_PHOTO_BYTES = 8 * 1024 * 1024
PHOTO_REF = re.compile(r"[0-9a-f]{32}\.(?:jpg|png|webp|heic)")
INVOICE_ID = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$"
FIELDS = ("id", "name", "issued", "due", "balance", "phone")

Level = Literal["high", "low"]

CAPTURES_PER_SHOP = 2
_busy: dict[str, int] = {}
_busy_lock = threading.Lock()


@contextmanager
def slot(shop):
    """At most CAPTURES_PER_SHOP model calls run per shop; extra ones get 429."""
    with _busy_lock:
        if _busy.get(shop, 0) >= CAPTURES_PER_SHOP:
            raise HTTPException(429, "Another invoice photo is being read. Try again in a moment.")
        _busy[shop] = _busy.get(shop, 0) + 1
    try:
        yield
    finally:
        with _busy_lock:
            _busy[shop] -= 1
            if not _busy[shop]:
                del _busy[shop]


class ExtractedItem(BaseModel):
    description: str = Field(description="Item name in English, e.g. 'Toor dal'.")
    pack: str | None = Field(description="Pack size or unit, e.g. '1 kg packet'.")
    quantity: int = Field(description="Whole number of packs sold.")
    unit_paise: int = Field(description="Price per pack in paise (rupees x 100).")
    confidence: Level


class FieldConfidence(BaseModel):
    customer: Level
    invoice_number: Level
    issued: Level
    due: Level
    balance: Level
    phone: Level


class Extraction(BaseModel):
    customer: str | None = Field(description="Billed customer name in Latin script.")
    invoice_number: str | None = Field(description="Invoice or bill number as printed.")
    issued: str | None = Field(description="Invoice date as YYYY-MM-DD.")
    due: str | None = Field(description="Payment due date as YYYY-MM-DD.")
    items: list[ExtractedItem]
    balance_paise: int | None = Field(
        description="Amount the customer still owes, in paise (rupees x 100)."
    )
    phone: str | None = Field(description="Customer mobile number if visible.")
    confidence: FieldConfidence
    notes: str = Field(description="Short English notes on anything unclear.")


class CaptureRequest(BaseModel):
    image: str = Field(min_length=1, max_length=12_000_000, description="Base64 photo bytes.")
    mime_type: str = Field(max_length=40)


class CapturedItem(BaseModel):
    description: str = Field(min_length=1, max_length=120)
    pack: str = Field(default="", max_length=60)
    quantity: int = Field(ge=1, le=100_000)
    unit_paise: int = Field(ge=0, le=10_000_000_000)


class ConfirmedInvoice(BaseModel):
    id: str = Field(pattern=INVOICE_ID)
    name: str = Field(min_length=1, max_length=100)
    issued: date | None = None
    due: date
    balance: int = Field(ge=0, le=1_000_000_000_000)
    items: list[CapturedItem] = Field(default_factory=list, max_length=100)
    phone: str = Field(default="", max_length=35)
    photo: str | None = Field(default=None, max_length=60)


class CaptureUnavailable(Exception):
    """Gemini is not configured or could not be reached."""


class Unreadable(Exception):
    """The model returned no usable invoice for the photo."""


def model():
    return os.getenv("CAPTURE_MODEL") or os.getenv("PLANNER_MODEL")


def sniff(data, mime_type):
    """True when the bytes carry the signature of the declared image type."""
    if mime_type == "image/jpeg":
        return data[:3] == b"\xff\xd8\xff"
    if mime_type == "image/png":
        return data[:8] == b"\x89PNG\r\n\x1a\n"
    if mime_type == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime_type == "image/heic":
        return data[4:8] == b"ftyp" and data[8:12] in {
            b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"
        }
    return False


def prompt(catalog, today):
    products = "; ".join(f"{p['name']} ({p['pack']})" for p in catalog) or "none"
    return f"""You read photos of Indian shop invoices, bills and credit-ledger slips (udhaar/khata).
They may be printed or handwritten, in English, Hindi (Devanagari) or Hinglish.
Today is {today.isoformat()}. Extract the sale for one customer:
- customer: the buyer (billed to / naam / grahak), transliterated to Latin script. Not the seller.
- invoice_number: the bill/invoice number (bill no., chalan, kramank) exactly as printed.
- issued and due: ISO dates YYYY-MM-DD. Indian dates are written day first (12/01/26 is 12 January 2026).
  If only credit terms are given (e.g. "15 din", "net 30"), compute the due date from the issue date and mark due low.
  If no due date can be found, return null.
- items: one entry per line. Quantity is a whole number of packs; if the line uses a loose or fractional
  quantity (2.5 kg), set pack to that quantity, quantity to 1, unit_paise to the line amount, and mark it low.
  Prefer these shop product names when the line clearly matches: {products}.
- balance_paise: the amount still owed (grand total, minus any advance/paid/jama), in paise. Rs 1,250.50 is 125050.
- phone: the customer's mobile number only if visible, else null.
Confidence: "high" only when the value is clearly legible and unambiguous; otherwise "low".
Never guess a missing value: return null and mark it low. Put brief English notes about unclear parts in notes."""


def generate(image_bytes, mime_type, text, model_name):
    """Ask Gemini for a structured extraction. Returns an Extraction or None."""
    from google import genai
    from google.genai import types

    try:
        client = genai.Client()
    except Exception as e:
        raise CaptureUnavailable(
            "Gemini credentials are missing. Set GOOGLE_API_KEY, or GOOGLE_GENAI_USE_VERTEXAI=true "
            "with GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION."
        ) from e
    response = client.models.generate_content(
        model=model_name,
        contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime_type), text],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=Extraction,
            http_options=types.HttpOptions(timeout=90_000),
        ),
    )
    parsed = response.parsed
    return parsed if isinstance(parsed, Extraction) else None


def rupees(paise):
    return f"₹{paise / 100:,.2f}"


def parse_date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def review(raw, today):
    """Turn a model extraction into an editable draft, downgrading anything that fails a check."""
    c = raw.confidence
    confidence = {
        "id": c.invoice_number,
        "name": c.customer,
        "issued": c.issued,
        "due": c.due,
        "balance": c.balance,
        "phone": c.phone,
    }
    notes = [raw.notes.strip()] if raw.notes and raw.notes.strip() else []

    def low(field, note=None):
        confidence[field] = "low"
        if note:
            notes.append(note)

    name = " ".join((raw.customer or "").split())[:100]
    if not name:
        low("name", "The customer name could not be read.")
    number = (raw.invoice_number or "").strip()
    invoice_id = re.sub(r"[^A-Za-z0-9._-]+", "-", number).strip("-._")[:40]
    if not invoice_id:
        low("id", "The invoice number could not be read.")
    elif invoice_id != number:
        low("id", f"Invoice number '{number}' was changed to '{invoice_id}' for filing.")

    dates = {}
    for field, label in (("issued", "issue"), ("due", "due")):
        value = getattr(raw, field)
        parsed = parse_date(value)
        if parsed is None:
            low(
                field,
                f"The {label} date '{value}' is not a valid date." if value else None,
            )
        elif not today.year - 5 <= parsed.year <= today.year + 5:
            low(field, f"The {label} date {parsed.isoformat()} looks implausible.")
        dates[field] = parsed
    if dates["due"] is None:
        notes.append("Enter the payment due date.")
    if dates["issued"] and dates["issued"] > today:
        low("issued", "The issue date is in the future.")
    if dates["issued"] and dates["due"] and dates["due"] < dates["issued"]:
        low("issued")
        low("due", "The due date is before the issue date.")

    items = []
    for index, item in enumerate(raw.items):
        row = {
            "description": " ".join(item.description.split())[:120],
            "pack": " ".join((item.pack or "").split())[:60],
            "quantity": item.quantity,
            "unit_paise": item.unit_paise,
        }
        ok = row["description"] and item.quantity >= 1 and item.unit_paise >= 0
        confidence[f"items.{index}"] = item.confidence if ok else "low"
        items.append(row)
    total = sum(i["quantity"] * i["unit_paise"] for i in items)

    balance = raw.balance_paise
    if balance is None or balance < 0:
        balance = max(total, 0)
        low("balance", "The balance could not be read.")
    elif items and total != balance:
        low(
            "balance",
            f"Line items add up to {rupees(total)} but the balance reads {rupees(balance)}.",
        )
        for index in range(len(items)):
            confidence[f"items.{index}"] = "low"

    phone = normalize_phone(raw.phone)
    if phone and (
        not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone)
        or (phone.startswith("+91") and not re.fullmatch(r"\+91[6-9][0-9]{9}", phone))
    ):
        low("phone", "The phone number is incomplete. Enter it with the country code.")

    return {
        "draft": {
            "id": invoice_id,
            "name": name,
            "issued": dates["issued"].isoformat() if dates["issued"] else "",
            "due": dates["due"].isoformat() if dates["due"] else "",
            "items": items,
            "balance": balance,
            "phone": phone,
        },
        "confidence": confidence,
        "notes": notes,
    }


def extract(image_bytes, mime_type, catalog, today):
    """Read invoice fields from a photo. Raises CaptureUnavailable or Unreadable."""
    name = model()
    if not name:
        raise CaptureUnavailable(
            "Invoice capture needs a Gemini model. Set CAPTURE_MODEL (or PLANNER_MODEL)."
        )
    raw = generate(image_bytes, mime_type, prompt(catalog, today), name)
    if raw is None:
        raise Unreadable(
            "No invoice could be read from this photo. Retake it in good light with the whole bill in frame."
        )
    return review(raw, today)


def decode(body):
    """Validate an uploaded photo and return its bytes (422 on bad input)."""
    if body.mime_type not in CAPTURE_TYPES:
        raise HTTPException(422, "Upload a JPEG, PNG, WebP or HEIC photo.")
    try:
        data = base64.b64decode(body.image, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "The photo upload is damaged. Choose the photo again.")
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(422, "The photo is larger than 8 MB. Retake it at a lower resolution.")
    if not sniff(data, body.mime_type):
        raise HTTPException(422, "The file is not a valid JPEG, PNG, WebP or HEIC image.")
    return data


def match_customer(rows, phone):
    """Existing customer id with this mobile number. Customers are identified by mobile only:
    names can repeat, so a name never links an invoice to an existing customer."""
    phone = normalize_phone(phone)
    if not phone:
        return None
    for row in sorted(rows, key=lambda r: r.get("customer") or ""):
        if row.get("customer") and normalize_phone(row.get("phone") or "") == phone:
            return row["customer"]
    return None


def customer_for(rows, phone):
    """Customer id for a mobile number: the existing customer with it, else the next free C-NN."""
    customer = match_customer(rows, phone)
    if customer is not None:
        return customer
    numbers = [
        int(m.group(1))
        for r in rows
        if (m := re.fullmatch(r"C-(\d+)", r.get("customer") or ""))
    ]
    return f"C-{max(numbers, default=0) + 1:02}"


def annotate(tx, shop, result):
    """Flag a duplicate invoice number and show which customer the draft would file under."""
    draft = result["draft"]
    rows = tx.items(shop, "invoices", fields=("customer", "phone"))
    customer = match_customer(rows, draft["phone"]) or ""
    duplicate = bool(draft["id"]) and tx.get(shop, "invoices", draft["id"]) is not None
    # Return a new result: Firestore may rerun this transaction function.
    return {
        **result,
        "draft": {**draft, "customer": customer},
        "confidence": result["confidence"] | ({"id": "low"} if duplicate else {}),
        "notes": result["notes"]
        + ([f"Invoice {draft['id']} already exists. Check the invoice number."] if duplicate else []),
    }


def save(tx, shop, uid, body, name, phone, created):
    """Persist a confirmed captured invoice; reuse or allocate the customer id."""
    if tx.get(shop, "invoices", body.id) is not None:
        raise HTTPException(409, f"Invoice {body.id} already exists. Check the invoice number.")
    rows = tx.items(shop, "invoices", fields=("customer", "phone"))
    customer = customer_for(rows, phone)
    invoice = {
        "id": body.id,
        "customer": customer,
        "name": name,
        "due": body.due.isoformat(),
        "balance": body.balance,
        "items": [item.model_dump() for item in body.items],
        "issued": body.issued.isoformat() if body.issued else None,
        "phone": phone,
        "photo": body.photo,
        "source": "capture",
        "created": created.isoformat(),
        "created_by": uid,
    }
    tx.put(shop, "invoices", body.id, invoice)
    return invoice


class LocalPhotos:
    """Photos on local disk under DATA_DIR/uploads/{shop}/."""

    def __init__(self, root):
        self.root = Path(root)

    def put(self, shop, data, mime_type):
        ref = f"{uuid.uuid4().hex}.{CAPTURE_TYPES[mime_type]}"
        folder = self.root / shop
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ref).write_bytes(data)
        return ref

    def get(self, shop, ref):
        if not PHOTO_REF.fullmatch(ref or ""):
            return None
        path = self.root / shop / ref
        return (path.read_bytes(), EXT_TYPES[ref.rsplit(".", 1)[1]]) if path.is_file() else None

    def exists(self, shop, ref):
        return bool(PHOTO_REF.fullmatch(ref or "")) and (self.root / shop / ref).is_file()


class CloudPhotos:
    """Private Cloud Storage objects at shops/{shop}/invoice-photos/{ref}."""

    def __init__(self, bucket):
        self.name = bucket
        self._bucket = None

    def bucket(self):
        if self._bucket is None:
            from google.cloud import storage

            self._bucket = storage.Client(
                project=os.environ.get("GOOGLE_CLOUD_PROJECT")
            ).bucket(self.name)
        return self._bucket

    def blob(self, shop, ref):
        return self.bucket().blob(f"shops/{shop}/invoice-photos/{ref}")

    def put(self, shop, data, mime_type):
        ref = f"{uuid.uuid4().hex}.{CAPTURE_TYPES[mime_type]}"
        self.blob(shop, ref).upload_from_string(data, content_type=mime_type)
        return ref

    def get(self, shop, ref):
        from google.api_core.exceptions import NotFound

        if not PHOTO_REF.fullmatch(ref or ""):
            return None
        try:
            data = self.blob(shop, ref).download_as_bytes()
        except NotFound:
            return None
        return data, EXT_TYPES[ref.rsplit(".", 1)[1]]

    def exists(self, shop, ref):
        return bool(PHOTO_REF.fullmatch(ref or "")) and self.blob(shop, ref).exists()


def photo_store(data_dir):
    """Cloud Storage when STORAGE_BUCKET is set; local disk otherwise, except on Cloud Run."""
    bucket = os.getenv("STORAGE_BUCKET")
    if bucket:
        return CloudPhotos(bucket)
    if os.getenv("K_SERVICE"):
        return None  # Cloud Run disk is ephemeral; refuse rather than lose photos.
    return LocalPhotos(Path(data_dir) / "uploads")
