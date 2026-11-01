"""IBAN masking for logs and Telegram messages."""

from __future__ import annotations

import logging
import re

IBAN_PATTERN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){10,30}\b")


def mask_iban(iban: str | None) -> str:
    """Keep the country code and the last 4 characters only."""
    if not iban:
        return "non renseigné"
    compact = iban.replace(" ", "")
    return f"{compact[:2]}** **** {compact[-4:]}"


def mask_text(text: str) -> str:
    return IBAN_PATTERN.sub(lambda match: mask_iban(match.group()), text)


class IbanMaskingFilter(logging.Filter):
    """Masks any IBAN reaching the logs, whichever code path produced the message."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_text(record.getMessage())
        record.args = ()
        return True
