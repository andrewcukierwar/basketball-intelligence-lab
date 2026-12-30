"""The replica's skills, carried on to this season (#1047, fidelity).

    python scripts/m15_replica_skills27.py {rows,present,lists,package,join} TABLE UPSTREAM STAGE2 PACKAGE SKILLS NEW

STAGE2 and PACKAGE are the finished skills up to 2023-24, SKILLS and NEW the folders of the same for
the seasons to 2026-27. Settings and code are those of the skills package; earlier seasons are taken
over, not made again. Rows of 2024-26 serve as history: no margin of those seasons is read here.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import m15_skills_context as context
import m15_stage2 as first
import m15_thin_slice as thin
import numpy as np

from bil.data.player_games import SHARES
from bil.models import skills_1031 as sk
from bil.models import stage2_1038 as s2

LATE = (2025, 2026, 2027)


def taken_over(new: Path, old: Path) -> tuple[np.ndarray, np.ndarray]:
    """The rows up to 2023-24 in both tables, which must be the same player-games."""
    with np.load(new / "rows.npz") as a, np.load(old / "rows.npz") as b:
        at = np.flatnonzero(a["season"] < LATE[0])
        for k in ("player", "day", "game", "m", "poss"):
            if not np.array_equal(a[k][at], b[k]):
                raise ValueError(f"earlier seasons differ in {k}")
    return at, np.arange(len(at))


def present(job: tuple[str, Path, Path]) -> str:
    """The present skill in the late seasons."""
    stat, skills, old = job
    r = np.load(skills / "rows.npz")
    g = sk.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip
    s = sk.Stat(r[f"n_{stat}"], r[f"d_{stat}"], stat in SHARES)
    lg = sk.league(g, s)
    opp = sk.opponent(g, s, lg)
    at, _ = taken_over(skills, old)
    rate = np.full(len(lg), np.nan)
    with np.load(old / f"skill-{stat}.npz") as z:
        rate[at] = z["rate"]
        if not np.allclose(z["league"], lg[at], equal_nan=True, rtol=1e-9):
            raise ValueError(f"the league of {stat} changed in earlier seasons")
    for season in LATE:
        p = sk.prepare(g, s, lg, opp, season)
        row, value, _ = sk.apply(g, s, p, sk.tune(g, s, lg, p, season), season)
        rate[row] = value
    np.savez(skills / f"skill-{stat}.npz", rate=rate, league=lg, opponent=opp)
    return stat


def near_rim(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The restricted area: four feet around the basket, in tenths of a foot."""
    return np.asarray(np.hypot(x, y) <= 40)


def plays(folder: Path) -> np.ndarray:
    """The counts of ``m15_skills_context.shots`` from this season's play-by-play."""
    parts = []
    for f in sorted(folder.glob("*.json")):
        for a in json.loads(f.read_text())["game"]["actions"]:
            if a.get("isFieldGoal") == 1 and a["shotValue"] == 2:
                rim = bool(near_rim(np.array(a["xLegacy"]), np.array(a["yLegacy"])))
                parts.append((int(f.stem), a["personId"], rim, a["shotResult"] == "Made"))
    return counted(np.array(parts, dtype=np.int64))


def counted(a: np.ndarray) -> np.ndarray:
    key, of = np.unique(a[:, 0] * 10_000_000 + a[:, 1], return_inverse=True)
    rim, made = a[:, 2], a[:, 3]
    return np.column_stack([key, *(np.bincount(of, v).astype(np.int64) for v in (rim, rim * made, np.ones(len(a)), made))])  # fmt: skip


def rim(job: tuple[str, Path, Path, Path]) -> str:
    """The present engine on rim and midrange, for the late seasons."""
    stat, skills, package, new = job
    r, g = context.loaded(skills, new)
    s = sk.Stat(r[f"n_{stat}"], r[f"d_{stat}"], stat in context.NEW_SHARES)
    lg = sk.league(g, s)
    opp = sk.opponent(g, s, lg)
    rate = np.full(len(lg), np.nan)
    with np.load(package / f"skill-{stat}.npz") as z:
        at = np.flatnonzero(g.season < LATE[0])
        rate[at] = z["old"]
        if not np.allclose(z["league"], lg[at], equal_nan=True, rtol=1e-9):
            raise ValueError(f"the league of {stat} changed in earlier seasons")
    for season in LATE:
        p = sk.prepare(g, s, lg, opp, season)
        row, value, _ = sk.apply(g, s, p, sk.tune(g, s, lg, p, season), season)
        rate[row] = value
    np.savez(skills / f"skill-{stat}.npz", rate=rate, league=lg, opponent=opp)
    return stat


