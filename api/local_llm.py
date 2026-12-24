"""Extraction by an open-weight model on the user's own machine, served by Ollama.

No invoice leaves the building, and no key is needed, which is what makes it measurable in CI.
Same prompt and same schema as the Claude extractor, so that the two can be compared.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import ValidationError

from api.extractor import Extraction, ExtractionError, load_prompt
from api.schemas import LlmInvoice

NUMBER = r"^-?[0-9]+(\.[0-9]+)?$"


def output_schema() -> dict[str, Any]:
    """The common schema, with numbers held to their format: a small model writes "/20" for 20 %."""
    schema = LlmInvoice.model_json_schema()
    line = schema["$defs"]["LlmVatLine"]["properties"]
    amounts = [schema["properties"][name] for name in ("total_ht", "total_tva", "total_ttc")]
    for number in [*amounts, *line.values()]:
        number["pattern"] = NUMBER
    return schema


@dataclass
class OllamaExtractor:
    prompt_version: str = "v1"
    model: str = field(default_factory=lambda: os.environ.get("OLLAMA_MODEL", "qwen2.5:3b"))
    url: str = field(
        default_factory=lambda: os.environ.get("OLLAMA_URL", "http://localhost:11434")
    )
    client: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=600.0))

    def extract(self, text: str) -> Extraction:
        try:
            response = self.client.post(
                f"{self.url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    # the server only samples tokens that keep the output valid for this schema
                    "format": output_schema(),
                    "options": {"temperature": 0, "seed": 42, "num_ctx": 8192},
                    "messages": [
                        {"role": "system", "content": load_prompt(self.prompt_version)},
                        {"role": "user", "content": f"<facture>\n{text}\n</facture>"},
                    ],
                },
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise ExtractionError(f"erreur Ollama {error.response.status_code}") from error
        except httpx.TransportError as error:
            raise ExtractionError("Ollama injoignable") from error
        body = response.json()
        try:
            invoice = LlmInvoice.model_validate_json(body["message"]["content"]).to_extracted()
        except (ValidationError, ValueError) as error:
            raise ExtractionError(f"sortie invalide : {error}") from error
        return Extraction(
            invoice,
            self.prompt_version,
            self.model,
            body.get("prompt_eval_count", 0),
            body.get("eval_count", 0),
        )
