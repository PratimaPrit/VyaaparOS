import asyncio
import base64
import contextlib
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from .intent import Intent, interpret
from .invoice_pdf import invoice_pdf
from .seed import SHOPS, now, seed
from .store import FirestoreStore, SQLiteStore
from .sms import phone_number, sms_mode, twilio_settings
from .workflows import FLOW_FIELDS, INVOICE_FIELDS, Workflows, find, sms_preview

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("DATA_DIR", str(ROOT / ".data")))
CLOUD = (
    os.getenv("AUTH_MODE", "firebase" if os.getenv("K_SERVICE") else "demo")
    == "firebase"
)
if os.getenv("K_SERVICE") and not CLOUD:
    raise RuntimeError("Cloud Run requires Firebase authentication.")
store = (
    FirestoreStore()
    if os.getenv("STORE", "firestore" if CLOUD else "sqlite") == "firestore"
    else SQLiteStore(DATA / "shops.sqlite")
)
service = Workflows(store)
logger = logging.getLogger("vyapaar")
if not CLOUD:
    DATA.mkdir(parents=True, exist_ok=True)
    keyfile = DATA / "session.key"
    try:
        with keyfile.open("x") as fh:
            fh.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    signer = URLSafeTimedSerializer(keyfile.read_text(), salt="vyapaar-demo")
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
    if not CLOUD:
        for shop in SHOPS:
            seed(store, shop)
    task = asyncio.create_task(recover())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


app = FastAPI(title="VyapaarOS", lifespan=lifespan)


def verify(token):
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
        shop = claims.get("shop_id")
        uid = claims["uid"]
        if not isinstance(shop, str) or not shop or "/" in shop:
            raise HTTPException(403, "No shop membership.")
        member = store.run(lambda tx: tx.get(shop, "members", uid))
        if not member or member.get("role") not in {"owner", "staff"}:
            raise HTTPException(403, "No shop membership.")
        return {"shop": shop, "uid": uid, "role": member["role"]}
    try:
        return signer.loads(token, max_age=86400)
    except BadSignature:
        raise HTTPException(401, "Demo session expired.")


def user(auth: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]):
    return verify(auth.credentials)


class Demo(BaseModel):
    shop: Literal["sharma", "mehta"] = "sharma"
    role: Literal["owner", "staff"] = "owner"


@app.get("/api/config")
def config():
    return {
        "auth": "firebase" if CLOUD else "demo",
        "live": bool(os.getenv("LIVE_MODEL")),
        "firebase": json.loads(os.environ.get("FIREBASE_WEB_CONFIG", "{}")),
    }


@app.post("/api/demo-session")
def demo(body: Demo):
    if CLOUD:
        raise HTTPException(404)
    return {
        "token": signer.dumps(
            {"shop": body.shop, "role": body.role, "uid": body.shop + "-" + body.role}
        )
    }


@app.get("/api/dashboard")
def dashboard(u: Annotated[dict, Depends(user)], summary: bool = False, overview: bool = False):
    shop = u["shop"]

    def read(tx):
        settings = tx.get(shop, "settings", "shop") or {"name": shop}
        today = now().date().isoformat()
        invoices = [] if overview else tx.items(shop, "invoices", fields=INVOICE_FIELDS if summary else ())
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
                tx.items(shop, "flows", fields=FLOW_FIELDS if summary or overview else ()),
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


@app.post("/api/stock/{sku}/restock", status_code=201)
def restock(sku: str, u: Annotated[dict, Depends(user)]):
    product = store.run(lambda tx: tx.get(u["shop"], "stock", sku))
    if not product:
        raise HTTPException(404, "Stock item not found.")
    return service.create(
        u["shop"],
        u["uid"],
        f"Restock {product['name']} ({product['pack']})",
        Intent(purchase=True, mode="target", sku=sku),
    )


@app.get("/api/invoices/{invoice_id}/sms")
def preview_sms(invoice_id: str, u: Annotated[dict, Depends(user)]):
    return store.run(lambda tx: sms_preview(tx, u["shop"], invoice_id, now()))


