"""Build and score BIL xRAPM-Pure: v10 without Core6 or outside SDV ratings (#859).

Protocol: docs/research/m12-xrapm-pure-protocol.md. ``dev`` cuts every input after 2022-23 before
anything is fitted and seals the choice. ``stress`` needs that sealed choice, must reproduce its
forecasts exactly, and reports 2023-24 to 2025-26 once. ``close`` is a separate diagnostic.

The candidate never reads Core6 or SDV ratings. Those enter only through the frozen v10 control.
"""

from __future__ import annotations

import argparse
import json
import math
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_compare as compare
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import m12_strength as st
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _paired_week_boot
from bil.evaluation.sub13_development import digest, metrics, subset, write
from bil.evaluation.sub13_v4_eval import LINES_SHA256
from bil.models import bil_xrapm_pure as model
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_v10 as v10
from bil.models.sub13_consensus import consensus_netdiff
from bil.models.sub13_v4 import V4_SLOPE_HL_DAYS
from bil.models.sub13_v6 import V6_AVAIL_FIRST_SEASON
from bil.models.sub13_v9 import load_causal_player_bio
from bil.models.team_outcomes import BoxIndex

XRAPM = pure.FAMILY_ARMS["xrapm"]
KALMAN = "bil_possession_kalman"
KALMAN_WEIGHT = 1 / 3  # the share SDV had beside xRAPM in v10
SUPPORT = tuple(range(2018, DEV[-1] + 1))  # five seasons, used with DEV to choose
CANDIDATES = ("xrapm4", "xrapm4_kalman")
MARGIN = 0.005  # what the filter must gain on SUPPORT, and may lose on DEV


@dataclass(frozen=True)
class Built:
    """Candidate forecasts for every game in the head's history."""

    shared: fr.Shared
    forecasts: dict[str, dict[int, Forecast]]
    evidence: dict[int, int]  # cutoff -> last possession day the filter used


def truncate(shared: fr.Shared, last: int) -> fr.Shared:
    """Drop every game after season ``last`` from every field."""
    ids = {g.game_id for g in shared.pool if g.season <= last}
    out: dict[str, Any] = {}
    for f in fields(shared):
        value = getattr(shared, f.name)
        if isinstance(value, list):
            out[f.name] = [g for g in value if g.game_id in ids]
        else:
            out[f.name] = {
                k: v for k, v in value.items() if (k[0] if isinstance(k, tuple) else k) in ids
            }
    return fr.Shared(**out)


def capture(shared: fr.Shared, data: Path, ratings: Path, panel: Path) -> st.Inputs:
    """v10's own feature build and season sums, without loading any SDV rating."""
    last = max(g.season for g in shared.pool)
    pool, _ = baseline.load_pool(data, ratings, last)
    recent = [g for g in pool if g.season >= V6_AVAIL_FIRST_SEASON]
    _, logs, _ = v2.load_extended_games_and_logs(data, list(range(fr.INDEX_FIRST_SEASON, last + 1)))
    index = BoxIndex.build(logs)
    got: dict[str, Any] = {}
    bio = load_causal_player_bio(data, last)
    st._until_weeks(got)(
        pool, recent, shared.minutes, index, data, panel, bio, {}, ci_od_weight=0.0
    )
    warm = got["pool_warm"]
    weeks = []
    for (season, _), at in got["sorted_wks"]:
        cutoff = min(warm[i].day.toordinal() for i in at)
        features, mask = got["feat_snaps"][season, cutoff]
        active = np.flatnonzero(mask)
        priors = []
        for spm in (got["spm_l"], got["spm_a"], got["spm_b"]):
            o, d = (features[active] @ spm[season][k] for k in (0, 1))
            priors.append((o - np.mean(o), d - np.mean(d)))
        weeks.append(
            st.Week(season, cutoff, tuple(warm[i].game_id for i in at), active, tuple(priors))
        )
    minutes = {k: dict(m) for k, m in {**got["warm_p39_cache"], **shared.minutes}.items()}
    return st.Inputs(
        np.array(got["all_pids"]),
        tuple(got["all_teams"]),
        tuple(got["sorted_reg"]),
        tuple(got["sorted_hier"]),
        tuple(got["sorted_po"]),
        tuple(weeks),
        minutes,
        {g.game_id: (g.home_team, g.away_team) for g in warm},
        {},
    )


