import os

from fastapi import HTTPException

_channels = {}


def register(channel):
    if not channel.name or channel.name in _channels:
        raise ValueError(f"Channel name {channel.name!r} is empty or already registered.")
    _channels[channel.name] = channel
    return channel


def get(name):
    try:
        return _channels[name]
    except KeyError:
        raise HTTPException(503, f"Message channel {name!r} is not available.") from None


def active():
    """The channel new customer reminders go out on: SMS_MODE, demo by default."""
    return get(os.getenv("SMS_MODE", "demo"))


def catalog():
    return {name: channel.info() for name, channel in _channels.items()}
