"""Extractors turn invoice text into a typed invoice. They never decide anything."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Protocol

import anthropic

from api.schemas import ExtractedInvoice, FieldConfidence, LlmInvoice, VatLine

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
DEFAULT_MODEL = "claude-opus-5-5"
# Dollars per million tokens, used to report the LLM cost per invoice.
PRICE_PER_MTOK = {"claude-opus-5-5": (4.0, 20.0)}


class ExtractionError(Exception):
    """The document could not be turned into a valid invoice."""


@dataclass
class Extraction:
    invoice: ExtractedInvoice
    prompt_version: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class Extractor(Protocol):
    def extract(self, text: str) -> Extraction: ...


def load_prompt(version: str) -> str:
    return (PROMPTS_DIR / f"extract_{version}.md").read_text(encoding="utf-8")


@dataclass
class LlmExtractor:
    """Structured extraction through the API, validated against the pydantic schema."""

    prompt_version: str = "v1"
    model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL", DEFAULT_MODEL))
    effort: str = field(default_factory=lambda: os.environ.get("LLM_EFFORT", "medium"))
    client: anthropic.Anthropic = field(default_factory=anthropic.Anthropic)

    def extract(self, text: str) -> Extraction:
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=load_prompt(self.prompt_version),
                output_config={"effort": self.effort},
                output_format=LlmInvoice,
                messages=[{"role": "user", "content": f"<facture>\n{text}\n</facture>"}],
            )
        except anthropic.RateLimitError as error:
            raise ExtractionError("limite de débit atteinte, à relancer") from error
        except anthropic.APIStatusError as error:
            raise ExtractionError(f"erreur API {error.status_code}") from error
        except anthropic.APIConnectionError as error:
            raise ExtractionError("API injoignable") from error

        if response.stop_reason in ("refusal", "max_tokens") or response.parsed_output is None:
            raise ExtractionError(f"réponse inexploitable : {response.stop_reason}")
        try:
            invoice = response.parsed_output.to_extracted()
        except ValueError as error:
            raise ExtractionError(f"sortie invalide : {error}") from error

        usage = response.usage
        prices = PRICE_PER_MTOK.get(response.model, PRICE_PER_MTOK[DEFAULT_MODEL])
        cost = (usage.input_tokens * prices[0] + usage.output_tokens * prices[1]) / 1_000_000
        return Extraction(
            invoice, self.prompt_version, response.model,
            usage.input_tokens, usage.output_tokens, cost,
        )


AMOUNT = r"(-?\d{1,3}(?:[  .]\d{3})*(?:,\d{2})|-?\d+[.,]\d{2})"
DATE = r"(\d{2}[/.-]\d{2}[/.-]\d{4}|\d{4}-\d{2}-\d{2})"
HT = r"H\.?T\.?"
TVA = r"T\.?V\.?A\.?"
TTC = r"T\.?T\.?C\.?"
LABEL_PATTERNS = {
    "invoice_number": (
        r"(?:Facture|Avoir|Invoice|N°\s*de\s*facture|Référence)\s*(?:n°|no|:|#)?\s*:?\s*"
        r"([A-Z]{1,5}[-/ ]?\d[\w/-]{2,})"
    ),
    "invoice_date": (
        r"(?:Date\s*(?:de\s*facture|d'émission|facture)?|Émise?\s*le|Le)\s*:?\s*" + DATE
    ),
    "due_date": (
        r"(?:Échéance|Date\s*d'échéance|À\s*payer\s*avant\s*le|Paiement\s*avant\s*le)\s*:?\s*"
        + DATE
    ),
    "siret": r"SIRET\s*:?\s*((?:\d[ .]?){14})",
    "iban": r"IBAN\s*:?\s*([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){10,30})",
    "total_ht": rf"(?:Total\s*{HT}|Montant\s*{HT}|Sous-total\s*{HT})\s*:?\s*" + AMOUNT,
    "total_tva": rf"(?:Total\s*{TVA}|Montant\s*{TVA}|{TVA}\s*totale)\s*:?\s*" + AMOUNT,
    "total_ttc": rf"(?:Total\s*{TTC}|Net\s*à\s*payer|Montant\s*{TTC})\s*:?\s*" + AMOUNT,
}
VAT_LINE = re.compile(
    r"T\.?V\.?A\.?\s*(?:à\s*)?(\d{1,2}(?:[.,]\d{1,2})?)\s*%\s*(?:sur|base|:)?\s*"
    + AMOUNT + r"?\s*€?\s*[:=]?\s*" + AMOUNT
)


def parse_amount(raw: str) -> Decimal:
    cleaned = raw.replace(" ", "").replace(" ", "")
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation as error:
        raise ExtractionError(f"montant illisible : {raw}") from error


def parse_date(raw: str) -> date:
    if raw[4] == "-":
        return date.fromisoformat(raw)
    day, month, year = re.split(r"[/.-]", raw)
    return date(int(year), int(month), int(day))


@dataclass
class RuleExtractor:
    """Regex baseline: free, offline and predictable. It only knows clearly labelled layouts."""

    prompt_version: str = "rules"
    model: str = "regex-baseline"

    def extract(self, text: str) -> Extraction:
        found = {
            name: match.group(1).strip()
            for name, pattern in LABEL_PATTERNS.items()
            if (match := re.search(pattern, text, flags=re.IGNORECASE))
        }
        missing = [k for k in ("invoice_number", "invoice_date", "total_ht", "total_tva",
                               "total_ttc") if k not in found]
        if missing:
            raise ExtractionError(f"champs introuvables : {', '.join(missing)}")

        vat_lines = []
        for rate, base, amount in VAT_LINE.findall(text):
            vat_lines.append(
                VatLine(
                    rate=parse_amount(rate.replace(",", ".")),
                    base=parse_amount(base) if base else Decimal("0"),
                    amount=parse_amount(amount),
                )
            )
        supplier = next((line.strip() for line in text.splitlines() if line.strip()), "")
        score = {name: 0.9 if name in found else 0.0 for name in LABEL_PATTERNS}
        invoice = ExtractedInvoice(
            supplier_name=supplier,
            supplier_siret=found.get("siret"),
            invoice_number=found["invoice_number"],
            invoice_date=parse_date(found["invoice_date"]),
            due_date=parse_date(found["due_date"]) if "due_date" in found else None,
            total_ht=parse_amount(found["total_ht"]),
            total_tva=parse_amount(found["total_tva"]),
            total_ttc=parse_amount(found["total_ttc"]),
            vat_lines=vat_lines,
            iban=found.get("iban"),
            confidence=FieldConfidence(
                supplier_name=0.8 if supplier else 0.0,
                supplier_siret=score["siret"],
                invoice_number=score["invoice_number"],
                invoice_date=score["invoice_date"],
                due_date=score["due_date"],
                currency=0.9,
                total_ht=score["total_ht"],
                total_tva=score["total_tva"],
                total_ttc=score["total_ttc"],
                vat_lines=0.9 if vat_lines else 0.0,
                iban=score["iban"],
            ),
        )
        return Extraction(invoice, self.prompt_version, self.model)


def build_extractor(name: str | None = None) -> Extractor:
    choice = name or os.environ.get("EXTRACTOR", "llm")
    if choice == "rules":
        return RuleExtractor()
    if choice == "llm":
        return LlmExtractor()
    if choice == "ollama":
        from api.local_llm import OllamaExtractor

        return OllamaExtractor()
    raise ValueError(f"unknown extractor: {choice}")
