import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from . import billing, capture
from .intent import Intent, interpret
from .invoice_pdf import invoice_pdf
from .observability import setup_logging
from .seed import PLATFORM, SHOPS, merchant, merchants, new_merchant_id, now, put_member, seed
from .store import FirestoreStore, SQLiteStore
from . import notify
from .phone import phone_number
from .workflows import FLOW_FIELDS, INVOICE_FIELDS, Workflows, find, sms_preview


def runtime_config(env=os.environ):
    """Return (firebase auth?, store kind). Unknown or unsafe combinations fail closed."""
    cloud_run = bool(env.get("K_SERVICE"))
    auth = env.get("AUTH_MODE", "firebase" if cloud_run else "demo").strip().lower()
    if auth not in {"demo", "firebase"}:
        raise RuntimeError("AUTH_MODE must be demo or firebase.")
    if cloud_run and auth != "firebase":
        raise RuntimeError("Cloud Run requires Firebase authentication.")
    kind = env.get("STORE", "firestore" if auth == "firebase" else "sqlite").strip().lower()
    if kind not in {"sqlite", "firestore"}:
        raise RuntimeError("STORE must be sqlite or firestore.")
    if kind == "firestore" and auth == "demo":
        raise RuntimeError("Demo authentication cannot front STORE=firestore. Use AUTH_MODE=firebase.")
    return auth == "firebase", kind


def session_key(data):
    """Read the demo session signing key, creating it owner-readable only (0600)."""
    data.mkdir(parents=True, exist_ok=True)
    keyfile = data / "session.key"
    try:
        fd = os.open(keyfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return keyfile.read_text()
    key = secrets.token_hex(32)
    with os.fdopen(fd, "w") as fh:
        fh.write(key)
    return key


setup_logging()
# Password sign-ins need an SMS second factor. "off" only for projects that cannot send SMS
# yet (Firebase SMS multi-factor needs Identity Platform, which needs billing).
PASSWORD_2FA = os.getenv("PASSWORD_2FA", "sms").strip().lower()
if PASSWORD_2FA not in {"sms", "off"}:
    raise RuntimeError("PASSWORD_2FA must be sms or off.")
ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("DATA_DIR", str(ROOT / ".data")))
CLOUD, STORE_KIND = runtime_config()
store = FirestoreStore() if STORE_KIND == "firestore" else SQLiteStore(DATA / "shops.sqlite")
service = Workflows(store)
photos = capture.photo_store(DATA)
logger = logging.getLogger("vyapaar")
if not CLOUD:
    signer = URLSafeTimedSerializer(session_key(DATA), salt="vyapaar-demo")
else:
    import firebase_admin

    if not firebase_admin._apps:
        firebase_admin.initialize_app()


async def recover():
    while True:
        try:
            for shop, key in await asyncio.to_thread(store.running):
                await asyncio.to_thread(service.execute, shop, key)
        except Exception:
            logger.exception("Workflow recovery scan failed")
        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app):
    if STORE_KIND == "sqlite":
        for shop in SHOPS:
            seed(store, shop)
    task = asyncio.create_task(recover())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


CAPTURE_BODY_LIMIT = 12 * 1024 * 1024
API_BODY_LIMIT = 64 * 1024


class BodyTooLarge(HTTPException):
    def __init__(self, limit):
        super().__init__(
            413,
            "The photo upload is larger than 12 MB. Retake it at a lower resolution."
            if limit == CAPTURE_BODY_LIMIT
            else f"The request is larger than {limit // 1024} KB. Send less data.",
        )


