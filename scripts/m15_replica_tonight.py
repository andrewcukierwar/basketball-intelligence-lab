"""Tonight's game through the RAPM, not beside it (#1047).

    python scripts/m15_replica_tonight.py {shifts,through} UPSTREAM LABELS SKILLS BEFORE PACKAGE FIDELITY OUT

The opponent, the expected teammates, the venue and a second game in two days change a player's
skills, and with the SPM his prior. ``shifts`` values each change on both sides. ``through`` solves
the day's RAPM around the changed priors: who has many possessions behind him keeps less of a change,
and a change of one player moves the others. All effects are fitted on our own games. No EPM value is
read here. Who is changed, and by which opponent, follows from the lists half an hour before the game.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import m15_replica_fidelity as fid
import m15_replica_games27 as games
import m15_skills_context as context
import m15_stage2 as stage2
import numpy as np
import pandas as pd

from bil.data.player_games import SHARES
from bil.models import skills_1047 as sc
from bil.models import spm_1038 as sp

SEASONS = (2022, 2023, 2024, 2025, 2026, 2027)
#: The game's RAPM may trust its prior more than the one behind the ratings: factors of the pull
#: What changes a prior tonight, and the columns of ``surroundings`` behind it
SOURCES = {"opponent": None, "teammates": slice(2, None), "venue and rest": slice(0, 2)}


def moved(rate: fid.Table, term: fid.Table) -> fid.Table:
    """The skills with one source's terms; the league does not move."""
    return games.facing(rate, term)


def slopes(packages: tuple[Path, ...], stat: str) -> dict[int, np.ndarray]:
    """What the surroundings do to a skill, by season; each is fitted on earlier seasons."""
    out = {}
    for p in packages:
        for season, said in json.loads((p / f"{stat}.json").read_text()).items():
            out[int(season)] = np.array(list(said["full"]["context"].values()))
    return out


def terms(skills: Path, packages: tuple[Path, ...], r: dict[str, np.ndarray], stat: str) -> dict[str, np.ndarray]:  # fmt: skip
    """For each row, what the change from his usual surroundings does to a skill, by source."""
    old = context.against(skills, stat)
    level, _ = context.surroundings(r, skills, packages[-1], old, stat)
    change = level - sc.usual(r["player"], r["day"], level, r["m"] > 0)
    worth = slopes(packages, stat)
    out = {k: np.zeros(len(change)) for k, v in SOURCES.items() if v is not None}
    for season in SEASONS:
        at = r["season"] == season
        w = worth[season]
        for k, v in SOURCES.items():
            if v is not None:
                value = change[at][:, v] @ w[v]
                out[k][at] = value if stat in SHARES else np.exp(np.clip(value, -1, 1))
    return out


