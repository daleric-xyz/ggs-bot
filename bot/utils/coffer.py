"""Shared helpers for the clan coffer feature — amount parsing and formatting."""

import re

_SHORTHAND = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}
_AMOUNT_RE = re.compile(r"^([+-]?)([\d,]*\.?\d+)\s*([kmb]?)$", re.IGNORECASE)


def _parse(text: str) -> int | None:
    text = text.strip().replace(" ", "")
    match = _AMOUNT_RE.match(text)
    if not match:
        return None

    sign, number, suffix = match.groups()
    try:
        value = float(number.replace(",", ""))
    except ValueError:
        return None

    multiplier = _SHORTHAND.get(suffix.lower(), 1)
    amount = round(value * multiplier)
    return -amount if sign == "-" else amount


def parse_amount(text: str) -> int | None:
    """Parse a positive GP amount, supporting shorthand like '5m', '2.5m', '500k', '1,000,000'."""
    amount = _parse(text)
    return amount if amount and amount > 0 else None


def parse_signed_amount(text: str) -> int | None:
    """Parse a signed GP adjustment, e.g. '+5m', '-2.5m', '500k'. Returns None for zero/invalid."""
    amount = _parse(text)
    return amount if amount else None


def format_gp(amount: int) -> str:
    return f"{amount:,} GP"
