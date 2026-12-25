"""Preseason box scores of 2019-20 and 2026-27, which the licensed mirror lacks (#938, ADR-0133).

``python -m bil.data.preseason_gap_938 RAW BOX OUT`` reads the preseason rows of two monthly files of the GitHub
repository ``AmeyaMprojects/nba-predictor``. It has no license; the maintainer approved private use
on 2026-12-25, so neither the files nor ``OUT`` may leave this machine. ``OUT/box.parquet`` has the
columns of the mirror's box table ``BOX``. Minutes are whole. Teams from outside the NBA are left out:
``TEAM_IDS`` names the thirty, so no regular-season row is used.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps
from bil.data.espn_box_crosswalk import NBA_TEAM_IDS

SOURCE = "https://github.com/AmeyaMprojects/nba-predictor"
FILES = {"2019-10": 2020, "2026-10": 2027}  # month -> the season's last year
FIELDS = {
    "player_id": "player_id", "player": "player_name", "field_goals_made": "fgm",
    "field_goals_attempted": "fga", "threes_made": "fg3m", "threes_attempted": "fg3a",
    "free_throws_made": "ftm", "free_throws_attempted": "fta", "offensive_rebounds": "oreb",
    "defensive_rebounds": "dreb", "assists": "ast", "steals": "stl", "blocks": "blk",
    "turnovers": "tov", "fouls": "pf", "points": "pts", "plus_minus": "plus_minus",
}  # fmt: skip
TEAM_IDS = {name: int(team) for name, team in NBA_TEAM_IDS.items()}
Row = dict[str, Any]


def read(path: Path) -> list[Row]:
    head, *rows = (json.loads(line) for line in path.read_text().splitlines())
    return [dict(zip(head["columns"], row, strict=True)) for row in rows]


def lines(rows: Sequence[Row], season_end: int) -> list[Row]:
    made = [
        {
            "game_id": r["game_id"], "season_end": season_end, "team_id": TEAM_IDS[r["team"]],
            "played_ms": round((r["minutes"] or 0) * 60_000),
            **{ours: r[theirs] for ours, theirs in FIELDS.items()},
        }
        for r in rows
        if r["team"] in TEAM_IDS
    ]  # fmt: skip
    if {r["team_id"] for r in made} != set(TEAM_IDS.values()):
        raise ValueError(f"{season_end}: not all thirty teams are there")
    if len({(r["game_id"], r["player_id"]) for r in made}) != len(made):
        raise ValueError(f"{season_end}: a player has two lines in a game")
    if any(r["game_id"][:5] != f"001{(season_end - 1) % 100:02d}" for r in made):
        raise ValueError(f"{season_end}: not a preseason game of this season")
    return made


def build(raw: Path, box: Path, out: Path) -> Row:
    sums = (x.split() for x in (raw / "SHA256SUMS").read_text().splitlines())
    listed = {name: digest for digest, name in sums}
    for month in FILES:
        if ps.sha256_file(raw / f"{month}.jsonl") != listed[f"{month}.jsonl"]:
            raise ValueError(f"{month}.jsonl is not the approved file")
    made: list[Row] = []
    dates: dict[str, str] = {}
    for month, season_end in FILES.items():
        rows = [r for r in read(raw / f"{month}.jsonl") if r["season_type"] == "preseason"]
        made += lines(rows, season_end)
        dates |= {r["game_id"]: r["game_date"] for r in rows}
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
