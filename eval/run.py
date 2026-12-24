"""Field-by-field accuracy against the ground truth, plus automation rate, time and cost."""

from __future__ import annotations

import argparse
import json
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api.checks.siret import StaticSiretRegistry  # noqa: E402
from api.extractor import Extraction, build_extractor  # noqa: E402
from api.pdf_text import ocr_available  # noqa: E402
from api.pipeline import Pipeline  # noqa: E402
from api.store import InMemoryStore  # noqa: E402

FIELDS = (
    "supplier_name", "supplier_siret", "invoice_number", "invoice_date", "due_date",
    "total_ht", "total_tva", "total_ttc", "iban",
)


def same(field: str, predicted: object, expected: object) -> bool:
    if predicted is None or expected is None:
        return predicted == expected
    if field.startswith("total_"):
        try:
            return Decimal(str(predicted)) == Decimal(str(expected))
        except InvalidOperation:
            return False
    return str(predicted).strip().lower() == str(expected).strip().lower()


class Metered:
    """Wraps an extractor to total its token usage and cost."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.cost = 0.0
        self.calls = 0

    def extract(self, text: str) -> Extraction:
        extraction = self.inner.extract(text)
        self.cost += extraction.cost_usd
        self.calls += 1
        return extraction


def evaluate(samples: Path, extractor_name: str, threshold: float) -> dict:
    truth_files = sorted(samples.glob("facture_*.json"))
    truths = [json.loads(path.read_text(encoding="utf-8")) for path in truth_files]
    suppliers = json.loads((samples / "suppliers.json").read_text(encoding="utf-8"))

    use_ocr = ocr_available()
    skipped = [t["file"] for t in truths if t["scanned"] and not use_ocr]
    truths = [t for t in truths if t["file"] not in skipped]

    store = InMemoryStore()
    for supplier in suppliers:
        store.add_supplier(supplier["siret"], supplier["name"])
    known = {s["siret"] for s in suppliers} | {
        t["supplier_siret"] for t in truths if t["kind"] == "new_supplier"
    }
    extractor = Metered(build_extractor(extractor_name))
    pipeline = Pipeline(store, extractor, StaticSiretRegistry(known), threshold)

    hits = dict.fromkeys(FIELDS, 0)
    extracted = 0
    status_hits = 0
    automated = 0
    automated_correctly = 0
    false_approvals: list[str] = []
    wrong_iban_approvals: list[str] = []
    durations = []
    rows = []
    for truth in truths:
        start = time.perf_counter()
        result = pipeline.process((samples / truth["file"]).read_bytes())
        durations.append(time.perf_counter() - start)
        field_hits = {}
        if result.invoice:
            extracted += 1
            data = result.invoice.model_dump(mode="json")
            for field in FIELDS:
                field_hits[field] = same(field, data.get(field), truth.get(field))
                hits[field] += field_hits[field]
        status = result.status.value
        correct = status == truth["expected_status"]
        status_hits += correct
        automated += status == "approved"
        automated_correctly += status == "approved" and truth["expected_status"] == "approved"
        if status == "approved" and truth["expected_status"] != "approved":
            false_approvals.append(truth["file"])
        if status == "approved" and not field_hits["iban"]:
            wrong_iban_approvals.append(truth["file"])
        rows.append({"file": truth["file"], "kind": truth["kind"], "layout": truth["layout"],
                     "scanned": truth["scanned"], "expected": truth["expected_status"],
                     "status": status, "reasons": result.review_reasons,
                     "wrong_fields": [f for f, hit in field_hits.items() if not hit]})

    n = len(truths)
    expected_auto = sum(t["expected_status"] == "approved" for t in truths)
    return {
        "extractor": extractor_name,
        "model": getattr(extractor.inner, "model", None),
        "invoices": n,
        "scanned_included": sum(t["scanned"] for t in truths),
        "scanned_skipped_no_tesseract": len(skipped),
        "extraction_success_rate": extracted / n,
        "field_accuracy_all_invoices": {f: hits[f] / n for f in FIELDS},
        "field_accuracy_when_extracted": sum(hits.values()) / max(extracted * len(FIELDS), 1),
        "correct_routing_rate": status_hits / n,
        "straight_through_rate": automated / n,
        "straight_through_of_clean_invoices": automated_correctly / expected_auto,
        "false_approvals": false_approvals,
        "wrong_iban_approvals": wrong_iban_approvals,
        "mean_seconds_per_invoice": sum(durations) / n,
        "llm_cost_usd_per_invoice": extractor.cost / max(extractor.calls, 1),
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=ROOT / "samples")
    parser.add_argument("--extractor", default="rules", choices=("rules", "llm", "ollama"))
    parser.add_argument("--threshold", type=float, default=0.75)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = evaluate(args.samples, args.extractor, args.threshold)
    out = args.out or ROOT / "eval" / f"results_{args.extractor}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    summary = {k: v for k, v in report.items() if k != "rows"}
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
