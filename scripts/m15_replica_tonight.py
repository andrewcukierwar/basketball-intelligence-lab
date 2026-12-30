"""Tonight's opponent through the RAPM, not beside it (#1047).

    python scripts/m15_replica_tonight.py UPSTREAM LABELS PACKAGE FIDELITY OUT [--pulls 1 0.7 0.5] [--cut 2024]

The opponent changes a player's skills, and with the SPM his prior. The day's RAPM is then solved around
the changed priors, for every game by itself: who has many possessions behind him keeps less of a change,
and a change of one player moves the others of that game. All effects are fitted on our own games. No EPM
value is read here.

A game knows its own list half an hour before it and what happened on earlier days, nothing else. Who then
played, for which team, and the lists of the day's other games play no part.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import m15_replica_fidelity as fid
import m15_replica_games27 as games
import m15_stage2 as stage2
import numpy as np
import pandas as pd

from bil.models import spm_1038 as sp

SEASONS = (2022, 2023, 2024, 2025, 2026, 2027)


def entries(t: pd.DataFrame, r: dict[str, np.ndarray]) -> pd.DataFrame:
    """The lists with each player's row of that day and a row that has the same opponent that day.

    A player has one row a day, and it names the game he then played. Only his history before the day is
    taken from it. What an opponent does to a skill is the same for everyone who meets him on a day, so
    it is taken from any row of ``like``, by the game of the list.
    """
    known, first = np.unique(r["game"], return_index=True)
    at = np.minimum(np.searchsorted(known, t.game), len(known) - 1)
    if not np.array_equal(known[at], t.game):
        raise ValueError("a listed game has no rows")
    t = t.assign(day=r["day"][first[at]])
    sides = t.drop_duplicates(["game", "team_id"])[["game", "team_id"]]
    pairs = sides.merge(sides, on="game", suffixes=("", "_other")).query("team_id != team_id_other")
    rows = pd.DataFrame({"day": r["day"], "player_id": r["player"], "row": np.arange(len(r["day"]))})  # fmt: skip
    met = pd.DataFrame({"day": r["day"], "team_id_other": r["opponent"], "like": np.arange(len(r["day"]))})  # fmt: skip
    t = t.merge(pairs, on=["game", "team_id"], how="left", validate="many_to_one")
    t = t.merge(rows, on=["day", "player_id"], how="left", validate="many_to_one")
    t = t.merge(met.drop_duplicates(["day", "team_id_other"]), on=["day", "team_id_other"], how="left", validate="many_to_one")  # fmt: skip
    if t[["team_id_other", "row", "like"]].isna().any(axis=None):
        raise ValueError("a list has a game of one team, a player without a row or an unknown opponent")  # fmt: skip
    return t.astype({"row": np.int64, "like": np.int64})


def shifts(labels: Path, package: Path, fidelity: Path, r: dict[str, np.ndarray], e: pd.DataFrame, cut: int = fid.CUT) -> np.ndarray:  # fmt: skip
    """Points per 100 by which the game's opponent moves each listed player's prior, by side."""
    row, like = e.row.to_numpy(), e.like.to_numpy()
    with np.load(fidelity / "skills.npz") as z:
        rate, league = ({k[len(n) :]: z[k][row] for k in z.files if k.startswith(n)} for n in ("rate ", "league "))  # fmt: skip
    effect = {}
    for s in stage2.ALL:
        with np.load(package / f"all-{s}.npz") as z:
            effect[s] = z["opponent"][r["base"][like]]
    same = np.ones(len(e)), np.zeros((len(e), 4))  # minutes and body cancel in the difference
    change = np.nan_to_num(fid.described(games.facing(rate, effect), league, *same) - fid.described(rate, league, *same))  # fmt: skip
    plays = fid.more(np.asarray(np.load(fidelity / "x.npy", mmap_mode="r")[row]))
    n = change.shape[1]  # what is known of a player's past does not change with the opponent
    attack, defend, _ = fid.chosen(labels, fidelity, cut=cut)
    return np.column_stack([change @ w[:n] + plays * (change @ w[fid.K : fid.K + n]) for w in (attack, defend)])  # fmt: skip


def settled(
    rapm: sp.Mixed,
    priors: np.ndarray,
    changes: np.ndarray,
    pull: float,
    thin: float,
    mix: tuple[float, float, float],
) -> tuple[np.ndarray, np.ndarray]:
    """Ratings around each of the ``priors``, and what is left of ``changes`` to them.

    Both have a column for each case and a row for each player's offense, then defense. The possessions
    take back part of a change, and a change of one player moves others. All answers come from one
    factorization; ``Mixed.solve`` gives the same, one prior at a time.
    """
    c = sp.CONTEXT
    mass = np.diag(rapm.gram)
    seen = np.flatnonzero(mass > 1e-6)
    soft = 1 / (1 + thin * sp.THIN / (mass[c:].reshape(2, rapm.n).mean(0) + sp.THIN))
    ridge = np.r_[np.full(c, 1e-6), pull * soft, pull * soft]
    part = rapm.gram[np.ix_(seen, seen)]
    part[np.diag_indices(len(seen))] += ridge[seen]
    both, n = np.column_stack([priors, changes]), priors.shape[1]
    right = -rapm.gram[:, c:] @ both
    right[:, :n] += (rapm.right @ np.array(mix))[:, None]  # parts of a mix sum to one
    out = np.vstack([np.zeros((c, both.shape[1])), both])
    out[seen] += sp.spd(part, right[seen])
    return out[c:, :n], out[c:, n:]


def standing(ids: np.ndarray, key: np.ndarray, player: np.ndarray, day: int, who: np.ndarray, row: np.ndarray) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """The row that holds each player's past for one game, and whether he has one.

    ``who`` of the game's list have ``row``, that of the day; all others their last one of an earlier day.
    """
    spot = np.searchsorted(key, ids * 100_000 + day) - 1
    known = (spot >= 0) & (player[spot] == ids)
    spot[who], known[who] = row, True
    return spot, known


def through(job: tuple[Path, Path, Path, Path, tuple[float, ...], int, int]) -> int:
    """Ratings for a season's games and what is left of the opponent's change, for multiples of the pull."""
    upstream, labels, fidelity, out, pulls, season, cut = job
    sp.targets = fid.implied.lucky
    a, d, rapm = fid.chosen(labels, fidelity, cut=cut)
    play = fid.rp.Replay(upstream, fidelity, {}, rapm["offense"][0], season)
    e = pd.read_parquet(out / "lists.parquet").query("season == @season").reset_index(drop=True)
    key = play.r["player"] * 100_000 + play.r["day"]
    who, row = play.number[e.row], e.row.to_numpy()
    plain = e[["plain_o", "plain_d"]].to_numpy()
    made, n = np.full((len(e), len(pulls), 2, 2), np.nan), play.rapm.n
    for now, day, *_ in play.days():
        if now != season:
            continue
        cases = [v.index.to_numpy() for _, v in e[e.day == day].groupby("game")]
        if not cases:
            continue
        priors, changes = np.zeros((2, 2 * n, len(cases)))
        for j, at in enumerate(cases):
            spot, known = standing(play.ids, key, play.r["player"], day, who[at], row[at])
            x = np.asarray(play.x[spot]) * known[:, None]
            priors[: n - 1, j], priors[n:-1, j] = x @ a, x @ d
            changes[who[at], j], changes[n + who[at], j] = plain[at].T
        for k, more in enumerate(pulls):
            for i, side in enumerate(("offense", "defense")):
                _, pull, thin = rapm[side]
                mix = fid.implied.TARGETS[fid.TARGET[side]]
                rating, left = settled(play.rapm, priors, changes, more * pull, thin, mix)
                for j, at in enumerate(cases):
                    made[at, k, 0, i], made[at, k, 1, i] = rating[i * n + who[at], j], left[i * n + who[at], j]  # fmt: skip
    if np.isnan(made).any():
        raise ValueError("a listed game has no day in the replay")
    for k, more in enumerate(pulls):
        for m, name in enumerate(("rating", "left")):
            for i, side in enumerate("od"):
                e[f"{name}_{side} {more:g}"] = made[:, k, m, i]
    e.to_parquet(out / f"through-{season}.parquet")
    return season


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("upstream", "labels", "package", "fidelity", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--pulls", type=float, nargs="+", default=[1.0])
    parser.add_argument("--seasons", type=int, nargs="+", default=list(SEASONS))
    parser.add_argument(
        "--cut", type=int, default=fid.CUT, help="weights from seasons before this one"
    )
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    with np.load(a.fidelity / "rows.npz") as z:
        whole = {k: z[k] for k in ("game", "day", "player", "opponent", "base")}
    real = np.flatnonzero(whole["base"] >= 0)  # the other rows are mornings without a game
    r = {k: v[real] for k, v in whole.items()}
    e = entries(games.listed(a.upstream, tuple(a.seasons)), r)
    e = e.assign(row=real[e.row], like=real[e.like])
    e["ahead"] = np.load(a.fidelity / "minutes.npy")[e.row]
    e[["plain_o", "plain_d"]] = shifts(a.labels, a.package, a.fidelity, whole, e, a.cut)
    e.to_parquet(a.out / "lists.parquet")
    jobs = [(a.upstream, a.labels, a.fidelity, a.out, tuple(a.pulls), s, a.cut) for s in a.seasons]
    with ProcessPoolExecutor(min(len(jobs), 6)) as pool:
        for s in pool.map(through, jobs):
            print(s, flush=True)


if __name__ == "__main__":
    main()