def xrapm_games(
    d: st.Inputs, made: Mapping[int, Sequence[tuple[int, Any]]]
) -> tuple[dict[int, model.Sides], dict[str, dict[int, float]]]:
    """Each game's average xRAPM side ratings and its four rating arms."""
    team_at = {name: i for i, name in enumerate(d.teams)}
    sides: dict[int, model.Sides] = {}
    arms: dict[str, dict[int, float]] = {k: {} for k in XRAPM}
    for week in d.weeks:
        team_o, team_d, o, dfn = next(r for c, r in made[week.season] if c == week.cutoff)
        where = {int(d.pids[p]): i for i, p in enumerate(week.active)}
        xspm = sum(week.priors[1])  # the actual-points box prior alone, v10's fourth arm
        columns = np.column_stack([o + dfn, xspm, o.mean(1), dfn.mean(1)])
        cold = np.percentile(columns, 15, axis=0)
        teams = np.column_stack(
            [team_o + team_d, np.zeros(len(d.teams)), team_o.mean(1), team_d.mean(1)]
        )
        for game in week.games:
            home, away = (
                st._team(d.minutes[game, name], where, columns, cold) + teams[team_at[name]]
                for name in d.sides[game]
            )
            for k, arm in enumerate(XRAPM):
                arms[arm][game] = float(home[k] - away[k])
            sides[game] = (float(home[4]), float(home[5]), float(away[4]), float(away[5]))
    return sides, arms


def kalman_games(d: st.Inputs, snapshots: Mapping[int, model.Snapshot]) -> dict[int, model.Sides]:
    out = {}
    for week in d.weeks:
        snapshot = snapshots[week.cutoff]
        for game in week.games:
            (ho, hd), (ao, ad) = (
                model.project(snapshot, d.minutes[game, name], int(name)) for name in d.sides[game]
            )
            out[game] = (ho, hd, ao, ad)
    return out


def forecast(
    shared: fr.Shared, arms: Mapping[str, Mapping[int, float]], weights: Mapping[str, float],
    sides: Mapping[int, model.Sides],
) -> dict[int, Forecast]:  # fmt: skip
    """v10's scale matching and head on a different set of ratings."""
    slots = {k: np.array([arms[k][g.game_id] for g in shared.avail]) for k in weights}
    net = consensus_netdiff(
        shared.pool,
        shared.avail,
        slots,
        tuple(weights),
        w684=0.0,
        slope_hl_days=V4_SLOPE_HL_DAYS,
        arm_weights=dict(weights),
    )
    rating, tilt, product = model.side_features(sides)
    return v10.fit_v10_consensus_head(
        shared.pool,
        shared.panel,
        net,
        shared.lc_xortg_net,
        warm_v10_net=rating,
        warm_v10_od_asym=tilt,
        od_prod_diff=product,
        lt_out_diff=shared.lt_out_diff,
        new_tm_diff=shared.new_tm_diff,
        gnum_map=shared.gnum_map,
        dens34_diff=shared.dens34_diff,
        m3p_diff=shared.m3p_diff,
    )


def candidates(shared: fr.Shared, data: Path, ratings: Path, panel: Path) -> Built:
    d = capture(shared, data, ratings, panel)
    seasons = sorted({w.season for w in d.weeks})
    xrapm, arms = xrapm_games(d, {y: st._season(d, st.Settings(), y) for y in seasons})
    cutoffs = [(w.season, w.cutoff) for w in d.weeks]
    snapshots = model.build_ratings(data, panel, cutoffs, seasons[-1])
    kalman = kalman_games(d, snapshots)
    arms[KALMAN] = model.side_features(kalman)[0]
    rest = (1 - KALMAN_WEIGHT) / len(XRAPM)
    made = {
        "xrapm4": forecast(shared, arms, {k: 1 / 4 for k in XRAPM}, xrapm),
        "xrapm3": forecast(shared, arms, {k: 1 / 3 for k in XRAPM[:3]}, xrapm),
        "kalman": forecast(shared, arms, {KALMAN: 1.0}, kalman),
        "xrapm4_kalman": forecast(
            shared,
            arms,
            {**{k: rest for k in XRAPM}, KALMAN: KALMAN_WEIGHT},
            model.blend(xrapm, kalman, KALMAN_WEIGHT),
        ),
    }
    return Built(shared, made, {c: s.evidence_day for c, s in snapshots.items()})


def control(
    shared: fr.Shared, suite: Path, core: Path, sealed: Mapping[int, Sequence[float]], last: int
) -> tuple[dict[int, Forecast], float]:
    """Frozen v10 from its own cached signals, and its largest gap to the sealed forecasts."""
    ratings = pure.load_suite(suite)
    with core.open("rb") as stream:
        signals = pickle.load(stream)  # noqa: S301 - private cache written by #831
    made = pure.v10_head(shared, ratings, st.signal(shared, ratings, signals))
    gaps = [
        max(abs(made[g.game_id].margin - m), abs(made[g.game_id].probability - p))
        for g in shared.avail
        if g.season <= last
        for m, p in (sealed[g.game_id],)
    ]
    return made, max(gaps)