class BodyLimit:
    """Reject oversized /api request bodies before routing, by Content-Length and by counted bytes."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (
            scope["type"] != "http"
            or scope["method"] in {"GET", "HEAD"}
            or not path.startswith("/api/")
        ):
            return await self.app(scope, receive, send)
        limit = CAPTURE_BODY_LIMIT if path == "/api/invoices/capture" else API_BODY_LIMIT
        for name, value in scope["headers"]:
            if name == b"content-length" and value.isdigit() and int(value) > limit:
                return await self.reject(limit, scope, receive, send)
        received = 0
        started = False

        async def counted():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLarge(limit)
            return message

        async def watched(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except BodyTooLarge:
            if started:
                raise
            await self.reject(limit, scope, receive, send)

    @staticmethod
    async def reject(limit, scope, receive, send):
        await JSONResponse({"detail": BodyTooLarge(limit).detail}, 413)(scope, receive, send)


app = FastAPI(title="VyapaarOS", lifespan=lifespan)
app.add_middleware(BodyLimit)


def verify(token, unassigned=False):
    """Identity for a bearer token: {"uid", "email", "role", "shop"}; shop is None for the admin.
    With unassigned=True a signed-in user without access gets role None instead of 403."""
    if CLOUD:
        from firebase_admin import auth

        try:
            claims = auth.verify_id_token(token, check_revoked=True)
        except (
            auth.InvalidIdTokenError,
            auth.UserDisabledError,
            auth.UserNotFoundError,
            ValueError,
        ):
            raise HTTPException(401, "Sign in again.")
        uid, email = claims["uid"], claims.get("email")
        verified = bool(claims.get("email_verified"))
        signed_in = claims.get("firebase") or {}
        if (
            PASSWORD_2FA == "sms"
            and signed_in.get("sign_in_provider") == "password"
            and not signed_in.get("sign_in_second_factor")
        ):
            raise HTTPException(
                403,
                "Two-step verification is required. Add your mobile number to finish signing in.",
                headers={"X-Auth-Required": "second-factor"},
            )
        if claims.get("role") == "admin":
            return {"uid": uid, "email": email, "email_verified": verified, "role": "admin", "shop": None}
        merchant_id = claims.get("merchant")

        def membership(tx):
            entry = merchant(tx, merchant_id)
            return entry and tx.get(entry["shop"], "members", uid), entry

        member, entry = store.run(membership) if merchant_id else (None, None)
        if not member or member.get("role") not in {"owner", "staff"}:
            if unassigned:
                return {"uid": uid, "email": email, "email_verified": verified, "role": None, "shop": None}
            raise HTTPException(
                403, f"No access yet. Ask the admin to add {email or 'your account'} to a merchant."
            )
        return {
            "uid": uid, "email": email, "email_verified": verified,
            "role": member["role"], "shop": entry["shop"],
        }
    try:
        identity = signer.loads(token, max_age=86400)
    except BadSignature:
        raise HTTPException(401, "Demo session expired.")
    return {"email": None, "shop": None} | identity


def scoped(identity, merchant_id):
    """Resolve the shop a request acts in. Members use their own; the admin picks one by merchant id."""
    if identity["role"] != "admin":
        return identity
    if not merchant_id:
        raise HTTPException(428, "Choose a merchant by merchant ID.")
    entry = store.run(lambda tx: merchant(tx, merchant_id))
    if entry is None:
        raise HTTPException(404, "Merchant not found.")
    return identity | {"shop": entry["shop"]}


def identity(auth: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]):
    return verify(auth.credentials)


def signed_in(auth: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]):
    """Any signed-in user (two-step verification still enforced), with or without access."""
    return verify(auth.credentials, unassigned=True)


def user(
    who: Annotated[dict, Depends(identity)],
    x_merchant_id: Annotated[str | None, Header()] = None,
):
    return scoped(who, x_merchant_id)


def require_owner(u, detail):
    """Owner permissions: the shop owner, or the platform admin acting in that shop."""
    if u["role"] not in {"owner", "admin"}:
        raise HTTPException(403, detail)


def require_admin(u, detail):
    if u["role"] != "admin":
        raise HTTPException(403, detail)


def admin(who: Annotated[dict, Depends(identity)]):
    require_admin(who, "Only the admin can manage merchants.")
    return who


class Demo(BaseModel):
    shop: Literal["sharma", "mehta"] = "sharma"
    role: Literal["owner", "staff", "admin"] = "owner"


@app.get("/api/config")
def config():
    emulator = os.getenv("FIREBASE_AUTH_EMULATOR_HOST")
    web = json.loads(os.environ.get("FIREBASE_WEB_CONFIG") or "{}")
    body = {
        "auth": "firebase" if CLOUD else "demo",
        "live": bool(os.getenv("LIVE_MODEL")),
        "firebase": web,
        "channels": notify.catalog(),
    }
    if emulator:
        body["emulator"] = "http://" + emulator.removeprefix("http://")
    return body


@app.post("/api/demo-session")
def demo(body: Demo):
    if CLOUD:
        raise HTTPException(404)
    if body.role == "admin":
        return {"token": signer.dumps({"role": "admin", "uid": "admin"})}
    return {
        "token": signer.dumps(
            {"shop": body.shop, "role": body.role, "uid": body.shop + "-" + body.role}
        )
    }


@app.get("/api/me")
def me(
    who: Annotated[dict, Depends(signed_in)],
    x_merchant_id: Annotated[str | None, Header()] = None,
):
    def read(tx):
        if who["role"] == "admin":
            entry = merchant(tx, x_merchant_id) if x_merchant_id else None
            shop = entry and entry["shop"]
        else:
            shop = who["shop"]  # None for a user without access
        settings = shop and tx.get(shop, "settings", "shop")
        if not settings or not settings.get("merchant_id"):
            return None
        return {"id": settings["merchant_id"], "name": settings["name"]}

    return {
        "uid": who["uid"],
        "email": who["email"],
        "role": who["role"],
        "merchant": store.run(read),
    }


@app.get("/api/merchants")
def list_merchants(who: Annotated[dict, Depends(admin)]):
    return store.run(merchants)


class Registration(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


@app.post("/api/merchants/register", status_code=201)
def register_merchant(body: Registration, who: Annotated[dict, Depends(signed_in)]):
    """A signed-in user without access registers a new shop and becomes its owner."""
    if not CLOUD:
        raise HTTPException(404)
    from firebase_admin import auth

    claims = unassigned_claims(auth, who)
    name = " ".join(body.name.split())
    merchant_id = new_merchant_id()
    # The merchant id doubles as the new shop's tenant key. Catalog only: no sample sales.
    seed(store, merchant_id, name=name, merchant_id=merchant_id, samples=False)
    store.run(lambda tx: put_member(tx, merchant_id, who["uid"], who["email"], "owner"))
    auth.set_custom_user_claims(
        who["uid"], {k: v for k, v in claims.items() if k != "shop_id"} | {"merchant": merchant_id}
    )
    return {"merchant": {"id": merchant_id, "name": name}}


def unassigned_claims(auth, who):
    """The account's current custom claims, or 409 if it is already the admin or a member.
    The token may predate a registration or invite accepted a moment ago, so the account is checked too."""
    claims = auth.get_user(who["uid"]).custom_claims or {}
    current = claims.get("merchant")
    if (
        who["role"] is not None
        or claims.get("role") == "admin"
        or (current and store.run(lambda tx: (e := merchant(tx, current)) and tx.get(e["shop"], "members", who["uid"])))
    ):
        raise HTTPException(409, "You already belong to a merchant.")
    return claims


def merchant_shop(merchant_id):
    entry = store.run(lambda tx: merchant(tx, merchant_id))
    if entry is None:
        raise HTTPException(404, "Merchant not found.")
    return entry["shop"]


INVITE_DAYS = 7


def invite_view(invite, at):
    """An invite as returned by the API: a pending invite past its expiry reports "expired"."""
    if invite["status"] == "pending" and datetime.fromisoformat(invite["expires"]) <= at:
        return invite | {"status": "expired"}
    return invite


class NewInvite(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^\s*[^@\s]+@[^@\s]+\s*$")
    role: Literal["owner", "staff"]


TEAM_ONLY = "Only the shop owner or the admin can manage this shop's team."


def team(merchant_id: str, who: Annotated[dict, Depends(identity)]):
    """The admin (any merchant) or an owner of this merchant. An owner naming another merchant gets
    the same 403 as staff, so it never learns whether that merchant exists."""
    if who["role"] == "admin":
        return who
    if who["role"] == "owner":
        entry = store.run(lambda tx: merchant(tx, merchant_id))
        if entry and entry["shop"] == who["shop"]:
            return who
    raise HTTPException(403, TEAM_ONLY)


@app.post("/api/merchants/{merchant_id}/invites", status_code=201)
def create_invite(merchant_id: str, body: NewInvite, who: Annotated[dict, Depends(team)]):
    if body.role == "owner":
        require_admin(who, "Only the admin can invite another owner.")
    email = body.email.strip().lower()
    at = now()

    def invite(tx):
        entry = merchant(tx, merchant_id)
        if entry is None:
            raise HTTPException(404, "Merchant not found.")
        if any((m.get("email") or "").lower() == email for m in tx.items(entry["shop"], "members")):
            raise HTTPException(409, f"{email} is already a member of {entry['name']}.")
        older = [
            i for i in tx.items(PLATFORM, "invites")
            if i["merchant"] == merchant_id and i["email"] == email and i["status"] == "pending"
        ]
        for i in older:
            tx.put(PLATFORM, "invites", i["id"], i | {"status": "revoked"})
        row = {
            "id": uuid4().hex,
            "email": email,
            "merchant": merchant_id,
            "role": body.role,
            "status": "pending",
            "invited_by": who["uid"],
            "created": at.isoformat(),
            "expires": (at + timedelta(days=INVITE_DAYS)).isoformat(),
        }
        tx.put(PLATFORM, "invites", row["id"], row)
        return row

    return store.run(invite)


@app.get("/api/merchants/{merchant_id}/invites")
def list_invites(merchant_id: str, who: Annotated[dict, Depends(team)]):
    merchant_shop(merchant_id)
    at = now()
    rows = store.run(lambda tx: tx.items(PLATFORM, "invites"))
    return sorted(
        (invite_view(i, at) for i in rows if i["merchant"] == merchant_id),
        key=lambda i: (i["created"], i["id"]),
        reverse=True,
    )


@app.delete("/api/merchants/{merchant_id}/invites/{invite_id}")
def revoke_invite(merchant_id: str, invite_id: str, who: Annotated[dict, Depends(team)]):
    def revoke(tx):
        invite = tx.get(PLATFORM, "invites", invite_id)
        if not invite or invite["merchant"] != merchant_id:
            raise HTTPException(404, "Invitation not found.")
        if invite["status"] == "accepted":
            raise HTTPException(409, "This invitation was already accepted.")
        invite["status"] = "revoked"
        tx.put(PLATFORM, "invites", invite_id, invite)
        return invite

    return store.run(revoke)


@app.post("/api/invites/accept")
def accept_invite(who: Annotated[dict, Depends(signed_in)]):
    """Join the merchant of the newest pending invitation for the caller's verified email."""
    if not CLOUD:
        raise HTTPException(404)
    if not who.get("email_verified"):
        raise HTTPException(403, "Verify your email first.")
    from firebase_admin import auth

    claims = unassigned_claims(auth, who)
    email = (who["email"] or "").strip().lower()
    at = now()
    missing = HTTPException(404, f"No invitation for {who['email']}. Ask the admin to invite you.")

    def accept(tx):
        pending = [
            i for i in tx.items(PLATFORM, "invites")
            if email and i["email"] == email and invite_view(i, at)["status"] == "pending"
        ]
        if not pending:
            raise missing
        invite = max(pending, key=lambda i: (i["created"], i["id"]))
        entry = merchant(tx, invite["merchant"])
        if entry is None:
            raise missing
        put_member(tx, entry["shop"], who["uid"], who["email"], invite["role"])
        tx.put(PLATFORM, "invites", invite["id"], invite | {
            "status": "accepted", "accepted_by": who["uid"], "accepted_at": at.isoformat(),
        })
        return entry, invite["role"]

    entry, role = store.run(accept)
    auth.set_custom_user_claims(
        who["uid"], {k: v for k, v in claims.items() if k != "shop_id"} | {"merchant": entry["id"]}
    )
    return {"merchant": {"id": entry["id"], "name": entry["name"]}, "role": role}


