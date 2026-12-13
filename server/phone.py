import re

from fastapi import HTTPException


def normalize_phone(value):
    """Strip spacing; a 10-digit Indian mobile (optionally prefixed 0 or 91) becomes +91XXXXXXXXXX."""
    digits = re.sub(r"[ ()-]", "", value or "")
    if re.fullmatch(r"(?:0|91)?[6-9][0-9]{9}", digits):
        return "+91" + digits[-10:]
    return digits


def phone_number(value):
    normalized = normalize_phone(value.strip())
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", normalized):
        raise HTTPException(
            422,
            "Enter a 10-digit mobile number, or include the country code (for example +91 98765 43210).",
        )
    return normalized
