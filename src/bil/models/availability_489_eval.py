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
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.local_capture import object_path
from bil.data.market_eval import load_market_lines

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


def _clock(raw: str, label: str) -> datetime:
    value = datetime.fromisoformat(raw)
    if value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return value


def _lineup_observations(store: Path) -> dict[str, list[dict[str, Any]]]:
    observations: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path in sorted((store / "captures" / "pregame-lineups").glob("*/manifest.json")):
        raw = path.read_bytes()
        manifest = json.loads(raw)
        if manifest["job"] != "pregame-lineups":
            raise ValueError(f"Unexpected lineup receipt job: {path}")
        # Older receipts lack per-event observation clocks, so an empty successful fetch
        # would be invisible and a stale roster could survive; refuse them outright.
        if not isinstance(manifest.get("lineup_observed_utc_by_event"), dict):
            raise ValueError(f"Lineup receipt lacks per-event observation clocks: {path}")
        observed = dict(manifest["lineup_observed_utc_by_event"])
        by_event: dict[str, list[dict[str, Any]]] = defaultdict(list)
        ref = manifest["lineup_rows_object"]
        if ref is not None:
            digest = ref["sha256"]
            obj = object_path(store, digest)
            if Path(ref["object_relpath"]) != obj.relative_to(store) or not (
                obj.resolve().is_relative_to((store / "objects").resolve())
            ):
                raise ValueError("Lineup rows are outside the content-addressed store")
            payload = obj.read_bytes()
            if sha256(payload).hexdigest() != digest:
                raise ValueError(f"Lineup rows checksum mismatch: {path}")
            rows = json.loads(payload)
            if len(rows) != manifest["lineup_rows"]:
                raise ValueError(f"Lineup row count mismatch: {path}")
            for row in rows:
                event = row["espn_event_id"]
                if observed.get(event) != row["captured_at"]:
                    raise ValueError(f"Mixed clocks for one lineup observation: {path}")
                by_event[event].append(row)
        elif manifest["lineup_rows"]:
            raise ValueError(f"Lineup receipt is missing its rows object: {path}")

        entries = {
            entry["key"].removeprefix("summary_"): entry
            for entry in manifest["entries"]
            if entry["ok"] and entry["key"].startswith("summary_")
        }
        for event, captured in observed.items():
            if event not in entries or event in manifest["discarded_crossed_tip_events"]:
                raise ValueError(f"Lineup rows without a successful pre-tip summary: {path}")
            if _clock(captured, "lineup observation") < _clock(
                entries[event]["observed_utc"], "lineup fetch start"
            ):
                raise ValueError(f"Lineup clock precedes the start of its fetch: {path}")
            observations[event].append(
                {
                    "captured_at": captured,
                    "rows": by_event[event],
                    "manifest_sha256": sha256(raw).hexdigest(),
                }
            )
    return observations


def _confirmed_starters(
    rows: Sequence[Mapping[str, Any]], teams: tuple[str, str], identities: Mapping[str, int]
) -> tuple[dict[str, list[int]], str]:
    starters = [row for row in rows if row["starter"]]
    if any(row["did_not_play"] or row["espn_team_id"] not in teams for row in starters):
        return {}, "contradictory_starters"
    side_athletes = {
        team: [row["espn_athlete_id"] for row in starters if row["espn_team_id"] == team]
        for team in teams
    }
    athletes = [athlete for side in side_athletes.values() for athlete in side]
    if any(len(side) != 5 for side in side_athletes.values()) or len(set(athletes)) != 10:
        return {}, "incomplete_starters"
    if any(athlete not in identities for athlete in athletes):
        return {}, "unmapped_starters"
    players = {
        team: sorted(identities[athlete] for athlete in side)
        for team, side in side_athletes.items()
    }
    if len({player for side in players.values() for player in side}) != 10:
        return {}, "ambiguous_starter_identity"
    return players, "complete"


