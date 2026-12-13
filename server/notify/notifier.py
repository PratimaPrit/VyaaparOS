from fastapi import HTTPException

from .base import Message, Rejected
from .registry import active, get


def prepare(channel_name, key, payload):
    """The channel and message for one reminder, or an HTTPException saying why it cannot go."""
    channel = get(channel_name)
    if channel.live and channel is not active():
        raise HTTPException(409, f"Live {channel.medium} through {channel.provider} is switched off.")
    channel.ready()
    to = channel.address(payload.get(channel.address_field) or "") if channel.address_field else ""
    return channel, Message(key=key, to=to, text=payload["text"])


class Notifier:
    """Sends customer messages on their channel and keeps one receipt per idempotency key."""

    def __init__(self, store):
        self.store = store

    def send(self, shop, key, kind, payload):
        try:
            channel, message = prepare(payload["channel"], key, payload)
        except HTTPException as exc:
            raise Rejected(exc.detail) from exc

        def save(tx, delivered):
            receipt = delivered | {"provider": channel.name, "key": key, "kind": kind}
            tx.put(shop, "sent_reminders", receipt["id"], {"id": receipt["id"], **payload})
            tx.put(shop, "receipts", key, receipt)
            return receipt

        if channel.live:
            delivered = channel.deliver(message)
            return self.store.run(lambda tx: save(tx, delivered))

        def simulate(tx):
            return tx.get(shop, "receipts", key) or save(tx, channel.deliver(message))

        return self.store.run(simulate)
