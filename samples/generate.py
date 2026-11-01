"""Generate the fictitious invoices and their ground truth. Deterministic, no real data."""

from __future__ import annotations

import argparse
import io
import json
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pypdfium2
from fpdf import FPDF
from PIL import Image, ImageFilter

# Only clearly fictitious suppliers. Their SIRET numbers respect the Luhn key but are invented.
SUPPLIERS = [
    ("Papeterie du Vieux Port", "Marseille"),
    ("Atelier Fictif Mobilier", "Lyon"),
    ("Nordic Exemple Logiciels", "Lille"),
    ("Boulangerie Démo Services", "Nantes"),
    ("Transports Imaginaires", "Toulouse"),
    ("Maintenance Modèle SAS", "Rennes"),
]
UNKNOWN_SUPPLIER = ("Nouveau Fournisseur Test", "Dijon")
ITEMS = ["Prestation de conseil", "Fournitures de bureau", "Maintenance annuelle",
         "Licence logicielle", "Transport de marchandises", "Mobilier de réunion"]
RATES = [Decimal("20.0"), Decimal("10.0"), Decimal("5.5")]
CENT = Decimal("0.01")


def luhn_siret(rng: random.Random) -> str:
    body = [rng.randint(0, 9) for _ in range(13)]
    body[0] = rng.randint(1, 9)
    for check in range(10):
        digits = [*body, check]
        total = 0
        for index, digit in enumerate(reversed(digits)):
            value = digit * 2 if index % 2 == 1 else digit
            total += value - 9 if value > 9 else value
        if total % 10 == 0:
            return "".join(map(str, digits))
    raise AssertionError("no Luhn key found")


def fake_iban(rng: random.Random) -> str:
    return "FR76" + "".join(str(rng.randint(0, 9)) for _ in range(23))


def euros(value: Decimal) -> str:
    sign = "-" if value < 0 else ""
    whole, cents = f"{abs(value):.2f}".split(".")
    groups = f"{int(whole):,}".replace(",", " ")
    return f"{sign}{groups},{cents}"


def build_invoice(index: int, rng: random.Random, sirets: dict[str, str], kind: str) -> dict:
    supplier = UNKNOWN_SUPPLIER if kind == "new_supplier" else rng.choice(SUPPLIERS)
    siret = sirets[supplier[0]]
    if kind == "bad_siret":
        siret = siret[:-1] + str((int(siret[-1]) + 1) % 10)
    issued = date(2025, 1, 6) + timedelta(days=rng.randint(0, 330))
    rates = [rng.choice(RATES)]
    if kind == "multi_vat":
        rates = rng.sample(RATES, k=rng.choice([2, 3]))
    sign = Decimal("-1") if kind == "credit_note" else Decimal("1")
    lines = []
    for rate in rates:
        base = (Decimal(rng.randint(4000, 480000)) / 100).quantize(CENT) * sign
        amount = (base * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)
        lines.append({"rate": rate, "base": base, "amount": amount,
                      "label": rng.choice(ITEMS)})
    total_ht = sum((line["base"] for line in lines), Decimal("0"))
    total_tva = sum((line["amount"] for line in lines), Decimal("0"))
    total_ttc = total_ht + total_tva
    printed_ttc = total_ttc + Decimal("10.00") if kind == "bad_total" else total_ttc
    prefix = "AV" if kind == "credit_note" else "FA"
    return {
        "file": f"facture_{index:03d}.pdf",
        "kind": kind,
        "supplier_name": supplier[0],
        "city": supplier[1],
        "supplier_siret": siret,
        "invoice_number": f"{prefix}-2025-{1000 + index}",
        "invoice_date": issued.isoformat(),
        "due_date": (issued + timedelta(days=30)).isoformat(),
        "currency": "EUR",
        "total_ht": str(total_ht),
        "total_tva": str(total_tva),
        "total_ttc": str(printed_ttc),
        "vat_lines": [
            {"rate": str(x["rate"]), "base": str(x["base"]), "amount": str(x["amount"])}
            for x in lines
        ],
        "iban": fake_iban(rng),
        "_labels": [x["label"] for x in lines],
    }


def fr_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def spaced(value: str, step: int = 4) -> str:
    return " ".join(value[i : i + step] for i in range(0, len(value), step))


