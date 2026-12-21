"""Standalone BIL families and the value of each part of v10 on matched inputs (#780).

v10's ratings are recomputed from its frozen solver and every signal is scored on the same
``Return-EB-v6`` minutes and context. A factorial over the three rating families and v10's
rating-derived side features separates main effects from interactions. Nothing is tuned.
"""

from __future__ import annotations

import argparse
import bisect
import inspect
import itertools
import json
import math
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_player_scorecard as player
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.m11_ratings import RatingSnapshot, checked_snapshot
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters
from bil.evaluation.sub13_development import digest, subset, write
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_v10 as v10
from bil.models.sub13_consensus import CORE6_ARMS, compute_arm_slot_diffs, consensus_netdiff
from bil.models.sub13_v4 import V4_SLOPE_HL_DAYS
from bil.models.sub13_v6 import V6_AVAIL_FIRST_SEASON
from bil.models.sub13_v8 import V8_PLAYOFF_WEIGHT, V8_TEAM_LAM
from bil.models.sub13_v9 import load_causal_player_bio
from bil.models.team_outcomes import BoxIndex

FloatArray = NDArray[np.float64]

FAMILY_ARMS: dict[str, tuple[str, ...]] = {
    "core6": CORE6_ARMS,
    "xrapm": ("v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50", "v3_xspm_actual"),
    "sdv": (v10.V10_SDV_CI_ARM,),
}
# v10's fixed family weights.
FAMILY_WEIGHTS = {"core6": 0.25, "xrapm": 0.50, "sdv": 0.25}
_HOOK_AFTER = "        cd = float(np.percentile(d_avg, 15))\n"


@dataclass(frozen=True)
class Suite:
    """v10 solver outputs plus the weekly player maps captured from it."""

    slots: dict[str, FloatArray]
    warm_net: dict[int, float]
    warm_od: dict[int, float]
    od_prod: dict[int, float]
    weeks: list[tuple[date, dict[int, float], dict[int, float], float, float, dict[int, float]]]
    ci_slots: FloatArray
    ci_warm_net: dict[int, float]
    ci_warm_od: dict[int, float]
    ci_days: list[int]
    ci_by_date: dict[int, Any]


class _SuiteUnpickler(pickle.Unpickler):
    """A cache written under ``python -m`` names the class in ``__main__``."""

    def find_class(self, module: str, name: str) -> Any:
        return Suite if name == "Suite" else super().find_class(module, name)


def load_suite(cache: Path) -> Suite:
    """Read the private suite cache written by this module."""
    with cache.open("rb") as stream:
        suite = _SuiteUnpickler(stream).load()
    if not isinstance(suite, Suite):
        raise ValueError("unexpected suite cache contents")
    return suite


def _hooked_suite(captured: list[Any]) -> Any:
    """``compute_v10_xrapm_suite`` recompiled with one line that records each week's maps.

    The frozen module is not edited. The caller verifies that the recompiled solver still
    reproduces v10's sealed predictions.
    """
    source = inspect.getsource(v10.compute_v10_xrapm_suite)
    if source.count(_HOOK_AFTER.strip()) != 1:
        raise ValueError("v10 solver source no longer matches the capture point")
    start = source.index(_HOOK_AFTER.strip())
    end = source.index("\n", start) + 1
    hook = "        _CAPTURE.append((pool_warm[idxs[0]].day, om, dm, co, cd, dict(xspm_act_map)))\n"
    namespace = dict(vars(v10))
    namespace["_CAPTURE"] = captured
    exec(  # noqa: S102 - recompiles this repository's own function
        "from __future__ import annotations\n" + source[:end] + hook + source[end:], namespace
    )
    return namespace["compute_v10_xrapm_suite"]


