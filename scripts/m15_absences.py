"""What APEX misses when regulars are out or come back, and four small repairs (#1034).

The plan was posted before the first fit. T-30 inputs only; real minutes measure errors.
``python scripts/m15_absences.py BUNDLE OUT.json [2026 ARM]``. With 2026 one arm is scored once on
2024-25 and 2025-26.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_context_bundle import errors, fit, passes, weights
from m15_rating_arms import positions
from m15_schedule_features import captured, interval

from bil.models.apex import runner
from bil.models.apex.head import fit_h2_head_with_states
from bil.models.apex_upstream.minutes import alloc_group_240

REGULAR, STAR, STALE, AWAY, OUT = 20.0, 28.0, 30, 14, 0.10
USAGE = 0.2  # an average player's share of the five
TERMS = ("usage", "creator_out", "rim_out", "returning")
DECIDING, LATER = (2022, 2023, 2024), (2025, 2026)
RIDGE = 2000.0  # player-games


def player_state(bundle: Path, last: int) -> pd.DataFrame:
    """Every T-30 candidate with his last ten games for this team, from strictly earlier days."""
    with duckdb.connect() as db:
        frame = db.execute(
            """WITH box AS (
              SELECT *, fga + 0.44 * fta + tov AS used,
                sum(m) OVER (PARTITION BY game_id, team_id) AS team_m,
                sum(fga + 0.44 * fta + tov) OVER (PARTITION BY game_id, team_id) AS team_used
              FROM read_parquet($logs) WHERE season_end <= $last
            ), here AS (
              SELECT season_end, team_id, player_id, game_date,
                avg(m) OVER (team ROWS 9 PRECEDING) AS typical,
                count(*) OVER (team ROWS 9 PRECEDING) AS games
              FROM box WINDOW team AS (PARTITION BY season_end, team_id, player_id ORDER BY game_date)
            ), ever AS (
              SELECT player_id, game_date,
                (sum(used) OVER w + 60 * 0.2) / (sum(m * 5 * team_used / team_m) OVER w + 60) AS usage,
                (36 * sum(blk) OVER w + 100 * 0.5) / (sum(m) OVER w + 100) AS blocks
              FROM box WINDOW w AS (PARTITION BY player_id ORDER BY game_date ROWS 39 PRECEDING)
            )
            SELECT t.season_end::INT season_end, t.game_id, t.game_date::DATE AS day, t.team_id,
              t.player_id, t.p_play, t.cond_min, t.min_t30, t.is_playoffs, t.actual_min,
              coalesce(h.typical, 0) AS typical, coalesce(h.games, 0) AS games,
              date_diff('day', h.game_date, t.game_date::DATE) AS here_ago,
              date_diff('day', e.game_date, t.game_date::DATE) AS ever_ago,
              coalesce(e.usage, 0.17) AS usage, coalesce(e.blocks, 0.5) AS blocks
            FROM (SELECT * FROM read_parquet($minutes) WHERE season_end BETWEEN 2017 AND $last) t
            ASOF LEFT JOIN here h ON h.season_end = t.season_end AND h.team_id = t.team_id
              AND h.player_id = t.player_id AND h.game_date < t.game_date::DATE
            ASOF LEFT JOIN ever e ON e.player_id = t.player_id AND e.game_date < t.game_date::DATE
            ORDER BY t.season_end, day, t.game_id, t.team_id, t.player_id""",
            {
                "logs": str(bundle / "logs_2027.parquet"),
                "minutes": str(bundle / "minutes_v2_2027.parquet"),
                "last": last,
            },
        ).fetchdf()
    plain = [c for c in frame if c not in ("season_end", "game_id", "day", "team_id", "player_id")]
    frame[plain] = frame[plain].astype(float)
    frame["position"] = positions(Path.cwd(), frame.player_id.to_numpy())
    known = (frame.games >= 3) & (frame.here_ago <= STALE)
    frame["out"] = known & (frame.typical >= REGULAR) & (frame.p_play < OUT)
    frame["back"] = (frame.min_t30 > 0) & (frame.ever_ago >= AWAY) & (frame.ever_ago < 300)
    regular = known & (frame.typical >= STAR)
    rank = frame.usage.where(regular).groupby([frame.game_id, frame.team_id]).rank(ascending=False)
    frame["star_out"] = frame.out & (rank <= 2)
    frame["new_star_out"] = frame.star_out & (frame.here_ago <= 5)
    # A season's opening games come after everybody's long break, which is not a return.
    first = frame.groupby(["season_end", "team_id"]).day.transform("min")
    frame["back"] &= (pd.to_datetime(frame.day) - pd.to_datetime(first)).dt.days >= AWAY
    return frame


def team_table(p: pd.DataFrame) -> pd.DataFrame:
    keys = [p.game_id, p.team_id]
    share = p.min_t30 / p.groupby(["game_id", "team_id"]).min_t30.transform("sum")
    lost = p.typical.where(p.out, 0.0)
    table = {
        "usage": share * 5 * p.usage,
        "creator_out": lost / 48 * p.usage,
        "rim_out": lost / 36 * p.blocks,
        "returning": share.where(p.back, 0.0),
        "outs": p.out.astype(float),
        "star_out": p.star_out.astype(float),
        "new_star_out": p.new_star_out.astype(float),
        "star_minutes": p.typical.where(p.star_out, 0.0),
        "backs": p.back.astype(float),
    }
    return pd.DataFrame({k: v.groupby(keys).sum() for k, v in table.items()})


def by_side(table: pd.DataFrame, base: pd.DataFrame, name: str) -> tuple[np.ndarray, np.ndarray]:
    home, away = (
        table[name]
        .reindex(pd.MultiIndex.from_arrays([base.game_id_str, base[f"{s}_team_id"]]))
        .to_numpy(float)
        for s in ("home", "away")
    )
    return home, away


def terms(table: pd.DataFrame, base: pd.DataFrame, early: Any) -> dict[str, np.ndarray]:
    """Each new head input as (games, 2), in units of its spread before the deciding seasons."""
    out = {}
    for name in TERMS:
        home, away = by_side(table, base, name)
        x = np.stack([home - away, home + away], 1)
        # 2015-16 only trains and has no T-30 minutes: its games say nothing about absences.
        x -= np.nanmean(x[early], axis=0) * np.array([0.0, 1.0])
        out[name] = np.nan_to_num(x / np.nanstd(x[early], axis=0))
    return out


def cascade(p: pd.DataFrame, judged: Any) -> np.ndarray:
    """T-30 minutes moved by a ridge on vacated minutes, fitted on earlier seasons only."""
    lost = p.typical.where(p.out, 0.0)
    same = lost.groupby([p.game_id, p.team_id, p.position]).transform("sum")
    every = lost.groupby([p.game_id, p.team_id]).transform("sum")
    m = p.min_t30.to_numpy()
    tiers = [(m > 0) & (m < 12), (m >= 12) & (m < 24), m >= 24]
    vacated = [(same / 48).to_numpy(), ((every - same) / 48).to_numpy()]
    x = np.stack(
        [t * v for t in tiers for v in vacated] + [t * p.back.to_numpy() for t in tiers], 1
    )
    x = np.column_stack([x, np.stack(tiers, 1)]).astype(float)
    real = p.actual_min.fillna(0).to_numpy()
    out, seasons = m.copy(), p.season_end.to_numpy()
    for s in judged:
        old = (seasons < s) & (m > 0)
        w = np.linalg.solve(
            x[old].T @ x[old] + RIDGE / 10 * np.eye(x.shape[1]), x[old].T @ (real - m)[old]
        )
        now = seasons == s
        out[now] = np.where(m[now] > 0, np.clip(m[now] + x[now] @ w, 0.5, 46), 0.0)
    moved = pd.Series(out, index=p.index)
    rows = np.isin(seasons, judged)
    for index in p[rows].groupby(["game_id", "team_id"], sort=False).indices.values():
        at = np.flatnonzero(rows)[index]
        out[at] = alloc_group_240(p.player_id.to_numpy()[at], moved.to_numpy()[at])
    return out


def with_minutes(bundle: Path, last: int, p: pd.DataFrame, minutes: Any, folder: Path, name: str,
                 seasons: Any) -> dict[str, Any]:  # fmt: skip
    """The head's design on other minutes in ``seasons``; the rest stay as they were."""
    file = folder / f"{name}.parquet"
    new = p[["game_id", "team_id", "player_id", "season_end"]].assign(new=minutes)
    new = new[new.season_end.isin(seasons)]
    with duckdb.connect() as db:
        db.register("new", new)
        db.execute(
            f"""COPY (SELECT m.* REPLACE (coalesce(n.new, m.min_t30) AS min_t30)
            FROM read_parquet('{bundle / "minutes_v2_2027.parquet"}') m
            LEFT JOIN new n USING (game_id, team_id, player_id) WHERE m.season_end <= {last})
            TO '{file}' (FORMAT parquet)"""
        )
        cal = db.execute(
            "SELECT * FROM read_parquet(?) WHERE s BETWEEN 2014 AND ? ORDER BY d, g, hm DESC",
            [str(Path(str(bundle) + "-replay") / "apex_v3_calendar_2027.parquet"), last],
        ).fetchdf()
    held: dict[str, Any] = {}

    def keep(**kwargs: Any) -> Any:
        held.update(kwargs)
        return fit_h2_head_with_states(**kwargs)

    paths = runner.RunnerPaths(Path.cwd(), bundle, Path(str(bundle) + "-replay"))
    paths = replace(paths, minutes_filename=str(file))
    with patch.object(runner, "fit_h2_head_with_states", keep):
        held["base"] = runner.run_h2_with_frames(paths, cal, max_season_end=last)[0]
    return held


