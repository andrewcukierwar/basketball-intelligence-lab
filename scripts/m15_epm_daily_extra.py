"""Play-in games, cup finals and the newest games for the daily EPM replica (#1047).

    python scripts/m15_epm_daily_extra.py {possessions,rows,check} SOURCES EXTRA

SOURCES is the replica's list of local paths before these games. EXTRA holds ``games.json`` (the
games to add), ``pbp`` (play-by-play with lineups by season, SportsDataverse ``nba_stats_pbp``) and
``json`` (box scores, tracking, hustle and matchups by game, ``hoopR-nba-stats-raw``, one commit).
``possessions`` and ``rows`` write season panels and player-games with the new games added, and
``sources.json`` to use in place of SOURCES. Games the panels lack are built as well, and those that
miss the box score's points or its plus-minus (``box`` in SOURCES) if building them again comes
closer. ``check`` builds games already held and compares. All data stays private. No NBA host is
contacted and no EPM value is read.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any

import duckdb
import m15_epm_daily_inputs as inputs
import numpy as np
import pandas as pd
import pyarrow as pa  # type: ignore[import-untyped]

from bil.data import player_games, stats_mirror

Panel = dict[str, np.ndarray]
SEATS = [f"{s}_player_{i}" for s in ("off", "def") for i in range(1, 6)]
# The panels' league rates: a free throw, a three
FREE, THREE = 0.76, 1.065
OFF = 4  # points a game's possessions may miss of the box score; technical free throws are left out
ASTRAY, BETTER = 1.5, 0.7  # points of plus-minus a player may miss by; a new version's share of it
LINES = ("idx", "ft", "base", "off", "defn")  # a panel's columns with one row per lineup


def seconds(clock: pd.Series) -> np.ndarray:
    part = clock.str.extract(r"PT(\d+)M([\d.]+)S").astype(float)
    out: np.ndarray = (part[0] * 60 + part[1]).to_numpy()
    return out


def panel(files: list[Path], games: list[int], regular: bool | None = None) -> Panel:
    """Possessions of some games in the layout of the season panels.

    ``regular`` overrides what the game number says of the season type."""
    names = ", ".join(SEATS)
    d = duckdb.sql(f"""SELECT game_id::BIGINT g, possession_number q, period, clock, order_index,
            person_id, team_id, points_total, score_home, score_away, event_type, shot_value,
            is_made_shot, is_missed_shot, is_free_throw, ft_kind, {names}
        FROM read_parquet({[str(f) for f in files]}, union_by_name=true)
        WHERE game_id::BIGINT IN ({", ".join(map(str, games))}) AND off_player_1 IS NOT NULL
        ORDER BY g, order_index""").df()  # fmt: skip
    # A game in which some play lacks a player on the floor is left out
    d = d[~d.g.isin(d.g[d[SEATS].isna().any(axis=1)])].reset_index(drop=True)
    seat = d[SEATS].to_numpy(np.int64)
    acts = d[d.person_id.gt(1_000) & d.person_id.lt(1_610_000_000) & d.team_id.gt(0)]
    team = acts.groupby(["g", "person_id"]).team_id.agg(lambda s: s.mode().iat[0]).to_dict()
    both = acts.groupby("g").team_id.agg(lambda s: int(sum(set(s)))).to_dict()
    first = np.r_[True, (np.diff(d.g) != 0) | (np.diff(d.q) != 0)]
    of = np.cumsum(first) - 1
    n = int(of[-1]) + 1
    g = d.g.to_numpy()[first]
    ot = np.zeros(n, np.int64)
    dt = np.zeros(n, np.int64)
    for i, row in zip(np.arange(n), np.flatnonzero(first), strict=True):
        a = [team.get((g[i], p), 0) for p in seat[row]]
        ot[i], dt[i] = (max(set(s) - {0}, key=s.count, default=0) for s in (a[:5], a[5:]))
        if not (ot[i] and dt[i]):  # five who never appear in the plays: the game's other team
            ot[i], dt[i] = ot[i] or both[g[i]] - dt[i], dt[i] or both[g[i]] - ot[i]
    side = d.team_id.to_numpy() == ot[of]
    # Free throws of technical fouls are nobody's possession
    free = (d.is_free_throw.fillna(False) & d.ft_kind.ne("technical")).to_numpy(bool)
    made, missed = (d[k].fillna(False).to_numpy(bool) for k in ("is_made_shot", "is_missed_shot"))
    good = d.points_total.fillna(0).to_numpy() > 0
    value = np.where(free, 1, d.shot_value.fillna(0).to_numpy())
    pts = np.where((made | (free & good)) & side, value, 0)
    three = (made | missed) & (value == 3) & side
    lucky = np.where(free & side, FREE - pts, 0) + np.where(three, THREE - pts, 0)
    total, luck = (np.bincount(of, x, n) for x in (pts, lucky))
    fga, fta = (np.bincount(of, x & side, n) for x in (made | missed, free))
    ftm = np.bincount(of, np.where(free, pts, 0), n)
    # Home and the score before
    home_team = _home(d, value, made | (free & good))
    home = np.where(ot == np.array([home_team[k] for k in g]), 1.0, -1.0)
    run = np.cumsum(home * total) - home * total
    opens = np.maximum.accumulate(np.where(np.r_[True, np.diff(g) != 0], np.arange(n), 0))
    margin = (run - run[opens]) * home
    per = d.period.to_numpy()[first]
    reg = np.array([str(k).zfill(10)[2] not in "4" for k in g]) if regular is None else np.full(n, regular)  # fmt: skip
    neutral = np.array([str(k).zfill(10)[2] == "6" for k in g])
    home = np.where(neutral, 0.0, home)
    ctx = np.column_stack([home, margin, per == 2, per == 3, per == 4, per > 4, ~reg, ~reg * home])
    actual, plain = 100.0 * total, 100.0 * (total + luck)
    empty = (fga + fta) == 0
    tov, reb = -110.0 * empty, 110.0 * (fga + 0.44 * fta + empty - 1.0)
    ft = 100.0 * (ftm - 1.1 * 0.44 * fta)
    y = np.column_stack(
        [actual, plain, (actual + plain) / 2, actual - tov - reb - ft, tov, reb, ft]
    )
    # A possession with substitutions is shared by its lineups, by time or else by plays
    left = seconds(d.clock)
    gone = np.r_[-np.diff(left), 0.0]
    gone = np.where(np.r_[of[1:] == of[:-1], False], np.maximum(gone, 0), 0) + 1e-3
    change = first | np.r_[True, (np.diff(seat, axis=0) != 0).any(1)]
    part = np.cumsum(change) - 1
    held = np.bincount(part, gone)
    idx = of[change]
    return {
        "gid": g, "reg": reg, "ctx": ctx, "ot": ot, "dt": dt, "idx": idx,
        "base": held / np.bincount(idx, held)[idx], "Y": y,
        "off": seat[change][:, :5], "defn": seat[change][:, 5:],
    }  # fmt: skip


def _home(d: pd.DataFrame, value: np.ndarray, scored: np.ndarray) -> dict[int, int]:
    """The team whose points move the home score."""
    s = d[scored & (value > 0)]
    now = pd.to_numeric(s.score_home, errors="coerce")
    before = now.groupby(s.g).shift().fillna(0)
    hit = s[(now > before).to_numpy()]
    return {int(k): int(v) for k, v in hit.groupby("g").team_id.agg(lambda t: t.mode().iat[0]).items()}  # fmt: skip


def extended(old: Panel, new: Panel) -> Panel:
    """Possessions of new games put behind a season's; their lineups point at the new places."""
    shift = {"idx": len(old["gid"])}
    return {k: np.concatenate([old[k], (new[k] + shift.get(k, 0)).astype(old[k].dtype)]) if new[k].dtype != bool
            else np.concatenate([old[k], new[k]]) for k in old}  # fmt: skip


