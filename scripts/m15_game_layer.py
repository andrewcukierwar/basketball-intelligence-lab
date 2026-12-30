"""The replica's game layer: players adjusted to tonight's opponent and surroundings (#1047, gap 1).

    python scripts/m15_game_layer.py {ratings,shifts,sums,score} UPSTREAM JALEN PACKAGE LABELS PRIOR OUT

The skills package forecasts every skill twice: for an average night, and for tonight's opponent,
teammates, place and rest. ``shifts`` values the difference with the SPM of the season. A *game-day
SPM*, fitted by ``sums`` and ``weights`` on the possessions of earlier seasons, then says what a
player's rating, his opponent shift and his surroundings shift are worth beside each other. So the
opponents' own defense and their effect on his skills are not counted twice. ``score`` compares the
layer on and off on the margins of 2018-21, once. No EPM value and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import m15_replica_prior as rp
import m15_stage2 as first
import m15_stage2_spm as second
import m15_thin_slice as thin
import numpy as np

from bil.data.player_games import SHARES
from bil.models import skills_1047 as sc
from bil.models import slice_1038 as sl
from bil.models import spm_1038 as sp
from bil.models import stage2_1038 as s2

CHOOSE, GAMES = (2019, 2020, 2021), 3619
WARM = 2  # seasons of ratings before their possessions count for the game-day weights
WORST = 0.02  # most that one season may lose
#: Lineup sums of the game-day SPM; the first two are the layer switched off
COLUMNS = ("offense", "defense", "offense, opponent", "defense, opponent", "offense, surroundings", "defense, surroundings")  # fmt: skip
SHARE = (*SHARES, "rim_pct")


def features(rate: dict[str, np.ndarray], league: dict[str, np.ndarray], time: np.ndarray) -> np.ndarray:  # fmt: skip
    rim = np.column_stack([100 * (rate["rim_rate"] - league["rim_rate"]), 200 * rate["rim_rate"] * (rate["rim_pct"] - league["rim_pct"])])  # fmt: skip
    return np.column_stack([s2.features(rate, league, time), np.nan_to_num(rim)])


def tonight(plain: dict[str, np.ndarray], facing: dict[str, np.ndarray], known: dict[str, np.ndarray], league: dict[str, np.ndarray], time: np.ndarray) -> tuple[np.ndarray, np.ndarray]:  # fmt: skip
    """The change of the features by the opponent, then by the surroundings; together, all of tonight.

    What only both do together, as in volume times accuracy, counts for the surroundings.
    """
    a, b, c = (features(k, league, time) for k in (plain, facing, known))
    return b - a, c - b


def shifts(package: Path, prior: Path, out: Path, name: str, last: int) -> None:
    """Points per 100 that tonight adds to each player's prior, by side and source."""
    r = np.load(prior / "rows.npz")
    time = s2.playing_time(r["player"], r["m"])
    plain: dict[str, np.ndarray] = {}
    facing, known, league = {}, {}, {}
    for s in (*first.ALL, "rim_rate", "rim_pct"):
        with np.load(package / f"skill-{s}.npz") as z:
            plain[s], league[s], known[s] = z["full neutral"], z["league"], z["full"]
            facing[s] = sc.faced(plain[s], z["opponent"], s in SHARE)
    width = np.load(prior / "x.npy", mmap_mode="r").shape[1]
    attack, defend = rp.columns(width)
    made = np.zeros((len(time), 4))
    with np.load(prior / name / "weights.npz") as z:
        weights = {int(k): z[k] for k in z.files}
    if set(weights) != set(range(second.RAPM_FROM, last + 1)):
        raise ValueError("run ratings first: the prior does not reach the scored seasons")
    unknown = np.isnan(plain["two_rate"])
    for j, change in enumerate(tonight(plain, facing, known, league, time)):
        change[unknown] = 0
        for season, w in weights.items():
            at = np.flatnonzero(r["season"] == season)
            made[at, 2 * j] = change[at][:, attack] @ w[attack, 0]
            made[at, 2 * j + 1] = change[at][:, defend] @ w[defend, 1]
            if np.isnan(made[at]).any() or not made[at, 2 * j].any() or not made[at, 2 * j + 1].any():  # fmt: skip
                raise ValueError(f"no shifts in {season}")
    np.savez(out / "shifts.npz", value=made)


def rated(job: tuple[str, Path, Path, Path, int], out: Path) -> None:
    rp.ratings(job, second.RAPM_FROM, str(out / "daily.npz"))


def table(out: Path) -> np.ndarray:
    """The six player values of ``COLUMNS``, by row; not known where the rating is not."""
    with np.load(out / "daily.npz") as z, np.load(out / "shifts.npz") as s:
        return np.column_stack([z["value"][:, :2], s["value"]])


def one_season(job: tuple[int, Path, Path, Path]) -> tuple[np.ndarray, np.ndarray, float]:
    """Actual points of a season on context and the lineups' six sums."""
    season, upstream, prior, out = job
    r = dict(np.load(prior / "rows.npz"))
    p = thin.panel(upstream, season, {k: r[k] for k in ("season", "player", "day")})
    with np.load(upstream / "panels" / f"{season - 1}.npz") as z:
        y = z["Y"][:, 0].astype(float)
    v = np.nan_to_num(table(out))
    offense, defense = sl.lineup_sum(p, v[:, ::2], p.offense), sl.lineup_sum(p, v[:, 1::2], p.defense)  # fmt: skip
    x = np.empty((len(y), len(COLUMNS)))
    x[:, ::2], x[:, 1::2] = offense, -defense
    design = np.column_stack([np.ones(len(y)), p.context, x])
    return *s2.moments(design, p.weight, y), float(p.weight @ y**2)


