import logging
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from fpdf import FPDF

from api.checks.siret import StaticSiretRegistry
from api.extractor import Extraction, ExtractionError, RuleExtractor, parse_amount
from api.main import app, get_pipeline
from api.masking import IbanMaskingFilter, mask_iban
from api.notify import review_buttons, review_message
from api.pipeline import Pipeline, check_confidence
from api.schemas import CheckResult, Decision, InvoiceStatus, ValidateRequest
from tests.conftest import VALID_SIRET

DOCUMENT = "Facture de démonstration, IBAN : FR76 3000 6000 0112 3456 7890 189"


def pdf_bytes(text: str = DOCUMENT) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


class FakeExtractor:
    def __init__(self, invoice):
        self.invoice = invoice
        self.calls = 0

    def extract(self, text):
        self.calls += 1
        return Extraction(self.invoice.model_copy(deep=True), "v1", "fake-model")


@pytest.fixture
def pipeline(store, invoice):
    store.add_supplier(VALID_SIRET, invoice.supplier_name)
    return Pipeline(store, FakeExtractor(invoice), StaticSiretRegistry({VALID_SIRET}), 0.75)


def test_conforming_invoice_is_approved_without_human(pipeline):
    result = pipeline.process(pdf_bytes())
    assert result.status is InvoiceStatus.APPROVED
    assert result.review_message is None
    assert result.prompt_version == "v1"
    assert result.model == "fake-model"


def test_same_pdf_never_creates_a_second_invoice(pipeline, store):
    first = pipeline.process(pdf_bytes())
    second = pipeline.process(pdf_bytes())
    assert second.invoice_id == first.invoice_id
    assert second.already_processed
    assert len(store.invoices) == 1
    assert pipeline.extractor.calls == 1


def test_same_number_in_another_file_is_flagged_duplicate(pipeline, store):
    pipeline.process(pdf_bytes("Premier fichier de facture, texte natif assez long pour lire."))
    result = pipeline.process(pdf_bytes("Second fichier de facture, texte natif assez long aussi."))
    assert result.status is InvoiceStatus.DUPLICATE
    assert len(store.invoices) == 2


def test_inconsistent_amounts_go_to_review_with_the_reason(pipeline):
    pipeline.extractor.invoice.total_ttc = Decimal("999.00")
    result = pipeline.process(pdf_bytes())
    assert result.status is InvoiceStatus.NEEDS_REVIEW
    assert any("amounts" in reason for reason in result.review_reasons)


def test_llm_never_decides_a_high_confidence_wrong_total_still_fails(pipeline):
    pipeline.extractor.invoice.total_ttc = Decimal("121.00")
    assert pipeline.process(pdf_bytes()).status is InvoiceStatus.NEEDS_REVIEW


def test_low_confidence_triggers_review(pipeline):
    pipeline.extractor.invoice.confidence.total_ttc = 0.4
    result = pipeline.process(pdf_bytes())
    assert result.status is InvoiceStatus.NEEDS_REVIEW
    assert any("total_ttc" in reason for reason in result.review_reasons)


def test_missing_optional_field_does_not_trigger_review(invoice):
    invoice.iban = None
    invoice.confidence.iban = 0.0
    assert check_confidence(invoice, 0.75).passed


def test_extraction_failure_reaches_a_human(store):
    class Broken:
        def extract(self, text):
            raise ExtractionError("API injoignable")

    result = Pipeline(store, Broken(), StaticSiretRegistry(set())).process(pdf_bytes())
    assert result.status is InvoiceStatus.FAILED
    assert "API injoignable" in result.review_message


def test_audit_trail_records_each_step_and_who_validated(pipeline, store):
    pipeline.extractor.invoice.total_ttc = Decimal("999.00")
    result = pipeline.process(pdf_bytes())
    pipeline.validate(
        ValidateRequest(invoice_id=result.invoice_id, decision=Decision.VALIDATE, actor="camille")
    )
    events = store.events(result.invoice_id)
    assert [e["event"] for e in events] == [
        "received", "text_read", "extracted", "checked", "needs_review", "human_validate",
    ]
    assert events[-1]["actor"] == "camille"
    assert events[-1]["at"] is not None


def test_validating_a_new_supplier_adds_it_to_the_table(store, invoice):
    pipeline = Pipeline(store, FakeExtractor(invoice), StaticSiretRegistry({VALID_SIRET}), 0.75)
    result = pipeline.process(pdf_bytes())
    assert result.status is InvoiceStatus.NEEDS_REVIEW
    pipeline.validate(
        ValidateRequest(invoice_id=result.invoice_id, decision=Decision.VALIDATE, actor="camille")
    )
    assert store.is_known_supplier(VALID_SIRET)


def test_reject_decision(pipeline):
    pipeline.extractor.invoice.total_ttc = Decimal("999.00")
    result = pipeline.process(pdf_bytes())
    outcome = pipeline.validate(
        ValidateRequest(invoice_id=result.invoice_id, decision=Decision.REJECT, actor="camille")
    )
    assert outcome.status is InvoiceStatus.REJECTED