def build_suite(shared: fr.Shared, data: Path, ratings_csv: Path, panel_cache: Path) -> Suite:
    pool, _ = baseline.load_pool(data, ratings_csv, STRESS[-1])
    avail = [g for g in pool if g.season >= DEV[0]]
    games_18 = [g for g in pool if g.season >= V6_AVAIL_FIRST_SEASON]
    _, logs, _ = v2.load_extended_games_and_logs(
        data, list(range(fr.INDEX_FIRST_SEASON, STRESS[-1] + 1))
    )
    index = BoxIndex.build(logs)
    del logs
    last = max(g.season for g in avail)
    ci_days, ci_by_date, _ = v10.load_causal_sdv_current_impact(data, last)
    ci_slots, ci_warm_net, ci_warm_od, ci_raw, _ = v10.compute_sdv_ci_slot_and_od(
        pool, avail, games_18, shared.minutes, index, ci_days, ci_by_date
    )
    captured: list[Any] = []
    slots, warm_net, warm_od, od_prod, _ = _hooked_suite(captured)(
        pool,
        games_18,
        shared.minutes,
        index,
        data,
        panel_cache,
        load_causal_player_bio(data, last),
        ci_raw,
        playoff_weight=V8_PLAYOFF_WEIGHT,
        team_lam=V8_TEAM_LAM,
        pen_o=v10.V10_XSPM_PEN_O,
        pen_d=v10.V10_XSPM_PEN_D,
        ci_od_weight=v10.V10_CI_OD_WEIGHT,
    )
    keep = np.array([g.season >= DEV[0] for g in games_18], dtype=bool)
    return Suite(
        {k: np.asarray(v[keep]) for k, v in slots.items()},
        dict(warm_net),
        dict(warm_od),
        dict(od_prod),
        captured,
        ci_slots,
        dict(ci_warm_net),
        dict(ci_warm_od),
        list(ci_days),
        dict(ci_by_date),
    )


def signals(shared: fr.Shared, suite: Suite, adapters: Mapping[str, Any]) -> dict[str, FloatArray]:
    core = compute_arm_slot_diffs(shared.avail, shared.minutes, adapters, CORE6_ARMS)
    return {
        **core,
        **{k: suite.slots[k] for k in FAMILY_ARMS["xrapm"]},
        v10.V10_SDV_CI_ARM: suite.ci_slots,
    }


def net(
    shared: fr.Shared, arms: Mapping[str, FloatArray], families: Sequence[str]
) -> dict[int, float]:
    """Scale-matched consensus of ``families`` with v10's relative weights."""
    total = sum(FAMILY_WEIGHTS[f] for f in families)
    weights = {
        arm: FAMILY_WEIGHTS[f] / total / len(FAMILY_ARMS[f])
        for f in families
        for arm in FAMILY_ARMS[f]
    }
    return consensus_netdiff(
        shared.pool,
        shared.avail,
        arms,
        tuple(weights),
        w684=0.0,
        slope_hl_days=V4_SLOPE_HL_DAYS,
        arm_weights=weights,
    )


def v10_head(shared: fr.Shared, suite: Suite, signal: Mapping[int, float]) -> dict[int, Forecast]:
    """The v10 head with its rating-derived side features, as v10 fit it."""
    warm_net, warm_od = v10.blend_warm_v10_with_ci(
        suite.warm_net,
        suite.warm_od,
        suite.ci_warm_net,
        suite.ci_warm_od,
        ci_weight=v10.V10_CI_OD_WEIGHT,
    )
    return v10.fit_v10_consensus_head(
        shared.pool,
        shared.panel,
        signal,
        shared.lc_xortg_net,
        warm_v10_net=warm_net,
        warm_v10_od_asym=warm_od,
        od_prod_diff=suite.od_prod,
        lt_out_diff=shared.lt_out_diff,
        new_tm_diff=shared.new_tm_diff,
        gnum_map=shared.gnum_map,
        dens34_diff=shared.dens34_diff,
        m3p_diff=shared.m3p_diff,
    )