def support(shared: fr.Shared, forecasts: Mapping[str, Mapping[int, Forecast]]) -> dict[str, Any]:
    """The five seasons v10's full inputs reach before Stress."""
    rows = [g for g in shared.pool if g.season in SUPPORT]
    return {
        "games": len(rows),
        "arms": {k: metrics(rows, subset(rows, f)) for k, f in forecasts.items()},
        "minus_v10": {
            k: _paired_week_boot(rows, subset(rows, f), subset(rows, forecasts["v10"]))
            for k, f in forecasts.items()
            if k != "v10"
        },
    }


def select(dev: Mapping[str, Any], five: Mapping[str, Any]) -> str:
    """The filter must earn its place on five seasons without giving up more than that on DEV."""

    def rmse(card: Mapping[str, Any], arm: str) -> float:
        return float(card["arms"][arm]["margin_rmse"])

    simple, full = CANDIDATES
    gained = rmse(five, simple) - rmse(five, full)
    lost = rmse(dev, full) - rmse(dev, simple)
    return full if gained >= MARGIN and lost <= MARGIN else simple


def verdict(stress: Mapping[str, Any], name: str) -> dict[str, Any]:
    """Rules fixed before Stress. None of them can replace v10."""
    arms, paired = stress["combined"]["arms"], stress["combined"]["paired"][f"{name}_minus_v10"]
    loss = arms[name]["win_log_loss"] - arms["v10"]["win_log_loss"]
    return {
        "delta_rmse": paired["delta_rmse"],
        "ci95": paired["ci95"],
        "delta_log_loss": loss,
        "beats_v10": paired["ci95"][1] < 0 and loss <= 0.001,
        "enroll_beside_v10": paired["delta_rmse"] <= 0.03
        and paired["ci95"][1] <= 0.06
        and loss <= 0.001,
    }


def _rows(forecasts: Mapping[int, Forecast]) -> dict[str, list[float]]:
    return {str(k): [f.margin, f.probability] for k, f in sorted(forecasts.items())}


def _sealed_v10(path: Path) -> dict[int, Sequence[float]]:
    return {int(k): v for k, v in json.loads(path.read_text())["v10"].items()}


def _seal(output: Path, built: Built, forecasts: Mapping[str, Mapping[int, Forecast]],
          record: dict[str, Any]) -> dict[str, Any]:  # fmt: skip
    output.mkdir(parents=True)
    write(output / "predictions.json", {k: _rows(f) for k, f in forecasts.items()})
    late = [c - e for c, e in built.evidence.items()]
    sources = (Path(model.__file__), Path(__file__))
    record = {
        "issue": 859,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "code_sha256": {p.name: digest(p) for p in sources},
        "smallest_days_from_evidence_to_cutoff": min(late),
        **record,
        "predictions_sha256": digest(output / "predictions.json"),
    }
    write(output / "results.json", record)
    return record


