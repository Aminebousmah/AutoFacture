"""An invoice must never be approved with an IBAN other than its own. Seen with a local model."""

import json

import pytest

from api.checks.iban import check_iban
from api.checks.siret import StaticSiretRegistry
from api.local_llm import output_schema
from api.pipeline import Pipeline
from api.schemas import InvoiceStatus
from tests.conftest import VALID_SIRET
from tests.test_pipeline import FakeExtractor, pdf_bytes

IBAN = "FR7630006000011234567890189"
TEXT = "Total TTC : 120,00 EUR\nIBAN : FR76 3000 6000 0112 3456 7890 189\nMerci"


@pytest.mark.parametrize(
    ("iban", "text", "passed"),
    [
        (IBAN, TEXT, True),
        (IBAN.replace("0189", "0198"), TEXT, False),  # two digits swapped
        (None, TEXT, False),  # left out by the extraction
        (None, "Virement sur FR76 3000 6000 0112 3456 7890 189", False),
        (None, "Paiement par chèque", True),  # an invoice may have none
        (IBAN, "Paiement par chèque", False),  # invented
    ],
)
def test_the_iban_is_the_one_on_the_document(iban, text, passed):
    assert check_iban(iban, text).passed is passed


@pytest.mark.parametrize(
    ("iban", "status"),
    [(IBAN, InvoiceStatus.APPROVED), (None, InvoiceStatus.NEEDS_REVIEW)],
)
def test_a_forgotten_iban_reaches_a_human(store, invoice, iban, status):
    store.add_supplier(VALID_SIRET, "Papeterie du Vieux Port")
    invoice.iban = iban
    pipeline = Pipeline(store, FakeExtractor(invoice), StaticSiretRegistry({VALID_SIRET}))
    assert pipeline.process(pdf_bytes(TEXT)).status is status


def test_the_local_model_can_only_write_plain_numbers():
    schema = output_schema()
    assert schema["$defs"]["LlmVatLine"]["properties"]["rate"]["pattern"]
    assert "pattern" not in json.dumps(schema["properties"]["supplier_siret"])  # never forced
