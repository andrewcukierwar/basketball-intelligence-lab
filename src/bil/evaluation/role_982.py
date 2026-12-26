"""Score player snapshots on subsequent possessions and projected rotations (#982)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import role_982_fit as fit
from bil.evaluation.pick_incentive_939 import compare
from bil.evaluation.pressure_974 import cohort
from bil.evaluation.readable_975 import readable
from bil.evaluation.sub13_development import digest
from bil.evaluation.sub13_shotquality import _verify_sha256
from bil.models import bil_xrapm_pure as pure
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game
from bil.models.rapm.multiseason import _git_head
from bil.models.role_982 import Float, Ints

ARMS = ("v1", "adaptive", "fixed", "basic", "prior")
# Intersection counted before fitting. Games missing from the panel still get margins.
MATCHED = {
    2018: (1206, 241195),
    2019: (1041, 209182),
    2020: (1072, 212852),
    2021: (1219, 239501),
    2022: (1208, 240280),
    2023: (1218, 240310),
    2024: (1200, 237642),
    2025: (1216, 242397),
    2026: (441, 86559),
}


@dataclass(frozen=True)
class Ratings:
    players: Ints
    values: Float  # player x offense/defense x arm
    cold: Float

    def lookup(self, players: Ints, side: int) -> Float:
        i = self.players.searchsorted(players).clip(0, self.players.size - 1)
        result: Float = np.where(
            (self.players[i] == players)[..., None], self.values[i, side], self.cold[side]
        )
        return result


def ratings(path: Path, reference: Path) -> dict[int, Ratings]:
    """Insist on the same player pool for all arms, including cold fallbacks."""
    with duckdb.connect() as db:
        t = db.execute(
            """
            WITH old AS (
              SELECT before_games_on - DATE '1970-01-01' + 719163 AS day,
                     player_id, offense v1_o, defense v1_d FROM read_parquet(?)
            ), new AS (SELECT * FROM read_parquet(?))
            SELECT * FROM new FULL JOIN old USING (day,player_id)
            WHERE day IN (SELECT day FROM new) ORDER BY day, player_id
        """,
            [str(reference), str(path)],
        ).fetchnumpy()
    if any(np.ma.is_masked(col) or not np.isfinite(col).all() for col in t.values()):
        raise ValueError("unmatched or invalid player rating")
    if (np.maximum(t["box_through"], t["panel_through"]) >= t["day"]).any():
        raise ValueError("late snapshot")
    values = np.stack(
        [
            np.column_stack([t["v1_" + side[0]], t[side], *(t[a + "_" + side] for a in ARMS[2:])])
            for side in ("offense", "defense")
        ],
        axis=1,
    )
    out = {}
    days, starts = np.unique(t["day"], return_index=True)
    for d, rows in zip(days.tolist(), np.split(np.arange(len(values)), starts[1:]), strict=True):
        p, x = t["player_id"][rows], values[rows]
        if (np.diff(p) <= 0).any():
            raise ValueError("duplicate player")
        out[d] = Ratings(p, x, np.percentile(x, 15, axis=0))
    return out


def gaps(
    games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    daily: Mapping[int, Ratings],
) -> dict[int, Float]:
    """Projected rotations only, without team effects or realized playing time."""
    out = {}
    for g in games:
        snap = daily[g.day.toordinal()]
        sides = []
        for team in (g.home_team, g.away_team):
            m = minutes[g.game_id, team]
            weights = np.fromiter(m.values(), float) / 48
            if (weights < 0).any() or not np.isclose(weights.sum(), 5, rtol=0, atol=1e-8):
                raise ValueError("invalid rotation")
            ids = np.fromiter(m, np.int64)
            sides.append(weights @ (snap.lookup(ids, 0) + snap.lookup(ids, 1)))
        out[g.game_id] = sides[0] - sides[1]
    return out


def lineups(
    z: Mapping[str, Any],
    games: Sequence[Game],
    daily: Mapping[int, Ratings],
    players: Ints,
    box: pure.BoxLogs,
) -> tuple[Ints, Float, np.ndarray]:
    """Signed as-of lineup sums, combining substitutions within a possession."""
    regular = z["regular"]
    by_id = {g.game_id: g for g in games}
    rows = np.flatnonzero(regular & np.isin(z["game_code"], list(by_id)))
    codes, ix = np.unique(z["game_code"][rows], return_inverse=True)
    chosen = [by_id[g] for g in codes]
    days = np.array([g.day.toordinal() for g in chosen])[ix]
    home, away = (
        np.array([int(getattr(g, side)) for g in chosen])[ix] for side in ("home_team", "away_team")
    )
    o, d = (z[k][rows].astype(int) for k in ("offense_team", "defense_team"))
    if not (
        np.array_equal(days, z["known_ord"][rows])
        and (((o == home) & (d == away)) | ((d == home) & (o == away))).all()
    ):
        raise ValueError("panel date or matchup mismatch")

    slot = np.full(len(regular), -1)
    slot[rows] = np.arange(rows.size)
    at = slot[z["seg_possession"]]
    share = z["seg_share"]
    segments = np.flatnonzero((at >= 0) & (share > 0))
    if not np.allclose(
        np.bincount(at[segments], share[segments], minlength=rows.size), 1, rtol=0, atol=1e-9
    ):
        raise ValueError("segment weights do not sum to one")
    out = np.zeros((rows.size, 2, len(ARMS)))
    thin = np.zeros(rows.size, dtype=bool)
    # Count even box-only players and veterans returning after a long absence.
    career = np.zeros(players.size)
    used = 0
    ordered = segments[np.argsort(days[at[segments]], kind="stable")]
    dates, starts = np.unique(days[at[ordered]], return_index=True)
    for day, take in zip(dates.tolist(), np.split(ordered, starts[1:]), strict=True):
        end = int(box.day.searchsorted(day))
        np.add.at(career, players.searchsorted(box.player[used:end]), box.values[used:end, 0])
        used = end
        snap = daily[day]
        for j, name in enumerate(("seg_offense", "seg_defense")):
            ids = z[name][take]
            small = (career[players.searchsorted(ids)] < 2500).any(axis=1)
            thin[at[take[small]]] = True
            sums = snap.lookup(ids, j).sum(1)
            np.add.at(out[:, j], at[take], (1 - 2 * j) * share[take, None] * sums)
    return rows, out, thin


class LineupHead:
    """Accumulate season moments only after making that season's predictions."""

    def __init__(self) -> None:
        self.season = 0
        self.gram = np.zeros((len(ARMS), 12, 12))  # level, eight controls, O, -D, points

    def predict_then_update(
        self, season: int, context: Float, signal: Float, y: Float
    ) -> tuple[Float, Float, Float]:
        if season <= self.season:
            raise ValueError("lineup seasons must advance")
        predictions, unit, slopes = [], [], []
        for i, gram in enumerate(self.gram):
            x = np.column_stack([np.ones(y.size), context, signal[:, :, i]])
            # Numerically stabilize even a rank-deficient warm-up.
            lhs = gram[:11, :11] + np.eye(11) * 1e-6
            beta = np.linalg.solve(lhs, gram[:11, 11])
            base = np.linalg.solve(lhs[:9, :9], gram[:9, 11] - gram[:9, 9:11].sum(1))
            predictions.append(x @ beta)
            unit.append(x[:, :9] @ base + signal[:, :, i].sum(1))
            slopes.append(beta[-2:])
            entered = np.column_stack([x, y])
            gram += entered.T @ entered
        self.season = season
        return np.column_stack(predictions), np.column_stack(unit), np.stack(slopes)


