"""Send the sample invoices to a running service, as n8n would, and check where each one lands.

    API_URL=http://localhost:8000 API_TOKEN=... python tests/check_service.py

Meant for an empty database with db/seed_demo.sql, the rule extractor and Tesseract.
"""

import json
import os
from pathlib import Path

import httpx

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def main() -> None:
    headers = {"X-Api-Token": os.environ.get("API_TOKEN", "")}
    client = httpx.Client(
        base_url=os.environ.get("API_URL", "http://localhost:8000"), headers=headers, timeout=120
    )
    if headers["X-Api-Token"]:
        refused = httpx.post(f"{client.base_url}/extract", files={"file": b"%PDF"})
        assert refused.status_code == 401, "the service answers without the token"

    statuses, wrongly_approved = {}, []
    for path in sorted(SAMPLES.glob("facture_*.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        content = (SAMPLES / truth["file"]).read_bytes()
        response = client.post("/extract", files={"file": (truth["file"], content)})
        response.raise_for_status()
        statuses[path.stem] = response.json()["status"]
        if statuses[path.stem] == "approved" and truth["expected_status"] != "approved":
            wrongly_approved.append(path.stem)
        again = client.post("/extract", files={"file": (truth["file"], content)}).json()
        assert again["already_processed"], f"{path.stem} was processed twice"

    print(json.dumps(statuses, indent=1))
    assert not wrongly_approved, wrongly_approved
    # The copy of facture_021, a scan the rules cannot read
    assert statuses["facture_021"] == "failed"
    assert statuses["facture_040"] == "duplicate"
    assert sum(status == "approved" for status in statuses.values()) >= 20


if __name__ == "__main__":
    main()
