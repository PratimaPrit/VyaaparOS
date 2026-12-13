import base64
import json
import os
import re
from datetime import date
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import HTTPException


def sms_mode():
    mode = os.getenv("SMS_MODE", "demo")
    if mode not in {"demo", "twilio"}:
        raise HTTPException(503, "Unknown SMS provider configuration.")
    return mode


def invoice_message(row, seller):
    balance = f"{row['balance'] / 100:,.2f}".removesuffix(".00")
    due = date.fromisoformat(row["due"]).strftime("%d %b %Y")
    return (
        f"Hello {row['name']}, INR {balance} is outstanding on invoice {row['id']} "
        f"from {seller}, due {due}. Please arrange payment. Thank you."
    )


def phone_number(value):
    normalized = re.sub(r"[ ()-]", "", value.strip())
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", normalized):
        raise HTTPException(
            422,
            "Enter the customer's mobile number with its country code, for example +91 followed by 10 digits.",
        )
    return normalized


def twilio_settings():
    sid, token, sender, service = (
        os.getenv(k, "").strip()
        for k in (
            "TWILIO_ACCOUNT_SID",
            "TWILIO_AUTH_TOKEN",
            "TWILIO_FROM_NUMBER",
            "TWILIO_MESSAGING_SERVICE_SID",
        )
    )
    if not (re.fullmatch(r"AC[0-9A-Fa-f]{32}", sid) and token and (sender or service)):
        raise HTTPException(
            503, "Configure Twilio account credentials and a sender before sending SMS."
        )
    return sid, token, sender, service


def send_twilio(payload):
    sid, token, sender, service = twilio_settings()
    fields = {"To": payload["phone"], "Body": payload["text"]}
    if service:
        fields["MessagingServiceSid"] = service
    else:
        fields["From"] = sender
    authorization = base64.b64encode(f"{sid}:{token}".encode()).decode()
    request = Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=urlencode(fields).encode(),
        headers={
            "Authorization": f"Basic {authorization}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urlopen(request, timeout=10) as response:
            message = json.load(response)
    except HTTPError as exc:
        if 400 <= exc.code < 500 and exc.code != 408:
            raise ConnectionRefusedError("SMS rejected by Twilio.") from exc
        raise
    if message.get("status") in {"failed", "undelivered", "canceled"}:
        raise ConnectionRefusedError("SMS rejected by Twilio.")
    if not message.get("sid"):
        raise TimeoutError("No provider reference returned.")
    return {
        "id": message["sid"],
        "provider": "twilio",
        "provider_status": message.get("status"),
        "status": "delivered" if message.get("status") == "delivered" else "submitted",
    }
