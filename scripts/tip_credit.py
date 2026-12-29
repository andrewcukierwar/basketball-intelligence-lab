"""#1029: standalone online margin model assigning shared credit to clubs and players."""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from tip_analog import history

# Simultaneously evolve three team-only and three joint rating systems.
# Each row holds club and player update steps, then their offseason retention.
SYSTEMS = np.array(
    [
        [0.018, 0, 0.70, 0],
        [0.035, 0, 0.60, 0],
        [0.060, 0, 0.50, 0],
        [0.010, 0.003, 0.60, 0.85],
        [0.012, 0.007, 0.50, 0.80],
        [0.008, 0.014, 0.40, 0.75],
    ]
)


def path(g: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Expected lineups forecast. Realized lineups allocate credit only after the date."""
    other = np.arange(len(g)) ^ 1
    if (
        len(g) % 2
        or not g.day.is_monotonic_increasing
        or g.day.isna().any()
        or g.duplicated(["day", "team"]).any()
        or g.gid.nunique() * 2 != len(g)
        or not np.array_equal(g.home.to_numpy(), np.arange(len(g)) % 2 == 0)
        or not np.array_equal(g.gid.to_numpy(), g.gid.to_numpy()[other])
        or not np.array_equal(g.day.to_numpy(), g.day.to_numpy()[other])
        or not np.array_equal(g.year.to_numpy(), g.year.to_numpy()[other])
    ):
        raise ValueError("invalid paired calendar")
    year = g.year.to_numpy()
    days = g.day.to_numpy(dtype="datetime64[D]").astype(int)
    gap = np.full(len(g), 4)
    for idx in g.groupby("team").indices.values():
        gap[idx[1:]] = np.minimum(4, np.diff(days[idx]))
    side = np.column_stack([g.home & ~g.neutral, gap == 1, gap])
    context = side[::2] - side[1::2]
    obs = g[["pts", "threes", "stripe", "extra"]].to_numpy(dtype=float)
    response = obs[::2] - obs[1::2]
    direct = np.pad(context, ((0, 0), (0, 4)))
    innovations = np.column_stack([-context, response])
    # Identity encoding is only an array address. No state until an earlier appearance.
    teams, club = np.unique(g.team.to_numpy(), return_inverse=True)
    people, cols = np.unique(np.concatenate(g.ids.to_list()), return_inverse=True)
    splits = np.r_[0, g.ids.str.len().cumsum().to_numpy(dtype=int)]
    minutes = np.concatenate(g.mins.to_list())
    total = np.add.reduceat(minutes, splits[:-1])
    if (total < 230).any() or (minutes < 0).any() or not np.isfinite(total).all():
        raise ValueError("invalid minutes")
    share = minutes * 5 / np.repeat(total, np.diff(splits))
    shape = (len(SYSTEMS), innovations.shape[1])
    skill = np.zeros((len(people), *shape))
    team = np.zeros((len(teams), *shape))
    prediction = np.empty((len(response), *shape))
    rosters: dict[int, deque[tuple[np.ndarray, np.ndarray]]] = defaultdict(lambda: deque(maxlen=6))
    cuts = np.r_[0, 1 + np.flatnonzero(np.diff(days[::2])), len(response)]
    for start, stop in zip(cuts[:-1], cuts[1:]):
        if start and year[2 * start] != year[2 * start - 1]:
            team *= SYSTEMS[:, 2, None]
            skill *= SYSTEMS[:, 3, None]
        updates = []
        for i in range(start, stop):
            h, a = club[2 * i : 2 * i + 2]
            base = team[h] - team[a]
            projected = base + direct[i]
            for t, sign in ((h, 1), (a, -1)):
                # Decay by team game, not appearance: absences reduce projected share.
                weight = 1.0
                denom = 0.0
                prior = np.zeros(shape)
                for who, amount in reversed(rosters[t]):
                    prior += weight * (amount @ skill[who].reshape(len(who), -1)).reshape(shape)
                    denom += weight
                    weight *= 0.65
                if denom:
                    projected += sign * prior / denom
            prediction[i] = projected
            sl = slice(splits[2 * i], splits[2 * i + 2])
            ids = cols[sl]
            actual = share[sl].copy()
            mid = splits[2 * i + 1] - splits[2 * i]
            actual[mid:] *= -1
            played = (actual @ skill[ids].reshape(len(ids), -1)).reshape(shape)
            change = innovations[i] - base - played
            updates.append((h, a, ids, actual, mid, change))
        for h, a, ids, actual, mid, change in updates:
            team[h] += SYSTEMS[:, 0, None] * change
            team[a] -= SYSTEMS[:, 0, None] * change
            np.add.at(skill, ids, actual[:, None, None] * (SYSTEMS[:, 1, None] * change))
            rosters[h].append((ids[:mid], actual[:mid]))
            rosters[a].append((ids[mid:], -actual[mid:]))
    return prediction, response[:, 0]


def select(year: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Choose update rates before evaluation, then freeze both physical systems."""
    fit = (year >= 1998) & (year <= 2009)
    validation = (year >= 2010) & (year <= 2014)
    if not fit.any() or not validation.any():
        raise ValueError("missing development period")

    def coefficients(z: np.ndarray, rows: np.ndarray) -> np.ndarray:
        matrix = z[rows]
        return np.linalg.solve(matrix.T @ matrix + 50 * np.eye(z.shape[1]), matrix.T @ y[rows])

    losses = []
    for design in x.transpose(1, 0, 2):
        err = design[validation] @ coefficients(design, fit) - y[validation]
        losses.append(float(np.sqrt(np.mean(err**2))))
    print("validation RMSE", losses)
    arms = []
    for start in (0, 3):
        index = start + int(np.argmin(losses[start : start + 3]))
        z = x[:, index]
        beta = coefficients(z, fit | validation)
        print("selected", index, "coefficients", beta)
        arms.append(z @ beta)
    return np.column_stack(arms)


def replay(build: Path, end: int) -> pd.DataFrame:
    games = history(build, end)
    # The Atlanta/Miami replay records a participant also playing for Phoenix on
    # the original date. Drop this ambiguous 2007 training event, not any test game.
    games = games[games.gid != 20700367].reset_index(drop=True)
    x, y = path(games)
    frame = games.iloc[::2][["gid", "day", "year"]].copy()
    frame.insert(0, "game_id", frame.pop("gid").astype(str).str.zfill(10))
    frame["margin"] = y
    frame[["anchor", "candidate"]] = select(frame.year.to_numpy(), x, y)
    return frame[frame.year >= 2015]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("build", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--end", choices=[2024, 2026], type=int, default=2026)
    args = parser.parse_args()
    replay(args.build, args.end).to_csv(args.output, index=False, float_format="%.9f", mode="x")