def join(skills: Path, old: Path, package: Path, new: Path) -> None:
    """All seasons of the package's skills, and the features made of them; no rim columns."""
    at, _ = taken_over(skills, old)
    kinds: dict[str, dict[str, np.ndarray]] = {"rate": {}, "league": {}}
    for s in first.ALL:
        with np.load(new / f"skill-{s}.npz") as z:
            made = {k: z[k].copy() for k in ("full", "full neutral", "league", "opponent")}
        with np.load(package / f"skill-{s}.npz") as z:
            for k in ("full", "full neutral"):
                made[k][at] = z[k]
        with np.load(skills / f"skill-{s}.npz") as z:
            if (np.isnan(z["rate"]) != np.isnan(made["full neutral"])).any():
                raise ValueError(f"the package does not cover all seasons of {s}")
        np.savez(new / f"all-{s}.npz", **made)
        kinds["rate"][s], kinds["league"][s] = made["full neutral"], made["league"]
    r = np.load(skills / "rows.npz")
    x = s2.features(kinds["rate"], kinds["league"], s2.playing_time(r["player"], r["m"]))
    x[np.isnan(kinds["rate"]["two_rate"])] = 0
    np.save(new / "x.npy", np.column_stack([x, np.zeros((len(x), 2))]))


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--plays", type=Path, help="play-by-play of 2026-27, for shots")
    parser.add_argument(
        "mode", choices=("rows", "present", "lists", "shots", "rim", "package", "join")
    )
    for name in ("table", "upstream", "stage2", "package", "skills", "new"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    for folder in (a.skills, a.new):
        folder.mkdir(parents=True, exist_ok=True)
    if a.mode == "rows":
        r = thin.rows(a.table, a.upstream, a.repo_root, first.ALL, LATE[-1])
        with np.load(a.stage2 / "rows.npz") as z:
            at = np.flatnonzero(r["season"] < LATE[0])
            # Players on the lists of two teams on one day, who played for neither, used to get
            # either team by chance; the earlier table's pick is kept
            twice = r["game"][at] != z["game"]
            if (r["m"][at][twice] > 0).any():
                raise ValueError("a player-game changed")
            for k in ("game", "team", "opponent", "home"):
                r[k][at] = z[k]
        np.savez(a.skills / "rows.npz", **r)
        print(len(taken_over(a.skills, a.stage2)[0]), "earlier rows are the same")
    elif a.mode == "present":
        with ProcessPoolExecutor(a.workers) as pool:
            for s in pool.map(present, [(s, a.skills, a.stage2) for s in first.ALL]):
                print(s, flush=True)
    elif a.mode == "lists":
        context.lists(a.upstream, a.skills, a.new, LATE[-1])
    elif a.mode == "shots":
        old = np.load(a.package / "shots.npy")
        with ProcessPoolExecutor(a.workers) as pool:
            late = list(
                pool.map(context.shots, [(a.repo_root / "data/raw", y) for y in (2024, 2025)])
            )
        table = np.concatenate([old, *late, plays(a.plays)])
        table = table[np.argsort(table[:, 0])]
        if (np.diff(table[:, 0]) == 0).any():
            raise ValueError("a player-game is in two shot files")
        np.save(a.new / "shots.npy", table)
        r = np.load(a.skills / "rows.npz")
        have = context.seen(r, table)
        for y in LATE:
            at = (r["season"] == y) & ~np.isnan(r["d_two_pct"])
            print(y, "twos in both, share", float((have[at][:, 2] == r["d_two_pct"][at]).mean()), "rim share", float(have[at][:, 0].sum() / have[at][:, 2].sum()))  # fmt: skip
    elif a.mode == "rim":
        with ProcessPoolExecutor(a.workers) as pool:
            print(list(pool.map(rim, [(s, a.skills, a.package, a.new) for s in context.NEW])))
    elif a.mode == "package":
        with ProcessPoolExecutor(a.workers) as pool:
            for said in pool.map(context.one, [(s, a.skills, a.new, LATE, ("full",)) for s in first.ALL]):  # fmt: skip
                print(said, flush=True)
    else:
        join(a.skills, a.stage2, a.package, a.new)


if __name__ == "__main__":
    main()
