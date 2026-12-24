"""From PDF bytes to a decision: read, extract, check, then approve or ask a human."""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass, field

from api.checks.amounts import check_amounts
from api.checks.duplicates import check_duplicate, normalise_number
from api.checks.iban import check_iban
from api.checks.siret import SiretRegistry, check_siret
from api.checks.suppliers import check_supplier
from api.checks.unread import check_unread_twin, embed
from api.extractor import ExtractionError, Extractor
from api.masking import mask_text
from api.notify import review_message
from api.pdf_text import read_pdf
from api.schemas import (
    CheckResult,
    Decision,
    ExtractedInvoice,
    InvoiceStatus,
    ProcessResult,
    ValidateRequest,
)
from api.store import Store, StoredInvoice

# Optional on a valid invoice, so a missing value must not send it to review on its own.
OPTIONAL_FIELDS = {"iban", "due_date"}


def default_threshold() -> float:
    return float(os.environ.get("CONFIDENCE_THRESHOLD", "0.75"))


def file_sha256(pdf_bytes: bytes) -> str:
    return hashlib.sha256(pdf_bytes).hexdigest()


def supplier_key(invoice: ExtractedInvoice) -> str:
    return invoice.supplier_siret or invoice.supplier_name.strip().lower()


def check_confidence(invoice: ExtractedInvoice, threshold: float) -> CheckResult:
    scores = invoice.confidence.model_dump()
    low = sorted(
        name
        for name, score in scores.items()
        if score < threshold
        and not (name in OPTIONAL_FIELDS and getattr(invoice, name) is None)
    )
    if low:
        return CheckResult(
            name="confidence", passed=False, detail=f"sous le seuil {threshold} : {', '.join(low)}"
        )
    return CheckResult(name="confidence", passed=True)


