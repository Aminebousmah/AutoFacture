"""Check 4: the supplier must be known. A new one always goes through a human."""

from __future__ import annotations

from api.schemas import CheckResult, ExtractedInvoice
from api.store import Store


def check_supplier(invoice: ExtractedInvoice, store: Store) -> CheckResult:
    if invoice.supplier_siret and store.is_known_supplier(invoice.supplier_siret):
        return CheckResult(name="supplier", passed=True)
    return CheckResult(
        name="supplier", passed=False, detail=f"nouveau fournisseur : {invoice.supplier_name}"
    )
