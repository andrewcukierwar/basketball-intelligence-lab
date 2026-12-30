"""The replica's game forecasts of 2026-27 beside EPM's published ones (#1047).

    python scripts/m15_replica_games27.py UPSTREAM FIDELITY TONIGHT FORECASTS OUT

Ratings of the morning times expected minutes, home less away, with home court and rest. The minutes
are half our T-30 model's and half EPM's kind, rebuilt from earlier games, which count fully at a team's
first game (``trimmed``). The game layer moves every skill by what tonight's opponent allows, values
the change with the same SPM weights as a change of the prior, and solves the day's RAPM around it
(TONIGHT, from ``m15_replica_tonight.py``). The minutes' mix was chosen on EPM's forecasts of this
season. All weights are fitted on our margins of 2021-22 to 2023-24 only.
EPM's forecasts serve as a yardstick (ADR-0148). Reads only EPM and own columns of FORECASTS, never a
market column (ADR-0084). ``--older`` also compares the forecasts of 2024-26 with EPM's of the time,
probably from an earlier version of its model; margins of 2024-26 are not read. Prints aggregates only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from bil.data.player_games import SHARES
from bil.models import skills_1047 as sc

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = "data/processed/game-context-v4-coach-two-column-r3/game_context.parquet"
FITTED, NOW = (2022, 2023, 2024), 2027
SEALED = (2025, 2026)  # their margins stay unread
LATER = pd.Timestamp("2026-11-20")
#: The layer before: tonight's opponent beside the RAPM, a point of it worth half a point of rating
SHARE = 0.5
DRAWS = 10_000
OPENING = 3.0  # games in which the extra weight of listed minutes falls to a third
PUBLISHED = {"game_id": "game", "epm_pred_home_margin_exact": "EPM", "epm_pred_total": "EPM total",
             "apex_v3_pred_home_margin": "APEX", "jalen_v1_pred_home_margin": "JALEN"}  # fmt: skip


def facing(rate: dict[str, np.ndarray], terms: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """The skills against tonight's opponent, who moves counts by a factor and shares by a sum."""
    out = {k: sc.faced(v, terms[k], k in SHARES) if k in terms else v for k, v in rate.items()}
    ratio = out["two_rate"] / rate["two_rate"]
    more = out["two_pct"] - rate["two_pct"]
    for k in ("rim", "mid"):  # as all twos
        out[f"{k}_rate"], out[f"{k}_pct"] = rate[f"{k}_rate"] * ratio, rate[f"{k}_pct"] + more

    def scored(v: dict[str, np.ndarray]) -> np.ndarray:
        return np.asarray(2 * v["two_rate"] * v["two_pct"] + 3 * v["three_rate"] * v["three_pct"] + v["ft_rate"] * v["ft_pct"])  # fmt: skip

    out["points"] = rate["points"] + scored(out) - scored(rate)
    return out


def kept(tonight: Path, fidelity: Path, seasons: tuple[int, ...]) -> np.ndarray:
    """What the day's RAPM leaves of tonight's opponent, both sides together, in the order of the rows."""
    r = np.load(fidelity / "rows.npz")
    out = np.full(len(r["season"]), np.nan)
    for s in seasons:
        with np.load(tonight / f"through-{s}.npz") as z:
            own = int(np.flatnonzero(z["pulls"] == 1)[0])  # the pull of the ratings themselves
            out[z["row"]] = z["value"][:, own, 0].sum(1)  # the opponent comes first
            daily = np.load(fidelity / f"daily-{s}.npy")[np.searchsorted(np.flatnonzero(r["season"] == s), z["row"])]  # fmt: skip
            if not np.allclose(z["rating"][:, own], daily, atol=1e-6):
                raise ValueError(f"the shifts of {s} belong to other ratings")
    made: np.ndarray = out[np.isin(r["season"], seasons) & (r["base"] >= 0)]
    if np.isnan(made).any():
        raise ValueError("a game has no shift")
    return made


def beside_it(tonight: Path, fidelity: Path, seasons: tuple[int, ...]) -> np.ndarray:
    """What tonight's opponent does to the priors, both sides together, in the order of the rows."""
    r = np.load(fidelity / "rows.npz")
    out = np.full(len(r["season"]), np.nan)
    with np.load(tonight / "shifts.npz") as z:
        out[z["row"]] = z["value"][:, 0].sum(1)
    made: np.ndarray = out[np.isin(r["season"], seasons) & (r["base"] >= 0)]
    if np.isnan(made).any():
        raise ValueError("a game has no shift")
    return made