def new_pdf() -> FPDF:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(False)
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    return pdf


def write_lines(pdf: FPDF, lines: list[str], height: float = 6) -> None:
    for line in lines:
        pdf.cell(0, height, line, new_x="LMARGIN", new_y="NEXT")


def vat_rows(inv: dict) -> list[str]:
    return [
        f"TVA {x['rate'].rstrip('0').rstrip('.')} % sur {euros(Decimal(x['base']))} : "
        f"{euros(Decimal(x['amount']))} EUR"
        for x in inv["vat_lines"]
    ]


def layout_classic(pdf: FPDF, inv: dict) -> None:
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, inv["supplier_name"], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    title = "Avoir" if inv["kind"] == "credit_note" else "Facture"
    write_lines(pdf, [
        f"12 rue de l'Exemple, {inv['city']}",
        f"SIRET : {inv['supplier_siret']}",
        "",
        "Client : PME Démonstration SARL",
        "",
        f"{title} n° {inv['invoice_number']}",
        f"Date de facture : {fr_date(inv['invoice_date'])}",
        f"Échéance : {fr_date(inv['due_date'])}",
        "",
    ])
    write_lines(pdf, [
        f"{label} : {euros(Decimal(x['base']))} EUR HT"
        for label, x in zip(inv["_labels"], inv["vat_lines"], strict=True)
    ])
    write_lines(pdf, ["", f"Total HT : {euros(Decimal(inv['total_ht']))} EUR", *vat_rows(inv)])
    write_lines(pdf, [
        f"Total TVA : {euros(Decimal(inv['total_tva']))} EUR",
        f"Total TTC : {euros(Decimal(inv['total_ttc']))} EUR",
        "",
        f"IBAN : {spaced(inv['iban'])}",
    ])


def layout_table(pdf: FPDF, inv: dict) -> None:
    title = "AVOIR" if inv["kind"] == "credit_note" else "FACTURE"
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 10, inv["supplier_name"], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, f"{title} N° {inv['invoice_number']}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.cell(0, 6, f"Émise le : {fr_date(inv['invoice_date'])}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"À payer avant le : {fr_date(inv['due_date'])}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_fill_color(235, 235, 235)
    for header, width in (("Désignation", 90), ("Taux", 30), ("Base HT", 35), ("TVA", 35)):
        pdf.cell(width, 8, header, border=1, fill=True)
    pdf.ln()
    for label, x in zip(inv["_labels"], inv["vat_lines"], strict=True):
        pdf.cell(90, 8, label, border=1)
        pdf.cell(30, 8, f"{x['rate']} %", border=1)
        pdf.cell(35, 8, euros(Decimal(x["base"])), border=1, align="R")
        pdf.cell(35, 8, euros(Decimal(x["amount"])), border=1, align="R")
        pdf.ln()
    pdf.ln(4)
    write_lines(pdf, vat_rows(inv))
    write_lines(pdf, [
        f"Montant HT : {euros(Decimal(inv['total_ht']))} EUR",
        f"Montant TVA : {euros(Decimal(inv['total_tva']))} EUR",
        f"Net à payer : {euros(Decimal(inv['total_ttc']))} EUR",
        "",
        f"{inv['supplier_name']}, {inv['city']} - SIRET {spaced(inv['supplier_siret'], 3)}",
        f"IBAN {inv['iban']}",
    ])


