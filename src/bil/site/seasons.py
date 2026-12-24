"""Finished seasons for the site, from 2016-17 on (#926).

``python -m bil.site.seasons --data DATA --live LIVE --run NIGHT`` writes ``LIVE/seasons`` once a
year. Ratings are the model's own from before each day's games, as the site shows them. A season is
ranked by the rating of its last morning, which also knows earlier seasons. Everything else on
these pages is what happened. Forecasts of past games were made later, from information dated before
each game, and start in 2018-19. No outside rating is read. **Original** method, **Experimental** result.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.models import bil_xrapm_pure as pure
from bil.site import explore, fantasy, profiles, record, scale, teams
from bil.site import library as lib
from bil.site.source import SourceError, rows

Made = dict[str, Any]
FIRST, LAST = 2016, 2025
FIRST_FORECASTS = 2018  # the published model's rebuilt forecasts start here
SCHEMA = "1"
REPLACEMENT = -1.5  # the model's own scale, as in the night's trade file (#801)
POINTS = 40  # days on a season's small line
EVERY = 3  # the profile's line has every third game day
REGULAR = 300  # minutes that put a player in the percentiles, as late in a live season
STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "fgm", "fga", "ftm", "fta")


@dataclass(frozen=True)
class Season:
    start: int
    logs: Path
    names: Mapping[int, str]
    born: Mapping[int, str]
    tall: Mapping[int, float]
    spots: Mapping[int, str]
    teams: Mapping[int, Mapping[str, str]]
    days: list[date]  # those with ratings
    ratings: Mapping[int, list[Made]]  # as shown, oldest first
    library: profiles.Library
    win_per_point: float

    @property
    def label(self) -> str:
        return f"{self.start}-{(self.start + 1) % 100:02d}"


def ratings(path: Path, start: int) -> tuple[list[date], dict[int, list[Made]]]:
    found = rows(
        "SELECT before_games_on AS day, player_id, offense, defense, net, offense_sd, defense_sd, "
        "net_sd FROM read_parquet(?) WHERE before_games_on BETWEEN ? AND ? ORDER BY 1, 2",
        path, date(start, 9, 1), date(start + 1, 8, 31),
    )  # fmt: skip
    if not found:
        raise SourceError(f"no ratings for the season that began in {start}")
    out: dict[int, list[Made]] = {}
    for r in found:
        out.setdefault(int(r["player_id"]), []).append(scale.shown(r))
    return sorted({r["day"] for r in found}), out


def positions(folder: Path) -> dict[int, dict[int, str]]:
    """Listed position by the season's last year and player."""
    out: dict[int, dict[int, str]] = {}
    for r in rows(
        "SELECT CAST(player_id AS BIGINT) AS id, CAST(season AS INTEGER) AS season, "
        "any_value(position) AS position FROM read_parquet(?, union_by_name = true) "
        "WHERE position IS NOT NULL GROUP BY 1, 2",
        str(folder / "sportsdataverse-rosters/rosters_*.parquet"),
    ):
        out.setdefault(r["season"], {})[r["id"]] = r["position"]
    return out


def spots(known: Mapping[int, Mapping[int, str]], ends: int) -> dict[int, str]:
    """Positions in the season that ends in ``ends``, or in the nearest one that lists the player."""
    out: dict[int, str] = {}
    for season in sorted(known, key=lambda y: (-abs(y - ends), y)):
        out |= known[season]
    return out


def happened(s: Season) -> tuple[list[Made], list[Made], dict[int, Made]]:
    """The season's games, everyone's minutes in them, and each player's sums."""
    source = "read_parquet(?) WHERE CAST(game_id AS VARCHAR) LIKE '002%' AND min > 0"
    logs = rows(
        "SELECT CAST(game_id AS VARCHAR) AS game_id, CAST(team_id AS BIGINT) AS team_id, "
        "CAST(player_id AS BIGINT) AS player_id, CAST(CAST(game_date AS DATE) AS VARCHAR) AS day, "
        f"CAST(min AS DOUBLE) AS minutes FROM {source}", s.logs,
    )  # fmt: skip
    games = rows(
        "WITH t AS (SELECT CAST(game_id AS VARCHAR) AS game_id, CAST(team_id AS BIGINT) AS team, "
        "any_value(home) AS home, sum(pts) AS points, "
        f"any_value(CAST(CAST(game_date AS DATE) AS VARCHAR)) AS date FROM {source} GROUP BY 1, 2) "
        "SELECT h.game_id, h.date, h.team AS home, a.team AS away, h.points - a.points AS margin, "
        "h.home IS NULL AS neutral FROM t h JOIN t a USING (game_id) WHERE h.home AND NOT a.home "
        # five neutral games of 2024-25 name no home team
        "OR (h.home IS NULL AND a.home IS NULL AND h.team < a.team) ORDER BY 2, 1", s.logs,
    )  # fmt: skip
    if 2 * len(games) != len({(r["game_id"], r["team_id"]) for r in logs}):
        raise SourceError(f"{s.label} has a game without a home and an away team")
    sums = {int(r["id"]): r for r in rows(
        "SELECT CAST(player_id AS BIGINT) AS id, count(*) AS games, sum(min)::DOUBLE AS minutes, "
        "sum(CASE WHEN poss >= 1 THEN poss ELSE min * 2.05 END)::DOUBLE AS possessions, "
        "arg_max(CAST(team_id AS BIGINT), game_date) AS team, "
        f"{', '.join(f'sum({k})::DOUBLE AS {k}' for k in STATS)} FROM {source} GROUP BY 1", s.logs,
    )}  # fmt: skip
    return games, logs, sums


