"""Review message and buttons, sent to Telegram by the n8n workflow."""

from __future__ import annotations

from typing import Any

from api.masking import mask_iban
from api.schemas import CheckResult, ExtractedInvoice

REASON_LABELS = {
    "amounts": "Montants",
    "siret": "SIRET",
    "duplicate": "Doublon",
    "supplier": "Fournisseur",
    "confidence": "Confiance",
}


def review_message(
    invoice: ExtractedInvoice | None, failed: list[CheckResult], invoice_id: str
) -> str:
    """Plain text with the reasons for review. The IBAN is always masked."""
    lines = [f"Facture à valider ({invoice_id[:8]})"]
    if invoice:
        lines += [
            f"Fournisseur : {invoice.supplier_name}",
            f"N° : {invoice.invoice_number} du {invoice.invoice_date.isoformat()}",
            f"TTC : {invoice.total_ttc} {invoice.currency}",
            f"IBAN : {mask_iban(invoice.iban)}",
        ]
    lines.append("À vérifier :")
    lines += [f"- {REASON_LABELS.get(c.name, c.name)} : {c.detail}" for c in failed]
    return "\n".join(lines)


def review_buttons(invoice_id: str) -> dict[str, Any]:
    """Telegram inline keyboard. callback_data is limited to 64 bytes."""
    return {
        "inline_keyboard": [
            [
                {"text": "Valider", "callback_data": f"validate:{invoice_id}"},
                {"text": "Rejeter", "callback_data": f"reject:{invoice_id}"},
                {"text": "Corriger", "callback_data": f"correct:{invoice_id}"},
            ]
        ]
    }