def listed(upstream: Path, seasons: tuple[int, ...]) -> pd.DataFrame:
    """Who is expected in a game half an hour before it, for which team and how long."""
    of = ", ".join(map(str, seasons))
    return duckdb.sql(f"""SELECT l.game_id::BIGINT game, l.player_id, l.team_id, l.min_t30 m, l.p_play, l.cond_min, h.home,
            l.game_date::TIMESTAMP gd, l.season_end season
        FROM (SELECT * FROM '{upstream}/minutes_v2_2027.parquet' WHERE season_end IN ({of}) AND min_t30 > 0
            AND NOT is_playoffs
            QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1) l
        JOIN (SELECT DISTINCT game_id, team_id, home FROM '{upstream}/logs_2027.parquet') h
            ON h.game_id = l.game_id AND h.team_id = l.team_id""").df()


def dated(t: pd.DataFrame, r: dict[str, np.ndarray]) -> pd.DataFrame:
    """The lists with the day of each game as the rows have it, and which one of his day is a player's own.

    A row belongs to the team a player then played for. Nobody knows that before the game, so of two
    lists on a day the one with more minutes is his, and nothing here looks at the game of his row.
    """
    games, first = np.unique(r["game"], return_index=True)
    at = np.minimum(np.searchsorted(games, t.game), len(games) - 1)
    if not np.array_equal(games[at], t.game):
        raise ValueError("a listed game has no rows")
    t = t.assign(day=r["day"][first[at]])
    best = t.sort_values(["m", "team_id"], ascending=[False, True]).drop_duplicates(["player_id", "day"]).index  # fmt: skip
    return t.assign(own=t.index.isin(best))


def table(upstream: Path, fidelity: Path, shift: np.ndarray, chosen: tuple[int, ...]) -> pd.DataFrame:  # fmt: skip
    """One row a player and game: side, minutes, ratings and tonight's shift, all as before the game."""
    r = np.load(fidelity / "rows.npz")
    whole = np.zeros(len(r["season"]))
    before = r["base"] >= 0  # the other rows are mornings without a game
    whole[np.isin(r["season"], chosen) & before] = shift
    ahead = np.load(fidelity / "minutes.npy")
    parts = []
    for s in chosen:
        at = r["season"] == s
        v = np.load(fidelity / f"daily-{s}.npy")[before[at]]
        at &= before
        parts.append(pd.DataFrame({"day": r["day"][at], "player_id": r["player"][at], "o": v[:, 0], "d": v[:, 1], "tonight": whole[at], "ahead": ahead[at]}))  # fmt: skip
    t = dated(listed(upstream, chosen), {k: r[k] for k in ("game", "day")})
    t = t.merge(pd.concat(parts), on=["day", "player_id"], how="left", validate="many_to_one")
    t["tonight"] = t.tonight.where(t.own, 0.0)
    # The logs of a few old games do not say which side was at home
    t = t[~t.game.isin(t.game[t.home.isna()].unique())]
    t = t.assign(before=opened(t))
    return t.assign(m30=t.m, m=trimmed(t))


def about(upstream: Path, root: Path) -> pd.DataFrame:
    """Home court, rest and the margin; the latter is missing for 2024-26."""
    return duckdb.sql(f"""WITH g AS (SELECT DISTINCT season_end, game_id::BIGINT game, team_id, home, game_date::DATE d
            FROM '{upstream}/logs_2027.parquet'),
        r AS (SELECT *, coalesce(d - lag(d) OVER (PARTITION BY team_id ORDER BY d) = 1, false)::INT b2b FROM g),
        y AS (SELECT game_id::BIGINT game, sum(CASE WHEN home THEN pts ELSE -pts END) y FROM '{upstream}/logs_2027.parquet'
            WHERE season_end NOT IN {SEALED} GROUP BY 1)
        SELECT h.game, 1 - coalesce(n.neutral, 0) court, a.b2b - h.b2b rest, y.y
        FROM r h JOIN r a ON a.game = h.game AND NOT a.home AND h.home LEFT JOIN y ON y.game = h.game
        LEFT JOIN (SELECT game_id::BIGINT game, max(neutral_site::INT) neutral FROM '{root / CONTEXT}' GROUP BY 1) n
            ON n.game = h.game""").df()  # fmt: skip


