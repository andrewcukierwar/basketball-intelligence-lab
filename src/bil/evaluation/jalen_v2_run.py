"""Build and score JALEN v2. Protocol: docs/research/jalen-v2-protocol.md.

``build`` forecasts every game and seals the files, but scores only seasons through 2024-25.
``final`` needs that committed record and unchanged code, and opens 2025-26 once.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.evaluation import bil_joint_run as joint
from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_daily_run as before
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import STRESS, Forecast, require_keys
from bil.evaluation.sub13_consensus_eval import _paired_week_boot
from bil.evaluation.sub13_development import digest, metrics, subset
from bil.models import bil_joint
from bil.models import bil_xrapm_pure as pure
from bil.models import jalen_v2 as model
from bil.models import sub13_v4 as v4
from bil.models import sub13_xrapm as xr
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game
from bil.models.starting_fives import Fives
from bil.site import impact_bench as bench

PROTOCOL = "docs/research/jalen-v2-protocol.md"
DESIGN = "docs/research/jalen-v2-design.json"
SEALED = "docs/research/m12-bil-joint-context-stress.json"  # #868: joint, joint_context and v10
CACHE = "2512d659b8383f626645a34225141d86afec00d6f4a8e2835a5d9244d3876f6c"
APPEARANCES = "e2213616d2c378ebd6af53a49f3f470fa69d0c63662cb5804534456f937b3647"
LOCKED = STRESS[-1]  # 2025-26
OPENED = "jalen-v2-opened-2025-26"  # left in the shared git folder by the one allowed scoring
CANDIDATE, FIVES, PLAIN = "jalen_v2", "jalen_v2_fives", "jalen_v2_additive"
CHAMPION = "joint_context"
BASES = (CHAMPION, "joint", "v10")
PAIRS = (
    *((CANDIDATE, b) for b in (*BASES, PLAIN)),
    (FIVES, CANDIDATE),
    (FIVES, CHAMPION),
)
Minutes = Mapping[tuple[int, str], Mapping[int, float]]
Nets = Mapping[int, tuple[Any, Any]]  # by day: player ids and their net ratings


@dataclass(frozen=True)
class Rated:
    snapshots: dict[int, pure.Snapshot]
    rules: dict[int, model.Stacking]  # by season, each from earlier seasons only


def rate(days: st.Inputs, shots: Mapping[int, Any], data: Path, panel: Path) -> Rated:
    """``bil_joint_run.rate`` with the corrected prior, and the stacking rule for each season."""
    wanted = [(w.season, w.cutoff) for w in days.weeks]
    last = max(y for y, _ in wanted)
    listed, seasons = pure.panel_seasons(panel, last)
    logs = pure.load_box_logs(data, last)
    players = np.union1d(listed, logs.player)
    blocks = [
        b
        for y in sorted(seasons)
        for b in bil_joint.season_blocks(y, seasons.pop(y), players, shots.get(y, {}))
    ]
    steps = sorted({(b.season, b.week) for b in blocks} | set(wanted), key=lambda d: d[1])
    if len({d for _, d in steps}) != len(steps):
        raise ValueError("one day belongs to two seasons")
    birth, draft, *_ = xr._load_auxiliary_priors(data, last)
    running = pure.stream_box_prior(
        blocks, pure.stream_box_features(logs, players, steps, birth, draft)
    )
    xspm = joint.carried(joint.xspm_table(days, players), steps, {d: y for y, d in steps})
    prior = model.corrected_prior(
        blocks,
        bil_joint.mixed_prior(running, xspm, bil_joint.SETTINGS.xspm),
        model.signals(logs, players, steps, birth),
        bil_joint.SETTINGS.filter.shrink,
    )
    snapshots = bil_joint.joint_ratings(
        blocks, prior, players, wanted, [y for y, m in shots.items() if m]
    )
    del blocks
    seasons = pure.panel_seasons(panel, last)[1]
    moments = {
        y: model.lineup_moments(seasons.pop(y), snapshots)
        for y in range(model.FIRST_STACKING, last)
    }
    rules = {
        y: model.stacking([m for q, m in moments.items() if q < y])
        for y in sorted({y for y, _ in wanted})
    }
    return Rated(snapshots, rules)


def sides(days: st.Inputs, minutes: Minutes, rated: Rated, stacked: bool) -> dict[int, pure.Sides]:
    out = {}
    for w in days.weeks:
        rule = rated.rules[w.season] if stacked else model.ADDITIVE
        for game in w.games:
            home, away = days.sides[game]
            out[game] = model.stacked_sides(
                rated.snapshots[w.cutoff],
                (minutes[game, home], minutes[game, away]),
                (int(home), int(away)),
                rule,
            )
    return out


def spreads(rated: Rated) -> dict[date, dict[int, float]]:
    """Net standard errors, as ``bil_joint_run.write_ratings`` stores them."""
    return {
        date.fromordinal(day): dict(
            zip(
                s.players.tolist(),
                (joint.SPREAD * np.sqrt(s.spread @ np.array([1.0, 1.0, 2.0]))).tolist(),
                strict=True,
            )
        )
        for day, s in rated.snapshots.items()
    }


@dataclass(frozen=True)
class Played:
    """Who started and who played, from #670's appearances. Known only after each game."""

    five: dict[tuple[int, str], set[int]]
    minutes: dict[tuple[int, str], dict[int, float]]


