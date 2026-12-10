"""Aggregate-only summary of a Season PULSE build (#359, #476) for docs/research/pulse-season-v*.json.

Usage: uv run python scripts/gen_pulse_season_summary.py data/processed/pulse-season-v4 OUT.json

Writes no player-level values: only build provenance, per-parent and per-season aggregates,
REML penalties, the falsification table and year-to-year stability per arm.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb


def _clean(value: object) -> object:
    """NaN (for example a correlation with a constant zero prior) becomes null."""
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def main() -> None:
    build, out = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = json.loads((build / "manifest.json").read_text())
    params = json.loads((build / "parameters.json").read_text())
    db = duckdb.connect()
    priors = str(build / "priors.parquet")
    ratings = str(build / "season_ratings.parquet")
    cols = {r[0] for r in db.execute(f"DESCRIBE SELECT * FROM '{ratings}'").fetchall()}
    o_prior, d_prior = (
        ("o_prior_centered", "d_prior_centered")
        if "o_prior_centered" in cols
        else ("o_prior", "d_prior")
    )

    spread = {
        str(r[0]): {"players": r[1], "o_ridge": r[2], "o_lgbm": r[3], "o_xgb": r[4],
                    "o_cat": r[5], "d_ridge": r[6], "d_lgbm": r[7], "corr_ridge_nocf": r[8]}
        for r in db.execute(
            f"""SELECT season, count(*), round(stddev(o_ridge), 3), round(stddev(o_lgbm), 3),
                  round(stddev(o_xgb), 3), round(stddev(o_cat), 3), round(stddev(d_ridge), 3),
                  round(stddev(d_lgbm), 3), round(corr(o_ridge, o_nocf_ridge), 3)
                FROM '{priors}' WHERE minutes >= 250 GROUP BY 1 ORDER BY 1"""
        ).fetchall()
    }  # fmt: skip

    stability = {
        r[0]: {"pairs": r[1], "net_corr": r[2], "o_corr": r[3], "d_corr": r[4]}
        for r in db.execute(
            f"""SELECT a.arm, count(*), round(corr(a.net, b.net), 3), round(corr(a.o, b.o), 3),
                  round(corr(a.d, b.d), 3)
                FROM '{ratings}' a JOIN '{ratings}' b
                  ON a.arm = b.arm AND a.player_id = b.player_id AND b.season = a.season + 1
                WHERE a.minutes >= 1000 AND b.minutes >= 1000
                  AND NOT a.prior_only_season AND NOT b.prior_only_season
                GROUP BY 1 ORDER BY 1"""
        ).fetchall()
    }

    prior_share = {
        r[0]: {"corr_rating_prior": r[1], "sd_update_o": r[2], "sd_update_d": r[3]}
        for r in db.execute(
            f"""SELECT arm, round(corr(o + d, {o_prior} + {d_prior}), 3), round(stddev(o_update), 3),
                  round(stddev(d_update), 3)
                FROM '{ratings}' WHERE minutes >= 250 AND NOT prior_only_season
                GROUP BY 1 ORDER BY 1"""
        ).fetchall()
    }

    summary = {
        "issue": 476 if "o_prior_centered" in cols else 359,
        "contract": params["contract"],
        "build": {
            "directory": str(build),
            "git_commit": manifest["git_commit"],
            "tree_dirty": manifest["tree_dirty"],
            "runtime_seconds": manifest["runtime_seconds"],
            "peak_rss_bytes": manifest["peak_rss_bytes"],
            "daily_rows": manifest["daily_rows"],
            "outputs_sha256": manifest["outputs_sha256"],
            "parameters_sha256": manifest["parameters_sha256"],
            "versions": manifest["versions"],
        },
        "model_ids": params["model_ids"],
        "arms": params["arms"],
        "parents": {
            p: {
                k: v[k]
                for k in (
                    "in_sample_parent",
                    "training_rows",
                    "home_per_100",
                    "rookie_mean",
                    "ridge_alpha",
                    "ridge_alpha_at_grid_edge",
                    "training_weight_retired_share",
                )
                if k in v
            }
            for p, v in params["parents"].items()
        },
        "lambdas": {
            arm: sorted(
                {
                    (
                        tuple(v["window"]),
                        round(v["lambda_o"], 1),
                        round(v["lambda_d"], 1),
                        v["converged"],
                    )
                    for v in seasons.values()
                }
            )
            for arm, seasons in params["lambdas"].items()
        },
        "falsification": params["falsification"],
        "falsification_season": params.get("falsification_season"),
        "prior_spread_blended_ge_250_min": params.get("prior_spread"),
        "prior_spread_ge_250_min": spread,
        "year_to_year_ge_1000_min": stability,
        "prior_vs_update_ge_250_min": prior_share,
    }
    out.write_text(json.dumps(_clean(summary), indent=1, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
