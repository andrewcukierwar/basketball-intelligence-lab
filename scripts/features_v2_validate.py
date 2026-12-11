"""Reconcile feature snapshots and screen next-season RAPM lift on pre-2023 folds."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.model_selection import GridSearchCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from bil.data.stint_split import canonical_views
from bil.features.box import FEATURE_CODES, Accumulator, Appearance
from bil.models.lebron.luck import _box_paths, _sha256, season_sources
from bil.models.rapm.multiseason import build_matrix, paired_delta
from bil.models.rapm.reference import RAPMDesign, _solve_rapm

FAMILIES = {
    "fouls": ["fd36", "shooting_fd36", "nonshooting_fd36"],
    "foul_subtypes": [
        "offensive_fd36",
        "flagrant_fd36",
        "take_fd36",
        "off_ball_fd36",
        "rim_contest_fd36",
    ],
    "shot_quality": ["shot_xpts", "lineup_xpts_for", "lineup_xpts_against"],
    "zones": ["rim_share", "corner_three_share", "above_break_three_share", "midrange_share"],
    "turnovers": ["live_to36", "dead_to36"],
    "possession_context": [
        "transition_share",
        "after_timeout_share",
        "after_make_share",
        "after_miss_share",
        "after_live_turnover_share",
    ],
}


def verified_features(db, directory):
    receipt = json.loads((directory / "manifest.json").read_bytes())
    for name, item in receipt["outputs"].items():
        path = directory / f"{name}.parquet"
        if _sha256(path) != item["sha256"]:
            raise ValueError(f"{path} differs from the snapshot digest")
        db.read_parquet(str(path)).create_view(name)
    return receipt


def features(data, features_dir, split, source):
    with duckdb.connect() as db:
        receipt = verified_features(db, features_dir / source.label)
        path, _ = _box_paths(data / "raw", source.year)
        db.read_parquet(str(path)).create_view("box")
        cutoff = date(source.year + 1, 7, 1)
        df = db.execute(
            """
            SELECT b.* EXCLUDE (player_id, game_id, team_id, opp_team_id, game_date), p.*
                EXCLUDE (fga, game_date),
                cast(b.opp_team_id AS VARCHAR) AS opp_team_id,
                p.game_date
            FROM player_game p JOIN box b ON p.game_id = lpad(b.game_id::VARCHAR, 10, '0')
                AND p.player_id = b.player_id::VARCHAR AND p.team_id = b.team_id::VARCHAR
            WHERE p.season_type = 'regular' AND p.observed_date < ?
        """,
            [cutoff],
        ).df()
        accumulators: dict[str, Accumulator] = defaultdict(Accumulator)
        for row in df.to_dict("records"):
            clean = {k: None if pd.isna(v) else v for k, v in row.items()}
            accumulators[row["player_id"]].add(Appearance.from_record(clean))
        box_rates = pd.DataFrame.from_dict(
            {
                player: {name: val.value for name, val in acc.values().items()}
                for player, acc in accumulators.items()
            },
            orient="index",
        )
        split_path = split / source.label / "possession_segment.parquet"
        manifest = json.loads((split_path.parent / "manifest.json").read_bytes())
        if _sha256(split_path) != manifest["output_sha256"]["possession_segment"]:
            raise ValueError(f"{split_path} differs from its split manifest")
        db.read_parquet(str(split_path)).create_view("segments")
        db.register("player_box_matched", df)
        extra = (
            db.execute(
                """
            WITH player_stats AS (
                SELECT player_id,
                    36*sum(fouls_drawn_matched)/nullif(sum(min) FILTER
                        (WHERE fouls_drawn_matched IS NOT NULL),0) AS fd36,
                    36*sum(shooting_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE shooting_fouls_drawn IS NOT NULL),0) AS shooting_fd36,
                    36*sum(nonshooting_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE nonshooting_fouls_drawn IS NOT NULL),0) AS nonshooting_fd36,
                    sum(xpts_sum)/nullif(sum(xfg_fga),0) AS shot_xpts,
                    sum(xfg_sum)/nullif(sum(xfg_fga),0) AS shot_xfg,
                    36*sum(offensive_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE offensive_fouls_drawn IS NOT NULL),0) AS offensive_fd36,
                    36*sum(flagrant_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE flagrant_fouls_drawn IS NOT NULL),0) AS flagrant_fd36,
                    36*sum(take_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE take_fouls_drawn IS NOT NULL),0) AS take_fd36,
                    36*sum(off_ball_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE off_ball_fouls_drawn IS NOT NULL),0) AS off_ball_fd36,
                    36*sum(rim_contest_fouls_drawn)/nullif(sum(min) FILTER
                        (WHERE rim_contest_fouls_drawn IS NOT NULL),0) AS rim_contest_fd36,
                    36*sum(live_ball_turnovers)/nullif(sum(min),0) AS live_to36,
                    36*sum(dead_ball_turnovers)/nullif(sum(min),0) AS dead_to36
                FROM player_box_matched GROUP BY 1
            ), player_lineups AS (
                SELECT unnest(player_ids) AS player_id, sum(xfg_sum_for)/nullif(sum(xfg_fga_for),0)
                    AS lineup_xfg_for,
                    sum(xfg_sum_against)/nullif(sum(xfg_fga_against),0) AS lineup_xfg_against,
                    sum(xpts_sum_for)/nullif(sum(xfg_fga_for),0) AS lineup_xpts_for,
                    sum(xpts_sum_against)/nullif(sum(xfg_fga_against),0) AS lineup_xpts_against
                FROM lineup_game WHERE season_type = 'regular' AND observed_date < ? GROUP BY 1
            ), zones AS (
                SELECT player_id,
                    coalesce(sum(attempts) FILTER (WHERE zone = 'Restricted Area'), 0)::DOUBLE /
                    nullif(sum(attempts),0) AS rim_share,
                    coalesce(sum(attempts) FILTER (WHERE zone LIKE '%Corner 3'),0)::DOUBLE /
                        nullif(sum(attempts),0) AS corner_three_share,
                    coalesce(sum(attempts) FILTER (WHERE zone = 'Above the Break 3'),0)::DOUBLE /
                        nullif(sum(attempts),0) AS above_break_three_share,
                    coalesce(sum(attempts) FILTER (WHERE zone = 'Mid-Range'),0)::DOUBLE /
                        nullif(sum(attempts),0) AS midrange_share
                FROM zone_player_game WHERE observed_date < ? GROUP BY 1
            ), exposure AS (
                SELECT unnest(l.player_ids) AS player_id,
                       coalesce(sum(p.possession_weight) FILTER (WHERE c.pace_context = 'transition'), 0) /
                           nullif(sum(p.possession_weight) FILTER (WHERE c.pace_context <> 'unknown'),0)
                           AS transition_share,
                       sum(p.possession_weight * c.after_timeout::INTEGER) /
                           nullif(sum(p.possession_weight) FILTER (WHERE c.after_timeout IS NOT NULL),0)
                           AS after_timeout_share,
                       coalesce(sum(p.possession_weight) FILTER
                           (WHERE c.possession_origin = 'after_make'), 0) /
                           nullif(sum(p.possession_weight) FILTER
                           (WHERE c.possession_origin <> 'unknown'),0) AS after_make_share,
                       coalesce(sum(p.possession_weight) FILTER
                           (WHERE c.possession_origin = 'after_miss'), 0) /
                           nullif(sum(p.possession_weight) FILTER
                           (WHERE c.possession_origin <> 'unknown'),0) AS after_miss_share,
                       coalesce(sum(p.possession_weight) FILTER
                           (WHERE c.possession_origin = 'after_turnover_live_ball'), 0) /
                           nullif(sum(p.possession_weight) FILTER
                           (WHERE c.possession_origin <> 'unknown'),0) AS after_live_turnover_share
                FROM segments p JOIN possession_context c USING (game_id,stream_revision,possession_seq)
                JOIN lineup_game l ON p.game_id=l.game_id AND p.stream_revision=l.stream_revision
                    AND l.lineup_id IN (p.home_lineup_id,p.away_lineup_id)
                    AND l.team_id=p.offense_team_id
                WHERE c.season_type='regular' AND c.observed_date < ? GROUP BY 1
            )
            SELECT * FROM player_stats LEFT JOIN player_lineups USING (player_id)
            LEFT JOIN zones USING (player_id) LEFT JOIN exposure USING (player_id)
        """,
                [cutoff, cutoff, cutoff],
            )
            .df()
            .set_index("player_id")
        )
        return box_rates.join(extra), receipt


def target(data, source):
    with duckdb.connect() as db:
        canonical_views(db, data, source)
        row = db.sql("""
            SELECT * FROM model_row WHERE season_type = 'regular'
            ORDER BY game_id,stream_revision,possession_seq
        """).df()
    offense = np.stack(row["offense_player_ids"]).astype(np.int64)
    defense = np.stack(row["defense_player_ids"]).astype(np.int64)
    design = build_matrix(offense, defense)
    with threadpool_limits(limits=1):
        fit = _solve_rapm(
            RAPMDesign(
                design.player_ids,
                design.matrix,
                row["model_points"].to_numpy(dtype=float) * 100,
                np.ones(len(row)),
            ),
            4000,
            8000,
        )
    exposure = np.asarray(abs(design.matrix[:, 1:]).sum(axis=0)).ravel()
    return (
        pd.DataFrame(
            {
                "offense": fit.offense,
                "defense": fit.defense,
                "supported": dict(
                    zip(
                        design.player_ids,
                        (exposure[: len(design.player_ids)] >= 500)
                        & (exposure[len(design.player_ids) :] >= 500),
                        strict=True,
                    )
                ),
            }
        )
        .rename(index=str)
        .query("supported")
        .drop(columns="supported")
    )


def compare(data, features_dir, split):
    sources = {source.year: source for source in season_sources()}
    panels = {}
    for year in sorted(y for y in sources if y <= 2022 and y - 1 in sources):
        inputs, _ = features(data, features_dir, split, sources[year - 1])
        panels[year] = inputs.join(target(data, sources[year]), how="inner").assign(panel_year=year)
    extra = [name for cols in FAMILIES.values() for name in cols]
    arms = {
        "box": [],
        "all": extra,
        **FAMILIES,
        "make_probability_only": ["shot_xfg", "lineup_xfg_for", "lineup_xfg_against"],
    }
    results = {"training_rows": {}, "training_years": {}, "ridge_alpha": {}}
    for response in ("offense", "defense"):
        outcomes, clusters = [], []
        predictions: dict[str, list] = {arm: [] for arm in arms}
        for year in (2021, 2022):
            train = pd.concat([panel for y, panel in panels.items() if y < year])
            score = panels[year]
            years = train["panel_year"].to_numpy()
            folds = [
                (np.flatnonzero(years < inner), np.flatnonzero(years == inner))
                for inner in sorted(set(years))[2:]
            ]
            results["training_rows"][year] = len(train)
            results["training_years"][year] = sorted(set(map(int, years)))
            for arm, additional in arms.items():
                names = [*FEATURE_CODES, *additional]
                pipeline = make_pipeline(
                    SimpleImputer(keep_empty_features=True), StandardScaler(), Ridge()
                )
                model = GridSearchCV(
                    pipeline,
                    {"ridge__alpha": [10, 30, 100, 300, 1000]},
                    cv=folds,
                    scoring="neg_mean_squared_error",
                )
                model.fit(train[names], train[response])
                results["ridge_alpha"][f"{response}/{year}/{arm}"] = model.best_params_[
                    "ridge__alpha"
                ]
                predictions[arm].append(model.predict(score[names]))
            outcomes.append(score[response])
            clusters.extend(score.index.astype(int))
        y = np.concatenate(outcomes)
        baseline = np.concatenate(predictions["box"])
        results[response] = {
            "n": len(y),
            "baseline_mse": float(np.mean((baseline - y) ** 2)),
            **{
                arm: paired_delta(
                    y, np.concatenate(estimate), baseline, {"player": np.array(clusters)}
                )
                for arm, estimate in predictions.items()
                if arm != "box"
            },
        }
    return results


def coverage(data, features_dir):
    results = {}
    for source in season_sources():
        with duckdb.connect() as db:
            receipt = verified_features(db, features_dir / source.label)
            pbox, _ = _box_paths(data / "raw", source.year)
            box = db.read_parquet(str(pbox))
            if "pfd" not in box.columns:
                results[source.label] = {"pfd": "absent", **receipt}
                continue
            box.create_view("box")
            results[source.label] = {
                **receipt,
                "action_type_drift": db.sql("""
                    SELECT season_type, count_if(lower(action_type) LIKE '%pull%up%'),
                           count_if(lower(action_type) LIKE '%cutting%'),
                           count_if(shot_class='team_heave')
                    FROM shot GROUP BY 1 ORDER BY 1
                """).fetchall(),
                "foul_types": db.sql("""
                    SELECT foul_type,count(*),count(drawn_player_id),count_if(rim_contest_linked)
                    FROM foul GROUP BY 1 ORDER BY 1
                """).fetchall(),
                "box_pfd_completeness": db.sql("""
                    WITH totals AS (
                        SELECT p.game_id,sum(b.pfd) AS drawn,sum(b.pf) AS committed
                        FROM player_game p JOIN box b ON p.game_id=lpad(b.game_id::VARCHAR,10,'0')
                            AND p.player_id=b.player_id::VARCHAR AND p.team_id=b.team_id::VARCHAR
                        GROUP BY 1
                    )
                    SELECT count(*),sum(drawn)::BIGINT,sum(committed)::BIGINT,
                           count_if(committed > 0 AND coalesce(drawn,0)=0)
                    FROM totals
                """).fetchall()[0],
                "box_matches": db.sql("""
                    SELECT p.season_type, count(*), count(b.pfd), coalesce(sum(b.pfd),0)::BIGINT,
                           sum(p.fouls_drawn_matched),
                           count_if(b.pfd IS NOT NULL AND b.pfd=p.fouls_drawn_matched),
                           sum(b.fga)::BIGINT, sum(p.fga), sum(p.mapped_fga)
                    FROM player_game p JOIN box b ON p.game_id=lpad(b.game_id::VARCHAR,10,'0')
                        AND p.player_id=b.player_id::VARCHAR AND p.team_id=b.team_id::VARCHAR
                    GROUP BY 1 ORDER BY 1
                """).fetchall(),
            }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--features", type=Path, required=True)
    parser.add_argument("--split", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--coverage", action="store_true")
    args = parser.parse_args()
    result = (
        coverage(args.data, args.features)
        if args.coverage
        else compare(args.data, args.features, args.split)
    )
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