def war(net: float, possessions: float, win_per_point: float) -> float:
    """Wins above a replacement in the possessions really played, at the season's last rating."""
    return (net - REPLACEMENT * scale.EVEN) * possessions / 100 * win_per_point


def players(s: Season, sums: Mapping[int, Made]) -> tuple[list[Made], dict[int, Made]]:
    at = {int(p): i for i, p in enumerate(s.library.seasons["player_id"].tolist())
          if s.library.seasons["season"][i] == s.start}  # fmt: skip
    z = np.column_stack([s.library.seasons[f"z_{name}"] for name in lib.STYLE])
    end = (s.days[-1] + timedelta(days=1)).isoformat()
    skills = profiles.skills(s.logs, end, REGULAR)
    plays = profiles.play_types(s.library)
    shown = [s.days[i] for i in np.linspace(0, len(s.days) - 1, POINTS).round().astype(int)]
    middle = date(s.start + 1, 2, 1)
    listed, people = [], {}
    for who, r in sorted(sums.items()):
        mine = s.ratings.get(who)
        if not mine or who not in s.names:
            continue  # a handful, with few minutes
        first = mine[0] if mine[0]["day"] == s.days[0] else None
        last, nets = mine[-1], {h["day"]: round(h["net"], 2) for h in mine}
        row = at.get(who)
        kinds = lib.player_types(z[[row]])[0] if row is not None else []
        born = s.born.get(who)
        age = (middle - date.fromisoformat(born)).days / 365.25 if born else None
        listed.append({
            "id": who, "name": s.names[who], "team": s.teams[r["team"]]["abbreviation"],
            "position": s.spots.get(who), "games": int(r["games"]), "minutes": round(r["minutes"]),
            **{k: round(last[k], 2) for k in ("offense", "defense", "net", "net_sd")},
            "projection": round(first["net"], 2) if first else None, "debut": None,
            "spark": [nets.get(d) for d in shown], "type": kinds[0]["name"] if kinds else None,
            "war": round(war(last["net"], r["possessions"], s.win_per_point), 2),
        })  # fmt: skip
        tall = s.tall.get(who, float("nan"))
        people[who] = {
            "id": who, "age": age, "experience": None,
            "height": None if np.isnan(tall) else f"{int(tall // 12)}-{int(tall % 12)}",
            "projection": {k: round(first[k], 2) for k in ("offense", "defense", "net")}
            if first else None,
            "history": [
                {"day": h["day"].isoformat(),
                 **{k: round(h[k], 2) for k in ("offense", "defense", "net", "net_sd")}}
                for i, h in enumerate(mine) if (len(mine) - 1 - i) % EVERY == 0
            ],
            "skills": skills.get(who, []), "regular_minutes": REGULAR, "types": kinds,
            "similar": profiles.comparisons(who, z[row], age, s.library) if row is not None else [],
            "play_types": plays.get(who, {}),
        }  # fmt: skip
    return sorted(listed, key=lambda p: -p["net"]), people


def team_pages(
    s: Season, listed: list[Made], games: list[Made], logs: list[Made], panel: Mapping[str, Any]
) -> Made:
    results = teams.standings(games)
    neutral = {g["game_id"] for g in games if g["neutral"]}
    for result in results.values():
        for g in result["games"]:
            g["opponent"] = s.teams[g["opponent"]]["abbreviation"]
            if g["game_id"] in neutral:
                g["where"] = "neutral"
    before = {(who, str(h["day"])): h["net"] for who, mine in s.ratings.items() for h in mine}
    now = {p["id"]: p["net"] for p in listed}
    used, average = teams.rotations(logs, before, now)
    fives = teams.lineups(panel)
    out = []
    for team, about in s.teams.items():
        if team not in results:
            continue
        for p in used[team]["players"]:
            p["name"], p["net"] = s.names.get(p["id"]), now.get(p["id"])
        shown = teams.lineup_rows(fives.get(str(team), {}), now, average)
        for r in shown:
            r["names"] = [s.names.get(i, str(i)) for i in r["players"]]
        out.append({"id": team, **about, **results[team], **used[team], "lineups": shown})
    return {
        "teams": sorted(out, key=lambda t: -t["strength"]), "games": len(games),
        "possession_games": len(np.unique(panel["game_code"][panel["regular"]])),
    }  # fmt: skip