@app.get("/api/merchants/{merchant_id}/members")
def list_members(merchant_id: str, who: Annotated[dict, Depends(team)]):
    shop = merchant_shop(merchant_id)
    rows = store.run(lambda tx: tx.items(shop, "members"))
    return sorted(
        ({"uid": r.get("uid"), "email": r.get("email"), "role": r["role"]} for r in rows),
        key=lambda r: (r["email"] or "", r["uid"] or ""),
    )


class NewMember(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    role: Literal["owner", "staff"]


@app.post("/api/merchants/{merchant_id}/members")
def add_member(merchant_id: str, body: NewMember, who: Annotated[dict, Depends(admin)]):
    if not CLOUD:
        raise HTTPException(404, "Members need Firebase accounts; demo mode has none.")
    from firebase_admin import auth

    shop = merchant_shop(merchant_id)
    try:
        account = auth.get_user_by_email(body.email.strip())
    except auth.UserNotFoundError:
        raise HTTPException(404, "No account with that email. Ask them to sign in once first.")
    claims = {k: v for k, v in (account.custom_claims or {}).items() if k != "shop_id"}
    auth.set_custom_user_claims(account.uid, claims | {"merchant": merchant_id})
    return store.run(lambda tx: put_member(tx, shop, account.uid, account.email, body.role))


@app.get("/api/dashboard")
def dashboard(
    u: Annotated[dict, Depends(user)],
    summary: bool = False,
    overview: bool = False,
    billing_view: Annotated[bool, Query(alias="billing")] = False,
):
    shop = u["shop"]

    def read(tx):
        settings = tx.get(shop, "settings", "shop") or {"name": shop}
        today = now().date().isoformat()
        fields = billing.BILL_FIELDS if billing_view else INVOICE_FIELDS if summary else ()
        invoices = [] if overview else tx.items(shop, "invoices", fields=fields)
        if overview:
            totals = tx.overdue_totals(shop, today)
        else:
            balances = [r["balance"] for r in invoices if r["due"] < today and r["balance"] > 0]
            totals = {"count": len(balances), "balance": sum(balances)}
        return {
            "user": u,
            "shop": settings["name"],
            "today": today,
            "stock": tx.items(shop, "stock"),
            "invoices": invoices,
            "overdue": totals,
            "flows": sorted(
                tx.items(shop, "flows", fields=FLOW_FIELDS if summary or overview or billing_view else ()),
                key=lambda f: f["created"],
                reverse=True,
            ),
        }

    return store.run(read)


@app.get("/api/invoices/{invoice_id}/pdf", response_class=Response)
def get_invoice_pdf(
    invoice_id: str, request: Request, u: Annotated[dict, Depends(user)]
):
    from urllib.parse import quote

    shop = u["shop"]

    def read(tx):
        invoice = tx.get(shop, "invoices", invoice_id)
        if invoice is None:
            raise HTTPException(404, "Invoice not found.")
        settings = tx.get(shop, "settings", "shop") or {}
        return invoice, settings.get("name", shop)

    invoice, name = store.run(read)
    content = invoice_pdf(invoice, name, now().date())
    headers = {"Cache-Control": "private, no-store", "Vary": "Accept"}
    # Embedded viewers fetch JSON so browser PDF handlers cannot intercept the preview.
    if request.headers.get("accept") == "application/json":
        return JSONResponse(
            {"pdf": base64.b64encode(content).decode("ascii")}, headers=headers
        )
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(invoice_id, safe='')}.pdf",
            **headers,
        },
    )