def sums(upstream: Path, prior: Path, out: Path, workers: int, last: int) -> None:
    seasons = range(second.RAPM_FROM + WARM, last)
    with ProcessPoolExecutor(workers) as pool:
        made = list(pool.map(one_season, [(s, upstream, prior, out) for s in seasons]))
    np.savez(out / "sums.npz", seasons=np.array(seasons), gram=np.stack([m[0] for m in made]), right=np.stack([m[1] for m in made]), square=np.array([m[2] for m in made]))  # fmt: skip


def weights(out: Path, season: int, on: bool) -> np.ndarray:
    """What the sums are worth, from all possessions before ``season``."""
    with np.load(out / "sums.npz") as z:
        past = [sp.Held(g, h, float(q)) for s, g, h, q in zip(z["seasons"], z["gram"], z["right"], z["square"], strict=True) if s < season]  # fmt: skip
    n = len(COLUMNS) if on else 2
    some = [p.onto(np.eye(len(COLUMNS))[:, :n]) for p in past]
    made = np.zeros(len(COLUMNS))
    made[:n] = sp.scales(some)[sp.CONTEXT :]
    return made


def write(prior: Path, out: Path, last: int) -> dict[str, Any]:
    """Tonight's ratings with the layer on and off, in the layout that the game score reads."""
    r = np.load(prior / "rows.npz")
    v = table(out)
    said: dict[str, Any] = {}
    for arm in ("on", "off"):
        value = np.full((len(v), 2), np.nan)
        for season in range(thin.T30, last + 1):
            w = weights(out, season, arm == "on")
            at = r["season"] == season
            value[at] = np.column_stack([v[at, ::2] @ w[::2], v[at, 1::2] @ w[1::2]])
            said.setdefault(arm, {})[str(season)] = dict(zip(COLUMNS, w.round(3).tolist(), strict=True))  # fmt: skip
        (out / arm).mkdir(exist_ok=True)
        np.savez(out / arm / "ratings.npz", player=r["player"], day=r["day"], value=value)
    return said


def score(upstream: Path, jalen: Path, root: Path, prior: Path, out: Path) -> dict[str, Any]:  # fmt: skip
    if (out / "score.json").exists():
        raise SystemExit("the layer is scored once")
    said: dict[str, Any] = {"game-day weights": write(prior, out, CHOOSE[-1])}
    square: dict[str, np.ndarray] = {}
    listed = None
    for arm in ("on", "off"):
        t, _ = first.listed(upstream, jalen, root, out / arm, CHOOSE[-1])
        y, week, scored = first.results(upstream, t, CHOOSE)
        if scored.sum() != GAMES:
            raise ValueError(f"{scored.sum()} games, not {GAMES}")
        if listed is not None and (listed != t["game"]).any():
            raise ValueError("the arms do not share the same games")
        listed = t["game"]
        start = int(week[scored].min())
        for k in ("new", "apex"):
            f = sl.head(np.column_stack([t[k], t["at home"], t["rest"]]), y, week, start, 0, 0.0)
            square[arm if k == "new" else k] = (y - f)[scored] ** 2
    many = first.drawn(week[scored], square, np.ones(GAMES))
    season = t["season"][scored]

    def against(a: str, b: str) -> dict[str, Any]:
        gap = np.sqrt(many[a]) - np.sqrt(many[b])
        return {"change": float(np.sqrt(square[a].mean()) - np.sqrt(square[b].mean())), "interval": np.quantile(gap, [0.025, 0.975]).tolist(),
                "by season": {int(s): float(np.sqrt(square[a][season == s].mean()) - np.sqrt(square[b][season == s].mean())) for s in CHOOSE}}  # fmt: skip

    said |= {"rmse": {k: float(np.sqrt(v.mean())) for k, v in square.items()}, "on against off": against("on", "off"),
             "off against apex": against("off", "apex"), "on against apex": against("on", "apex")}  # fmt: skip
    test = said["on against off"]
    said["kept"] = bool(test["change"] < 0 and max(test["by season"].values()) <= WORST)
    (out / "score.json").write_text(json.dumps(said, indent=1))
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=thin.ROOT)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--last", type=int, default=CHOOSE[-1], help="last season rated")
    parser.add_argument("mode", choices=("ratings", "shifts", "sums", "score"))
    for name in ("upstream", "jalen", "package", "labels", "prior", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    chosen = json.loads((a.prior / "choice.json").read_text())["chosen"]
    folder = chosen.replace(" ", "-")
    if a.mode == "shifts":
        shifts(a.package, a.prior, a.out, folder, a.last)
    elif a.mode == "ratings":
        rated((chosen, a.upstream, a.labels, a.prior, a.last), a.out)
    elif a.mode == "sums":
        sums(a.upstream, a.prior, a.out, a.workers, a.last)
    else:
        print(json.dumps(score(a.upstream, a.jalen, a.repo_root, a.prior, a.out), indent=1))


if __name__ == "__main__":
    main()