def points(path: str) -> dict[int, float]:
    """Points of both teams by game, from the player-games."""
    with np.load(path) as z:
        made = 2 * z["n_two_pct"] + 3 * z["n_three_pct"] + z["n_ft_pct"]
        s = pd.Series(np.nan_to_num(made) * (z["m"] > 0)).groupby(z["game"]).sum()
    return {int(k): float(v) for k, v in s.items()}


def broken(old: Panel, box: dict[int, float], season: int) -> list[int]:
    """Games of a season that were played, but whose possessions are missing or far off in points."""
    held = pd.Series(old["Y"][:, 0] / 100).groupby(old["gid"]).sum()
    here = [g for g in box if 2000 + g // 100_000 % 100 == season and g // 10_000_000 in (2, 4)]  # fmt: skip
    return [g for g in here if g not in held.index or abs(held[g] - box[g]) > OFF]


def official(path: str) -> pd.Series:
    """The box score's plus-minus by player-game."""
    d = duckdb.sql(f"""SELECT game_id::BIGINT * {inputs.GAME} + player_id::BIGINT k, plus_minus
        FROM '{path}' WHERE played_ms > 0 AND plus_minus IS NOT NULL""").df()
    return d.set_index("k").plus_minus.astype(float)


def misplaced(p: Panel, box: pd.Series) -> pd.Series:
    """Mean miss of the official plus-minus by game: are the right players on the floor?"""
    line = p["idx"]
    scored = np.repeat(p["Y"][line, 0] * p["base"] / 100, 5)
    game = p["gid"][line].astype(np.int64)[:, None] * inputs.GAME
    own, other = (pd.Series(scored).groupby((game + p[k]).ravel()).sum() for k in ("off", "defn"))
    plus = own.sub(other, fill_value=0)
    miss = (plus - box.reindex(plus.index)).abs().dropna()
    out: pd.Series = miss.groupby(miss.index.to_numpy() // inputs.GAME).mean()
    return out


def without(p: Panel, games: list[int]) -> Panel:
    """Possessions without some games."""
    keep = ~np.isin(p["gid"], games)
    place = np.cumsum(keep) - 1
    line = keep[p["idx"]]
    out = {k: v[keep] if len(v) == len(keep) and k not in LINES else v[line] for k, v in p.items()}
    return out | {"idx": place[p["idx"][line]].astype(p["idx"].dtype)}


def possessions(src: dict[str, Any], extra: Path) -> None:
    """Season panels with the games of ``games.json``. ``late_panel`` replaces this season's.

    Games the panels lack or have broken are built again as well, if that comes closer."""
    box = points(src["rows"])
    plus = official(src["box"])
    folder = extra / "panels"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    dates = days(src)
    wanted = json.loads((extra / "games.json").read_text())
    for path in sorted(Path(src["panels"]).glob("*.npz")):
        y = int(path.stem)
        path = Path(src["late_panel"]) if y == inputs.LAST - 1 else path
        with np.load(path) as z:
            old = {k: z[k] for k in z.files}
        have = set(np.unique(old["gid"]).tolist())
        plays = extra.parent / "pbp" / f"nba_play_by_play_{y + 1}.parquet"
        games = [g for g in wanted if 2000 + g // 100_000 % 100 == y and g not in have]
        bad = broken(old, box, y) if plays.exists() else []
        astray = misplaced(old, plus)
        astray = astray[astray > ASTRAY].drop(bad, errors="ignore")
        bad += astray.index.tolist() if plays.exists() else []
        if not games and not bad:
            (folder / f"{y}.npz").symlink_to(path)
            continue
        new = panel([plays], games + bad)
        total = pd.Series(new["Y"][:, 0] / 100).groupby(new["gid"]).sum()
        fine = [g for g in bad if g in total.index and g in box and abs(total[g] - box[g]) <= OFF]
        now = misplaced(new, plus)
        fine = [g for g in fine if g not in astray.index or now.get(g, np.inf) < BETTER * astray[g]]  # fmt: skip
        new = without(new, [g for g in bad if g not in fine])
        old = without(old, fine)
        new["day"] = np.array([dates[g] + inputs.EPOCH for g in new["gid"].tolist()])
        new["ft"] = new["base"]
        np.savez(folder / f"{y}.npz", **extended(old, new))  # type: ignore[arg-type]
        print(y, len(games), "games and", len(fine), "of", len(bad), "missing or broken ones,", len(new["gid"]), "possessions", flush=True)  # fmt: skip


def days(src: dict[str, Any]) -> dict[int, int]:
    """Day of every game since 1990, from the hustle table."""
    d = duckdb.sql(f"""SELECT DISTINCT game_id::BIGINT, date_diff('day', DATE '1990-01-01',
        game_date::DATE) FROM '{src["hustle"]}'""").fetchall()
    return {int(g): int(day) for g, day in d}


BOX = {"pts": "points", "fg3a": "threePointersAttempted", "fg3m": "threePointersMade",
       "fga": "fieldGoalsAttempted", "fgm": "fieldGoalsMade", "ftm": "freeThrowsMade",
       "fta": "freeThrowsAttempted", "oreb": "reboundsOffensive", "dreb": "reboundsDefensive",
       "tov": "turnovers", "ast": "assists", "stl": "steals", "blk": "blocks", "pf": "foulsPersonal"}  # fmt: skip


def boxes(extra: Path, games: list[int], dates: dict[int, int]) -> pd.DataFrame:
    """Box scores in the layout of the source bundle's game logs."""
    rows = []
    for g in games:
        box = json.loads((extra / "json/boxscoretraditionalv3" / f"{g:010d}.json").read_text())["boxScoreTraditional"]  # fmt: skip
        for side in ("homeTeam", "awayTeam"):
            for p in box[side]["players"]:
                m, _, sec = (p["statistics"]["minutes"] or "0:00").partition(":")
                rows.append({"season_end": 2001 + g // 100_000 % 100, "game_date": pd.Timestamp("1990-01-01") + pd.Timedelta(days=dates[g]),
                             "game_id": g, "team_id": box[side]["teamId"], "player_id": p["personId"],
                             "home": side == "homeTeam", "is_playoffs": False, "m": int(m) + int(sec or 0) / 60,
                             **{k: p["statistics"][v] for k, v in BOX.items()}})  # fmt: skip
    return pd.DataFrame(rows)


def matched(extra: Path, games: list[int]) -> pd.DataFrame:
    parts = []
    for g in games:
        path = f"{2001 + g // 100_000 % 100}/{g:010d}.json"
        payload = json.loads((extra / "json/boxscorematchupsv3" / f"{g:010d}.json").read_text())
        parts += list(stats_mirror.matchup_rows(path, payload))
    return pd.DataFrame(parts)


def table(src: dict[str, Any], extra: Path, games: list[int]) -> pd.DataFrame:
    """The new games in the player-games table, by the builder that made the others."""
    dates = days(src)
    files = list((extra / "panels").glob("*.npz"))
    with duckdb.connect() as db:
        db.execute(
            f"CREATE TABLE logs AS SELECT * FROM '{src['late_logs']}' WHERE season_end > 2017"
        )
        if ours := [g for g in games if g // 10_000_000 != 2]:
            db.register("box", boxes(extra, ours, dates))
            db.execute("INSERT INTO logs BY NAME SELECT * FROM box WHERE m > 0")
        parts = [player_games.possessions(f, int(f.stem) + 1) for f in files if int(f.stem) > 2016]
        db.register("lineups", pa.concat_tables(parts))
        db.execute("CREATE TABLE floor AS SELECT * FROM lineups")
        key, seen = inputs.tracking(extra / "json/boxscoreplayertrackv3", TRACK.values())
        frame = pd.DataFrame(seen, columns=list(TRACK)).assign(game_id=key // inputs.GAME, player_id=key % inputs.GAME)  # fmt: skip
        db.register("track", frame)
        db.execute(f"""CREATE TABLE effort AS SELECT game_id::BIGINT game_id, person_id player_id,
            {", ".join(f"hus_{c} AS {c}" for c in player_games.HUSTLED)} FROM '{src["hustle"]}'
            WHERE hus_contested_shots IS NOT NULL""")
        db.register("pairs", matched(extra, games).astype({"game_id": int}))
        player_games.assemble(db)
        return db.execute(f"SELECT * FROM player_games WHERE game_id IN ({', '.join(map(str, games))})").df()  # fmt: skip


TRACK = {"distance": "distance", "touches": "touches", "passes": "passes",
         "second_assists": "secondaryAssists", "oreb_chances": "reboundChancesOffensive",
         "dreb_chances": "reboundChancesDefensive", "rim_fgm": "defendedAtRimFieldGoalsMade",
         "rim_fga": "defendedAtRimFieldGoalsAttempted"}  # fmt: skip


def twos(files: list[Path], games: list[int]) -> pd.DataFrame:
    """Twos at the rim (within four feet) and from farther out, by player-game."""
    return duckdb.sql(f"""SELECT game_id::BIGINT game_id, person_id player_id,
            count(*) FILTER (near) rim, count(*) FILTER (near AND made) rim_made,
            count(*) FILTER (NOT near) mid, count(*) FILTER (NOT near AND made) mid_made
        FROM (SELECT *, sqrt(x_legacy**2 + y_legacy**2) <= 40 AS near, is_made_shot AS made
            FROM read_parquet({[str(f) for f in files]}, union_by_name=true)
            WHERE (is_made_shot OR is_missed_shot) AND shot_value = 2
                AND game_id::BIGINT IN ({", ".join(map(str, games))})) GROUP BY 1, 2""").df()  # fmt: skip


def rows(src: dict[str, Any], extra: Path, games: list[int]) -> Panel:
    """Player-games of ``games`` in the layout of the replica's rows."""
    t = table(src, extra, games)
    files = sorted((extra.parent / "pbp").glob("*.parquet"))
    t = t.merge(twos(files, games), how="left", on=["game_id", "player_id"]).fillna({"rim": 0, "rim_made": 0, "mid": 0, "mid_made": 0})  # fmt: skip
    for k in ("rim", "mid"):
        t[f"n_{k}_rate"], t[f"d_{k}_rate"] = t[k], t.d_two_rate
        t[f"n_{k}_pct"], t[f"d_{k}_pct"] = t[f"{k}_made"], t[k]
    t["n_guarded_points"] = 2 * t.n_guarded_two_pct + 3 * t.n_guarded_three_pct
    t["d_guarded_points"] = t.d_guarded_turnovers
    t["day"] = (pd.to_datetime(t.game_date) - pd.Timestamp("1990-01-01")).dt.days
    t = t.rename(columns={"season_end": "season", "game_id": "game", "team_id": "team",
                          "opponent_id": "opponent", "player_id": "player", "is_playoffs": "playoffs"})  # fmt: skip
    t["poss"], t["min_t30"], t["base"] = t.off_poss + t.def_poss, np.nan, -1
    # Who a player is comes from his nearest game of the season
    with np.load(src["rows"]) as z:
        old = {k: z[k] for k in z.files}
    at = np.lexsort((old["day"], old["season"], old["player"]))
    who = old["player"][at].astype(np.int64) * 10_000 + old["season"][at]
    want = t.player.to_numpy(np.int64) * 10_000 + t.season.to_numpy()
    i = np.maximum(np.searchsorted(who, want, side="right") - 1, 0)
    known = who[i] == want
    print(
        "player-games", len(t), "of players without another game that season", int((~known).sum())
    )
    t, i = t[known], at[i[known]]
    out = {k: t[k].to_numpy().astype(old[k].dtype) for k in old if k not in ("traits", "age")}
    out["traits"] = old["traits"][i]
    out["age"] = old["age"][i] + (out["day"] - old["day"][i]) / 365.25
    return out


def add(src: dict[str, Any], extra: Path) -> None:
    wanted = json.loads((extra / "games.json").read_text())
    new = rows(src, extra, wanted)
    with np.load(src["rows"]) as z:
        both = {k: np.concatenate([z[k], new[k]]) for k in z.files}
    # Listed rows of games since played give way to what happened
    played = inputs.rows_of(new["game"] * inputs.GAME + new["player"], both["game"] * inputs.GAME + both["player"]) >= 0  # fmt: skip
    keep = ~played | (np.arange(len(played)) >= len(played) - len(new["game"]))
    order = np.flatnonzero(keep)[np.lexsort((both["day"][keep], both["player"][keep]))]
    np.savez(extra / "rows.npz", **{k: v[order] for k, v in both.items()})
    print("rows", len(order), "of", len(played))
    folder = extra / "tracking"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    for f in [*Path(src["late_tracking"]).glob("*.json"), *(extra / "json/boxscoreplayertrackv3").glob("*.json")]:  # fmt: skip
        if not (folder / f.name).exists():
            (folder / f.name).symlink_to(f)
    d = matched(extra, [g for g in wanted if g // 100_000 % 100 == inputs.LAST - 2001])
    files = " UNION ALL BY NAME ".join(f"SELECT game_id::BIGINT g FROM '{p}'" for p in src["pairs"])
    held = duckdb.sql(f"SELECT DISTINCT g FROM ({files})").df().g
    d = d[~d.game_id.astype(int).isin(held)]  # a game counts once
    d.astype({"game_id": int}).to_parquet(extra / "matchups.parquet", index=False)
    plays = extra / "plays.json"
    plays.write_text(json.dumps([g for g in wanted if g // 100_000 % 100 != inputs.LAST - 2001]))
    pbp = extra.parent / "pbp"
    made = src | {"rows": str(extra / "rows.npz"), "panels": str(extra / "panels"),
                  "late_tracking": str(folder), "pairs": [*src["pairs"], str(extra / "matchups.parquet")],
                  "late_plays": str(pbp / f"nba_play_by_play_{inputs.LAST}.parquet"),
                  "more_plays": [str(pbp), str(plays)]}  # fmt: skip
    (extra / "sources.json").write_text(json.dumps(made, indent=1))


def check(src: dict[str, Any], extra: Path) -> None:
    """Games already held, built again."""
    with np.load(Path(src["panels"]) / "2025.npz") as z:
        old = {k: z[k] for k in ("gid", "Y", "ctx", "ot", "idx", "base", "off", "defn")}
    games = [k for k in np.unique(old["gid"]).tolist() if k // 100_000 == 425 or k % 40 == 0]
    new = panel([extra.parent / "pbp" / "nba_play_by_play_2026.parquet"], games)
    a, b = (np.unique(p["gid"], return_counts=True) for p in (old, new))
    count = dict(zip(a[0].tolist(), a[1].tolist(), strict=True))
    same = [k for k, c in zip(b[0].tolist(), b[1].tolist(), strict=True) if count[k] == c]
    print(len(games), "games; with as many possessions", len(same))
    # The panels are in order of day, these in order of game
    i, j = (np.argsort(p["gid"], kind="stable") for p in (old, new))
    i, j = i[np.isin(old["gid"][i], same)], j[np.isin(new["gid"][j], same)]
    print("possessions", len(i), "same offense", round(float((old["ot"][i] == new["ot"][j]).mean()), 4))  # fmt: skip
    for k, name in enumerate(("points", "without luck")):
        print(name, "equal", round(float(np.isclose(old["Y"][i, k], new["Y"][j, k], atol=0.02).mean()), 4),
              "means", old["Y"][i, k].mean().round(2), new["Y"][j, k].mean().round(2))  # fmt: skip
    print("home, margin equal", np.isclose(old["ctx"][i][:, :2], new["ctx"][j][:, :2]).mean(0).round(4))  # fmt: skip
    points = [
        pd.Series(p["Y"][:, 0] / 100).groupby(p["gid"]).agg(["size", "sum"]) for p in (old, new)
    ]
    d = points[1].join(points[0], rsuffix=" old")
    print("a game: possessions off by", (d["size"] - d["size old"]).describe()[["mean", "min", "max"]].round(2).tolist(),
          "points off by", (d["sum"] - d["sum old"]).describe()[["mean", "min", "max"]].round(2).tolist())  # fmt: skip
    on = []
    for p in (old, new):
        use = np.isin(p["gid"][p["idx"]], games)
        who = p["gid"][p["idx"][use]][:, None].astype(np.int64) * inputs.GAME + p["off"][use]
        on.append(pd.Series(np.repeat(p["base"][use], 5)).groupby(who.ravel()).sum())
    both = pd.concat(on, axis=1).fillna(0)
    miss = both[0] - both[1]
    print("player-games", len(both), "possessions on offense: mean", both.mean().round(3).tolist(), "typical miss", round(float((miss**2).mean() ** 0.5), 3))  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mode", choices=("possessions", "rows", "check"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("extra", type=Path)
    a = parser.parse_args()
    src = json.loads(a.sources.read_text())
    {"possessions": possessions, "rows": add, "check": check}[a.mode](src, a.extra)


if __name__ == "__main__":
    main()
