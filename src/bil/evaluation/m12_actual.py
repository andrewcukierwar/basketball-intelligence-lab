"""Season Actual impact and per-game attribution, with their checks (#794).

Retrospective only. Protocol: docs/research/m12-actual-protocol.md.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import tarfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation import m12_live as live
from bil.evaluation.m12_live_states import STATE, build_root, read_tables
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write
from bil.models.m12_descriptive import (
    DescriptiveConfig,
    predict_with_effects,
    retrospective_completed_period,
    spearman_rank_correlation,
)
from bil.models.m12_game_attribution import (
    BUCKETS,
    COMPONENTS,
    LABEL,
    GameAttribution,
    Rates,
    Shot,
    WinModel,
    attribute,
    shot_cell,
)

FloatArray = NDArray[np.float64]
SEASONS = (*DEV, *STRESS)
IMPACT_SEASONS = tuple(range(2016, 2026))
MIN_CELL, MIN_SHOTS, MIN_POSSESSIONS = 100, 200, 1000


# --- shots and league rates ---------------------------------------------------------------------


def read_shots(data: Path, panel: Path, season: int) -> dict[str, dict[str, Shot]]:
    """Shot value and location cell by game and source event, from the pinned archive."""
    pinned = (build_root(data, panel, season) / "manifest.json").read_text()
    name = f"shotdetail_{season}.tar.xz"
    folder = data / "raw" / f"{season}-{(season + 1) % 100:02d}"
    path = next((p for p in sorted(folder.glob(f"*/{name}")) if f"{name}@{digest(p)}" in pinned), None)  # noqa: E501  # fmt: skip
    if path is None:
        raise ValueError(f"no shot archive for {season} matches the event build's pin")
    out: dict[str, dict[str, Shot]] = defaultdict(dict)
    with tarfile.open(path) as archive:
        member = archive.extractfile(f"shotdetail_{season}.csv")
        if member is None:
            raise ValueError(f"{name} has no table")
        for r in csv.DictReader(io.TextIOWrapper(member, "utf-8")):
            value = 3 if r["SHOT_TYPE"].startswith("3") else 2
            cell = shot_cell(value, int(r["SHOT_DISTANCE"]), "Corner" in r["SHOT_ZONE_BASIC"])
            out[r["GAME_ID"].zfill(10)][r["GAME_EVENT_ID"]] = (value, cell)
    return dict(out)


def source_ids(root: Path) -> dict[str, dict[int, str]]:
    import duckdb

    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT game_id, seq, source_event_id FROM read_parquet('{root}/event.parquet') "  # noqa: S608
            "WHERE kind = 'shot'"
        ).fetchall()
    out: dict[str, dict[int, str]] = defaultdict(dict)
    for g, seq, source in rows:
        out[g][seq] = source
    return dict(out)


def league_rates(tables: Mapping[str, Any], shots: Mapping[str, Mapping[int, Shot]]) -> Rates:
    """Rates from one finished season."""
    tries: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    free, possessions, second, boards, boards_free = ([0, 0] for _ in range(5))
    for game, rows in tables["possession"].items():
        events, at = tables["event"][game], 0
        known = shots.get(game, {})
        for _, _, _, stop, team, status in rows:
            start = at
            while at < len(events) and events[at][0] < stop:
                at += 1
            if status != "accepted" or team is None:
                continue
            total, since = 0, []
            missed = ""
            for i in range(start, at):
                seq, _, _, kind, who, up, down = events[i]
                points = up + down
                if kind == "shot" and who == team:
                    if seq in known:
                        value, cell = known[seq]
                        for key in (cell, value):
                            tries[key][0] += points > 0
                            tries[key][1] += 1
                    missed = "" if points else "shot"
                elif kind == "free_throw" and who == team:
                    free[0] += points
                    free[1] += 1
                    more = any(e[3] == "free_throw" for e in events[i + 1 : at] if e[1:3] == events[i][1:3])  # noqa: E501  # fmt: skip
                    missed = "" if points or more else "free"
                elif kind == "rebound" and missed and who is not None:
                    cell_ = boards if missed == "shot" else boards_free
                    cell_[0] += who == team
                    cell_[1] += 1
                    missed = ""
                    if who == team:
                        since.append(total)
                if who == team:
                    total += points
            possessions[0] += total
            possessions[1] += 1
            second[0] += sum(total - s for s in since)
            second[1] += len(since)
    make = {k: a / n for k, (a, n) in tries.items() if n >= MIN_CELL}
    return Rates(make, *(a / n for a, n in (free, possessions, second, boards, boards_free)))


# --- games --------------------------------------------------------------------------------------


def win_models(states: Path, forecasts: Path) -> tuple[dict[str, WinModel], dict[str, dict[int, float]], dict[int, list[str]]]:  # noqa: E501  # fmt: skip
    """Per game: #796's selected model at its weekly coefficients, and the bonus by possession."""
    with np.load(states, allow_pickle=False) as z:
        t = {k: z[k] for k in z.files}
    g = live.Games.load(t)
    s = {n: t["state"][:, i] for i, n in enumerate(STATE)}
    game = s["game"].astype(np.int64)
    c = live.columns(t, g)
    x = np.column_stack([c[n] for n in live.MARGIN_INPUTS["possession"]])
    fit = live.weekly_live(g, game, s["left"], x, g.final[0][game] - s["margin"], None)
    with np.load(forecasts) as z:
        if not np.allclose(z["margin_mean"], fit.mean, atol=1e-4, equal_nan=True):
            raise ValueError("the refit differs from the saved #796 forecasts")
    first = int(np.flatnonzero(np.isfinite(fit.beta[:, 0]))[0])
    ids = [f"{int(i):010d}" for i in t["game"][:, 0]]
    models: dict[str, WinModel] = {}
    bonus: dict[str, dict[int, float]] = defaultdict(dict)
    by_season: dict[int, list[str]] = defaultdict(list)
    for i, name in enumerate(ids):
        j = max(i, first)
        models[name] = WinModel(fit.beta[j].tolist(), fit.spread[j].tolist(), live.EDGES.tolist(), float(g.margin[i]))  # noqa: E501  # fmt: skip
        by_season[int(g.season[i])].append(name)
    for i, number, b in zip(game, s["seq"], c["bonus"], strict=True):
        bonus[ids[i]][int(number)] = float(b)
    return models, dict(bonus), dict(by_season)


