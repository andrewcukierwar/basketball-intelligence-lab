"""Build the additive substitution-split possession and stint ledgers (#494).

Default mode builds the canonical expanded cohort (regular season and playoffs)
from ``season_sources()``. ``--regular-continuous`` instead builds the #490
ADR-0045 regular-season-only cohort (2002, 2003, 2011, 2013) from
``regular_season_sources()``: every emitted ledger is restricted to
``season_type='regular'`` games and the receipt is stamped accordingly. The
SHA-pinned expanded registration is never modified.

    python -m bil.data.stint_split --data data --output data/processed/stint-split-v1
    python -m bil.data.stint_split --data data --output data/processed/stint-split-v1-issue490 \
        --regular-continuous --seasons 2002 2003 2011 2013
"""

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
    BOX_PINS,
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

# NOTE: bil.models.rapm.continuous_inputs is imported lazily inside
# regular_season_sources() so this data-layer module does not pull the RAPM
# stack (multiseason/scipy) into every canonical_views/raw_context consumer.

VERSION = "stint-split-v1"
TABLES = {
    "possession_segment": "game_id, stream_revision, possession_seq, stint_seq",
    "stint_ledger": "game_id, stream_revision, stint_seq",
    "attempt_ledger": "game_id, stream_revision, seq",
    "score_ledger": "game_id, stream_revision, seq, scoring_team_id",
}
CONTINUOUS_COHORT = "regular_season_continuous"
CONTINUOUS_SEASON_TYPES: tuple[str, ...] = ("regular",)
_KNOWN_SEASON_TYPES = ("regular", "playoffs")


def _season_type_filter(season_types: tuple[str, ...]) -> str:
    if not season_types or any(t not in _KNOWN_SEASON_TYPES for t in season_types):
        raise ValueError(f"unknown season_types scope: {season_types}")
    return ", ".join(_quote(t) for t in season_types)


def _continuous_manifest(registration: Path | None = None) -> dict[str, Any]:
    """The SHA-pinned continuous registration, verified against the shared pin."""
    from bil.models.rapm.continuous_inputs import REGISTRATION as _CONTINUOUS_REGISTRATION
    from bil.models.rapm.continuous_inputs import (
        REGISTRATION_SHA256 as _CONTINUOUS_REGISTRATION_SHA256,
    )

    if registration is None:
        # Prefer the repo-relative path (the luck.py convention): in CI the wheel
        # installs bil into site-packages, where the REPO_ROOT-derived absolute
        # path does not exist, but pytest runs from the checkout root.
        relative = Path("docs/research/regular-season-continuous-v1.json")
        registration = relative if relative.exists() else _CONTINUOUS_REGISTRATION
    if _sha256(registration) != _CONTINUOUS_REGISTRATION_SHA256:
        raise ValueError("regular-season continuous registration differs from its pin")
    manifest = cast(dict[str, Any], json.loads(registration.read_bytes()))
    if manifest.get("cohort") != CONTINUOUS_COHORT:
        raise ValueError(f"continuous registration cohort is not {CONTINUOUS_COHORT}")
    return manifest


def _continuous_record(year: int, registration: Path | None = None) -> dict[str, Any]:
    for item in _continuous_manifest(registration)["seasons"]:
        record = cast(dict[str, Any], item)
        if record["year"] == year:
            return record
    raise ValueError(f"season {year} is not in the {CONTINUOUS_COHORT} registration")


def continuous_box_pin(year: int, registration: Path | None = None) -> tuple[str, str, str]:
    """Box-log pin ``(snapshot, player SHA-256, team SHA-256)`` for a continuous season.

    Deliberately registration-local: ``BOX_PINS`` in ``bil.models.lebron.luck``
    has no 2002 entry, and adding one there would change frozen-loader season
    sets and break live freeze-record code hashes (e.g. bpm-freeze-v3, #505).
    The SHA-pinned continuous registration is the pin of record for 2002; where
    ``BOX_PINS`` does have the year it must agree (checked in
    ``regular_season_sources``).
    """
    record = _continuous_record(year, registration)
    box = record["box_artifact_sha256"]
    return (
        record["box_snapshot"],
        box["player_game_logs.parquet"],
        box["team_game_logs.parquet"],
    )


def continuous_box_paths(
    data: Path, year: int, registration: Path | None = None
) -> tuple[Path, Path]:
    """Verified ``(player, team)`` box-log paths for a continuous season (see pin note)."""
    record = _continuous_record(year, registration)
    snapshot, player_sha, team_sha = continuous_box_pin(year, registration)
    folder = data / "raw" / record["label"] / snapshot
    player, team = folder / "player_game_logs.parquet", folder / "team_game_logs.parquet"
    _verify(player, player_sha)
    _verify(team, team_sha)
    return player, team