@dataclass
class Pipeline:
    store: Store
    extractor: Extractor
    registry: SiretRegistry
    threshold: float = field(default_factory=default_threshold)

    def run_checks(
        self, invoice: ExtractedInvoice, file_hash: str, current_id: str | None = None
    ) -> list[CheckResult]:
        return [
            check_amounts(invoice),
            check_siret(invoice.supplier_siret, self.registry),
            check_duplicate(invoice, file_hash, self.store, current_id),
            check_supplier(invoice, self.store),
            check_confidence(invoice, self.threshold),
        ]

    def process(self, pdf_bytes: bytes) -> ProcessResult:
        file_hash = file_sha256(pdf_bytes)
        known_id = self.store.find_by_hash(file_hash)
        if known_id:  # idempotence: reprocessing the same file changes nothing
            return self._replay(known_id, file_hash)

        invoice_id = uuid.uuid4().hex
        self.store.save(
            StoredInvoice(invoice_id, file_hash, InvoiceStatus.FAILED, None, "", ""), "", ""
        )
        self.store.log_event(invoice_id, "received", detail={"sha256": file_hash})
        try:
            pdf = read_pdf(pdf_bytes)
            self.store.log_event(invoice_id, "text_read", detail={"method": pdf.method})
            # Kept even if the extraction fails: it is what makes a later copy recognisable
            self.store.save_text(invoice_id, mask_text(pdf.text), embed(mask_text(pdf.text)))
            extraction = self.extractor.extract(pdf.text)
        except ExtractionError as error:
            return self._failed(invoice_id, file_hash, str(error))
        except Exception as error:  # an unreadable PDF must reach a human, not crash the workflow
            return self._failed(invoice_id, file_hash, f"{type(error).__name__}: {error}")

        invoice = extraction.invoice
        self.store.log_event(
            invoice_id, "extracted",
            detail={
                "prompt_version": extraction.prompt_version,
                "model": extraction.model,
                "cost_usd": extraction.cost_usd,
            },
        )
        checks = self.run_checks(invoice, file_hash, invoice_id)
        if all(check.passed for check in checks if check.name == "duplicate"):
            twin = check_unread_twin(invoice, pdf.text, self.store, invoice_id)
            checks = [twin if check.name == "duplicate" else check for check in checks]
        checks.append(check_iban(invoice.iban, pdf.text))
        failed = [check for check in checks if not check.passed]
        self.store.log_event(
            invoice_id, "checked", detail={c.name: c.passed for c in checks}
        )

        if any(check.name == "duplicate" for check in failed):
            status = InvoiceStatus.DUPLICATE
        elif failed:
            status = InvoiceStatus.NEEDS_REVIEW
        else:
            status = InvoiceStatus.APPROVED
        number = normalise_number(invoice.invoice_number) if status != status.DUPLICATE else ""
        self.store.save(
            StoredInvoice(
                invoice_id, file_hash, status, invoice, extraction.prompt_version, extraction.model
            ),
            supplier_key(invoice),
            number,
        )
        self.store.log_event(invoice_id, status.value)
        return ProcessResult(
            invoice_id=invoice_id,
            status=status,
            file_hash=file_hash,
            checks=checks,
            review_reasons=[f"{c.name}: {c.detail}" for c in failed],
            invoice=invoice,
            prompt_version=extraction.prompt_version,
            model=extraction.model,
            review_message=review_message(invoice, failed, invoice_id) if failed else None,
        )

    def _failed(self, invoice_id: str, file_hash: str, reason: str) -> ProcessResult:
        failure = CheckResult(name="extraction", passed=False, detail=reason)
        self.store.log_event(invoice_id, InvoiceStatus.FAILED.value, detail={"reason": reason})
        return ProcessResult(
            invoice_id=invoice_id,
            status=InvoiceStatus.FAILED,
            file_hash=file_hash,
            checks=[failure],
            review_reasons=[f"extraction: {reason}"],
            review_message=review_message(None, [failure], invoice_id),
        )

    def _replay(self, invoice_id: str, file_hash: str) -> ProcessResult:
        stored = self.store.get(invoice_id)
        assert stored is not None
        self.store.log_event(invoice_id, "reprocessed_ignored")
        return ProcessResult(
            invoice_id=invoice_id,
            status=stored.status,
            file_hash=file_hash,
            invoice=stored.invoice,
            prompt_version=stored.prompt_version,
            model=stored.model,
            already_processed=True,
        )

    def validate(self, request: ValidateRequest) -> ProcessResult:
        """A human decision, always traced with its author."""
        stored = self.store.get(request.invoice_id)
        if stored is None:
            raise KeyError(request.invoice_id)
        invoice = stored.invoice
        checks: list[CheckResult] = []

        if request.decision is Decision.REJECT:
            status = InvoiceStatus.REJECTED
        elif request.decision is Decision.VALIDATE:
            if invoice is None:
                raise ValueError("aucune extraction à valider : saisir une correction complète")
            status = InvoiceStatus.APPROVED
        else:
            merged = {**(invoice.model_dump() if invoice else {}), **(request.corrections or {})}
            invoice = ExtractedInvoice.model_validate(merged)
            # The human vouches for what they typed: confidence no longer applies.
            checks = [
                check_amounts(invoice),
                check_siret(invoice.supplier_siret, self.registry),
                check_duplicate(invoice, stored.file_hash, self.store, request.invoice_id),
            ]
            status = (
                InvoiceStatus.APPROVED
                if all(c.passed for c in checks)
                else InvoiceStatus.NEEDS_REVIEW
            )

        if status is InvoiceStatus.APPROVED and invoice and invoice.supplier_siret:
            self.store.add_supplier(invoice.supplier_siret, invoice.supplier_name)

        # Only one invoice can claim a supplier and number: a known double never takes it over.
        is_double = stored.status is InvoiceStatus.DUPLICATE or any(
            check.name == "duplicate" and not check.passed for check in checks
        )
        key = supplier_key(invoice) if invoice else ""
        number = normalise_number(invoice.invoice_number) if invoice and not is_double else ""
        self.store.save(
            StoredInvoice(
                stored.invoice_id, stored.file_hash, status, invoice,
                stored.prompt_version, stored.model,
            ),
            key,
            number,
        )
        self.store.log_event(
            request.invoice_id, f"human_{request.decision.value}", actor=request.actor,
            detail={"corrected_fields": sorted(request.corrections or {})},
        )
        failed = [check for check in checks if not check.passed]
        return ProcessResult(
            invoice_id=request.invoice_id,
            status=status,
            file_hash=stored.file_hash,
            checks=checks,
            review_reasons=[f"{c.name}: {c.detail}" for c in failed],
            invoice=invoice,
            prompt_version=stored.prompt_version,
            model=stored.model,
            review_message=review_message(invoice, failed, request.invoice_id) if failed else None,
        )
