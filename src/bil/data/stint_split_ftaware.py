"""Build the FT-aware v1.1 stint-split exposure output (#628).

This builder never modifies the pinned ``stint-split-v1-reviewed`` build. It
reads that build's four ledgers read-only and writes a new directory
(``stint-split-v1.1-ftaware`` by convention) in which ``possession_segment``
gains one persisted column, ``possession_weight_ftaware``. The original
``possession_weight`` column and every other column are copied unchanged, the
segment grain is identical, and the other three ledgers are byte-for-byte
copies of the v1 files.

The FT-aware share is the December replay rule from spec v1.1
(``docs/research/stint-split-possession-spec.md``, Replay exposure rule;
``scripts/stint_split_validate.py`` credited replay), persisted instead of
recomputed at fit time::

    share ∝ exposure_ms + 1000 + 4000 * fta_credited

normalised within the possession. ``fta_credited`` counts ordinary free
throws (``shot_class = 'ft'`` only) credited to the segment's stint: made free
throws follow the canonical ``credited_stint_seq`` in ``score_ledger`` and
misses follow the physical stint in ``attempt_ledger`` -- exactly the replay's
``ft`` CTE. It is *not* the segment ``fta`` column, which counts every
``ft%`` class (including technical/flagrant) at the physical stint. A credited
stint with no segment row in the possession (a handful of attempts over 19
seasons) cannot receive a share without changing the grain, so those attempts
are counted as orphans in the manifest instead of being silently dropped or
fabricating a segment.

The +1000 ms base gives every segment positive mass, so the v1 zero-clock
equal-split edge case is subsumed: a possession whose segments all have zero
exposure and zero credited FTA still splits equally. The builder keeps the v1
fallback (equal split when the normaliser is not positive) defensively.

Usage (runs from a checkout with local data; importing this module touches no
filesystem)::

    python -m bil.data.stint_split_ftaware \
        --source data/processed/stint-split-v1-reviewed \
        --data data \
        --output data/processed/stint-split-v1.1-ftaware

The output directory is refused if it already exists non-empty.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import duckdb

VERSION = "stint-split-v1.1-ftaware"
SOURCE_VERSION = "stint-split-v1"
NEW_COLUMN = "possession_weight_ftaware"
BASE_MS = 1000
FTA_MS = 4000
RULE_TEXT = (
    "possession_weight_ftaware ∝ exposure_ms + 1000 + 4000 * fta_credited, "
    "normalised within possession (game_id, stream_revision, possession_seq); "
    "fta_credited counts ordinary (shot_class='ft') free throws credited to the "
    "segment stint -- made FTs by canonical credited_stint_seq, misses by "
    "physical stint -- per the spec v1.1 replay rule. "
    "Equal split if the normaliser is not positive (v1 fallback)."
)
#: Per-possession weight-sum tolerance. The v1 verify uses 1e-12; observed
#: floating-point sums here are within ~5e-16, so 1e-9 is a loose audit bound.
WEIGHT_SUM_TOLERANCE = 1e-9
#: Minutes base tolerance from the pilot check (``bil.data.pilot_check``):
#: 2,000 ms per player, plus 1,000 ms per truncated final-minute substitution.
#: The direct check below applies only this base and *lists* exceedances; it
#: does not apply the per-substitution allowance, so a handful of rows just
#: over 2,000 ms are reported rather than hidden.
MINUTES_BASE_TOLERANCE_MS = 2000

TABLES: tuple[str, ...] = (
    "possession_segment",
    "stint_ledger",
    "attempt_ledger",
    "score_ledger",
)
#: Ledgers copied byte-for-byte (only their bytes are read from the source).
COPIED_TABLES: tuple[str, ...] = ("stint_ledger", "attempt_ledger", "score_ledger")
SEGMENT_COLUMNS: tuple[str, ...] = (
    "game_id",
    "stream_revision",
    "possession_seq",
    "stint_seq",
    "period",
    "game_date",
    "season_type",
    "observed_date",
    "offense_team_id",
    "defense_team_id",
    "home_lineup_id",
    "away_lineup_id",
    "start_seq",
    "end_seq",
    "exposure_ms",
    "control_points",
    "fta",
    "fg3a",
    "possession_weight",
)
GRAIN_ORDER = "game_id, stream_revision, possession_seq, stint_seq"

_CREDITED_SQL = """
CREATE TEMP TABLE fta_credited AS
SELECT a.game_id, a.stream_revision,
       CASE WHEN a.points_delta > 0 THEN q.possession_seq
            ELSE a.possession_seq END AS possession_seq,
       CASE WHEN a.points_delta > 0 THEN q.credited_stint_seq
            ELSE a.stint_seq END AS stint_seq,
       count(*) AS fta_credited,
       count(*) FILTER (WHERE a.points_delta > 0) AS made,
       count(*) FILTER (WHERE a.points_delta = 0) AS miss
FROM attempt_ledger a
LEFT JOIN score_ledger q
  ON (a.game_id, a.stream_revision, a.seq, a.team_id)
   = (q.game_id, q.stream_revision, q.seq, q.scoring_team_id)
 AND q.possession_reason = 'control_possession'
