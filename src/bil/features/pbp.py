"""Build causal PBP and shot-chart feature snapshots from pinned season inputs (#485)."""

from __future__ import annotations

import argparse
import json
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from sklearn.ensemble import HistGradientBoostingClassifier  # type: ignore[import-untyped]
from sklearn.metrics import brier_score_loss, log_loss  # type: ignore[import-untyped]
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]

from bil.data.pilot_inputs import archive_rows
from bil.data.stint_split import canonical_views, raw_context
from bil.models.lebron.luck import SeasonSource, _artifact, _quote, _sha256, season_sources

VERSION = "features-v2.1"
SHOT_INPUTS = ("x", "y", "distance", "three", "period_ms", "possession_ms", "transition")
TABLES = {
    "shot": "game_id, stream_revision, seq",
    "possession_context": "game_id, stream_revision, possession_seq",
    "player_game": "game_id, stream_revision, player_id",
    "lineup_game": "game_id, stream_revision, lineup_id",
    "zone_player_game": "game_id, stream_revision, player_id, zone",
    "foul": "game_id, stream_revision, seq",
    "turnover": "game_id, stream_revision, seq",
}


def shot_chart(
    db: duckdb.DuckDBPyConnection, data: Path, source: SeasonSource, manifest: dict[str, Any]
) -> None:
    rows = []
    for artifact in manifest["source_artifacts"]:
        if not artifact["name"].startswith("shotdetail"):
            continue
        for row in archive_rows(_artifact(data / "raw", source.label, artifact["artifact_id"])):
            if row["SHOT_ATTEMPTED_FLAG"] == "1":
                rows.append(
                    (
                        row["GAME_ID"].zfill(10),
                        row["GAME_EVENT_ID"],
                        row["PLAYER_ID"],
                        row["TEAM_ID"],
                        int(row["LOC_X"]),
                        int(row["LOC_Y"]),
                        row["SHOT_ZONE_BASIC"],
                        row["ACTION_TYPE"],
                        int(row["SHOT_MADE_FLAG"]),
                        int(row["SHOT_TYPE"][0] == "3"),
                    )
                )
    db.register(
        "chart",
        pd.DataFrame.from_records(
            rows,
            columns=[
                "game_id",
                "source_event_id",
                "player_id",
                "team_id",
                "x",
                "y",
                "zone",
                "action_type",
                "made",
                "three",
            ],
        ),
    )
    if db.sql("SELECT count(*) - count(DISTINCT (game_id, source_event_id)) FROM chart").fetchall()[
        0
    ] != (0,):
        raise ValueError(f"{source.label}: duplicate shot-chart keys")