class Goal(BaseModel):
    goal: str = Field(min_length=1, max_length=2500)


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Count = Annotated[int, Field(ge=0)]
INVENTORY_ONLY = "Only the admin can edit inventory."


class StockEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label | None = None
    pack: Label | None = None
    stock: Count | None = None
    threshold: Count | None = None
    price: Count | None = None
    loose: Count | None = None


class NewStock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9-]{1,60}$")
    name: Label
    pack: Label
    stock: Count
    threshold: Count
    price: Count
    loose_unit: Literal["kg", "L"] | None = None
    pack_size: Annotated[int, Field(gt=0)] | None = None

    @model_validator(mode="after")
    def loose_pair(self):
        if (self.loose_unit is None) != (self.pack_size is None):
            raise ValueError("Set both loose_unit and pack_size, or neither.")
        return self


class NewItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label
    pack: Label
    supplier: Label
    unit_paise: Annotated[int, Field(ge=1, le=100_000_000)]


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-")


@app.post("/api/stock/new-item", status_code=201)
def add_item_from_order(body: NewItem, u: Annotated[dict, Depends(user)]):
    """An owner adds an item they are ordering for the first time, with the supplier's quote.
    The row starts at 0 stock and no selling price; editing stock rows stays admin-only."""
    require_owner(u, "Only the shop owner can add a new item.")
    shop = u["shop"]
    name, pack, supplier = (" ".join(v.split()) for v in (body.name, body.pack, body.supplier))
    sku = slug(f"{name} {pack}")
    if not re.fullmatch(r"[a-z0-9-]{1,60}", sku):
        raise HTTPException(422, "Use English letters or numbers in the item name or pack.")
    row = {
        "id": sku, "name": name, "pack": pack, "stock": 0, "threshold": 0,
        "created_by": u["uid"], "source": "order",
    }
    offer_id = f"{sku}-{slug(supplier) or 'supplier'}"
    offer = {
        "id": offer_id, "sku": sku, "supplier": supplier, "unit_paise": body.unit_paise,
        "fees": 0, "lead_days": 0, "capacity": 100000, "active": True, "source": "owner",
    }
    key = (name.casefold(), pack.casefold())

    def insert(tx):
        existing = tx.items(shop, "stock", fields=("id", "name", "pack"))
        if any(
            r["id"] == sku or (" ".join(r["name"].split()).casefold(), " ".join(r["pack"].split()).casefold()) == key
            for r in existing
        ):
            raise HTTPException(409, f"{name} · {pack} is already in the inventory. Pick it from the list.")
        tx.put(shop, "stock", sku, row)
        tx.put(shop, "offers", offer_id, offer)
        return {"stock": row, "offer": offer}

    return store.run(insert)