JOIN (SELECT DISTINCT game_id, stream_revision, possession_seq, offense_team_id
      FROM possession_segment) opp
  ON (a.game_id, a.stream_revision,
      CASE WHEN a.points_delta > 0 THEN q.possession_seq
           ELSE a.possession_seq END)
   = (opp.game_id, opp.stream_revision, opp.possession_seq)
 AND a.team_id = opp.offense_team_id
WHERE a.shot_class = 'ft'
GROUP BY ALL
"""

_ENRICHED_SQL = """
CREATE TEMP TABLE enriched AS
SELECT s.*, coalesce(c.fta_credited, 0) AS fta_credited_calc,
       (coalesce(s.exposure_ms, 0) + 1000
        + 4000 * coalesce(c.fta_credited, 0))::DOUBLE AS ft_numerator
FROM possession_segment s
LEFT JOIN fta_credited c
  USING (game_id, stream_revision, possession_seq, stint_seq)
"""


def sha256_file(path: Path) -> str:
    """SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ftaware_shares(exposure_ms: Sequence[int], fta_credited: Sequence[int]) -> list[float]:
    """FT-aware shares for one possession: ``ms + 1000 + 4000*fta``, normalised.

    Pure function used by the tests; the builder applies the same formula in
    SQL. Falls back to an equal split when the normaliser is not positive
    (with the +1000 base that can only happen for an empty input, but the
    fallback mirrors the v1 stored-weight rule).
    """
    if len(exposure_ms) != len(fta_credited):
        raise ValueError("exposure_ms and fta_credited must have the same length")
    if any(ms < 0 for ms in exposure_ms) or any(fta < 0 for fta in fta_credited):
        raise ValueError("exposure_ms and fta_credited must be non-negative")
    if not exposure_ms:
        return []
    numerators = [
        float(ms + BASE_MS + FTA_MS * fta)
        for ms, fta in zip(exposure_ms, fta_credited, strict=True)
    ]
    total = sum(numerators)
    if total <= 0:
        return [1.0 / len(numerators)] * len(numerators)
    return [value / total for value in numerators]


def _sql_literal(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _read_json(path: Path) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(path.read_bytes()))


def _fetchone(db: duckdb.DuckDBPyConnection, sql: str) -> tuple[Any, ...]:
    rows = db.sql(sql).fetchall()
    if not rows:
        raise ValueError(f"query returned no row: {sql[:80]}")
    return rows[0]


def _season_label(value: str) -> str:
    """Normalise a season argument: ``2019`` and ``2019-20`` both -> ``2019-20``."""
    if len(value) == 4 and value.isdigit():
        year = int(value)
        return f"{year}-{(year + 1) % 100:02d}"
    return value


def _validate_source_season(season_dir: Path) -> tuple[dict[str, str], str]:
    """Check a v1 season dir against its own manifest; return (hashes, manifest hash).

    Fail-closed: the season must carry a ``stint-split-v1`` manifest whose
    ``output_sha256`` covers exactly the four ledgers and matches the files.
    """
    manifest_path = season_dir / "manifest.json"
    if not season_dir.is_dir() or not manifest_path.is_file():
        raise FileNotFoundError(f"{season_dir}: not a v1 season directory with manifest.json")
    manifest = _read_json(manifest_path)
    if manifest.get("version") != SOURCE_VERSION:
        raise ValueError(
            f"{season_dir}: source version {manifest.get('version')!r} "
            f"is not {SOURCE_VERSION!r}; refusing to build from it"
        )
    listed = manifest.get("output_sha256")
    if not isinstance(listed, dict) or set(listed) != set(TABLES):
        raise ValueError(f"{season_dir}: source manifest output_sha256 must cover {TABLES}")
    hashes: dict[str, str] = {}
    for name in TABLES:
        path = season_dir / f"{name}.parquet"
        if not path.is_file():
            raise FileNotFoundError(path)
        actual = sha256_file(path)
        if actual != listed[name]:
            raise ValueError(
                f"{path} SHA-256 {actual} differs from the v1 manifest pin {listed[name]}"
            )
        hashes[name] = actual
    return hashes, sha256_file(manifest_path)


def _segment_columns(path: Path) -> list[str]:
    with duckdb.connect() as db:
        rows = db.sql(f"DESCRIBE SELECT * FROM read_parquet({_sql_literal(path)})").fetchall()
    return [str(row[0]) for row in rows]


def _check_duplicate_score_join(db: duckdb.DuckDBPyConnection) -> None:
    """Refuse if a made ordinary FT matches more than one control score row.

    The credited-FTA join would otherwise multiply that attempt. The replay
    makes the same join; on the pinned build every made FT matches at most
    one control allocation, so this guard is expected never to fire there.
    """
    row = _fetchone(
        db,
        """
        SELECT count(*) FROM (
            SELECT a.game_id, a.stream_revision, a.seq, count(q.seq) AS n
            FROM attempt_ledger a
            LEFT JOIN score_ledger q
              ON (a.game_id, a.stream_revision, a.seq, a.team_id)
               = (q.game_id, q.stream_revision, q.seq, q.scoring_team_id)
             AND q.possession_reason = 'control_possession'
            WHERE a.shot_class = 'ft' AND a.points_delta > 0
            GROUP BY ALL HAVING n > 1
        )
        """,
    )
    if int(row[0]) != 0:
        raise ValueError(
            f"{row[0]} made ordinary FT(s) match multiple control score rows; "
            "credited-FTA join would miscount them"
        )


