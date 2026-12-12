"""Audit cited coaching appointments and exploratory game-level signal for #524."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from bil.data.game_context import load_coaches, schedules
from bil.data.mirror_capture import sha256_path
from bil.features.lagged_tracking import checked_asset, checked_assets
from bil.models.lebron.luck import _box_paths
from bil.models.tracking_shrinkage_score import _paired

YEARS = (2019, 2020, 2021, 2022)
BASE = ["b2b", "win_pct"]
COACH = ["log_tenure", "new_midseason_coach", "interim_coach", "offseason_coach_change"]


def _identity_claims(appointments):
    """Yield (team, coach, id, season) for every appointed and acting coach with an ID."""
    for team, intervals in appointments.items():
        for row in intervals:
            if not row.get("end_source"):
                raise ValueError(f"Missing last-date citation for {row['coach_name']}")
            # load_coaches has already paired each coach ID with an integer season year.
            if row["head_coach_id"] is not None:
                yield (
                    team,
                    row["coach_name"],
                    row["head_coach_id"],
                    row["identity_season_end_year"],
                )
            for acting in row.get("acting_coaches", {}).values():
                if acting["head_coach_id"] is not None:
                    yield (
                        team,
                        acting["coach_name"],
                        acting["head_coach_id"],
                        acting["identity_season_end_year"],
                    )


def verify_identities(appointments, identity_root):
    assets = checked_assets(identity_root, ("nba_stats_coaches",))
    pins = {}
    with duckdb.connect() as db:
        for team, coach, coach_id, year in _identity_claims(appointments):
            name = f"coaches_{year}.parquet"
            if name not in pins:
                pins[name] = checked_asset(identity_root, assets, name)
            found = db.execute(
                """SELECT count(*) FROM read_parquet(?)
                WHERE team_id = ? AND coach_id = ? AND coach_name = ?""",
                [str(pins[name]), team, int(coach_id), coach],
            ).fetchone()
            if not found or not found[0]:
                raise ValueError(f"Unverified coach identity for {coach} and {team}")
    return {name: sha256_path(path) for name, path in pins.items()}


def margin_replay(ledger, scores):
    """Compare both heads on the same games with evidence on both coaches."""
    # Appointed coaches with an ID; acting stand-ins have no tenure and are left out.
    known = ledger[ledger.head_coach_id.notna() & ledger.coach_tenure_days.notna()].copy()
    known["log_tenure"] = np.log1p(known.coach_tenure_days.astype(float))
    known["new_midseason_coach"] = known.midseason_coaching_change & known.coach_tenure_days.le(30)
    fields = [*BASE, *COACH]
    home = known[known.designated_home].set_index("game_id")[fields].astype(float)
    away = known[~known.designated_home].set_index("game_id")[fields].astype(float)
    model_data = (home - away).dropna().join(scores[["season", "margin"]], how="inner")
    fits, folds = [], {}
    for year in YEARS:
        train = model_data[model_data.season.lt(year)]
        test = model_data[model_data.season.eq(year)]
        support = [name for name in COACH if train[name].nunique() > 1]
        folds[year] = {"train_games": len(train), "test_games": len(test), "terms": support}
        if test.empty or not support or train.margin.gt(0).nunique() != 2:
            continue
        actual = test.margin.to_numpy()
        errors = pd.DataFrame(index=test.index)
        for arm, columns in (("base", BASE), ("coach", [*BASE, *support])):
            margin = make_pipeline(StandardScaler(), Ridge(alpha=30)).fit(
                train[columns], train.margin
            )
            win = make_pipeline(StandardScaler(), LogisticRegression()).fit(
                train[columns], train.margin.gt(0)
            )
            errors[f"{arm}_sq"] = (margin.predict(test[columns]) - actual) ** 2
            prob = win.predict_proba(test[columns])[:, 1]
            errors[f"{arm}_ll"] = -np.log(np.where(actual > 0, prob, 1 - prob).clip(1e-12))
        fits.append(errors)
    if not fits:
        return {"folds": folds, "n": 0, "status": "insufficient_chronological_support"}
    errors = pd.concat(fits)
    ids = errors.index.to_numpy()
    return {
        "folds": folds,
        "n": len(errors),
        "rmse_delta": _paired(
            errors.coach_sq.to_numpy(), errors.base_sq.to_numpy(), ids, rmse=True
        ),
        "log_loss_delta": _paired(errors.coach_ll.to_numpy(), errors.base_ll.to_numpy(), ids),
    }


def window_delta(before, after, field):
    rng = np.random.default_rng(524)
    a, b = before[field].to_numpy(), after[field].to_numpy()
    resampled = b[rng.integers(0, len(b), (2000, len(b)))].mean(axis=1)
    resampled -= a[rng.integers(0, len(a), (2000, len(a)))].mean(axis=1)
    return {
        "delta": float(b.mean() - a.mean()),
        "ci95_game": np.percentile(resampled, [2.5, 97.5]).tolist(),
    }


def style_windows(raw, ledger):
    """Describe 10-game windows with documented coach identity on both sides of a change."""
    results = []
    for year in (2018, *YEARS):
        team_box = _box_paths(raw.parent, year)[1]
        with duckdb.connect() as db:
            style = db.execute(
                """SELECT lpad(game_id::VARCHAR,10,'0') AS game_id, team_id::BIGINT AS team_id,
                         pace::DOUBLE AS pace, 100*fg3a/nullif(fga,0) AS three_share
                   FROM read_parquet(?) WHERE left(lpad(game_id::VARCHAR,10,'0'),3)='002'""",
                [str(team_box)],
            ).df()
        team_games = ledger[ledger.season.eq(year) & ledger.game_id.str.startswith("002")].merge(
            style, on=["game_id", "team_id"], how="left", validate="one_to_one"
        )
        for team, group in team_games.groupby("team_id"):
            rows = group.sort_values(["game_date", "game_id"]).reset_index(drop=True)
            for index in rows.index[rows.midseason_coaching_change.eq(True)]:
                if index < 10 or index + 10 > len(rows):
                    continue
                before, after = rows.iloc[index - 10 : index], rows.iloc[index : index + 10]
                old, new = before.head_coach_id.iloc[-1], after.head_coach_id.iloc[0]
                if (
                    pd.isna(old)
                    or pd.isna(new)
                    or old == new
                    or not before.head_coach_id.eq(old).all()
                    or not after.head_coach_id.eq(new).all()
                    or before[["pace", "three_share"]].isna().any().any()
                    or after[["pace", "three_share"]].isna().any().any()
                ):
                    continue
                results.append(
                    {
                        "team_id": int(team),
                        "season": year,
                        "first_scored_game": after.game_id.iloc[0],
                        "from_coach": old,
                        "to_coach": new,
                        "games_per_window": 10,
                        **{
                            name: window_delta(before, after, name)
                            for name in ("pace", "three_share")
                        },
                    }
                )
    return results


def run(raw, ledger_path, coach_file, identity_root):
    manifest = json.loads((ledger_path / "manifest.json").read_bytes())
    file = ledger_path / "game_context.parquet"
    if sha256_path(file) != manifest["output_sha256"] or (
        sha256_path(coach_file) != manifest["coach_sha256"]
    ):
        raise ValueError("Coach or context ledger hash mismatch")
    identities = verify_identities(load_coaches(coach_file), identity_root)
    games, pins = schedules(raw)
    if pins != manifest["input_sha256"]:
        raise ValueError("Game-context source pins have changed")
    scores = pd.DataFrame(games).dropna(subset=["home_pts", "away_pts"]).set_index("game_id")
    scores["margin"] = scores.home_pts - scores.away_pts
    ledger = duckdb.read_parquet(str(file)).df()
    scope = ledger[ledger.season.ge(2004) & ledger.game_id.str.startswith(("002", "004"))].copy()
    scope["documented"] = scope.coach_role.notna()
    scope["with_id"] = scope.head_coach_id.notna()
    scope["acting"] = scope.coach_role.eq("acting")
    scope["night"] = scope.game_night_coach_role.notna()
    scope["night_named"] = scope.game_night_coach_name.notna()
    scope["night_with_id"] = scope.game_night_coach_id.notna()
    counts = scope.groupby("season").agg(
        team_games=("documented", "size"),
        appointments=("documented", "sum"),
        game_night=("night", "sum"),
    )
    historical = scope[scope.season.le(2025)]
    return {
        "appointment_sha256": manifest["coach_sha256"],
        "identity_sha256": identities,
        "coverage": {
            "historical_team_games": len(historical),
            "historical_appointments": int(historical.documented.sum()),
            "historical_appointments_with_id": int(historical.with_id.sum()),
            "historical_pregame_acting": int(historical.acting.sum()),
            "historical_game_night": int(historical.night.sum()),
            "historical_game_night_named": int(historical.night_named.sum()),
            "historical_game_night_with_id": int(historical.night_with_id.sum()),
            "seasons": counts.reset_index().to_dict("records"),
        },
        "predictive": margin_replay(ledger, scores),
        "style_windows": style_windows(raw, ledger),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw/m12-sdv"))
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--coaches", type=Path, required=True)
    parser.add_argument("--coach-identity", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        evidence = run(args.raw, args.ledger, args.coaches, args.coach_identity)
    args.output.write_text(json.dumps(evidence, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