@app.put("/api/stock/{sku}")
def edit_stock(sku: str, body: StockEdit, u: Annotated[dict, Depends(user)]):
    require_admin(u, INVENTORY_ONLY)
    shop = u["shop"]
    patch = body.model_dump(exclude_none=True)

    def change(tx):
        row = tx.get(shop, "stock", sku)
        if not row:
            raise HTTPException(404, "Stock item not found.")
        if "loose" in patch:
            if not row.get("pack_size"):
                raise HTTPException(422, "This item is not sold loose.")
            if patch["loose"] >= row["pack_size"]:
                raise HTTPException(
                    422, f"The open pack holds less than one full pack ({row['pack_size']})."
                )
        row |= patch
        tx.put(shop, "stock", sku, row)
        return row

    return store.run(change)


@app.post("/api/stock", status_code=201)
def add_stock(body: NewStock, u: Annotated[dict, Depends(user)]):
    require_admin(u, INVENTORY_ONLY)
    shop = u["shop"]
    row = body.model_dump(exclude_none=True)
    if body.pack_size:
        row["loose"] = 0

    def insert(tx):
        if tx.get(shop, "stock", body.id):
            raise HTTPException(409, f"Stock item {body.id} already exists.")
        tx.put(shop, "stock", body.id, row)
        return row

    return store.run(insert)


@app.post("/api/stock/{sku}/restock", status_code=201)
def restock(sku: str, u: Annotated[dict, Depends(user)]):
    require_owner(u, "Only the shop owner can restock.")
    product = store.run(lambda tx: tx.get(u["shop"], "stock", sku))
    if not product:
        raise HTTPException(404, "Stock item not found.")
    return service.create(
        u["shop"],
        u["uid"],
        f"Restock {product['name']} ({product['pack']})",
        Intent(purchase=True, mode="target", sku=sku),
    )


@app.get("/api/offers")
def list_offers(u: Annotated[dict, Depends(user)], sku: str | None = None):
    rows = store.run(lambda tx: tx.items(u["shop"], "offers"))
    return sorted(
        (r for r in rows if sku is None or r["sku"] == sku),
        key=lambda r: (r["sku"], r["unit_paise"], r["id"]),
    )


class Availability(BaseModel):
    active: bool


@app.post("/api/offers/{offer_id}/availability")
def set_availability(
    offer_id: str, body: Availability, u: Annotated[dict, Depends(user)]
):
    require_admin(u, "Only the admin can change supplier availability.")
    shop = u["shop"]

    def toggle(tx):
        offer = tx.get(shop, "offers", offer_id)
        if not offer:
            raise HTTPException(404, "Supplier offer not found.")
        offer["active"] = body.active
        tx.put(shop, "offers", offer_id, offer)
        return offer

    offer = store.run(toggle)
    affected = []
    if not body.active:
        flows = store.run(lambda tx: tx.items(shop, "flows"))
        for f in flows:
            order = f.get("actions", {}).get("order")
            if (
                f.get("status") != "review"
                or not order
                or order["status"] != "draft"
                or order["payload"].get("offer") != offer_id
            ):
                continue
            try:
                service.update(
                    shop,
                    f["id"],
                    u["uid"],
                    "edit",
                    f["version"],
                    {
                        "intent": f["intent"],
                        "excluded": f["excluded"],
                        "messages": f["messages"],
                        "reason": f"{offer['supplier']} marked unavailable. Quotes re-ranked; review and approve again.",
                    },
                )
            except HTTPException as e:
                # A concurrent change already rebuilt or advanced the flow; the
                # next edit or execution claim revalidates the quote.
                if e.status_code != 409:
                    raise
                continue
            affected.append(f["id"])
    return {"offer": offer, "affected": affected}


@app.get("/api/invoices/{invoice_id}/sms")
def preview_sms(invoice_id: str, u: Annotated[dict, Depends(user)]):
    return store.run(lambda tx: sms_preview(tx, u["shop"], invoice_id, now()))


class SmsRequest(BaseModel):
    request_id: UUID
    customer: str = Field(max_length=100)
    channel: str = Field(max_length=40)
    phone: str = Field(default="", max_length=35)
    text: str = Field(min_length=1, max_length=1600)
    send: bool