def minutes_error(p: pd.DataFrame, minutes: Any) -> pd.DataFrame:
    """Half the absolute error per team, and the part of it between positions."""
    keys = [p.game_id, p.team_id]
    total = p.actual_min.fillna(0).groupby(keys).transform("sum")
    gap = pd.Series(minutes, index=p.index) - p.actual_min.fillna(0) * 240 / total
    place = gap.groupby([*keys, p.position]).sum().abs().groupby(level=[0, 1]).sum() / 2
    return pd.DataFrame({"all": gap.abs().groupby(keys).sum() / 2, "position": place})


def run(bundle: Path, folder: Path, last: int, only: str | None) -> dict[str, Any]:
    base, inputs = captured(bundle, last)
    p = player_state(bundle, last)
    table = team_table(p)
    seasons, truth = inputs["seasons"], inputs["y"]
    judged = LATER if only else DECIDING
    regular = np.isin(seasons, judged) & ~inputs["is_playoffs"]
    side = {
        k: by_side(table, base, k)
        for k in ("outs", "star_out", "new_star_out", "star_minutes", "backs")
    }
    star = (side["star_out"][0] + side["star_out"][1]) > 0
    two = np.maximum(*side["outs"]) >= 2
    back = (side["backs"][0] + side["backs"][1]) > 0
    parts = {
        "regular": regular,
        "star_out": regular & star,
        "two_out": regular & two,
        "star_or_two_out": regular & (star | two),
        # Added after the first run: a star who still played within five days, so nothing has adapted.
        "new_star_out": regular & ((side["new_star_out"][0] + side["new_star_out"][1]) > 0),
        "returning": regular & back,
        "routine": regular & ~star & ~two & ~back,
        **{f"regular_{s}": regular & (seasons == s) for s in judged},
        "playoffs": np.isin(seasons, judged) & inputs["is_playoffs"],
    }
    extra = terms(table, base, (seasons >= 2017) & (seasons < DECIDING[0]))
    weeks = pd.to_datetime(base.game_date).dt.strftime("%G-%V").to_numpy()
    moved = cascade(p, (2018, 2019, 2020, 2021, *DECIDING, *LATER)[: last - 2017])

    def game_minutes(minutes: Any, kind: str = "all") -> np.ndarray:
        return sum(by_side(minutes_error(p, minutes), base, kind))  # type: ignore[return-value]

    old_error = game_minutes(p.min_t30.to_numpy())
    result: dict[str, Any] = {
        "seasons": judged,
        "games": {k: int(v.sum()) for k, v in parts.items()},
    }
    result["share_of_regular"] = {k: round(float(parts[k].sum() / regular.sum()), 3) for k in parts}

    later = [s for s in range(2018, last + 1)]
    new_design = with_minutes(bundle, last, p, moved, folder, "cascade", later)
    arms: dict[str, Any] = {}
    states: Any = None
    if only in (None, *TERMS, "context"):
        names = {t: (t,) for t in TERMS} | {"context": TERMS}
        wanted = [k for k in names if only in (None, k)]
        with ThreadPoolExecutor(3) as pool:
            for k, (f, s) in zip(
                wanted, pool.map(lambda k: fit(inputs, extra, names[k]), wanted), strict=True
            ):
                arms[k] = f
                states = s if k == "context" else states
    if only in (None, "cascade"):
        arms["cascade"] = new_design["base"]
    if only in (None, "both"):
        changed = {k: v for k, v in new_design.items() if k != "base"}
        arms["both"] = fit(changed, extra, TERMS)[0]
    scored = {k: errors(f, base, truth, parts) for k, f in arms.items()}
    gain = {
        k: interval(game_minutes(moved)[r] / 2, old_error[r] / 2, weeks[r], measure=np.asarray)
        for k, r in parts.items()
    }
    result["arms"], result["cascade_minutes_per_team"] = scored, gain
    result["passes_limits"] = {k: passes(v) for k, v in scored.items()}
    if only:
        return result

    result["weights"] = weights(states, extra, TERMS, judged)
    real = p.min_t30.to_numpy().copy()
    for index in p.groupby(["game_id", "team_id"], sort=False).indices.values():
        played = p.actual_min.fillna(0).to_numpy()[index]
        if (played > 0).sum() >= 5:
            real[index] = alloc_group_240(p.player_id.to_numpy()[index], played)
    perfect = with_minutes(bundle, last, p, real, folder, "real", range(2017, last + 1))["base"]
    result["decomposition"] = {}
    place = game_minutes(p.min_t30.to_numpy(), "position")
    lost = side["star_minutes"][0] - side["star_minutes"][1]
    for k, r in parts.items():
        miss = {
            n: (f.h2_margin.to_numpy() - truth[:, 0]) for n, f in (("t30", base), ("real", perfect))
        }
        x = lost[r]
        result["decomposition"][k] = {
            "minutes_error_per_team": round(float(old_error[r].mean() / 2), 2),
            "of_it_between_positions": round(float(place[r].mean() / 2), 2),
            "rmse_t30": round(float(np.sqrt(np.mean(miss["t30"][r] ** 2))), 3),
            "real_minutes_less_t30": interval(miss["real"][r] ** 2, miss["t30"][r] ** 2, weeks[r]),
            # Positive: the team without its star does better than forecast.
            "miss_per_10_star_minutes": {
                n: [round(float(v), 3) for v in slope(x / 10, -m[r])] for n, m in miss.items()
            } if (x != 0).sum() > 100 else None,
        }  # fmt: skip
    return result


def slope(x: Any, y: Any) -> tuple[float, float]:
    """Least squares through a constant, with a robust standard error."""
    design = np.stack([np.ones(len(x)), x], 1)
    inverse = np.linalg.inv(design.T @ design)
    beta = inverse @ design.T @ y
    e = y - design @ beta
    cov = inverse @ (design.T * e**2 @ design) @ inverse
    return float(beta[1]), float(np.sqrt(cov[1, 1]))


if __name__ == "__main__":
    bundle_, out_ = Path(sys.argv[1]), Path(sys.argv[2])
    folder_ = out_.with_suffix("")
    folder_.mkdir()
    said = run(bundle_, folder_, int(sys.argv[3]) if len(sys.argv) > 3 else 2024, sys.argv[4] if len(sys.argv) > 4 else None)  # fmt: skip
    out_.write_text(json.dumps(said, indent=1) + "\n")
    print(json.dumps(said))
