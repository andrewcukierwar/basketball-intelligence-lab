"""One locked game-level challenger to #863; see m12-bil-joint-context-protocol.md."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from bil.evaluation import bil_joint_run as joint
from bil.evaluation import bil_xrapm_daily_run as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_pure_compare as compare
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast, require_keys
from bil.evaluation.sub13_consensus_eval import _paired_week_boot
from bil.evaluation.sub13_development import digest, metrics, subset
from bil.models import bil_joint_context as model
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game

DEV_RECORD = "docs/research/m12-bil-joint-context-dev.json"
PROTOCOL = "docs/research/m12-bil-joint-context-protocol.md"
CACHE = "2512d659b8383f626645a34225141d86afec00d6f4a8e2835a5d9244d3876f6c"
# The private ratings files were not hashed in #863's records. Pin them here before scoring.
RATINGS = {
    "dev": "3254e1cd42570618e13383c1697b49fca5adaf51639c51202d70f0c1feb9b549",
    "stress": "595ef25d85a90e029ee07ab349a918417ef7dbb541204dec66e91726cd0b8bbd",
}
CANDIDATE = "joint_context"
BASES = ("joint", "v10", "daily", "weekly")
PAIRS = [(CANDIDATE, b) for b in BASES]


def load_joint(folder: Path, stage: str) -> tuple[joint.Forecasts, dict[date, dict[int, float]]]:
    record = f"docs/research/m12-bil-joint-{stage}.json"
    if (folder / "results.json").read_bytes() != weekly.committed(record):
        raise ValueError("expected the committed #863 record")
    sealed = daily._sealed(folder)
    base = {k: {i: Forecast(*pair) for i, pair in sealed[k].items()} for k in BASES}
    ratings = folder / "ratings.parquet"
    if digest(ratings) != RATINGS[stage]:
        raise ValueError("wrong #863 player file")
    spreads: dict[date, dict[int, float]] = defaultdict(dict)
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT before_games_on, player_id, net_sd FROM read_parquet(?)", [str(ratings)]
        )
        while batch := rows.fetchmany(10000):
            for day, pid, sd in batch:
                spreads[day][pid] = sd
    return base, spreads


def summary(games: list[Game], made: joint.Forecasts) -> dict[str, Any]:
    return {
        "games": len(games),
        "arms": {k: metrics(games, subset(games, f)) for k, f in made.items()},
        "paired": {f"{a}_minus_{b}": _paired_week_boot(games, made[a], made[b]) for a, b in PAIRS},
    }


def decision(card: Mapping[str, Any]) -> dict[str, Any]:
    diff = card["paired"][f"{CANDIDATE}_minus_joint"]
    loss = card["arms"][CANDIDATE]["win_log_loss"] - card["arms"]["joint"]["win_log_loss"]
    return {
        "delta_rmse": diff["delta_rmse"],
        "ci95": diff["ci95"],
        "delta_log_loss": loss,
        "beats_joint": diff["ci95"][1] < 0
        and card["arms"][CANDIDATE]["win_log_loss"]
        <= card["arms"]["joint"]["win_log_loss"] + 0.001,
    }


def check_dev(path: Path, tree: str, protocol: str) -> dict[str, dict[int, Sequence[float]]]:
    raw = (path / "results.json").read_bytes()
    if raw != weekly.committed(DEV_RECORD):
        raise ValueError("not the committed DEV record")
    record = json.loads(raw)
    if (record["source_tree"], record["protocol_sha256"]) != (tree, protocol):
        raise ValueError("code or protocol changed since DEV")
    return daily._sealed(path)


def run(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    tree = weekly.source_tree()
    protocol = weekly.ROOT / PROTOCOL
    if protocol.read_bytes() != weekly.committed(PROTOCOL) or digest(paths.cache) != CACHE:
        raise ValueError("uncommitted protocol or unrecognized replay cache")
    pin = digest(protocol)
    stress = paths.command == "stress"
    sealed = check_dev(paths.dev, tree, pin) if stress else {}
    shared = weekly.truncate(fr.load_shared(*[paths.cache] * 4), STRESS[-1] if stress else DEV[-1])
    made, spreads = load_joint(paths.joint, paths.command)
    for f in made.values():
        require_keys(shared.pool, f)
    games = [g for g in shared.pool if g.season >= weekly.SUPPORT[0]]
    delta = model.adjustments(games, shared.minutes, spreads)
    made[CANDIDATE] = {
        i: Forecast(
            made["joint"][i].margin + d.points,
            model.shift_probability(made["joint"][i].probability, d.points),
        )
        for i, d in delta.items()
    }
    require_keys(games, made[CANDIDATE])
    record: dict[str, Any] = {
        "stage": paths.command,
        "source_tree": tree,
        "protocol_sha256": pin,
        "cache_sha256": CACHE,
        "ratings_sha256": RATINGS[paths.command],
        "joint_results_sha256": digest(paths.joint / "results.json"),
        "selected": CANDIDATE,
    }
    if not stress:
        record["dev"] = fr.scorecard(shared.avail, made, PAIRS)
        record["five_seasons"] = summary(games, made)
    else:
        record["dev_results_sha256"] = digest(paths.dev / "results.json")
        record["largest_change_to_dev_forecasts"] = max(
            weekly.largest_gap(f, sealed[k], k) for k, f in made.items()
        )
        rows = joint.control_rows(paths.sealed)
        record["v10_gap"] = weekly.largest_gap(
            made["v10"], {r["game_id"]: r["forecasts"]["candidate"] for r in rows}, "v10"
        )
        controls = {
            c: {r["game_id"]: Forecast(*r["forecasts"][c]) for r in rows} for c in compare.CONTROLS
        }
        stress_games = [g for g in games if g.season in STRESS]
        for f in controls.values():
            require_keys(stress_games, f)
        card = fr.scorecard(
            stress_games, {**made, **controls}, [*PAIRS, *((CANDIDATE, c) for c in controls)]
        )
        record.update(
            stress=card,
            decision=decision(card["combined"]),
            gates=compare.gates(card, CANDIDATE),
            eight_seasons=summary(games, made),
        )
    return daily.seal(paths.output, made, record, issue=868)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for stage, extra in (("dev", ()), ("stress", ("dev", "sealed"))):
        cmd = sub.add_parser(stage)
        for arg in ("cache", "joint", "output", *extra):
            cmd.add_argument("--" + arg, type=Path, required=True)
    paths = parser.parse_args(argv)
    record = run(paths)
    print(record.get("decision") or decision(record["five_seasons"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
