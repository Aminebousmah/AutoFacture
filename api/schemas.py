"""Extraction schema. Amounts are Decimal, never float. Dates are ISO 8601."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator

CONFIDENCE_FIELDS = (
    "supplier_name", "supplier_siret", "invoice_number", "invoice_date", "due_date", "currency",
    "total_ht", "total_tva", "total_ttc", "vat_lines", "iban",
)


class FieldConfidence(BaseModel):
    """Confidence per extracted field, between 0 and 1."""

    supplier_name: float = 0.0
    supplier_siret: float = 0.0
    invoice_number: float = 0.0
    invoice_date: float = 0.0
    due_date: float = 0.0
    currency: float = 0.0
    total_ht: float = 0.0
    total_tva: float = 0.0
    total_ttc: float = 0.0
    vat_lines: float = 0.0
    iban: float = 0.0


class VatLine(BaseModel):
    rate: Decimal
    base: Decimal
    amount: Decimal


class ExtractedInvoice(BaseModel):
    supplier_name: str
    supplier_siret: str | None = None
    invoice_number: str
    invoice_date: date
    due_date: date | None = None
    currency: str = "EUR"
    total_ht: Decimal
    total_tva: Decimal
    total_ttc: Decimal
    vat_lines: list[VatLine] = Field(default_factory=list)
    iban: str | None = None
    confidence: FieldConfidence = Field(default_factory=FieldConfidence)

    @field_validator("supplier_siret", "iban")
    @classmethod
    def strip_spaces(cls, value: str | None) -> str | None:
        return value.replace(" ", "").replace(".", "").upper() or None if value else None


class LlmVatLine(BaseModel):
    rate: str
    base: str
    amount: str


class LlmInvoice(BaseModel):
    """What the model returns. Amounts travel as strings so that no float is ever involved."""

    supplier_name: str
    supplier_siret: str | None
    invoice_number: str
    invoice_date: str
    due_date: str | None
    currency: str
    total_ht: str
    total_tva: str
    total_ttc: str
    vat_lines: list[LlmVatLine]
    iban: str | None
    confidence: FieldConfidence

    def to_extracted(self) -> ExtractedInvoice:
        try:
            return ExtractedInvoice.model_validate(self.model_dump())
        except InvalidOperation as error:  # pragma: no cover - pydantic wraps it in practice
            raise ValueError(f"invalid amount in LLM output: {error}") from error


class InvoiceStatus(StrEnum):
    APPROVED = "approved"
    NEEDS_REVIEW = "needs_review"
    REJECTED = "rejected"
    DUPLICATE = "duplicate"
    FAILED = "failed"


class Decision(StrEnum):
    VALIDATE = "validate"
    REJECT = "reject"
    CORRECT = "correct"


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class ProcessResult(BaseModel):
    invoice_id: str
    status: InvoiceStatus
    file_hash: str
    checks: list[CheckResult] = Field(default_factory=list)
    review_reasons: list[str] = Field(default_factory=list)
    invoice: ExtractedInvoice | None = None
    prompt_version: str = ""
    model: str = ""
    review_message: str | None = None
    already_processed: bool = False


class ValidateRequest(BaseModel):
    invoice_id: str
    decision: Decision
    actor: str = Field(min_length=1)
    corrections: dict[str, Any] | None = None