def played(path: Path) -> Played:
    five: dict[tuple[int, str], set[int]] = defaultdict(set)
    minutes: dict[tuple[int, str], dict[int, float]] = defaultdict(dict)
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT CAST(game_id AS BIGINT), CAST(team_id AS VARCHAR), CAST(player_id AS BIGINT), "
            "started, minutes FROM read_parquet(?) WHERE started OR minutes > 0",
            [str(path)],
        ).fetchall()
    for game, team, player, started, amount in rows:
        if started:
            five[game, team].add(player)
        if amount and amount > 0:
            minutes[game, team][player] = float(amount)
    return Played(five, minutes)


def with_fives(games: Sequence[Game], projected: Minutes, seen: Played) -> dict[Any, Any]:
    """T−30 minutes redone with the five who started. The odds come from earlier days.

    The fives come from the finished box score, so this is a stand-in for the announced lineup. The
    two differ when a starter drops out after the announcement.
    """
    out: dict[tuple[int, str], Mapping[int, float]] = dict(projected)
    state = Fives()
    ordered = sorted(games, key=lambda g: (g.day, g.game_id))
    for _, day in groupby(ordered, key=lambda g: g.day):
        keys = [(g.game_id, t) for g in day for t in (g.home_team, g.away_team)]
        keys = [k for k in keys if k in projected]
        for k in keys:
            out[k] = state.minutes(k[1], projected[k], seen.five.get(k))
        for k in keys:
            state.learn(k[1], projected[k], seen.five.get(k, ()), seen.minutes.get(k, {}).keys())
    return out


# --- Player ratings on Hoop Impact Bench's rules --------------------------------------------------


def bench_season(games: Sequence[Game], seen: Played) -> bench.Season:
    """HIB's layout from this project's own regular-season box scores."""
    games = sorted(games, key=lambda g: (g.day, g.game_id))
    first = pure.FIRST_TEAM_ID
    rows = [
        (i, int(t) - first, p, m)
        for i, g in enumerate(games)
        for t in (g.home_team, g.away_team)
        for p, m in seen.minutes[g.game_id, t].items()
    ]
    game, team, player, minutes = (np.array(c) for c in zip(*rows, strict=True))
    return bench.Season(
        [{"day": str(g.day.toordinal())} for g in games],
        np.array([float(g.margin) for g in games]),
        np.array([int(g.home_team) - first for g in games]),
        np.array([int(g.away_team) - first for g in games]),
        np.array([float(g.neutral) for g in games]),
        game, team, player, minutes.astype(np.float64),
    )  # fmt: skip


def nets(folder: Path) -> Nets:
    """The sealed build's net ratings by day."""
    with duckdb.connect() as db:
        got = db.execute(
            "SELECT date_diff('day', DATE '1970-01-01', before_games_on) + 719163 AS day, "
            "player_id, net FROM read_parquet(?) ORDER BY day, player_id",
            [str(folder / "ratings.parquet")],
        ).fetchnumpy()
    days, starts = np.unique(got["day"], return_index=True)
    ids, net = (np.split(np.asarray(got[k]), starts[1:]) for k in ("player_id", "net"))
    return {int(d): (i, n) for d, i, n in zip(days, ids, net, strict=True)}


def rating_values(s: bench.Season, ratings: Nets) -> model.FloatArray:
    """Each player's net rating that morning. Unrated players sit at the 15th percentile."""
    day = np.array([int(g["day"]) for g in s.games])[s.game]
    out = np.empty(day.size)
    for d in np.unique(day).tolist():
        (ids, net), at = ratings[d], np.flatnonzero(day == d)
        i = np.searchsorted(ids, s.player[at]).clip(0, net.size - 1)
        out[at] = np.where(ids[i] == s.player[at], net[i], np.percentile(net, 15))
    return out