@app.post("/api/invoices/{invoice_id}/sms")
def submit_sms(
    invoice_id: str,
    body: SmsRequest,
    u: Annotated[dict, Depends(user)],
    bg: BackgroundTasks,
):
    if body.send:
        require_owner(u, "Owner approval is required to send reminders.")
    channel = notify.active()
    if body.channel != channel.name:
        raise HTTPException(409, "Message settings changed. Reopen the reminder.")
    phone = phone_number(body.phone) if body.phone or channel.address_field else ""
    if body.send:
        channel.ready()
    flow = service.create(
        u["shop"],
        u["uid"],
        f"{channel.medium} reminder for {invoice_id}",
        Intent(reminders=True),
        sms={"invoice_id": invoice_id, "phone": phone, "channel": channel.name},
        request_id="sms-" + body.request_id.hex,
        expected=(body.text, body.customer, phone),
        approve=body.send,
    )
    if flow["status"] == "running":
        bg.add_task(service.execute, u["shop"], flow["id"])
    return flow


@app.post("/api/invoices/capture")
def capture_invoice(body: capture.CaptureRequest, u: Annotated[dict, Depends(user)]):
    data = capture.decode(body)
    if photos is None:
        raise HTTPException(503, "Invoice photos need Cloud Storage on Cloud Run. Set STORAGE_BUCKET.")
    shop = u["shop"]
    catalog = store.run(lambda tx: tx.items(shop, "stock", fields=("name", "pack")))
    with capture.slot(shop):
        try:
            result = capture.extract(data, body.mime_type, catalog, now().date())
        except capture.CaptureUnavailable as e:
            logger.warning("Invoice capture unavailable: %s", e)
            raise HTTPException(503, str(e))
        except capture.Unreadable as e:
            raise HTTPException(422, str(e))
        except Exception as e:
            from .agents import QUOTA, quota_exhausted

            if quota_exhausted(e):
                logger.warning("Invoice capture quota exhausted: %s", e)
                raise HTTPException(429, QUOTA)
            logger.exception("Invoice capture failed")
            raise HTTPException(503, "Invoice reading is unavailable. Please retry.")
    result = store.run(lambda tx: capture.annotate(tx, shop, result))
    try:
        result["photo"] = photos.put(shop, data, body.mime_type)
    except Exception:
        logger.exception("Invoice photo upload failed")
        raise HTTPException(503, "The invoice photo could not be stored. Please retry.")
    return result


@app.post("/api/invoices", status_code=201)
def save_invoice(body: capture.ConfirmedInvoice, u: Annotated[dict, Depends(user)]):
    require_owner(u, "Only the shop owner can save invoices.")
    shop = u["shop"]
    name = " ".join(body.name.split())
    if not name:
        raise HTTPException(422, "Enter the customer name.")
    if body.issued and body.due < body.issued:
        raise HTTPException(422, "The due date cannot be before the issue date.")
    phone = phone_number(body.phone) if body.phone.strip() else ""
    if body.photo and (photos is None or not photos.exists(shop, body.photo)):
        raise HTTPException(422, "The invoice photo was not found. Capture the photo again.")
    return store.run(
        lambda tx: capture.save(tx, shop, u["uid"], body, name, phone, now())
    )


@app.post("/api/bills", status_code=201)
def create_bill(body: billing.BillRequest, u: Annotated[dict, Depends(user)]):
    require_owner(u, "Only the shop owner can record bills.")
    shop = u["shop"]
    name = " ".join(body.name.split())
    phone = phone_number(body.phone) if body.phone.strip() else ""
    at = now()
    return store.run(lambda tx: billing.create_bill(tx, shop, u["uid"], body, name, phone, at))


@app.post("/api/invoices/{invoice_id}/paid")
def mark_invoice_paid(invoice_id: str, u: Annotated[dict, Depends(user)]):
    require_owner(u, "Only the shop owner can mark bills paid.")
    shop = u["shop"]
    at = now()
    return store.run(lambda tx: billing.mark_paid(tx, shop, invoice_id, at))


