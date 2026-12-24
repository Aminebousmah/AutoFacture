"""The copy of a document nobody could read must not be approved. Based on facture_021 and 040."""

from datetime import date
from decimal import Decimal

import httpx
import pytest

from api.checks.siret import StaticSiretRegistry
from api.checks.unread import amount_in, date_in, embed, evidence
from api.extractor import Extraction, ExtractionError
from api.local_llm import OllamaExtractor
from api.pipeline import Pipeline
from api.schemas import Decision, InvoiceStatus, ValidateRequest
from tests.conftest import VALID_SIRET
from tests.test_pipeline import pdf_bytes

ORIGINAL = "Bonjour, voici notre facture FA-2025-1001 emise le 14 mars 2025 pour 120,00 euros."
COPY = (
    "Papeterie du Vieux Port. Facture n° FA-2025-1001 du 14/03/2025. Total TTC : 120,00"
    " IBAN FR76 3000 6000 0112 3456 7890 189"
)
NEXT_MONTH = "Bonjour, voici notre facture FA-2025-1002 emise le 14 avril 2025 pour 120,00 euros."


class Scripted:
    """Fails on the free text, reads the other layout."""

    def __init__(self, invoice):
        self.invoice = invoice

    def extract(self, text):
        if text.startswith("Bonjour"):
            raise ExtractionError("champs introuvables")
        return Extraction(self.invoice.model_copy(deep=True), "v1", "fake")


@pytest.fixture
def pipeline(store, invoice):
    store.add_supplier(VALID_SIRET, invoice.supplier_name)
    return Pipeline(store, Scripted(invoice), StaticSiretRegistry({VALID_SIRET}), 0.75)


def test_copy_of_an_unread_invoice_is_not_approved(pipeline):
    original = pipeline.process(pdf_bytes(ORIGINAL))
    assert original.status is InvoiceStatus.FAILED
    copy = pipeline.process(pdf_bytes(COPY))
    assert copy.status is InvoiceStatus.DUPLICATE
    assert original.invoice_id in copy.review_reasons[0]


def test_copy_of_an_invoice_read_without_its_siret_is_not_approved(pipeline, invoice):
    """Seen with a local model: the original waits for a human, under a key its copy lacks."""
    pipeline.extractor.invoice = invoice.model_copy(update={"supplier_siret": None})
    original = pipeline.process(pdf_bytes(COPY + " (scan)"))
    assert original.status is InvoiceStatus.NEEDS_REVIEW
    pipeline.extractor.invoice = invoice
    copy = pipeline.process(pdf_bytes(COPY))
    assert copy.status is InvoiceStatus.DUPLICATE
    assert original.invoice_id in copy.review_reasons[0]


def test_same_subscription_next_month_is_not_a_copy(pipeline):
    """Same supplier, same wording, same amount: only one piece of evidence out of three."""
    pipeline.process(pdf_bytes(NEXT_MONTH))
    assert pipeline.process(pdf_bytes(COPY)).status is InvoiceStatus.APPROVED


def test_original_typed_by_a_human_is_accepted_after_its_copy(pipeline, invoice):
    original = pipeline.process(pdf_bytes(ORIGINAL))
    pipeline.process(pdf_bytes(COPY))
    typed = invoice.model_dump(mode="json")
    result = pipeline.validate(
        ValidateRequest(
            invoice_id=original.invoice_id,
            decision=Decision.CORRECT,
            actor="test",
            corrections=typed,
        )
    )
    assert result.status is InvoiceStatus.APPROVED


def test_stored_text_never_holds_an_iban(pipeline, store):
    pipeline.process(pdf_bytes(ORIGINAL + " IBAN FR76 3000 6000 0112 3456 7890 189"))
    (body, _), *_ = store.texts.values()
    assert "3000 6000" not in body


@pytest.mark.parametrize("text", ["5 120,95 €", "5120.95", "5.120,95", "TTC 5\u202f120,95"])
def test_amount_formats(text):
    assert amount_in(Decimal("5120.95"), text)


@pytest.mark.parametrize("text", ["15120,95", "5120,955", "5120", "512,95"])
def test_amounts_that_are_not_the_same(text):
    assert not amount_in(Decimal("5120.95"), text)


@pytest.mark.parametrize("text", ["29/06/2025", "2025-06-29", "29 juin 2025", "le 29.06.2025"])
def test_date_formats(text):
    assert date_in(date(2025, 6, 29), text)


def test_ocr_confusions_do_not_hide_the_number(invoice):
    assert "numéro" in evidence(invoice, "Facture FA-2O25-IOOl")


def test_embedding_is_closer_for_the_same_text_with_ocr_errors():
    def cosine(a, b):
        return sum(x * y for x, y in zip(embed(a), embed(b), strict=True))

    damaged = ORIGINAL.replace("notre", "nolre").replace("mars", "rnars")
    assert cosine(ORIGINAL, damaged) > cosine(ORIGINAL, "Relevé des consommations d'eau du site")


class TestOllama:
    def extractor(self, handler):
        return OllamaExtractor(client=httpx.Client(transport=httpx.MockTransport(handler)))

    def test_reads_a_valid_answer(self, invoice):
        payload = invoice.model_dump_json()

        def handler(request):
            assert b"confidence" in request.content  # the schema travels with the request
            return httpx.Response(200, json={"message": {"content": payload}, "eval_count": 7})

        extraction = self.extractor(handler).extract("texte")
        assert extraction.invoice.total_ttc == Decimal("120.00")
        assert (extraction.output_tokens, extraction.cost_usd) == (7, 0.0)

    @pytest.mark.parametrize("content", ["{}", "pas du JSON"])
    def test_an_invalid_answer_reaches_a_human(self, content):
        extractor = self.extractor(
            lambda _: httpx.Response(200, json={"message": {"content": content}})
        )
        with pytest.raises(ExtractionError):
            extractor.extract("texte")

    def test_a_server_error_reaches_a_human(self):
        with pytest.raises(ExtractionError):
            self.extractor(lambda _: httpx.Response(500)).extract("texte")