def team_values(s: bench.Season, value: model.FloatArray) -> tuple[Any, Any]:
    """Centered team ratings, and centered margins adjusted for opponents and home court."""
    teams, n = 30, len(s.games)
    design, every = np.zeros((n, teams + 1)), np.arange(n)
    design[every, s.home], design[every, s.away], design[:, -1] = 1.0, -1.0, 1.0 - s.neutral
    strength = np.linalg.lstsq(design, s.margin, rcond=None)[0][:-1]
    team = 5 * np.bincount(s.team, value * s.minutes, teams) / np.bincount(s.team, s.minutes, teams)
    return team - team.mean(), strength - strength.mean()


def player_cards(
    games: Sequence[Game], seen: Played, ratings: Nets, seasons: range
) -> dict[str, Any]:
    """HIB's tests for each season, and its net error after one scale learned on earlier seasons."""
    past: list[tuple[Any, Any]] = []
    out = {}
    for y in seasons:
        s = bench_season([g for g in games if g.season == y], seen)
        value = rating_values(s, ratings)
        rated, target = team_values(s, value)
        card = bench.score(s, value)
        row = {k: card["tests"][k]["value"] for k in bench.TESTS} | {"record": card["record"]}
        if past:
            a, b = (np.concatenate(c) for c in zip(*past, strict=True))
            scale = float(a @ b / (a @ a))
            row["past_scale"] = scale
            row["net_rmse_scaled"] = float(np.sqrt(np.mean((scale * rated - target) ** 2)))
        past.append((rated, target))
        out[str(y)] = row
    return out


# --- Stages ---------------------------------------------------------------------------------------


def summary(games: Sequence[Game], made: joint.Forecasts) -> dict[str, Any]:
    return {
        "games": len(games),
        "arms": {k: metrics(games, subset(games, f)) for k, f in made.items()},
        "paired": {f"{a}_minus_{b}": _paired_week_boot(games, made[a], made[b]) for a, b in PAIRS},
    }


def by_season(games: Sequence[Game], made: joint.Forecasts) -> dict[str, dict[str, float]]:
    seasons = sorted({g.season for g in games})
    out = {}
    for y in seasons:
        rows = [g for g in games if g.season == y]
        out[str(y)] = {k: metrics(rows, subset(rows, f))["margin_rmse"] for k, f in made.items()}
    return out


def common(games: Sequence[Game], made: joint.Forecasts) -> joint.Forecasts:
    """Every arm on exactly these games. Sealed v1 arms also hold the head's warm-up games."""
    kept = {k: subset(games, f) for k, f in made.items()}
    for f in kept.values():
        require_keys(games, f)
    return kept


def references(folder: Path) -> joint.Forecasts:
    if (folder / "results.json").read_bytes() != weekly.committed(SEALED):
        raise ValueError("expected #868's committed run")
    sealed = before._sealed(folder)
    return {k: {g: Forecast(*v) for g, v in sealed[k].items()} for k in BASES}


