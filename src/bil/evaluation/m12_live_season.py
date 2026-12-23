"""One pregame build for every M12 candidate, extended through 2026-27 (#864, #865).

Protocol: docs/research/m12-season-2026-protocol.md. The frozen modules end at 2025-26, so ``enter``
adds the new season to them in memory, for one process. Each stage then runs a candidate's own code
on all seasons and must repeat its sealed forecasts for the earlier ones. Nothing here scores a
game, prints a forecast or reads a betting line.
"""

from __future__ import annotations

import argparse
import csv
import json
import pickle
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data import season_extension as extension
from bil.data.pilot_sources import sha256_file
from bil.evaluation import bil_joint_run as joint
from bil.evaluation import bil_xrapm_daily_run as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_early as early
from bil.evaluation import m12_expected_minutes as em
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_lines_rows as rows
from bil.evaluation import m12_pure_families as pure
from bil.evaluation import m12_strength as st
from bil.evaluation import m12_totals as tot
from bil.evaluation import m12_totals_v2 as totals
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.bil_xrapm_daily import known_events
from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_development import write
from bil.models import bil_joint_context as context
from bil.models import m12_direct_margin_v2 as v2
from bil.models import sub13_v8, sub13_xrapm
from bil.models.plus2 import data as plus2

YEAR = extension.YEAR
STAGES = ("shared", "v10", "joint", "pure", "minutes", "totals")
STRESS = (2023, 2024, 2025)
FULL_POOL = 16888  # games from 2012-13 to 2025-26, as ``load_pool`` checks
TOLERANCE = 1e-6  # points or probability, against each sealed forecast


def load_pool(data: Path, ratings_csv: Path, last: int) -> tuple[list[Any], v2.RatingsSource]:
    """``sub13_baseline.load_pool`` with the new season allowed. Every other check is the same."""
    if last != YEAR:
        raise ValueError(f"this build ends in {YEAR}")
    ratings = v2.load_ratings_source(ratings_csv, expected_sha256=baseline.RATINGS)
    years = list(range(2012, last + 1))
    pace, _ = v2.build_pace_rolling_extended(data, years)
    ledger, _ = v2.load_context_ledger(data, seasons=years)
    games, counts = v2.build_examples_v2(
        data_root=data,
        ratings=ratings,
        pace_by_game=pace,
        context_by_game=ledger,
        seasons=years,
        extended_universe=True,
    )
    missing = ("missing_context_ledger", "missing_minutes_provider", "missing_ratings_origin",
               "pace_fallback_center_flagged")  # fmt: skip
    if any(counts[k] for k in missing):
        raise ValueError(f"incomplete warm history: { {k: counts[k] for k in missing} }")
    seen = Counter(g.season for g in games)
    old = {y: n for y, n in baseline.COUNTS.items() if y < YEAR}
    if (
        len({g.game_id for g in games}) != len(games)
        or sum(n for y, n in seen.items() if y < YEAR) != FULL_POOL
        or {y: seen[y] for y in old} != old
        or seen[YEAR] != baseline.COUNTS[YEAR]
    ):
        raise ValueError(f"unexpected game universe: {dict(seen)}")
    return games, ratings


def regular_games(data: Path) -> int:
    """Games with a designated home team. The frozen loader leaves out the few with none."""
    logs = data / extension.SNAPSHOT / "team_game_logs.parquet"
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT count(DISTINCT game_id) FROM read_parquet(?) "
            "WHERE game_id LIKE '002%' AND home IS NOT NULL",
            [str(logs)],
        ).fetchall()
    return int(found[0][0])


def enter(folder: Path, extension_sha256: str, ratings_sha256: str) -> dict[str, Any]:
    """Pin the new season for this process: data files, ratings, season lists and game counts."""
    ratings = folder / "684/ratings.csv"
    if sha256_file(ratings) != ratings_sha256:
        raise ValueError("the #684 ratings differ from their pin")
    record = extension.register(folder, extension_sha256)
    extension._swap(baseline.RATINGS, ratings_sha256)
    baseline.COUNTS[YEAR] = regular_games(folder / "data")
    baseline.load_pool = load_pool
    for name, module in list(sys.modules.items()):
        if name.startswith("bil.evaluation") and getattr(module, "STRESS", None) == STRESS:
            module.STRESS = (*STRESS, YEAR)  # type: ignore[attr-defined]
    plus2.LAST_SEASON = YEAR
    drafts = {**sub13_xrapm.DRAFT_SHA256, YEAR + 1: record["files"][extension.COPIES["draft"]]}
    vars(plus2)["DRAFT_SHA256"] = drafts
    return record