def event_features(db: duckdb.DuckDBPyConnection, cutoff: date) -> None:
    db.execute(
        """
        CREATE TEMP TABLE eligible_game AS
        SELECT g.game_id, s.revision AS stream_revision, g.game_date, g.season_type,
               s.observed_date, g.home_team_id, g.away_team_id
        FROM (
            SELECT * FROM game_stream WHERE observed_date < ?
            QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY revision DESC) = 1
        ) s JOIN game g ON (s.game_id, s.official_game_revision) =
                                            (g.game_id, g.revision)
        WHERE s.complete AND s.quality = 'accepted';
        """,
        [cutoff],
    )
    db.execute("""
        CREATE TEMP TABLE turnover AS
        SELECT e.game_id, e.stream_revision, e.seq, g.observed_date, e.team_id, a.player_id,
               CASE WHEN t.player_id IS NOT NULL
                         OR regexp_matches(lower(concat(e.subtype, ' ', e.description)), '\\bsteal\\b')
                    THEN 'live_ball'
                    WHEN regexp_matches(lower(e.description),
                           'out of bounds|travel|shot clock|offensive foul|3 second|5 second|8 second')
                    THEN 'dead_ball' ELSE 'unknown' END AS ball_state
        FROM event_context e JOIN eligible_game g USING (game_id, stream_revision)
        LEFT JOIN event_actor a
          ON (e.game_id, e.stream_revision, e.seq) = (a.game_id, a.stream_revision, a.seq)
          AND a.source_slot = 'PLAYER1_ID' AND a.team_id = e.team_id
        LEFT JOIN event_actor t
          ON (e.game_id, e.stream_revision, e.seq) = (t.game_id, t.stream_revision, t.seq)
          AND t.source_slot = 'PLAYER2_ID' AND t.team_id <> e.team_id
        WHERE e.kind = 'turnover';

        CREATE TEMP TABLE possession_context AS
        WITH paths AS (
            SELECT p.*, g.game_date, g.observed_date, g.season_type,
                   lag(p.end_reason) OVER w AS prior_end_reason,
                   lag(p.end_seq - 1) OVER w AS prior_end_seq,
                   lag(p.offense_team_id) OVER w AS prior_offense,
                   lag(p.status) OVER w AS prior_status
            FROM possession p JOIN eligible_game g USING (game_id, stream_revision)
            WINDOW w AS (PARTITION BY game_id, stream_revision, period ORDER BY possession_seq)
        ), context AS (
            SELECT p.*, prior.elapsed_ms AS prior_ms, t.ball_state AS prior_turnover_state,
                   first(e.elapsed_ms ORDER BY e.seq) FILTER
                     (WHERE e.kind IN ('shot', 'turnover', 'foul') AND e.seq >= p.start_seq)
                     AS first_action_ms,
                   min(e.seq) FILTER (WHERE e.kind = 'timeout') AS first_timeout_seq,
                   min(e.seq) FILTER (WHERE e.kind IN ('shot', 'turnover', 'foul')
                       AND e.seq >= p.start_seq) AS first_action_seq
            FROM paths p
            LEFT JOIN event prior ON (p.game_id, p.stream_revision, p.prior_end_seq) =
                                     (prior.game_id, prior.stream_revision, prior.seq)
            LEFT JOIN turnover t ON (p.game_id, p.stream_revision, p.prior_end_seq) =
                                      (t.game_id, t.stream_revision, t.seq)
            LEFT JOIN event e ON p.game_id = e.game_id AND p.stream_revision = e.stream_revision
                AND p.period = e.period AND e.seq > coalesce(p.prior_end_seq, -1)
                AND e.seq < p.end_seq
            WHERE p.status = 'accepted'
            GROUP BY ALL
        )
        SELECT * EXCLUDE (prior_ms, first_action_ms, first_timeout_seq, first_action_seq),
               CASE WHEN prior_status IS NULL OR prior_status = 'accepted'
                    THEN coalesce(first_timeout_seq < first_action_seq, false) END AS after_timeout,
               CASE WHEN prior_status = 'accepted'
                    THEN first_action_ms - prior_ms END AS first_action_delay_ms,
               CASE WHEN prior_status IS NULL THEN 'period_start'
                    WHEN prior_status <> 'accepted' THEN 'unknown'
                    WHEN after_timeout THEN 'after_timeout'
                    WHEN prior_end_reason = 'made_shot' THEN 'after_make'
                    WHEN prior_end_reason = 'defensive_rebound' THEN 'after_miss'
                    WHEN prior_end_reason = 'turnover' THEN
                       concat('after_turnover_', coalesce(prior_turnover_state, 'unknown'))
                    ELSE 'other' END AS possession_origin,
               CASE WHEN prior_status IS DISTINCT FROM 'accepted' THEN 'unknown'
                    WHEN after_timeout OR prior_turnover_state = 'dead_ball' THEN 'half_court'
                    WHEN prior_offense IS DISTINCT FROM offense_team_id AND
                         (prior_end_reason IN ('made_shot', 'defensive_rebound') OR
                          prior_turnover_state = 'live_ball')
                         AND first_action_ms >= prior_ms
                    THEN CASE WHEN first_action_ms - prior_ms <= 7000 THEN 'transition'
                              ELSE 'half_court' END ELSE 'unknown' END AS pace_context
        FROM context;

        CREATE TEMP TABLE foul AS
        SELECT e.game_id, e.stream_revision, e.seq, g.game_date, g.observed_date, g.season_type,
               e.team_id AS committing_team_id,
               CASE WHEN regexp_matches(label, 'flopp') THEN 'flopping'
                    WHEN e.subtype IN ('10','16') OR regexp_matches(label, 'double') THEN 'double'
                    WHEN e.subtype IN ('14','15') OR regexp_matches(label, 'flagrant') THEN 'flagrant'
                    WHEN e.subtype IN ('11','12','13','18','30') OR regexp_matches(label, 'technical|\\bt\\.foul\\b|\\btech[. ]+foul\\b') THEN 'technical'
                    WHEN e.subtype = '9' OR regexp_matches(label, 'clear.path|\\bc\\.p\\.foul\\b') THEN 'clear_path'
                    WHEN e.subtype = '2' OR regexp_matches(label, 'shooting|\\bs\\.foul\\b') THEN 'shooting'
                    WHEN e.subtype IN ('28','31') OR regexp_matches(label, 'take foul|transition take|personal take') THEN 'take'
                    WHEN e.subtype IN ('3','6') OR regexp_matches(label, 'loose ball|\\bl\\.b\\.foul\\b|off.ball|away.from.play') THEN 'off_ball'
                    WHEN regexp_matches(label, 'offensive|\\boff\\.foul\\b|charge') THEN 'offensive'
                    WHEN regexp_matches(label, 'reach.in') THEN 'reach_in'
                    WHEN regexp_matches(label, 'bonus|penalty foul') THEN 'bonus'
                    WHEN regexp_matches(label, 'personal|\\bp\\.foul\\b') THEN 'personal'
                    ELSE 'unknown' END AS foul_type,
               CASE WHEN foul_type NOT IN ('double', 'technical', 'flopping')
                         AND a.team_id IN (g.home_team_id, g.away_team_id)
                         AND a.team_id <> e.team_id THEN a.player_id END AS drawn_player_id
        FROM event_context e JOIN eligible_game g USING (game_id, stream_revision)
        LEFT JOIN event_actor a
          ON (e.game_id, e.stream_revision, e.seq) = (a.game_id, a.stream_revision, a.seq)
          AND a.source_slot = 'PLAYER2_ID'
        CROSS JOIN LATERAL (SELECT lower(concat(e.subtype, ' ', e.description)) AS label)
        WHERE e.kind = 'foul';

        CREATE TEMP TABLE shot_base AS
        SELECT e.game_id, e.stream_revision, e.seq, g.game_date, g.observed_date, g.season_type,
               a.player_id, e.team_id, e.shot_class, e.remaining_ms AS period_ms,
               CASE WHEN p.prior_status = 'accepted'
                    THEN e.elapsed_ms - prior.elapsed_ms END AS possession_ms,
               CASE p.pace_context WHEN 'transition' THEN 1 WHEN 'half_court' THEN 0 END AS transition,
               nullif(c.x, CASE WHEN abs(c.x) = 223 AND c.y = 2 THEN c.x END) AS x,
               nullif(c.y, CASE WHEN abs(c.x) = 223 AND c.y = 2 THEN c.y END) AS y,
               CASE WHEN NOT (abs(c.x) = 223 AND c.y = 2)
                    THEN sqrt(c.x*c.x + c.y*c.y) / 10 END AS distance,
               c.zone, c.action_type, c.made, c.three, s.home_lineup_id, s.away_lineup_id,
               e.team_id = g.home_team_id AS home_shot
        FROM event_context e JOIN eligible_game g USING (game_id, stream_revision)
        LEFT JOIN event_actor a ON (e.game_id, e.stream_revision, e.seq) =
                                  (a.game_id, a.stream_revision, a.seq) AND a.role = 'shooter'
        LEFT JOIN chart c ON (e.game_id, e.source_event_id, a.player_id, e.team_id) =
                             (c.game_id, c.source_event_id, c.player_id, c.team_id)
        LEFT JOIN possession_context p ON e.game_id = p.game_id AND e.stream_revision = p.stream_revision
          AND e.seq >= p.start_seq AND e.seq < p.end_seq AND e.period = p.period
        LEFT JOIN event prior ON (p.game_id, p.stream_revision, p.prior_end_seq) =
                                 (prior.game_id, prior.stream_revision, prior.seq)
        JOIN stint s ON e.game_id = s.game_id AND e.stream_revision = s.stream_revision
          AND e.seq >= s.start_seq AND e.seq < s.end_seq AND e.period = s.period
        WHERE e.kind = 'shot' OR e.shot_class = 'team_heave';
    """)


