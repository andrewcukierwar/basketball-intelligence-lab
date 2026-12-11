"""#489 prospective ablation scorer: starters/severity arms on top of #170, market diagnostic.

This module is the ONLY sanctioned consumer of the eval-only market store
(bil.data.market_eval) outside capture code — see tests/test_market_eval_lineage.py.
It scores predeclared minute arms (no fitting anywhere) and reports paired
cluster-bootstrap deltas vs the #170 baseline arm, plus closing-line diagnostics.

Prospective use requires a registered protocol (origin/clock re-registration is
itself part of that: confirmed starters and closing captures may only be known
after #170's tip-30 origin, so a starters arm evaluated at that origin would
leak). The arm constructors below carry EXPERIMENTAL, unregistered constants;
they exist to make the ablation runnable and falsifiable, not as tuned claims.

    python -m bil.models.availability_489_eval games.json out.json
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

# EXPERIMENTAL, unregistered severity multipliers (applied to #170 candidate
# minutes, then renormalized to the input total). See research doc: a prospective
# claim requires registering these (or replacements) before data collection.
SEVERITY_MULTIPLIERS: dict[str, float] = {
    "rest_load_mgmt": 0.85,
    "illness": 0.80,
    "minor_soft_tissue": 0.90,
    "major_surgery_return": 0.50,
    "g_league_two_way": 0.0,
    "personal_suspension": 0.0,
    "unknown": 1.0,
}
# EXPERIMENTAL, unregistered: confirmed starters are floored at this many minutes
# before renormalization to the input total.
STARTER_MINUTES_FLOOR = 20.0


def _renormalize(minutes: Mapping[Any, float], total: float) -> dict[Any, float]:
    current = sum(minutes.values())
    if current <= 0 or total <= 0:
        return dict(minutes)
    scale = total / current
    return {player: value * scale for player, value in minutes.items()}


def apply_severity(minutes: Mapping[Any, float], severities: Mapping[Any, str]) -> dict[Any, float]:
    """Severity-multiplied copy of a minutes arm, renormalized to the same total."""
    adjusted = {
        player: value * SEVERITY_MULTIPLIERS.get(severities.get(player, "unknown"), 1.0)
        for player, value in minutes.items()
    }
    return _renormalize(adjusted, sum(minutes.values()))


def apply_starters_floor(
    minutes: Mapping[Any, float], starters: set[Any], *, floor: float = STARTER_MINUTES_FLOOR
) -> dict[Any, float]:
    """Floor confirmed starters' minutes (experimental rule), then renormalize."""
    adjusted = {
        player: (max(value, floor) if player in starters else value)
        for player, value in minutes.items()
    }
    return _renormalize(adjusted, sum(minutes.values()))