@app.get("/api/invoices/{invoice_id}/photo", response_class=Response)
def get_invoice_photo(invoice_id: str, u: Annotated[dict, Depends(user)]):
    shop = u["shop"]
    invoice = store.run(lambda tx: tx.get(shop, "invoices", invoice_id))
    if invoice is None:
        raise HTTPException(404, "Invoice not found.")
    found = photos.get(shop, invoice.get("photo")) if photos and invoice.get("photo") else None
    if found is None:
        raise HTTPException(404, "This invoice has no photo.")
    content, mime_type = found
    return Response(
        content,
        media_type=mime_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@app.post("/api/flows", status_code=201)
async def create(body: Goal, u: Annotated[dict, Depends(user)]):
    text = body.goal.strip()
    if not text:
        raise HTTPException(422, "Enter a goal.")
    rationale = None
    if os.getenv("PLANNER_MODEL") or os.getenv("AGENT_ENGINE_RESOURCE"):
        from .agents import QUOTA, plan, quota_exhausted, snapshot

        shop = u["shop"]
        snap = store.run(lambda t: snapshot(t, shop, now()))
        try:
            spec, rationale = await asyncio.wait_for(
                plan(text, snap, shop + "_" + u["uid"]),
                float(os.getenv("PLANNER_TIMEOUT", "60")),
            )
        except TimeoutError:
            logger.warning("Planning timed out")
            raise HTTPException(503, "The planner took too long. Please retry.")
        except Exception as e:
            if quota_exhausted(e):
                logger.warning("Planner quota exhausted: %s", e)
                raise HTTPException(429, QUOTA)
            if isinstance(e, (ValueError, IndexError)):  # pydantic ValidationError is a ValueError
                logger.warning("Planner answer was unusable: %s", e)
                raise HTTPException(422, UNPARSEABLE)
            logger.exception("Planning failed")
            raise HTTPException(503, "The planner is unavailable. Please retry.")
    else:
        spec = interpret(text, now().date())
    if not (spec.purchase or spec.reminders):
        raise HTTPException(422, OUT_OF_SCOPE)
    return service.create(u["shop"], u["uid"], text, spec, rationale=rationale)


class Revision(BaseModel):
    version: int = Field(ge=1)


class Edit(Revision):
    intent: Intent
    excluded: list[str] = Field(default_factory=list, max_length=500)
    messages: dict[str, str] = Field(default_factory=dict, max_length=500)


@app.get("/api/flows/{key}")
def get_flow(key: str, u: Annotated[dict, Depends(user)]):
    return store.run(lambda t: find(t, u["shop"], key))


@app.put("/api/flows/{key}")
def edit(key: str, body: Edit, u: Annotated[dict, Depends(user)]):
    if any(len(v) > 1500 or not v.strip() for v in body.messages.values()):
        raise HTTPException(422, "Messages must be 1–1,500 characters.")
    return service.update(
        u["shop"], key, u["uid"], "edit", body.version, body.model_dump(mode="json")
    )


# Declared before the generic route: "receive" is not one of its Literal operations.
@app.post("/api/flows/{key}/receive")
def receive_goods(key: str, body: Revision, u: Annotated[dict, Depends(user)]):
    require_owner(u, "Only the shop owner can receive goods.")
    return service.receive(u["shop"], key, u["uid"], body.version)


@app.post("/api/flows/{key}/{operation}")
def act(
    key: str,
    operation: Literal["approve", "cancel", "retry"],
    body: Revision,
    bg: BackgroundTasks,
    u: Annotated[dict, Depends(user)],
):
    if operation != "cancel":
        require_owner(u, "Owner approval is required.")
    f = service.update(u["shop"], key, u["uid"], operation, body.version)
    if f["status"] == "running":
        bg.add_task(service.execute, u["shop"], key)
    return f


# The single reply to anything outside creating a stock purchase plan, spoken or typed.
OUT_OF_SCOPE = "Mujhe iski jankari nahi hai."
UNPARSEABLE = "I couldn't understand that. Please rephrase: what you want, how much, and by when."
VOICE_PROMPT = f"""You are the voice assistant of VyapaarOS. You only help a kirana shop owner create a plan to buy stock.
- You need exactly three things: what they want (the item), how much they want (the quantity), and when they want it (the delivery date). If one of these is missing, ask only for the missing one(s) in one short question. You may ask nothing else ever: never about prices, suppliers, budget, customers, reminders, payment, never a yes/no or "shall I" question, and nothing else.
- A plan is for one item. If the speaker adds a second item, do not ask anything: say the current item should be prepared first with "Prepare plan", and the next item can be requested after that.
- If the speaker asks or says anything that is not about what, how much or when they want to buy (for example general questions, prices, weather, news, accounts, chit-chat), reply with exactly "{OUT_OF_SCOPE}" and nothing more: no plan summary, no reminder to press a button, no other words.
- If the speaker also asks to remind customers with overdue payments, just acknowledge it as part of the plan. Do not ask anything about it.
- Reply in the language and style the speaker used (Hindi, Hinglish or English), in one or two short spoken sentences.
- You cannot place orders or send messages. Never say that an order was placed or that a message was sent; nothing is executed until the owner approves the plan in the app.
- This is a conversation. Speak only in reply to something the speaker just said, then stop and wait for them. Never repeat an earlier answer and never continue talking on your own.
- If the speaker corrects a detail, use the latest value. Once the item, quantity and date are all known, confirm them once and tell the speaker to press "Prepare plan"."""
VOICE_SECONDS = 300
# Wait for a real pause before replying, so short hesitations mid-sentence don't trigger an answer.
VOICE_SILENCE_MS = 1200
VOICE_GRACE = 15
# Mic chunks are ~20 ms of 16 kHz PCM; anything this large is not the app's client.
VOICE_MAX_FRAME = 64 * 1024
VOICE_QUOTA = "Gemini's free quota is used up for now. Wait a minute and try again."
# One Live session per signed-in user: each one costs Gemini quota.
voice_users: set[str] = set()


class VoiceRefused(Exception):
    """Closes the socket with 1008 and a message, without a traceback."""


def voice_quota(e: BaseException) -> bool:
    from google.genai import errors

    if isinstance(e, errors.APIError):
        return e.code == 429
    # A quota hit mid-session closes Live's websocket with RESOURCE_EXHAUSTED in the reason.
    return "RESOURCE_EXHAUSTED" in str(e)


def voice_speech(spec: str) -> dict:
    """LIVE_VOICE is a prebuilt voice name, a BCP-47 language code, or both: "hi-IN:Kore"."""
    speech: dict = {}
    for part in filter(None, (p.strip() for p in spec.split(":"))):
        if "-" in part:
            speech["language_code"] = part
        else:
            speech["voice_config"] = {"prebuilt_voice_config": {"voice_name": part}}
    return speech


def pcm_rate(mime: str) -> int:
    params = dict(
        (k.strip(), v.strip())
        for k, _, v in (p.partition("=") for p in mime.split(";")[1:])
    )
    return int(params.get("rate") or 24000)


@app.websocket("/api/voice")
async def voice(ws: WebSocket):
    await ws.accept()
    uid = None
    try:
        try:
            first = await asyncio.wait_for(ws.receive(), 10)
            first = json.loads(first.get("text") or "")
        except (TimeoutError, ValueError):
            first = None
        if not isinstance(first, dict) or not isinstance(first.get("token"), str):
            raise VoiceRefused("Sign in again.")
        u = await asyncio.to_thread(verify, first["token"])
        u = await asyncio.to_thread(scoped, u, first.get("merchant"))
        model = os.getenv("LIVE_MODEL")
        if not model:
            raise VoiceRefused(
                "Gemini Live is not configured. Set LIVE_MODEL on the server or type your request."
            )
        if u["uid"] in voice_users:
            raise VoiceRefused("Voice is already open in another tab.")
        uid = u["uid"]
        voice_users.add(uid)
        from google import genai
        from google.genai import types

        try:
            client = genai.Client()
        except Exception as e:  # no API key or application default credentials
            logger.warning("Gemini Live unavailable: %s", e)
            raise VoiceRefused("Gemini Live is not configured on the server.")
        config = {
            "response_modalities": ["AUDIO"],
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "system_instruction": VOICE_PROMPT,
            "realtime_input_config": {
                "automatic_activity_detection": {
                    "end_of_speech_sensitivity": "END_SENSITIVITY_LOW",
                    "prefix_padding_ms": 300,
                    "silence_duration_ms": int(os.getenv("LIVE_SILENCE_MS", VOICE_SILENCE_MS)),
                }
            },
        }
        if speech := voice_speech(os.getenv("LIVE_VOICE", "")):
            config["speech_config"] = speech
        async with client.aio.live.connect(model=model, config=config) as live:
            await ws.send_json({"ready": True})
            # Gemini owes a turn: it is mid-reply, or heard audio it has not answered yet.
            owed = False

            async def uplink():
                nonlocal owed
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        return False
                    if data := msg.get("bytes"):
                        if len(data) > VOICE_MAX_FRAME:
                            await ws.close(code=1009)
                            return False
                        owed = True
                        await live.send_realtime_input(
                            audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000")
                        )
                    elif msg.get("text") == "end":
                        await live.send_realtime_input(audio_stream_end=True)
                        return True

            async def downlink():
                nonlocal owed
                rate = None
                while True:
                    async for reply in live.receive():
                        content = reply.server_content
                        if not content:
                            continue
                        owed = True
                        heard = content.input_transcription
                        if heard and heard.text:
                            await ws.send_json({"text": heard.text})
                        for part in (content.model_turn and content.model_turn.parts) or ():
                            blob = part.inline_data
                            if blob and blob.data and (blob.mime_type or "").startswith("audio/pcm"):
                                if (new := pcm_rate(blob.mime_type)) != rate:
                                    rate = new
                                    await ws.send_json({"rate": rate})
                                await ws.send_bytes(blob.data)
                        said = content.output_transcription
                        if said and said.text:
                            await ws.send_json({"reply": said.text})
                        if content.interrupted:
                            await ws.send_json({"interrupted": True})
                        if content.turn_complete:
                            await ws.send_json({"turn_complete": True})
                            owed = False
                            if up.done():
                                return
                    if up.done():
                        return

            up = asyncio.create_task(uplink())
            down = asyncio.create_task(downlink())
            cap = asyncio.timeout(VOICE_SECONDS)
            try:
                async with cap:
                    await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
                    if down.done():
                        down.result()
                    elif up.result() and owed:
                        # Stop was pressed with speech unanswered or a reply under way:
                        # let Gemini finish the transcript and reply for that turn.
                        await asyncio.wait({down}, timeout=VOICE_GRACE)
                        if down.done():
                            down.result()
            except TimeoutError:
                if not cap.expired():
                    raise
                await ws.send_json(
                    {"error": "Voice sessions stop after 5 minutes. Check the request below or speak again."}
                )
            finally:
                up.cancel()
                down.cancel()
    except (HTTPException, VoiceRefused) as e:
        logger.info("Voice session refused: %s", e)
        with contextlib.suppress(Exception):
            await ws.send_json({"error": e.detail if isinstance(e, HTTPException) else str(e)})
            await ws.close(code=1008)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except TimeoutError:
        logger.warning("Live voice session timed out")
        with contextlib.suppress(Exception):
            await ws.send_json({"error": "Voice connection timed out. Try again."})
    except Exception as e:
        quota = voice_quota(e)
        if quota:
            logger.warning("Live voice quota exhausted: %s", e)
        else:
            logger.exception("Live voice session failed")
        with contextlib.suppress(Exception):
            await ws.send_json(
                {"error": VOICE_QUOTA if quota else "Voice session ended. Enter the request or try again."}
            )
    finally:
        if uid is not None:
            voice_users.discard(uid)
        with contextlib.suppress(Exception):
            await ws.close()


class Shell(StaticFiles):
    """The built UI. Everything but content-hashed /assets/ revalidates, so a stale
    index.html or sw.js can never pin old bundles."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path.split(os.sep, 1)[0] != "assets":
            response.headers["Cache-Control"] = "no-cache"
        return response


dist = ROOT / "frontend" / "dist"
if dist.exists():
    app.mount("/", Shell(directory=dist, html=True), name="dashboard")
