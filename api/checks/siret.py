"""Check 2: SIRET format, Luhn key, then existence through the public company search API."""

from __future__ import annotations

from typing import Protocol

import httpx

from api.schemas import CheckResult

SEARCH_URL = "https://recherche-entreprises.api.gouv.fr/search"
# La Poste secondary establishments use a digit sum instead of the Luhn key (INSEE).
LA_POSTE_SIREN = "356000000"


def luhn_is_valid(number: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(number)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def siret_format_error(siret: str | None) -> str | None:
    """Return why a SIRET is malformed, or None when its format and key are valid."""
    if not siret:
        return "SIRET absent"
    if len(siret) != 14 or not siret.isdigit():
        return f"SIRET mal formé : {len(siret)} caractères"
    valid = luhn_is_valid(siret)
    if siret.startswith(LA_POSTE_SIREN):
        valid = valid or sum(int(char) for char in siret) % 5 == 0
    return None if valid else "clé de Luhn invalide"


class SiretRegistry(Protocol):
    def exists(self, siret: str) -> bool | None:
        """True or False when known, None when the registry cannot answer."""


class HttpSiretRegistry:
    """Public API, with a cache so that one supplier is only looked up once."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(timeout=10.0)
        self.cache: dict[str, bool] = {}

    def exists(self, siret: str) -> bool | None:
        if siret in self.cache:
            return self.cache[siret]
        try:
            response = self.client.get(SEARCH_URL, params={"q": siret, "per_page": 1})
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        found = any(
            establishment.get("siret") == siret
            for company in response.json().get("results", [])
            for establishment in company.get("matching_etablissements", [])
        )
        self.cache[siret] = found
        return found


class StaticSiretRegistry:
    """Fixed list, for the fictitious samples: their SIRET numbers do not exist in reality."""

    def __init__(self, known: set[str]) -> None:
        self.known = known

    def exists(self, siret: str) -> bool | None:
        return siret in self.known


class FormatOnlyRegistry:
    """Skips the existence lookup. For demonstrations on invented SIRET numbers only."""

    def exists(self, siret: str) -> bool | None:
        return True


def check_siret(siret: str | None, registry: SiretRegistry) -> CheckResult:
    error = siret_format_error(siret)
    if error:
        return CheckResult(name="siret", passed=False, detail=error)
    assert siret is not None
    exists = registry.exists(siret)
    if exists is None:
        return CheckResult(name="siret", passed=False, detail="registre SIRET indisponible")
    if not exists:
        return CheckResult(name="siret", passed=False, detail=f"SIRET inconnu : {siret}")
    return CheckResult(name="siret", passed=True)