def score_shots(
    history: pd.DataFrame, current: pd.DataFrame, *, calibrate: bool = True
) -> tuple[np.ndarray, dict[str, Any]]:
    """Train on already filtered history and score only mapped, located field goals."""
    known = current["distance"].notna() & current["made"].notna()
    result = np.full(len(current), np.nan)
    if history.empty or not known.any():
        return result, {"n": 0}
    train = history.loc[history["distance"].notna() & history["made"].notna()]
    if train["made"].nunique() != 2:
        return result, {"n": 0}
    # Fixed categories, shared across seasons. Unknown source zones retain their own level.
    zone_codes = {
        "Restricted Area": 1,
        "In The Paint (Non-RA)": 2,
        "Mid-Range": 3,
        "Left Corner 3": 4,
        "Right Corner 3": 5,
        "Above the Break 3": 6,
        "Backcourt": 7,
    }

    def matrix(frame: pd.DataFrame) -> np.ndarray:
        zones = frame["zone"].map(zone_codes).fillna(0).to_numpy()
        return np.column_stack([frame[list(SHOT_INPUTS)].to_numpy(dtype=float), zones])

    model = HistGradientBoostingClassifier(
        max_iter=60,
        min_samples_leaf=100,
        max_leaf_nodes=15,
        early_stopping=False,
        categorical_features=[len(SHOT_INPUTS)],
        random_state=0,
    )
    weights = None
    if "observed_date" in train:
        days = pd.to_datetime(train["observed_date"])
        weights = np.exp2(-(days.max() - days).dt.days.to_numpy() / 365.25)
    with threadpool_limits(limits=2):
        model.fit(matrix(train), train["made"].astype(int), sample_weight=weights)
        result[known] = model.predict_proba(matrix(current.loc[known]))[:, 1]
    if not calibrate:
        return result, {}
    evaluation = known & current["season_type"].eq("regular")
    if not evaluation.any():
        return result, {"n": 0}
    y = current.loc[evaluation, "made"].astype(int)
    p = result[evaluation]
    reference = current.loc[evaluation, "three"].map(train.groupby("three")["made"].mean())
    return result, {
        "n": int(evaluation.sum()),
        "brier": brier_score_loss(y, p),
        "log_loss": log_loss(y, p, labels=[0, 1]),
        "reference_brier": brier_score_loss(y, reference),
        "reference_log_loss": log_loss(y, reference, labels=[0, 1]),
        "mean_prediction": float(p.mean()),
        "mean_observed": float(y.mean()),
    }


