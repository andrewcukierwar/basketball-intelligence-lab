"""Freeze #164 predictions on matched stable and substitution-spanning opportunities."""

from __future__ import annotations

import argparse
import json
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

import numpy as np
from rapm_action_exposure import registered_exposure
from rapm_lineup_exposure import (
    DEV_SCORED_SEASONS,
    RIDGES,
    SEASONS,
    TEMPORAL_BY_NAME,
    _peak_memory_mib,
    fractional_rows,
    season_blocks,
    temporal_weights,
)
from scipy.sparse import vstack

from bil.data.pilot_sources import sha256_file
from bil.models.rapm.reference import RAPMDesign, _solve_rapm
from bil.models.rapm.targets import verify_protocol

REPO = Path(__file__).resolve().parents[1]
PROTOCOL = REPO / "docs/research/multi-lineup-heldout-registration.md"
KEYS = ("game_id", "stream_revision", "possession_seq")
ARMS = ("stable", "event", "clock", "event_fixed")
ACCEPTED = "SELECT DISTINCT row_id FROM action_pieces WHERE share > 0"


def exposure(processed: Path):
    views = []
    shares = {"event": [], "clock": []}
    pins = {}
    coverage = []
    for year in SEASONS:
        with registered_exposure(processed, year) as (con, pin):
            view = con.execute(f"""
                SELECT row_id, game_id::BIGINT AS game_id, stream_revision, possession_seq,
                       game_date, offense_home, season_type = 'playoffs' AS playoff,
                       multi, row_id IN ({ACCEPTED}) AS included, clock_band, margin_band,
                       offense_states, defense_states
                FROM cohort ORDER BY row_id
            """).fetchnumpy()
            view["season"] = np.full(len(view["row_id"]), year)
            for key in ("clock_band", "margin_band"):
                view[key] = view[key].astype(str)
            views.append(view)
            cuts = con.execute(f"""
                SELECT clock_band, margin_band, offense_states, defense_states, multi,
                       count(*) AS all_rows, count_if(row_id IN ({ACCEPTED})) AS supported
                FROM cohort GROUP BY ALL ORDER BY ALL
            """).fetchall()
            strata = con.execute(f"""
                SELECT stratum, multi, count(*) AS all_rows,
                       count_if(c.row_id IN ({ACCEPTED})) AS supported
                FROM cohort c JOIN game_review r USING (game_id),
                     unnest(r.strata) AS tagged(stratum)
                WHERE r.accepted GROUP BY ALL ORDER BY ALL
            """).fetchall()
            roles = con.execute(f"""
                WITH pieces AS (
                    SELECT *, row_id IN ({ACCEPTED}) AS included FROM pieces_with_weight
                ), players AS (
                    SELECT 'offense' AS role, unnest(offense) AS player, share, included FROM pieces
                    UNION ALL
                    SELECT 'defense' AS role, unnest(defense) AS player, share, included FROM pieces
                ), exposure AS (
                    SELECT role, player, sum(share) AS total,
                           sum(share) FILTER (NOT included) AS omitted
                    FROM players GROUP BY ALL
                )
                SELECT role, count(*) AS players, sum(total) AS opportunities,
                       coalesce(sum(omitted), 0) AS omitted,
                       quantile_cont(coalesce(omitted, 0) / total, [0.1, 0.5, 0.9])
                FROM exposure WHERE total >= 200 GROUP BY ALL ORDER BY ALL
            """).fetchall()
            coverage.append(
                {
                    "season": year,
                    "all": len(view["row_id"]),
                    "mixed": int(view["multi"].sum()),
                    "supported_mixed": int((view["multi"] & view["included"]).sum()),
                    "state_cuts": cuts,
                    "source_strata": strata,
                    "role_omission_200_opportunity_quantiles": roles,
                }
            )
            for arm, table in (("event", "action_pieces"), ("clock", "pieces_with_weight")):
                columns = ", ".join(
                    f"{role}[{i}] AS {role[0]}{i}"
                    for role in ("offense", "defense")
                    for i in range(1, 6)
                )
                part = con.execute(f"""
                    SELECT row_id, share, {columns} FROM {table}
                    WHERE row_id IN ({ACCEPTED}) AND share > 0 ORDER BY row_id, stint_seq
                """).fetchnumpy()
                if len(part["row_id"]) == 0:
                    raise ValueError("registered fit season has no supported opportunities")
                shares[arm].append(part)
            pins[str(year)] = {
                "row_manifest_sha256": pin.row_manifest_sha256,
                "pilot_manifest_sha256": pin.pilot_manifest_sha256,
            }

    players = np.unique(
        np.concatenate(
            [
                part[f"{role}{i}"]
                for segments in shares.values()
                for part in segments
                for role in ("o", "d")
                for i in range(1, 6)
            ]
        )
    )
    matrices = {}
    for arm, segments in shares.items():
        matrices[arm] = vstack(
            [
                fractional_rows(
                    players,
                    np.searchsorted(view["row_id"][view["included"]], part["row_id"]),
                    part["share"],
                    np.column_stack([part[f"o{i}"] for i in range(1, 6)]),
                    np.column_stack([part[f"d{i}"] for i in range(1, 6)]),
                    int(np.count_nonzero(view["included"])),
                )
                for view, part in zip(views, segments, strict=True)
            ],
            format="csr",
        )
    eligible = {
        key: np.concatenate([view[key][view["included"]] for view in views]) for key in views[0]
    }
    day = (
        eligible["game_date"].astype("datetime64[D]").astype(np.int64)
        + date(1970, 1, 1).toordinal()
    )
    return eligible, day, players, matrices, pins, coverage


