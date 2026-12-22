"""v10 with older injury reports (#833). Protocol: docs/research/m12-early-protocol.md."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import m12_strength as st
from bil.evaluation import m12_strength_run as run
from bil.evaluation.m12_strength import CHOOSE, FloatArray
from bil.evaluation.sub13_baseline import STRESS
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters, _substitute_eb_684
from bil.models import sub13_v10 as v10
from bil.models.sub13_v6 import V6_AVAIL_FIRST_SEASON

LEADS = (1440, 360, 120, 30)
LINES_SHA256 = "322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7"


def build_shared(lead: int, data: Path, ratings: Path, panel: Path, keep: dict[str, Any] | None = None) -> fr.Shared:  # noqa: E501  # fmt: skip
    """#767's pregame build with every report cutoff moved from 30 minutes to ``lead``.

    ``keep`` receives the merged reports, box index and #684 ratings the build used.
    """
    source = inspect.getsource(fr.build_shared)
    if source.count("lead_minutes=30") != 3:
        raise ValueError("the shared build no longer has three report cutoffs")
    namespace = dict(vars(fr))
    code = source.replace("lead_minutes=30", f"lead_minutes={int(lead)}")
    line = "    panel = workloads(games_18, index_warm, reports)\n"
    if keep is not None:
        if code.count(line) != 1:
            raise ValueError("the shared build no longer matches the capture point")
        namespace["_KEEP"] = keep
        code = code.replace(
            line, line + "    _KEEP.update(reports=reports, index=index_warm, ratings=ratings)\n"
        )
    exec("from __future__ import annotations\n" + code, namespace)  # noqa: S102
    made = namespace["build_shared"](data, ratings, panel)
    if not isinstance(made, fr.Shared):
        raise TypeError("unexpected shared build")
    return made


class Refit:
    """v10's margins for any projected minutes. The ratings do not depend on minutes."""

    def __init__(self, shared: fr.Shared, kept: Mapping[str, Any], args: argparse.Namespace) -> None:  # noqa: E501  # fmt: skip
        self.shared, self.index, self.ratings = shared, kept["index"], kept["ratings"]
        solver = st.Solver(args.solver, workers=2)
        try:
            self.weekly = solver.ratings(st.Settings())
        finally:
            solver.close()
        self.inputs = solver.inputs
        self.days, self.by_date, _ = v10.load_causal_sdv_current_impact(args.data, STRESS[-1])
        self.suite = pure.load_suite(args.suite)
        seasons = sorted({g.season for g in shared.avail})
        self.adapters = _load_m11_adapters(args.data, args.fixture, seasons)

    def margins(self, minutes: Mapping[tuple[int, str], Mapping[int, float]]) -> FloatArray:
        # v10 scales its consensus by #684's own sums, so those follow the minutes too.
        ids = {g.game_id for g in self.shared.avail}
        mine = {k: dict(v) for k, v in minutes.items()}
        pool = _substitute_eb_684(
            self.shared.pool, self.ratings, {k: v for k, v in mine.items() if k[0] in ids}
        )
        avail = [g for g in pool if g.game_id in ids]
        shared = replace(self.shared, pool=pool, avail=avail, minutes=mine)
        recent = [g for g in shared.pool if g.season >= V6_AVAIL_FIRST_SEASON]
        slots, net, od, raw, _ = v10.compute_sdv_ci_slot_and_od(
            shared.pool, shared.avail, recent, shared.minutes, self.index, self.days, self.by_date
        )
        inputs = replace(
            self.inputs, minutes={**self.inputs.minutes, **shared.minutes}, ci=dict(raw)
        )
        suite = replace(self.suite, ci_slots=slots, ci_warm_net=dict(net), ci_warm_od=dict(od))
        suite = st.rebuild(inputs, self.weekly, suite, shared.avail)
        # The box-prior arm follows the same minutes, so it is rebuilt here as v10 builds it.
        prior = box_prior(inputs, shared.avail)
        suite = replace(suite, slots={**suite.slots, "v3_xspm_actual": prior})
        signals = pure.signals(shared, suite, self.adapters)
        core = {k: signals[k] for k in pure.FAMILY_ARMS["core6"]}
        return st.margins(st.design(shared, suite, core), st.Head())


def forecast(lead: int, args: argparse.Namespace) -> None:
    kept: dict[str, Any] = {}
    shared = build_shared(lead, args.data, args.ratings, args.panel, kept)
    margin = Refit(shared, kept, args).margins(shared.minutes)
    heard = [sum(w.reason == "reported" for w in shared.panel[g.game_id]) if g.game_id in shared.panel else 0 for g in shared.pool]  # noqa: E501  # fmt: skip
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / f"lead-{lead}.pkl").open("xb") as stream:
        pickle.dump({"margin": margin, "teams_reported": np.array(heard)}, stream)
    print(lead, "done", flush=True)


def box_prior(d: st.Inputs, avail: Sequence[Any]) -> FloatArray:
    out: dict[int, float] = {}
    for week in d.weeks:
        value = week.priors[1][0] + week.priors[1][1]
        rating = {int(d.pids[p]): float(v) for p, v in zip(week.active, value, strict=True)}
        cold = float(np.percentile(value, 15))
        for game in week.games:
            home, away = (sum(m / 48 * rating.get(p, cold) for p, m in d.minutes[game, t].items()) for t in d.sides[game])  # noqa: E501  # fmt: skip
            out[game] = home - away
    return np.array([out[g.game_id] for g in avail])