def common_head(shared: fr.Shared, signal: Mapping[int, float]) -> dict[int, Forecast]:
    """The Frontier common head applied to an already scale-matched signal."""
    zeros = {g.game_id: 0.0 for g in shared.pool}
    return v10.fit_v10_consensus_head(
        shared.pool,
        shared.panel,
        signal,
        shared.lc_xortg_net,
        warm_v10_net={g.game_id: float(g.netdiff_slots) for g in shared.pool},
        warm_v10_od_asym=zeros,
        od_prod_diff=zeros,
        lt_out_diff=shared.lt_out_diff,
        new_tm_diff=shared.new_tm_diff,
        gnum_map=shared.gnum_map,
        dens34_diff=shared.dens34_diff,
        m3p_diff=shared.m3p_diff,
    )


def shapley(values: Mapping[frozenset[str], float], parts: Sequence[str]) -> dict[str, Any]:
    """Shapley credit for each part and pairwise interaction, from a full factorial."""
    n = len(parts)
    main = {}
    for part in parts:
        others = [p for p in parts if p != part]
        total = 0.0
        for k in range(n):
            for subset_ in itertools.combinations(others, k):
                weight = math.factorial(k) * math.factorial(n - k - 1) / math.factorial(n)
                base = frozenset(subset_)
                total += weight * (values[base | {part}] - values[base])
        main[part] = total
    pairs = {}
    for a, b in itertools.combinations(parts, 2):
        others = [p for p in parts if p not in (a, b)]
        terms = [
            values[frozenset(s) | {a, b}]
            - values[frozenset(s) | {a}]
            - values[frozenset(s) | {b}]
            + values[frozenset(s)]
            for k in range(len(others) + 1)
            for s in itertools.combinations(others, k)
        ]
        pairs[f"{a}+{b}"] = float(np.mean(terms))
    return {"main": main, "pairwise_interaction": pairs}


class WeeklyPlayers:
    """Player-rating adapter over dated O/D maps; a map serves from its own date on."""

    def __init__(
        self, model_id: str, rows: Sequence[tuple[date, Mapping[int, float], Mapping[int, float]]],
        cold: Sequence[tuple[float, float]],
    ) -> None:  # fmt: skip
        self.model_id = model_id
        self.config_hash = "0" * 64
        self.days = [r[0] for r in rows]
        self.rows = rows
        self.cold = cold

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        position = bisect.bisect_right(self.days, day) - 1
        if position < 0:
            raise ValueError(f"{self.model_id}: no rating on or before {day}")
        _, offense, defense = self.rows[position]
        ids = np.array(sorted(offense), dtype=np.int64)
        return RatingSnapshot(
            self.model_id,
            self.config_hash,
            day,
            season,
            ids,
            np.array([offense[p] for p in ids.tolist()]),
            np.array([defense[p] for p in ids.tolist()]),
            cold=(float(self.cold[position][0]), float(self.cold[position][1])),
        )


class MeanRatings:
    """Weighted mean of rating adapters; a player missing from one takes its cold value."""

    def __init__(self, model_id: str, parts: Sequence[tuple[float, Any]]) -> None:
        self.model_id = model_id
        self.config_hash = "0" * 64
        self.parts = parts
        self._cache: dict[tuple[int, date], RatingSnapshot] = {}

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        key = season, day
        if key not in self._cache:
            snaps = [(w, checked_snapshot(a, season, day)) for w, a in self.parts]
            ids = np.unique(np.concatenate([s.player_id for _, s in snaps]))
            total = sum(w for w, _ in snaps)
            offense, defense = np.zeros(ids.size), np.zeros(ids.size)
            for weight, snap in snaps:
                o = np.full(ids.size, snap.cold[0])
                d = np.full(ids.size, snap.cold[1])
                at = np.searchsorted(ids, snap.player_id)
                o[at], d[at] = snap.o_impact, snap.d_impact
                offense += weight / total * o
                defense += weight / total * d
            cold = (
                sum(w * s.cold[0] for w, s in snaps) / total,
                sum(w * s.cold[1] for w, s in snaps) / total,
            )
            self._cache[key] = RatingSnapshot(
                self.model_id,
                self.config_hash,
                day,
                season,
                ids,
                offense,
                defense,
                cold=cold,
            )
        return self._cache[key]


