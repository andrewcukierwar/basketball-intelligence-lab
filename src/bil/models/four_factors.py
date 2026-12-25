"""JALEN's ratings as Dean Oliver's four factors that add up exactly (#916, ADR-0119).

**Original.** Every possession's points split into shooting, turnovers, rebounding and free throws.
Each factor is rated on its own with the box prior and daily filter of ``bil_xrapm_pure``. The four
are then sized, and what they leave of a player's published rating is shared out by fixed weights.
The published rating does not change, so neither does any forecast.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models import bil_joint as joint
from bil.models import bil_xrapm_pure as pure

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

FACTORS = ("shooting", "turnovers", "rebounding", "free_throws")
SHOT_VALUE = 1.1  # points per shot; what a lost or an extra chance is worth
FREE_THROW_SHOTS = 0.44  # shots one free throw stands for

# One possession's noise, and the filter's variances as a share of JALEN's.
NOISE = (7600.0, 1450.0, 1600.0, 400.0)
SPEED = (0.3, 0.3, 0.3, 0.1)

_VARIANCES = (
    "entry_offense", "entry_defense", "entry_team", "season_offense", "season_defense",
    "season_team", "day_offense", "day_defense", "day_team", "trade_offense", "trade_defense",
)  # fmt: skip


@dataclass(frozen=True)
class Rules:
    """Offense, then defense; one number per factor. Fitted on 2016-17 to 2024-25 possessions."""

    size: tuple[tuple[float, ...], ...] = ((1.05, 1.01, 1.11, 0.97), (0.84, 0.96, 0.92, 0.86))
    share: tuple[tuple[float, ...], ...] = ((0.64, 0.3, 0.05, 0.01), (0.44, 0.04, 0.4, 0.12))


RULES = Rules()


@dataclass(frozen=True)
class Counts:
    """What happened on each possession. ``known`` is false where the season has no such data."""

    known: BoolArray
    shots: FloatArray
    free_throws: FloatArray
    free_throws_made: FloatArray


def settings(factor: int) -> pure.Settings:
    """The filter's settings for one factor."""
    s = joint.SETTINGS.filter
    scaled = {k: getattr(s, k) * SPEED[factor] for k in _VARIANCES}
    return replace(s, noise=NOISE[factor], **scaled)


# --- Possessions ------------------------------------------------------------------------------------

# A make belongs to the possession its points were credited to, a miss to the only possession of the
# shooter's team that contains it. A shot without a shooter is a team heave, not an attempt.
COUNTS_SQL = """
WITH credited AS (
  SELECT game_id, stream_revision, seq, count(DISTINCT possession_seq) AS n,
         any_value(possession_seq) AS own
  FROM allocation GROUP BY ALL
), attempt AS (
  SELECT e.game_id, e.stream_revision, e.seq, e.kind,
         abs(e.home_delta + e.away_delta) > 0 AS made, any_value(c.n) AS n, any_value(c.own) AS own,
         list(p.possession_seq) FILTER (WHERE p.possession_seq IS NOT NULL) AS inside
  FROM event e
  JOIN (SELECT DISTINCT game_id, stream_revision, seq FROM actor WHERE role = 'shooter') a
    USING (game_id, stream_revision, seq)
  LEFT JOIN credited c USING (game_id, stream_revision, seq)
  LEFT JOIN possession p ON p.game_id = e.game_id AND p.stream_revision = e.stream_revision
    AND e.seq BETWEEN p.start_seq AND p.end_seq AND p.offense_team_id = e.team_id
  WHERE e.kind IN ('shot', 'free_throw')
  GROUP BY ALL
), owned AS (
  SELECT *, CASE WHEN made THEN own ELSE inside[1] END AS possession_seq FROM attempt
  WHERE CASE WHEN made THEN n = 1 AND list_contains(inside, own) ELSE len(inside) = 1 END
)
SELECT CAST(m.game_id AS BIGINT) AS game, CAST(m.possession_seq AS BIGINT) AS possession,
       count(o.seq) FILTER (WHERE o.kind = 'shot') AS shots,
       count(o.seq) FILTER (WHERE o.kind = 'free_throw') AS free_throws,
       count(o.seq) FILTER (WHERE o.kind = 'free_throw' AND o.made) AS free_throws_made
FROM model_row m LEFT JOIN owned o USING (game_id, stream_revision, possession_seq)
GROUP BY ALL
"""

BUILD_SQL = """
SELECT CAST(game_id AS BIGINT) AS game, CAST(possession_seq AS BIGINT) AS possession,
       fg3a + fg2a AS shots, fta AS free_throws, ftm AS free_throws_made
FROM read_parquet(?)
"""


def table_counts(tables: Path, rows: Path | None = None) -> dict[str, Any]:
    """Counts from one season's play-by-play tables, for the possessions in ``rows`` or for all."""
    with duckdb.connect() as db:
        for view, path in (
            ("event", tables / "event.parquet"),
            ("actor", tables / "event_actor.parquet"),
            ("possession", tables / "possession.parquet"),
            ("allocation", tables / "score_allocation.parquet"),
            ("model_row", rows / "model_row.parquet" if rows else tables / "possession.parquet"),
        ):
            name = str(path).replace("'", "''")
            db.execute(f"CREATE VIEW {view} AS SELECT * FROM read_parquet('{name}')")
        found: dict[str, Any] = db.execute(COUNTS_SQL).fetchnumpy()
    return found


def build_counts(path: Path) -> dict[str, Any]:
    """Counts from one season of the expected-points build (#352)."""
    with duckdb.connect() as db:
        found: dict[str, Any] = db.execute(BUILD_SQL, [str(path)]).fetchnumpy()
    return found