def layout_two_columns(pdf: FPDF, inv: dict) -> None:
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, inv["supplier_name"], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=9)
    pdf.cell(0, 5, f"Société à {inv['city']}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    top = pdf.get_y()
    pdf.multi_cell(90, 5, f"Référence : {inv['invoice_number']}\n"
                          f"Date : {fr_date(inv['invoice_date'])}\n"
                          f"Paiement avant le {fr_date(inv['due_date'])}")
    pdf.set_xy(110, top)
    pdf.multi_cell(90, 5, f"SIRET : {inv['supplier_siret']}\nIBAN : {inv['iban']}")
    pdf.set_y(top + 25)
    write_lines(pdf, vat_rows(inv), 5)
    pdf.ln(2)
    write_lines(pdf, [
        f"Sous-total HT : {euros(Decimal(inv['total_ht']))}",
        f"TVA totale : {euros(Decimal(inv['total_tva']))}",
        f"Montant TTC : {euros(Decimal(inv['total_ttc']))}",
    ], 5)


def layout_free_text(pdf: FPDF, inv: dict) -> None:
    """A layout the rule baseline is not expected to read: labels are written as sentences."""
    pdf.set_font("Helvetica", "I", 12)
    pdf.cell(0, 8, inv["supplier_name"], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 6, (
        f"Bonjour, voici notre document {inv['invoice_number']} établi à {inv['city']} "
        f"le {fr_date(inv['invoice_date'])}. Il concerne {', '.join(inv['_labels']).lower()}. "
        f"Notre établissement est enregistré sous le numéro {inv['supplier_siret']}. "
        f"Hors taxes, cela représente {euros(Decimal(inv['total_ht']))} euros, auxquels s'ajoutent "
        f"{euros(Decimal(inv['total_tva']))} euros de taxes, soit "
        f"{euros(Decimal(inv['total_ttc']))} euros au total. "
        f"Merci de régler sous 30 jours, soit le {fr_date(inv['due_date'])}, "
        f"sur le compte {inv['iban']}."
    ))
    pdf.ln(3)
    write_lines(pdf, vat_rows(inv))


LAYOUTS = {
    "classic": layout_classic,
    "table": layout_table,
    "two_columns": layout_two_columns,
    "free_text": layout_free_text,
}


def scan(pdf_bytes: bytes, rng: random.Random) -> bytes:
    """Rasterise a page with a small rotation and blur, like a real office scanner."""
    page = pypdfium2.PdfDocument(pdf_bytes)[0]
    image = page.render(scale=200 / 72).to_pil().convert("L")
    image = image.rotate(rng.uniform(-0.8, 0.8), fillcolor=255, resample=Image.BICUBIC)
    image = image.filter(ImageFilter.GaussianBlur(0.5))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=70)
    buffer.seek(0)
    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.image(buffer, x=0, y=0, w=210, h=297)
    return bytes(pdf.output())


def generate(out_dir: Path, count: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    sirets = {name: luhn_siret(rng) for name, _ in [*SUPPLIERS, UNKNOWN_SUPPLIER]}
    (out_dir / "suppliers.json").write_text(
        json.dumps(
            [{"siret": sirets[name], "name": name} for name, _ in SUPPLIERS],
            indent=2, ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    anomalies = ["bad_total", "bad_total", "bad_siret", "bad_siret", "new_supplier",
                 "new_supplier", "duplicate", "duplicate"]
    regular = ["standard"] * (count - len(anomalies) - 10) + ["multi_vat"] * 6 + ["credit_note"] * 4
    kinds = regular + anomalies
    rng.shuffle(kinds)

    # A duplicate needs an earlier invoice to copy, so duplicates come last.
    kinds.sort(key=lambda kind: kind == "duplicate")

    manifest: list[dict] = []
    built: list[dict] = []
    for index, kind in enumerate(kinds, start=1):
        layout = rng.choice(list(LAYOUTS))
        scanned = rng.random() < 0.25
        if kind == "duplicate":
            # Same supplier and number as an earlier invoice, in a different file.
            source = rng.choice([inv for inv in built if inv["kind"] == "standard"])
            inv = {**source, "file": f"facture_{index:03d}.pdf", "kind": "duplicate"}
        else:
            inv = build_invoice(index, rng, sirets, kind)
        built.append(inv)
        pdf = new_pdf()
        LAYOUTS[layout](pdf, inv)
        data = bytes(pdf.output())
        if scanned:
            data = scan(data, rng)
        (out_dir / inv["file"]).write_bytes(data)
        truth = {k: v for k, v in inv.items() if not k.startswith("_") and k != "city"}
        truth.update(layout=layout, scanned=scanned, expected_status=_expected(kind))
        manifest.append(truth)
        (out_dir / inv["file"].replace(".pdf", ".json")).write_text(
            json.dumps(truth, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return manifest


def _expected(kind: str) -> str:
    if kind == "duplicate":
        return "duplicate"
    if kind in ("bad_total", "bad_siret", "new_supplier"):
        return "needs_review"
    return "approved"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("samples"))
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    manifest = generate(args.out, args.count, args.seed)
    print(f"{len(manifest)} factures factices écrites dans {args.out}")


if __name__ == "__main__":
    main()
