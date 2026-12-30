"""Are APEX ratings as wide as real results say, and does position matter beyond them? (#1032)

``python scripts/m15_rating_spread.py PANELS FOLDER LAST OUT.json``. Regular-season possessions from
2017-18, ratings from before each game. Points are regressed on the lineup sums of the ratings,
game state, season and both teams (each team-season its own level on offence and defence for
``within_team``). A slope of 1 is right; below 1 the ratings are too wide. Standard errors use games.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_rating_arms import STAGES, positions

from bil.models.bil_joint import leverage

FIRST = 2018


def table(panels: Path, folder: Path, last: int) -> dict[str, np.ndarray]:
    players = np.load(folder / "players_2027.npy")
    group = positions(Path.cwd(), players)
    parts = pd.read_parquet(
        folder / "parts.parquet", columns=["season_end", "day", "player", "o", "d"]
    )
    said: dict[str, list[np.ndarray]] = {}
    for season in range(FIRST, last + 1):
        with np.load(panels / f"{season - 1}.npz") as z:
            held = {
                k: z[k]
                for k in ("day", "reg", "idx", "ft", "ctx", "gid", "ot", "dt", "Y", "off", "defn")
            }
        now = parts[parts.season_end == season]
        days = np.unique(now.day)
        n, idx, w = len(held["day"]), held["idx"], held["ft"].astype(float)
        row = np.minimum(np.searchsorted(days, held["day"][idx]), len(days) - 1)
        lost = days[row] != held["day"][idx]
        bad = np.zeros(n)
        out = {}
        for side, who in (("o", held["off"]), ("d", held["defn"])):
            grid = np.full((len(days), len(players)), np.nan)
            grid[np.searchsorted(days, now.day), np.searchsorted(players, now.player)] = now[side]
            cols = np.searchsorted(players, who)
            v = grid[row[:, None], cols]
            bad += np.bincount(idx, np.isnan(v).any(1) | lost, n)
            v = np.nan_to_num(v)
            out[side] = np.bincount(idx, w * v.sum(1), n)
            for g, name in ((0, "guards"), (2, "bigs")):
                out[f"{side}_{name}"] = np.bincount(idx, w * (group[cols] == g).sum(1), n)
        ok = held["reg"].astype(bool) & (bad == 0)
        ctx = held["ctx"].astype(float)
        out |= {
            "actual": held["Y"][:, 0].astype(float), "luck": held["Y"][:, 1].astype(float),
            "w": leverage(ctx), "gid": held["gid"], "season": np.full(n, season),
            "early": held["day"] < held["day"].min() + 60,
            "off_team": held["ot"] % 100 + 100 * season, "def_team": held["dt"] % 100 + 100 * season,
            **{f"ctx{i}": ctx[:, i] for i in range(5)}, "ot": ctx[:, 5],
        }  # fmt: skip
        for k, v in out.items():
            said.setdefault(k, []).append(np.asarray(v)[ok])
    return {k: np.concatenate(v) for k, v in said.items()}


def fit(
    t: dict[str, np.ndarray], target: str, rows: Any, teams: bool, face: bool = False
) -> dict[str, Any]:
    """With ``face`` the ratings count at face value and only the positions are free."""
    names = ["o_guards", "o_bigs", "d_guards", "d_bigs"]
    names = names if face else ["o", "d", *names]
    x = np.column_stack([t[n][rows] * (-1.0 if n == "d" else 1.0) for n in names]
                        + [t[f"ctx{i}"][rows] for i in range(5)] + [t["ot"][rows]])  # fmt: skip
    y, w = t[target][rows].copy(), t["w"][rows]
    if face:
        y -= t["o"][rows] - t["d"][rows]
    levels = [t["season"][rows]] if not teams else [t["off_team"][rows], t["def_team"][rows]]
    data = np.column_stack([x, y])
    for _ in range(1 if not teams else 12):  # alternating weighted means take the levels out
        for level in levels:
            _, code = np.unique(level, return_inverse=True)
            total = np.bincount(code, w)
            for j in range(data.shape[1]):
                data[:, j] -= (np.bincount(code, w * data[:, j]) / total)[code]
    x, y = data[:, :-1], data[:, -1]
    inverse = np.linalg.inv((x * w[:, None]).T @ x)
    beta = inverse @ (x * w[:, None]).T @ y
    _, code = np.unique(t["gid"][rows], return_inverse=True)
    miss = w * (y - x @ beta)
    each = np.stack([np.bincount(code, x[:, j] * miss) for j in range(x.shape[1])], 1)
    se = np.sqrt(np.diag(inverse @ (each.T @ each) @ inverse))
    said = {
        n: [round(float(b), 3), round(float(s), 3)]
        for n, b, s in zip(names, beta, se, strict=False)
    }
    return {"possessions": int(rows.sum()), **said}


def movement(folder: Path, last: int) -> dict[str, Any]:
    """Position means of every part in defence, and what moves between November 1 and December 15.

    Regular rotation only: at least 12 projected minutes on the day.
    """
    players = np.load(folder / "players_2027.npy")
    group = positions(Path.cwd(), players)
    parts = pd.read_parquet(folder / "parts.parquet")
    mins = pd.read_parquet(
        folder / "minutes_v2_2027.parquet",
        columns=["season_end", "game_date", "player_id", "min_t30"],
    )
    mins = mins[(mins.min_t30 >= 12) & mins.season_end.between(FIRST, last)]
    mins["day"] = pd.to_datetime(mins.game_date).map(lambda d: d.toordinal())
    t = parts.merge(
        mins.rename(columns={"player_id": "player"})[["day", "player", "min_t30"]],
        on=["day", "player"],
    )
    t["group"] = group[np.searchsorted(players, t.player)]
    names = [f"{s}_{k}" for s in "od" for k in (*STAGES, "state")]
    said: dict[str, Any] = {"big_less_guard": {}, "season_movement_sd": {}}
    means = {g: t[t.group == g][[*names, "o", "d"]].mean() for g in (0, 2)}
    said["big_less_guard"] = {
        k: round(float(means[2][k] - means[0][k]), 3) for k in ("o", "d", *names)
    }
    moves = []
    regular = set(zip(t.season_end, t.player, strict=True))
    for season in range(FIRST, last + 1):
        if season == 2021:  # began on December 22
            continue
        p = parts[parts.season_end == season]
        ends = []
        for when in (f"{season - 1}-11-01", f"{season - 1}-12-15"):
            days = np.unique(p.day)
            at = days[days >= pd.Timestamp(when).toordinal()][0]
            ends.append(p[p.day == at].set_index("player"))
        both = ends[1].join(ends[0], rsuffix="_before", how="inner")
        both = both[[(season, q) in regular for q in both.index]]
        moves.append(pd.DataFrame({k: both[k] - both[f"{k}_before"] for k in ("o", "d", *names)})
                     .assign(net=lambda f: f.o + f.d))  # fmt: skip
    said["season_movement_sd"] = pd.concat(moves).std().round(3).to_dict()
    said["rating_sd"] = {k: round(float(t[k].std()), 3) for k in ("o", "d")}
    return said


def run(panels: Path, folder: Path, last: int) -> dict[str, Any]:
    t = table(panels, folder, last)
    every = np.ones(len(t["w"]), dtype=bool)
    jobs = {
        "actual": ("actual", every, False),
        "luck": ("luck", every, False),
        "face_value": ("actual", every, False, True),
        "face_value_within_team": ("actual", every, True, True),
        "one_big_or_none": ("actual", t["d_bigs"] <= 1.01, False, True),
        "one_big_or_more": ("actual", t["d_bigs"] >= 0.99, False, True),
        "within_team": ("actual", every, True),
        "first_60_days": ("actual", t["early"], False),
        "later": ("actual", ~t["early"], False),
        **{str(s): ("actual", t["season"] == s, False) for s in range(FIRST, last + 1)},
    }
    with ThreadPoolExecutor(3) as pool:
        said = dict(zip(jobs, pool.map(lambda j: fit(t, *j), jobs.values()), strict=True))
    return said | movement(folder, last)


if __name__ == "__main__":
    said_ = run(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
    Path(sys.argv[4]).write_text(json.dumps(said_, indent=1) + "\n")
    for k_, v_ in said_.items():
        print(k_, v_)