def run_dev(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    shared = truncate(fr.load_shared(*[paths.cache] * 4), DEV[-1])
    built = candidates(shared, paths.data, paths.ratings, paths.panel)
    # v10's consensus needs every 2021-25 game in its cached arms, so it runs on the full history.
    # Its weekly fits only look back, and the gap to its sealed DEV forecasts is checked.
    whole = fr.load_shared(*[paths.cache] * 4)
    made, gap = control(whole, paths.suite, paths.core, _sealed_v10(paths.v10), DEV[-1])
    ids = {g.game_id for g in shared.pool}
    forecasts = {"v10": {k: f for k, f in made.items() if k in ids}, **built.forecasts}
    dev = fr.scorecard(
        [g for g in shared.avail if g.season in DEV],
        forecasts,
        [(k, "v10") for k in built.forecasts] + [("xrapm4_kalman", "xrapm4")],
    )
    five = support(shared, forecasts)
    return _seal(
        paths.output,
        built,
        forecasts,
        {
            "stage": "dev",
            "last_season_loaded": DEV[-1],
            "v10_largest_gap_to_sealed": gap,
            "selected": select(dev["dev"], five),
            "dev": dev,
            "five_seasons": five,
        },
    )


def run_stress(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    chosen = json.loads((paths.dev / "results.json").read_text())
    if digest(paths.dev / "predictions.json") != chosen["predictions_sha256"]:
        raise ValueError("sealed DEV predictions changed")
    for source in (Path(model.__file__), Path(__file__)):
        if digest(source) != chosen["code_sha256"][source.name]:
            raise ValueError(f"{source.name} changed after DEV was sealed")
    name = chosen["selected"]
    shared = fr.load_shared(*[paths.cache] * 4)
    built = candidates(shared, paths.data, paths.ratings, paths.panel)
    before = json.loads((paths.dev / "predictions.json").read_text())
    drift = max(
        max(abs(built.forecasts[arm][int(k)].margin - m),
            abs(built.forecasts[arm][int(k)].probability - p))
        for arm in built.forecasts
        for k, (m, p) in before[arm].items()
    )  # fmt: skip
    if drift > 1e-9:
        raise ValueError(f"adding later seasons moved earlier forecasts by {drift}")
    made, gap = control(shared, paths.suite, paths.core, _sealed_v10(paths.v10), STRESS[-1])
    rows = json.loads(paths.sealed.read_text())["rows"]
    controls = {
        c: {r["game_id"]: Forecast(*r["forecasts"][c]) for r in rows} for c in compare.CONTROLS
    }
    gap = max(gap, *(abs(made[r["game_id"]].margin - r["forecasts"]["candidate"][0]) for r in rows))
    if gap > 1e-9:
        raise ValueError("v10 does not reproduce its sealed forecasts")
    scored = {"v10": made, **{k: built.forecasts[k] for k in CANDIDATES}}
    stress = fr.scorecard(
        [g for g in shared.avail if g.season in STRESS],
        {**scored, **controls},
        [
            *((k, "v10") for k in CANDIDATES),
            ("xrapm4_kalman", "xrapm4"),
            *((k, c) for k in scored for c in compare.CONTROLS),
        ],
    )
    return _seal(
        paths.output,
        built,
        scored,
        {
            "stage": "stress",
            "dev_results_sha256": digest(paths.dev / "results.json"),
            "largest_change_to_dev_forecasts": drift,
            "v10_largest_gap_to_sealed": gap,
            "selected": name,
            "verdict": verdict(stress, name),
            "gates": {k: compare.gates(stress, k) for k in scored},
            "stress": stress,
        },
    )


def run_close(paths: argparse.Namespace) -> dict[str, Any]:
    """Closing-spread diagnostic on sealed forecasts. It cannot change any choice."""
    import duckdb

    record = json.loads((paths.run / "results.json").read_text())
    if digest(paths.run / "predictions.json") != record["predictions_sha256"]:
        raise ValueError("sealed predictions changed")
    if digest(paths.lines) != LINES_SHA256:
        raise ValueError("#671 lines digest mismatch")
    with duckdb.connect() as db:
        quotes = db.execute(
            "SELECT game_id, value FROM read_parquet(?) "
            "WHERE segment='regular' AND market='spread' AND phase='close'",
            [str(paths.lines)],
        ).fetchall()
    spread = {int(k): -float(v) for k, v in quotes if v is not None and math.isfinite(float(v))}
    if len(spread) != len(quotes):
        raise ValueError("duplicate or invalid closing line")
    saved = json.loads((paths.run / "predictions.json").read_text())
    shared = fr.load_shared(*[paths.cache] * 4)
    out: dict[str, Any] = {"diagnostic_only": True, "selected": record["selected"], "scopes": {}}
    for period, games in fr.scopes([g for g in shared.avail if g.season in STRESS]).items():
        covered = [g for g in games if g.game_id in spread]
        y = np.array([g.margin for g in covered], dtype=np.float64)
        market = np.array([spread[g.game_id] for g in covered])
        week = np.array([g.week_monday_ord for g in covered], dtype=np.int64)
        out["scopes"][period] = {
            "games": len(covered),
            "missing": len(games) - len(covered),
            "close_rmse": float(np.sqrt(np.mean((y - market) ** 2))),
            "minus_close": {
                arm: dict(
                    paired_bootstrap(
                        y,
                        np.array([rows[str(g.game_id)][0] for g in covered]),
                        market,
                        week,
                        draws=10_000,
                        seed=535,
                    )
                )
                for arm, rows in saved.items()
            },
        }
    write(paths.run / "close.json", out)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = ("cache", "data", "ratings", "panel", "suite", "core", "v10", "output")
    for command, flags in {
        "dev": build,
        "stress": (*build, "dev", "sealed"),
        "close": ("cache", "run", "lines"),
    }.items():
        made = sub.add_parser(command)
        for flag in flags:
            made.add_argument(f"--{flag}", type=Path, required=True)
    paths = parser.parse_args(argv)
    if paths.command == "close":
        scope = run_close(paths)["scopes"]["combined"]
        print(scope["close_rmse"], {k: v["delta_rmse"] for k, v in scope["minus_close"].items()})
        return 0
    if paths.command == "dev":
        record = run_dev(paths)
        cards = {"dev": record["dev"]["dev"], "five": record["five_seasons"]}
    else:
        record = run_stress(paths)
        cards = {k: record["stress"][k] for k in ("gold", "silver", "combined")}
        print(record["verdict"])
    print("selected", record["selected"], "v10 gap", record["v10_largest_gap_to_sealed"])
    for label, card in cards.items():
        print(label, {k: round(v["margin_rmse"], 4) for k, v in card["arms"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
