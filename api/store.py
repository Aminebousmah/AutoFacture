"""Persistence. PostgreSQL in production, in memory for tests and the evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row

from api.schemas import ExtractedInvoice, InvoiceStatus

# Nobody has vouched for what was read on these: a wrong or missing field may hide a double
PENDING = (InvoiceStatus.FAILED, InvoiceStatus.NEEDS_REVIEW)


@dataclass
class StoredInvoice:
    invoice_id: str
    file_hash: str
    status: InvoiceStatus
    invoice: ExtractedInvoice | None
    prompt_version: str
    model: str


class Store(Protocol):
    def find_by_hash(self, file_hash: str) -> str | None: ...
    def find_by_number(self, supplier_key: str, number: str) -> str | None: ...
    def is_known_supplier(self, siret: str) -> bool: ...
    def add_supplier(self, siret: str, name: str) -> None: ...
    def save(self, stored: StoredInvoice, supplier_key: str, number: str) -> None: ...
    def get(self, invoice_id: str) -> StoredInvoice | None: ...
    def save_text(self, invoice_id: str, body: str, embedding: list[float]) -> None: ...
    def closest_pending(self, embedding: list[float], limit: int) -> list[tuple[str, str]]: ...
    def log_event(
        self, invoice_id: str, event: str, actor: str = "system", detail: dict | None = None
    ) -> None: ...
    def events(self, invoice_id: str) -> list[dict[str, Any]]: ...


@dataclass
class InMemoryStore:
    suppliers: dict[str, str] = field(default_factory=dict)
    invoices: dict[str, StoredInvoice] = field(default_factory=dict)
    hashes: dict[str, str] = field(default_factory=dict)
    numbers: dict[tuple[str, str], str] = field(default_factory=dict)
    event_log: list[dict[str, Any]] = field(default_factory=list)
    texts: dict[str, tuple[str, list[float]]] = field(default_factory=dict)

    def find_by_hash(self, file_hash: str) -> str | None:
        return self.hashes.get(file_hash)

    def find_by_number(self, supplier_key: str, number: str) -> str | None:
        return self.numbers.get((supplier_key, number))

    def is_known_supplier(self, siret: str) -> bool:
        return siret in self.suppliers

    def add_supplier(self, siret: str, name: str) -> None:
        self.suppliers[siret] = name

    def save(self, stored: StoredInvoice, supplier_key: str, number: str) -> None:
        self.invoices[stored.invoice_id] = stored
        self.hashes[stored.file_hash] = stored.invoice_id
        if number:
            self.numbers.setdefault((supplier_key, number), stored.invoice_id)

    def get(self, invoice_id: str) -> StoredInvoice | None:
        return self.invoices.get(invoice_id)

    def save_text(self, invoice_id: str, body: str, embedding: list[float]) -> None:
        self.texts[invoice_id] = (body, embedding)

    def closest_pending(self, embedding: list[float], limit: int) -> list[tuple[str, str]]:
        def similarity(item: tuple[str, tuple[str, list[float]]]) -> float:
            return sum(a * b for a, b in zip(embedding, item[1][1], strict=True))

        pending = [
            (key, value)
            for key, value in self.texts.items()
            if self.invoices[key].status in PENDING
        ]
        ranked = sorted(pending, key=similarity, reverse=True)
        return [(key, body) for key, (body, _) in ranked[:limit]]

    def log_event(
        self, invoice_id: str, event: str, actor: str = "system", detail: dict | None = None
    ) -> None:
        self.event_log.append(
            {
                "invoice_id": invoice_id,
                "event": event,
                "actor": actor,
                "detail": detail or {},
                "at": datetime.now(UTC),
            }
        )

    def events(self, invoice_id: str) -> list[dict[str, Any]]:
        return [row for row in self.event_log if row["invoice_id"] == invoice_id]


class PostgresStore:
    def __init__(self, dsn: str) -> None:
        self.connection = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)

    def find_by_hash(self, file_hash: str) -> str | None:
        row = self.connection.execute(
            "select invoice_id from invoices where file_hash = %s", (file_hash,)
        ).fetchone()
        return row["invoice_id"] if row else None

    def find_by_number(self, supplier_key: str, number: str) -> str | None:
        row = self.connection.execute(
            "select invoice_id from invoices where supplier_key = %s and number_key = %s "
            "order by created_at limit 1",
            (supplier_key, number),
        ).fetchone()
        return row["invoice_id"] if row else None

    def is_known_supplier(self, siret: str) -> bool:
        row = self.connection.execute(
            "select 1 from suppliers where siret = %s", (siret,)
        ).fetchone()
        return row is not None

    def add_supplier(self, siret: str, name: str) -> None:
        self.connection.execute(
            "insert into suppliers (siret, name) values (%s, %s) on conflict (siret) do nothing",
            (siret, name),
        )

    def save(self, stored: StoredInvoice, supplier_key: str, number: str) -> None:
        payload = stored.invoice.model_dump_json() if stored.invoice else None
        self.connection.execute(
            """
            insert into invoices
                (invoice_id, file_hash, status, payload, prompt_version, model,
                 supplier_key, number_key)
            values (%s, %s, %s, %s, %s, %s, %s, %s)
            on conflict (invoice_id) do update set
                status = excluded.status,
                payload = excluded.payload,
                prompt_version = excluded.prompt_version,
                model = excluded.model,
                supplier_key = excluded.supplier_key,
                number_key = excluded.number_key,
                updated_at = now()
            """,
            (
                stored.invoice_id, stored.file_hash, stored.status.value, payload,
                stored.prompt_version, stored.model, supplier_key, number,
            ),
        )

    def get(self, invoice_id: str) -> StoredInvoice | None:
        row = self.connection.execute(
            "select * from invoices where invoice_id = %s", (invoice_id,)
        ).fetchone()
        if not row:
            return None
        payload = row["payload"]
        return StoredInvoice(
            row["invoice_id"], row["file_hash"], InvoiceStatus(row["status"]),
            ExtractedInvoice.model_validate(payload) if payload else None,
            row["prompt_version"], row["model"],
        )

    def save_text(self, invoice_id: str, body: str, embedding: list[float]) -> None:
        self.connection.execute(
            "insert into invoice_texts (invoice_id, body, embedding) values (%s, %s, %s::vector) "
            "on conflict (invoice_id) do nothing",
            (invoice_id, body, json.dumps(embedding)),
        )

    def closest_pending(self, embedding: list[float], limit: int) -> list[tuple[str, str]]:
        rows = self.connection.execute(
            # Filter first, then rank them all: an approximate index would rank first, and could
            # drop the one document that matters
            "with pending as materialized ("
            "  select t.invoice_id, t.body, t.embedding from invoice_texts t"
            "  join invoices i using (invoice_id) where i.status = any(%s)"
            ") select invoice_id, body from pending order by embedding <=> %s::vector limit %s",
            ([status.value for status in PENDING], json.dumps(embedding), limit),
        ).fetchall()
        return [(row["invoice_id"], row["body"]) for row in rows]

    def log_event(
        self, invoice_id: str, event: str, actor: str = "system", detail: dict | None = None
    ) -> None:
        self.connection.execute(
            "insert into invoice_events (invoice_id, event, actor, detail) values (%s, %s, %s, %s)",
            (invoice_id, event, actor, json.dumps(detail or {}, default=str)),
        )

    def events(self, invoice_id: str) -> list[dict[str, Any]]:
        return self.connection.execute(
            "select invoice_id, event, actor, detail, at from invoice_events "
            "where invoice_id = %s order by id",
            (invoice_id,),
        ).fetchall()
