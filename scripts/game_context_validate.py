"""Measure pre-2023 incremental value of the game-context ledger."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import log_loss, root_mean_squared_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from bil.data.game_context import schedules
from bil.data.mirror_capture import sha256_path
from bil.features.lagged_tracking import checked_asset, checked_assets

BLOCKS = {
    "regime": ["neutral_site", "bubble", "covid_era"],
    "schedule": [
        "rest_days",
        "three_in_four",
        "four_in_six",
        "travel_miles",
        "timezone_change_hours",
        "trip_game",
        "denver_or_salt_lake",
    ],
    "standings": [
        "win_pct",
        "conference_seed",
        "games_back_cutoff",
        "lottery_record_rank",
        "eliminated_by_wins_bound",
    ],
}


def terminal_standings(raw, games):
    """Reconcile final records for auditing, separate from the day-causal forecasts."""
    assets = checked_assets(raw, ("nba_stats_leaguedash",))
    counts = defaultdict(lambda: [0, 0])
    for game in games:
        home, away = game["home_pts"], game["away_pts"]
        if not game["game_id"].startswith("002") or home is None or away is None or home == away:
            continue
        counts[game["season"], game["home_team_id"]][int(home < away)] += 1
        counts[game["season"], game["away_team_id"]][int(away < home)] += 1
    results = {}
    for name in sorted(n for n in assets if n.startswith("standings_")):
        year = int(name[-12:-8]) - 1
        if year >= 2026:
            continue
        table = duckdb.read_parquet(str(checked_asset(raw, assets, name)))
        rows = table.query(
            "s",
            """
            SELECT DISTINCT team_id, wins, losses FROM s
            WHERE lower(season_type)='regular season' ORDER BY team_id
        """,
        ).fetchall()
        results[year] = {
            "teams": len(rows),
            "mismatches": {
                team: {"schedule": counts.get((year, team)), "release": [wins, losses]}
                for team, wins, losses in rows
                if counts.get((year, team)) != [wins, losses]
            },
        }
    return results


def run(raw, ledger_dir):
    manifest = json.loads((ledger_dir / "manifest.json").read_bytes())
    file = ledger_dir / "game_context.parquet"
    if sha256_path(file) != manifest["output_sha256"]:
        raise ValueError("Game-context output hash mismatch")
    games, pins = schedules(raw)
    if pins != manifest["input_sha256"]:
        raise ValueError("Game-context source pins have changed")
    results = pd.DataFrame(games).dropna(subset=["home_pts", "away_pts"]).set_index("game_id")
    ledger = duckdb.read_parquet(str(file)).df()
    for name in ("b2b", *(x for cols in BLOCKS.values() for x in cols)):
        ledger[name] = ledger[name].astype(float)
    home = ledger[ledger.designated_home].set_index("game_id")
    away = ledger[~ledger.designated_home].set_index("game_id")
    stats = (
        home[["b2b", *BLOCKS["schedule"], *BLOCKS["standings"]]]
        - away[["b2b", *BLOCKS["schedule"], *BLOCKS["standings"]]]
    )
    # Altitude is a venue regime, not a home-away difference.
    stats["denver_or_salt_lake"] = home["denver_or_salt_lake"]
    stats[BLOCKS["regime"]] = home[BLOCKS["regime"]]
    stats["margin"] = results["home_pts"] - results["away_pts"]
    stats["season"] = results["season"]
    stats = stats[stats["margin"].notna()]
    summaries = {}
    dev = stats[stats.season < 2023]
    regimes = {
        "ordinary": dev.neutral_site.eq(0) & dev.covid_era.eq(0),
        "bubble": dev.bubble.eq(1),
        "other_neutral": dev.neutral_site.eq(1) & dev.bubble.eq(0),
        "covid_zero_reported": dev.covid_era.eq(1)
        & home["postgame_empty_reported"].eq(True).reindex(dev.index),
        "covid_positive_reported": dev.covid_era.eq(1)
        & home["postgame_empty_reported"].eq(False).reindex(dev.index),
    }
    for label, mask in regimes.items():
        m = dev.loc[mask, "margin"]
        summaries[label] = {
            "n": len(m),
            "margin": float(m.mean()) if len(m) else None,
            "se": float(m.std() / np.sqrt(len(m))) if len(m) > 1 else None,
        }
    scores = {}
    arms = {"baseline": [], **BLOCKS, "all": [n for group in BLOCKS.values() for n in group]}
    for name, additional in arms.items():
        predictions, probabilities, outcomes = [], [], []
        features = ["b2b", *additional]
        for y in (2019, 2020, 2021, 2022):
            fit = stats[stats.season < y]
            val = stats[stats.season == y]
            margin_model = make_pipeline(
                SimpleImputer(keep_empty_features=True), StandardScaler(), Ridge(alpha=30)
            )
            win_model = make_pipeline(
                SimpleImputer(keep_empty_features=True), StandardScaler(), LogisticRegression()
            )
            margin_model.fit(fit[features], fit.margin)
            win_model.fit(fit[features], fit.margin.gt(0))
            predictions.extend(margin_model.predict(val[features]))
            probabilities.extend(win_model.predict_proba(val[features])[:, 1])
            outcomes.extend(val.margin)
        scores[name] = {
            "n": len(outcomes),
            "rmse": float(root_mean_squared_error(outcomes, predictions)),
            "log_loss": float(log_loss(np.array(outcomes) > 0, probabilities)),
        }
    return {
        "home_advantage": summaries,
        "incremental_models": scores,
        "terminal_standings": terminal_standings(raw, games),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--raw", type=Path, default=Path("data/raw/m12-sdv"))
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    with threadpool_limits(limits=1):
        results = run(a.raw, a.ledger)
    a.output.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