def season_games(
    data: Path, panel: Path, season: int, homes: Mapping[str, tuple[str, str]],
    models: Mapping[str, WinModel], bonus: Mapping[str, Mapping[int, float]],
) -> tuple[list[GameAttribution], list[tuple[Any, ...]], dict[str, Any]]:  # fmt: skip
    """Every game's credits, its shots (game, shooter, value, rate, made), and audit counts."""

    def keyed(year: int) -> tuple[dict[str, Any], dict[str, dict[int, Shot]]]:
        root = build_root(data, panel, year)
        located, ids = read_shots(data, panel, year), source_ids(root)
        return read_tables(root), {
            g: {q: located[g][i] for q, i in row.items() if i in located.get(g, {})}
            for g, row in ids.items()
        }

    rates = league_rates(*keyed(season - 1))
    tables, shots = keyed(season)
    games, attempts, unlocated, mismatched = [], [], 0, 0
    for name in homes:
        events = tables["event"][name]
        roles: dict[int, dict[int, int]] = defaultdict(dict)
        for seq, slot, _, player, _ in tables["event_actor"].get(name, []):
            if player is not None:
                roles[seq][slot] = int(player)
        known = dict(shots.get(name, {}))
        for seq, _, _, kind, _, up, down in events:
            if kind != "shot":
                continue
            made = up + down
            if seq not in known:  # league average for its value; a miss is taken as a two
                unlocated += 1
                known[seq] = (made or 2, 0)
            elif made and made != known[seq][0]:
                mismatched += 1
                known[seq] = (made, 0)
            if roles[seq].get(1) is not None:
                attempts.append((name, roles[seq][1], known[seq][0], rates.shot(known[seq]), made > 0))  # noqa: E501  # fmt: skip
        games.append(
            attribute(name, *homes[name], events, roles, tables["possession"][name],
                      tables["stint"][name], dict(tables["lineup"][name]), known, rates,
                      models[name], bonus.get(name, {}))
        )  # fmt: skip
    audit = {
        "games": len(games), "shots": len(attempts), "unlocated_shots": unlocated,
        "value_mismatches": mismatched,
        "rates": {k: getattr(rates, k) for k in ("free_throw", "possession", "second", "board", "board_free_throw")},  # noqa: E501
    }  # fmt: skip
    return games, attempts, audit


