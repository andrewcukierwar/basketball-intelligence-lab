"""Score BIL-Joint against v10 and xRAPM-Pure (#863).

Protocol: docs/research/m12-bil-joint-protocol.md. ``dev`` cuts every input after 2022-23.
``stress`` needs that committed record and the same code, and reports 2023-24 to 2025-26 once.
``bil_xrapm_pure_run close`` adds the closing-line diagnostic to the sealed run.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_daily_run as before
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_compare as compare
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_development import digest
from bil.models import bil_joint as joint
from bil.models import bil_xrapm_pure as model
from bil.models import sub13_v4 as v4
from bil.models import sub13_xrapm as xr

DEV_RECORD = "docs/research/m12-bil-joint-dev.json"
EARLIER = {
    "dev": before.DEV_RECORD,
    "stress": "docs/research/m12-xrapm-daily-stress.json",
}  # #862's committed records
CANDIDATE, BLENDED = "joint", "xrapm_joint"
SPREAD = 1.4  # the filter's standard errors are too small by about this much; see the protocol
REFERENCES = ("weekly", "daily")  # xRAPM-Pure as merged in #859, and #862's daily version

Forecasts = dict[str, dict[int, Forecast]]


@dataclass(frozen=True)
class Built:
    forecasts: Forecasts
    ratings: dict[int, model.Snapshot]
    smallest_lag: int  # days from the last possession used to the game day


def xspm_table(days: st.Inputs, players: model.IntArray) -> dict[int, tuple[Any, Any]]:
    """v10's box priors on each game day, for every player, in ``joint.TARGETS`` order.

    Players v10 does not rate yet sit at the 15th percentile, its value for an unknown player.
    """
    at = np.searchsorted(players, days.pids)
    if not np.array_equal(players[at], days.pids):
        raise ValueError("v10 rates a player missing from the index")
    out = {}
    for w in days.weeks:
        luck, actual, shots = w.priors
        sides = []
        for k in (0, 1):
            values = np.column_stack([actual[k], luck[k], shots[k]])
            table = np.tile(np.percentile(values, 15, axis=0), (players.size, 1))
            table[at[w.active]] = values
            sides.append(table)
        out[w.cutoff] = sides[0], sides[1]
    return out


def carried(
    table: Mapping[int, tuple[Any, Any]],
    days: Sequence[tuple[int, int]],
    season_of: Mapping[int, int],
) -> dict[int, tuple[Any, Any]]:
    """The same season's latest earlier entry, for days such as playoffs that have none."""
    out = {}
    last: tuple[int, tuple[Any, Any]] | None = None
    for season, day in sorted(days, key=lambda d: d[1]):
        if day in table:
            last = season_of[day], table[day]
        if last is not None and last[0] == season:
            out[day] = last[1]
    return out


def rate(
    days: st.Inputs, shots: Mapping[int, Mapping[tuple[int, int], float]], data: Path, panel: Path
) -> dict[int, model.Snapshot]:
    """The whole path from pinned files to one rating per player on every game day."""
    wanted = [(w.season, w.cutoff) for w in days.weeks]
    last = max(y for y, _ in wanted)
    listed, seasons = model.panel_seasons(panel, last)
    logs = model.load_box_logs(data, last)
    players = np.union1d(listed, logs.player)
    blocks = [
        b
        for y in sorted(seasons)
        for b in joint.season_blocks(y, seasons.pop(y), players, shots.get(y, {}))
    ]
    steps = sorted({(b.season, b.week) for b in blocks} | set(wanted), key=lambda d: d[1])
    if len({d for _, d in steps}) != len(steps):
        raise ValueError("one day belongs to two seasons")
    birth, draft, *_ = xr._load_auxiliary_priors(data, last)
    running = model.stream_box_prior(
        blocks, model.stream_box_features(logs, players, steps, birth, draft)
    )
    xspm = carried(xspm_table(days, players), steps, {d: y for y, d in steps})
    prior = joint.mixed_prior(running, xspm, joint.SETTINGS.xspm)
    return joint.joint_ratings(blocks, prior, players, wanted, [y for y, m in shots.items() if m])


