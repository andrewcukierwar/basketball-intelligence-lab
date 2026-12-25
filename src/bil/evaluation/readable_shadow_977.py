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

from bil.evaluation import readable_975, readable_977, taper_978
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
    # The runner never projected 0022600189 (#974). No other missing final is expected.
    if finals.keys() - {g.game_id for g in games if g.day < day} - {22600189}:
        raise ValueError("prior final missing from runner")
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


def _sample(edition: Edition, nights: Path, output: Path) -> dict[str, str]:
    m = edition.manifest
    if (
        m["clock_given"]
        or m["market_input"]
        or m["model"] != "joint_context"
        or date.fromisoformat(m["data_through"]) != edition.day - timedelta(days=1)
    ):
        raise ValueError("not a real-clock JALEN v1 edition with prior-day history")
    night = nights / edition.night.name
    archived = nights.parent / "recorded" / str(edition.day) / f"{edition.run.name}.json"
    joint_file = edition.file("joint", "joint.json")
    source = edition.file("shared", "shared.pkl")
    schedule = edition.capture() / "schedule.parquet"
    paths = [
        source,
        joint_file,
        archived,
        Path(taper_978.__file__),
        schedule,
        edition.export / "manifest.json",
        night / "logs.pkl",
        night / "R_v2.pkl",
        Path(readable_975.__file__),
        Path(readable_977.__file__),
        Path(__file__),
    ]
    hashes = {p.name: digest(p) for p in paths}
    bundle = json.loads(archived.read_text())
    written = datetime.fromisoformat(bundle["written_utc"])
    if bundle["source"] != edition.run.name or not datetime.fromisoformat(
        m["written_at"]
    ) <= written <= datetime.now(UTC):
        raise ValueError("not a paired pre-tip rating archive")
    joint = json.loads(joint_file.read_text())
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
    status: dict[str, str] = {}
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
        if not m["made_before_tip"][r["game_id"]] or written >= datetime.fromisoformat(
            r["tip_utc"]
        ):
            status[r["game_id"]] = "late source"
            continue
        value = taper_978.paired(g, shared.gnum_map[i], predicted[i], joint, bundle["games"])
        if round(joint["joint_context"][str(i)][0], 4) != r["margin"]:
            raise ValueError("exported v1 differs from runner")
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
                "v1": joint["joint_context"][str(i)][0],
                "v2": bundle["games"][str(i)]["v2"][0],
                "v2_written_at": bundle["written_utc"],
                "taper": value,
                "readable": predicted[i],
            }
        )
    if any(digest(p) != hashes[p.name] for p in paths):
        raise ValueError("inputs changed during prediction")
    for row in records:
        status[row["game_id"]] = record(output, row)
    return status


def sample(edition: Edition, nights: Path, output: Path) -> list[str]:
    """Require all four arms on one edition. Log gaps; never fill in one arm later."""
    try:
        status = _sample(edition, nights, output)
    except Exception as exc:
        coverage(output, edition.run.name, {"error": type(exc).__name__})
        raise
    coverage(output, edition.run.name, {"status": status})
    return list(status.values())


def coverage(output: Path, run: str, details: dict[str, Any]) -> None:
    at = datetime.now(UTC)
    log = output / "coverage" / f"{at:%Y%m%dT%H%M%S%fZ}.json"
    private_output(log)
    output.mkdir(mode=0o700, exist_ok=True)
    log.parent.mkdir(mode=0o700, exist_ok=True)
    with log.open("x") as stream:
        json.dump({"run": run, "at": at.isoformat()} | details, stream)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "nights", "output"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(sample(Edition.open(a.root), a.nights, a.output))


if __name__ == "__main__":
    main()