def halves(rows: Sequence[tuple[Any, ...]]) -> dict[str, Any]:
    """Do quality and making per shot repeat between odd and even games?"""
    order = {g: i for i, g in enumerate(sorted({r[0] for r in rows}))}
    sums: dict[int, FloatArray] = defaultdict(lambda: np.zeros((2, 3)))
    for g, player, value, p, made in rows:
        sums[player][order[g] % 2] += (1, p * value, (made - p) * value)
    kept = np.array([s for s in sums.values() if min(s[0, 0], s[1, 0]) >= MIN_SHOTS])
    per = kept[:, :, 1:] / kept[:, :, :1]
    return {
        "players": len(kept),
        "quality": float(np.corrcoef(per[:, 0, 0], per[:, 1, 0])[0, 1]),
        "making": float(np.corrcoef(per[:, 0, 1], per[:, 1, 1])[0, 1]),
    }


def calibration(rows: Sequence[tuple[Any, ...]]) -> list[list[float]]:
    expected = np.array([r[2] * r[3] for r in rows])
    actual = np.array([r[2] * r[4] for r in rows], dtype=np.float64)
    parts = np.array_split(np.argsort(expected, kind="stable"), 10)
    return [[float(expected[p].mean()), float(actual[p].mean())] for p in parts]