def validate_pregame_clocks(records: Sequence[Mapping[str, Any]], origin: datetime) -> None:
    """Fail closed unless every record's observed_at is tz-aware and <= origin."""
    if origin.tzinfo is None or origin.utcoffset() is None:
        raise ValueError("origin must be timezone-aware")
    offenders = []
    for record in records:
        observed_raw = record.get("observed_at") or record.get("captured_at")
        try:
            observed = datetime.fromisoformat(str(observed_raw).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            offenders.append(str(record.get("game_id", "?")))
            continue
        if observed.tzinfo is None or observed.utcoffset() is None or observed > origin:
            offenders.append(str(record.get("game_id", "?")))
    if offenders:
        raise ValueError(
            f"pregame inputs not knowable at origin for games: {sorted(set(offenders))}"
        )


def _game_sums(game: Mapping[str, Any]) -> dict[str, tuple[float, float, int]]:
    """Per-arm (sum|err|, sum err^2, n) over the union of players in this game."""
    actual = {str(k): float(v) for k, v in dict(game["actual_minutes"]).items()}
    arms = {
        name: {str(k): float(v) for k, v in dict(values).items()}
        for name, values in dict(game["arms"]).items()
    }
    players = set(actual)
    for values in arms.values():
        players |= set(values)
    out: dict[str, tuple[float, float, int]] = {}
    for name, pred in arms.items():
        abs_sum = sq_sum = 0.0
        for player in players:
            err = pred.get(player, 0.0) - actual.get(player, 0.0)
            abs_sum += abs(err)
            sq_sum += err * err
        out[name] = (abs_sum, sq_sum, len(players))
    return out


def _bootstrap_delta(
    per_cluster: list[dict[str, tuple[float, float, int]]],
    baseline: str,
    arm: str,
    *,
    draws: int,
    seed: int,
) -> dict[str, Any]:
    def totals(
        rows: list[dict[str, tuple[float, float, int]]], name: str
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        abs_sum = np.array([r[name][0] for r in rows], dtype=float)
        sq_sum = np.array([r[name][1] for r in rows], dtype=float)
        n = np.array([r[name][2] for r in rows], dtype=float)
        return abs_sum, sq_sum, n

    base_abs, base_sq, base_n = totals(per_cluster, baseline)
    arm_abs, arm_sq, _ = totals(per_cluster, arm)
    n_total = float(base_n.sum())
    if n_total == 0:
        return {"delta_mae": None, "mae_ci95": None, "delta_rmse": None, "rmse_ci95": None}
    delta_mae = float((arm_abs.sum() - base_abs.sum()) / n_total)
    delta_rmse = float(math.sqrt(arm_sq.sum() / n_total) - math.sqrt(base_sq.sum() / n_total))
    rng = np.random.default_rng(seed)
    k = len(per_cluster)
    idx = rng.integers(0, k, size=(draws, k))
    n_draw = base_n[idx].sum(axis=1)
    mae_draw = (arm_abs[idx].sum(axis=1) - base_abs[idx].sum(axis=1)) / n_draw
    rmse_draw = np.sqrt(arm_sq[idx].sum(axis=1) / n_draw) - np.sqrt(
        base_sq[idx].sum(axis=1) / n_draw
    )
    return {
        "delta_mae": round(delta_mae, 4),
        "mae_ci95": [
            round(float(np.quantile(mae_draw, 0.025)), 4),
            round(float(np.quantile(mae_draw, 0.975)), 4),
        ],
        "delta_rmse": round(delta_rmse, 4),
        "rmse_ci95": [
            round(float(np.quantile(rmse_draw, 0.025)), 4),
            round(float(np.quantile(rmse_draw, 0.975)), 4),
        ],
    }


def evaluate(
    games: Sequence[Mapping[str, Any]],
    *,
    baseline: str = "baseline",
    draws: int = 2000,
    seed: int = 48901,
    origin: datetime | None = None,
    pregame_records: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Score predeclared arms over finished games (see module docstring for shape).

    Clusters are week labels only when every scored game carries ``week``;
    otherwise game clusters are used (labelled in the output). When ``origin``
    and ``pregame_records`` are both given, the fail-closed clock validation
    runs first; giving only one is an error. Per-arm denominators can differ
    when an arm is absent from some games — compare ``player_rows``.
    """
    if (origin is None) != (pregame_records is None):
        raise ValueError("origin and pregame_records must be given together")
    if origin is not None and pregame_records is not None:
        validate_pregame_clocks(pregame_records, origin)
    scored: list[Mapping[str, Any]] = []
    skipped = 0
    for game in games:
        arms = dict(game.get("arms") or {})
        if baseline not in arms or not dict(game.get("actual_minutes") or {}):
            skipped += 1
            continue
        scored.append(game)
    arm_names = sorted({name for game in scored for name in dict(game["arms"])})
    per_game = [_game_sums(game) for game in scored]

    clusters: dict[str, dict[str, tuple[float, float, int]]] = {}
    for game, sums in zip(scored, per_game, strict=True):
        key = str(game.get("week") or game.get("game_id"))
        agg = clusters.setdefault(key, {})
        for name, (a, s, n) in sums.items():
            pa, ps, pn = agg.get(name, (0.0, 0.0, 0))
            agg[name] = (pa + a, ps + s, pn + n)
    per_cluster = list(clusters.values())
    cluster_mode = "week" if scored and all(game.get("week") for game in scored) else "game"

    arms_out: dict[str, Any] = {}
    for name in arm_names:
        abs_total = sum(sums[name][0] for sums in per_game if name in sums)
        sq_total = sum(sums[name][1] for sums in per_game if name in sums)
        n_total = sum(sums[name][2] for sums in per_game if name in sums)
        entry: dict[str, Any] = {
            "minutes_mae": round(abs_total / n_total, 4) if n_total else None,
            "minutes_rmse": round(math.sqrt(sq_total / n_total), 4) if n_total else None,
            "player_rows": int(n_total),
        }
        if name != baseline:
            entry["vs_baseline"] = _bootstrap_delta(
                [c for c in per_cluster if name in c and baseline in c],
                baseline,
                name,
                draws=draws,
                seed=seed,
            )
        # Margin RMSE per arm when predictions exist.
        sq_err, n_margin = 0.0, 0
        for game in scored:
            predicted = dict(game.get("predicted_margin") or {})
            if name in predicted and game.get("actual_margin") is not None:
                err = float(predicted[name]) - float(game["actual_margin"])
                sq_err += err * err
                n_margin += 1
        if n_margin:
            entry["margin_rmse"] = round(math.sqrt(sq_err / n_margin), 4)
            entry["margin_games"] = n_margin
        arms_out[name] = entry

    # Closing-line diagnostic (evaluation only): market margin = -home_spread.
    closing_sq = closing_n = 0.0
    bil_vs_market_sq = bil_vs_market_n = 0.0
    closing_rejected_basis = 0
    for game in scored:
        spread = game.get("closing_home_spread")
        if spread is None or game.get("actual_margin") is None:
            continue
        basis = game.get("closing_spread_basis")
        if basis is not None and basis != "details":
            # Only details-derived home spreads are sign-trusted (see market_eval).
            closing_rejected_basis += 1
            continue
        market_margin = -float(spread)
        closing_sq += (float(game["actual_margin"]) - market_margin) ** 2
        closing_n += 1
        predicted = dict(game.get("predicted_margin") or {})
        if baseline in predicted:
            bil_vs_market_sq += (float(predicted[baseline]) - market_margin) ** 2
            bil_vs_market_n += 1
    closing = {
        "games_with_closing": int(closing_n),
        "games_rejected_basis": closing_rejected_basis,
        "closing_spread_rmse": round(math.sqrt(closing_sq / closing_n), 4) if closing_n else None,
        "bil_vs_market_spread_rmse": (
            round(math.sqrt(bil_vs_market_sq / bil_vs_market_n), 4) if bil_vs_market_n else None
        ),
    }
    return {
        "games": len(scored),
        "skipped_games": skipped,
        "cluster_mode": cluster_mode,
        "clusters": len(per_cluster),
        **(
            {"bootstrap_warning": "fewer than 2 clusters; CIs are degenerate"}
            if len(per_cluster) < 2
            else {}
        ),
        "baseline": baseline,
        "arms": arms_out,
        "closing": closing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("games", type=Path, help="JSON list of finished-game records")
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", default="baseline")
    parser.add_argument("--draws", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=48901)
    parser.add_argument("--origin", default=None, help="ISO origin; requires --pregame-records")
    parser.add_argument(
        "--pregame-records",
        type=Path,
        default=None,
        help="JSON list of pregame input records to clock-validate (fail-closed)",
    )
    args = parser.parse_args()
    games = json.loads(args.games.read_bytes())
    origin = datetime.fromisoformat(args.origin.replace("Z", "+00:00")) if args.origin else None
    pregame_records = (
        json.loads(args.pregame_records.read_bytes()) if args.pregame_records else None
    )
    result = evaluate(
        games,
        baseline=args.baseline,
        draws=args.draws,
        seed=args.seed,
        origin=origin,
        pregame_records=pregame_records,
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
