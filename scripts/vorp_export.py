"""Opt-in VORP.app NBA research export. Requires an active, appropriate subscription.

Never invoked by the model. No account, website session or trial data access.
The API key is sent only to the documented HTTPS origin; do not follow redirects.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from http.client import HTTPSConnection
from pathlib import Path

HOST = "api.vorp.app"
BASE = "/api/v1/nba/"


def get(path: str) -> bytes:
    conn = HTTPSConnection(HOST, timeout=60)
    try:
        conn.request("GET", BASE + path, headers={"X-API-Key": os.environ["VORP_API_KEY"]})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{path}: HTTP {response.status}; stopped without retry")
        return response.read()
    finally:
        conn.close()


def export(out: Path, interval: float, fetch=get) -> None:
    out.mkdir(parents=True, exist_ok=False, mode=0o700)

    def save(path: str) -> dict:
        raw = fetch(path)
        obj = json.loads(raw)
        if not isinstance(obj, dict) or "error" in obj:
            raise ValueError(f"invalid response: {path}")
        file = path.replace("/", "-") + ".json"
        (out / file).write_bytes(raw)
        with (out / "receipts.jsonl").open("a") as log:
            log.write(
                json.dumps(
                    {
                        "path": path,
                        "file": file,
                        "fetched": datetime.now(UTC).isoformat(),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                    }
                )
                + "\n"
            )
        return obj

    catalog = save("seasons")["seasons"]
    resources = ["quality"]
    for record in catalog:
        season = int(record["season"])
        for kind in ("players", "draft"):
            if record.get(kind):
                resources.append(f"seasons/{season}/{kind}")
    if not any(path.endswith("/players") for path in resources):
        raise ValueError("no player releases advertised; inspect private catalog")
    for resource in dict.fromkeys(resources):
        time.sleep(interval)
        save(resource)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--authorized",
        action="store_true",
        required=True,
        help="confirm active plan and permission",
    )
    p.add_argument(
        "--interval",
        type=float,
        required=True,
        help="seconds between calls; respect your plan limits",
    )
    args = p.parse_args()
    if not 1 <= args.interval <= 86400:
        p.error("provide a delay in seconds from 1 to 86400")
    if not os.environ.get("VORP_API_KEY"):
        p.error("configure VORP_API_KEY locally; do not share it")
    out = Path("data/raw/external/vorp") / datetime.now(UTC).strftime("api-%Y%m%dT%H%M%SZ")
    export(out, args.interval)
    print("Private export:", out)


if __name__ == "__main__":
    main()
