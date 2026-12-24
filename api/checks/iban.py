"""Check 6: the IBAN is where the money goes. It must be the one printed on the invoice.

A model can misread it, or leave it out without a word. Both are compared with the text itself.
"""

from __future__ import annotations

import re

from api.masking import IBAN_PATTERN
from api.schemas import CheckResult

LABEL = re.compile(r"\bIBAN\b", re.IGNORECASE)


def compact(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def check_iban(iban: str | None, text: str) -> CheckResult:
    if iban:
        if compact(iban) in compact(text):
            return CheckResult(name="iban", passed=True)
        return CheckResult(name="iban", passed=False, detail="IBAN extrait absent du document")
    if LABEL.search(text) or IBAN_PATTERN.search(text):
        return CheckResult(name="iban", passed=False, detail="IBAN présent mais non extrait")
    return CheckResult(name="iban", passed=True)
