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
from bil.models.tracking_shrinkage_score import _paired

BLOCKS = {
    "neutral": ["neutral_site"],
    "schedule": [
        "rest_days",
        "three_in_four",
        "four_in_six",
        "travel_miles",
        "timezone_change_hours",
        "trip_game",
        "denver_or_salt_lake",
    ],
    "team_strength": ["win_pct"],
    "playoff_race": [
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
        home[["b2b", *BLOCKS["schedule"], *BLOCKS["team_strength"], *BLOCKS["playoff_race"]]]
        - away[["b2b", *BLOCKS["schedule"], *BLOCKS["team_strength"], *BLOCKS["playoff_race"]]]
    )
    # Altitude is a venue regime, not a home-away difference.
    stats["denver_or_salt_lake"] = home["denver_or_salt_lake"]
    stats[["neutral_site", "bubble", "covid_era"]] = home[["neutral_site", "bubble", "covid_era"]]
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
    scores, evaluated = {}, {}
    arms = {
        "baseline": [],
        **BLOCKS,
        "strength_and_race": BLOCKS["team_strength"] + BLOCKS["playoff_race"],
        "all": [n for group in BLOCKS.values() for n in group],
        "neutral_zero_hca": [],
    }
    for name, additional in arms.items():
        predictions, probabilities, outcomes, game_ids = [], [], [], []
        features = ["b2b", *additional]
        for year in (2019, 2020, 2021, 2022):
            fit = stats[stats.season < year]
            val = stats[stats.season == year]
            margin_model = make_pipeline(
                SimpleImputer(keep_empty_features=True), StandardScaler(), Ridge(alpha=30)
            )
            win_model = make_pipeline(
                SimpleImputer(keep_empty_features=True), StandardScaler(), LogisticRegression()
            )
            margin_model.fit(fit[features], fit.margin)
            win_model.fit(fit[features], fit.margin.gt(0))
            margin = margin_model.predict(val[features])
            probability = win_model.predict_proba(val[features])[:, 1]
            if name == "neutral_zero_hca":
                neutral = val.neutral_site.eq(1).to_numpy()
                # Prior-anchored zero home intercept. The B2B slope remains intact.
                ref = pd.DataFrame({"b2b": [0.0]})
                margin[neutral] -= margin_model.predict(ref)[0]
                logits = win_model.decision_function(val[features])[neutral]
                probability[neutral] = 1 / (
                    1 + np.exp(-(logits - win_model.decision_function(ref)[0]))
                )
            predictions.extend(margin)
            probabilities.extend(probability)
            outcomes.extend(val.margin)
            game_ids.extend(val.index)
        y, pred, prob = map(np.asarray, (outcomes, predictions, probabilities))
        evaluated[name] = ((pred - y) ** 2, -np.log(np.where(y > 0, prob, 1 - prob).clip(1e-12)))
        scores[name] = {
            "n": len(y),
            "rmse": float(root_mean_squared_error(y, pred)),
            "log_loss": float(log_loss(y > 0, prob)),
        }
    keys = np.asarray(game_ids, dtype=np.int64)
    for name, (squared, loss) in evaluated.items():
        if name == "baseline":
            continue
        reference = "team_strength" if name == "strength_and_race" else "baseline"
        sq_ref, loss_ref = evaluated[reference]
        scores[name]["reference"] = reference
        scores[name]["rmse_delta"] = _paired(squared, sq_ref, keys, rmse=True)
        scores[name]["log_loss_delta"] = _paired(loss, loss_ref, keys)
    # Restrict the late-season race subgroup to regular-season games.
    late = np.array([str(game).startswith("002") for game in game_ids]) & np.array(
        [day.month in (3, 4) for day in results.loc[game_ids, "game_date"]]
    )
    race, race_loss = evaluated["strength_and_race"]
    strength, strength_loss = evaluated["team_strength"]
    scores["late_strength_and_race"] = {
        "n": int(late.sum()),
        "reference": "team_strength",
        "rmse_delta": _paired(race[late], strength[late], keys[late], rmse=True),
        "log_loss_delta": _paired(race_loss[late], strength_loss[late], keys[late]),
    }
    neutral = stats.loc[game_ids, "neutral_site"].eq(1).to_numpy()
    zero_hca, zero_hca_loss = evaluated["neutral_zero_hca"]
    base, base_loss = evaluated["baseline"]
    scores["neutral_only_zero_hca"] = {
        "n": int(neutral.sum()),
        "reference": "baseline",
        "rmse_delta": _paired(zero_hca[neutral], base[neutral], keys[neutral], rmse=True),
        "log_loss_delta": _paired(zero_hca_loss[neutral], base_loss[neutral], keys[neutral]),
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