def forecasts(s: Season, pool: list[record.Final], run: Path, played: int) -> Made:
    """The Track Record of a season: every forecast in it was rebuilt later."""
    held = json.loads((run / "joint.json").read_text())
    mine = {g.game for g in pool if g.season == s.start}
    model, joint = (
        {g: (v[0], v[1]) for k, v in held[name].items() if (g := f"{int(k):010d}") in mine}
        for name in ("joint_context", "joint")
    )
    # The simple rivals learn from earlier seasons only, so later games are left out.
    known = [g for g in pool if g.season <= s.start]
    made = record.track_record(known, s.start, model, {}, played, joint=joint)
    return made | {"past": True, "market": None}


def stat_lines(listed: list[Made], sums: Mapping[int, Made]) -> Made:
    """What fantasy managers got: totals of the season, in the shape of ``bil.site.fantasy``."""
    found = []
    for p in listed:
        r = sums[p["id"]]
        if r["minutes"] / r["games"] < fantasy.ROTATION:
            continue
        found.append({
            "id": p["id"], "name": p["name"], "position": p["position"], "team": p["team"],
            "minutes": round(r["minutes"] / r["games"], 1), "share": 1.0, "left": p["games"],
            "week": 0, "missed": 0, "today": None,
            "rates": {k: round(36 * r[k] / r["minutes"], 4) for k in STATS},
        })  # fmt: skip
    return {"players": found, "alerts": []}


def movers(s: Season, listed: list[Made]) -> Made:
    """Whose rating moved most from opening night to the last morning."""
    regular = 1000 if len(s.days) > 100 else REGULAR
    keep = ("id", "name", "team", "minutes", "net", "net_sd", "projection")
    pool = [{k: p[k] for k in keep} | {"change": round(p["net"] - p["projection"], 2)}
            for p in listed if p["minutes"] >= regular and p["projection"] is not None]  # fmt: skip
    order = sorted(pool, key=lambda p: (-p["change"], p["id"]))
    return {"since": s.days[0].isoformat(), "day": s.days[-1].isoformat(), "regular": regular,
            "players": len(pool), "up": order[:15], "down": order[::-1][:15]}  # fmt: skip


#: one table of the explore page for all of these seasons
TABLE = explore.Table(
    "past_seasons", "One row per player and season, 2016-17 to 2025-26: the rating at the season's end",
    (
        ("season", "number", "Year the season began: 2025 is 2025-26"),
        *explore.WHO[:2],
        ("team", "text", "Last team that season, by today's abbreviation"),
        ("position", "text", "Listed position, such as G or F-C"),
        ("type", "text", "Style type; empty under 500 minutes"),
        ("games", "number", "Games played in the regular season"),
        ("minutes", "number", "Minutes played in the regular season"),
        ("offense", "number", "JALEN offense at the season's end, points per 100 possessions"),
        ("defense", "number", "JALEN defense at the season's end; higher is better"),
        ("impact", "number", "JALEN rating at the season's end: offense plus defense"),
        ("impact_sd", "number", "Standard deviation of impact"),
        ("preseason", "number", "Impact on opening night"),
        ("change", "number", "Impact minus preseason"),
        ("war", "number", "Wins above replacement in the minutes played, at the season's last rating"),
    ),
)  # fmt: skip


def table_rows(start: int, listed: list[Made]) -> list[list[Any]]:
    return [
        [start, *(p[k] for k in ("id", "name", "team", "position", "type", "games", "minutes",
                                 "offense", "defense", "net", "net_sd", "projection")),
         None if p["projection"] is None else round(p["net"] - p["projection"], 2), p["war"]]
        for p in listed
    ]  # fmt: skip


def _pool(run: Path, names: Mapping[int, Mapping[str, str]]) -> list[record.Final]:
    from bil.evaluation.m12_live_season import load

    return [
        record.Final(f"{g.game_id:010d}", g.season, g.day, names[int(g.home_team)]["abbreviation"],
                     names[int(g.away_team)]["abbreviation"], g.neutral, g.margin)
        for g in load(run / "shared.pkl").pool
    ]  # fmt: skip


