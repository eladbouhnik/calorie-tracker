"""Barcode reading from a meal photo.

Two sources, in order:
1. pyzbar (if the zbar system library is installed on the server) — exact decode.
2. Digits the vision model read off the photo in the same single call.

Either way the digits must pass the EAN/UPC check digit before they are used,
so a misread never silently pulls the wrong product.
"""
from __future__ import annotations

import io
import logging

logger = logging.getLogger(__name__)

_VALID_LENGTHS = {8, 12, 13, 14}


def normalize(raw: str | None) -> str:
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def is_valid_gtin(code: str) -> bool:
    """EAN-8 / UPC-A / EAN-13 / GTIN-14 check digit."""
    if not code.isdigit() or len(code) not in _VALID_LENGTHS:
        return False
    body, check = code[:-1], int(code[-1])
    total = 0
    for index, digit in enumerate(reversed(body)):
        total += int(digit) * (3 if index % 2 == 0 else 1)
    return (10 - total % 10) % 10 == check


def decode_image(image_bytes: bytes) -> str | None:
    """Return a valid barcode decoded with pyzbar, or None (also when pyzbar is unavailable)."""
    try:
        from PIL import Image
        from pyzbar.pyzbar import decode
    except Exception:  # library or libzbar0 not installed — vision fallback still works
        return None
    try:
        image = Image.open(io.BytesIO(image_bytes))
        for symbol in decode(image):
            code = normalize(symbol.data.decode("ascii", errors="ignore"))
            if is_valid_gtin(code):
                logger.info("Barcode decoded from photo | length=%s", len(code))
                return code
    except Exception as exc:
        logger.info("Barcode decode failed | error=%s", type(exc).__name__)
    return None


def pick_barcode(decoded: str | None, ai_read: str | None) -> str | None:
    if decoded and is_valid_gtin(decoded):
        return decoded
    code = normalize(ai_read)
    if is_valid_gtin(code):
        return code
    return None