def summarize(errors: Float, day: Ints, names: Sequence[str] = ARMS) -> dict[str, Any]:
    """Differences all have the same sign convention, adaptive minus comparator."""
    if errors.shape != (day.size, len(names)) or not day.size or not np.isfinite(errors).all():
        raise ValueError("missing or invalid scores")
    week = pure.monday(day)
    diffs = {}
    for j, name in enumerate(names):
        if name != "adaptive":
            pair = compare(errors[:, names.index("adaptive")], errors[:, j], week)
            diffs[name] = {k: pair[k] for k in ("delta", "ci95")}
    return {
        "n": len(day),
        "weeks": len(np.unique(week)),
        "rmse": dict(zip(names, np.sqrt(np.mean(errors**2, axis=0)).tolist(), strict=True)),
        "adaptive_minus": diffs,
    }


def grade(folder: Path, years: Sequence[int]) -> dict[str, Any]:
    def combine(kind: str) -> dict[str, Any]:
        tables = []
        for y in years:
            with np.load(folder / f"{kind}-{y}.npz", allow_pickle=False) as z:
                tables.append({k: z[k] for k in z.files})
        return {k: np.concatenate([t[k] for t in tables]) for k in tables[0]}

    p = combine("possessions")
    m = combine("margins")
    err = p["forecast"] - p["points"][:, None]
    thin = p["thin"]
    return {
        "panel_games": len(np.unique(p["game"])),
        "possessions": summarize(err, p["day"]),
        "unit_slopes": summarize(p["unit"] - p["points"][:, None], p["day"]),
        "inexperienced": summarize(err[thin], p["day"][thin]),
        "margins": summarize(m["forecast"] - m["margin"][:, None], m["day"], (*ARMS, "production")),
    }