def game_checks(games: Sequence[GameAttribution], rows: Sequence[tuple[Any, ...]]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    bucket = np.array([[g.buckets[b] for b in BUCKETS] for g in games])
    table = calibration(rows)
    return {
        "largest_points_gap": max(abs(g.total(0) - g.margin) for g in games),
        "largest_win_gap": max(abs(g.total(1) - np.copysign(0.5, g.margin)) for g in games),
        "unallocated_points": float(np.abs(bucket[:, :, 0].sum(1)).mean()),
        "bucket_abs_mean": {b: np.abs(bucket[:, i]).mean(0).tolist() for i, b in enumerate(BUCKETS)},  # noqa: E501
        "bucket_mean": {b: bucket[:, i].mean(0).tolist() for i, b in enumerate(BUCKETS)},
        "calibration": table,
        "largest_calibration_gap": max(abs(a - b) for a, b in table),
        "reliability": halves(rows),
    }  # fmt: skip


# --- season impact ------------------------------------------------------------------------------


def season_impact(panel_cache: Path, weeks: Sequence[Any], season: int) -> dict[str, Any]:
    """Raw and luck-adjusted completed-season fits, their difference, and the split-half checks."""
    from bil.models.m12_v2_panel import load_panel_v2_from_cache

    panel, _ = load_panel_v2_from_cache(panel_cache, [season])
    base, luck = panel.base, panel.y_luck_pp100
    if luck is None:
        raise ValueError("the panel has no luck-adjusted response")
    days = base.known_ord[base.regular]
    first, last = date.fromordinal(int(np.min(days))), date.fromordinal(int(np.max(days)))
    before = [w for w in weeks if w[0] <= first]  # a snapshot uses games before its own day
    if not before:
        raise ValueError(f"no rating snapshot before {season}")
    _, off, dfn, cold_off, cold_def = before[-1][:5]
    prior = tuple({p: m.get(p, c) for p in base.player_ids} for m, c in ((off, cold_off), (dfn, cold_def)))  # noqa: E501  # fmt: skip
    panels = {"raw": base, "luck_adjusted": replace(base, y_pp100=luck)}
    panels["luck"] = replace(base, y_pp100=base.y_pp100 - luck)

    def fit(which: str, mask: NDArray[np.bool_] | None = None, scale: float = 1.0) -> Any:
        source = panels[which]
        if mask is not None:
            source = replace(source, regular=base.regular & mask)
        centre = prior if which != "luck" else (None, None)
        return retrospective_completed_period(source, first, last, *centre, config=DescriptiveConfig(prior_strength_scale=scale), include_team_ids=mask is None and scale == 1)  # noqa: E501  # fmt: skip

    full = {k: fit(k) for k in panels}

    def number(f: Any, a: str) -> FloatArray:
        return np.array([getattr(v, a) for v in f.values], dtype=np.float64)

    sides = ("off_per100", "def_per100", "net_per100")
    gap = max(float(np.abs(number(full["raw"], a) - number(full["luck_adjusted"], a) - number(full["luck"], a)).max()) for a in sides)  # noqa: E501  # fmt: skip
    teams = {k: {t.team_id: t.actual_net_points_vs_baseline for t in f.teams} for k, f in full.items()}  # noqa: E501  # fmt: skip
    team_gap = max(abs(teams["raw"][t] - teams["luck_adjusted"][t] - teams["luck"][t]) for t in teams["raw"])  # noqa: E501  # fmt: skip

    odd = base.game_code % 2 == 1
    splits = {k: [fit(k, m) for m in (odd, ~odd)] for k in panels}
    exposure = [{v.player_id: v.exposure_off_possessions for v in f.values} for f in splits["raw"]]
    shared = [p for p in exposure[0] if min(exposure[0][p], exposure[1].get(p, 0)) >= MIN_POSSESSIONS / 2]  # noqa: E501  # fmt: skip

    def moved(f: Any) -> FloatArray:
        by = {v.player_id: v.residual_off_per100 + v.residual_def_per100 for v in f.values}
        return np.array([by[p] for p in shared])

    repeat = {k: float(np.corrcoef(moved(a), moved(b))[0, 1]) for k, (a, b) in splits.items()}
    errors: dict[str, list[FloatArray]] = defaultdict(list)
    for i, held in enumerate((~odd, odd)):
        rows = base.regular & held
        at = np.flatnonzero(rows)
        home = np.where(panel.offense_home_designated[at] > 0, 1.0, -1.0)
        _, game = np.unique(base.game_code[at], return_inverse=True)
        actual = np.bincount(game, weights=home * base.y_pp100[at] / 100)
        for arm in ("prior", "raw", "luck_adjusted"):
            f = splits["raw" if arm == "prior" else arm][i]
            effects = [{int(v.player_id): getattr(v, f"{'prior_' if arm == 'prior' else ''}{s}_per100") for v in f.values} for s in ("off", "def")]  # noqa: E501  # fmt: skip
            guess = predict_with_effects(base, rows, f.scoring_intercept_per100, *effects)
            errors[arm].append(np.bincount(game, weights=home * guess / 100) - actual)
    held_out = {k: float(np.sqrt(np.mean(np.concatenate(v) ** 2))) for k, v in errors.items()}
    net = number(full["raw"], "net_per100")
    scales = {str(s): spearman_rank_correlation(net.tolist(), number(fit("raw", scale=s), "net_per100").tolist()) for s in (0.5, 2.0)}  # noqa: E501  # fmt: skip
    luck_by = {v.player_id: v for v in full["luck"].values}
    adjusted = {v.player_id: v for v in full["luck_adjusted"].values}
    players = [
        {
            "season": season, "player_id": v.player_id, "teams": "|".join(v.team_ids_in_window),
            "possessions": v.exposure_off_possessions,
            **{f"raw_{s}": getattr(v, f"{s}_per100") for s in ("off", "def", "net")},
            **{f"adjusted_{s}": getattr(adjusted[v.player_id], f"{s}_per100") for s in ("off", "def", "net")},  # noqa: E501
            **{f"luck_{s}": getattr(luck_by[v.player_id], f"{s}_per100") for s in ("off", "def", "net")},  # noqa: E501
            "sd_net": v.uncertainty_net_per100,
            "raw_points": v.cumulative_total_vs_league_average_points,
            "raw_points_over_replacement": v.cumulative_total_vs_replacement_points,
            "adjusted_points": adjusted[v.player_id].cumulative_total_vs_league_average_points,
            "label": LABEL,
        }
        for v in full["raw"].values
    ]  # fmt: skip
    return {
        "season": season, "players": players, "prior_day": before[-1][0].isoformat(),
        "checks": {
            "identity_gap": gap, "team_gap": team_gap, "half_correlation": repeat,
            "half_players": len(shared), "held_out_margin_rmse": held_out, "prior_scale_rank": scales,  # noqa: E501
        },
    }  # fmt: skip


# --- run ----------------------------------------------------------------------------------------


def _write_rows(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    with path.open("w", newline="") as stream:
        out = csv.DictWriter(stream, list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def player_rows(game: GameAttribution, season: int) -> list[dict[str, Any]]:
    """One row per player: points and win probability by component and by side of the ball."""
    rows: dict[tuple[int, int], dict[str, Any]] = {}
    for (side, player, component, offence), values in sorted(game.credits.items()):
        row = rows.setdefault((side, player), {
            "season": season, "game_id": game.game_id, "home": int(side == 0), "player_id": player,
            **{f"{w}_{n}": 0.0 for w in ("points", "wpa") for n in ("total", "offence", "defence", *COMPONENTS)},  # noqa: E501
            "label": game.label,
        })  # fmt: skip
        for w, v in zip(("points", "wpa"), values, strict=True):
            for n in ("total", "offence" if offence else "defence", component):
                row[f"{w}_{n}"] += v
    return list(rows.values())


def run(a: argparse.Namespace) -> dict[str, Any]:
    from bil.evaluation import m12_frontier as fr
    from bil.evaluation import m12_pure_families as pure

    if a.output.exists():
        raise FileExistsError(a.output)
    weeks = pure.load_suite(a.suite).weeks
    pool_games = fr.load_shared(a.cache, a.cache, a.cache, a.cache).pool
    homes = {g.game_id_str: (g.home_team, g.away_team) for g in pool_games if g.season in SEASONS}
    models, bonus, by_season = win_models(a.states, a.forecasts)
    slim = [(w[0], w[1], w[2], w[3], w[4]) for w in weeks if w[0].month in (9, 10, 11, 12)]
    with ProcessPoolExecutor(5) as pool:
        impact = [pool.submit(season_impact, a.panel, slim, s) for s in IMPACT_SEASONS]
        played = {
            s: pool.submit(season_games, a.data, a.panel, s, {n: homes[n] for n in names},
                           {n: models[n] for n in names}, {n: bonus.get(n, {}) for n in names})
            for s, names in by_season.items()
        }  # fmt: skip
        seasons = [f.result() for f in impact]
        done = {s: f.result() for s, f in played.items()}
    a.output.mkdir(parents=True)
    players = [r for s in seasons for r in s["players"]]
    _write_rows(a.output / "season.csv", players)
    rows = [r for s, (games, _, _) in done.items() for g in games for r in player_rows(g, s)]
    _write_rows(a.output / "games.csv", rows)
    _write_rows(a.output / "game_buckets.csv", [
        {"season": s, "game_id": g.game_id, "margin": g.margin,
         **{f"{w}_{b}": g.buckets[b][i] for i, w in enumerate(("points", "wpa")) for b in BUCKETS},
         "label": g.label}
        for s, (games, _, _) in done.items() for g in games
    ])  # fmt: skip
    summed: dict[tuple[int, str], float] = defaultdict(float)
    for r in rows:
        summed[r["season"], str(r["player_id"])] += r["points_total"]
    agree = {}
    for s in done:
        pair = np.array([(100 * summed[s, r["player_id"]] / r["possessions"], r["raw_net"]) for r in players if r["season"] == s and r["possessions"] >= MIN_POSSESSIONS])  # noqa: E501  # fmt: skip
        agree[str(s)] = {"players": len(pair), "correlation": float(np.corrcoef(pair.T)[0, 1])}
    record = {
        "issue": 794, "tier": "retrospective_exposed", "prospective_claim": False, "label": LABEL,
        "promoted": False, "market_input": False,
        "inputs": {k: digest(getattr(a, k)) for k in ("states", "forecasts")},
        "season": {str(s["season"]): {"prior_day": s["prior_day"], **s["checks"]} for s in seasons},
        "games": {str(s): {**audit, **game_checks(g, shots)} for s, (g, shots, audit) in done.items()},  # noqa: E501
        "game_sum_against_season": agree,
        "files": {p.name: digest(p) for p in sorted(a.output.glob("*.csv"))},
    }  # fmt: skip
    write(a.output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "suite", "data", "panel", "states", "forecasts", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    print(json.dumps(run(parser.parse_args(argv)), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