def isolate(data: Path, target: Path) -> Path:
    """Links to everything in ``data`` except outside ratings, which the joint model refuses."""
    outside = {data / name for name in weekly.OUTSIDE}
    for part in ("raw", "processed"):
        (target / part).mkdir(parents=True)
        for item in sorted((data / part).iterdir()):
            if item not in outside:
                (target / part / item.name).symlink_to(item)
    weekly.refuse_outside_ratings(target)
    return target


def sealed(path: Path, arm: str) -> dict[int, Sequence[float]]:
    stored = json.loads(path.read_text())[arm]
    return {int(k): v for k, v in stored.items()}


def gap(made: Mapping[int, Forecast], path: Path, arm: str) -> float:
    """Largest difference from an earlier sealed run, over every game that run covers."""
    theirs = sealed(path, arm)
    ours = np.array([[made[k].margin, made[k].probability] for k in theirs])
    return within(np.abs(ours - np.array(list(theirs.values()))).max(), arm)


def within(largest: Any, name: str) -> float:
    if not float(largest) <= TOLERANCE:  # NaN fails too
        raise ValueError(f"{name} misses its sealed forecasts by {largest}")
    return float(largest)


def save(path: Path, value: Any) -> None:
    with path.open("xb") as stream:
        pickle.dump(value, stream)


def load(path: Path) -> Any:
    with path.open("rb") as stream:
        return pickle.load(stream)  # noqa: S301 - written by this module


def forecasts(path: Path, made: Mapping[str, Mapping[int, Forecast]]) -> None:
    write(path, {k: weekly._rows(f) for k, f in made.items()})


# --- stages ------------------------------------------------------------------


def run_shared(a: argparse.Namespace) -> dict[str, Any]:
    """Projected minutes and context, 30 minutes before each game."""
    kept: dict[str, Any] = {}
    shared = early.build_shared(30, a.data, a.ratings, a.panel, kept)
    save(a.output / "shared.pkl", shared)
    save(a.output / "kept.pkl", {k: kept[k] for k in ("reports", "index")})
    before = fr.load_shared(a.sealed_shared, a.data, a.ratings, a.panel)
    if fr.shared_digest(weekly.truncate(shared, YEAR - 1)) != fr.shared_digest(before):
        raise ValueError("the pregame build changed an earlier season")
    return {
        "games": dict(sorted(Counter(g.season for g in shared.avail).items())),
        "earlier_seasons_unchanged": True,
    }


def without_core(
    shared: fr.Shared, suite: pure.Suite, core: Mapping[str, Any]
) -> dict[str, dict[int, Forecast]]:
    """v10 with its full signal through 2025-26 and without its six outside ratings after that.

    No feed of those six exists for 2026-27, so v10's other two families keep their relative
    weights (0.50 and 0.25). The game-level fit sees the full signal for all earlier games.
    ``v10_two_families`` does without the six in every season, to show what that costs.
    """
    late = len(shared.avail) - len(next(iter(core.values())))
    if late < 0 or any(g.season < YEAR for g in shared.avail[len(shared.avail) - late :]):
        raise ValueError("the saved outside ratings do not cover every earlier game")
    padded = {k: np.r_[v, np.zeros(late)] for k, v in core.items()}
    signal = st.signal(shared, suite, padded)
    arms = {
        **{k: suite.slots[k] for k in pure.FAMILY_ARMS["xrapm"]},
        **{k: suite.ci_slots for k in pure.FAMILY_ARMS["sdv"]},
    }
    reduced = pure.net(shared, arms, ("xrapm", "sdv"))
    mixed = {g.game_id: (signal if g.season < YEAR else reduced)[g.game_id] for g in shared.pool}
    return {
        "v10": pure.v10_head(shared, suite, mixed),
        "v10_two_families": pure.v10_head(shared, suite, reduced),
    }


