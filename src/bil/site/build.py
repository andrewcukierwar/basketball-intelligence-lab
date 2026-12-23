"""Write the website's data from the newest nightly export (#873).

``python -m bil.site.build --live DIR`` reads the runner's output folder and writes a new folder
``DIR/site/<time>`` of JSON files, then points ``DIR/site/latest.json`` at it. The web server
only reads those files. Nothing here fits a model. docs/site.md describes the pages.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from bil.data.pilot_sources import sha256_file
from bil.evaluation.sub13_development import private_output
from bil.site import record
from bil.site.source import Edition, SourceError, rows, sealed_forecasts

SCHEMA = "1.0"
SPARK_DAYS = 30
MODEL_NAMES = {"joint_context": "JALEN (BIL-Joint Context)", "joint": "JALEN (BIL-Joint)"}
SOURCES = (
    "NBA.com statistics and official injury reports, through SportsDataverse (CC BY 4.0) and "
    "llimllib/nba_data on GitHub."
)

Made = dict[str, Any]


@dataclass(frozen=True)
class Season:
    start: int  # 2026 for 2026-27
    opening: date
    teams: Mapping[int, dict[str, str]]


def season(capture: Path, day: date) -> Season:
    found = rows(
        "SELECT DISTINCT home_team_id AS id, home_team_abbreviation AS abbreviation, "
        "home_team_name AS name, CAST(season AS INTEGER) - 1 AS season, "
        "CAST(min(game_date) OVER () AS DATE) AS opening "
        "FROM read_parquet(?) WHERE game_id LIKE '002%'",
        capture / "schedule.parquet",
    )
    if len(found) != 30 or len({r["season"] for r in found}) != 1:
        raise SourceError("the schedule is not one season of 30 teams")
    if found[0]["opening"] > day:
        raise SourceError("the season has not started")
    return Season(
        found[0]["season"], found[0]["opening"],
        {int(r["id"]): {"abbreviation": r["abbreviation"], "name": r["name"]} for r in found},
    )  # fmt: skip


def players(e: Edition, s: Season, capture: Path) -> tuple[list[Made], dict[int, Made], list[str]]:
    """The leaderboard, one profile per player, and the days behind the sparklines.

    ``projection`` is the rating before opening night. A player whom the model could not rate then
    has none: no usable possession in the two seasons before.
    """
    history = rows(
        "SELECT before_games_on AS day, player_id, offense, defense, net, net_sd "
        "FROM read_parquet(?) WHERE before_games_on BETWEEN ? AND ? ORDER BY 1, 2",
        e.file("prepare", "ratings.parquet"), s.opening, e.day,
    )  # fmt: skip
    days = sorted({r["day"] for r in history})
    if not days or days[0] != s.opening or days[-1] != e.day:
        raise SourceError("the ratings do not run from opening night to today")
    by_player: dict[int, list[Made]] = {}
    for r in history:
        by_player.setdefault(int(r["player_id"]), []).append(r)
    played = {int(r["player_id"]): r for r in rows(
        "SELECT player_id, count(*) AS games, sum(min) AS minutes FROM read_parquet(?) "
        "WHERE game_id LIKE '002%' AND game_date < ? AND min > 0 GROUP BY 1",
        capture / "player_logs.parquet", e.day.isoformat(),
    )}  # fmt: skip
    roster = {int(r["player_id"]): r for r in rows(
        "SELECT player_id, any_value(position) AS position, any_value(age)::DOUBLE AS age, "
        "any_value(height) AS height, any_value(exp) AS experience "
        "FROM read_parquet(?) GROUP BY 1", capture / "rosters.parquet",
    )}  # fmt: skip
    recent = [d for d in days if d > e.day - timedelta(days=SPARK_DAYS)]
    listed, profiles = [], {}
    for r in e.table("ratings"):
        if not r["rated"]:
            continue
        who = int(r["player_id"])
        mine = by_player[who]
        first = mine[0] if mine[0]["day"] == s.opening else None
        nets = {h["day"]: round(h["net"], 2) for h in mine}
        info, log = roster[who], played.get(who, {"games": 0, "minutes": 0.0})
        team = s.teams[r["team_id"]]["abbreviation"] if r["team_id"] else None
        listed.append({
            "id": who, "name": r["player"], "team": team, "position": info["position"],
            "games": int(log["games"]), "minutes": round(float(log["minutes"])),
            **{k: round(r[k], 2) for k in ("offense", "defense", "net", "net_sd")},
            "projection": round(first["net"], 2) if first else None,
            "spark": [nets.get(d) for d in recent],
        })  # fmt: skip
        profiles[who] = {
            "id": who, "age": info["age"], "height": info["height"],
            "experience": info["experience"],
            "projection": {k: round(first[k], 2) for k in ("offense", "defense", "net")}
            if first else None,
            "history": [
                {"day": h["day"].isoformat(),
                 **{k: round(h[k], 2) for k in ("offense", "defense", "net", "net_sd")}}
                for h in mine
            ],
        }  # fmt: skip
    return listed, profiles, [d.isoformat() for d in recent]


def games(e: Edition, s: Season, capture: Path) -> tuple[list[record.Final], int]:
    """Finished games before today, and how many were played in all.

    Margins come from the model's own game list, and must equal the scores in the schedule.
    """
    from bil.evaluation.m12_live_season import load

    names = {str(i): t["abbreviation"] for i, t in s.teams.items()}
    scores = {r["game_id"]: r["margin"] for r in rows(
        "SELECT game_id, home_pts - away_pts AS margin FROM read_parquet(?) "
        "WHERE game_id NOT LIKE '001%' AND home_pts IS NOT NULL AND game_date < ?",
        capture / "schedule.parquet", e.day.isoformat(),
    )}  # fmt: skip
    done = []
    for g in load(e.file("shared", "shared.pkl")).pool:
        if g.day >= e.day:
            continue
        game = f"{g.game_id:010d}"
        if g.season == s.start and scores.get(game) != g.margin:
            raise SourceError(f"two sources give game {game} different scores")
        done.append(record.Final(
            game, g.season, g.day, names[g.home_team], names[g.away_team], g.neutral, g.margin,
        ))  # fmt: skip
    return done, len(scores)


def track_record(e: Edition, s: Season, capture: Path) -> Made:
    model = e.manifest["model"]
    step = "joint" if model.startswith("joint") else "v10"
    saved = json.loads(e.file(step, f"{step}.json").read_text())[model]
    done, played = games(e, s, capture)
    names = {g.game for g in done if g.season == s.start}
    return record.track_record(
        done, s.start,
        {g: (v[0], v[1]) for k, v in saved.items() if (g := f"{int(k):010d}") in names},
        {g: (v["margin"], v["home_win_probability"])
         for g, v in sealed_forecasts(e.root, model).items() if g in names},
        played,
    )  # fmt: skip


def build(root: Path, now: datetime) -> Path:
    """One new site folder. It appears whole or not at all."""
    e = Edition.open(root)
    capture = e.capture()
    s = season(capture, e.day)
    listed, profiles, recent = players(e, s, capture)
    target = root / "site" / now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    private_output(target)
    meta = {
        "id": target.name, "schema": SCHEMA, "synthetic": False, "label": e.manifest["label"],
        "season": f"{s.start}-{(s.start + 1) % 100:02d}", "opening": s.opening.isoformat(),
        **{k: e.manifest[k] for k in ("day", "as_of", "written_at", "data_through", "clock_given")},
        "model": MODEL_NAMES.get(e.manifest["model"], e.manifest["model"]),
        "version": e.manifest["source_tree"][:8], "export": e.export.name,
        "manifest_sha256": sha256_file(e.export / "manifest.json"), "sources": SOURCES,
    }  # fmt: skip
    pages: dict[str, Any] = {
        "edition": meta,
        "players": {"days": recent, "players": listed},
        "record": track_record(e, s, capture),
        **{f"players/{i}": p for i, p in profiles.items()},
    }
    staging = target.with_name(f".{target.name}")
    shutil.rmtree(staging, ignore_errors=True)
    (staging / "players").mkdir(parents=True)
    for name, page in pages.items():
        text = json.dumps(page, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        (staging / f"{name}.json").write_text(text + "\n", encoding="utf-8")
    os.replace(staging, target)
    pointer = root / "site/latest.json"
    temporary = pointer.with_suffix(".new")
    temporary.write_text(json.dumps({"folder": target.name}) + "\n")
    os.replace(temporary, pointer)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    print(build(parser.parse_args().live, datetime.now(UTC)))


if __name__ == "__main__":
    main()
