"""Check 1: amounts must add up."""

from __future__ import annotations

from decimal import Decimal

from api.schemas import CheckResult, ExtractedInvoice

TOLERANCE = Decimal("0.01")


def check_amounts(invoice: ExtractedInvoice) -> CheckResult:
    computed_ttc = invoice.total_ht + invoice.total_tva
    if abs(computed_ttc - invoice.total_ttc) > TOLERANCE:
        return CheckResult(
            name="amounts",
            passed=False,
            detail=f"HT + TVA = {computed_ttc} mais TTC = {invoice.total_ttc}",
        )
    if not invoice.vat_lines:
        return CheckResult(name="amounts", passed=False, detail="aucune ligne de TVA extraite")
    vat_sum = sum((line.amount for line in invoice.vat_lines), Decimal("0"))
    if abs(vat_sum - invoice.total_tva) > TOLERANCE:
        return CheckResult(
            name="amounts",
            passed=False,
            detail=f"somme des lignes de TVA = {vat_sum} mais TVA totale = {invoice.total_tva}",
        )
    return CheckResult(name="amounts", passed=True)