def aggregate(db: duckdb.DuckDBPyConnection) -> None:
    db.execute("""
        CREATE TEMP TABLE zone_player_game AS
        SELECT game_id, stream_revision, player_id, game_date, observed_date, zone,
               count(*) AS attempts
        FROM shot WHERE season_type = 'regular' AND zone IS NOT NULL AND player_id IS NOT NULL
        GROUP BY ALL;

        CREATE TEMP TABLE player_game AS
        WITH appearances AS (
            SELECT DISTINCT l.game_id, l.stream_revision, l.team_id, unnest(l.player_ids) AS player_id
            FROM lineup l JOIN eligible_game g USING (game_id, stream_revision)
        ), shots AS (
            SELECT game_id, stream_revision, player_id,
                   count(*) AS fga, count(zone) AS mapped_fga,
                   count(xfg) AS xfg_fga, sum(xfg) AS xfg_sum, sum(xpts) AS xpts_sum
            FROM shot WHERE player_id IS NOT NULL GROUP BY ALL
        ), drawn AS (
            SELECT game_id, stream_revision, drawn_player_id AS player_id,
                   count(*) AS fouls_drawn_matched,
                   count_if(foul_type = 'shooting') AS shooting_fouls_drawn,
                   count_if(foul_type NOT IN ('shooting', 'flagrant', 'offensive', 'unknown'))
                       AS nonshooting_fouls_drawn,
                   count_if(foul_type = 'offensive') AS offensive_fouls_drawn,
                   count_if(foul_type = 'flagrant') AS flagrant_fouls_drawn,
                   count_if(foul_type = 'take') AS take_fouls_drawn,
                   count_if(foul_type = 'off_ball') AS off_ball_fouls_drawn,
                   count_if(rim_contest_linked) AS rim_contest_fouls_drawn
            FROM foul WHERE drawn_player_id IS NOT NULL GROUP BY ALL
        ), fouls_against AS (
            SELECT f.game_id, f.stream_revision,
                   CASE WHEN f.committing_team_id = g.home_team_id THEN g.away_team_id
                        WHEN f.committing_team_id = g.away_team_id THEN g.home_team_id END AS team_id,
                   count(*) AS opponent_fouls,
                   count(f.drawn_player_id) AS opponent_fouls_linked
            FROM foul f JOIN eligible_game g USING (game_id, stream_revision) GROUP BY ALL
        ), turns AS (
            SELECT game_id, stream_revision, player_id, count(*) AS turnovers_linked,
                   count_if(ball_state = 'live_ball') AS live_ball_turnovers,
                   count_if(ball_state = 'dead_ball') AS dead_ball_turnovers
            FROM turnover WHERE player_id IS NOT NULL GROUP BY ALL
        )
        SELECT a.*, g.game_date, g.observed_date, g.season_type,
               coalesce(s.fga, 0) AS fga, coalesce(s.mapped_fga, 0) AS mapped_fga,
               coalesce(s.xfg_fga, 0) AS xfg_fga, s.xfg_sum, s.xpts_sum,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.fouls_drawn_matched, 0)
                    END AS fouls_drawn_matched,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.shooting_fouls_drawn, 0)
                    END AS shooting_fouls_drawn,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.nonshooting_fouls_drawn, 0)
                    END AS nonshooting_fouls_drawn,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.offensive_fouls_drawn, 0)
                    END AS offensive_fouls_drawn,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.flagrant_fouls_drawn, 0)
                    END AS flagrant_fouls_drawn,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.take_fouls_drawn, 0)
                    END AS take_fouls_drawn,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.off_ball_fouls_drawn, 0)
                    END AS off_ball_fouls_drawn,
               CASE WHEN f.opponent_fouls_linked > 0 THEN coalesce(d.rim_contest_fouls_drawn, 0)
                    END AS rim_contest_fouls_drawn,
               coalesce(f.opponent_fouls, 0) AS opponent_fouls,
               coalesce(f.opponent_fouls_linked, 0) AS opponent_fouls_linked,
               coalesce(t.turnovers_linked, 0) AS turnovers_linked,
               coalesce(t.live_ball_turnovers, 0) AS live_ball_turnovers,
               coalesce(t.dead_ball_turnovers, 0) AS dead_ball_turnovers
        FROM appearances a JOIN eligible_game g USING (game_id, stream_revision)
        LEFT JOIN shots s USING (game_id, stream_revision, player_id)
        LEFT JOIN drawn d USING (game_id, stream_revision, player_id)
        LEFT JOIN fouls_against f USING (game_id, stream_revision, team_id)
        LEFT JOIN turns t USING (game_id, stream_revision, player_id);

        CREATE TEMP TABLE lineup_game AS
        WITH attributed AS (
            SELECT game_id, stream_revision,
                   CASE WHEN home_shot THEN home_lineup_id ELSE away_lineup_id END AS lineup_id,
                   true AS offense, xfg, xpts
            FROM shot WHERE player_id IS NOT NULL AND home_shot IS NOT NULL
            UNION ALL
            SELECT game_id, stream_revision,
                   CASE WHEN home_shot THEN away_lineup_id ELSE home_lineup_id END AS lineup_id,
                   false AS offense, xfg, xpts
            FROM shot WHERE player_id IS NOT NULL AND home_shot IS NOT NULL
        ), totals AS (
            SELECT game_id, stream_revision, lineup_id,
                   count(*) FILTER (WHERE offense) AS fga_for,
                   count(*) FILTER (WHERE NOT offense) AS fga_against,
                   count(xfg) FILTER (WHERE offense) AS xfg_fga_for,
                   count(xfg) FILTER (WHERE NOT offense) AS xfg_fga_against,
                   sum(xfg) FILTER (WHERE offense) AS xfg_sum_for,
                   sum(xfg) FILTER (WHERE NOT offense) AS xfg_sum_against,
                   sum(xpts) FILTER (WHERE offense) AS xpts_sum_for,
                   sum(xpts) FILTER (WHERE NOT offense) AS xpts_sum_against
            FROM attributed GROUP BY ALL
        )
        SELECT l.game_id, l.stream_revision, l.lineup_id, l.team_id, l.player_ids, g.game_date,
               g.observed_date, g.season_type, coalesce(t.fga_for, 0) AS fga_for,
               coalesce(t.fga_against, 0) AS fga_against,
               coalesce(t.xfg_fga_for, 0) AS xfg_fga_for,
               coalesce(t.xfg_fga_against, 0) AS xfg_fga_against, t.xfg_sum_for, t.xfg_sum_against,
               t.xpts_sum_for, t.xpts_sum_against
        FROM lineup l JOIN eligible_game g USING (game_id, stream_revision)
        LEFT JOIN totals t USING (game_id, stream_revision, lineup_id);
    """)