def opened(t: pd.DataFrame) -> pd.Series:
    """How many games of the season each row's team had before this one."""
    # The lists give a few old games two dates
    g = t.groupby(["season", "team_id", "game"], as_index=False).gd.min().sort_values(["gd", "game"])  # fmt: skip
    g["before"] = g.groupby(["season", "team_id"]).cumcount()
    key = ["season", "team_id", "game"]
    made = t[key].merge(g[[*key, "before"]], on=key, how="left", validate="many_to_one")
    return pd.Series(made.before.to_numpy(), index=t.index)


def trimmed(t: pd.DataFrame) -> pd.Series:
    """Expected minutes with what a team has too much of taken from the end of its bench.

    The minutes model scales all players of a team alike to 240. Many doubtful players then cost the
    best ones time. Here the chance to play times the minutes if he plays is lowered by a share that
    fades with the minutes, until a team has 240; a team short of that is scaled up. The model's own
    exponent and cutoff for unlikely players are not used. The minutes if he
    plays are those EPM would list for him, as we rebuild them, on opening day, and within a team's first
    games become half those and half those of the model, which has little to go on at first.
    """
    listed = 0.5 + 0.5 * np.exp(-t.before / OPENING)
    x = t.p_play * (t.cond_min + listed * (t.ahead.fillna(t.cond_min) - t.cond_min))
    x = x.fillna(0).to_numpy(float)
    _, team = np.unique(t.game * 2 + t.home.astype(bool), return_inverse=True)
    low, high = np.zeros(team.max() + 1), np.full(team.max() + 1, 48.0)
    bench = np.exp(-x / 12)
    for _ in range(40):
        cut = (low + high) / 2
        over = np.bincount(team, np.maximum(x - cut[team] * bench, 0)) > 240
        low, high = np.where(over, cut, low), np.where(over, high, cut)
    return pd.Series(filled(np.maximum(x - low[team] * bench, 0), team), index=t.index)


def filled(m: np.ndarray, team: np.ndarray) -> np.ndarray:
    """Every team's minutes times one number of its own, nobody above 42, so that they add up to 240.

    Fewer than six players cannot do that under 42, so they share the game alike.
    """
    size = np.bincount(team, m > 0)
    if (size < 5).any() or not np.isfinite(m).all():
        raise ValueError("a team has fewer than five players with minutes")
    cap = np.where(size < 6, 240 / size, 42.0)[team]
    low, high = np.full(len(size), -60.0), np.full(len(size), 60.0)  # logs of the number
    for _ in range(100):
        middle = (low + high) / 2
        over = np.bincount(team, np.minimum(m * np.exp(middle[team]), cap)) > 240
        low, high = np.where(over, low, middle), np.where(over, middle, high)
    out: np.ndarray = np.minimum(m * np.exp(high[team]), cap)
    if np.abs(np.bincount(team, out) - 240).max() > 1e-6:
        raise ValueError("a team's minutes do not add up to 240")
    return out


def games(t: pd.DataFrame, c: pd.DataFrame) -> pd.DataFrame:
    t = t.copy()
    # A player without any rating counts as one of the worst fifth of his game's lists
    for k in ("o", "d"):
        t[k] = t[k].fillna(t.groupby("game")[k].transform("quantile", q=0.2))
    if t[["o", "d"]].isna().any(axis=None):
        raise ValueError("a game has no rated player")
    t["tonight"] = t.tonight.fillna(0)
    w = np.where(t.home.astype(bool), 1, -1) * t.m / 48
    g = t.assign(o=t.o * w, d=t.d * w, tonight=t.tonight * w).groupby("game").agg(season=("season", "max"), gd=("gd", "first"), o=("o", "sum"), d=("d", "sum"), tonight=("tonight", "sum"))  # fmt: skip
    return g.reset_index().merge(c, on="game").sort_values(["gd", "game"]).reset_index(drop=True)