def build(shared: fr.Shared, data: Path, ratings: Path, panel: Path) -> Built:
    weekly.refuse_outside_ratings(data)
    got: dict[str, Any] = {}
    _, days = daily.capture(shared, data, ratings, panel, got)
    shots = got["xpts_by_yr"]
    if {y for y, m in shots.items() if m} != set(v4.AUDITED_SHOT_SHA256) & set(shots):
        raise ValueError("a season with shot data has no shots")
    snapshots = rate(days, shots, data, panel)
    seasons = sorted({w.season for w in days.weeks})
    xrapm, arms = weekly.xrapm_games(days, {y: daily.solve_season(days, y) for y in seasons})
    made = weekly.arm_forecasts(shared, arms, xrapm, weekly.kalman_games(days, snapshots))
    return Built(
        {CANDIDATE: made["kalman"], BLENDED: made["xrapm4_kalman"]},
        snapshots,
        min(day - s.evidence_day for day, s in snapshots.items()),
    )


def write_ratings(ratings: Mapping[int, model.Snapshot], output: Path) -> None:
    """Every player's rating and its standard error on every game day, for dashboards (#797)."""
    rows = {
        "day": np.concatenate([np.full(s.players.size, d) for d, s in ratings.items()]),
        "player_id": np.concatenate([s.players for s in ratings.values()]),
        "offense": np.concatenate([s.offense for s in ratings.values()]),
        "defense": np.concatenate([s.defense for s in ratings.values()]),
    }
    o, d, both = np.concatenate([s.spread for s in ratings.values()]).T
    rows |= {
        "net": rows["offense"] + rows["defense"],
        "offense_sd": SPREAD * np.sqrt(o),
        "defense_sd": SPREAD * np.sqrt(d),
        "net_sd": SPREAD * np.sqrt(o + d + 2 * both),
    }
    with duckdb.connect() as db:
        db.register("rows", rows)
        db.execute(
            "COPY (SELECT DATE '1970-01-01' + CAST(day - 719163 AS INTEGER) AS before_games_on, "
            "* EXCLUDE (day) FROM rows ORDER BY day, player_id) TO '"
            + str(output).replace("'", "''") + "' (FORMAT parquet)"
        )  # fmt: skip


def references(folder: Path, record: str) -> Forecasts:
    """#862's sealed forecasts, checked against its committed record."""
    if (folder / "results.json").read_bytes() != weekly.committed(record):
        raise ValueError(f"{folder.name} is not #862's committed run")
    sealed = before._sealed(folder)
    return {k: {g: Forecast(*v) for g, v in sealed[k].items()} for k in REFERENCES}


def control_rows(path: Path) -> list[Any]:
    """v10's Stress forecasts and the three #723 controls, checked against v10's own record."""
    want = json.loads(weekly.committed("docs/research/v3-xrapm-v10-stress.json"))
    if digest(path) != want["predictions_sha256"]:
        raise ValueError("the #723 controls are not v10's sealed ones")
    rows: list[Any] = json.loads(path.read_text())["rows"]
    return rows


def pairs() -> list[tuple[str, str]]:
    return [(k, b) for k in (CANDIDATE, BLENDED) for b in (*REFERENCES, "v10")]


def verdict(stress: Mapping[str, Any]) -> dict[str, Any]:
    """The joint model against each reference on Gold and Silver together."""
    card = stress["combined"]
    out = {}
    for base in ("v10", *REFERENCES):
        pair = card["paired"][f"{CANDIDATE}_minus_{base}"]
        mine, other = (card["arms"][k]["win_log_loss"] for k in (CANDIDATE, base))
        held = mine <= other + 0.001
        out[base] = {
            "delta_rmse": pair["delta_rmse"],
            "ci95": pair["ci95"],
            "delta_log_loss": mine - other,
            "beats": pair["ci95"][1] < 0 and held,
            "may_replace": pair["delta_rmse"] <= 0.01 and pair["ci95"][1] <= 0.03 and held,
        }
    return out


def dev_cards(shared: fr.Shared, forecasts: Mapping[str, Mapping[int, Forecast]]) -> dict[str, Any]:
    dev = fr.scorecard([g for g in shared.avail if g.season in DEV], forecasts, pairs())
    five = weekly.support(shared, forecasts)
    for base in REFERENCES:
        moved = weekly.support(shared, {**forecasts, "v10": forecasts[base]})
        five[f"minus_{base}"] = moved["minus_v10"]
    return {"dev": dev, "five_seasons": five}