def build_season(
    source: SeasonSource, data: Path, output: Path, cutoff: date, training: list[SeasonSource]
) -> dict[str, Any]:
    output.mkdir(exist_ok=True, parents=True)
    destination = output / source.label
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=output) as temporary, duckdb.connect() as db:
        db.execute("SET threads=2")
        manifest = canonical_views(db, data, source)
        raw_context(db, data, source)
        shot_chart(db, data, source, manifest)
        event_features(db, cutoff)
        current = db.sql("SELECT * FROM shot_base ORDER BY game_id, stream_revision, seq").df()
        if current.duplicated(["game_id", "stream_revision", "seq"]).any():
            raise ValueError(f"{source.label}: multiple shot rows per event key")
        train_before = date(min(source.year, 2023), 7, 1)
        history = pd.DataFrame()
        digests = []
        if training:
            history_paths = [output / s.label / "shot.parquet" for s in training]
            for parent, path in zip(training, history_paths, strict=True):
                receipt = json.loads((path.parent / "manifest.json").read_bytes())
                if (
                    receipt["version"] != VERSION
                    or receipt["pilot_manifest_sha256"] != parent.pilot_manifest_sha256
                    or date.fromisoformat(receipt["cutoff"]) < min(cutoff, train_before)
                ):
                    raise ValueError(f"Training snapshot has incompatible lineage: {path}")
                digest = _sha256(path)
                if digest != receipt["outputs"]["shot"]["sha256"]:
                    raise ValueError(f"Training shot hash differs from manifest: {path}")
                digests.append(digest)
            history = db.execute(
                """
                SELECT x,y,distance,three,period_ms,possession_ms,transition,zone,made,observed_date
                FROM read_parquet(?) WHERE observed_date < ? AND season_type = 'regular'
                ORDER BY observed_date, game_id, stream_revision, seq
                """,
                [[str(p) for p in history_paths], min(cutoff, train_before)],
            ).df()
        current["xfg"], metrics = score_shots(history, current, calibrate=source.year < 2023)
        db.register("shot_predictions", current[["game_id", "stream_revision", "seq", "xfg"]])
        db.execute("""
            CREATE TEMP TABLE shot AS
            SELECT b.*, p.xfg, (2 + b.three) * p.xfg AS xpts FROM shot_base b JOIN shot_predictions p
            USING (game_id, stream_revision, seq)
        """)
        db.execute("""
            ALTER TABLE foul ADD COLUMN rim_contest_linked BOOLEAN;
            UPDATE foul f SET rim_contest_linked = EXISTS (
                SELECT 1 FROM shot s JOIN event e USING (game_id, stream_revision, seq)
                JOIN event fe ON (f.game_id, f.stream_revision, f.seq) =
                                 (fe.game_id, fe.stream_revision, fe.seq)
                WHERE (s.game_id,s.stream_revision,s.player_id) =
                      (f.game_id,f.stream_revision,f.drawn_player_id)
                  AND s.seq <= f.seq AND e.period = fe.period
                  AND e.elapsed_ms = fe.elapsed_ms AND s.zone = 'Restricted Area'
            ) WHERE f.foul_type = 'shooting' AND f.drawn_player_id IS NOT NULL
        """)
        aggregate(db)
        if db.sql("""
            SELECT count(*) FROM foul f JOIN event_context e USING (game_id,stream_revision,seq)
            WHERE (e.subtype IN ('14','15') OR regexp_matches(lower(concat(e.subtype,' ',e.description)),
                   'flagrant')) AND f.foul_type <> 'flagrant'
        """).fetchall()[0] != (0,):
            raise ValueError(f"{source.label}: flagrant source events disagree with taxonomy")
        if (
            db.sql("""
            WITH expected AS (SELECT coalesce(sum(xpts),0) AS n FROM shot),
             player AS (SELECT coalesce(sum(xpts_sum),0) AS n FROM player_game),
             lineup AS (SELECT coalesce(sum(xpts_sum_for),0) AS scored,
                               coalesce(sum(xpts_sum_against),0) AS conceded FROM lineup_game)
            SELECT greatest(abs(e.n-p.n),abs(e.n-l.scored),abs(e.n-l.conceded))
            FROM expected e CROSS JOIN player p CROSS JOIN lineup l
        """).fetchall()[0][0]
            > 1e-7
        ):
            raise ValueError(
                f"{source.label}: expected points do not reconcile across feature grains"
            )
        staging = Path(temporary) / source.label
        staging.mkdir()
        files = {}
        for name, order in TABLES.items():
            path = staging / f"{name}.parquet"
            db.execute(f"COPY (SELECT * FROM {name} ORDER BY {order}) TO {_quote(str(path))}")
            files[name] = {
                "sha256": _sha256(path),
                "rows": db.sql(f"SELECT count(*) FROM {name}").fetchall()[0][0],
            }
        coverage = db.sql("""
            SELECT season_type, count(*) AS pbp_attempts, count(zone) AS mapped_attempts,
                   count(xfg) AS scored_attempts FROM shot GROUP BY 1 ORDER BY 1
        """).fetchall()
        foul_coverage = db.sql("""
            SELECT season_type, count(*), count(drawn_player_id)
            FROM foul GROUP BY 1 ORDER BY 1
        """).fetchall()
        chart_coverage = db.sql("""
            SELECT g.season_type, count(*) FROM chart c JOIN eligible_game g USING (game_id)
            GROUP BY 1 ORDER BY 1
        """).fetchall()
        receipt = {
            "version": VERSION,
            "cutoff": cutoff.isoformat(),
            "pilot_manifest_sha256": source.pilot_manifest_sha256,
            "training_before": train_before.isoformat(),
            "training_shot_sha256": digests,
            "calibration": metrics,
            "shot_coverage": coverage,
            "chart_coverage": chart_coverage,
            "foul_coverage": foul_coverage,
            "outputs": files,
        }
        (staging / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
        staging.rename(destination)
        return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cutoff", required=True, type=date.fromisoformat)
    parser.add_argument("--seasons", type=int, nargs="+")
    args = parser.parse_args()
    sources = season_sources()
    for source in sources:
        if args.seasons and source.year not in args.seasons:
            continue
        previous = [s for s in sources if s.year < min(source.year, 2023)][-3:]
        missing = [
            s.label for s in previous if not (args.output / s.label / "shot.parquet").is_file()
        ]
        if missing:
            raise FileNotFoundError(
                f"{source.label}: missing required xFG training snapshots {missing}"
            )
        receipt = build_season(source, args.data, args.output, args.cutoff, previous)
        print(
            source.year,
            json.dumps({k: v for k, v in receipt.items() if k != "outputs"}),
            flush=True,
        )


if __name__ == "__main__":
    main()