def predict(
    replay: Path,
    panels: Path,
    logs: Path,
    fitted: Path,
    output: Path,
    end: int,
    receipt: Mapping[str, Any],
) -> dict[str, Any]:
    players, box = fit.trusted(logs)
    shared = fit.trusted(replay / "shared.pkl")
    games = cohort(shared.pool, fit.checked(replay / "schedule.parquet"), end)
    old = fit.checked(replay / "ratings.parquet")
    joint = json.loads(fit.checked(replay / "joint.json").read_text())["joint_context"]
    strengths = {}
    heads = LineupHead()
    slopes = {}
    for year in range(2018, end + 1):
        path = fitted / f"{year}.parquet"
        _verify_sha256(path, receipt["files"][path.name], path.name)
        daily = ratings(path, old)
        mine = [g for g in games if g.season == year]
        if daily.keys() != {g.day.toordinal() for g in mine}:
            raise ValueError("incomplete rating calendar")
        strengths.update(gaps(mine, shared.minutes, daily))
        z = fit.panel(panels, year)
        rows, signal, thin = lineups(z, mine, daily, players, box)
        codes = z["game_code"][rows]
        if (len(np.unique(codes)), len(rows)) != MATCHED[year]:
            raise ValueError("coverage changed")
        y = z["y_pp100"][rows]
        pred, unit, coef = heads.predict_then_update(year, z["context"][rows], signal, y)
        if year >= 2020:
            slopes[str(year)] = coef.tolist()
            np.savez(
                output / f"possessions-{year}.npz",
                day=z["known_ord"][rows],
                game=codes,
                seq=z["possession_seq"][rows],
                thin=thin,
                points=y,
                forecast=pred,
                unit=unit,
            )

    projected = [
        readable(games, {g: v[i] for g, v in strengths.items()}, first_season=2020)
        for i in range(len(ARMS))
    ]
    for year in range(2020, end + 1):
        mine = [g for g in games if g.season == year]
        pred = np.array(
            [[*(arm[g.game_id] for arm in projected), joint[str(g.game_id)][0]] for g in mine]
        )
        np.savez(
            output / f"margins-{year}.npz",
            day=np.array([g.day.toordinal() for g in mine]),
            game=np.array([g.game_id for g in mine]),
            margin=np.array([g.margin for g in mine]),
            forecast=pred,
        )
    return slopes


def check_development(
    hashes: Mapping[str, str], snapshots: Mapping[str, str], dev: Path, source: str
) -> None:
    earlier = json.loads((dev / "report.json").read_text())
    if earlier["fit"]["src"] != source:
        raise ValueError("source changed since development")
    if earlier["fit"]["end"] != 2024:
        raise ValueError("expected a development report")
    for yr in range(2018, 2025):
        name = f"{yr}.parquet"
        if snapshots[name] != earlier["fit"]["files"][name]:
            raise ValueError(f"changed development ratings for {yr}")
        if yr >= 2020:
            for kind in ("margins", "possessions"):
                name = f"{kind}-{yr}.npz"
                if hashes[name] != earlier["predictions"][name]:
                    raise ValueError(f"changed development forecasts in {name}")


def run(
    replay: Path, panels: Path, logs: Path, fitted: Path, output: Path, dev: Path | None
) -> None:
    head, clean = _git_head()
    if not clean:
        raise ValueError("commit before scoring")
    end = 2024 if dev is None else 2026
    receipt = json.loads((fitted / "fit.json").read_text())
    if receipt["src"] != fit.source_tree(head):
        raise ValueError("source changed between fitting and scoring")
    if receipt["end"] != end or receipt["inputs"] != {
        k: fit.PINS[k] for k in ("manifest.json", "logs.pkl", "shared.pkl", "schedule.parquet")
    }:
        raise ValueError("wrong fit or inputs")
    output.mkdir(mode=0o700)
    slopes = predict(replay, panels, logs, fitted, output, end, receipt)
    hashes = {p.name: digest(p) for p in sorted(output.glob("*.npz"))}
    periods = {"development": list(range(2020, 2025))}
    if dev is not None:
        check_development(hashes, receipt["files"], dev, receipt["src"])
        periods.update({"2025": [2025], "2026": [2026], "later": [2025, 2026]})
    results = {period: grade(output, years) for period, years in periods.items()}
    report = {
        "commit": head,
        "fit": receipt,
        "references": {k: fit.PINS[k] for k in ("ratings.parquet", "joint.json")},
        "predictions": hashes,
        "arms": ARMS,
        "lineup_slopes": slopes,
        "results": results,
    }
    (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    for period, res in results.items():
        for k in ("possessions", "margins"):
            print(period, k, res[k]["n"], res[k]["rmse"], res[k]["adaptive_minus"]["v1"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("replay", "panels", "logs", "fitted", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument(
        "--compare-dev", type=Path, help="required development output to score later seasons"
    )
    a = parser.parse_args()
    run(a.replay, a.panels, a.logs, a.fitted, a.output, a.compare_dev)


if __name__ == "__main__":
    main()