def with_epm(t: pd.DataFrame, c: pd.DataFrame, exports: Path, said: pd.Series) -> dict[str, Any]:
    """How near EPM's own ratings come to its margins through our minutes and layer: a diagnosis only.

    The four weights are fitted to EPM's margins. Games need 150 rated minutes of 240 on each side.
    A file is up to a week old when a game starts, so games on the day of a file are also given apart.
    """
    files = [pd.read_csv(f, usecols=["nba_id", "oepm", "depm"]).assign(gd=pd.Timestamp(f.stem[-10:])) for f in exports.glob("live-version/*.csv")]  # fmt: skip
    e = pd.concat(files).rename(columns={"nba_id": "player_id"}).dropna().sort_values("gd")
    now = t[t.season == NOW].drop(columns=["o", "d"]).sort_values("gd")
    e["gd"] = e.gd.astype(now.gd.dtype)
    now = pd.merge_asof(now, e.rename(columns={"oepm": "o", "depm": "d"}), on="gd", by="player_id")
    rated = now[now.o.notna()].groupby(["game", "home"]).m.sum().unstack(fill_value=0).min(axis=1)
    g = games(now[now.game.isin(rated.index[rated > 150])], c).merge(said.rename("EPM"), left_on="game", right_index=True)  # fmt: skip
    x = np.column_stack([g.o + g.d, g.court, g.rest, g.tonight]).astype(float)
    made = pd.Series(x @ np.linalg.lstsq(x, g.EPM.to_numpy(float), rcond=None)[0])
    fresh = g.gd.isin(e.gd.unique()).to_numpy()
    return (
        {"games": len(g)}
        | alike(made, g.EPM)
        | {
            name: {"games": int(on.sum())} | alike(made[on], g.EPM[on])
            for name, on in {"on the day of a file": fresh, "later": ~fresh}.items()
        }
    )


FULL = 400  # players in a file that covers the league