def faced(t: pd.DataFrame, r: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """For each row, a row whose opponent that day is the one of the player's own list, and whether that
    is the row's own game. -1 for who is on no list with minutes.

    What an opponent does to a skill is the same for everyone who meets him on a day.
    """
    t = games.dated(t, r)
    sides = t.drop_duplicates(["game", "team_id"])[["game", "team_id"]]
    pairs = sides.merge(sides, on="game", suffixes=("", "_other")).query("team_id != team_id_other")
    own = t[t.own].merge(pairs, on=["game", "team_id"], how="left", validate="many_to_one")
    if own.team_id_other.isna().any():
        raise ValueError("a listed game has one team")
    met = pd.DataFrame({"day": r["day"], "team_id_other": r["opponent"], "like": np.arange(len(r["day"]))}).drop_duplicates(["day", "team_id_other"])  # fmt: skip
    own = own.merge(met, on=["day", "team_id_other"], how="left", validate="many_to_one")
    if own.like.isna().any():
        raise ValueError("nobody's row has the opponent of a list")
    rows = pd.DataFrame({"day": r["day"], "player_id": r["player"], "of": r["game"]})
    made = rows.merge(own[["day", "player_id", "game", "like"]], on=["day", "player_id"], how="left", validate="one_to_one")  # fmt: skip
    return made.like.fillna(-1).to_numpy(np.int64), (made.game == made["of"]).to_numpy()


def shifts(upstream: Path, labels: Path, skills: Path, packages: tuple[Path, ...], fidelity: Path, out: Path) -> None:  # fmt: skip
    """Points per 100 by source and side, for the rows of ``FIDELITY`` in ``SEASONS``.

    Only who is on a T-30 list with minutes has any, whether he then played or not. Rows also exist for
    players who appeared without being listed, which is known only afterwards.
    """
    attack, defend, _ = fid.chosen(labels, fidelity)
    r = np.load(fidelity / "rows.npz")
    on = np.isin(r["season"], SEASONS) & (r["base"] >= 0)
    base = r["base"][on]
    with np.load(fidelity / "skills.npz") as z:
        rate, league = ({k[len(n) :]: z[k][on] for k in z.files if k.startswith(n)} for n in ("rate ", "league "))  # fmt: skip
    rows = dict(np.load(skills / "rows.npz"))
    like, at_home = faced(games.listed(upstream, SEASONS), {k: r[k][on] for k in ("game", "day", "player", "opponent")})  # fmt: skip
    effect: dict[str, fid.Table] = {k: {} for k in SOURCES}
    for s in stage2.ALL:
        with np.load(packages[-1] / f"all-{s}.npz") as z:
            effect["opponent"][s] = z["opponent"][base][like]
        for k, v in terms(skills, packages, rows, s).items():
            effect[k][s] = v[base]
    same = np.ones(on.sum()), np.zeros((on.sum(), 4))  # minutes and body cancel in the difference
    plays = fid.more(np.asarray(np.load(fidelity / "x.npy", mmap_mode="r")[on]))
    plain = fid.described(rate, league, *same)
    made = np.zeros((on.sum(), len(SOURCES), 2))
    for j, k in enumerate(SOURCES):
        change = np.nan_to_num(fid.described(moved(rate, effect[k]), league, *same) - plain)
        n = change.shape[1]
        for i, w in enumerate((attack, defend)):
            made[:, j, i] = change @ w[:n] + plays * (change @ w[fid.K : fid.K + n])
    made[like < 0] = 0
    made[~at_home, 1:] = 0  # surroundings are known for the game of his row only
    np.savez(out / "shifts.npz", row=np.flatnonzero(on), value=made)


def settled(
    rapm: sp.Mixed,
    prior: np.ndarray,
    change: np.ndarray,
    pull: float,
    thin: float,
    mix: tuple[float, float, float],
) -> tuple[np.ndarray, np.ndarray]:
    """Ratings with ``prior``, and what is left of ``change`` once the possessions are explained anew.

    ``change`` has a column for each change of the prior and a row for each player's offense, then
    defense. The possessions take back part of a change, and a change of one player moves others.
    Both answers come from one factorization; ``Mixed.solve`` gives the same, one prior at a time.
    """
    c = sp.CONTEXT
    mass = np.diag(rapm.gram)
    seen = np.flatnonzero(mass > 1e-6)
    soft = 1 / (1 + thin * sp.THIN / (mass[c:].reshape(2, rapm.n).mean(0) + sp.THIN))
    ridge = np.r_[np.full(c, 1e-6), pull * soft, pull * soft]
    part = rapm.gram[np.ix_(seen, seen)]
    part[np.diag_indices(len(seen))] += ridge[seen]
    both = np.c_[prior, change]
    right = -rapm.gram[:, c:] @ both
    right[:, 0] += rapm.right @ np.array(mix)  # parts of a mix sum to one
    out = np.vstack([np.zeros((c, both.shape[1])), both])
    out[seen] += sp.spd(part, right[seen])
    return out[c:, 0], out[c:, 1:]


def through(job: tuple[Path, Path, Path, Path, tuple[float, ...], tuple[int, ...]]) -> tuple[int, ...]:  # fmt: skip
    """Ratings of a morning and what is left of tonight's changes, for multiples of the pull."""
    upstream, labels, fidelity, out, pulls, seasons = job
    sp.targets = fid.implied.lucky
    a, d, rapm = fid.chosen(labels, fidelity)
    play = fid.rp.Replay(upstream, fidelity, {}, rapm["offense"][0], max(seasons))
    with np.load(out / "shifts.npz") as z:
        row, value = z["row"], z["value"]
    day_of, season_of = play.r["day"][row], play.r["season"][row]
    made = np.full((len(row), len(pulls), len(SOURCES), 2), np.nan)
    base = np.full((len(row), len(pulls), 2), np.nan)
    n = play.rapm.n
    for now, day, *_ in play.days():
        at = np.flatnonzero((day_of == day) & (season_of == now)) if now in seasons else []
        if not len(at):
            continue
        who = play.number[row[at]]
        change = np.zeros((2 * n, len(SOURCES)))
        change[who], change[n + who] = value[at, :, 0], value[at, :, 1]
        spot = np.searchsorted(play.key, play.ids * 100_000 + day, side="right") - 1
        known = (spot >= 0) & (play.r["player"][spot] == play.ids)
        x = np.asarray(play.x[spot]) * known[:, None]
        mu = np.zeros((2, n))
        mu[:, :-1] = x @ a, x @ d
        for j, more in enumerate(pulls):
            for i, side in enumerate(("offense", "defense")):
                _, pull, thin = rapm[side]
                mix = fid.implied.TARGETS[fid.TARGET[side]]
                rating, left = settled(play.rapm, mu.ravel(), change, more * pull, thin, mix)
                base[at, j, i] = rating[i * n + who]
                made[at, j, :, i] = left[i * n + who]
    name = "-".join(map(str, seasons))
    keep = np.isin(season_of, seasons)
    np.savez(out / f"through-{name}.npz", row=row[keep], value=made[keep], rating=base[keep], pulls=pulls)  # fmt: skip
    return seasons


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mode", choices=("shifts", "through"))
    for name in ("upstream", "labels", "skills", "before", "package", "fidelity", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--pulls", type=float, nargs="+", default=[1.0])
    parser.add_argument("--seasons", type=int, nargs="+", default=list(range(2022, 2028)))
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.mode == "shifts":
        shifts(a.upstream, a.labels, a.skills, (a.before, a.package), a.fidelity, a.out)
        return
    jobs = [(a.upstream, a.labels, a.fidelity, a.out, tuple(a.pulls), (s,)) for s in a.seasons]
    with ProcessPoolExecutor(min(len(jobs), 5)) as pool:
        for s in pool.map(through, jobs):
            print(s, flush=True)


if __name__ == "__main__":
    main()
