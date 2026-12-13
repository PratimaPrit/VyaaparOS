import base64
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import HTTPException

from .base import Channel, Rejected, Unconfirmed
from .registry import register


class TwilioSms(Channel):
    name = "twilio"
    provider = "Twilio"

    @staticmethod
    def settings():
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

    def ready(self):
        self.settings()

    def deliver(self, message):
        sid, token, sender, service = self.settings()
        fields = {"To": message.to, "Body": message.text}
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
                sent = json.load(response)
        except HTTPError as exc:
            if 400 <= exc.code < 500 and exc.code != 408:
                raise Rejected("SMS rejected by Twilio.") from exc
            raise
        if sent.get("status") in {"failed", "undelivered", "canceled"}:
            raise Rejected("SMS rejected by Twilio.")
        if not sent.get("sid"):
            raise Unconfirmed("No provider reference returned.")
        return {
            "id": sent["sid"],
            "provider_status": sent.get("status"),
            "status": "delivered" if sent.get("status") == "delivered" else "submitted",
        }


register(TwilioSms())
