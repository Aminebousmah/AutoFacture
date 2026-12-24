"""Integration against a real PostgreSQL: TEST_DATABASE_URL=postgresql://... pytest."""

import os
import uuid
from decimal import Decimal

import pytest
from fpdf import FPDF

from api.checks.siret import StaticSiretRegistry
from api.checks.unread import embed
from api.extractor import Extraction, ExtractionError
from api.pipeline import Pipeline
from api.schemas import Decision, InvoiceStatus, ValidateRequest
from api.store import PostgresStore, StoredInvoice
from tests.conftest import VALID_SIRET, high_confidence

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL absent")


def pdf_bytes() -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 6, f"Facture {uuid.uuid4().hex}. IBAN FR76 3000 6000 0112 3456 7890 189")
    return bytes(pdf.output())


class FakeExtractor:
    def __init__(self, invoice):
        self.invoice = invoice

    def extract(self, text):
        return Extraction(self.invoice.model_copy(deep=True), "v1", "fake-model")


@pytest.fixture
def pg_store():
    store = PostgresStore(DSN)
    store.add_supplier(VALID_SIRET, "Papeterie du Vieux Port")
    return store


@pytest.fixture
def unique_invoice(invoice):
    invoice.invoice_number = f"FA-{uuid.uuid4().hex[:10]}"
    invoice.confidence = high_confidence()
    return invoice


@pytest.fixture
def pipeline(pg_store, unique_invoice):
    registry = StaticSiretRegistry({VALID_SIRET})
    return Pipeline(pg_store, FakeExtractor(unique_invoice), registry, 0.75)


def test_invoice_round_trip_keeps_decimals(pipeline, pg_store):
    result = pipeline.process(pdf_bytes())
    assert result.status is InvoiceStatus.APPROVED
    stored = pg_store.get(result.invoice_id)
    assert stored.invoice.total_ttc == Decimal("120.00")
    assert isinstance(stored.invoice.total_ttc, Decimal)
    assert stored.prompt_version == "v1"


def test_same_file_is_idempotent_in_the_database(pipeline, pg_store):
    data = pdf_bytes()
    first = pipeline.process(data)
    second = pipeline.process(data)
    assert second.invoice_id == first.invoice_id
    assert second.already_processed
    count = pg_store.connection.execute(
        "select count(*) as n from invoices where file_hash = %s", (first.file_hash,)
    ).fetchone()["n"]
    assert count == 1


def test_duplicate_can_be_validated_without_breaking_the_unique_index(pipeline, pg_store):
    pipeline.process(pdf_bytes())
    duplicate = pipeline.process(pdf_bytes())
    assert duplicate.status is InvoiceStatus.DUPLICATE
    outcome = pipeline.validate(
        ValidateRequest(invoice_id=duplicate.invoice_id, decision=Decision.VALIDATE, actor="cam")
    )
    assert outcome.status is InvoiceStatus.APPROVED


def test_correction_to_an_existing_number_stays_in_review(pipeline, pg_store, unique_invoice):
    first = pipeline.process(pdf_bytes())
    pipeline.extractor.invoice.invoice_number = f"FA-{uuid.uuid4().hex[:10]}"
    second = pipeline.process(pdf_bytes())
    assert second.status is InvoiceStatus.APPROVED
    outcome = pipeline.validate(
        ValidateRequest(
            invoice_id=second.invoice_id, decision=Decision.CORRECT, actor="cam",
            corrections={"invoice_number": first.invoice.invoice_number},
        )
    )
    assert outcome.status is InvoiceStatus.NEEDS_REVIEW
    assert any("duplicate" in reason for reason in outcome.review_reasons)


def test_audit_trail_is_persisted_with_the_actor(pipeline, pg_store):
    pipeline.extractor.invoice.total_ttc = Decimal("999.00")
    result = pipeline.process(pdf_bytes())
    pipeline.validate(
        ValidateRequest(invoice_id=result.invoice_id, decision=Decision.REJECT, actor="camille")
    )
    events = pg_store.events(result.invoice_id)
    assert [e["event"] for e in events] == [
        "received", "text_read", "extracted", "checked", "needs_review", "human_reject",
    ]
    assert events[-1]["actor"] == "camille"
    assert pg_store.get(result.invoice_id).status is InvoiceStatus.REJECTED


def test_failed_extraction_then_late_duplicate_is_caught_at_correction(pipeline, pg_store):
    """An unreadable original cannot block its copy, but its correction reveals the double."""
    readable = pipeline.extractor.invoice

    class Broken:
        def extract(self, text):
            raise ExtractionError("illisible")

    pipeline.extractor = Broken()
    original = pipeline.process(pdf_bytes())
    assert original.status is InvoiceStatus.FAILED

    pipeline.extractor = FakeExtractor(readable)
    copy = pipeline.process(pdf_bytes())
    assert copy.status is InvoiceStatus.APPROVED

    outcome = pipeline.validate(
        ValidateRequest(
            invoice_id=original.invoice_id, decision=Decision.CORRECT, actor="cam",
            corrections=readable.model_dump(mode="json"),
        )
    )
    assert outcome.status is InvoiceStatus.NEEDS_REVIEW
    assert any("duplicate" in reason for reason in outcome.review_reasons)


def test_copy_of_a_pending_document_is_found_in_the_database(pg_store):
    texts = {uuid.uuid4().hex: status for status in ("failed", "needs_review", "approved")}
    for invoice_id, status in texts.items():
        pg_store.save(
            StoredInvoice(invoice_id, invoice_id, InvoiceStatus(status), None, "", ""), "", ""
        )
        pg_store.save_text(invoice_id, invoice_id, embed(invoice_id))
    for invoice_id, status in texts.items():
        found = [other for other, _ in pg_store.closest_pending(embed(invoice_id), 1)]
        assert (found == [invoice_id]) is (status != "approved")