def first_weeks(t: pd.DataFrame, c: pd.DataFrame, exports: Path, said: pd.Series, weights: np.ndarray) -> dict[str, Any]:  # fmt: skip
    """The same games with our ratings and with EPM's, on one side or both.

    ``miss`` has weights fitted to EPM's margins of all other weeks, ``spread`` is that of the replica's
    own ``weights`` over EPM's.

    Diagnosis only. The first file of a season lists few players, so games before the first full one
    take that one, which is from after them. A player missing from the file keeps our rating, moved by
    the mean difference.
    """
    files = {pd.Timestamp(f.stem[-10:]): pd.read_csv(f, usecols=["nba_id", "oepm", "depm"]).dropna() for f in exports.glob("live-version/*.csv")}  # fmt: skip
    full = sorted(k for k, v in files.items() if len(v) >= FULL)
    now = t[t.season == NOW].copy()
    spot = np.maximum(np.searchsorted(pd.DatetimeIndex(full), now.gd, side="right") - 1, 0)
    now["file"] = pd.DatetimeIndex(full)[spot]
    e = pd.concat([files[k].assign(file=k) for k in full]).rename(columns={"nba_id": "player_id"})
    theirs = now.merge(e, on=["file", "player_id"], how="left", validate="many_to_one")
    for ours, k in (("o", "oepm"), ("d", "depm")):
        theirs[ours] = theirs[k].fillna(theirs[ours] - (theirs[ours] - theirs[k]).mean())
    out: dict[str, Any] = {}
    mixed = {"EPM's offense": theirs.assign(d=now.d.to_numpy()), "EPM's defense": theirs.assign(o=now.o.to_numpy())}  # fmt: skip
    for name, v in {"our ratings": now, **mixed, "EPM's ratings": theirs}.items():
        g = games(v, c).merge(said.rename("EPM"), left_on="game", right_index=True)
        x = np.column_stack([g.o + g.d, g.tonight, g.court, g.rest]).astype(float)
        week, y = ((g.gd - g.gd.min()).dt.days // 7).to_numpy(), g.EPM.to_numpy(float)
        miss = np.zeros(len(g))
        for w in np.unique(week):
            on = week != w
            miss[~on] = y[~on] - x[~on] @ np.linalg.lstsq(x[on], y[on], rcond=None)[0]
        made = np.column_stack([g.o + g.d + g.tonight, g.court, g.rest]).astype(float) @ weights  # fmt: skip
        out[name] = {
            k: {
                "miss": float(np.sqrt((miss[q] ** 2).mean())),
                "spread": float(made[q].std() / y[q].std()),
            }  # fmt: skip
            for k, q in {"first four weeks": week < 4, "later": week >= 4}.items()
        }
    return out | {"games": len(g), "before the first full file": int((g.gd < full[0]).sum())}


def alike(a: pd.Series, b: pd.Series) -> dict[str, float]:
    return {"r": float(np.corrcoef(a, b)[0, 1]), "spread": float(a.std() / b.std()), "mean": float((a - b).mean()), "miss": float((a - b).std())}  # fmt: skip


def apart(a: pd.Series, b: pd.Series, day: pd.Series) -> dict[str, float]:
    """How much larger the errors ``a`` are than ``b`` on the same games, with days drawn again."""
    _, at = np.unique(day, return_inverse=True)
    sums = np.column_stack([np.bincount(at, v) for v in (np.square(a), np.square(b), np.ones(len(at)))])  # fmt: skip
    pick = np.random.default_rng(1047).multinomial(len(sums), np.full(len(sums), 1 / len(sums)), DRAWS)  # fmt: skip
    x, y, n = (pick @ sums).T
    low, high = np.quantile(np.sqrt(x / n) - np.sqrt(y / n), (0.025, 0.975))
    x, y, n = sums.sum(0)
    return {"difference": float(np.sqrt(x / n) - np.sqrt(y / n)), "low": float(low), "high": float(high)}  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--exports", type=Path, help="EPM's files, for the diagnosis")
    parser.add_argument("--older", action="store_true", help="also compare forecasts of 2024-26")
    for name in ("upstream", "fidelity", "tonight", "forecasts", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    seasons = (*FITTED, *(SEALED if a.older else ()), NOW)
    t = table(a.upstream, a.fidelity, kept(a.tonight, a.fidelity, seasons), seasons)
    beside = table(a.upstream, a.fidelity, SHARE * beside_it(a.tonight, a.fidelity, seasons), seasons)  # fmt: skip
    c = about(a.upstream, a.repo_root)
    g = games(t, c)
    as_projected = games(t.assign(m=t.m30), c)
    half = games(beside, c)
    if not np.array_equal(g.game, as_projected.game) or not np.array_equal(g.game, half.game):
        raise ValueError("all versions need the same games")
    old = g.season.isin(FITTED).to_numpy()
    plain = np.column_stack([g.o + g.d, g.court, g.rest]).astype(float)
    weights = {}
    before = np.column_stack([as_projected.o + as_projected.d, g.court, g.rest, as_projected.tonight]).astype(float)  # fmt: skip
    for name, x in {"without the layer": plain, "minutes as projected": before, "half beside the RAPM": np.column_stack([half.o + half.d + half.tonight, g.court, g.rest]).astype(float), "replica": np.column_stack([g.o + g.d + g.tonight, g.court, g.rest]).astype(float)}.items():  # fmt: skip
        weights[name] = np.linalg.lstsq(x[old], g.y[old].to_numpy(float), rcond=None)[0]
        g[name] = x @ weights[name]
    f = pd.read_csv(a.forecasts, usecols=list(PUBLISHED)).rename(columns=PUBLISHED)
    known = g.merge(f, on="game").dropna(subset=["EPM", "APEX", "JALEN"])
    z = known[known.season == NOW]
    said: dict[str, Any] = {"weights: rating, home, rest, opponent if apart": {k: v.tolist() for k, v in weights.items()}, "fitted games": int(old.sum()), "games": len(z),
                            "minutes without a rating": float(t.m[t.o.isna()].sum() / t.m.sum())}  # fmt: skip
    for season in SEALED if a.older else ():
        q = known[known.season == season]
        said[f"forecasts of {season - 1}-{season % 100}"] = {"games": len(q)} | {f"{k} against EPM": alike(q[k], q.EPM) for k in ("replica", "half beside the RAPM", "minutes as projected", "without the layer", "APEX", "JALEN")}  # fmt: skip
    if a.exports:
        said["EPM's ratings through our game model"] = with_epm(t, c, a.exports, z.set_index("game").EPM)  # fmt: skip
        said["the first weeks with either rating"] = first_weeks(t, c, a.exports, z.set_index("game").EPM, weights["replica"])  # fmt: skip
    for name, on in {"all": z.gd == z.gd, "first four weeks": z.gd < pd.Timestamp("2026-11-17"), "before November 20": z.gd < LATER, "after": z.gd >= LATER}.items():  # fmt: skip
        q = z[on]
        said[name] = {"games": len(q)} | {f"{k} against EPM": alike(q[k], q.EPM) for k in ("replica", "half beside the RAPM", "minutes as projected", "without the layer", "APEX", "JALEN")}  # fmt: skip
        said[name]["margin rmse"] = {k: float(np.sqrt(((q.y - q[k]) ** 2).mean())) for k in ("EPM", "replica", "half beside the RAPM", "without the layer", "APEX", "JALEN")}  # fmt: skip
    said["replica's rmse less EPM's"] = apart(z.y - z.replica, z.y - z.EPM, z.gd)
    said["replica's rmse less that of half beside"] = apart(z.y - z.replica, z.y - z["half beside the RAPM"], z.gd)  # fmt: skip
    z[["game", "gd", "replica"]].to_parquet(a.out.with_suffix(".parquet"))
    a.out.write_text(json.dumps(said, indent=1))
    for k, v in said.items():
        print(k, json.dumps(json.loads(json.dumps(v), parse_float=lambda s: round(float(s), 3))))


if __name__ == "__main__":
    main()