def regular_season_sources(registration: Path | None = None) -> list[SeasonSource]:
    """Season sources for the #490 regular-only cohort (#497), expanded cohort untouched.

    Built solely from the SHA-pinned continuous registration
    (``docs/research/regular-season-continuous-v1.json``, pin shared with
    ``bil.models.rapm.continuous_inputs``). Each record must be regular-only;
    wherever ``BOX_PINS`` pins the year (2003, 2011, 2013) it must match the
    registration (2002 is pinned by the registration itself — see
    ``continuous_box_pin``). ``season_sources()`` is never consulted or modified.
    """
    from bil.models.rapm.continuous_inputs import SEASONS as _CONTINUOUS_SEASONS

    manifest = _continuous_manifest(registration)
    nested = manifest["nested_cohorts"][CONTINUOUS_COHORT]["seasons"]
    if sorted(nested) != sorted(_CONTINUOUS_SEASONS):
        raise ValueError(f"continuous cohort seasons differ from {_CONTINUOUS_SEASONS}: {nested}")
    sources = []
    for record in manifest["seasons"]:
        year = record["year"]
        if record.get("season_types") != list(CONTINUOUS_SEASON_TYPES):
            raise ValueError(f"{record.get('label')}: season_types must be ['regular']")
        pin = BOX_PINS.get(year)
        if pin is not None and pin != continuous_box_pin(year, registration):
            raise ValueError(f"{record.get('label')}: BOX_PINS[{year}] differs from registration")
        sources.append(
            SeasonSource(
                year,
                record["label"],
                record["pilot_build"],
                record["pilot_manifest_sha256"],
                record["row_set"],
                record["row_manifest_sha256"],
            )
        )
    if sorted(s.year for s in sources) != sorted(_CONTINUOUS_SEASONS):
        raise ValueError("continuous registration season records differ from the cohort")
    return sorted(sources, key=lambda s: s.year)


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


