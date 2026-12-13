from dataclasses import dataclass

from ..phone import phone_number


class Rejected(ConnectionRefusedError):
    """The provider refused the message before accepting it: nothing was sent."""


class Unconfirmed(TimeoutError):
    """The provider may or may not have accepted the message."""


@dataclass(frozen=True)
class Message:
    key: str  # idempotency key; the same key is never sent twice by a confirmable channel
    to: str  # recipient address on this channel, "" when the channel needs none
    text: str


class Channel:
    """One way of reaching a customer (SMS, WhatsApp, email, ...) through one provider.

    Subclass it, set the attributes, implement deliver(), and register() an instance.
    Every reminder stores its channel's name, so a shipped name must never change.
    """

    name = ""
    medium = "SMS"  # what the shop owner calls it
    provider = ""  # who delivers it, shown on receipts
    live = True  # False: simulated, nobody is contacted
    confirmable = False  # True: a lost outcome is settled by looking up the key
    address_field = "phone"  # reminder payload field holding the recipient; None if unused
    address_label = "Customer mobile number"

    def ready(self):
        """Raise HTTPException(503) when the channel is not configured."""

    def address(self, value):
        """The validated recipient address; raises HTTPException(422)."""
        return phone_number(value)

    def deliver(self, message: Message) -> dict:
        """Send one message. Return {"id", "status", ...}; raise Rejected or Unconfirmed."""
        raise NotImplementedError

    def info(self):
        return {
            "name": self.name,
            "medium": self.medium,
            "provider": self.provider,
            "live": self.live,
            "confirmable": self.confirmable,
            "address": self.address_label if self.address_field else None,
        }