def run_dev(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    tree = weekly.source_tree()
    shared = weekly.truncate(fr.load_shared(*[paths.cache] * 4), DEV[-1])
    earlier = references(paths.earlier, EARLIER["dev"])
    built = build(shared, paths.data, paths.ratings, paths.panel)
    v10, gap = weekly.control(shared, paths.suite, paths.core, weekly._sealed_v10(paths.v10))
    forecasts = {"v10": v10, **earlier, **built.forecasts}
    record = {
        "stage": "dev",
        "source_tree": tree,
        "last_season_loaded": max(g.season for g in shared.pool),
        "v10_largest_gap_to_sealed": gap,
        "smallest_days_from_evidence_to_game": built.smallest_lag,
        **dev_cards(shared, forecasts),
    }
    record = before.seal(paths.output, forecasts, record, issue=863)
    write_ratings(built.ratings, paths.output / "ratings.parquet")
    return record


def check_dev(folder: Path, tree: str) -> dict[str, dict[int, Sequence[float]]]:
    raw = (folder / "results.json").read_bytes()
    if raw != weekly.committed(DEV_RECORD):
        raise ValueError("the DEV record is not the committed one")
    if json.loads(raw)["source_tree"] != tree:
        raise ValueError("the code changed after DEV was sealed")
    return before._sealed(folder)


def run_stress(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    tree = weekly.source_tree()
    sealed = check_dev(paths.dev, tree)
    shared = fr.load_shared(*[paths.cache] * 4)
    earlier = references(paths.earlier, EARLIER["stress"])
    built = build(shared, paths.data, paths.ratings, paths.panel)
    v10, gap = weekly.control(shared, paths.suite, paths.core, weekly._sealed_v10(paths.v10))
    scored = {"v10": v10, **earlier, **built.forecasts}
    drift = max(weekly.largest_gap(f, sealed[k], f"{k} on DEV data") for k, f in scored.items())
    rows = control_rows(paths.sealed)
    gap = max(
        gap,
        weekly.largest_gap(v10, {r["game_id"]: r["forecasts"]["candidate"] for r in rows}, "v10"),
    )
    controls = {
        c: {r["game_id"]: Forecast(*r["forecasts"][c]) for r in rows} for c in compare.CONTROLS
    }
    stress = fr.scorecard(
        [g for g in shared.avail if g.season in STRESS],
        {**scored, **controls},
        [*pairs(), *((k, c) for k in scored for c in compare.CONTROLS)],
    )
    record = {
        "stage": "stress",
        "source_tree": tree,
        "dev_results_sha256": digest(paths.dev / "results.json"),
        "largest_change_to_dev_forecasts": drift,
        "v10_largest_gap_to_sealed": gap,
        "smallest_days_from_evidence_to_game": built.smallest_lag,
        "selected": CANDIDATE,
        "verdict": verdict(stress),
        "gates": {k: compare.gates(stress, k) for k in scored},
        "stress": stress,
    }
    record = before.seal(paths.output, scored, record, issue=863)
    write_ratings(built.ratings, paths.output / "ratings.parquet")
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    flags = ("cache", "data", "ratings", "panel", "suite", "core", "v10", "earlier", "output")
    for command, more in (("dev", ()), ("stress", ("dev", "sealed"))):
        made = sub.add_parser(command)
        for flag in (*flags, *more):
            made.add_argument(f"--{flag}", type=Path, required=True)
    paths = parser.parse_args(argv)
    if paths.command == "dev":
        record = run_dev(paths)
        shown = {"dev": record["dev"]["dev"], "five": record["five_seasons"]}
    else:
        record = run_stress(paths)
        shown = {k: record["stress"][k] for k in ("gold", "silver", "combined")}
        print(record["verdict"])
    print("v10 gap", record["v10_largest_gap_to_sealed"])
    for label, card in shown.items():
        print(label, {k: round(v["margin_rmse"], 4) for k, v in card["arms"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
