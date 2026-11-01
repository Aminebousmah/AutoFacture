from datetime import date
from decimal import Decimal

import pytest

from api.schemas import ExtractedInvoice, FieldConfidence, VatLine
from api.store import InMemoryStore

VALID_SIRET = "73282932000074"


def high_confidence() -> FieldConfidence:
    return FieldConfidence(**dict.fromkeys(FieldConfidence.model_fields, 0.99))


@pytest.fixture
def invoice() -> ExtractedInvoice:
    return ExtractedInvoice(
        supplier_name="Papeterie du Vieux Port",
        supplier_siret=VALID_SIRET,
        invoice_number="FA-2025-1001",
        invoice_date=date(2025, 3, 14),
        due_date=date(2025, 4, 13),
        total_ht=Decimal("100.00"),
        total_tva=Decimal("20.00"),
        total_ttc=Decimal("120.00"),
        vat_lines=[VatLine(rate=Decimal("20"), base=Decimal("100.00"), amount=Decimal("20.00"))],
        iban="FR7630006000011234567890189",
        confidence=high_confidence(),
    )


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()