def _reconciliation(db: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Reconciliation aggregates over the enriched source segments."""
    row = _fetchone(
        db,
        """
        WITH weighted AS (
            SELECT *,
                   CASE WHEN sum(ft_numerator) OVER w > 0
                        THEN ft_numerator / sum(ft_numerator) OVER w
                        ELSE 1.0 / count(*) OVER w END AS w_ft
            FROM enriched
            WINDOW w AS (PARTITION BY game_id, stream_revision, possession_seq)
        )
        SELECT count(*),
               count(DISTINCT (game_id, stream_revision, possession_seq)),
               sum(possession_weight), sum(w_ft),
               max(abs(w_ft - possession_weight)),
               count(*) FILTER (WHERE w_ft IS DISTINCT FROM possession_weight),
               count(*) FILTER (WHERE possession_weight = 0),
               count(*) FILTER (WHERE possession_weight = 0 AND w_ft > 0),
               count(*) FILTER (WHERE possession_weight = 0 AND fta > 0),
               coalesce(sum(fta) FILTER (WHERE possession_weight = 0), 0),
               count(*) FILTER (WHERE possession_weight = 0 AND fta_credited_calc > 0),
               coalesce(sum(fta_credited_calc) FILTER (WHERE possession_weight = 0), 0),
               coalesce(sum(w_ft) FILTER (WHERE possession_weight = 0), 0.0),
               coalesce(sum(fta_credited_calc), 0),
               count(*) FILTER (WHERE fta_credited_calc <> fta)
        FROM weighted
        """,
    )
    errors = _fetchone(
        db,
        """
        WITH weighted AS (
            SELECT *,
                   CASE WHEN sum(ft_numerator) OVER w > 0
                        THEN ft_numerator / sum(ft_numerator) OVER w
                        ELSE 1.0 / count(*) OVER w END AS w_ft
            FROM enriched
            WINDOW w AS (PARTITION BY game_id, stream_revision, possession_seq)
        ), per_possession AS (
            SELECT sum(w_ft) AS sum_ft, sum(possession_weight) AS sum_v1,
                   count(*) AS n_segments
            FROM weighted
            GROUP BY game_id, stream_revision, possession_seq
        )
        SELECT max(abs(sum_ft - 1)), max(abs(sum_v1 - 1)),
               count(*) FILTER (WHERE n_segments = 1)
        FROM per_possession
        """,
    )
    orphan = _fetchone(
        db,
        """
        SELECT count(*), coalesce(sum(c.fta_credited), 0),
               coalesce(sum(c.made), 0), coalesce(sum(c.miss), 0)
        FROM fta_credited c
        WHERE NOT EXISTS (
            SELECT 1 FROM possession_segment s
            WHERE s.game_id = c.game_id AND s.stream_revision = c.stream_revision
              AND s.possession_seq = c.possession_seq AND s.stint_seq = c.stint_seq
        )
        """,
    )
    segments = int(row[0])
    changed = int(row[5])
    return {
        "segments": segments,
        "possessions": int(row[1]),
        "possession_weight_sum": float(row[2]),
        "possession_weight_ftaware_sum": float(row[3]),
        "weight_sum_max_abs_error_ftaware": float(errors[0]),
        "weight_sum_max_abs_error_v1": float(errors[1]),
        "changed_weight_segments": changed,
        "unchanged_weight_segments": segments - changed,
        "max_abs_weight_change": float(row[4]),
        "zero_weight_v1_segments": int(row[6]),
        "zero_weight_v1_now_positive_segments": int(row[7]),
        "zero_weight_v1_physical_fta_segments": int(row[8]),
        "zero_weight_v1_physical_fta": int(row[9]),
        "zero_weight_v1_credited_fta_segments": int(row[10]),
        "zero_weight_v1_credited_fta": int(row[11]),
        "zero_weight_v1_ftaware_weight_mass": float(row[12]),
        "fta_credited_matched_to_segment": int(row[13]),
        "segments_credited_differs_from_physical_fta": int(row[14]),
        "fta_credited_orphan_groups": int(orphan[0]),
        "fta_credited_orphan_attempts": int(orphan[1]),
        "fta_credited_orphan_made": int(orphan[2]),
        "fta_credited_orphan_miss": int(orphan[3]),
        "single_segment_possessions": int(errors[2]),
    }


def direct_check(
    stint_ledger_path: Path, score_ledger_path: Path, box_player_logs_path: Path
) -> dict[str, Any]:
    """Rebuild per-game player minutes and +/- from split ledgers vs the box.

    Minutes sum stint durations (``end_elapsed_ms - start_elapsed_ms``) over
    the players in ``stint_ledger``; plus/minus sums ``score_ledger`` points
    signed by the player's team (the lineup-id prefix before ``:``) over the
    credited stint. Canonical values are the official box logs
    (``round(min * 60000)`` ms and box ``plus_minus``), restricted to games
    present in the stint ledger -- the scope the split build covers.
    """
    with duckdb.connect() as db:
        db.execute(
            f"CREATE VIEW stint_ledger AS SELECT * FROM "
            f"read_parquet({_sql_literal(stint_ledger_path)})"
        )
        db.execute(
            f"CREATE VIEW score_ledger AS SELECT * FROM "
            f"read_parquet({_sql_literal(score_ledger_path)})"
        )
        db.execute(
            f"CREATE VIEW player_box AS SELECT * FROM "
            f"read_parquet({_sql_literal(box_player_logs_path)})"
        )
        db.execute("""
            CREATE TEMP TABLE on_court AS
            SELECT game_id, stream_revision, stint_seq,
                   unnest(home_players) AS player_id,
                   split_part(home_lineup_id, ':', 1) AS team_id,
                   (end_elapsed_ms - start_elapsed_ms) AS duration
            FROM stint_ledger
            UNION ALL
            SELECT game_id, stream_revision, stint_seq,
                   unnest(away_players),
                   split_part(away_lineup_id, ':', 1),
                   (end_elapsed_ms - start_elapsed_ms)
            FROM stint_ledger
        """)
        db.execute("""
            CREATE TEMP TABLE derived AS
            SELECT m.game_id, m.player_id, m.team_id, m.minutes_ms,
                   coalesce(p.plus_minus, 0) AS plus_minus
            FROM (
                SELECT game_id, CAST(player_id AS VARCHAR) AS player_id,
                       max(team_id) AS team_id, sum(duration) AS minutes_ms
                FROM on_court GROUP BY ALL
            ) m
            LEFT JOIN (
                SELECT o.game_id, CAST(o.player_id AS VARCHAR) AS player_id,
                       sum(CASE WHEN a.scoring_team_id = o.team_id
                                THEN a.points_delta ELSE -a.points_delta END) AS plus_minus
                FROM score_ledger a
                JOIN on_court o
                  ON a.game_id = o.game_id
                 AND a.stream_revision = o.stream_revision
                 AND a.credited_stint_seq = o.stint_seq
                GROUP BY ALL
            ) p USING (game_id, player_id)
        """)
        db.execute("""
            CREATE TEMP TABLE box AS
            SELECT lpad(cast(game_id AS VARCHAR), 10, '0') AS game_id,
                   cast(player_id AS VARCHAR) AS player_id,
                   cast(team_id AS VARCHAR) AS team_id,
                   round(min * 60000) AS box_minutes_ms,
                   plus_minus AS box_plus_minus
            FROM player_box
            WHERE lpad(cast(game_id AS VARCHAR), 10, '0')
                  IN (SELECT DISTINCT game_id FROM stint_ledger)
        """)
        agg = _fetchone(
            db,
            """
            SELECT (SELECT count(*) FROM box),
                   (SELECT count(*) FROM derived),
                   (SELECT count(*) FROM derived d
                    WHERE NOT EXISTS (SELECT 1 FROM box b
                                      WHERE b.game_id = d.game_id
                                        AND b.player_id = d.player_id)),
                   (SELECT count(*) FROM box b
                    WHERE NOT EXISTS (SELECT 1 FROM derived d
                                      WHERE b.game_id = d.game_id
                                        AND b.player_id = d.player_id)),
                   coalesce(max(abs(coalesce(d.minutes_ms, 0) - b.box_minutes_ms)), 0),
                   count(*) FILTER (
                       WHERE abs(coalesce(d.minutes_ms, 0) - b.box_minutes_ms) > 2000),
                   count(*) FILTER (
                       WHERE abs(coalesce(d.minutes_ms, 0) - b.box_minutes_ms) > 60000),
                   coalesce(max(abs(coalesce(d.plus_minus, 0) - b.box_plus_minus)), 0),
                   count(*) FILTER (
                       WHERE coalesce(d.plus_minus, 0) <> b.box_plus_minus),
                   count(*) FILTER (WHERE d.team_id IS DISTINCT FROM b.team_id)
            FROM box b
            LEFT JOIN derived d USING (game_id, player_id)
            """,
        )
        worst_minutes = db.sql("""
            SELECT b.game_id, b.player_id, b.box_minutes_ms, d.minutes_ms,
                   abs(coalesce(d.minutes_ms, 0) - b.box_minutes_ms) AS abs_diff_ms
            FROM box b LEFT JOIN derived d USING (game_id, player_id)
            WHERE abs(coalesce(d.minutes_ms, 0) - b.box_minutes_ms) > 2000
            ORDER BY abs_diff_ms DESC, b.game_id, b.player_id
            LIMIT 5
        """).fetchall()
        worst_pm = db.sql("""
            SELECT b.game_id, b.player_id, b.box_plus_minus, d.plus_minus,
                   abs(coalesce(d.plus_minus, 0) - b.box_plus_minus) AS abs_diff
            FROM box b LEFT JOIN derived d USING (game_id, player_id)
            WHERE coalesce(d.plus_minus, 0) <> b.box_plus_minus
            ORDER BY abs_diff DESC, b.game_id, b.player_id
            LIMIT 5
        """).fetchall()
    max_minutes_ms = float(agg[4])
    return {
        "status": "ok",
        "box_rows_compared": int(agg[0]),
        "derived_player_game_rows": int(agg[1]),
        "derived_not_in_box": int(agg[2]),
        "box_not_in_derived": int(agg[3]),
        "minutes_max_abs_diff_ms": max_minutes_ms,
        "minutes_max_abs_diff_minutes": max_minutes_ms / 60000.0,
        "minutes_rows_over_base_tolerance": int(agg[5]),
        "minutes_rows_over_60s": int(agg[6]),
        "plus_minus_max_abs_diff": int(agg[7]),
        "plus_minus_mismatch_rows": int(agg[8]),
        "team_mismatch_rows": int(agg[9]),
        "tolerance": {
            "plus_minus": "exact (0)",
            "minutes_ms_base": MINUTES_BASE_TOLERANCE_MS,
            "minutes_note": (
                "Pilot allowance is 2000 ms + 1000 ms per truncated final-minute "
                "substitution; this check applies only the 2000 ms base and lists "
                "exceedances in worst_minutes instead of applying the allowance."
            ),
        },
        "worst_minutes": [
            {
                "game_id": str(r[0]),
                "player_id": str(r[1]),
                "box_minutes_ms": float(r[2]),
                "derived_minutes_ms": None if r[3] is None else float(r[3]),
                "abs_diff_ms": float(r[4]),
            }
            for r in worst_minutes
        ],
        "worst_plus_minus": [
            {
                "game_id": str(r[0]),
                "player_id": str(r[1]),
                "box_plus_minus": int(r[2]),
                "derived_plus_minus": None if r[3] is None else int(r[3]),
                "abs_diff": int(r[4]),
            }
            for r in worst_pm
        ],
    }


def build_season(
    source_season_dir: Path,
    season_output_dir: Path,
    *,
    box_player_logs: Path | None = None,
) -> dict[str, Any]:
    """Build one FT-aware season from a v1 season dir (read-only) into a new dir.

    ``season_output_dir`` must not already exist. Returns the season manifest.
    """
    season = source_season_dir.name
    if season_output_dir.exists():
        raise FileExistsError(season_output_dir)
    source_hashes, source_manifest_sha = _validate_source_season(source_season_dir)
    segment_columns = _segment_columns(source_season_dir / "possession_segment.parquet")
    if segment_columns != list(SEGMENT_COLUMNS):
        raise ValueError(
            f"{season}: possession_segment columns {segment_columns} "
            f"differ from the v1 schema {list(SEGMENT_COLUMNS)}"
        )
    parent = season_output_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage_root = Path(tempfile.mkdtemp(prefix=f".{season}.tmp-", dir=parent))
    stage = stage_root / season
    stage.mkdir()
    try:
        with duckdb.connect() as db:
            for name in ("possession_segment", "attempt_ledger", "score_ledger"):
                db.execute(
                    f"CREATE VIEW {name} AS SELECT * FROM "
                    f"read_parquet({_sql_literal(source_season_dir / f'{name}.parquet')})"
                )
            _check_duplicate_score_join(db)
            db.execute(_CREDITED_SQL)
            db.execute(_ENRICHED_SQL)
            reconciliation = _reconciliation(db)
            if float(reconciliation["weight_sum_max_abs_error_ftaware"]) > WEIGHT_SUM_TOLERANCE:
                raise ValueError(
                    f"{season}: FT-aware weight sums deviate by "
                    f"{reconciliation['weight_sum_max_abs_error_ftaware']} "
                    f"> {WEIGHT_SUM_TOLERANCE}"
                )
            counts: dict[str, int] = {}
            columns_sql = ", ".join(SEGMENT_COLUMNS)
            db.execute(f"""
                COPY (
                    SELECT {columns_sql},
                           CASE WHEN sum(ft_numerator) OVER w > 0
                                THEN ft_numerator / sum(ft_numerator) OVER w
                                ELSE 1.0 / count(*) OVER w END AS possession_weight_ftaware
                    FROM enriched
                    WINDOW w AS (PARTITION BY game_id, stream_revision, possession_seq)
                    ORDER BY {GRAIN_ORDER}
                ) TO {_sql_literal(stage / "possession_segment.parquet")}
            """)
        for name in COPIED_TABLES:
            shutil.copyfile(source_season_dir / f"{name}.parquet", stage / f"{name}.parquet")
        # The three copied ledgers plus the rewritten segment file must carry
        # exactly the source row counts, and every original segment column
        # must be identical row-for-row.
        with duckdb.connect() as db:
            for name in TABLES:
                db.execute(
                    f"CREATE VIEW out_{name} AS SELECT * FROM "
                    f"read_parquet({_sql_literal(stage / f'{name}.parquet')})"
                )
                counts[name] = int(_fetchone(db, f"SELECT count(*) FROM out_{name}")[0])
            db.execute(
                f"CREATE VIEW src_segment AS SELECT * FROM "
                f"read_parquet({_sql_literal(source_season_dir / 'possession_segment.parquet')})"
            )
            cols = ", ".join(SEGMENT_COLUMNS)
            mismatch = _fetchone(
                db,
                f"""
                SELECT count(*) FROM (
                    (SELECT {cols} FROM src_segment EXCEPT ALL
                     SELECT {cols} FROM out_possession_segment)
                    UNION ALL
                    (SELECT {cols} FROM out_possession_segment EXCEPT ALL
                     SELECT {cols} FROM src_segment)
                )
                """,
            )
            if int(mismatch[0]) != 0:
                raise ValueError(
                    f"{season}: output original columns differ from source on {mismatch[0]} rows"
                )
        if box_player_logs is not None:
            season_direct: dict[str, Any] = direct_check(
                stage / "stint_ledger.parquet",
                stage / "score_ledger.parquet",
                box_player_logs,
            )
        else:
            season_direct = {
                "status": "skipped",
                "reason": "no box player logs supplied",
            }
        after_hashes = {name: sha256_file(source_season_dir / f"{name}.parquet") for name in TABLES}
        if after_hashes != source_hashes:
            raise ValueError(f"{season}: source files changed during the build")
        output_hashes = {name: sha256_file(stage / f"{name}.parquet") for name in TABLES}
        manifest: dict[str, Any] = {
            "version": VERSION,
            "source_version": SOURCE_VERSION,
            "season": season,
            "rule": RULE_TEXT,
            "new_column": NEW_COLUMN,
            "source_manifest_sha256": source_manifest_sha,
            "source_sha256": source_hashes,
            "source_unchanged_after_build": True,
            "counts": counts,
            "reconciliation": reconciliation,
            "direct_check": season_direct,
            "output_sha256": output_hashes,
        }
        (stage / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        stage.rename(season_output_dir)
    except BaseException:
        shutil.rmtree(stage_root, ignore_errors=True)
        raise
    shutil.rmtree(stage_root, ignore_errors=True)
    return manifest


def _box_player_logs_for_label(label: str, data_root: Path) -> Path | None:
    """Pinned box player-logs path for a season label, or None if unavailable.

    Resolved lazily (see module docstring: import must stay filesystem-free).
    A missing snapshot file yields None (direct check skipped and recorded);
    a present file whose hash disagrees with its pin raises via ``_box_paths``.
    """
    try:
        year = int(label[:4])
    except ValueError:
        return None
    from bil.models.lebron.luck import BOX_PINS, _box_paths

    if year not in BOX_PINS:
        return None
    try:
        return _box_paths(data_root / "raw", year)[0]
    except FileNotFoundError:
        return None


def _aggregate_reconciliation(seasons: dict[str, dict[str, Any]]) -> dict[str, Any]:
    keys_sum = (
        "segments",
        "possessions",
        "changed_weight_segments",
        "unchanged_weight_segments",
        "zero_weight_v1_segments",
        "zero_weight_v1_now_positive_segments",
        "zero_weight_v1_physical_fta_segments",
        "zero_weight_v1_physical_fta",
        "zero_weight_v1_credited_fta_segments",
        "zero_weight_v1_credited_fta",
        "fta_credited_matched_to_segment",
        "segments_credited_differs_from_physical_fta",
        "fta_credited_orphan_groups",
        "fta_credited_orphan_attempts",
        "fta_credited_orphan_made",
        "fta_credited_orphan_miss",
        "single_segment_possessions",
    )
    aggregate: dict[str, Any] = {
        key: sum(int(s["reconciliation"][key]) for s in seasons.values()) for key in keys_sum
    }
    aggregate["possession_weight_sum"] = sum(
        float(s["reconciliation"]["possession_weight_sum"]) for s in seasons.values()
    )
    aggregate["possession_weight_ftaware_sum"] = sum(
        float(s["reconciliation"]["possession_weight_ftaware_sum"]) for s in seasons.values()
    )
    aggregate["weight_sum_max_abs_error_ftaware"] = max(
        float(s["reconciliation"]["weight_sum_max_abs_error_ftaware"]) for s in seasons.values()
    )
    aggregate["weight_sum_max_abs_error_v1"] = max(
        float(s["reconciliation"]["weight_sum_max_abs_error_v1"]) for s in seasons.values()
    )
    aggregate["max_abs_weight_change"] = max(
        float(s["reconciliation"]["max_abs_weight_change"]) for s in seasons.values()
    )
    aggregate["zero_weight_v1_ftaware_weight_mass"] = sum(
        float(s["reconciliation"]["zero_weight_v1_ftaware_weight_mass"]) for s in seasons.values()
    )
    return aggregate


def _aggregate_direct_check(seasons: dict[str, dict[str, Any]]) -> dict[str, Any]:
    checked = {
        label: s["direct_check"]
        for label, s in seasons.items()
        if s["direct_check"].get("status") == "ok"
    }
    skipped = [label for label, s in seasons.items() if s["direct_check"].get("status") != "ok"]
    if not checked:
        return {"status": "skipped", "seasons_checked": [], "seasons_skipped": skipped}
    worst_minutes: list[dict[str, Any]] = []
    worst_pm: list[dict[str, Any]] = []
    for label, check in checked.items():
        for row in check["worst_minutes"]:
            worst_minutes.append({"season": label, **row})
        for row in check["worst_plus_minus"]:
            worst_pm.append({"season": label, **row})
    worst_minutes.sort(key=lambda r: float(r["abs_diff_ms"]), reverse=True)
    worst_pm.sort(key=lambda r: int(r["abs_diff"]), reverse=True)
    return {
        "status": "ok" if not skipped else "partial",
        "seasons_checked": sorted(checked),
        "seasons_skipped": skipped,
        "box_rows_compared": sum(int(c["box_rows_compared"]) for c in checked.values()),
        "derived_player_game_rows": sum(
            int(c["derived_player_game_rows"]) for c in checked.values()
        ),
        "derived_not_in_box": sum(int(c["derived_not_in_box"]) for c in checked.values()),
        "box_not_in_derived": sum(int(c["box_not_in_derived"]) for c in checked.values()),
        "minutes_max_abs_diff_ms": max(
            float(c["minutes_max_abs_diff_ms"]) for c in checked.values()
        ),
        "minutes_rows_over_base_tolerance": sum(
            int(c["minutes_rows_over_base_tolerance"]) for c in checked.values()
        ),
        "minutes_rows_over_60s": sum(int(c["minutes_rows_over_60s"]) for c in checked.values()),
        "plus_minus_max_abs_diff": max(int(c["plus_minus_max_abs_diff"]) for c in checked.values()),
        "plus_minus_mismatch_rows": sum(
            int(c["plus_minus_mismatch_rows"]) for c in checked.values()
        ),
        "team_mismatch_rows": sum(int(c["team_mismatch_rows"]) for c in checked.values()),
        "tolerance": next(iter(checked.values()))["tolerance"],
        "worst_minutes": worst_minutes[:10],
        "worst_plus_minus": worst_pm[:10],
    }


def build_all(
    source_root: Path,
    output_root: Path,
    *,
    seasons: Sequence[str] | None = None,
    data_root: Path | None = None,
    skip_direct_check: bool = False,
    box_logs: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    """Build every (or the listed) v1 season into a new FT-aware output root.

    ``box_logs`` names the player logs of seasons that have no pin in ``BOX_PINS``.
    Refuses to touch a non-empty existing ``output_root``. Returns the
    top-level manifest (also written to ``output_root/manifest.json``).
    """
    if not source_root.is_dir():
        raise FileNotFoundError(source_root)
    available = sorted(
        p.name
        for p in source_root.iterdir()
        if p.is_dir() and (p / "possession_segment.parquet").is_file()
    )
    if seasons:
        labels = [_season_label(s) for s in seasons]
        missing = [label for label in labels if label not in available]
        if missing:
            raise ValueError(f"seasons not present under {source_root}: {missing}")
    else:
        labels = available
    if not labels:
        raise ValueError(f"{source_root}: no season directories found")
    if output_root.exists() and (not output_root.is_dir() or any(output_root.iterdir())):
        raise FileExistsError(
            f"Refusing to overwrite existing FT-aware output directory: {output_root}"
        )
    output_root.mkdir(parents=True, exist_ok=True)
    season_manifests: dict[str, dict[str, Any]] = {}
    for label in labels:
        box_path: Path | None = None
        if not skip_direct_check and label in (box_logs or {}):
            box_path = (box_logs or {})[label]
        elif not skip_direct_check and data_root is not None:
            box_path = _box_player_logs_for_label(label, data_root)
        season_manifests[label] = build_season(
            source_root / label, output_root / label, box_player_logs=box_path
        )
    top: dict[str, Any] = {
        "version": VERSION,
        "source_version": SOURCE_VERSION,
        "source_dir": str(source_root),
        "rule": RULE_TEXT,
        "new_column": NEW_COLUMN,
        "original_column": "possession_weight",
        "seasons": {
            label: {
                "manifest_file": f"{label}/manifest.json",
                "manifest_sha256": sha256_file(output_root / label / "manifest.json"),
                "source_sha256": manifest["source_sha256"],
                "source_manifest_sha256": manifest["source_manifest_sha256"],
                "output_sha256": manifest["output_sha256"],
                "counts": manifest["counts"],
            }
            for label, manifest in sorted(season_manifests.items())
        },
        "reconciliation": _aggregate_reconciliation(season_manifests),
        "direct_check": _aggregate_direct_check(season_manifests),
    }
    (output_root / "manifest.json").write_text(
        json.dumps(top, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return top


def verify_build(output_root: Path, source_root: Path | None = None) -> dict[str, Any]:
    """Verify an FT-aware build against its manifests (and optionally the source).

    Raises ``ValueError``/``FileNotFoundError`` on any mismatch: tampered
    manifest, tampered parquet, cross-manifest disagreement, wrong row
    counts, wrong schema, or per-possession weight sums off tolerance.
    """
    top_path = output_root / "manifest.json"
    if not top_path.is_file():
        raise FileNotFoundError(top_path)
    top = _read_json(top_path)
    if top.get("version") != VERSION:
        raise ValueError(f"{top_path}: version {top.get('version')!r} is not {VERSION!r}")
    entries = top.get("seasons")
    if not isinstance(entries, dict) or not entries:
        raise ValueError(f"{top_path}: manifest lists no seasons")
    total_segments = 0
    max_error = 0.0
    for label, entry in sorted(entries.items()):
        season_dir = output_root / label
        manifest_path = season_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(manifest_path)
        actual_manifest_sha = sha256_file(manifest_path)
        if actual_manifest_sha != entry.get("manifest_sha256"):
            raise ValueError(f"{manifest_path}: SHA-256 differs from the top-level manifest")
        season_manifest = _read_json(manifest_path)
        if season_manifest.get("version") != VERSION:
            raise ValueError(f"{manifest_path}: wrong version")
        if season_manifest.get("output_sha256") != entry.get("output_sha256"):
            raise ValueError(f"{label}: season/top output_sha256 disagree")
        if season_manifest.get("source_sha256") != entry.get("source_sha256"):
            raise ValueError(f"{label}: season/top source_sha256 disagree")
        if season_manifest.get("counts") != entry.get("counts"):
            raise ValueError(f"{label}: season/top counts disagree")
        for name in TABLES:
            path = season_dir / f"{name}.parquet"
            if not path.is_file():
                raise FileNotFoundError(path)
            actual = sha256_file(path)
            if actual != entry["output_sha256"].get(name):
                raise ValueError(f"{path}: SHA-256 differs from the manifest pin")
        columns = _segment_columns(season_dir / "possession_segment.parquet")
        if columns != [*SEGMENT_COLUMNS, NEW_COLUMN]:
            raise ValueError(f"{label}: possession_segment columns differ from the contract")
        with duckdb.connect() as db:
            for name in TABLES:
                db.execute(
                    f"CREATE VIEW v AS SELECT * FROM "
                    f"read_parquet({_sql_literal(season_dir / f'{name}.parquet')})"
                )
                count = int(_fetchone(db, "SELECT count(*) FROM v")[0])
                if count != entry["counts"].get(name):
                    raise ValueError(
                        f"{label}/{name}: row count {count} differs from manifest "
                        f"{entry['counts'].get(name)}"
                    )
                db.execute("DROP VIEW v")
            db.execute(
                f"CREATE VIEW seg AS SELECT * FROM "
                f"read_parquet({_sql_literal(season_dir / 'possession_segment.parquet')})"
            )
            err = _fetchone(
                db,
                """
                SELECT max(abs(sum_ft - 1)), max(abs(sum_v1 - 1)), count(*)
                FROM (
                    SELECT sum(possession_weight_ftaware) AS sum_ft,
                           sum(possession_weight) AS sum_v1
                    FROM seg
                    GROUP BY game_id, stream_revision, possession_seq
                )
                """,
            )
        total_segments += int(entry["counts"]["possession_segment"])
        max_error = max(max_error, float(err[0]), float(err[1]))
        if float(err[0]) > WEIGHT_SUM_TOLERANCE or float(err[1]) > WEIGHT_SUM_TOLERANCE:
            raise ValueError(f"{label}: per-possession weight sums exceed tolerance")
        if source_root is not None:
            source_hashes, source_manifest_sha = _validate_source_season(source_root / label)
            if source_hashes != entry.get("source_sha256"):
                raise ValueError(f"{label}: source hashes differ from the manifest")
            if source_manifest_sha != entry.get("source_manifest_sha256"):
                raise ValueError(f"{label}: source manifest hash differs from the manifest")
    return {
        "version": VERSION,
        "seasons": sorted(entries),
        "segments": total_segments,
        "weight_sum_max_abs_error": max_error,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("data/processed/stint-split-v1-reviewed"),
        help="pinned v1-reviewed root (read-only)",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--data",
        type=Path,
        default=Path("data"),
        help="data root holding raw box snapshots for the direct check",
    )
    parser.add_argument(
        "--seasons",
        nargs="+",
        help="season labels or start years to build (default: all under --source)",
    )
    parser.add_argument(
        "--skip-direct-check",
        action="store_true",
        help="do not resolve box logs or run the direct +/-/minutes check",
    )
    args = parser.parse_args()
    top = build_all(
        args.source,
        args.output,
        seasons=args.seasons,
        data_root=None if args.skip_direct_check else args.data,
        skip_direct_check=args.skip_direct_check,
    )
    recon = top["reconciliation"]
    print(
        json.dumps(
            {
                "seasons": sorted(top["seasons"]),
                "segments": recon["segments"],
                "possessions": recon["possessions"],
                "changed_weight_segments": recon["changed_weight_segments"],
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