def player_adapters(suite: Suite, adapters: Mapping[str, Any]) -> dict[str, Any]:
    xrapm = WeeklyPlayers(
        "xrapm",
        [(d, o, dd) for d, o, dd, _, _, _ in suite.weeks],
        [(co, cd) for _, _, _, co, cd, _ in suite.weeks],
    )
    # The captured xSPM map is a total only; split it evenly between offence and defence.
    halves = [{p: v / 2 for p, v in s.items()} for *_, s in suite.weeks]
    xspm = WeeklyPlayers(
        "xspm",
        [(w[0], h, h) for w, h in zip(suite.weeks, halves, strict=True)],
        [(float(np.percentile(list(h.values()), 15)),) * 2 for h in halves],
    )
    sdv = WeeklyPlayers(
        "sdv",
        [
            (date.fromordinal(d), suite.ci_by_date[d][0], suite.ci_by_date[d][1])
            for d in suite.ci_days
        ],
        [(suite.ci_by_date[d][3], suite.ci_by_date[d][4]) for d in suite.ci_days],
    )
    core6 = MeanRatings("core6", [(1.0, adapters[a]) for a in CORE6_ARMS])
    bil = MeanRatings("xrapm_family", [(3.0, xrapm), (1.0, xspm)])
    return {
        "core6": core6,
        "xrapm": xrapm,
        "xspm": xspm,
        "sdv": sdv,
        "v10_blend": MeanRatings("v10_blend", [(0.25, core6), (0.50, bil), (0.25, sdv)]),
    }


def _subgroups(shared: fr.Shared, games: Sequence[Any]) -> dict[str, list[Any]]:
    def lost(g: Any) -> float:
        home, away = shared.panel[g.game_id]
        return float(home.lost + away.lost)

    cut = float(np.quantile([lost(g) for g in games], 0.75))
    return {
        "first_20_games": [g for g in games if shared.gnum_map[g.game_id] <= 20],
        "after_60_games": [g for g in games if shared.gnum_map[g.game_id] > 60],
        "either_back_to_back": [g for g in games if g.b2b_home or g.b2b_away],
        "top_quartile_absent_minutes": [g for g in games if lost(g) >= cut],
    }