@contextmanager
def dated_box_scores(dropped: list[Any]) -> Iterator[None]:
    """Leave out this season's box scores from before a player's first usable possession.

    v10 admits a box score once the player is in any loaded possession file, so a later game could
    add an earlier box score. #862 fixed this for the daily models with the same rule. Earlier
    seasons keep v10's own behaviour, because its sealed forecasts were made with it.
    """
    panels, events = sub13_v8._load_panel_blocks_v8, sub13_xrapm._load_player_events
    seen: dict[int, int] = {}

    def blocks(*args: Any, **more: Any) -> Any:
        found = panels(*args, **more)
        seen.update(found[2])
        return found

    def load_events(*args: Any, **more: Any) -> Any:
        found = events(*args, **more)
        new = [e for e in found if e[0] >= YEAR]
        kept = known_events(new, seen)
        dropped.extend(e for e in new if e not in kept)
        return [e for e in found if e[0] < YEAR] + kept

    vars(sub13_v8)["_load_panel_blocks_v8"] = blocks
    vars(sub13_xrapm)["_load_player_events"] = load_events
    try:
        yield
    finally:
        vars(sub13_v8)["_load_panel_blocks_v8"] = panels
        vars(sub13_xrapm)["_load_player_events"] = events


def run_v10(a: argparse.Namespace) -> dict[str, Any]:
    shared = load(a.output / "shared.pkl")
    dropped: list[Any] = []
    with dated_box_scores(dropped):
        suite = pure.build_suite(shared, a.data, a.ratings, a.panel)
    save(a.output / "suite.pkl", suite)
    made = without_core(shared, suite, load(a.sealed_core))
    made["plain"] = baseline.score_b(shared.pool)
    forecasts(a.output / "v10.json", made)
    return {
        "gap": gap(made["v10"], a.sealed_v10, "v10"),
        "early_box_scores_left_out": len(dropped),
    }


def adjusted(
    shared: fr.Shared, base: Mapping[int, Forecast], spreads: Mapping[date, Mapping[int, float]]
) -> dict[int, Forecast]:
    """#868's fixed seeding and rotation adjustment to the joint forecast."""
    games = [g for g in shared.pool if g.season >= weekly.SUPPORT[0]]
    moved = context.adjustments(games, shared.minutes, spreads)
    return {
        i: Forecast(
            base[i].margin + d.points, context.shift_probability(base[i].probability, d.points)
        )
        for i, d in moved.items()
    }


def net_spreads(path: Path) -> dict[date, dict[int, float]]:
    out: dict[date, dict[int, float]] = defaultdict(dict)
    with duckdb.connect() as db:
        for day, player, sd in db.execute(
            "SELECT before_games_on, player_id, net_sd FROM read_parquet(?)", [str(path)]
        ).fetchall():
            out[day][player] = sd
    return out


def run_joint(a: argparse.Namespace) -> dict[str, Any]:
    shared = load(a.output / "shared.pkl")
    built = joint.build(shared, isolate(a.data, a.output / "isolated-joint"), a.ratings, a.panel)
    joint.write_ratings(built.ratings, a.output / "ratings.parquet")
    made = {"joint": built.forecasts[joint.CANDIDATE]}
    made["joint_context"] = adjusted(
        shared, made["joint"], net_spreads(a.output / "ratings.parquet")
    )
    forecasts(a.output / "joint.json", made)
    return {
        "gap": {k: gap(f, a.sealed_joint, k) for k, f in made.items()},
        "smallest_days_from_evidence_to_game": built.smallest_lag,
    }


def run_pure(a: argparse.Namespace) -> dict[str, Any]:
    """#862's daily xRAPM-Pure, a reference and not a candidate."""
    shared = load(a.output / "shared.pkl")
    built = daily.build(shared, isolate(a.data, a.output / "isolated-pure"), a.ratings, a.panel)
    made = {"pure": built.forecasts["daily"]}
    forecasts(a.output / "pure.json", made)
    return {"gap": gap({**made["pure"]}, a.sealed_joint, "daily")}


def run_minutes(a: argparse.Namespace) -> dict[str, Any]:
    """#835's learned minutes, then #792's player scoring rates."""
    shared, kept = load(a.output / "shared.pkl"), load(a.output / "kept.pkl")
    learned = em.corrected(em.rows(shared, kept["reports"], kept["index"]), shared.minutes, "trees")
    save(a.output / "learned.pkl", {"projected": {"trees": learned}})
    before = load(a.sealed_minutes)["projected"]["trees"]
    apart = max(
        abs(learned[k].get(p, 0.0) - m.get(p, 0.0))
        for k, m in before.items()
        for p in m.keys() | learned[k].keys()
    )
    # The totals head reads only skill rates from these rows, so no game forecast is supplied.
    blank = a.output / "no-environment"
    blank.mkdir()
    (blank / "forecasts.csv").write_text("game_id,pace,p_blowout_20\n")
    (blank / "weekly_choice.csv").write_text("game_id,home_points,away_points\n")
    rows.build(
        a.output / "shared.pkl", a.data, a.panel, a.sealed_darko, blank, a.output / "rows.npz"
    )
    ours, theirs = (np.load(p, allow_pickle=False) for p in (a.output / "rows.npz", a.sealed_rows))
    n = theirs["game_id"].size
    if (ours["player_id"][:n] != theirs["player_id"]).any() or (ours["season"][n:] < YEAR).any():
        raise ValueError("the earlier player rows changed")
    return {
        "gap": within(apart, "learned minutes"),
        "gap_rates": within(np.abs(ours["kalman"][:n] - theirs["kalman"]).max(), "skill rates"),
    }