def outcomes(processed: Path, selected, *, before: date | None = None):
    """Return only authorized control-point rows and require exact identity."""
    values = np.empty(len(selected["row_id"]), dtype=np.float64)
    for year in sorted(set(selected["season"].tolist())):
        selection = selected["season"] == year
        with registered_exposure(processed, year) as (con, _):
            con.register("requested", {"row_id": selected["row_id"][selection]})
            cut = "WHERE c.game_date < ?" if before else ""
            columns = ", ".join(KEYS)
            qualified = ", ".join(f"c.{key}" for key in KEYS)
            data = con.execute(
                f"""
                WITH authorized AS MATERIALIZED (
                    SELECT c.row_id, {qualified}, c.offense_team_id
                    FROM cohort c JOIN requested USING (row_id)
                    {cut}
                ), credits AS (
                    SELECT c.row_id, sum(s.points_delta) AS points,
                           min(s.scoring_team_id) AS min_team, max(s.scoring_team_id) AS max_team
                    FROM authorized c JOIN score_allocation s USING ({columns})
                    WHERE s.possession_reason = 'control_possession' GROUP BY c.row_id
                )
                SELECT c.row_id, {qualified}, d.control_points,
                       d.control_points >= 0 AND d.control_points = coalesce(a.points, 0)
                       AND (a.min_team IS NULL OR
                            (a.min_team = c.offense_team_id AND a.max_team = c.offense_team_id))
                       AND (m.game_id IS NULL OR m.model_points = d.control_points) AS valid
                FROM authorized c JOIN possession_disposition d USING ({columns})
                LEFT JOIN credits a ON a.row_id = c.row_id
                LEFT JOIN model_row m ON m.game_id = c.game_id
                  AND m.stream_revision = c.stream_revision AND m.possession_seq = c.possession_seq
                ORDER BY c.row_id
                """,
                [before] if before else [],
            ).fetchnumpy()
        for key in ("row_id", *KEYS):
            np.testing.assert_array_equal(
                data[key].astype(selected[key].dtype), selected[key][selection]
            )
        if not np.all(np.ma.filled(data["valid"], False)):
            raise ValueError(
                f"{year} requested outcomes failed archived control-point reconciliation"
            )
        values[selection] = 100.0 * data["control_points"]
    if not np.isfinite(values).all():
        raise ValueError("nonfinite outcomes")
    return values


