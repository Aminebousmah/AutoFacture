from decimal import Decimal

import httpx
import pytest

from api.checks.amounts import check_amounts
from api.checks.duplicates import check_duplicate, normalise_number
from api.checks.siret import (
    SEARCH_URL,
    HttpSiretRegistry,
    StaticSiretRegistry,
    check_siret,
    luhn_is_valid,
    siret_format_error,
)
from api.checks.suppliers import check_supplier
from api.schemas import InvoiceStatus, VatLine
from api.store import StoredInvoice
from tests.conftest import VALID_SIRET


class TestAmounts:
    def test_consistent_invoice_passes(self, invoice):
        assert check_amounts(invoice).passed

    def test_one_cent_rounding_is_tolerated(self, invoice):
        invoice.total_ttc = Decimal("120.01")
        assert check_amounts(invoice).passed

    def test_two_cents_gap_fails(self, invoice):
        invoice.total_ttc = Decimal("120.02")
        result = check_amounts(invoice)
        assert not result.passed
        assert "120.02" in result.detail

    def test_vat_lines_must_add_up_to_total(self, invoice):
        invoice.vat_lines = [
            VatLine(rate=Decimal("20"), base=Decimal("50"), amount=Decimal("10.00")),
            VatLine(rate=Decimal("10"), base=Decimal("50"), amount=Decimal("5.00")),
        ]
        assert not check_amounts(invoice).passed

    def test_multi_vat_passes(self, invoice):
        invoice.vat_lines = [
            VatLine(rate=Decimal("20"), base=Decimal("50"), amount=Decimal("15.00")),
            VatLine(rate=Decimal("10"), base=Decimal("50"), amount=Decimal("5.00")),
        ]
        assert check_amounts(invoice).passed

    def test_credit_note_with_negative_amounts_passes(self, invoice):
        invoice.total_ht = Decimal("-100.00")
        invoice.total_tva = Decimal("-20.00")
        invoice.total_ttc = Decimal("-120.00")
        invoice.vat_lines = [
            VatLine(rate=Decimal("20"), base=Decimal("-100"), amount=Decimal("-20.00"))
        ]
        assert check_amounts(invoice).passed

    def test_missing_vat_lines_fails(self, invoice):
        invoice.vat_lines = []
        assert not check_amounts(invoice).passed


class TestSiret:
    def test_luhn_on_a_known_value(self):
        assert luhn_is_valid(VALID_SIRET)
        assert not luhn_is_valid("73282932000075")

    @pytest.mark.parametrize(
        ("siret", "message"),
        [
            (None, "absent"),
            ("123", "mal formé"),
            ("7328293200007A", "mal formé"),
            ("73282932000075", "Luhn"),
        ],
    )
    def test_format_errors(self, siret, message):
        assert message in siret_format_error(siret)

    def test_la_poste_uses_its_own_key_rule(self):
        assert siret_format_error("35600000000048") is None
        assert siret_format_error("35600000049837") is None

    def test_existing_siret_passes(self):
        assert check_siret(VALID_SIRET, StaticSiretRegistry({VALID_SIRET})).passed

    def test_unknown_siret_fails(self):
        assert not check_siret(VALID_SIRET, StaticSiretRegistry(set())).passed

    def _registry(self, handler) -> HttpSiretRegistry:
        return HttpSiretRegistry(httpx.Client(transport=httpx.MockTransport(handler)))

    def test_http_registry_reads_matching_establishments(self):
        def handler(request: httpx.Request) -> httpx.Response:
            assert str(request.url).startswith(SEARCH_URL)
            body = {"results": [{"matching_etablissements": [{"siret": VALID_SIRET}]}]}
            return httpx.Response(200, json=body)

        assert self._registry(handler).exists(VALID_SIRET) is True

    def test_http_registry_caches_answers(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, json={"results": []})

        registry = self._registry(handler)
        assert registry.exists(VALID_SIRET) is False
        assert registry.exists(VALID_SIRET) is False
        assert len(calls) == 1

    def test_registry_outage_sends_to_review_instead_of_guessing(self):
        registry = self._registry(lambda request: httpx.Response(503))
        result = check_siret(VALID_SIRET, registry)
        assert not result.passed
        assert "indisponible" in result.detail
        assert registry.cache == {}


class TestDuplicates:
    def _save(self, store, invoice, file_hash="a" * 64, invoice_id="first"):
        store.save(
            StoredInvoice(invoice_id, file_hash, InvoiceStatus.APPROVED, invoice, "v1", "m"),
            invoice.supplier_siret,
            normalise_number(invoice.invoice_number),
        )

    def test_new_invoice_passes(self, store, invoice):
        assert check_duplicate(invoice, "b" * 64, store).passed

    def test_same_file_is_a_duplicate(self, store, invoice):
        self._save(store, invoice)
        assert not check_duplicate(invoice, "a" * 64, store).passed

    def test_same_supplier_and_number_is_a_duplicate(self, store, invoice):
        self._save(store, invoice)
        assert not check_duplicate(invoice, "b" * 64, store).passed

    def test_number_formatting_does_not_hide_a_duplicate(self, store, invoice):
        self._save(store, invoice)
        invoice.invoice_number = "fa 2025/1001"
        assert not check_duplicate(invoice, "b" * 64, store).passed

    def test_same_number_from_another_supplier_passes(self, store, invoice):
        self._save(store, invoice)
        invoice.supplier_siret = "55208131766522"
        assert check_duplicate(invoice, "b" * 64, store).passed

    def test_an_invoice_is_not_its_own_duplicate(self, store, invoice):
        self._save(store, invoice)
        assert check_duplicate(invoice, "a" * 64, store, current_id="first").passed


class TestSuppliers:
    def test_known_supplier_passes(self, store, invoice):
        store.add_supplier(VALID_SIRET, "Papeterie du Vieux Port")
        assert check_supplier(invoice, store).passed

    def test_new_supplier_goes_to_review(self, store, invoice):
        assert not check_supplier(invoice, store).passed

    def test_missing_siret_goes_to_review(self, store, invoice):
        invoice.supplier_siret = None
        assert not check_supplier(invoice, store).passed