def materialize(db: duckdb.DuckDBPyConnection, season_types: tuple[str, ...] | None = None) -> None:
    """Materialize the four ledgers. With ``season_types`` set, every ledger is
    restricted to games of those season types (the #497 regular-only cohort);
    with ``None`` the canonical both-types build is unchanged."""
    scoped = season_types is not None
    type_list = _season_type_filter(season_types or ()) if scoped else ""
    scope_join = "JOIN scoped_games USING (game_id, stream_revision)" if scoped else ""
    bounds_filter = f"AND g.season_type IN ({type_list})" if scoped else ""
    scope_ddl = (
        f"""
        CREATE TEMP TABLE scoped_games AS
        SELECT gs.game_id, gs.revision AS stream_revision
        FROM game_stream gs
        JOIN game g ON (gs.game_id, gs.official_game_revision) = (g.game_id, g.revision)
        WHERE g.season_type IN ({type_list});
        """
        if scoped
        else ""
    )
    db.execute(f"""
        {scope_ddl}
        CREATE TEMP TABLE stint_ledger AS
        SELECT s.*, h.player_ids AS home_players, a.player_ids AS away_players
        FROM stint s
        {scope_join}
        JOIN lineup h ON (s.game_id, s.stream_revision, s.home_lineup_id) =
                         (h.game_id, h.stream_revision, h.lineup_id)
        JOIN lineup a ON (s.game_id, s.stream_revision, s.away_lineup_id) =
                         (a.game_id, a.stream_revision, a.lineup_id);

        CREATE TEMP TABLE score_ledger AS
        SELECT * FROM score_allocation {scope_join};

        CREATE TEMP TABLE attempt_ledger AS
        SELECT e.game_id, e.stream_revision, e.seq, e.team_id, e.shot_class,
               e.home_delta + e.away_delta AS points_delta,
               s.stint_seq, p.possession_seq
        FROM event_context e
        {scope_join}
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
            {bounds_filter}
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


def verify(
    db: duckdb.DuckDBPyConnection, season_types: tuple[str, ...] | None = None
) -> dict[str, Any]:
    scoped = season_types is not None
    type_list = _season_type_filter(season_types or ()) if scoped else ""
    # LEFT JOINs in both modes: an accepted possession whose stream/game row is
    # missing cannot be classified into (or out of) eligibility/scope, so it must
    # fail reconciliation rather than drop out of the count (an inner JOIN would
    # mask it, exactly as materialize's bounds would emit no segment for it).
    # Qualifying possessions (accepted, complete/accepted stream, and -- when
    # scoped -- in scope by season_type) must be exactly covered by segments;
    # every other possession must have none. (Merged resolution for #497 x main
    # remediation: HEAD's scoping/fail-closed classification composed with main's
    # CASE eligibility semantics from the M12 data-quality remediation.)
    scope_join = """
        LEFT JOIN game_stream gs ON (p.game_id, p.stream_revision) = (gs.game_id, gs.revision)
        LEFT JOIN game g ON (gs.game_id, gs.official_game_revision) = (g.game_id, g.revision)
    """
    mismatch = (
        "first_seq IS DISTINCT FROM p.start_seq OR last_seq IS DISTINCT FROM p.end_seq "
        "OR covered IS DISTINCT FROM p.end_seq - p.start_seq "
        "OR weight IS NULL OR abs(weight - 1) > 1e-12"
    )
    qualifying = "p.status = 'accepted' AND gs.complete AND gs.quality = 'accepted'" + (
        f" AND g.season_type IN ({type_list})" if scoped else ""
    )
    unclassifiable = (
        "p.status = 'accepted' AND (gs.game_id IS NULL OR g.game_id IS NULL"
        + (" OR g.season_type IS NULL" if scoped else "")
        + ")"
    )
    where_clause = (
        f"CASE WHEN {unclassifiable} THEN TRUE "
        f"WHEN {qualifying} THEN ({mismatch}) "
        f"ELSE x.first_seq IS NOT NULL END"
    )
    mismatches = db.sql(f"""
        WITH sums AS (
            SELECT game_id, stream_revision, possession_seq, min(start_seq) AS first_seq,
                   max(end_seq) AS last_seq, sum(end_seq - start_seq) AS covered,
                   sum(possession_weight) AS weight
            FROM possession_segment GROUP BY ALL
        )
        SELECT count(*) FROM possession p
        LEFT JOIN sums x USING (game_id, stream_revision, possession_seq)
        {scope_join}
        WHERE {where_clause}
    """).fetchall()[0]
    if mismatches != (0,):
        raise ValueError(f"Segment ranges or weights fail reconciliation: {mismatches}")
    missing = db.sql("""
        SELECT count(*) FROM attempt_ledger WHERE stint_seq IS NULL OR shot_class IS NULL
    """).fetchall()[0]
    if missing != (0,):
        raise ValueError(f"Attempts lack class or physical stint: {missing}")

    found_types = sorted(
        str(row[0])
        for row in db.sql("SELECT DISTINCT season_type FROM possession_segment").fetchall()
    )
    if season_types is not None and not set(found_types) <= set(season_types):
        raise ValueError(f"Segment season_types {found_types} escape the scope {season_types}")

    counts = {name: db.sql(f"SELECT count(*) FROM {name}").fetchall()[0][0] for name in TABLES}
    counts["season_types"] = found_types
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


def build_season(
    source: SeasonSource,
    data: Path,
    output: Path,
    season_types: tuple[str, ...] | None = None,
    cohort: str | None = None,
) -> dict[str, Any]:
    """Build one season. ``season_types=None`` builds both season types, so a
    regular-only source from ``regular_season_sources()`` must be paired with an
    explicit ``season_types`` scope (``main --regular-continuous`` does this);
    the scope is never inferred from the source."""
    output.mkdir(parents=True, exist_ok=True)
    destination = output / source.label
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=output) as stage, duckdb.connect() as db:
        db.execute("SET threads = 2")
        canonical_views(db, data, source)
        raw_context(db, data, source)
        materialize(db, season_types)
        counts = verify(db, season_types)
        if counts["possession_segment"] == 0:
            raise ValueError(f"{source.label}: no possession segments in scope {season_types}")
        if season_types is not None and counts["season_types"] != sorted(set(season_types)):
            raise ValueError(
                f"{source.label}: segment season_types {counts['season_types']} "
                f"differ from the requested scope {sorted(set(season_types))}"
            )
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
            "season_types": counts["season_types"],
            "counts": counts,
            "output_sha256": digests,
        }
        if cohort is not None:
            receipt["cohort"] = cohort
        (target / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
        target.rename(destination)
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seasons", type=int, nargs="+")
    parser.add_argument(
        "--regular-continuous",
        action="store_true",
        help=(
            "build the #490 regular-season-only cohort (2002, 2003, 2011, 2013) from "
            "regular_season_sources() instead of the expanded cohort; emit to a new "
            "output directory such as data/processed/stint-split-v1-issue490"
        ),
    )
    args = parser.parse_args()
    if args.regular_continuous:
        sources = {s.year: s for s in regular_season_sources()}
        season_types: tuple[str, ...] | None = CONTINUOUS_SEASON_TYPES
        cohort: str | None = CONTINUOUS_COHORT
    else:
        sources = {s.year: s for s in season_sources()}
        season_types = None
        cohort = None
    for year in args.seasons or sources:
        if year not in sources:
            raise ValueError(f"season {year} is not in this registry; available: {sorted(sources)}")
        receipt = build_season(sources[year], args.data, args.output, season_types, cohort)
        print(year, json.dumps(receipt["counts"]), flush=True)


if __name__ == "__main__":
    main()