def assemble_capture_records(
    games: Sequence[Mapping[str, Any]],
    lineup_store: Path,
    market_store: Path,
    athlete_map_path: Path,
    *,
    provider: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Join receipt evidence to a declared schedule denominator, without creating forecasts."""
    raw_map = athlete_map_path.read_bytes()
    athlete_map = json.loads(raw_map)
    known = _clock(athlete_map["known_at"], "athlete identity disclosure")
    identities = athlete_map["athlete_to_player"]
    if any(type(player) is not int or player <= 0 for player in identities.values()):
        raise ValueError("Invalid canonical athlete identity")
    if not provider.strip():
        raise ValueError("Declare one market provider before selecting quotes")
    if len({row["game_id"] for row in games}) != len(games) or len(
        {row["espn_event_id"] for row in games}
    ) != len(games):
        raise ValueError("Schedule has repeated canonical or ESPN game IDs")
    lineups = _lineup_observations(lineup_store)
    market: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in load_market_lines(market_store):
        if row["provider"] == provider:
            market[row["espn_event_id"]].append(row)
    coverage: Counter[str] = Counter()
    records = []
    for game in games:
        origin = _clock(game["origin_at"], "forecast origin")
        tip = _clock(game["actual_tip_at"], "actual tip") if game.get("actual_tip_at") else None
        event = game["espn_event_id"]
        teams = (game["espn_home_team_id"], game["espn_away_team_id"])
        if not all(teams) or teams[0] == teams[1]:
            raise ValueError(f"Invalid scheduled team identities for {event}")
        # Start from the caller's frozen forecasts/outcomes, excluding any inline market fields.
        record = {key: value for key, value in game.items() if not key.startswith("closing_")}
        starters: dict[str, list[int]] = {}
        status = "unknown_actual_tip"
        if tip is not None:
            if origin >= tip:
                raise ValueError(f"Forecast origin is at or after actual tip for {event}")
            status = "no_lineup_at_origin"
            candidates = [
                (_clock(row["captured_at"], "lineup capture"), row)
                for row in lineups[event]
                if _clock(row["captured_at"], "lineup capture") <= origin
            ]
            if candidates:
                captured = max(time for time, _ in candidates)
                newest = [row for time, row in candidates if time == captured]
                if any(row["rows"] != newest[0]["rows"] for row in newest[1:]):
                    status = "conflicting_lineup_receipts"
                elif known > origin:
                    status = "identity_map_after_origin"
                else:
                    starters, status = _confirmed_starters(newest[0]["rows"], teams, identities)
                    record["lineup_captured_at"] = captured.isoformat()
                    record["lineup_manifest_sha256"] = newest[0]["manifest_sha256"]

            # Closing is an evaluation comparator at its own time, separate from forecast inputs.
            quotes = [
                (_clock(row["captured_at"], "market capture"), row)
                for row in market[event]
                if _clock(row["captured_at"], "market capture") < tip
                and (row.get("espn_home_team_id"), row.get("espn_away_team_id")) == teams
            ]
            if quotes:
                captured = max(time for time, _ in quotes)
                latest = [row for time, row in quotes if time == captured]
                if len(latest) == 1 and latest[0]["spread_basis"] == "details":
                    quote = latest[0]
                    if quote["home_spread"] is not None and math.isfinite(quote["home_spread"]):
                        record.update(
                            closing_home_spread=quote["home_spread"],
                            closing_spread_basis="details",
                            closing_captured_at=captured.isoformat(),
                            closing_provider=provider,
                            closing_receipt_sha256=quote["receipt_rows_sha256"],
                        )
        record.update(lineup_status=status, confirmed_starters=starters)
        coverage[status] += 1
        records.append(record)
    return records, {
        "scheduled_games": len(games),
        "games_with_complete_lineups": coverage["complete"],
        "complete_lineup_rate": coverage["complete"] / len(games) if games else None,
        "lineup_status_counts": dict(sorted(coverage.items())),
        "games_with_verified_pre_tip_closing": sum(
            "closing_home_spread" in game for game in records
        ),
        "athlete_map_sha256": sha256(raw_map).hexdigest(),
        "market_provider": provider,
    }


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


def _cluster_sums(
    games: Sequence[Mapping[str, Any]],
    sums_by_game: Sequence[dict[str, tuple[float, float, int]]],
    *,
    cluster_mode: str,
    only_arms: tuple[str, ...] = (),
) -> list[dict[str, tuple[float, float, int]]]:
    clusters: dict[str, dict[str, tuple[float, float, int]]] = {}
    for game, sums in zip(games, sums_by_game, strict=True):
        if not all(name in sums for name in only_arms):
            continue
        key = str(game["week"] if cluster_mode == "week" else game["game_id"])
        agg = clusters.setdefault(key, {})
        for name in only_arms or tuple(sums):
            a, s, n = sums[name]
            pa, ps, pn = agg.get(name, (0.0, 0.0, 0))
            agg[name] = (pa + a, ps + s, pn + n)
    return list(clusters.values())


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


def _outcome_losses(game: Mapping[str, Any], arm: str) -> dict[str, float]:
    if game.get("actual_margin") is None or arm not in game["arms"]:
        return {}
    margin = float(game["actual_margin"])
    if not math.isfinite(margin):
        raise ValueError("Final margin must be finite")
    losses = {}
    predictions = game.get("predicted_margin") or {}
    if arm in predictions:
        predicted = float(predictions[arm])
        if not math.isfinite(predicted):
            raise ValueError("Predicted margin must be finite")
        losses["margin_rmse"] = (predicted - margin) ** 2
    probabilities = game.get("predicted_home_win_probability") or {}
    if arm in probabilities:
        probability = float(probabilities[arm])
        if not 0 <= probability <= 1 or margin == 0:
            raise ValueError("Win log-loss requires a [0, 1] probability and a non-tied final")
        observed_outcome = probability if margin > 0 else 1 - probability
        losses["win_log_loss"] = -math.log(max(1e-12, observed_outcome))
    return losses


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

    cluster_mode = "week" if scored and all(game.get("week") for game in scored) else "game"
    per_cluster = _cluster_sums(scored, per_game, cluster_mode=cluster_mode)
    baseline_losses = [_outcome_losses(game, baseline) for game in scored]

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
                _cluster_sums(
                    scored, per_game, cluster_mode=cluster_mode, only_arms=(baseline, name)
                ),
                baseline,
                name,
                draws=draws,
                seed=seed,
            )
            entry["paired_games"] = sum(name in sums for sums in per_game)
        outcome_losses = (
            baseline_losses
            if name == baseline
            else [_outcome_losses(game, name) for game in scored]
        )
        for metric, legacy_games_key in (
            ("margin_rmse", "margin_games"),
            ("win_log_loss", "win_log_loss_games"),
        ):
            values = [loss[metric] for loss in outcome_losses if metric in loss]
            if not values:
                continue
            transform = math.sqrt if metric == "margin_rmse" else float
            precision = 4 if metric == "margin_rmse" else 6
            entry[metric] = round(transform(math.fsum(values) / len(values)), precision)
            entry[legacy_games_key] = len(values)
            if name != baseline:
                pairs = [
                    (loss[metric], base[metric])
                    for loss, base in zip(outcome_losses, baseline_losses, strict=True)
                    if metric in loss and metric in base
                ]
                if pairs:
                    candidate, base_values = zip(*pairs, strict=True)
                    entry[f"{metric}_vs_baseline"] = {
                        "delta": round(
                            transform(math.fsum(candidate) / len(pairs))
                            - transform(math.fsum(base_values) / len(pairs)),
                            precision,
                        ),
                        "paired_games": len(pairs),
                    }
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
        if basis != "details" or not math.isfinite(float(spread)):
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
    parser.add_argument("--lineup-store", type=Path)
    parser.add_argument("--market-store", type=Path)
    parser.add_argument("--athlete-map", type=Path)
    parser.add_argument("--market-provider")
    parser.add_argument(
        "--receipt-records", type=Path, help="Write the assembled evaluation records"
    )
    args = parser.parse_args()
    games = json.loads(args.games.read_bytes())
    origin = datetime.fromisoformat(args.origin.replace("Z", "+00:00")) if args.origin else None
    pregame_records = (
        json.loads(args.pregame_records.read_bytes()) if args.pregame_records else None
    )
    coverage = None
    if any(
        value is not None
        for value in (
            args.lineup_store,
            args.market_store,
            args.athlete_map,
            args.market_provider,
            args.receipt_records,
        )
    ):
        if not all((args.lineup_store, args.market_store, args.athlete_map, args.market_provider)):
            parser.error(
                "receipt assembly requires lineup store, market store, athlete map and provider"
            )
        games, coverage = assemble_capture_records(
            games,
            args.lineup_store,
            args.market_store,
            args.athlete_map,
            provider=args.market_provider,
        )
    result = evaluate(
        games,
        baseline=args.baseline,
        draws=args.draws,
        seed=args.seed,
        origin=origin,
        pregame_records=pregame_records,
    )
    if coverage is not None:
        result["receipt_coverage"] = coverage
        if args.receipt_records:
            args.receipt_records.write_text(json.dumps(games, indent=2, allow_nan=False) + "\n")
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
