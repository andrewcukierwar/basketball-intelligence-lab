"""Pre-2023 ablations for the lagged tracking and Draft Combine priors."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from features_v2_validate import target
from sklearn.impute import SimpleImputer
from sklearn.linear_model import RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from bil.data.draft_history import load_draft_history
from bil.data.mirror_capture import sha256_path
from bil.features.box import FEATURE_CODES, Accumulator, Appearance
from bil.features.lagged_tracking import (
    ANTHRO,
    VERSION,
    combine_as_of,
    season_opener,
    season_standardize,
)
from bil.models.lebron.luck import _box_paths, season_sources
from bil.models.rapm.multiseason import paired_delta

FAMILIES = {
    "off_tracking": [
        "drives_36",
        "passes_36",
        "potential_ast_36",
        "touches_36",
        "time_per_touch",
        "catch_fga_36",
        "catch_fg_pct",
        "pullup_fga_36",
        "pullup_fg_pct",
    ],
    "rim_hustle": ["rim_fga_36", "rim_fg_pct", "contests_36", "deflections_36", "charges_36"],
    "touch_location": ["elbow_touches_36", "paint_touches_36", "post_touches_36", "tracking_efg"],
    "misc_scoring_usage": [
        "fast_break_pts_36",
        "points_off_tov_36",
        "unassisted_fg_share",
        "three_attempt_share",
        "usage_share",
        "team_assist_share",
    ],
    "bio": ["bio_age", "bio_height", "bio_weight"],
    "playoff_hustle": ["playoff_deflections_36", "playoff_contests_36", "playoff_boxouts_36"],
    "hustle_detail": ["screens_36", "loose_balls_36", "boxouts_36"],
    "combine": list(ANTHRO) + ["ape_index"],
}
BASE = [*FEATURE_CODES, "draft_pick", "years_from_draft", "rookie"]


def inputs(data, tracking, year):
    box, _ = _box_paths(data / "raw", year - 1)
    prior_games = (
        duckdb.read_parquet(str(box))
        .filter("left(lpad(game_id::VARCHAR,10,'0'),3)='002' AND min>0")
        .df()
    )
    accum = defaultdict(Accumulator)
    for row in prior_games.to_dict("records"):
        accum[str(row["player_id"])].add(
            Appearance.from_record({k: None if pd.isna(v) else v for k, v in row.items()})
        )
    frame = pd.DataFrame.from_dict(
        {p: {n: v.value for n, v in acc.values().items()} for p, acc in accum.items()},
        orient="index",
    )
    metrics = duckdb.read_parquet(str(tracking / f"lagged_{year}.parquet")).df()
    if not metrics["source_season"].lt(year).all() or not metrics["target_season"].eq(year).all():
        raise ValueError("Lagged prior provenance mismatch")
    metrics = metrics.set_index(metrics.pop("player_id").astype(str)).drop(
        columns=["source_season", "target_season"]
    )
    history = duckdb.read_parquet(str(tracking / "combine.parquet")).df()
    history["known_as_of"] = pd.to_datetime(history["known_as_of"]).dt.date
    cutoff = season_opener(data / "raw", year)
    if (
        not isinstance(cutoff, date)
        or pd.to_datetime(prior_games["game_date"]).dt.date.max() >= cutoff
    ):
        raise ValueError("Prior box season overlaps the opening date")
    combine = combine_as_of(history, cutoff)[FAMILIES["combine"]]
    combine.index = combine.index.astype(str)
    draft = load_draft_history(data / "raw/nba-draft-2026-12-07")
    info = pd.DataFrame.from_dict(
        {
            p: {"draft_pick": r.overall_pick, "years_from_draft": year - r.draft_year}
            for p, r in draft.items()
            if r.known_as_of < cutoff
        },
        orient="index",
    )
    return frame.join([season_standardize(metrics), combine, info], how="outer")


def run(data, tracking, *, modern_only=False):
    receipt = json.loads((tracking / "manifest.json").read_bytes())
    if receipt["version"] != VERSION:
        raise ValueError("Unexpected lagged tracking contract")
    for name, digest in receipt["outputs"].items():
        if sha256_path(tracking / name) != digest:
            raise ValueError(f"{name}: versioned feature hash mismatch")
    sources = {s.year: s for s in season_sources()}
    panels = {}
    for y in (2014, 2015, 2016, 2018, 2019, 2020, 2021, 2022):
        f = inputs(data, tracking, y)
        truth = target(data, sources[y])
        f = truth.join(f, how="left")
        f["rookie"] = f["years_from_draft"].eq(0).astype(int)
        # For undrafted players, a missing immediate prior season is not proof of debut.
        panels[y] = f
    arms = {"baseline": [], **FAMILIES, "full": [n for group in FAMILIES.values() for n in group]}
    results = {}
    for response in ("offense", "defense"):
        pooled, rookie_predictions = [], []
        for year in (2020, 2021, 2022):
            fit = pd.concat(
                [f for y, f in panels.items() if y < year and (not modern_only or y >= 2018)]
            )
            score = panels[year].copy()
            for name, additional in arms.items():
                cols = BASE + additional
                model = make_pipeline(
                    SimpleImputer(keep_empty_features=True, add_indicator=True),
                    StandardScaler(),
                    RidgeCV(alphas=[10, 30, 100, 300, 1000]),
                )
                model.fit(
                    fit[cols].astype("Float64").to_numpy(dtype=float, na_value=np.nan),
                    fit[response],
                )
                score["prediction_" + name] = model.predict(
                    score[cols].astype("Float64").to_numpy(dtype=float, na_value=np.nan)
                )
            pooled.append(score)
            rookie_fit = fit[fit.rookie == 1]
            if modern_only and len(rookie_fit) < 20:
                continue
            rookies = score.loc[
                score.rookie == 1, [response, "draft_pick", *FAMILIES["combine"]]
            ].copy()
            for name, additional in (("baseline", []), ("combine", FAMILIES["combine"])):
                cols = ["draft_pick", *additional]
                model = make_pipeline(
                    SimpleImputer(keep_empty_features=True, add_indicator=True),
                    StandardScaler(),
                    RidgeCV(alphas=[10, 30, 100, 300]),
                )
                model.fit(
                    rookie_fit[cols].astype("Float64").to_numpy(dtype=float, na_value=np.nan),
                    rookie_fit[response],
                )
                rookies[f"prediction_{name}"] = model.predict(
                    rookies[cols].astype("Float64").to_numpy(dtype=float, na_value=np.nan)
                )
            rookie_predictions.append(rookies)
        table = pd.concat(pooled)
        for label, frame in (("all", table), ("draft_year_rookies", pd.concat(rookie_predictions))):
            y = frame[response].to_numpy()
            ref = frame["prediction_baseline"].to_numpy()
            results[f"{response}_{label}"] = {
                "n": len(y),
                "base_mse": float(np.mean((y - ref) ** 2)),
                **{
                    a: paired_delta(
                        y,
                        frame["prediction_" + a].to_numpy(),
                        ref,
                        {"player": frame.index.astype(int).to_numpy()},
                    )
                    for a in arms
                    if a != "baseline" and "prediction_" + a in frame
                },
            }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--tracking", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run(args.data, args.tracking)
        result["modern_training_sensitivity"] = run(args.data, args.tracking, modern_only=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
