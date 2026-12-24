"""Is this invoice the copy of a document nobody has validated yet?

The usual duplicate check compares supplier and number. A scan that was not read, or read without
its SIRET, has no usable key, so its copy went through. Its raw text is enough to recognise it.

A vector search proposes the closest pending documents, whatever their number. It never decides:
invoices of one supplier all look alike. Only hard evidence found in the old text counts.
"""

from __future__ import annotations

import math
import re
import unicodedata
import zlib
from datetime import date
from decimal import Decimal

from api.schemas import CheckResult, ExtractedInvoice
from api.store import Store

DIMENSIONS = 256
CANDIDATES = 20
EVIDENCE_NEEDED = 2
# What OCR confuses most: both sides are folded to the same digit before comparing
OCR_FOLD = str.maketrans("OQDILSBZ", "00011582")
MONTHS = (
    "janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre",
    "octobre", "novembre", "decembre",
)  # fmt: skip


def plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def embed(text: str) -> list[float]:
    """Hashed character trigrams, unit length: no model to load, and OCR errors only cost a few."""
    vector = [0.0] * DIMENSIONS
    cleaned = " ".join(re.findall(r"[a-z0-9]+", plain(text)))
    for i in range(len(cleaned) - 2):
        vector[zlib.crc32(cleaned[i : i + 3].encode()) % DIMENSIONS] += 1.0
    weighted = [math.log1p(value) for value in vector]
    norm = math.sqrt(sum(value * value for value in weighted))
    return [value / norm for value in weighted] if norm else weighted


def fold(text: str) -> str:
    return "".join(c for c in plain(text).upper() if c.isalnum()).translate(OCR_FOLD)


def amount_in(amount: Decimal, text: str) -> bool:
    """5120.95 also reads 5 120,95 or 5.120,95."""
    whole, cents = f"{abs(amount):.2f}".split(".")
    digits = r"[ .\u00a0\u202f]?".join(whole)
    return re.search(rf"(?<!\d){digits}\s?[.,]\s?{cents}(?!\d)", text) is not None


def date_in(day: date, text: str) -> bool:
    numeric = rf"(?<!\d)(?:{day:%d}\s?[/.-]\s?{day:%m}\s?[/.-]\s?{day:%Y}|{day:%Y-%m-%d})(?!\d)"
    written = rf"(?<!\d)0?{day.day}(?:er)?\s+{MONTHS[day.month - 1]}\s+{day.year}"
    return re.search(rf"{numeric}|{written}", plain(text)) is not None


def evidence(invoice: ExtractedInvoice, text: str) -> list[str]:
    number = fold(invoice.invoice_number)
    found = {
        "numéro": len(number) >= 4 and number in fold(text),
        "total TTC": amount_in(invoice.total_ttc, text),
        "date": date_in(invoice.invoice_date, text),
    }
    return [name for name, present in found.items() if present]


def check_unread_twin(
    invoice: ExtractedInvoice, text: str, store: Store, current_id: str
) -> CheckResult:
    for other_id, other_text in store.closest_pending(embed(text), CANDIDATES):
        if other_id == current_id:
            continue
        shared = evidence(invoice, other_text)
        if len(shared) >= EVIDENCE_NEEDED:
            return CheckResult(
                name="duplicate",
                passed=False,
                detail=f"copie probable du document non validé {other_id} ({', '.join(shared)})",
            )
    return CheckResult(name="duplicate", passed=True)