def test_correction_is_rechecked_and_can_be_refused(pipeline):
    pipeline.extractor.invoice.total_ttc = Decimal("999.00")
    result = pipeline.process(pdf_bytes())
    still_wrong = pipeline.validate(
        ValidateRequest(
            invoice_id=result.invoice_id, decision=Decision.CORRECT, actor="camille",
            corrections={"total_ttc": "500.00"},
        )
    )
    assert still_wrong.status is InvoiceStatus.NEEDS_REVIEW
    fixed = pipeline.validate(
        ValidateRequest(
            invoice_id=result.invoice_id, decision=Decision.CORRECT, actor="camille",
            corrections={"total_ttc": "120.00"},
        )
    )
    assert fixed.status is InvoiceStatus.APPROVED
    assert fixed.invoice.total_ttc == Decimal("120.00")


def test_a_failed_extraction_cannot_be_approved_blindly(store):
    class Broken:
        def extract(self, text):
            raise ExtractionError("illisible")

    pipeline = Pipeline(store, Broken(), StaticSiretRegistry(set()))
    result = pipeline.process(pdf_bytes())
    with pytest.raises(ValueError):
        pipeline.validate(
            ValidateRequest(invoice_id=result.invoice_id, decision=Decision.VALIDATE, actor="cam")
        )


def test_validating_an_unknown_invoice_raises(pipeline):
    with pytest.raises(KeyError):
        pipeline.validate(
            ValidateRequest(invoice_id="nope", decision=Decision.REJECT, actor="camille")
        )


class TestSensitiveData:
    def test_iban_is_masked(self):
        assert mask_iban("FR76 3000 6000 0112 3456 7890 189") == "FR** **** 0189"

    def test_review_message_never_shows_the_full_iban(self, invoice):
        failed = [CheckResult(name="amounts", passed=False, detail="écart")]
        message = review_message(invoice, failed, "abc123456")
        assert invoice.iban not in message
        assert "FR** **** 0189" in message

    def test_logs_mask_any_iban(self, caplog):
        logger = logging.getLogger("test-mask")
        logger.addFilter(IbanMaskingFilter())
        with caplog.at_level(logging.INFO, logger="test-mask"):
            logger.info("virement sur %s", "FR7630006000011234567890189")
        assert "FR7630006000011234567890189" not in caplog.text
        assert "FR** **** 0189" in caplog.text

    def test_telegram_callback_data_fits_the_64_bytes_limit(self):
        row = review_buttons("a" * 32)["inline_keyboard"][0]
        assert [b["text"] for b in row] == ["Valider", "Rejeter", "Corriger"]
        assert all(len(b["callback_data"].encode()) <= 64 for b in row)


class TestRuleExtractor:
    def test_reads_a_labelled_invoice(self):
        text = (
            "Papeterie du Vieux Port\nSIRET : 732 829 320 00074\nFacture n° FA-2025-1001\n"
            "Date de facture : 14/03/2025\nÉchéance : 13/04/2025\nTotal HT : 1 000,00 EUR\n"
            "TVA 20 % sur 1 000,00 : 200,00 EUR\nTotal TVA : 200,00 EUR\n"
            "Total TTC : 1 200,00 EUR\nIBAN : FR76 3000 6000 0112 3456 7890 189\n"
        )
        invoice = RuleExtractor().extract(text).invoice
        assert invoice.supplier_name == "Papeterie du Vieux Port"
        assert invoice.supplier_siret == VALID_SIRET
        assert invoice.invoice_number == "FA-2025-1001"
        assert invoice.total_ttc == Decimal("1200.00")
        assert isinstance(invoice.total_ttc, Decimal)
        assert invoice.vat_lines[0].amount == Decimal("200.00")

    def test_unreadable_text_raises_instead_of_inventing(self):
        with pytest.raises(ExtractionError):
            RuleExtractor().extract("Ce document ne ressemble pas à une facture.")

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("1 234,56", "1234.56"), ("1.234,56", "1234.56"), ("-120,00", "-120.00"),
         ("99.90", "99.90")],
    )
    def test_french_amounts(self, raw, expected):
        assert parse_amount(raw) == Decimal(expected)


class TestHttp:
    @pytest.fixture
    def client(self, pipeline):
        app.dependency_overrides[get_pipeline] = lambda: pipeline
        yield TestClient(app)
        app.dependency_overrides.clear()

    def test_health(self, client):
        assert client.get("/health").json() == {"status": "ok"}

    def test_extract_returns_buttons_when_a_review_is_needed(self, client, pipeline):
        pipeline.extractor.invoice.total_ttc = Decimal("999.00")
        files = {"file": ("f.pdf", pdf_bytes(), "application/pdf")}
        body = client.post("/extract", files=files).json()
        assert body["status"] == "needs_review"
        assert body["review_buttons"]["inline_keyboard"]
        assert body["invoice"]["total_ttc"] == "999.00"

    def test_extract_refuses_non_pdf(self, client):
        files = {"file": ("f.txt", b"hello", "text/plain")}
        assert client.post("/extract", files=files).status_code == 415

    def test_token_is_enforced_when_configured(self, client, monkeypatch):
        monkeypatch.setenv("API_TOKEN", "secret")
        files = {"file": ("f.pdf", pdf_bytes(), "application/pdf")}
        assert client.post("/extract", files=files).status_code == 401
        headers = {"X-API-Token": "secret"}
        assert client.post("/extract", files=files, headers=headers).status_code == 200

    def test_validate_unknown_invoice_is_404(self, client):
        payload = {"invoice_id": "x", "decision": "reject", "actor": "camille"}
        assert client.post("/validate", json=payload).status_code == 404
