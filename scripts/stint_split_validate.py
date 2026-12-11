"""Check pinned split builds and compare realized-exposure RAPM before 2023."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
from rapm_lineup_exposure import RIDGES, fractional_rows
from scipy.sparse import csr_matrix, hstack
from threadpoolctl import threadpool_limits

from bil.data.pilot_check import check_build
from bil.data.stint_split import canonical_views, continuous_box_paths, regular_season_sources
from bil.models.lebron.luck import X_3P, X_FT, _box_paths, _quote, _sha256, season_sources
from bil.models.rapm.multiseason import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    TEMPORAL_BY_NAME,
    paired_delta,
    season_blocks,
    temporal_weights,
)
from bil.models.rapm.reference import RAPMDesign, _solve_rapm

DEVELOPMENT = (2019, 2020, 2021, 2022)


def split_views(db, data, source, directory):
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
    return manifest


def load(data: Path, source, directory: Path, *, credited: bool = False):
    with duckdb.connect() as db:
        split_views(db, data, source, directory)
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
                   first(m.offense_player_ids) AS frozen_offense,
                   first(m.defense_player_ids) AS frozen_defense,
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
        if credited:
            db.execute("""
                CREATE OR REPLACE TEMP TABLE pieces AS
                WITH roster_points AS (
                    SELECT o.id, q.credited_stint_seq AS stint_seq, sum(q.points_delta) AS points
                    FROM score_ledger q JOIN opportunities o
                    USING (game_id,stream_revision,possession_seq)
                    WHERE q.possession_reason='control_possession' GROUP BY ALL
                ), ft AS (
                    SELECT o.id, CASE WHEN a.points_delta > 0 THEN q.credited_stint_seq
                                      ELSE a.stint_seq END AS stint_seq, count(*) AS fta
                    FROM attempt_ledger a
                    LEFT JOIN score_ledger q ON (a.game_id,a.stream_revision,a.seq,a.team_id)=
                        (q.game_id,q.stream_revision,q.seq,q.scoring_team_id)
                        AND q.possession_reason='control_possession'
                    JOIN possession p ON (a.game_id,a.stream_revision,
                        CASE WHEN a.points_delta > 0 THEN q.possession_seq ELSE a.possession_seq END)=
                        (p.game_id,p.stream_revision,p.possession_seq) AND a.team_id=p.offense_team_id
                    JOIN opportunities o ON (p.game_id,p.stream_revision,p.possession_seq)=
                        (o.game_id,o.stream_revision,o.possession_seq)
                    WHERE a.shot_class='ft' GROUP BY ALL
                ), clock AS (
                    SELECT o.id,p.stint_seq,p.offense_team_id,p.exposure_ms
                    FROM possession_segment p JOIN opportunities o
                    USING (game_id,stream_revision,possession_seq)
                ), keys AS (
                    SELECT id,stint_seq FROM clock UNION
                    SELECT id,stint_seq FROM roster_points UNION
                    SELECT id,stint_seq FROM ft
                ), segments AS (
                    SELECT k.id, k.stint_seq, coalesce(c.exposure_ms,0) AS ms,
                           coalesce(r.points,0)::DOUBLE AS points, coalesce(f.fta,0) AS fta,
                           CASE WHEN p.offense_team_id = g.home_team_id
                                THEN l.home_players ELSE l.away_players END AS offense,
                           CASE WHEN p.offense_team_id = g.home_team_id
                                THEN l.away_players ELSE l.home_players END AS defense
                    FROM keys k JOIN opportunities o USING (id)
                    JOIN possession p USING (game_id,stream_revision,possession_seq)
                    JOIN stint_ledger l ON (o.game_id,o.stream_revision,k.stint_seq)=
                                          (l.game_id,l.stream_revision,l.stint_seq)
                    JOIN game_stream s ON (o.game_id,o.stream_revision)=(s.game_id,s.revision)
                    JOIN game g ON (s.game_id,s.official_game_revision)=(g.game_id,g.revision)
                    LEFT JOIN clock c ON (k.id,k.stint_seq)=(c.id,c.stint_seq)
                    LEFT JOIN roster_points r ON (k.id,k.stint_seq)=(r.id,r.stint_seq)
                    LEFT JOIN ft f ON (k.id,k.stint_seq)=(f.id,f.stint_seq)
                )
                SELECT *, (ms+1000+4000*fta)::DOUBLE /
                         sum(ms+1000+4000*fta) OVER (PARTITION BY id) AS share
                FROM segments;
            """)
        row = db.sql("SELECT * FROM opportunities ORDER BY id").df()
        parts = db.sql("SELECT * FROM pieces ORDER BY id,offense,defense,share").df()
    return row, parts


def compare(data: Path, directory: Path) -> dict:
    rows, pieces, seasons = [], [], []
    offset = 0
    for source in season_sources():
        if source.year not in DEVELOPMENT:
            continue
        row, parts = load(data, source, directory, credited=True)
        parts["id"] += offset
        rows.append(row)
        pieces.append(parts)
        seasons.append(np.full(len(row), source.year))
        offset += len(row)
    offense = np.vstack([np.stack(p["offense"]).astype(np.int64) for p in pieces])
    defense = np.vstack([np.stack(p["defense"]).astype(np.int64) for p in pieces])
    players = tuple(int(x) for x in np.unique(np.concatenate([offense.ravel(), defense.ravel()])))
    parent = np.concatenate([p["id"] for p in pieces])
    share = np.concatenate([p["share"] for p in pieces])
    points = np.concatenate([p["points"] for p in pieces]) * 100
    pooled = fractional_rows(players, parent, share, offense, defense, offset)
    width = len(players)
    columns = np.hstack(
        [np.searchsorted(players, offense), width + np.searchsorted(players, defense)]
    )
    values = np.tile([1] * 5 + [-1] * 5, len(parent))
    segment = csr_matrix(
        (values, (np.repeat(np.arange(len(parent)), 10), columns.ravel())),
        shape=(len(parent), 2 * width),
    )
    segment = hstack([np.ones((len(parent), 1)), segment], format="csr")
    y = np.concatenate([r["y"] for r in rows])
    np.testing.assert_allclose(np.bincount(parent, weights=points, minlength=len(y)), y)
    game = np.concatenate([r["game_key"] for r in rows])
    stable = np.concatenate([r["stable"] for r in rows])
    baseline = fractional_rows(
        players,
        np.arange(stable.sum()),
        np.ones(stable.sum()),
        np.vstack([np.stack(r.loc[r.stable, "frozen_offense"]).astype(np.int64) for r in rows]),
        np.vstack([np.stack(r.loc[r.stable, "frozen_defense"]).astype(np.int64) for r in rows]),
        int(stable.sum()),
    )
    calendar = SimpleNamespace(
        day=np.concatenate([r["day"] for r in rows]),
        season=np.concatenate(seasons),
        playoff=np.concatenate([r["playoff"] for r in rows]),
    )
    group = 2 * stable.astype(int) + calendar.playoff.astype(int)
    prediction = np.full((3, len(y)), np.nan)
    with threadpool_limits(limits=1):
        for season in (2021, 2022):
            for block in season_blocks(calendar, season):
                fit = temporal_weights(calendar.day, block.cutoff, TEMPORAL_BY_NAME["W2"]) > 0
                league = np.array([y[fit & (group == g)].mean() for g in range(4)])
                residual = y - league[group]
                count_stable = int((fit & stable).sum())
                for arm, training in enumerate((fit & stable, fit, fit)):
                    scale = training.sum() / count_stable
                    if arm == 2:
                        use = training[parent]
                        matrix = segment[use]
                        label = (points / share - league[group[parent]])[use]
                        weight = share[use]
                    else:
                        matrix = baseline[training[stable]] if arm == 0 else pooled[training]
                        label = residual[training]
                        weight = np.ones(training.sum())
                    model = _solve_rapm(
                        RAPMDesign(players, matrix, label, weight),
                        RIDGES[0] * scale,
                        RIDGES[1] * scale,
                    )
                    coef = np.array(
                        [
                            0,
                            *(
                                effects[player]
                                for effects in (model.offense, model.defense)
                                for player in players
                            ),
                        ]
                    )
                    fitted = pooled @ coef
                    # Compare only player contrasts. Recenter each arm on the same prior,
                    # common all-possession disposition strata before testing.
                    centers = np.array([fitted[fit & (group == g)].mean() for g in range(4)])
                    scored = block.scored
                    prediction[arm, scored] = (
                        fitted[scored] - centers[group[scored]] + league[group[scored]]
                    )
    scored = np.isin(calendar.season, (2021, 2022))
    if not np.array_equal(np.isfinite(prediction).all(axis=0), scored):
        raise ValueError("Development coverage mismatch")
    results = {
        "segment_count": len(parent),
        "stopped_clock_ft_attempts": int(sum(p.loc[p.ms.eq(0), "fta"].sum() for p in pieces)),
    }
    for label, mask in (
        ("full", scored),
        ("stable", scored & stable),
        ("mixed", scored & ~stable),
        ("regular", scored & ~calendar.playoff),
        ("playoffs", scored & calendar.playoff),
    ):
        ref, pooled_arm, segment_arm = prediction[:, mask]
        results[label] = {
            "n": int(mask.sum()),
            "baseline_mse": float(np.mean((ref - y[mask]) ** 2)),
            "pooled": paired_delta(y[mask], pooled_arm, ref, {"game": game[mask]}),
            "segment": paired_delta(y[mask], segment_arm, ref, {"game": game[mask]}),
            "segment_vs_pooled": paired_delta(
                y[mask], segment_arm, pooled_arm, {"game": game[mask]}
            ),
            "games": int(np.unique(game[mask]).size),
        }
    return results


def accounting(data: Path, sources=None) -> dict:
    results = {}
    for source in season_sources() if sources is None else sources:
        pilot = data / "processed" / source.label / source.pilot_build
        manifest = json.loads((pilot / "manifest.json").read_bytes())
        snapshots = (data / "raw" / source.label).glob("*/snapshot.json")
        snapshot = next(p for p in snapshots if _sha256(p) == manifest["source_snapshot_sha256"])
        result = check_build(pilot, snapshot.parent, conditional=source.year == 2025)
        results[source.label] = result
        print(source.label, len(result), {k: v for k, v in result.items() if v}, flush=True)
    return results


def diagnostics(data: Path, directory: Path, sources=None, season_types=None) -> dict:
    results = {}
    for source in season_sources() if sources is None else sources:
        # A season-type-scoped run (the #497 regular-only cohort) must preserve
        # the canonical ledgers restricted to its scope, not the full ledgers.
        scoped_types = tuple(season_types) if season_types is not None else None
        type_list = ", ".join(_quote(t) for t in scoped_types) if scoped_types else ""
        # NBA game-id prefixes per scope: regular 002, playoffs 004 (+ play-in 005).
        prefixes = ("002", "004", "005")
        if scoped_types == ("regular",):
            prefixes = ("002",)
        elif scoped_types == ("playoffs",):
            prefixes = ("004", "005")
        prefix_list = ", ".join(_quote(p) for p in prefixes)
        with duckdb.connect() as db:
            receipt = split_views(db, data, source, directory)
            if scoped_types is not None and receipt.get("season_types") != sorted(scoped_types):
                raise ValueError(
                    f"{source.label}: receipt season_types {receipt.get('season_types')} "
                    f"differ from the source scope {sorted(scoped_types)}"
                )
            if scoped_types is not None:
                db.execute(f"""
                    CREATE TEMP TABLE scoped_games AS
                    SELECT gs.game_id, gs.revision AS stream_revision
                    FROM game_stream gs
                    JOIN game g ON (gs.game_id, gs.official_game_revision) =
                                   (g.game_id, g.revision)
                    WHERE g.season_type IN ({type_list});
                    CREATE TEMP TABLE expected_stint AS
                    SELECT s.* FROM stint s JOIN scoped_games USING (game_id, stream_revision);
                    CREATE TEMP TABLE expected_score_allocation AS
                    SELECT a.* FROM score_allocation a
                    JOIN scoped_games USING (game_id, stream_revision);
                """)
            for output, original in (
                ("stint_ledger", "expected_stint" if scoped_types else "stint"),
                (
                    "score_ledger",
                    "expected_score_allocation" if scoped_types else "score_allocation",
                ),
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
            # Scoped (continuous) seasons verify box logs against the registration
            # pin (2002 has no BOX_PINS entry); expanded seasons use BOX_PINS.
            if scoped_types is not None:
                player_box, team_box = continuous_box_paths(data, source.year)
            else:
                player_box, team_box = _box_paths(data / "raw", source.year)
            db.read_parquet(str(player_box)).create_view("player_box")
            db.read_parquet(str(team_box)).create_view("team_box")
            box_scope_join = (
                f"""JOIN game g ON (s.game_id, s.official_game_revision) =
                                  (g.game_id, g.revision)
                    AND g.season_type IN ({type_list}) """
                if scoped_types
                else ""
            )
            attempts = db.sql(f"""
                WITH b AS (
                    SELECT sum(fta)::BIGINT AS fta, sum(fg3a)::BIGINT AS fg3a
                    FROM team_box b JOIN game_stream s
                    ON lpad(b.game_id::VARCHAR,10,'0')=s.game_id
                    {box_scope_join}
                    WHERE quality='accepted'
                )
                SELECT first(b.fta), count_if(a.shot_class LIKE 'ft%'), first(b.fg3a),
                       count_if(a.shot_class='fg3')
                FROM attempt_ledger a CROSS JOIN b
            """).fetchall()[0]
            full, stable, segments = db.sql("""
                SELECT count(DISTINCT (game_id,stream_revision,possession_seq)),
                       (SELECT count(*) FROM model_row), count(*) FROM possession_segment
            """).fetchall()[0]
            bias = db.sql(f"""
                WITH opportunity AS (
                    SELECT DISTINCT game_id,stream_revision,possession_seq,offense_team_id
                    FROM possession_segment
                ), shooters AS (
                    SELECT player_id::VARCHAR AS shooter_id,
                           sum(ftm)/nullif(sum(fta),0) AS ft, sum(fg3m)/nullif(sum(fg3a),0) AS fg3
                    FROM player_box WHERE left(lpad(game_id::VARCHAR,10,'0'),3) IN ({prefix_list})
                    GROUP BY 1
                ), league AS (
                    SELECT sum(ftm)/nullif(sum(fta),0) AS ft, sum(fg3m)/nullif(sum(fg3a),0) AS fg3
                    FROM team_box WHERE left(lpad(game_id::VARCHAR,10,'0'),3) IN ({prefix_list})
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
            excluded_attempts = db.sql("""
                WITH opportunity AS (
                    SELECT DISTINCT game_id,stream_revision,possession_seq,offense_team_id
                    FROM possession_segment
                ), eligible_attempts AS (
                    SELECT a.*,
                        CASE WHEN a.points_delta > 0 THEN s.possession_seq
                             ELSE a.possession_seq END AS credited_possession
                    FROM attempt_ledger a LEFT JOIN score_ledger s
                      ON (a.game_id,a.stream_revision,a.seq,a.team_id)=
                         (s.game_id,s.stream_revision,s.seq,s.scoring_team_id)
                     AND s.possession_reason='control_possession'
                    WHERE a.shot_class IN ('fg3','ft')
                )
                SELECT a.shot_class, count(*) FILTER (WHERE p.game_id IS NULL AND a.points_delta>0),
                    count(*) FILTER (WHERE p.game_id IS NULL AND a.points_delta=0),
                    count(*) FILTER (WHERE p.game_id IS NOT NULL AND a.points_delta>0),
                    count(*) FILTER (WHERE p.game_id IS NOT NULL AND a.points_delta=0)
                FROM eligible_attempts a LEFT JOIN opportunity p
                  ON (a.game_id,a.stream_revision,a.credited_possession,a.team_id)=
                     (p.game_id,p.stream_revision,p.possession_seq,p.offense_team_id)
                GROUP BY 1 ORDER BY 1
            """).fetchall()
            results[source.label] = {
                "season_types": receipt.get("season_types"),
                "full": full,
                "stable": stable,
                "segments": segments,
                "stable_denominator_inflation_pct": 100 * (full / stable - 1),
                "box_and_observed_fta_fg3a": attempts,
                "luck_shift_stable_and_full": bias,
                "excluded_and_admitted_makes_misses": excluded_attempts,
                "attempt_coverage": receipt["counts"]["attempt_coverage"],
            }
    return results


def luck_inputs(data, source, directory):
    with duckdb.connect() as db:
        split_views(db, data, source, directory)
        db.execute("""
            CREATE TEMP TABLE eligible AS
            SELECT DISTINCT p.game_id,p.stream_revision,p.possession_seq,p.offense_team_id,
                p.season_type, m.game_id IS NOT NULL AS stable
            FROM possession_segment p LEFT JOIN model_row m
            USING (game_id,stream_revision,possession_seq);
        """)
        games = db.sql("""
            SELECT game_id, season_type, count(*) AS full_n, count_if(stable) AS stable_n
            FROM eligible GROUP BY ALL
        """).df()
        attempts = db.sql("""
            SELECT a.game_id, a.stream_revision, a.seq, g.game_date AS day,
                greatest(g.game_date,s.observed_date) AS known_day,
                e.player_id AS shooter, a.shot_class AS shot, a.points_delta AS points,
                CASE WHEN a.shot_class='fg3' THEN 3 ELSE 1 END AS value,
                p.game_id IS NOT NULL AS admitted, coalesce(p.stable,false) AS stable
            FROM attempt_ledger a JOIN game_stream s
              ON (a.game_id,a.stream_revision)=(s.game_id,s.revision)
            JOIN game g ON (s.game_id,s.official_game_revision)=(g.game_id,g.revision)
            LEFT JOIN event_actor e
              ON (a.game_id,a.stream_revision,a.seq)=(e.game_id,e.stream_revision,e.seq)
              AND e.role='shooter'
            LEFT JOIN score_ledger q ON (a.game_id,a.stream_revision,a.seq,a.team_id)=
                 (q.game_id,q.stream_revision,q.seq,q.scoring_team_id)
                 AND q.possession_reason='control_possession'
            LEFT JOIN eligible p ON (a.game_id,a.stream_revision,a.team_id,
                    CASE WHEN a.points_delta > 0 THEN q.possession_seq ELSE a.possession_seq END)
                =(p.game_id,p.stream_revision,p.offense_team_id,p.possession_seq)
            WHERE a.shot_class IN ('ft','fg3') AND s.complete AND s.quality='accepted'
        """).df()
    if attempts.duplicated(["game_id", "stream_revision", "seq"]).any():
        raise ValueError(f"{source.label}: shooting event multiplies on the credit join")
    return games.assign(season=source.label), attempts


def prior_shooter_rates(db):
    """Use earlier known days only, with zero-count request rows for absent history."""
    db.execute(f"""
        CREATE TEMP TABLE rated_luck AS
        WITH pools AS (
            SELECT * FROM attempts CROSS JOIN (VALUES ('recorded'),('admitted')) AS p(pool)
            WHERE pool='recorded' OR admitted
        ), score_requests AS (
            SELECT a.*, p.pool FROM attempts a
            CROSS JOIN (VALUES ('recorded'),('admitted')) AS p(pool)
            WHERE admitted
        ), count_days AS (
            SELECT pool, shot, known_day AS day,
                CASE WHEN grouping(shooter)=1 THEN 'league' ELSE coalesce(shooter,'0') END AS subject,
                count(*) AS tries, count_if(points>0) AS makes
            FROM pools GROUP BY GROUPING SETS
                ((pool,shot,known_day,shooter),(pool,shot,known_day))
            UNION ALL
            SELECT DISTINCT pool, shot, day, coalesce(shooter,'0'), 0, 0 FROM score_requests
            UNION ALL
            SELECT DISTINCT pool, shot, day, 'league', 0, 0 FROM score_requests
        ), daily AS (
            SELECT pool, shot, day, subject,
                sum(tries) AS tries, sum(makes) AS makes
            FROM count_days GROUP BY ALL
        ), history AS (
            SELECT pool, shot, day, subject, sum(tries) OVER w AS tries, sum(makes) OVER w AS makes
            FROM daily
            WINDOW w AS (PARTITION BY pool,shot,subject ORDER BY day
              RANGE BETWEEN UNBOUNDED PRECEDING AND INTERVAL '1 day' PRECEDING)
        ), prior AS (
            SELECT a.*, coalesce(p.tries,0) AS prior_tries, coalesce(p.makes,0) AS prior_makes,
                l.makes/nullif(l.tries,0) AS league_rate,
                CASE WHEN a.shot='fg3' THEN {X_3P} ELSE {X_FT} END AS pseudo
            FROM score_requests a
            JOIN history l ON (a.pool,a.shot,a.day,'league')=(l.pool,l.shot,l.day,l.subject)
            LEFT JOIN history p ON (a.pool,a.shot,a.day,a.shooter)=(p.pool,p.shot,p.day,p.subject)
        )
        SELECT *,
            coalesce(prior_makes/nullif(prior_tries,0),league_rate)*value-points AS raw_swing,
            (prior_makes+pseudo*league_rate)/(prior_tries+pseudo)*value-points AS padded_swing
        FROM prior
    """)


def luck_summary(rows, games):
    """Compute points per 100 and resample whole games on the same denominators."""
    names = ["recorded_raw", "admitted_raw", "admitted_padded"]
    counts = games[["full_n", "stable_n"]].to_numpy()
    picks = np.random.default_rng(BOOTSTRAP_SEED).integers(
        0, len(games), size=(BOOTSTRAP_RESAMPLES, len(games))
    )
    denominator = counts[picks].sum(axis=1)

    def interval(value, sample):
        return {"estimate": float(value), "ci95_game": np.percentile(sample, [2.5, 97.5]).tolist()}

    estimates, samples = {}, {}
    for name in names:
        points = rows[name].reindex(games.index, fill_value=0).to_numpy()
        estimates[name] = 100 * points.sum(axis=0) / counts.sum(axis=0)
        samples[name] = 100 * points[picks].sum(axis=1) / denominator
    return {
        "games": len(games),
        "full_possessions": int(counts[:, 0].sum()),
        "stable_possessions": int(counts[:, 1].sum()),
        "arms": {
            name: {
                "full": interval(estimates[name][0], samples[name][:, 0]),
                "stable": interval(estimates[name][1], samples[name][:, 1]),
                "stable_minus_full": interval(
                    np.diff(estimates[name])[0], np.diff(samples[name], axis=1)[:, 0]
                ),
            }
            for name in names
        },
        "full_admitted_minus_recorded_raw": interval(
            estimates["admitted_raw"][0] - estimates["recorded_raw"][0],
            samples["admitted_raw"][:, 0] - samples["recorded_raw"][:, 0],
        ),
    }


def causal_luck(data, directory):
    sources = [s for s in season_sources() if s.year in DEVELOPMENT]
    games, attempts = zip(*(luck_inputs(data, s, directory) for s in sources), strict=True)
    scored = pd.concat(games).set_index("game_id").sort_index()
    if not scored.index.is_unique:
        raise ValueError("A game repeats in the luck replay")
    scored = scored[scored.season.isin([s.label for s in sources if s.year in (2021, 2022)])]
    with duckdb.connect() as db:
        db.register("attempts", pd.concat(attempts, ignore_index=True))
        db.register("scored_games", scored.reset_index())
        prior_shooter_rates(db)
        checks = db.sql("""
            SELECT count(*) FILTER (WHERE raw_swing IS NULL OR padded_swing IS NULL),
                   count(*) - 2*(SELECT count(*) FROM attempts
                       JOIN scored_games USING (game_id) WHERE admitted)
            FROM rated_luck JOIN scored_games USING (game_id)
        """).fetchall()[0]
        if checks != (0, 0):
            raise ValueError("Missing or repeated prior luck predictions in the scored cohort")
        summary = db.sql("""
            SELECT game_id, shot, pool, count(*) AS attempts,
                count_if(prior_tries=0) AS fallbacks,
                sum(raw_swing) AS raw_full,
                sum(CASE WHEN stable THEN raw_swing ELSE 0 END) AS raw_stable,
                sum(padded_swing) AS padded_full,
                sum(CASE WHEN stable THEN padded_swing ELSE 0 END) AS padded_stable
            FROM rated_luck JOIN scored_games USING (game_id) GROUP BY ALL
        """).df()

    def runs(frame):
        values = {}
        for pool, kind in (("recorded", "raw"), ("admitted", "raw"), ("admitted", "padded")):
            values[f"{pool}_{kind}"] = (
                frame[frame.pool.eq(pool)]
                .groupby("game_id")[[f"{kind}_full", f"{kind}_stable"]]
                .sum()
            )
        return pd.concat(values, axis=1)

    groups = {
        "pooled": scored,
        **{label: group for label, group in scored.groupby("season")},
        "regular": scored[scored.season_type.eq("regular")],
        "playoffs": scored[scored.season_type.eq("playoffs")],
    }
    return {
        "calibration_seasons": [s.label for s in sources],
        "padded_prior_attempts": {"fg3": X_3P, "ft": X_FT},
        "groups": {name: luck_summary(runs(summary), games) for name, games in groups.items()},
        "by_shot_pooled": {
            shot: luck_summary(runs(frame), scored) for shot, frame in summary.groupby("shot")
        },
        "shooters_without_prior": summary.groupby(["pool", "shot"])[["attempts", "fallbacks"]]
        .sum()
        .reset_index()
        .to_dict("records"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--split", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--accounting", action="store_true")
    parser.add_argument("--diagnostics", action="store_true")
    parser.add_argument("--causal-luck", action="store_true")
    parser.add_argument(
        "--regular-continuous",
        action="store_true",
        help=(
            "run over the #490 regular-only cohort (2002, 2003, 2011, 2013) instead of "
            "the expanded cohort; supports --accounting/--diagnostics only"
        ),
    )
    args = parser.parse_args()
    sources = regular_season_sources() if args.regular_continuous else None
    season_types = ("regular",) if args.regular_continuous else None
    if args.accounting:
        result = accounting(args.data, sources)
    elif args.diagnostics:
        result = diagnostics(args.data, args.split, sources, season_types)
    elif args.regular_continuous:
        parser.error(
            "--regular-continuous supports --accounting/--diagnostics only; "
            "the compare() benchmark is defined on the expanded cohort"
        )
    elif args.causal_luck:
        result = causal_luck(args.data, args.split)
    else:
        result = compare(args.data, args.split)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