def forecasts(processed: Path, output: Path, protocol_sha: str):
    provenance = verify_protocol(PROTOCOL, protocol_sha, REPO)
    if output.exists():
        raise FileExistsError(output)
    start = perf_counter()
    view, day, players, matrices, pins, coverage = exposure(processed)
    calendar = SimpleNamespace(season=view["season"], playoff=view["playoff"], day=day)
    blocks = [block for season in DEV_SCORED_SEASONS for block in season_blocks(calendar, season)]
    selected = np.zeros(day.size, dtype=bool)
    receipts = {}
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".bil-mixed-study-", dir=output.parent) as scratch:
        stage = Path(scratch) / "forecast"
        stage.mkdir(mode=0o700)
        for block in blocks:
            test = block.scored
            if not np.any(test) or np.any(selected & test):
                raise ValueError(f"invalid scoring block {block.label}")
            train = temporal_weights(day, block.cutoff, TEMPORAL_BY_NAME["W2"]) > 0
            if np.any(test & train):
                raise ValueError("forecast overlaps training and scoring rows")
            y = outcomes(
                processed, {key: values[train] for key, values in view.items()}, before=block.cutoff
            )
            stable = ~view["multi"][train]
            factor = int(train.sum()) / int(stable.sum())
            scored = {key: values[test] for key, values in view.items()}
            info = {}
            for arm in ARMS:
                train_x = matrices["clock" if arm == "clock" else "event"][train]
                fit_rows = stable if arm == "stable" else np.ones(len(y), dtype=bool)
                ridge = factor if arm in ("event", "clock") else 1.0
                solver = {}
                estimate = _solve_rapm(
                    RAPMDesign(
                        tuple(players), train_x[fit_rows], y[fit_rows], np.ones(int(fit_rows.sum()))
                    ),
                    *(ridge * value for value in RIDGES),
                    info=solver,
                )
                if solver["stop"] not in (0, 1, 2, 4, 5):
                    raise ValueError(f"{block.label} {arm} failed convergence")
                effects = np.array(
                    [
                        role[player]
                        for role in (estimate.offense, estimate.defense)
                        for player in players
                    ]
                )
                scored[arm] = estimate.intercept + matrices["event"][test, 1:] @ effects
                info[arm] = {
                    "solver": solver,
                    "training_rows": int(fit_rows.sum()),
                    "ridge_factor": ridge,
                }
            path = stage / f"{block.label}.npz"
            np.savez_compressed(path, **scored)
            receipts[block.label] = {
                "cutoff": block.cutoff.isoformat(),
                "fit": info,
                "rows": int(test.sum()),
                "predictions_sha256": sha256_file(path),
            }
            selected |= test
        np.testing.assert_array_equal(selected, np.isin(view["season"], DEV_SCORED_SEASONS))
        receipt = {
            "protocol": provenance,
            "coverage": coverage,
            "archive_pins": pins,
            "blocks": receipts,
            "elapsed_seconds": perf_counter() - start,
            "peak_rss_mib": _peak_memory_mib(),
        }
        (stage / "receipt.json").write_text(
            json.dumps(receipt, sort_keys=True, allow_nan=False) + "\n"
        )
        stage.rename(output)
    return sha256_file(output / "receipt.json")


