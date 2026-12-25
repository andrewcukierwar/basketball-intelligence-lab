"""Compare a build's lineups with the NBA's gamerotation feed (#935, #942).

No build reads that feed, except that ``v3r5`` asks it which of two namesakes a row means. Those
games are listed as ``build read rotation`` and are no independent evidence.

Example:
    uv run python scripts/rotation_audit.py BUILD_DIR MIRROR_TABLES

For each game it adds up the seconds in which a player is on court in one source but not the
other. A rotation file is listed instead of compared when it is missing, when it has a negative or
overlapping stay, or when its minutes are more than ten seconds from the NBA's own V3 box. The
build has no say in which files are left out.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from bil.data import stats_mirror

ON_COURT = """
CREATE TABLE mine AS
WITH lineups AS (
  SELECT game_id, lineup_id, unnest(player_ids)::BIGINT AS player_id FROM lineup)
SELECT s.game_id, l.player_id, s.start_elapsed_ms AS a, s.end_elapsed_ms AS b
FROM stint s JOIN lineups l
  ON l.game_id = s.game_id AND l.lineup_id IN (s.home_lineup_id, s.away_lineup_id)
WHERE s.end_elapsed_ms > s.start_elapsed_ms;
CREATE TABLE theirs AS
SELECT game_id, player_id, in_ms AS a, out_ms AS b FROM rotation SEMI JOIN mine USING (game_id);
CREATE TABLE player AS
WITH m AS (SELECT game_id, player_id, sum(b - a) AS t FROM mine GROUP BY ALL),
h AS (SELECT game_id, player_id, sum(b - a) AS t, min(b - a) AS shortest FROM theirs GROUP BY ALL),
both_on AS (
  SELECT m.game_id, m.player_id, sum(greatest(0, least(m.b, h.b) - greatest(m.a, h.a))) AS t
  FROM mine m JOIN theirs h USING (game_id, player_id) GROUP BY ALL)
SELECT game_id, player_id, coalesce(m.t, 0) AS mine, coalesce(h.t, 0) AS theirs,
  coalesce(shortest, 0) AS shortest,
  (coalesce(m.t, 0) + coalesce(h.t, 0) - 2 * coalesce(both_on.t, 0)) / 1000.0 AS apart
FROM m FULL JOIN h USING (game_id, player_id) LEFT JOIN both_on USING (game_id, player_id)
WHERE game_id IN (SELECT game_id FROM theirs);
CREATE TABLE broken AS
SELECT DISTINCT game_id FROM (
  SELECT game_id, a, b, lag(b) OVER (PARTITION BY game_id, player_id ORDER BY a) AS before
  FROM theirs) WHERE b < a OR before > a;
CREATE TABLE off_box AS
SELECT DISTINCT game_id
FROM (SELECT game_id, player_id, sum(b - a) AS t FROM theirs GROUP BY ALL) h
JOIN box USING (game_id, player_id) WHERE abs(h.t - box.played_ms) > 10000;
CREATE TABLE game AS
SELECT game_id, CASE WHEN p.game_id IS NULL THEN 'missing'
  WHEN game_id IN (SELECT game_id FROM reads) THEN 'build read rotation'
  WHEN game_id IN (SELECT game_id FROM broken) THEN 'invalid'
  WHEN game_id IN (SELECT game_id FROM off_box) THEN 'differs from the box'
  ELSE 'compared' END AS state, p.apart, p.worst
FROM (SELECT DISTINCT game_id FROM mine) LEFT JOIN (
  SELECT game_id, sum(apart) AS apart, max(apart) AS worst FROM player GROUP BY game_id) p
USING (game_id);
"""


def audit(build: Path, tables: Path) -> dict[str, object]:
    manifest = json.loads((build / "manifest.json").read_text(encoding="utf-8"))
    repaired = {row["game_id"] for row in manifest.get("recovery", {}).get("games", [])}
    with duckdb.connect() as db:
        for name in ("lineup", "stint"):
            db.read_parquet(str(build / f"{name}.parquet")).create_view(name)
        for name in ("rotation", "box"):
            stats_mirror.load(tables, name, db)
        db.read_parquet(str(build / "game_review.parquet")).create_view("game_review")
        db.execute(
            "CREATE TABLE reads AS SELECT game_id FROM game_review "
            "WHERE list_contains(strata, 'v3_rotation_name')"
        )
        db.execute(ON_COURT)
        db.execute(
            "CREATE TABLE repaired AS SELECT unnest(?::VARCHAR[]) AS game_id", [sorted(repaired)]
        )
        rows = db.execute(
            "SELECT game_id IN (SELECT game_id FROM repaired) AS r, count(*), median(apart), "
            "quantile_cont(apart, 0.99), max(worst), count(*) FILTER (worst > 10) "
            "FROM game WHERE state = 'compared' GROUP BY r ORDER BY r"
        ).fetchall()
        left_out = db.execute(
            "SELECT state, count(*), list(game_id ORDER BY game_id)[:20] FROM game "
            "WHERE state <> 'compared' GROUP BY state ORDER BY state"
        ).fetchall()
        off = db.execute(
            "SELECT game_id, worst FROM game WHERE state = 'compared' AND worst > 10 ORDER BY 1"
        ).fetchall()
    names = ("games", "median_seconds", "p99_seconds", "worst_player_seconds", "players_off_games")
    return {
        **{("repaired" if r else "untouched"): dict(zip(names, found, strict=True))
           for r, *found in rows},
        "players_off": [list(row) for row in off],
        "not_compared": {state: {"games": n, "first": some} for state, n, some in left_out},
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("build", type=Path)
    parser.add_argument("tables", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.build, args.tables), indent=2))


if __name__ == "__main__":
    main()
