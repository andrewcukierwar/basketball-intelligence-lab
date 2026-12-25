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

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation.sub13_development import private_output
from bil.live import factors
from bil.site import (
    explore,
    fantasy,
    movers,
    profiles,
    props,
    record,
    roster,
    scale,
    styles,
    teams,
    tonight,
)
from bil.site import library as lib
from bil.site import season as season_page
from bil.site.games import forecasts
from bil.site.source import Edition, SourceError, rows, sealed_forecasts, signature

SCHEMA = "1.14"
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
        "FROM read_parquet(?) WHERE game_id LIKE '002%' AND home_team_id > 0",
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

    ``projection`` is the rating before opening night. For a player whom the model did not follow
    then, such as a rookie or someone who missed last season, it is the rating before his first
    usable game, and ``debut`` is that day.
    """
    history = [scale.shown(r) for r in rows(
        "SELECT before_games_on AS day, player_id, offense, defense, net, offense_sd, defense_sd, "
        "net_sd "
        "FROM read_parquet(?) WHERE before_games_on BETWEEN ? AND ? ORDER BY 1, 2",
        e.file("prepare", "ratings.parquet"), s.opening, e.day,
    )]  # fmt: skip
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
    debuts = {int(r["player_id"]): scale.shown(r) for r in rows(
        "SELECT player_id, DATE '1970-01-01' + CAST(day - 719163 AS INTEGER) AS day, offense, "
        "defense, offense + defense AS net FROM read_parquet(?)",
        e.file("prepare", "debuts.parquet"),
    )}  # fmt: skip
    # The model can miss a player's first games when their play-by-play is missing. The rating from
    # before the first game it did see already knows about those, so it is no projection.
    started = {int(r["player_id"]): r["day"] for r in rows(
        "SELECT player_id, min(CAST(game_date AS DATE)) AS day FROM read_parquet(?) "
        "WHERE game_id NOT LIKE '001%' AND min > 0 GROUP BY 1", capture / "player_logs.parquet",
    )}  # fmt: skip
    debuts = {i: r for i, r in debuts.items() if started.get(i, r["day"]) >= r["day"]}
    recent = [d for d in days if d > e.day - timedelta(days=SPARK_DAYS)]
    listed, people = [], {}
    for r in e.table("ratings"):
        if not r["rated"]:
            continue
        r = scale.shown(r)
        who = int(r["player_id"])
        mine = by_player[who]
        opened = mine[0]["day"] == s.opening
        first = mine[0] if opened else debuts.get(who)
        nets = {h["day"]: round(h["net"], 2) for h in mine}
        info, log = roster[who], played.get(who, {"games": 0, "minutes": 0.0})
        team = s.teams[r["team_id"]]["abbreviation"] if r["team_id"] else None
        listed.append({
            "id": who, "name": r["player"], "team": team, "position": info["position"],
            "games": int(log["games"]), "minutes": round(float(log["minutes"])),
            **{k: round(r[k], 2) for k in ("offense", "defense", "net", "net_sd")},
            "projection": round(first["net"], 2) if first else None,
            "debut": None if opened or not first else first["day"].isoformat(),
            "spark": [nets.get(d) for d in recent],
        })  # fmt: skip
        people[who] = {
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
    return listed, people, [d.isoformat() for d in recent]


def finished(e: Edition, capture: Path) -> tuple[list[Made], list[Made]]:
    """This season's regular-season games before today, and everyone's minutes in them."""
    today = e.day.isoformat()
    games = rows(
        "SELECT game_id, CAST(CAST(game_date AS DATE) AS VARCHAR) AS date, "
        "CAST(home_team_id AS BIGINT) AS home, CAST(away_team_id AS BIGINT) AS away, "
        "home_pts - away_pts AS margin FROM read_parquet(?) "
        "WHERE game_id LIKE '002%' AND home_pts IS NOT NULL AND game_date < ? ORDER BY 2, 1",
        capture / "schedule.parquet", today,
    )  # fmt: skip
    logs = rows(
        "SELECT game_id, CAST(team_id AS BIGINT) AS team_id, player_id, "
        "CAST(CAST(game_date AS DATE) AS VARCHAR) AS day, CAST(min AS DOUBLE) AS minutes "
        "FROM read_parquet(?) WHERE game_id LIKE '002%' AND game_date < ? AND min > 0",
        capture / "player_logs.parquet", today,
    )  # fmt: skip
    return games, logs


def teams_played_for(logs: Path) -> dict[tuple[int, str], int]:
    """The team of every player in every game. A few seconds on court are 0.0 minutes in the log."""
    found = rows(
        "SELECT CAST(player_id AS BIGINT) AS who, game_id, CAST(team_id AS BIGINT) AS team "
        "FROM read_parquet(?)", logs,
    )  # fmt: skip
    return {(r["who"], r["game_id"]): r["team"] for r in found}


def explain_players(
    e: Edition,
    s: Season,
    capture: Path,
    listed: list[Made],
    people: dict[int, Made],
    results: Mapping[int, Made],
    minutes: list[Made],
) -> Made:
    """Fill the profiles: parts of the rating, skills, type, comparisons, matchups, hindsight.

    Returns the style map, which is made from the same numbers as the types and comparisons.
    """
    library = profiles.Library.open(e.root, s.start)
    today = e.day.isoformat()
    logs = capture / "player_logs.parquet"
    regular = max(100, min(300, round(12 * max(p["games"] for p in listed))))
    parts: dict[int, dict[str, dict[str, float]]] = {}
    for r in rows("SELECT * FROM read_parquet(?)", e.file("prepare", "parts.parquet")):
        side = parts.setdefault(int(r["player_id"]), {}).setdefault(r["side"], {})
        side[r["part"]] = r["points"] * scale.SIDES[r["side"]]
    four = factors.read(e.root, e.night) or {}
    rates = profiles.skills(logs, today, regular)
    tall = {i: lib.inches(p["height"]) for i, p in people.items()}
    at, z = profiles.current_style(logs, today, s.start, library, tall)
    kinds = lib.player_types(z)
    plays = profiles.play_types(library)
    guarded = profiles.matchups(
        capture / "matchups.parquet", sorted({r["game_id"] for r in minutes}), {p["id"]: p["offense"] for p in listed},
        {p["id"]: p["position"] or "" for p in listed},
    )  # fmt: skip
    past = profiles.happened(
        e.table("impact"),
        rows("SELECT * FROM read_parquet(?)", e.file("attribution", "attribution.parquet")),
    )
    found = {(t, g["game_id"]): g for t, team in results.items() for g in team["games"]}
    team_of = teams_played_for(logs)
    for who, about in past.items():
        for g in about.get("credit", {}).get("log", []):
            g |= found[team_of[who, g["game_id"]], g["game_id"]]
    for p in listed:
        mine = people[p["id"]]
        spot = at.get(p["id"])
        p["type"] = kinds[spot][0]["name"] if spot is not None else None
        mine |= {
            "parts": {
                "offense": {k: round(v, 2) for k, v in parts[p["id"]]["offense"].items()},
                "defense": profiles.defense_parts(parts[p["id"]]["defense"], p["defense"]),
            },
            "factors": profiles.factors(four.get(p["id"]), p),
            "on_court": round(sum(parts[p["id"]][s].get("on_court", 0.0) for s in parts[p["id"]]), 2),
            "skills": rates.get(p["id"], []), "regular_minutes": regular,
            "types": kinds[spot] if spot is not None else [],
            "similar": [] if spot is None else
            profiles.comparisons(p["id"], z[spot], mine["age"], library),
            "play_types": plays.get(p["id"], {}), "matchups": guarded.get(p["id"]),
            "happened": past.get(p["id"]),
        }  # fmt: skip
    return styles.page(
        library, at, z, listed, people, {i: t["abbreviation"] for i, t in s.teams.items()}
    )


def wins(
    held: Mapping[str, Any], listed: list[Made], people: dict[int, Made], impact: list[Made]
) -> None:
    """Wins above replacement on the player pages, as the trade page counts them (#889).

    ``impact`` is #794's own table: the profile's numbers are already rounded.
    """
    past = {int(r["player_id"]): r for r in impact}
    known = {p["id"]: p for p in held["players"]}
    for p in listed:
        mine, r = people[p["id"]], known.get(p["id"])
        full = roster.worth(r, held)[0] if r else None
        p["war"] = full["wins"] if full else None
        mine["war"] = {**full, "minutes": r["minutes"], "share": r["share"]} if r and full else None
        if h := past.get(p["id"]):
            mine["happened"]["war"] = {
                k: round(roster.so_far(h[f"postgame_{k}_points"], h["postgame_possessions"], held), 4)
                for k in ("raw", "adjusted")
            }  # fmt: skip


def team_pages(
    e: Edition, s: Season, listed: list[Made], results: Mapping[int, Made], logs: list[Made]
) -> Made:
    """Every team's results, rotation and lineups."""
    before = {(int(r["player_id"]), str(r["day"])): scale.net(r["offense"], r["defense"]) for r in rows(
        "SELECT player_id, before_games_on AS day, offense, defense FROM read_parquet(?) "
        "WHERE before_games_on >= ?", e.file("prepare", "ratings.parquet"), s.opening,
    )}  # fmt: skip
    before |= {(int(r["player_id"]), str(r["day"])): scale.net(r["offense"], r["defense"]) for r in rows(
        "SELECT player_id, DATE '1970-01-01' + CAST(day - 719163 AS INTEGER) AS day, "
        "offense, defense FROM read_parquet(?)", e.file("prepare", "debuts.parquet"),
    )}  # fmt: skip
    now = {p["id"]: p["net"] for p in listed}
    used, average = teams.rotations(logs, before, now)
    panel = e.possessions(s.start)
    fives = teams.lineups(panel)
    names = {p["id"]: p["name"] for p in listed}
    out = []
    for team, about in s.teams.items():
        if team not in results or team not in used:
            continue
        rotation = used[team]
        for r in rotation["players"]:
            r["name"], r["net"] = names.get(r["id"]), now.get(r["id"])
        shown = teams.lineup_rows(fives.get(str(team), {}), now, average)
        for r in shown:
            r["names"] = [names.get(i, str(i)) for i in r["players"]]
        out.append({"id": team, **about, **results[team], **rotation, "lineups": shown})
    return {
        "teams": sorted(out, key=lambda t: -t["strength"]),
        "possession_games": len(np.unique(panel["game_code"])), "games": sum(len(t["games"]) for t in results.values()) // 2,
    }  # fmt: skip


def games(e: Edition, s: Season, capture: Path) -> tuple[list[record.Final], int]:
    """Finished games before today, and how many were played in all.

    Margins come from the model's own game list, and must equal the scores in the schedule. Where a
    game's box score was saved before the end, the schedule's final score counts.
    """
    from bil.evaluation.m12_live_season import load

    names = {str(i): t["abbreviation"] for i, t in s.teams.items()}
    scores = {r["game_id"]: r["margin"] for r in rows(
        "SELECT game_id, home_pts - away_pts AS margin FROM read_parquet(?) "
        "WHERE game_id NOT LIKE '001%' AND home_pts IS NOT NULL AND game_date < ?",
        capture / "schedule.parquet", e.day.isoformat(),
    )}  # fmt: skip
    # A finished game has 240 minutes a team or more. Rounding takes away less than a second
    unfinished = {r["game_id"] for r in rows(
        "SELECT game_id FROM read_parquet(?) GROUP BY game_id, team_id HAVING sum(min) < 239.9",
        capture / "player_logs.parquet",
    )}  # fmt: skip
    done = []
    for g in load(e.file("shared", "shared.pkl")).pool:
        if g.day >= e.day:
            continue
        game = f"{g.game_id:010d}"
        margin = g.margin
        if g.season == s.start and scores.get(game) != margin:
            if game not in scores or game not in unfinished:
                raise SourceError(f"two sources give game {game} different scores")
            print(f"game {game}: the box score is unfinished, so the schedule's score counts")
            margin = float(scores[game])
        done.append(record.Final(
            game, g.season, g.day, names[g.home_team], names[g.away_team], g.neutral, margin,
        ))  # fmt: skip
    return done, len(scores)


def _forecasts(e: Edition, done: list[record.Final], start: int) -> tuple[dict[str, tuple[float, float]], dict[str, Made]]:  # noqa: E501  # fmt: skip
    """The model's rebuilt forecasts of this season's finished games, and the saved ones."""
    model = e.manifest["model"]
    step = "joint" if model.startswith("joint") else "v10"
    saved = json.loads(e.file(step, f"{step}.json").read_text())[model]
    names = {g.game for g in done if g.season == start}
    rebuilt = {g: (v[0], v[1]) for k, v in saved.items() if (g := f"{int(k):010d}") in names}
    return rebuilt, {g: v for g, v in sealed_forecasts(e.root, model).items() if g in names}


def _joint(e: Edition, mine: list[record.Final], sealed: Mapping[str, Made]) -> record.Made | None:
    """BIL-Joint on the same games: its own saved forecast where the site's model has a saved one,
    never a rebuilt one there."""
    if e.manifest["model"] != "joint_context":
        return None
    saved = json.loads(e.file("joint", "joint.json").read_text()).get("joint", {})
    out = {}
    for g in mine:
        if g.game in sealed:
            names = ("shadow_joint_margin", "shadow_joint_home_win_probability")
            margin, chance = (sealed[g.game].get(k) for k in names)
        else:
            margin, chance = saved.get(str(int(g.game)), (None, None))[:2]
        if margin is None or chance is None:
            return None  # a row on other games would not compare
        out[g.game] = margin, chance
    return out


def _pair(row: Made) -> tuple[float, float]:
    return row["margin"], row["home_win_probability"]


def scored(e: Edition, s: Season, capture: Path) -> tuple[list[record.Final], dict[str, record.Made]]:  # noqa: E501  # fmt: skip
    """The Track Record's games, oldest first, and each forecaster's numbers for them."""
    done, _ = games(e, s, capture)
    rebuilt, sealed = _forecasts(e, done, s.start)
    model = rebuilt | {g: _pair(v) for g, v in sealed.items()}
    mine = sorted((g for g in done if g.season == s.start), key=lambda g: (g.day, g.game))
    return mine, record.forecasters(done, s.start, model, _joint(e, mine, sealed))


def track_record(e: Edition, s: Season, capture: Path) -> Made:
    done, played = games(e, s, capture)
    rebuilt, sealed = _forecasts(e, done, s.start)
    return record.track_record(
        done, s.start, rebuilt, {g: _pair(v) for g, v in sealed.items()},
        played, {g for g, v in sealed.items() if v["signed"]},
        _joint(e, [g for g in done if g.season == s.start], sealed),
    )  # fmt: skip


def yardsticks(e: Edition, s: Season) -> tuple[Made | None, Made | None]:
    """The market totals and the ratings table. Rows are joined only if made from the same files."""
    market = benchmark(e.root, "market", s.start)
    board = benchmark(e.root, "impact", f"{s.start}-{(s.start + 1) % 100:02d}")
    if board and board.get("scale") != scale.PAIR:
        board = None  # it scored ratings that the site no longer shows
    now = sha256_file(e.export / "manifest.json")
    # Its windows may end on another day, or be from before the overlap rule.
    if market and (market.get("edition") != now or market.get("schema") != 2):
        market = {**market, "windows": None, "bench": None}
    if board and board.get("edition") != now:
        board = {**board, "margins": None, "margins_why": "it was not made for this update"}
    held = (market or {}).get("bench")
    same = (held or {}).get("hib_sha256")
    if held and held.get("scale") != scale.PAIR:
        same = None
    if held and same and board and board.get("margins") and board.get("hib_sha256") == same:
        # a window that may not show the close keeps its other rows, on all their games
        priced = {k: w for k, w in held["windows"].items() if w["rows"]}
        board = {**board, "margins": {**board["margins"], **priced}}
    if market:
        market = {k: v for k, v in market.items() if k != "bench"}
    return market, board


def benchmark(root: Path, name: str, season: int | str) -> Made | None:
    """A yardstick that its own program wrote: totals, never single lines or others' ratings."""
    path = root / f"benchmarks/{name}.json"
    if not path.exists():
        return None
    page: Made = json.loads(path.read_text(encoding="utf-8"))
    return page if page["season"] == season else None


def chances(e: Edition, listed: list[Made]) -> tuple[dict[str, Made], dict[str, bytes]]:
    """Each game's players with their ranges, and the draws that answer questions about them."""
    from bil.evaluation.m12_live_season import load

    games = {g["game_id"]: g for g in e.table("games")}
    minutes = {(p["game_id"], p["player_id"]): p for p in e.table("players")}
    known = {p["id"] for p in listed}
    pages, files = {}, {}
    for i, held in load(e.file("props", "props.pkl")).items():
        d = props.Draws(held["data"], held["players"], held["draws"])
        people = []
        for p in held["players"]:
            row = minutes[i, p]
            if row["minutes"] >= props.PLAYS:
                people.append({
                    "id": p, "name": row["player"], "linked": p in known,
                    "side": "home" if row["team_id"] == games[i]["home_team_id"] else "away",
                    "minutes": round(row["minutes"], 1), **props.summary(d, p),
                })  # fmt: skip
        pages[i] = {"id": i, "home": games[i]["home"], "away": games[i]["away"], "draws": d.draws,
                    "order": held["players"], "players": people}  # fmt: skip
        files[i] = held["data"]
    if pages.keys() != games.keys():
        raise SourceError("the draws are for other games than the export")
    return pages, files


def build(root: Path, now: datetime) -> Path:
    """One new site folder. It appears whole or not at all."""
    e = Edition.open(root)
    capture = e.capture()
    s = season(capture, e.day)
    listed, people, recent = players(e, s, capture)
    target = root / "site" / now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    private_output(target)
    receipt = e.export / "manifest.tsr"
    meta = {
        "id": target.name, "schema": SCHEMA, "synthetic": False, "label": e.manifest["label"],
        "season": f"{s.start}-{(s.start + 1) % 100:02d}", "opening": s.opening.isoformat(),
        **{k: e.manifest[k] for k in ("day", "as_of", "written_at", "data_through", "clock_given")},
        "model": MODEL_NAMES.get(e.manifest["model"], e.manifest["model"]),
        "version": e.manifest["source_tree"][:8], "export": e.export.name,
        "manifest_sha256": sha256_file(e.export / "manifest.json"), "sources": SOURCES,
        "signed": signature(e.export),
        "receipt_sha256": sha256_file(receipt) if receipt.exists() else None,
    }  # fmt: skip
    schedule, minutes = finished(e, capture)
    results = teams.standings(schedule)
    for team in results.values():
        for g in team["games"]:
            g["opponent"] = s.teams[g["opponent"]]["abbreviation"]
    style_map = explain_players(e, s, capture, listed, people, results, minutes)
    held = roster.page(
        scale.roster(json.loads(e.file("playout", "roster.json").read_text())), e.day.isoformat(), listed,
        [s.teams[t]["abbreviation"] for t in sorted(s.teams)],
    )  # fmt: skip
    wins(held, listed, people, e.table("impact"))
    slate, today = forecasts(e)
    stats = fantasy.rows(
        e, listed, {i: t["abbreviation"] for i, t in s.teams.items()},
        fantasy.offensive_boards(capture),
    )  # fmt: skip
    odds, draws = chances(e, listed)
    live, replays = tonight.page(
        e.table("games"), json.loads(e.file("replays", "inplay.json").read_text()), schedule,
        {i: t["abbreviation"] for i, t in s.teams.items()},
    )  # fmt: skip
    market, board = yardsticks(e, s)
    grouped = team_pages(e, s, listed, results, minutes)
    pages: dict[str, Any] = {
        "players": {
            "days": recent,
            "players": listed,
            "last": f"{s.start - 1}–{s.start % 100:02d}",
        },
        "record": track_record(e, s, capture) | {"market": market},
        "impact": {"board": board},
        "teams": grouped,
        "games": slate,
        "fantasy": {"players": stats, "alerts": fantasy.alerts(e, stats)},
        "schedule": {"games": fantasy.tips(capture, e.day)},
        "season": season_page.page(e, listed, s.teams, results),
        "roster": held,
        "styles": style_map,
        "movers": movers.page(listed, people, today, e.day.isoformat()),
        "inplay": live,
        **explore.pages(listed, people, grouped["teams"], e.day.isoformat()),
        **{f"replays/{i}": p for i, p in replays.items()},
        **{f"props/{i}": p for i, p in odds.items()},
        **{f"games/{i}": g for i, g in today.items()},
        **{f"players/{i}": p for i, p in people.items()},
    }
    staging = target.with_name(f".{target.name}")
    shutil.rmtree(staging, ignore_errors=True)
    for folder in ("players", "games", "props", "replays", "explore"):
        (staging / folder).mkdir(parents=True)
    for name, page in pages.items():
        text = json.dumps(page, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        (staging / f"{name}.json").write_text(text + "\n", encoding="utf-8")
    for name, data in draws.items():
        (staging / f"props/{name}.bin").write_bytes(data)
    # The web server refuses a file that is not the one listed here (#891).
    files = {str(p.relative_to(staging)): sha256_file(p) for p in sorted(staging.rglob("*.*"))}
    (staging / "files.json").write_text(json.dumps(files, indent=0) + "\n")
    meta["files_sha256"] = sha256_file(staging / "files.json")
    (staging / "edition.json").write_text(json.dumps(meta, ensure_ascii=False) + "\n", "utf-8")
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