def run(
    data: Path,
    ratings_csv: Path,
    fixture: Path,
    panel_cache: Path,
    cache: Path,
    suite_cache: Path,
    sealed: Path,
    output: Path,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(output)
    shared = fr.load_shared(cache, data, ratings_csv, panel_cache)
    if suite_cache.exists():
        suite = load_suite(suite_cache)
    else:
        suite = build_suite(shared, data, ratings_csv, panel_cache)
        with suite_cache.open("xb") as stream:
            pickle.dump(suite, stream)
    adapters = _load_m11_adapters(data, fixture, sorted({g.season for g in shared.avail}))
    arms = signals(shared, suite, adapters)
    stress_games = [g for g in shared.avail if g.season in STRESS]
    dev_games = [g for g in shared.avail if g.season in DEV]
    sealed_fc = {
        row["game_id"]: Forecast(*row["forecasts"]["candidate"])
        for row in json.loads(sealed.read_text())["rows"]
    }

    families = tuple(FAMILY_ARMS)
    forecasts: dict[str, dict[int, Forecast]] = {}
    subsets = [s for k in (1, 2, 3) for s in itertools.combinations(families, k)]
    for chosen in subsets:
        signal = net(shared, arms, chosen)
        name = "+".join(chosen)
        forecasts[f"{name}|common"] = common_head(shared, signal)
        forecasts[f"{name}|side"] = v10_head(shared, suite, signal)
    full = "+".join(families)
    reproduced = max(
        abs(forecasts[f"{full}|side"][g].margin - f.margin) for g, f in sealed_fc.items()
    )
    if reproduced > 1e-9:
        raise ValueError(f"recompiled solver does not reproduce sealed v10: {reproduced}")
    for arm in ("v3_xspm_actual", "v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50"):
        forecasts[f"{arm}|common"] = fr.forecast(shared, arms[arm])
    xrapm_only = consensus_netdiff(
        shared.pool,
        shared.avail,
        arms,
        ("v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50"),
        w684=0.0,
        slope_hl_days=V4_SLOPE_HL_DAYS,
    )
    forecasts["xrapm_no_xspm|common"] = common_head(shared, xrapm_only)

    contrasts = [
        (f"{full}|side", f"{full}|common"),
        (f"{full}|common", "core6|common"),
        (f"{full}|common", "xrapm|common"),
        ("xrapm|common", "core6|common"),
        ("sdv|common", "core6|common"),
        ("v3_xspm_actual|common", "xrapm_no_xspm|common"),
    ]
    contrasts += [(f"{full}|side", f"{'+'.join(s)}|side") for s in subsets if len(s) == 2]

    factorial: dict[str, Any] = {}
    parts = (*families, "side_features")
    for label, games in (("dev", dev_games), ("stress", stress_games)):
        y = np.array([g.margin for g in games], dtype=np.float64)
        values: dict[frozenset[str], float] = {}
        # With no rating family the head still has its context, so that is the base case.
        base = common_head(shared, {g.game_id: 0.0 for g in shared.pool})
        base_side = v10_head(shared, suite, {g.game_id: 0.0 for g in shared.pool})
        for chosen in [(), *subsets]:
            for side in (False, True):
                if chosen:
                    fc = forecasts[f"{'+'.join(chosen)}|{'side' if side else 'common'}"]
                else:
                    fc = base_side if side else base
                error = y - np.array([fc[g.game_id].margin for g in games])
                key = frozenset(chosen) | ({"side_features"} if side else set())
                values[key] = float(np.sqrt(np.mean(error**2)))
        factorial[label] = {
            "rmse_by_cell": {"+".join(sorted(k)) or "context_only": v for k, v in values.items()},
            "shapley_rmse_change": shapley(values, parts),
        }

    subgroup = {
        name: fr.scorecard(rows, forecasts, contrasts[:4])["combined"]
        for name, rows in _subgroups(shared, stress_games).items()
    }
    panel = player.build_panel(data)
    ratings = player_adapters(suite, adapters)
    record = {
        "issue": 780,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "v10_reproduction_max_margin_gap": reproduced,
        "shared_inputs_sha256": fr.shared_digest(shared),
        "stress": fr.scorecard(stress_games, forecasts, contrasts),
        "dev": fr.scorecard(dev_games, forecasts, contrasts),
        "subgroups_stress": subgroup,
        "factorial": factorial,
        "players": player.score(
            panel,
            ratings,
            [("xrapm", "core6"), ("v10_blend", "core6"), ("sdv", "core6"), ("xspm", "xrapm")],
        ),
    }
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {
            name: {str(k): [f.margin, f.probability] for k, f in subset(shared.avail, fc).items()}
            for name, fc in forecasts.items()
        },
    )
    record["predictions_sha256"] = digest(output / "predictions.json")
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    flags = ("data", "ratings", "fixture", "panel-cache", "cache", "suite", "sealed", "output")
    for flag in flags:
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    record = run(
        args.data,
        args.ratings,
        args.fixture,
        args.panel_cache,
        args.cache,
        args.suite,
        args.sealed,
        args.output,
    )
    print({k: round(v["margin_rmse"], 4) for k, v in record["stress"]["combined"]["arms"].items()})
    print(record["factorial"]["stress"]["shapley_rmse_change"])
    print(record["factorial"]["dev"]["shapley_rmse_change"])
    print({k: round(v["rmse"]["all"], 4) for k, v in record["players"]["arms"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