def build(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    tree = weekly.source_tree()
    protocol = weekly.ROOT / PROTOCOL
    if protocol.read_bytes() != weekly.committed(PROTOCOL):
        raise ValueError("commit the protocol first")
    if digest(paths.cache) != CACHE or digest(paths.appearances) != APPEARANCES:
        raise ValueError("unrecognized cache or appearances")
    weekly.refuse_outside_ratings(paths.data)
    shared = fr.load_shared(*[paths.cache] * 4)
    made = references(paths.sealed)
    got: dict[str, Any] = {}
    _, days = daily.capture(shared, paths.data, paths.ratings, paths.panel, got)
    shots = got["xpts_by_yr"]
    if {y for y, m in shots.items() if m} != set(v4.AUDITED_SHOT_SHA256) & set(shots):
        raise ValueError("a season with shot data has no shots")
    rated = rate(days, shots, paths.data, paths.panel)
    lag = min(day - s.evidence_day for day, s in rated.snapshots.items())
    if lag < 1:
        raise ValueError("a rating uses a possession from its own day")
    seen = played(paths.appearances)
    minutes = {k: dict(v) for k, v in days.minutes.items()}
    fives = with_fives(shared.pool, minutes, seen)
    errors = spreads(rated)
    for name, given, stacked in (
        (CANDIDATE, minutes, True),
        (PLAIN, minutes, False),
        (FIVES, fives, True),
    ):
        both = sides(days, given, rated, stacked)
        arm = {weekly.KALMAN: pure.side_features(both)[0]}
        head = weekly.forecast(shared, arm, {weekly.KALMAN: 1.0}, both)
        # The seeding and rotation adjustment stays on T−30 minutes, as #868 fixed it.
        made[name] = live.adjusted(shared, head, errors)
    games = [g for g in shared.pool if g.season >= weekly.SUPPORT[0]]
    kept = common(games, made)
    design = [g for g in games if g.season < LOCKED]
    net = {d: (s.players, s.offense + s.defense) for d, s in rated.snapshots.items()}
    record = {
        "stage": "build",
        "source_tree": tree,
        "protocol_sha256": digest(protocol),
        "cache_sha256": CACHE,
        "appearances_sha256": APPEARANCES,
        "smallest_days_from_evidence_to_game": lag,
        "stacking": {str(y): vars(r) for y, r in rated.rules.items()},
        "scored_through": LOCKED - 1,
        "design_seasons": summary(design, kept),
        "rmse_by_season": by_season(design, kept),
        "player_cards": player_cards(games, seen, net, range(weekly.SUPPORT[0], LOCKED)),
    }
    paths.output.parent.mkdir(parents=True, exist_ok=True)
    ratings = paths.output.with_suffix(".ratings")
    joint.write_ratings(rated.snapshots, ratings)
    record["ratings_sha256"] = digest(ratings)
    record = before.seal(paths.output, kept, record, issue=909)
    ratings.rename(paths.output / "ratings.parquet")
    return record


def verdict(card: Mapping[str, Any]) -> dict[str, Any]:
    """The protocol's rule on 2025-26: better than the champion, or at least not worse."""
    pair = card["paired"][f"{CANDIDATE}_minus_{CHAMPION}"]
    loss = card["arms"][CANDIDATE]["win_log_loss"] - card["arms"][CHAMPION]["win_log_loss"]
    return {
        "delta_rmse": pair["delta_rmse"],
        "ci95": pair["ci95"],
        "delta_log_loss": loss,
        "beats": pair["ci95"][1] < 0 and loss <= 0.001,
        "recommend": pair["delta_rmse"] <= 0 and loss <= 0.001,
    }


def marker() -> Path:
    """One place for every worktree of this repository, whatever the build or output folder."""
    found = subprocess.run(
        ["git", "-C", str(weekly.ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    return Path(found.stdout.strip()) / OPENED


def claim(path: Path) -> None:
    """Allow one opening, even if it then fails."""
    try:
        with path.open("x") as f:
            f.write(datetime.now(UTC).isoformat() + "\n")
    except FileExistsError:
        raise ValueError(f"2025-26 was already opened: {path}") from None


def final(paths: argparse.Namespace) -> dict[str, Any]:
    if paths.output.exists():
        raise FileExistsError(paths.output)
    raw = (paths.build / "results.json").read_bytes()
    design = json.loads(raw)
    if raw != weekly.committed(DESIGN):
        raise ValueError("the build record is not the committed one")
    if design["source_tree"] != weekly.source_tree():
        raise ValueError("the code changed after the build")
    if design["protocol_sha256"] != digest(weekly.ROOT / PROTOCOL):
        raise ValueError("the protocol changed after the build")
    if digest(paths.cache) != CACHE or digest(paths.appearances) != APPEARANCES:
        raise ValueError("unrecognized cache or appearances")
    ratings = paths.build / "ratings.parquet"
    if digest(ratings) != design["ratings_sha256"]:
        raise ValueError("the sealed ratings changed")
    shared = fr.load_shared(*[paths.cache] * 4)
    made = {
        k: {g: Forecast(*v) for g, v in rows.items()}
        for k, rows in before._sealed(paths.build).items()
    }
    games = [g for g in shared.pool if g.season >= weekly.SUPPORT[0]]
    locked = [g for g in games if g.season == LOCKED]
    made = common(games, made)
    seen, net = played(paths.appearances), nets(paths.build)
    claim(marker())
    card = summary(locked, made)
    cards = player_cards(games, seen, net, range(weekly.SUPPORT[0], LOCKED + 1))
    record = {
        "stage": "final",
        "selected": CANDIDATE,  # `bil_xrapm_pure_run close` needs this, so it cannot read a build
        "source_tree": design["source_tree"],
        "build_results_sha256": digest(paths.build / "results.json"),
        "locked_season": card,
        "verdict": verdict(card),
        "eight_seasons_mostly_design_data": summary(games, made),
        "rmse_by_season": by_season(games, made),
        "player_card": cards[str(LOCKED)],
    }
    return before.seal(paths.output, made, record, issue=909)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for stage, flags in (
        ("build", ("data", "ratings", "panel", "sealed")),
        ("final", ("build",)),
    ):
        cmd = sub.add_parser(stage)
        for flag in ("cache", "appearances", "output", *flags):
            cmd.add_argument("--" + flag, type=Path, required=True)
    paths = parser.parse_args(argv)
    record = build(paths) if paths.command == "build" else final(paths)
    card = record["design_seasons" if paths.command == "build" else "locked_season"]
    print({k: round(v["margin_rmse"], 4) for k, v in card["arms"].items()})
    print({k: (v["delta_rmse"], v["ci95"]) for k, v in card["paired"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
