"""Preseason box scores of 2019-20 and 2026-27, which the licensed mirror lacks (#938, ADR-0133).

``python -m bil.data.preseason_gap_938 RAW BOX OUT`` reads three monthly files of the GitHub
repository ``AmeyaMprojects/nba-predictor``. It has no license; the maintainer approved private use
on 2026-12-25, so neither the files nor ``OUT`` may leave this machine. ``OUT/box.parquet`` has the
columns of the mirror's box table ``BOX``. Minutes are whole. Teams from outside the NBA are left out.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps

SOURCE = "https://github.com/AmeyaMprojects/nba-predictor"
FILES = {"2019-10": 2020, "2026-10": 2027}  # month -> the season's last year
FIELDS = {
    "player_id": "player_id", "player": "player_name", "field_goals_made": "fgm",
    "field_goals_attempted": "fga", "threes_made": "fg3m", "threes_attempted": "fg3a",
    "free_throws_made": "ftm", "free_throws_attempted": "fta", "offensive_rebounds": "oreb",
    "defensive_rebounds": "dreb", "assists": "ast", "steals": "stl", "blocks": "blk",
    "turnovers": "tov", "fouls": "pf", "points": "pts", "plus_minus": "plus_minus",
}  # fmt: skip
Row = dict[str, Any]


def read(path: Path) -> list[Row]:
    head, *rows = (json.loads(line) for line in path.read_text().splitlines())
    return [dict(zip(head["columns"], row, strict=True)) for row in rows]


def teams(rows: Sequence[Row], known: Mapping[tuple[str, int], int]) -> dict[str, int]:
    """Team ids by abbreviation, from the month's regular games that the mirror has too."""
    seen: dict[str, Counter[int]] = defaultdict(Counter)
    for row in rows:
        if team := known.get((row["game_id"], row["player_id"])):
            seen[row["team"]][team] += 1
    if any(len(found) != 1 for found in seen.values()) or len(seen) != 30:
        raise ValueError(f"the teams do not match one to one: {len(seen)}")
    return {name: next(iter(found)) for name, found in seen.items()}


def lines(rows: Sequence[Row], ids: Mapping[str, int], season_end: int) -> list[Row]:
    return [
        {
            "game_id": r["game_id"], "season_end": season_end, "team_id": ids[r["team"]],
            "played_ms": round((r["minutes"] or 0) * 60_000),
            **{ours: r[theirs] for ours, theirs in FIELDS.items()},
        }
        for r in rows
        if r["season_type"] == "preseason" and r["team"] in ids
    ]  # fmt: skip


def build(raw: Path, box: Path, out: Path) -> Row:
    with duckdb.connect() as db:
        known = {(g, p): t for g, p, t in db.execute(
            "SELECT game_id, player_id, team_id FROM read_parquet(?) WHERE game_id LIKE '002%'",
            [str(box)],
        ).fetchall()}  # fmt: skip
    made: list[Row] = []
    dates: dict[str, str] = {}
    for month, season_end in FILES.items():
        rows = read(raw / f"{month}.jsonl")
        made += lines(rows, teams(rows, known), season_end)
        dates |= {r["game_id"]: r["game_date"] for r in rows if r["season_type"] == "preseason"}
    out.mkdir(parents=True)
    schema = pq.read_schema(box)
    empty = dict.fromkeys(schema.names)
    pq.write_table(pa.Table.from_pylist([empty | r for r in made], schema=schema), out / "box.parquet", compression="zstd")  # noqa: E501  # fmt: skip
    games = sorted({r["game_id"] for r in made})
    pq.write_table(pa.table({"game_id": games, "game_date": [dates[g] for g in games]}), out / "game.parquet")  # noqa: E501  # fmt: skip
    manifest = {
        "source": SOURCE, "commit": (raw / "COMMIT").read_text().strip(), "license": None,
        "terms": "private use, approved by the maintainer on 2026-12-25 (ADR-0133)",
        "inputs": {f"{m}.jsonl": ps.sha256_file(raw / f"{m}.jsonl") for m in FILES} | {"box": ps.sha256_file(box)},
        "outputs": {n: ps.sha256_file(out / n) for n in ("box.parquet", "game.parquet")},
        "lines": len(made), "games": dict(Counter(g[3:5] for g in games)), "built_at": ps.utc_now(),
    }  # fmt: skip
    ps.write_json(out / "manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("raw", "box", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(json.dumps(build(a.raw, a.box, a.out), indent=1))


if __name__ == "__main__":
    main()
