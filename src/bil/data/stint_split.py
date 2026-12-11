"""Build the additive substitution-split possession and stint ledgers (#494)."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any, cast

import duckdb
import pandas as pd  # type: ignore[import-untyped]

from bil.data.pilot_check import PERIOD_START
from bil.data.pilot_inputs import archive_rows
from bil.models.lebron.luck import (
    SeasonSource,
    _artifact,
    _quote,
    _sha256,
    _verified_tables,
    _verify,
    classify_v2,
    classify_v3,
    season_sources,
)

VERSION = "stint-split-v1"
TABLES = {
    "possession_segment": "game_id, stream_revision, possession_seq, stint_seq",
    "stint_ledger": "game_id, stream_revision, stint_seq",
    "attempt_ledger": "game_id, stream_revision, seq",
    "score_ledger": "game_id, stream_revision, seq, scoring_team_id",
}


def canonical_views(
    db: duckdb.DuckDBPyConnection, data: Path, source: SeasonSource
) -> dict[str, Any]:
    tables = _verified_tables(source, data / "processed")
    pilot = data / "processed" / source.label / source.pilot_build
    manifest = json.loads((pilot / "manifest.json").read_bytes())
    listed = {a["filename"]: a["sha256"] for a in manifest["output_artifacts"]}
    for name in ("game", "game_stream", "lineup", "stint"):
        path = pilot / f"{name}.parquet"
        _verify(path, listed[path.name])
        tables[name] = path
    for name, path in tables.items():
        db.read_parquet(str(path)).create_view(name)
    return cast(dict[str, Any], manifest)


def raw_context(db: duckdb.DuckDBPyConnection, data: Path, source: SeasonSource) -> None:
    """Link pinned raw context to canonical sequence via archive and source event identity."""
    pins = db.sql("""
        SELECT DISTINCT source_refs[1].artifact_id FROM event
        WHERE kind IN ('shot', 'free_throw', 'foul', 'turnover') ORDER BY 1
    """).fetchall()
    rows = set()
    for (pin,) in pins:
        for row in archive_rows(_artifact(data / "raw", source.label, pin)):
            if "EVENTMSGTYPE" in row:
                kind = row["EVENTMSGTYPE"]
                if kind not in ("1", "2", "3", "5", "6"):
                    continue
                text = " ".join(
                    row.get(k) or ""
                    for k in ("HOMEDESCRIPTION", "VISITORDESCRIPTION", "NEUTRALDESCRIPTION")
                )
                rows.add(
                    (
                        pin,
                        row["GAME_ID"].zfill(10),
                        row["EVENTNUM"],
                        classify_v2(row),
                        row["EVENTMSGACTIONTYPE"],
                        text,
                    )
                )
            elif (
                row["actionType"].lower()
                in ("made shot", "missed shot", "free throw", "foul", "turnover", "heave")
                or row["isFieldGoal"] == "1"
            ):
                rows.add(
                    (
                        pin,
                        row["gameId"].zfill(10),
                        row["actionNumber"],
                        classify_v3(row),
                        row["subType"],
                        row["description"],
                    )
                )
    db.register(
        "raw_event_context",
        pd.DataFrame.from_records(
            list(rows),
            columns=[
                "artifact_id",
                "game_id",
                "source_event_id",
                "shot_class",
                "subtype",
                "description",
            ],
        ),
    )
    db.execute("""
        CREATE TEMP TABLE event_context AS
        SELECT e.*, r.shot_class::VARCHAR AS shot_class, r.subtype::VARCHAR AS subtype,
               r.description::VARCHAR AS description
        FROM event e LEFT JOIN raw_event_context r
          ON e.game_id = r.game_id AND e.source_event_id = r.source_event_id
          AND e.source_refs[1].artifact_id = r.artifact_id
    """)
    db.unregister("raw_event_context")
    if (
        db.sql("SELECT count(*) FROM event_context").fetchall()[0]
        != db.sql("SELECT count(*) FROM event").fetchall()[0]
    ):
        raise ValueError(f"{source.label}: ambiguous raw context join")


def materialize(db: duckdb.DuckDBPyConnection) -> None:
    db.execute(f"""
        CREATE TEMP TABLE stint_ledger AS
        SELECT s.*, h.player_ids AS home_players, a.player_ids AS away_players
        FROM stint s
        JOIN lineup h ON (s.game_id, s.stream_revision, s.home_lineup_id) =
                         (h.game_id, h.stream_revision, h.lineup_id)
        JOIN lineup a ON (s.game_id, s.stream_revision, s.away_lineup_id) =
                         (a.game_id, a.stream_revision, a.lineup_id);

        CREATE TEMP TABLE score_ledger AS SELECT * FROM score_allocation;

        CREATE TEMP TABLE attempt_ledger AS
        SELECT e.game_id, e.stream_revision, e.seq, e.team_id, e.shot_class,
               e.home_delta + e.away_delta AS points_delta,
               s.stint_seq, p.possession_seq
        FROM event_context e
        LEFT JOIN stint s ON e.game_id = s.game_id AND e.stream_revision = s.stream_revision
            AND e.period = s.period AND e.seq >= s.start_seq AND e.seq < s.end_seq
        LEFT JOIN possession p ON e.game_id = p.game_id AND e.stream_revision = p.stream_revision
            AND e.period = p.period AND e.seq >= p.start_seq AND e.seq < p.end_seq
        WHERE e.kind IN ('shot','free_throw') OR e.shot_class = 'team_heave';

        CREATE TEMP TABLE possession_segment AS
        WITH bounds AS (
            SELECT p.*, g.game_date, g.season_type, gs.observed_date,
                   greatest(coalesce(b.elapsed_ms, 0), {PERIOD_START.replace("period", "p.period")})
                       AS elapsed_from,
                   e.elapsed_ms AS elapsed_to
            FROM possession p
            JOIN game_stream gs ON (p.game_id, p.stream_revision) = (gs.game_id, gs.revision)
            JOIN game g ON (gs.game_id, gs.official_game_revision) = (g.game_id, g.revision)
            JOIN event e ON (p.game_id, p.stream_revision, p.end_seq - 1) =
                            (e.game_id, e.stream_revision, e.seq)
            LEFT JOIN event b ON (p.game_id, p.stream_revision, p.start_seq - 1) =
                                 (b.game_id, b.stream_revision, b.seq)
            WHERE p.status = 'accepted' AND gs.complete AND gs.quality = 'accepted'
        ), pieces AS (
            SELECT p.game_id, p.stream_revision, p.possession_seq, s.stint_seq, p.period,
                   p.game_date, p.season_type, p.observed_date, p.offense_team_id, p.defense_team_id,
                   s.home_lineup_id, s.away_lineup_id,
                   greatest(p.start_seq, s.start_seq) AS start_seq,
                   least(p.end_seq, s.end_seq) AS end_seq,
                   greatest(0, least(s.end_elapsed_ms, p.elapsed_to) -
                               greatest(s.start_elapsed_ms, p.elapsed_from))::BIGINT AS exposure_ms
            FROM bounds p JOIN stint_ledger s USING (game_id, stream_revision, period)
            WHERE p.start_seq < s.end_seq AND p.end_seq > s.start_seq
        ), scoring AS (
            SELECT game_id, stream_revision, possession_seq, credited_stint_seq AS stint_seq,
                   sum(points_delta)::BIGINT AS control_points
            FROM score_ledger WHERE possession_reason = 'control_possession' GROUP BY ALL
        ), attempts AS (
            SELECT game_id, stream_revision, possession_seq, stint_seq,
                   count(*) FILTER (WHERE shot_class LIKE 'ft%') AS fta,
                   count(*) FILTER (WHERE shot_class = 'fg3') AS fg3a
            FROM attempt_ledger GROUP BY ALL
        )
        SELECT p.*, coalesce(s.control_points, 0) AS control_points,
               coalesce(a.fta, 0) AS fta, coalesce(a.fg3a, 0) AS fg3a,
               CASE WHEN sum(exposure_ms) OVER w > 0
                       THEN exposure_ms / sum(exposure_ms) OVER w
                       ELSE 1.0 / count(*) OVER w END::DOUBLE AS possession_weight
        FROM pieces p LEFT JOIN scoring s USING (game_id, stream_revision, possession_seq, stint_seq)
        LEFT JOIN attempts a USING (game_id, stream_revision, possession_seq, stint_seq)
        WINDOW w AS (PARTITION BY game_id, stream_revision, possession_seq);
    """)


def verify(db: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    mismatches = db.sql("""
        WITH sums AS (
            SELECT game_id, stream_revision, possession_seq, min(start_seq) AS first_seq,
                   max(end_seq) AS last_seq, sum(end_seq - start_seq) AS covered,
                   sum(possession_weight) AS weight
            FROM possession_segment GROUP BY ALL
        )
        SELECT count(*) FROM possession p
        JOIN game_stream g ON p.game_id=g.game_id AND p.stream_revision=g.revision
        LEFT JOIN sums x ON (p.game_id,p.stream_revision,p.possession_seq)=
                            (x.game_id,x.stream_revision,x.possession_seq)
        WHERE CASE WHEN p.status = 'accepted' AND g.complete AND g.quality='accepted'
              THEN first_seq IS DISTINCT FROM p.start_seq OR last_seq IS DISTINCT FROM p.end_seq
                   OR covered IS DISTINCT FROM p.end_seq - p.start_seq
                   OR weight IS NULL OR abs(weight - 1) > 1e-12
              ELSE x.first_seq IS NOT NULL END
    """).fetchall()[0]
    if mismatches != (0,):
        raise ValueError(f"Segment ranges or weights fail reconciliation: {mismatches}")
    missing = db.sql("""
        SELECT count(*) FROM attempt_ledger WHERE stint_seq IS NULL OR shot_class IS NULL
    """).fetchall()[0]
    if missing != (0,):
        raise ValueError(f"Attempts lack class or physical stint: {missing}")

    counts = {name: db.sql(f"SELECT count(*) FROM {name}").fetchall()[0][0] for name in TABLES}
    counts["attempt_coverage"] = db.sql("""
        SELECT shot_class, count(*), count(*) FILTER (WHERE d.reason = 'eligible'),
               count(*) FILTER (WHERE d.reason = 'multiple_lineups')
        FROM attempt_ledger a LEFT JOIN possession_disposition d
        USING (game_id, stream_revision, possession_seq) GROUP BY 1 ORDER BY 1
    """).fetchall()
    counts["score_routing"] = db.sql("""
        SELECT CASE
            WHEN p.stint_seq IS NOT NULL THEN 'segment'
            WHEN a.possession_reason = 'control_possession' AND c.status = 'accepted'
                THEN 'accepted_control_outside_segment'
            WHEN a.possession_reason = 'control_possession' THEN 'nonaccepted_control'
            ELSE a.possession_reason
        END AS destination, count(*), sum(a.points_delta)
        FROM score_ledger a
        LEFT JOIN possession c USING (game_id, stream_revision, possession_seq)
        LEFT JOIN possession_segment p ON (a.game_id,a.stream_revision,a.possession_seq,
            a.credited_stint_seq) = (p.game_id,p.stream_revision,p.possession_seq,p.stint_seq)
            AND a.possession_reason = 'control_possession'
        GROUP BY 1 ORDER BY 1
    """).fetchall()
    if db.sql("""
        WITH actual AS (
            SELECT game_id,stream_revision,sum(control_points) AS points,
                   sum(fta) AS fta,sum(fg3a) AS fg3a
            FROM possession_segment GROUP BY ALL
        ), expected_points AS (
            SELECT p.game_id,p.stream_revision,sum(s.points_delta) AS points
            FROM possession_segment p
            JOIN score_ledger s ON (p.game_id,p.stream_revision,p.possession_seq,p.stint_seq)
                = (s.game_id,s.stream_revision,s.possession_seq,s.credited_stint_seq)
            WHERE s.possession_reason = 'control_possession' GROUP BY ALL
        ), expected_attempts AS (
            SELECT p.game_id,p.stream_revision,
                   count(*) FILTER (WHERE a.shot_class LIKE 'ft%') AS fta,
                   count(*) FILTER (WHERE a.shot_class = 'fg3') AS fg3a
            FROM possession_segment p JOIN attempt_ledger a
                USING (game_id,stream_revision,possession_seq,stint_seq) GROUP BY ALL
        )
        SELECT count(*) FROM actual x
        LEFT JOIN expected_points p USING (game_id,stream_revision)
        LEFT JOIN expected_attempts a USING (game_id,stream_revision)
        WHERE x.points <> coalesce(p.points,0) OR x.fta <> coalesce(a.fta,0)
            OR x.fg3a <> coalesce(a.fg3a,0)
    """).fetchall()[0] != (0,):
        raise ValueError("Segment control points or attempts differ from their event ledgers")
    return counts


def build_season(source: SeasonSource, data: Path, output: Path) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    destination = output / source.label
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=output) as stage, duckdb.connect() as db:
        db.execute("SET threads = 2")
        canonical_views(db, data, source)
        raw_context(db, data, source)
        materialize(db)
        counts = verify(db)
        target = Path(stage) / source.label
        target.mkdir()
        digests = {}
        for name, order in TABLES.items():
            path = target / f"{name}.parquet"
            db.execute(f"COPY (SELECT * FROM {name} ORDER BY {order}) TO {_quote(str(path))}")
            digests[name] = _sha256(path)
        receipt = {
            "version": VERSION,
            "pilot_manifest_sha256": source.pilot_manifest_sha256,
            "row_manifest_sha256": source.row_manifest_sha256,
            "counts": counts,
            "output_sha256": digests,
        }
        (target / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
        target.rename(destination)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="+")
    args = parser.parse_args()
    sources = {s.year: s for s in season_sources()}
    for year in args.seasons or sources:
        receipt = build_season(sources[year], args.data, args.output)
        print(year, json.dumps(receipt["counts"]), flush=True)


if __name__ == "__main__":
    main()