def _metrics(rows, y):
    games, inverse = np.unique(rows["game_id"], return_inverse=True)
    game_count = np.bincount(inverse)
    teams, team_inverse = np.unique(2 * rows["game_id"] + rows["offense_home"], return_inverse=True)
    team_games = np.searchsorted(games, teams // 2)
    game_teams = np.bincount(team_games, minlength=len(games))
    draws = np.random.default_rng(164).integers(len(games), size=(2000, len(games)))
    possession_denominator = game_count[draws].sum(axis=1)
    team_denominator = game_teams[draws].sum(axis=1)
    result = {}
    bootstrap = {}
    for arm in ARMS:
        error = rows[arm] - y
        mse_by_game = np.bincount(inverse, weights=error**2)
        team_error = np.bincount(team_inverse, weights=error / 100.0)
        team_sse_by_game = np.bincount(team_games, weights=team_error**2, minlength=len(games))
        metrics = {
            "mse": float(mse_by_game.sum() / len(y)),
            "team_game_rmse": float(np.sqrt(team_sse_by_game.sum() / len(teams))),
        }
        bootstrap[arm] = {
            "mse": mse_by_game[draws].sum(axis=1) / possession_denominator,
            "team_game_rmse": np.sqrt(team_sse_by_game[draws].sum(axis=1) / team_denominator),
        }
        if arm != "stable":
            metrics["versus_stable"] = {
                key: {
                    "delta": value - result["stable"][key],
                    "interval_95": np.percentile(
                        bootstrap[arm][key] - bootstrap["stable"][key], [2.5, 97.5]
                    ).tolist(),
                }
                for key, value in metrics.items()
            }
        result[arm] = metrics
    event_clock = {
        key: {
            "delta": result["event"][key] - result["clock"][key],
            "interval_95": np.percentile(
                bootstrap["event"][key] - bootstrap["clock"][key], [2.5, 97.5]
            ).tolist(),
        }
        for key in ("mse", "team_game_rmse")
    }
    return {
        "rows": len(y),
        "games": len(games),
        "team_games": len(teams),
        "arms": result,
        "event_versus_clock": event_clock,
    }


def score(processed: Path, forecast: Path, forecast_pin: str, protocol_sha: str):
    provenance = verify_protocol(PROTOCOL, protocol_sha, REPO)
    start = perf_counter()
    path = forecast / "receipt.json"
    if sha256_file(path) != forecast_pin:
        raise ValueError("forecast receipt digest disagrees")
    receipt = json.loads(path.read_bytes())
    if receipt["protocol"] != provenance or set(receipt["blocks"]) != {
        f"{season}-{label}"
        for season in DEV_SCORED_SEASONS
        for label in ("R1", "R2", "R3", "R4", "P")
    }:
        raise ValueError("unregistered forecast producer or scoring block")
    all_blocks = []
    for label, block in receipt["blocks"].items():
        path = forecast / f"{label}.npz"
        if sha256_file(path) != block["predictions_sha256"]:
            raise ValueError(f"forecast data changed for {label}")
        with np.load(path, allow_pickle=False) as archive:
            table = {key: archive[key] for key in archive.files}
        if any(values.shape != (block["rows"],) for values in table.values()) or any(
            not np.isfinite(table[arm]).all() for arm in ARMS
        ):
            raise ValueError(f"invalid forecast rows for {label}")
        all_blocks.append(table)
    combined = {key: np.concatenate([table[key] for table in all_blocks]) for key in all_blocks[0]}
    order = np.lexsort((combined["row_id"], combined["season"]))
    rows = {key: values[order] for key, values in combined.items()}
    if any(
        np.unique(rows["row_id"][rows["season"] == year]).size != (rows["season"] == year).sum()
        for year in DEV_SCORED_SEASONS
    ):
        raise ValueError("duplicate forecast rows")
    y = outcomes(processed, rows)
    cohorts = {
        "all": np.ones(len(y), dtype=bool),
        "stable": ~rows["multi"],
        "mixed": rows["multi"],
        "playoffs": rows["playoff"],
        "scoreless": y == 0,
    }
    results = {
        name: _metrics({key: values[mask] for key, values in rows.items()}, y[mask])
        for name, mask in cohorts.items()
    }
    supported = sum(item["supported_mixed"] for item in receipt["coverage"])
    total = sum(item["mixed"] for item in receipt["coverage"])
    advancement = (
        supported / total >= 0.80
        and results["mixed"]["arms"]["event"]["versus_stable"]["mse"]["interval_95"][1] < 0
        and all(
            results[name]["arms"]["event"]["versus_stable"]["mse"]["interval_95"][1] <= 0
            for name in ("stable", "playoffs")
        )
    )
    return {
        "forecast_receipt_sha256": forecast_pin,
        "outcome_sha256": sha256(y.astype("<f8").tobytes()).hexdigest(),
        "cohorts": results,
        "coverage": receipt["coverage"],
        "advances": advancement,
        "seconds": perf_counter() - start,
        "peak_rss_mib": _peak_memory_mib(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    fit = subcommands.add_parser("forecast")
    fit.add_argument("output", type=Path)
    score_cmd = subcommands.add_parser("score")
    score_cmd.add_argument("forecast", type=Path)
    score_cmd.add_argument("forecast_sha256")
    for command in (fit, score_cmd):
        command.add_argument("processed", type=Path)
        command.add_argument("--protocol-sha256", required=True)
    args = parser.parse_args()
    if args.action == "forecast":
        print(forecasts(args.processed, args.output, args.protocol_sha256))
    else:
        result = score(args.processed, args.forecast, args.forecast_sha256, args.protocol_sha256)
        print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