def run_totals(a: argparse.Namespace) -> dict[str, Any]:
    """#791's totals head and #843's version with player scoring."""
    paths = argparse.Namespace(
        shared=a.output / "shared.pkl", suite=a.output / "suite.pkl", data=a.data,
        learned=a.output / "learned.pkl", rows=a.output / "rows.npz", saved=a.sealed_totals,
    )  # fmt: skip
    games, _, made = totals.forecasts(paths)
    out = {
        k: {g.game_id_str: float(v) for g, v in zip(games, made[k], strict=True) if np.isfinite(v)}
        for k in ("full", "scorers")
    }
    write(a.output / "totals.json", out)
    with a.sealed_totals_v2.open(newline="") as stream:
        before = {r["game_id"]: float(r["scorers"]) for r in csv.DictReader(stream)}
    theirs = {k: v for k, v in before.items() if np.isfinite(v)}
    apart = max(abs(out["scorers"][k] - v) for k, v in theirs.items())
    if not apart <= 1e-4:  # the saved file has a fixed number of decimals
        raise ValueError(f"scorers misses #843's forecasts by {apart}")
    return {"gap_scorers": apart, "first_season": tot.FIRST_TRAIN}


RUN = {"shared": run_shared, "v10": run_v10, "joint": run_joint, "pure": run_pure,
       "minutes": run_minutes, "totals": run_totals}  # fmt: skip
#: what each stage reads from earlier stages, and what it writes
READS: dict[str, tuple[str, ...]] = {
    "shared": (), "v10": ("shared.pkl",), "joint": ("shared.pkl",), "pure": ("shared.pkl",),
    "minutes": ("shared.pkl", "kept.pkl"),
    "totals": ("shared.pkl", "suite.pkl", "learned.pkl", "rows.npz"),
}  # fmt: skip
WRITES: dict[str, tuple[str, ...]] = {
    "shared": ("shared.pkl", "kept.pkl"), "v10": ("v10.json", "suite.pkl"),
    "joint": ("joint.json", "ratings.parquet"), "pure": ("pure.json",),
    "minutes": ("learned.pkl", "rows.npz"), "totals": ("totals.json",),
}  # fmt: skip
SEALED = ("shared", "core", "v10", "joint", "minutes", "rows", "darko", "totals", "totals_v2")


def input_hashes(a: argparse.Namespace) -> dict[str, str]:
    """Every earlier run and season file a build starts from."""
    found = {f"sealed_{k}": getattr(a, f"sealed_{k}") for k in SEALED}
    found["sealed_darko"] = a.sealed_darko / "results.json"
    found |= {"extension": a.season / "extension.json", "ratings_684": a.season / "684/ratings.csv"}
    return {k: sha256_file(p) for k, p in sorted(found.items())}


def run_stage(a: argparse.Namespace) -> dict[str, Any]:
    """Run one stage and write a receipt of its code, inputs and files."""
    tree, inputs = weekly.source_tree(), input_hashes(a)
    enter(a.season, inputs["extension"], inputs["ratings_684"])
    a.data, a.panel = a.season / "data", a.season / extension.PANEL_CACHE
    a.ratings = a.season / "684/ratings.csv"
    a.output.mkdir(parents=True, exist_ok=True)
    read = {f: sha256_file(a.output / f) for f in READS[a.stage]}
    receipt = {
        "stage": a.stage,
        "source_tree": tree,
        "inputs": inputs,
        "read": read,
        "checks": RUN[a.stage](a),
        "files": {f: sha256_file(a.output / f) for f in WRITES[a.stage]},
    }
    write(a.output / f"{a.stage}-receipt.json", receipt)
    return receipt


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=STAGES)
    parser.add_argument("--season", type=Path, required=True, help="a #861 extension folder")
    for name in SEALED:
        parser.add_argument(f"--sealed-{name.replace('_', '-')}", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    a = parser.parse_args(argv)
    print(a.stage, json.dumps(run_stage(a)["checks"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