def lines(path: Path) -> dict[str, dict[int, float]]:
    """Home margin implied by the stored opening and closing spreads. Scoring only."""
    import duckdb

    if hashlib.sha256(path.read_bytes()).hexdigest() != LINES_SHA256:
        raise ValueError("#671 lines digest mismatch")
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT game_id, phase, value FROM read_parquet(?) WHERE segment = 'regular' "
            "AND market = 'spread' AND value IS NOT NULL",
            [str(path)],
        ).fetchall()
    out: dict[str, dict[int, float]] = {"open": {}, "close": {}}
    for game, phase, value in rows:
        out[phase][int(game)] = -float(value)
    return out


def sides(y: FloatArray, model: FloatArray, line: FloatArray, week: FloatArray) -> dict[str, Any]:
    """How often the model picks the right side of a line, by size of disagreement."""
    out: dict[str, Any] = {}
    for least in (0.0, 2.0, 4.0):
        at = (np.abs(model - line) >= least) & (model != line) & (y != line)
        if not at.any():
            continue
        right = (np.sign(model - line) == np.sign(y - line))[at].astype(np.float64)
        _, w = np.unique(week[at], return_inverse=True)
        n, k = np.bincount(w).astype(np.float64), np.bincount(w, right)
        draw = np.random.default_rng(535).integers(0, n.size, (10_000, n.size))
        low, high = np.quantile(k[draw].sum(1) / n[draw].sum(1), [0.025, 0.975])
        out[f"gap_{least:g}"] = {"picks": int(at.sum()), "right": float(right.mean()), "ci95": [float(low), float(high)]}  # noqa: E501  # fmt: skip
    return out


def score(args: argparse.Namespace) -> dict[str, Any]:
    shared = fr.load_shared(args.shared, args.shared, args.shared, args.shared)
    with args.core.open("rb") as stream:
        core = pickle.load(stream)  # noqa: S301 - private cache of v10's older arms
    d = st.design(shared, pure.load_suite(args.suite), core)
    made: dict[int, Any] = {}
    for lead in LEADS:
        with (args.output / f"lead-{lead}.pkl").open("rb") as stream:
            made[lead] = pickle.load(stream)  # noqa: S301 - written by ``forecast``
    if np.abs(made[30]["margin"] - st.margins(d, st.Head())).max() > 1e-9:
        raise ValueError("the 30-minute run does not reproduce v10")
    quotes = lines(args.lines)
    ids = [g.game_id for g in shared.pool]
    rested = np.array([not (g.b2b_home or g.b2b_away) for g in shared.pool])
    market = {k: np.array([v.get(i, np.nan) for i in ids]) for k, v in quotes.items()}
    out: dict[str, Any] = {}
    for label, seasons in (("2018-19 to 2022-23", CHOOSE), ("2023-24 to 2025-26", STRESS)):
        inside = np.isin(d.season, seasons)
        both = inside & np.isfinite(market["open"]) & np.isfinite(market["close"])
        block: dict[str, Any] = {"games": int(inside.sum())}
        for lead in LEADS:
            block[f"lead_{lead}"] = {
                "rmse": run.rmse(d, made[lead]["margin"], seasons),
                "teams_with_report": float(made[lead]["teams_reported"][inside].mean() / 2),
                "minus_v10": run.gap(d, made[lead]["margin"], made[30]["margin"], seasons),
            }
        for name, at in (("with_lines", both), ("with_lines_rested", both & rested)):
            some = cut(d, at)
            week = (some.season * 10_000_000 + some.week).astype(np.float64)
            models: Mapping[str, FloatArray] = {**{f"lead_{k}": made[k]["margin"][at] for k in LEADS}, "open": market["open"][at], "close": market["close"][at]}  # noqa: E501  # fmt: skip
            block[name] = {
                "games": int(at.sum()),
                "rmse": {k: run.rmse(some, m, seasons) for k, m in models.items()},
                "minus_open": {k: run.gap(some, m, models["open"], seasons) for k, m in models.items() if k != "open"},  # noqa: E501
                "sides_against_open": {f"lead_{k}": sides(some.margin, models[f"lead_{k}"], models["open"], week) for k in LEADS},  # noqa: E501
            }  # fmt: skip
        block["seasons_rested"] = {
            s: {k: run.rmse(cut(d, at), m[at], (s,)) for k, m in (("lead_1440", made[1440]["margin"]), ("open", market["open"]), ("close", market["close"]))} | {"games": int(at.sum())}  # noqa: E501
            for s in seasons if (at := both & rested & (d.season == s)).any()
        }  # fmt: skip
        out[label] = block
    return out


def cut(d: st.Design, at: Any) -> st.Design:
    return replace(d, x=d.x[at], z=d.z[at], lc=d.lc[at], margin=d.margin[at], known=d.known[at], day=d.day[at], season=d.season[at], week=d.week[at])  # noqa: E501  # fmt: skip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("forecast", "score"))
    parser.add_argument("--lead", type=int, choices=LEADS)
    for flag in ("data", "ratings", "panel", "fixture", "shared", "suite", "core", "solver", "output"):  # noqa: E501  # fmt: skip
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--lines", type=Path, help="stored spreads; ``score`` only")
    args = parser.parse_args(argv)
    if args.command == "forecast":
        if args.lead is None or args.lines is not None:
            parser.error("forecast needs --lead and never reads lines")
        forecast(args.lead, args)
        return 0
    result = score(args)
    with (args.output / "results.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
