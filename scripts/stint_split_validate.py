"""Check pinned split builds and compare realized-exposure RAPM before 2023."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
from rapm_lineup_exposure import RIDGES, fractional_rows
from threadpoolctl import threadpool_limits

from bil.data.pilot_check import check_build
from bil.data.stint_split import canonical_views
from bil.models.lebron.luck import _box_paths, _sha256, season_sources
from bil.models.rapm.multiseason import (
    TEMPORAL_BY_NAME,
    paired_delta,
    season_blocks,
    temporal_weights,
)
from bil.models.rapm.reference import RAPMDesign, _solve_rapm

DEVELOPMENT = (2019, 2020, 2021, 2022)


def load(data: Path, source, directory: Path):
    with duckdb.connect() as db:
        canonical_views(db, data, source)
        artifact = directory / source.label
        manifest = json.loads((artifact / "manifest.json").read_bytes())
        if manifest["pilot_manifest_sha256"] != source.pilot_manifest_sha256 or (
            manifest["row_manifest_sha256"] != source.row_manifest_sha256
        ):
            raise ValueError(f"{source.label}: split input pin mismatch")
        for name, digest in manifest["output_sha256"].items():
            path = artifact / f"{name}.parquet"
            if _sha256(path) != digest:
                raise ValueError(f"{path} differs from the built digest")
            db.read_parquet(str(path)).create_view(name)
        db.execute("""
            CREATE TEMP TABLE opportunities AS
            WITH scores AS (
                SELECT game_id, stream_revision, possession_seq, sum(points_delta) AS points
                FROM score_ledger WHERE possession_reason = 'control_possession' GROUP BY ALL
            )
            SELECT row_number() OVER (ORDER BY p.game_id,p.stream_revision,p.possession_seq)-1 AS id,
                   p.game_id, p.stream_revision, p.possession_seq,
                   cast(p.game_id AS BIGINT) AS game_key,
                   date_diff('day', DATE '0001-01-01', min(p.game_date))+1 AS day,
                   first(p.season_type) = 'playoffs' AS playoff,
                   m.game_id IS NOT NULL AS stable,
                   coalesce(first(s.points), 0)::DOUBLE * 100 AS y
            FROM possession_segment p
            LEFT JOIN scores s USING (game_id, stream_revision, possession_seq)
            LEFT JOIN model_row m USING (game_id, stream_revision, possession_seq)
            GROUP BY p.game_id, p.stream_revision, p.possession_seq, m.game_id;

            CREATE TEMP TABLE pieces AS
            SELECT o.id, p.possession_weight AS share,
                   CASE WHEN p.offense_team_id = g.home_team_id
                        THEN l.home_players ELSE l.away_players END AS offense,
                   CASE WHEN p.offense_team_id = g.home_team_id
                        THEN l.away_players ELSE l.home_players END AS defense
            FROM possession_segment p JOIN opportunities o USING
                (game_id, stream_revision, possession_seq)
            JOIN stint_ledger l USING (game_id, stream_revision, stint_seq)
            JOIN game_stream s ON (p.game_id, p.stream_revision) = (s.game_id, s.revision)
            JOIN game g ON (s.game_id, s.official_game_revision) = (g.game_id, g.revision)
            WHERE p.possession_weight > 0;
        """)
        if db.sql("""
            SELECT count(*) FROM model_row m LEFT JOIN opportunities o
            USING (game_id, stream_revision, possession_seq)
            WHERE o.y IS DISTINCT FROM m.model_points * 100.0
        """).fetchall()[0] != (0,):
            raise ValueError(f"{source.label}: frozen rows differ from reconstructed target")
        if db.sql("""
            SELECT count(*) FROM opportunities o JOIN pieces p USING (id)
            JOIN model_row m USING (game_id, stream_revision, possession_seq)
            WHERE list_sort(p.offense) IS DISTINCT FROM list_sort(m.offense_player_ids)
               OR list_sort(p.defense) IS DISTINCT FROM list_sort(m.defense_player_ids)
            """).fetchall()[0] != (0,):
            raise ValueError(f"{source.label}: frozen lineup differs from split lineup")
        row = db.sql("SELECT * FROM opportunities ORDER BY id").df()
        parts = db.sql("SELECT * FROM pieces ORDER BY id,offense,defense,share").df()
    return row, parts


def compare(data: Path, directory: Path) -> dict:
    rows, pieces, seasons = [], [], []
    offset = 0
    for source in season_sources():
        if source.year not in DEVELOPMENT:
            continue
        row, parts = load(data, source, directory)
        parts["id"] += offset
        rows.append(row)
        pieces.append(parts)
        seasons.append(np.full(len(row), source.year))
        offset += len(row)
    offense = np.vstack([np.stack(p["offense"]).astype(np.int64) for p in pieces])
    defense = np.vstack([np.stack(p["defense"]).astype(np.int64) for p in pieces])
    players = tuple(int(x) for x in np.unique(np.concatenate([offense.ravel(), defense.ravel()])))
    design = fractional_rows(
        players,
        np.concatenate([p["id"] for p in pieces]),
        np.concatenate([p["share"] for p in pieces]),
        offense,
        defense,
        offset,
    )
    y = np.concatenate([r["y"] for r in rows])
    game = np.concatenate([r["game_key"] for r in rows])
    stable = np.concatenate([r["stable"] for r in rows])
    calendar = SimpleNamespace(
        day=np.concatenate([r["day"] for r in rows]),
        season=np.concatenate(seasons),
        playoff=np.concatenate([r["playoff"] for r in rows]),
    )
    prediction = np.full((2, len(y)), np.nan)
    with threadpool_limits(limits=1):
        for season in (2021, 2022):
            for block in season_blocks(calendar, season):
                fit = temporal_weights(calendar.day, block.cutoff, TEMPORAL_BY_NAME["W2"]) > 0
                count_stable = int((fit & stable).sum())
                for arm, training in enumerate((fit & stable, fit)):
                    scale = training.sum() / count_stable
                    model = _solve_rapm(
                        RAPMDesign(players, design[training], y[training], np.ones(training.sum())),
                        RIDGES[0] * scale,
                        RIDGES[1] * scale,
                    )
                    coef = np.array(
                        [
                            model.intercept,
                            *(
                                arm[player]
                                for arm in (model.offense, model.defense)
                                for player in players
                            ),
                        ]
                    )
                    prediction[arm, block.scored] = design[block.scored] @ coef
    scored = np.isin(calendar.season, (2021, 2022))
    if not np.array_equal(np.isfinite(prediction).all(axis=0), scored):
        raise ValueError("Development coverage mismatch")
    results = {}
    for label, mask in (
        ("full", scored),
        ("stable", scored & stable),
        ("playoffs", scored & calendar.playoff),
    ):
        ref, candidate = prediction[:, mask]
        results[label] = {
            "n": int(mask.sum()),
            "baseline_mse": float(np.mean((ref - y[mask]) ** 2)),
            **paired_delta(y[mask], candidate, ref, {"game": game[mask]}),
        }
    return results


def accounting(data: Path) -> dict:
    results = {}
    for source in season_sources():
        pilot = data / "processed" / source.label / source.pilot_build
        manifest = json.loads((pilot / "manifest.json").read_bytes())
        snapshots = (data / "raw" / source.label).glob("*/snapshot.json")
        snapshot = next(p for p in snapshots if _sha256(p) == manifest["source_snapshot_sha256"])
        result = check_build(pilot, snapshot.parent, conditional=source.year == 2025)
        results[source.label] = result
        print(source.label, len(result), {k: v for k, v in result.items() if v}, flush=True)
    return results


def diagnostics(data: Path, directory: Path) -> dict:
    results = {}
    for source in season_sources():
        with duckdb.connect() as db:
            canonical_views(db, data, source)
            artifact = directory / source.label
            receipt = json.loads((artifact / "manifest.json").read_bytes())
            for name, digest in receipt["output_sha256"].items():
                path = artifact / f"{name}.parquet"
                if _sha256(path) != digest:
                    raise ValueError(f"{path} differs from the split manifest")
                db.read_parquet(str(path)).create_view(name)
            for output, original in (
                ("stint_ledger", "stint"),
                ("score_ledger", "score_allocation"),
            ):
                fields = ", ".join(db.table(original).columns)
                if db.sql(f"""
                    SELECT count(*) FROM (
                        (SELECT {fields} FROM {output} EXCEPT ALL SELECT * FROM {original})
                        UNION ALL
                        (SELECT * FROM {original} EXCEPT ALL SELECT {fields} FROM {output})
                    )
                """).fetchall()[0] != (0,):
                    raise ValueError(
                        f"{source.label}: {output} does not preserve the canonical ledger"
                    )
            player_box, team_box = _box_paths(data / "raw", source.year)
            db.read_parquet(str(player_box)).create_view("player_box")
            db.read_parquet(str(team_box)).create_view("team_box")
            attempts = db.sql("""
                WITH b AS (
                    SELECT sum(fta)::BIGINT AS fta, sum(fg3a)::BIGINT AS fg3a
                    FROM team_box b JOIN game_stream s
                    ON lpad(b.game_id::VARCHAR,10,'0')=s.game_id WHERE quality='accepted'
                )
                SELECT first(b.fta), count_if(a.shot_class LIKE 'ft%'), first(b.fg3a),
                       count_if(a.shot_class='fg3')
                FROM attempt_ledger a CROSS JOIN b
            """).fetchall()[0]
            full, stable, segments = db.sql("""
                SELECT count(DISTINCT (game_id,stream_revision,possession_seq)),
                       (SELECT count(*) FROM model_row), count(*) FROM possession_segment
            """).fetchall()[0]
            bias = db.sql("""
                WITH opportunity AS (
                    SELECT DISTINCT game_id,stream_revision,possession_seq,offense_team_id
                    FROM possession_segment
                ), shooters AS (
                    SELECT player_id::VARCHAR AS shooter_id,
                           sum(ftm)/nullif(sum(fta),0) AS ft, sum(fg3m)/nullif(sum(fg3a),0) AS fg3
                    FROM player_box WHERE left(lpad(game_id::VARCHAR,10,'0'),3) IN ('002','004','005')
                    GROUP BY 1
                ), league AS (
                    SELECT sum(ftm)/nullif(sum(fta),0) AS ft, sum(fg3m)/nullif(sum(fg3a),0) AS fg3
                    FROM team_box WHERE left(lpad(game_id::VARCHAR,10,'0'),3) IN ('002','004','005')
                ), rated AS (
                    SELECT a.game_id,a.stream_revision,
                           CASE WHEN a.points_delta > 0 THEN s.possession_seq
                                ELSE a.possession_seq END AS possession_seq,
                           a.team_id,
                           CASE a.shot_class WHEN 'fg3' THEN 3*coalesce(r.fg3,l.fg3)
                                ELSE coalesce(r.ft,l.ft) END - a.points_delta AS swing
                    FROM attempt_ledger a LEFT JOIN event_actor e
                        ON (a.game_id,a.stream_revision,a.seq)=(e.game_id,e.stream_revision,e.seq)
                        AND e.role='shooter'
                    LEFT JOIN score_ledger s
                        ON (a.game_id,a.stream_revision,a.seq,a.team_id)=
                           (s.game_id,s.stream_revision,s.seq,s.scoring_team_id)
                        AND s.possession_reason = 'control_possession'
                    LEFT JOIN shooters r ON r.shooter_id=e.player_id
                    CROSS JOIN league l
                    WHERE a.shot_class IN ('fg3','ft')
                ), swings AS (
                    SELECT p.*, m.game_id IS NOT NULL AS stable, coalesce(sum(r.swing),0) AS swing
                    FROM opportunity p LEFT JOIN model_row m
                      USING (game_id,stream_revision,possession_seq)
                    LEFT JOIN rated r ON (p.game_id,p.stream_revision,p.possession_seq,p.offense_team_id) =
                                        (r.game_id,r.stream_revision,r.possession_seq,r.team_id)
                    GROUP BY ALL
                )
                SELECT 100*avg(swing) FILTER (WHERE stable),100*avg(swing)
                FROM swings
            """).fetchall()[0]
            results[source.label] = {
                "full": full,
                "stable": stable,
                "segments": segments,
                "stable_denominator_inflation_pct": 100 * (full / stable - 1),
                "box_and_observed_fta_fg3a": attempts,
                "luck_shift_stable_and_full": bias,
                "attempt_coverage": receipt["counts"]["attempt_coverage"],
            }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--split", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accounting", action="store_true")
    parser.add_argument("--diagnostics", action="store_true")
    args = parser.parse_args()
    if args.accounting:
        result = accounting(args.data)
    elif args.diagnostics:
        result = diagnostics(args.data, args.split)
    else:
        result = compare(args.data, args.split)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
