"""Manually record the first pre-tip paired margins. Local experiment, not a live job.

Read only the trusted runner tree and its own matching private v3 rating night.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import duckdb

from bil.evaluation import readable_975, readable_977
from bil.evaluation.pressure_974 import SIZES
from bil.evaluation.sub13_development import digest, private_output
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game
from bil.site.source import Edition


def panel(pool: Sequence[Game], schedule: Path, day: date) -> list[Game]:
    """Never use runner scores for the open season. Ignore today even in the schedule."""
    with duckdb.connect() as db:
        rows = db.execute(
            """SELECT game_id::INT, game_date::DATE, home_team_id, away_team_id,
            home_pts-away_pts FROM read_parquet(?) WHERE game_id LIKE '00226%'
            AND game_date::DATE < ? AND ((home_wl='W' AND away_wl='L' AND home_pts>away_pts)
            OR (home_wl='L' AND away_wl='W' AND home_pts<away_pts))""",
            [str(schedule), day],
        ).fetchall()
    finals = {i: (d, str(h), str(a), m) for i, d, h, a, m in rows}
    games = sorted((g for g in pool if g.season >= 2018), key=lambda g: (g.day, g.game_id))
    if len(finals) != len(rows) or len({g.game_id for g in games}) != len(games):
        raise ValueError("duplicate game")
    for i, g in enumerate(games):
        if g.season == 2026 and g.day < day:
            final = finals.get(g.game_id)
            if not final or final[:3] != (g.day, g.home_team, g.away_team):
                raise ValueError("missing or mismatched final")
            games[i] = replace(g, margin=float(final[3]))
        elif g.day == day and g.season == 2026:
            games[i] = replace(g, margin=0.0)
        elif g.day >= day or g.season >= 2026:
            raise ValueError("unexpected game in the runner panel")
    return games


def record(output: Path, row: dict[str, Any]) -> str:
    """Publish a completed private file atomically, without replacing earlier samples."""
    game = row["game_id"]
    if len(game) != 10 or not game.isdecimal() or not game.startswith("00226"):
        raise ValueError("invalid game ID")
    dest = output / f"{game}.json"
    if dest.exists():
        return "existing"
    now = datetime.now(UTC)
    tip = datetime.fromisoformat(row["tip_utc"])
    if now + timedelta(seconds=5) >= tip:
        return "late"
    if not datetime.fromisoformat(row["as_of"]) <= datetime.fromisoformat(row["written_at"]) <= now:
        raise ValueError("invalid source time")
    private_output(dest)
    output.mkdir(mode=0o700, exist_ok=True)
    with NamedTemporaryFile("w", dir=output) as f:
        json.dump(row | {"recorded_at": now.isoformat()}, f, allow_nan=False, sort_keys=True)
        f.flush()
        if datetime.now(UTC) >= tip:
            return "late"
        try:
            os.link(f.name, dest)
        except FileExistsError:
            return "existing"
    return "recorded"


def sample(edition: Edition, nights: Path, output: Path) -> list[str]:
    m = edition.manifest
    if (
        m["clock_given"]
        or m["market_input"]
        or m["model"] != "joint_context"
        or date.fromisoformat(m["data_through"]) >= edition.day
    ):
        raise ValueError("not a real-clock JALEN v1 edition with prior-day history")
    night = nights / edition.night.name
    source = edition.file("shared", "shared.pkl")
    schedule = edition.capture() / "schedule.parquet"
    paths = [
        source,
        schedule,
        edition.export / "manifest.json",
        night / "logs.pkl",
        night / "R_v2.pkl",
        Path(readable_975.__file__),
        Path(readable_977.__file__),
        Path(__file__),
    ]
    hashes = {p.name: digest(p) for p in paths}
    shared = readable_977.load(source)
    games = panel(shared.pool, schedule, edition.day)
    if any(sum(g.season == s for g in games) != SIZES[s] for s in range(2018, 2026)):
        raise ValueError("incomplete training history")
    gaps = readable_977.gaps_for(games, shared, night)
    predicted = readable_975.readable(games, gaps)
    today = {g.game_id: g for g in games if g.day == edition.day}
    slate = edition.table("games")
    if not today or len(slate) != len(today) or {int(r["game_id"]) for r in slate} != today.keys():
        raise ValueError("slate mismatch")
    records = []
    for r in slate:
        i = int(r["game_id"])
        g = today[i]
        if (
            r["date"],
            str(r["home_team_id"]),
            str(r["away_team_id"]),
            r["neutral"],
            r["model"],
        ) != (str(g.day), g.home_team, g.away_team, g.neutral, m["model"]):
            raise ValueError("matchup mismatch")
        if not m["made_before_tip"][r["game_id"]]:
            continue
        records.append(
            {
                k: r[k]
                for k in (
                    "date",
                    "game_id",
                    "tip_utc",
                    "home_team_id",
                    "away_team_id",
                    "reports_current",
                )
            }
            | {
                "as_of": m["as_of"],
                "written_at": m["written_at"],
                "run": edition.run.name,
                "night": night.name,
                "sha256": hashes,
                "v1": r["margin"],
                "readable": predicted[i],
            }
        )
    if any(digest(p) != hashes[p.name] for p in paths):
        raise ValueError("inputs changed during prediction")
    return [record(output, row) for row in records]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "nights", "output"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(sample(Edition.open(a.root), a.nights, a.output))


if __name__ == "__main__":
    main()
