"""Customer notifications.

Workflows never call a provider. Each reminder stores the name of the channel it
goes out on, and the Notifier routes it. To add a channel (WhatsApp, email, ...),
add one module with a Channel subclass that calls register(), and import it below.
"""

from .base import Channel, Message, Rejected, Unconfirmed
from .registry import active, catalog, get, register
from . import demo, twilio  # noqa: F401  built-in channels register themselves
from .notifier import Notifier, prepare

__all__ = [
    "Channel",
    "Message",
    "Notifier",
    "Rejected",
    "Unconfirmed",
    "active",
    "catalog",
    "get",
    "prepare",
    "register",
]
