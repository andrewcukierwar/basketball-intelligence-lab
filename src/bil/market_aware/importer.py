"""Closing spreads from the one approved file, for finished games only (#785, ADR-0093).

``pin`` copies the approved bytes into this package's own store and refuses any other file.
``load_lines`` reads the event, spread and quote time, nothing else in the file.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import duckdb

from bil.market_aware.contract import CLOSING, ContractError, Line, _write_once

SOURCE_ID = "oddsapi_consensus"
SOURCE_SHA256 = "b58911bf54af2cff9f33b214787cf90a8e8545ebe4b807e11569e178f542ede7"
STORE = Path("raw/external/market-aware")


def pin(source: Path, data: Path) -> Path:
    """Copy the approved file, read-only, and record when this store received it."""
    payload = source.read_bytes()
    if sha256(payload).hexdigest() != SOURCE_SHA256:
        raise ContractError("not the approved closing-spread file")
    path = data / STORE / f"{SOURCE_SHA256}.parquet"
    received = datetime.now(UTC).isoformat()
    _write_once(path, payload)
    record = {"source_id": SOURCE_ID, "sha256": SOURCE_SHA256, "received_at": received}
    _write_once(path.with_suffix(".json"), json.dumps(record, sort_keys=True).encode())
    return path


def load_lines(data: Path, events: Mapping[str, str]) -> tuple[list[Line], dict[str, int]]:
    """Lines for the given ESPN events, as game ids, with counted exclusions.

    ``events`` maps an ESPN event to a game. It is built from the played date and teams, so a
    quote for a postponed event has no game and is dropped.
    """
    path = data / STORE / f"{SOURCE_SHA256}.parquet"
    if sha256(path.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise ContractError("stored closing-spread file changed")
    received = datetime.fromisoformat(json.loads(path.with_suffix(".json").read_text())["received_at"])  # noqa: E501  # fmt: skip
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT CAST(game_id AS VARCHAR), home_point, snapshot, match_method "
            "FROM read_parquet(?) ORDER BY 1, 3",
            [str(path)],
        ).fetchall()
    return parse_rows(rows, events, received)


def parse_rows(
    rows: list[tuple[str, float | None, str | None, str]],
    events: Mapping[str, str],
    received: datetime,
) -> tuple[list[Line], dict[str, int]]:
    out, dropped = [], Counter[str]()
    for event, home_point, snapshot, method in rows:
        if event not in events:
            dropped["other_event"] += 1
        elif method != "exact":
            dropped["not_an_exact_match"] += 1
        elif home_point is None:
            dropped["no_spread"] += 1
        else:
            quoted = datetime.fromisoformat(snapshot.replace("Z", "+00:00")) if snapshot else None
            out.append(
                Line(
                    events[event], float(home_point), SOURCE_ID, CLOSING, quoted, received,
                    SOURCE_SHA256,
                )
            )  # fmt: skip
    return out, dict(dropped)
