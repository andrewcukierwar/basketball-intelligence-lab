"""Evaluation-only opening and closing lines for the live season (#861).

The #671 sources end with 2025-26. For 2026-27 the only open copy with every game is
llimllib/nba_data's ``betting_lines``: ESPN's DraftKings open and close. The 2026-12-16 maintainer
decision admits that source as gap fill, for private evaluation, and the same limits apply here.

No model, feature or season-extension code may import this module or read its files.
``tests/test_market_eval_lineage.py`` enforces that. Coverage reports hold counts, never prices.
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from collections.abc import Collection
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_sources import utc_now

URL = "https://basketball-data.billmill.org/nba/espn/betting_lines/season={end}/data.parquet"
DRAFTKINGS = "100"
FIELDS = ("spread", "total", "home_moneyline", "away_moneyline")


def capture(folder: Path, end: int) -> dict[str, Any]:
    """Save the season's file unchanged in a new folder, with its hash and clock."""
    folder.mkdir(parents=True)
    request = urllib.request.Request(  # noqa: S310 - fixed https host above
        URL.format(end=end), headers={"User-Agent": "python-urllib"}
    )
    with urllib.request.urlopen(request, timeout=120) as reply:  # noqa: S310
        body, modified = reply.read(), reply.headers.get("Last-Modified")
    if body[:4] != b"PAR1":
        raise ValueError("the line file is not parquet")
    (folder / "betting_lines.parquet").write_bytes(body)
    receipt = {
        "url": URL.format(end=end),
        "sha256": sha256(body).hexdigest(),
        "size_bytes": len(body),
        "last_modified": modified,
        "retrieved_at": utc_now(),
        "use": "private evaluation only; never a model input; no redistribution",
    }
    (folder / "capture.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def lines(folder: Path) -> dict[str, dict[str, dict[str, float | None]]]:
    """``game_id -> open/close -> field``. ``spread`` is the home line, negative for a favourite."""
    file = folder / "betting_lines.parquet"
    receipt = json.loads((folder / "capture.json").read_text())
    if sha256(file.read_bytes()).hexdigest() != receipt["sha256"]:
        raise ValueError("the line file changed after it was captured")
    columns = [f"{phase}_{f}" for phase in ("open", "close") for f in FIELDS]
    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT game_id, {', '.join(columns)} FROM read_parquet(?) WHERE provider_id = ?",
            [str(file), DRAFTKINGS],
        ).fetchall()
    out: dict[str, dict[str, dict[str, float | None]]] = {}
    for game, *values in rows:
        if game in out:
            raise ValueError(f"two DraftKings rows for game {game}")
        numbers = [float(v) if v is not None and isfinite(v) else None for v in values]
        out[game] = {
            "open": dict(zip(FIELDS, numbers[:4], strict=True)),
            "close": dict(zip(FIELDS, numbers[4:], strict=True)),
        }
    return out


def coverage(held: dict[str, dict[str, dict[str, Any]]], games: Collection[str]) -> dict[str, Any]:
    """How many games have each number, and whether the spread and moneyline name one favourite."""
    counts = {
        f"{phase}_{field}": sum(
            held.get(g, {}).get(phase, {}).get(field) is not None for g in games
        )
        for phase in ("open", "close")
        for field in FIELDS
    }
    agree = disagree = 0
    for game in games:
        line = held.get(game, {}).get("close", {})
        spread, home, away = (line.get(k) for k in ("spread", "home_moneyline", "away_moneyline"))
        if spread is None or home is None or away is None or spread == 0 or home == away:
            continue
        if (spread < 0) == (home < away):
            agree += 1
        else:
            disagree += 1
    return {
        "games": len(games),
        "with_a_line": sum(g in held for g in games),
        "counts": counts,
        "closing_favourite_agrees": agree,
        "closing_favourite_disagrees": disagree,
        "lines_for_other_games": len(held.keys() - set(games)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--season-end", type=int, required=True)
    parser.add_argument("--team-logs", type=Path, required=True, help="names the games to cover")
    args = parser.parse_args()
    if not args.folder.exists():
        capture(args.folder, args.season_end)
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT DISTINCT game_id FROM read_parquet(?)", [str(args.team_logs)]
        ).fetchall()
    print(json.dumps(coverage(lines(args.folder), {g for (g,) in rows}), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
