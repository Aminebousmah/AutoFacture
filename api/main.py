"""HTTP service called by the n8n workflow."""

from __future__ import annotations

import logging
import os
import secrets
from functools import lru_cache
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile

from api.checks.siret import FormatOnlyRegistry, HttpSiretRegistry
from api.extractor import build_extractor
from api.masking import IbanMaskingFilter
from api.notify import review_buttons
from api.pipeline import Pipeline
from api.schemas import InvoiceStatus, ProcessResult, ValidateRequest
from api.store import InMemoryStore, PostgresStore, Store

logging.getLogger().addFilter(IbanMaskingFilter())
logger = logging.getLogger("autofacture")
app = FastAPI(title="AutoFacture", version="0.1.0")
MAX_PDF_BYTES = 20 * 1024 * 1024


@lru_cache(maxsize=1)
def get_pipeline() -> Pipeline:
    dsn = os.environ.get("DATABASE_URL")
    store: Store = PostgresStore(dsn) if dsn else InMemoryStore()
    # "format" only checks the key: for the fictitious samples, whose SIRET do not exist.
    online = os.environ.get("SIRET_CHECK", "online") == "online"
    registry = HttpSiretRegistry() if online else FormatOnlyRegistry()
    return Pipeline(store, build_extractor(), registry)


def require_token(x_api_token: str | None = Header(default=None)) -> None:
    expected = os.environ.get("API_TOKEN")
    if expected and not (x_api_token and secrets.compare_digest(x_api_token, expected)):
        raise HTTPException(401, "jeton API invalide")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _with_buttons(result: ProcessResult) -> dict[str, Any]:
    body = result.model_dump(mode="json")
    if result.status in (InvoiceStatus.NEEDS_REVIEW, InvoiceStatus.FAILED, InvoiceStatus.DUPLICATE):
        body["review_buttons"] = review_buttons(result.invoice_id)
    return body


@app.post("/extract", dependencies=[Depends(require_token)])
async def extract(
    file: UploadFile = File(...), pipeline: Pipeline = Depends(get_pipeline)
) -> dict[str, Any]:
    pdf_bytes = await file.read()
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise HTTPException(413, "fichier trop volumineux")
    if not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(415, "le fichier n'est pas un PDF")
    result = pipeline.process(pdf_bytes)
    logger.info("facture %s : %s", result.invoice_id, result.status.value)
    return _with_buttons(result)


@app.post("/validate", dependencies=[Depends(require_token)])
def validate(
    request: ValidateRequest, pipeline: Pipeline = Depends(get_pipeline)
) -> dict[str, Any]:
    try:
        result = pipeline.validate(request)
    except KeyError as error:
        raise HTTPException(404, "facture inconnue") from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    logger.info(
        "facture %s : %s par %s", result.invoice_id, result.status.value, request.actor
    )
    return _with_buttons(result)


@app.get("/invoices/{invoice_id}/events", dependencies=[Depends(require_token)])
def events(invoice_id: str, pipeline: Pipeline = Depends(get_pipeline)) -> list[dict[str, Any]]:
    return pipeline.store.events(invoice_id)
