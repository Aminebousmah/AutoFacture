"""Check 3: same supplier and invoice number, or same file, already in the database."""

from __future__ import annotations

from api.schemas import CheckResult, ExtractedInvoice
from api.store import Store


def normalise_number(number: str) -> str:
    return "".join(char for char in number.upper() if char.isalnum())


def check_duplicate(
    invoice: ExtractedInvoice, file_hash: str, store: Store, current_id: str | None = None
) -> CheckResult:
    twin = store.find_by_hash(file_hash)
    if twin and twin != current_id:
        return CheckResult(name="duplicate", passed=False, detail=f"même fichier que {twin}")
    supplier_key = invoice.supplier_siret or invoice.supplier_name.strip().lower()
    twin = store.find_by_number(supplier_key, normalise_number(invoice.invoice_number))
    if twin and twin != current_id:
        return CheckResult(
            name="duplicate",
            passed=False,
            detail=f"facture {invoice.invoice_number} déjà enregistrée : {twin}",
        )
    return CheckResult(name="duplicate", passed=True)