def _checked(run: Path) -> None:
    """The night's files are those that its receipts list."""
    for step in ("prepare", "shared", "joint", "playout", "season"):
        listed = json.loads((run / f"steps/{step}.json").read_text())["files"]
        for name, digest in listed.items():
            if sha256_file(run / name) != digest:
                raise SourceError(f"{name} changed after the night was made")
    tables = run / "season/panel-cache-v2"
    record_ = json.loads((run / "season/extension.json").read_text())
    if sha256_file(tables / "manifest.json") != record_["panel_manifest_sha256"]:
        raise SourceError("the possession tables changed after the night was made")


def _panel(run: Path, start: int) -> dict[str, Any]:
    tables = run / "season/panel-cache-v2"
    entry = json.loads((tables / "manifest.json").read_text())["seasons"][str(start)]
    if sha256_file(tables / entry["file"]) != entry["sha256"]:
        raise SourceError(f"{entry['file']} changed after the night was made")
    with np.load(tables / entry["file"], allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def season_pages(s: Season, pool: list[record.Final], run: Path) -> tuple[dict[str, Any], list[Made]]:  # noqa: E501  # fmt: skip
    games, logs, sums = happened(s)
    listed, people = players(s, sums)
    pages: dict[str, Any] = {
        "players": {
            "season": s.start, "opening": s.days[0].isoformat(), "day": s.days[-1].isoformat(),
            "days": [], "players": listed, "last": s.label.replace("-", "–"),
        },
        "teams": team_pages(s, listed, games, logs, _panel(run, s.start)),
        "fantasy": stat_lines(listed, sums),
        "movers": movers(s, listed),
        **{f"players/{i}": p for i, p in people.items()},
    }  # fmt: skip
    if s.start >= FIRST_FORECASTS:
        pages["record"] = forecasts(s, pool, run, len(games))
    return pages, listed


def build(data: Path, live: Path, run: Path) -> Path:
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    _checked(run)
    held = profiles.Library.open(live, LAST + 1)
    names, tall, born = lib.people(data)
    known = positions(data / lib.ROSTERS)
    abbreviations = {int(r["id"]): {"abbreviation": r["abbreviation"], "name": r["name"]} for r in rows(
        "SELECT DISTINCT home_team_id AS id, home_team_abbreviation AS abbreviation, "
        "home_team_name AS name FROM read_parquet(?) WHERE game_id LIKE '002%' AND home_team_id > 0",
        run / "capture/schedule.parquet",
    )}  # fmt: skip
    night = json.loads((run / "roster.json").read_text())
    every = pq.read_table(data / lib.PLAY_TYPES)
    pool = _pool(run, abbreviations)
    staging, target = live / ".seasons", live / "seasons"
    shutil.rmtree(staging, ignore_errors=True)
    flat: list[list[Any]] = []
    for start in range(FIRST, LAST + 1):
        relative, digest = pure.log_path(start)
        if sha256_file(data / relative) != digest:
            raise SourceError(f"{relative} does not match its pin")
        kinds = every.filter(np.asarray(every["season_end"]) == start + 1).to_pydict()
        days, shown = ratings(run / "ratings.parquet", start)
        s = Season(
            start, data / relative, names, born, tall, spots(known, start + 1), abbreviations, days,
            shown, profiles.Library(held.seasons, {k: np.array(v) for k, v in kinds.items()}, start),
            night["win_per_point"],
        )  # fmt: skip
        pages, listed = season_pages(s, pool, run)
        flat += table_rows(start, listed)
        for name, page in pages.items():
            _write(staging / f"{start}/{name}.json", page)
    columns = [{"name": n, "type": t, "about": a} for n, t, a in TABLE.columns]
    _write(staging / "explore.json", {
        "about": {"name": TABLE.name, "about": TABLE.about, "hindsight": False, "rows": len(flat),
                  "columns": columns, "sample": flat[:3]},
        "table": {"columns": [c["name"] for c in columns],
                  "values": [list(v) for v in zip(*flat, strict=True)]},
    })  # fmt: skip
    files = {p.relative_to(staging).as_posix(): sha256_file(p) for p in sorted(staging.rglob("*.json"))}  # noqa: E501  # fmt: skip
    _write(staging / "index.json", {
        "schema": SCHEMA, "scale": scale.PAIR, "seasons": list(range(LAST, FIRST - 1, -1)),
        "forecasts_from": FIRST_FORECASTS, "ratings_sha256": sha256_file(run / "ratings.parquet"),
        "files": files,
    })  # fmt: skip
    old = live / ".seasons-old"
    if target.exists():
        os.replace(target, old)
    os.replace(staging, target)
    shutil.rmtree(old, ignore_errors=True)
    return target


def _write(path: Path, page: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(page, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    path.write_text(text + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--data", type=Path, required=True, help="the reviewed data store")
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    parser.add_argument("--run", type=Path, required=True, help="a finished night with ratings")
    a = parser.parse_args()
    print(build(a.data, a.live, a.run))


if __name__ == "__main__":
    main()