class SmsRequest(BaseModel):
    request_id: UUID
    customer: str = Field(max_length=100)
    mode: Literal["demo", "twilio"]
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
    if body.send and u["role"] != "owner":
        raise HTTPException(403, "Owner approval is required to send SMS.")
    if body.mode != sms_mode():
        raise HTTPException(409, "SMS configuration changed. Reopen the reminder.")
    phone = phone_number(body.phone) if body.phone or body.mode == "twilio" else ""
    if body.mode == "twilio" and body.send:
        twilio_settings()
    flow = service.create(
        u["shop"],
        u["uid"],
        f"SMS reminder for {invoice_id}",
        Intent(reminders=True),
        sms={"invoice_id": invoice_id, "phone": phone, "mode": body.mode},
        request_id="sms-" + body.request_id.hex,
        expected=(body.text, body.customer, phone),
        approve=body.send,
    )
    if flow["status"] == "running":
        bg.add_task(service.execute, u["shop"], flow["id"])
    return flow


@app.post("/api/flows", status_code=201)
async def create(body: Goal, u: Annotated[dict, Depends(user)]):
    text = body.goal.strip()
    if not text:
        raise HTTPException(422, "Enter a goal.")
    if os.getenv("PLANNER_MODEL") or os.getenv("AGENT_ENGINE_RESOURCE"):
        from .agents import plan

        try:
            spec = await plan(
                text,
                store.run(lambda t: t.items(u["shop"], "stock")),
                now().date(),
                u["shop"] + "_" + u["uid"],
            )
        except Exception:
            logger.exception("Planning failed")
            raise HTTPException(503, "The planner is unavailable. Please retry.")
    else:
        spec = interpret(text, now().date())
    return service.create(u["shop"], u["uid"], text, spec)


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


@app.post("/api/flows/{key}/{operation}")
def act(
    key: str,
    operation: Literal["approve", "cancel", "retry"],
    body: Revision,
    bg: BackgroundTasks,
    u: Annotated[dict, Depends(user)],
):
    if operation != "cancel" and u["role"] != "owner":
        raise HTTPException(403, "Owner approval is required.")
    f = service.update(u["shop"], key, u["uid"], operation, body.version)
    if f["status"] == "running":
        bg.add_task(service.execute, u["shop"], key)
    return f


@app.websocket("/api/voice")
async def voice(ws: WebSocket):
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_json(), 10)
        verify(first.get("token", ""))
        model = os.getenv("LIVE_MODEL")
        if not model:
            await ws.close(code=1008)
            return
        from google import genai
        from google.genai import types

        client = genai.Client()
        config = {
            "response_modalities": ["AUDIO"],
            "input_audio_transcription": {},
            "system_instruction": "Listen to the shop owner's request. Briefly acknowledge it. Do not execute any action.",
        }
        async with client.aio.live.connect(model=model, config=config) as live:
            await ws.send_json({"ready": True})

            async def uplink():
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    if msg.get("bytes"):
                        await live.send_realtime_input(
                            audio=types.Blob(
                                data=msg["bytes"], mime_type="audio/pcm;rate=16000"
                            )
                        )
                    elif msg.get("text") == "end":
                        await live.send_realtime_input(audio_stream_end=True)
                        return

            async def downlink():
                async for reply in live.receive():
                    content = reply.server_content
                    if (
                        content
                        and content.input_transcription
                        and content.input_transcription.text
                    ):
                        await ws.send_json({"text": content.input_transcription.text})

            tasks = [asyncio.create_task(coro()) for coro in (uplink, downlink)]
            try:
                await asyncio.wait_for(asyncio.gather(*tasks), 120)
            finally:
                for task in tasks:
                    task.cancel()
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        logger.exception("Live voice session failed")
        with contextlib.suppress(Exception):
            await ws.send_json(
                {"error": "Voice session ended. Enter the request or try again."}
            )
    finally:
        with contextlib.suppress(Exception):
            await ws.close()


dist = ROOT / "frontend" / "dist"
if dist.exists():
    app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