def stored_counts(path: Path) -> dict[str, Any]:
    """Counts that ``table_counts`` made earlier (``bil.features.recovered``)."""
    with duckdb.connect() as db:
        found: dict[str, Any] = db.execute(
            "SELECT * FROM read_parquet(?)", [str(path)]
        ).fetchnumpy()
    return found


def match(z: Mapping[str, Any], found: Mapping[str, Any] | None) -> Counts:
    """The panel's possessions with their counts."""
    n = len(z["game_code"])
    if found is None or not len(found["game"]):
        nothing = np.zeros(n)
        return Counts(np.zeros(n, dtype=bool), nothing, nothing, nothing)

    def key(game: Any, possession: Any) -> IntArray:
        out: IntArray = np.asarray(game, np.int64) * 10_000 + np.asarray(possession, np.int64)
        return out

    have = key(found["game"], found["possession"])
    order = np.argsort(have)
    have = have[order]
    if (np.diff(have) == 0).any():
        raise ValueError("a possession has two rows of counts")
    want = key(z["game_code"], z["possession_seq"])
    at = np.searchsorted(have, want).clip(0, have.size - 1)
    known = have[at] == want
    shots, thrown, made = (
        np.where(known, np.asarray(found[k], np.float64)[order][at], 0.0)
        for k in ("shots", "free_throws", "free_throws_made")
    )
    return Counts(known, shots, thrown, made)


def split_points(points: FloatArray, c: Counts) -> FloatArray:
    """Points per 100 of each possession as four columns that add up to ``points``.

    With ``v`` the value of a shot: a possession without a shot or free throw loses ``v``; every
    chance beyond the first earns ``v``; free throws earn their points less the shots they stand for;
    shooting is the rest, which is points from the field less ``v`` per shot. It also holds one ``v``
    on every possession, a constant that no player's rating can see.
    """
    empty = (c.shots + c.free_throws == 0).astype(np.float64)
    trips = FREE_THROW_SHOTS * c.free_throws
    turnovers = -100 * SHOT_VALUE * empty
    rebounding = 100 * SHOT_VALUE * (c.shots + trips + empty - 1)
    free_throws = 100 * (c.free_throws_made - SHOT_VALUE * trips)
    return np.column_stack(
        [points - turnovers - rebounding - free_throws, turnovers, rebounding, free_throws]
    )


def fill(
    targets: FloatArray, readings: FloatArray, known: BoolArray, line: FloatArray
) -> FloatArray:
    """Possessions without counts get the factors that ``line`` expects from their points."""
    wide = np.column_stack([np.ones(len(readings)), readings])
    return np.where(known[:, None], targets, wide @ line)


def fill_line(targets: FloatArray, readings: FloatArray, known: BoolArray) -> FloatArray:
    """Least squares of the factors on the season's point readings. The factors' sum is exact."""
    wide = np.column_stack([np.ones(int(known.sum())), readings[known]])
    line: FloatArray = np.linalg.lstsq(wide, targets[known], rcond=None)[0]
    return line


def season_blocks(
    season: int,
    z: Mapping[str, Any],
    players: IntArray,
    shots: Mapping[tuple[int, int], float],
    found: Mapping[str, Any] | None,
    line: FloatArray | None = None,
) -> tuple[list[pure.Block], FloatArray]:
    """Daily sums with the four factors as targets, and the season's own filling line."""
    actual, luck = (z[k].astype(np.float64) for k in ("y_pp100", "y_luck_pp100"))
    third = 0.5 * (actual + luck)
    if shots:
        pairs = zip(z["game_code"].tolist(), z["possession_seq"].tolist(), strict=True)
        change = np.array([shots.get((int(g), int(q)), 0.0) for g, q in pairs])
        third = np.where(z["regular"].astype(bool), actual + 0.5 * change, third)
    readings = np.column_stack([actual, luck, third])
    c = match(z, found)
    targets = split_points(readings.mean(1), c)
    if c.known.any():
        line = fill_line(targets, readings, c.known)
    elif line is None:
        raise ValueError(f"{season} has no counts, and no line to fill them with")
    weight = joint.leverage(z["context"].astype(np.float64))
    y = fill(targets, readings, c.known, line)
    return pure.season_blocks(season, z, players, pure.daily, y, weight), line


# --- Ratings ----------------------------------------------------------------------------------------


def factor_ratings(
    blocks: Sequence[pure.Block],
    prior: Mapping[int, tuple[FloatArray, FloatArray]],
    players: IntArray,
    cutoffs: Iterable[tuple[int, int]],
    factor: int,
) -> dict[int, pure.Snapshot]:
    """One factor's ratings before each ``(season, day)``."""
    own = [replace(b, moment=b.moment[:, factor]) for b in blocks]
    box = {day: (o[:, factor], d[:, factor]) for day, (o, d) in prior.items()}
    return pure.filter_ratings(own, box, players, cutoffs, settings(factor), pure.daily)


def ledger(rating: FloatArray, pieces: FloatArray, side: int, rules: Rules = RULES) -> FloatArray:
    """Players by factors, adding up to ``rating``. ``side`` is 0 for offense and 1 for defense.

    ``pieces`` has one row a player, with NaN where the player has no factor ratings; those players
    stay NaN, because sharing out a whole rating would invent the split.
    """
    sized = pieces * np.array(rules.size[side])
    left = rating - sized.sum(1)
    out: FloatArray = sized + left[:, None] * np.array(rules.share[side])
    return out
