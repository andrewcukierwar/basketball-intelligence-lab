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
    "shot_quality": ["shot_xfg", "lineup_xfg_for", "lineup_xfg_against", "rim_share"],
    "turnovers": ["live_to36", "dead_to36"],
    "possession_context": ["transition_share", "after_timeout_share"],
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
                    sum(xfg_sum)/nullif(sum(xfg_fga),0) AS shot_xfg,
                    36*sum(live_ball_turnovers)/nullif(sum(min),0) AS live_to36,
                    36*sum(dead_ball_turnovers)/nullif(sum(min),0) AS dead_to36
                FROM player_box_matched GROUP BY 1
            ), player_lineups AS (
                SELECT unnest(player_ids) AS player_id, sum(xfg_sum_for)/nullif(sum(xfg_fga_for),0)
                    AS lineup_xfg_for,
                    sum(xfg_sum_against)/nullif(sum(xfg_fga_against),0) AS lineup_xfg_against
                FROM lineup_game WHERE season_type = 'regular' AND observed_date < ? GROUP BY 1
            ), zones AS (
                SELECT player_id,
                    coalesce(sum(attempts) FILTER (WHERE zone = 'Restricted Area'), 0)::DOUBLE /
                    nullif(sum(attempts),0) AS rim_share
                FROM zone_player_game WHERE observed_date < ? GROUP BY 1
            ), exposure AS (
                SELECT unnest(l.player_ids) AS player_id,
                       coalesce(sum(p.possession_weight) FILTER (WHERE c.pace_context = 'transition'), 0) /
                           nullif(sum(p.possession_weight) FILTER (WHERE c.pace_context <> 'unknown'),0)
                           AS transition_share,
                       sum(p.possession_weight * c.after_timeout::INTEGER) /
                           nullif(sum(p.possession_weight) FILTER (WHERE c.after_timeout IS NOT NULL),0)
                           AS after_timeout_share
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
    for year in (2019, 2020, 2021, 2022):
        inputs, _ = features(data, features_dir, split, sources[year - 1])
        panels[year] = inputs.join(target(data, sources[year]), how="inner")
    extra = [name for cols in FAMILIES.values() for name in cols]
    arms = {"box": [], "all": extra, **FAMILIES}
    results = {}
    for response in ("offense", "defense"):
        outcomes, clusters = [], []
        predictions: dict[str, list] = {arm: [] for arm in arms}
        for year in (2021, 2022):
            train = pd.concat([panel for y, panel in panels.items() if y < year])
            score = panels[year]
            for arm, additional in arms.items():
                names = [*FEATURE_CODES, *additional]
                model = make_pipeline(
                    SimpleImputer(keep_empty_features=True), StandardScaler(), Ridge(alpha=100)
                )
                model.fit(train[names], train[response])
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
