from .base import Channel
from .registry import register


class DemoSms(Channel):
    """Records the message without contacting anyone."""

    name = "demo"
    provider = "Demo"
    live = False
    confirmable = True  # the notifier stores the receipt in the same transaction
    address_field = None

    def deliver(self, message):
        return {"id": "MSG-" + message.key[:10].upper(), "status": "submitted"}


register(DemoSms())
