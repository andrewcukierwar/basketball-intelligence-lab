"""Retrospective per-defender-game BoxScoreMatchupsV3 features (#486)."""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.data.mirror_capture import sha256_path
from bil.features.defensive_tracking import Tier
from bil.models.lebron.luck import _box_paths, _quote
from bil.models.tracking_spm import tracking_pins

ROOT = Path(__file__).resolve().parents[3]
REFRESH = "defensive-tracking-refresh-2026-11-29"
COUNTS = {
    "switches": "switches_on",
    "help_blocks": "help_blocks",
    "help_fga": "help_field_goals_attempted",
    "help_fgm": "help_field_goals_made",
    "three_fga": "matchup_three_pointers_attempted",
    "three_fgm": "matchup_three_pointers_made",
    "fga": "matchup_field_goals_attempted",
    "fgm": "matchup_field_goals_made",
    "assists": "matchup_assists",
    "potential_assists": "matchup_potential_assists",
    "fouls": "shooting_fouls",
    "fta": "matchup_free_throws_attempted",
    "tov": "matchup_turnovers",
}
RATES = {
    "difficulty_rating": ("rating_weighted", "rating_pp", 1),
    "difficulty_usage": ("usage_weighted", "usage_pp", 1),
    "difficulty_creation": ("creation_weighted", "creation_pp", 1),
    "difficulty_time": ("rating_time_weighted", "rating_time", 1),
    "star_share": ("star_pp", "usage_pp", 1),
    "guard_share": ("guard_pp", "position_pp", 1),
    "forward_share": ("forward_pp", "position_pp", 1),
    "center_share": ("center_pp", "position_pp", 1),
    "switch_rate": ("switches", "switches_pp", 100),
    "help_fga_rate": ("help_fga", "help_fga_pp", 100),
    "help_blocks_rate": ("help_blocks", "help_blocks_pp", 100),
    "help_fg_pct": ("help_fgm", "help_fga", 1),
    "two_fga_rate": ("two_fga", "two_fga_pp", 100),
    "two_fg_pct": ("two_fgm", "two_fga", 1),
    "three_fga_rate": ("three_fga", "three_fga_pp", 100),
    "three_fg_pct": ("three_fgm", "three_fga", 1),
    "assist_rate": ("assists", "assists_pp", 100),
    "potential_assist_rate": ("potential_assists", "potential_assists_pp", 100),
    "foul_rate": ("fouls", "fouls_pp", 100),
    "fta_rate": ("fta", "fta_pp", 100),
    "tov_rate": ("tov", "tov_pp", 100),
    "mfg_pct": ("fgm", "fga", 1),
}


def exposure_gate(exposure: NDArray[np.float64], pseudo: float = 500) -> NDArray[np.float64]:
    """Scale the correction only. A zero-exposure player retains their exact box prior."""
    if not np.isfinite(pseudo) or pseudo <= 0:
        raise ValueError("pseudo-exposure must be positive and finite")
    exposure = np.where(np.isfinite(exposure) & (exposure > 0), exposure, 0)
    return exposure / (exposure + pseudo)


def matchup_rates(counts: pd.DataFrame) -> pd.DataFrame:
    """Compute rates from per-game or pooled counts without replacing unsupported values."""
    result = pd.DataFrame(index=counts.index)
    for name, (numerator, denominator, scale) in RATES.items():
        result[name] = (
            counts[numerator] * scale / counts[denominator].where(counts[denominator] > 0)
        )
    positions = result[["guard_share", "forward_share", "center_share"]]
    result["versatility"] = 1 - positions.pow(2).sum(axis=1, min_count=3)
    return result


def source_path(raw: Path, season: int) -> tuple[Path, str]:
    historical = tracking_pins()
    if season in historical:
        name, digest, _ = historical[season]
        return raw / "defensive-tracking-audit" / "2026-11-23" / name, digest
    with (ROOT / "docs/research/defensive-tracking-refresh-assets.csv").open() as handle:
        for row in csv.DictReader(handle):
            if row["file"] == f"game_matchups_{season + 1}.parquet":
                return raw / REFRESH / row["file"], row["sha256"]
    raise ValueError(f"No matchup pin for {season}")


def build(
    db: duckdb.DuckDBPyConnection,
    source: Path,
    box: Path,
    previous_box: Path,
    cutoff: date,
    *,
    tier: Tier = Tier.RETROSPECTIVE,
    visible_from: date | None = None,
) -> None:
    if tier != Tier.RETROSPECTIVE or visible_from is not None:
        raise ValueError("Version visibility requires a verified capture or commit receipt")
    db.read_parquet(str(box)).create_view("current_box")
    db.read_parquet(str(previous_box)).create_view("previous_box")
    db.read_parquet(str(source)).create_view("matchups")
    db.execute(
        """
        CREATE TEMP TABLE box_days AS
        SELECT lpad(game_id::VARCHAR,10,'0') AS game_id, player_id::BIGINT AS player_id,
               team_id::BIGINT AS team_id, opp_team_id::BIGINT AS opp_team_id,
               game_date::DATE AS game_date, min::DOUBLE AS minutes
        FROM current_box WHERE min > 0 AND game_date::DATE < ?
        AND left(lpad(game_id::VARCHAR,10,'0'),3) IN ('002','004','005');
        """,
        [cutoff],
    )
    db.execute("""
        CREATE TEMP TABLE opponent_history AS
        WITH days AS (
            SELECT player_id::BIGINT AS player_id, game_date::DATE AS game_date,
                   sum(off_rating * min) FILTER (WHERE off_rating IS NOT NULL) AS rating,
                   sum(min) FILTER (WHERE off_rating IS NOT NULL) AS rating_minutes,
                   sum(usg_pct * min) FILTER (WHERE usg_pct IS NOT NULL) AS usage,
                   sum(min) FILTER (WHERE usg_pct IS NOT NULL) AS usage_minutes,
                   sum(pts + 2 * ast) FILTER (WHERE pts IS NOT NULL AND ast IS NOT NULL) AS creation,
                   sum(min) FILTER (WHERE pts IS NOT NULL AND ast IS NOT NULL) AS creation_minutes
            FROM (SELECT * FROM previous_box UNION ALL BY NAME SELECT * FROM current_box)
            WHERE min > 0 AND left(lpad(game_id::VARCHAR,10,'0'),3) IN ('002','004','005')
            GROUP BY 1,2
        )
        SELECT player_id, game_date,
               CASE WHEN sum(rating_minutes) OVER w >= 100
                    THEN sum(rating) OVER w / sum(rating_minutes) OVER w END AS rating,
               CASE WHEN sum(usage_minutes) OVER w >= 100
                    THEN sum(usage) OVER w / sum(usage_minutes) OVER w END AS usage,
               CASE WHEN sum(creation_minutes) OVER w >= 100
                    THEN 36 * sum(creation) OVER w / sum(creation_minutes) OVER w END AS creation
        FROM days WINDOW w AS (PARTITION BY player_id ORDER BY game_date
          RANGE BETWEEN INTERVAL '365 days' PRECEDING AND CURRENT ROW);

        CREATE TEMP TABLE pairs AS
        SELECT m.*, b.game_date, b.player_id, b.team_id,
               h.rating, h.usage, h.creation, p.minutes AS opponent_minutes,
               CASE WHEN partial_possessions >= 0 AND isfinite(partial_possessions)
                    THEN partial_possessions END AS pp
        FROM matchups m JOIN box_days b
          ON lpad(m.game_id::VARCHAR,10,'0') = b.game_id AND m.def_person_id = b.player_id
         AND m.def_team_id = b.team_id AND m.off_team_id = b.opp_team_id
        LEFT JOIN box_days p ON p.game_id = b.game_id AND p.player_id = m.off_person_id
            AND p.team_id = m.off_team_id
        ASOF LEFT JOIN opponent_history h ON m.off_person_id = h.player_id
            AND b.game_date > h.game_date;
    """)
    if db.sql("""
        SELECT count(*) - count(DISTINCT (game_id,player_id,off_person_id))
        FROM pairs WHERE pp IS NOT NULL
    """).fetchall()[0] != (0,):
        raise ValueError("Matchup snapshot repeats a directed player/game pair")
    sums = []
    for key, field in COUNTS.items():
        valid = f"pp IS NOT NULL AND {field} >= 0 AND isfinite({field})"
        sums.extend(
            [
                f"sum({field}) FILTER (WHERE {valid}) AS {key}",
                f"sum(pp) FILTER (WHERE {valid}) AS {key}_pp",
            ]
        )
    fields = ",\n".join(sums)
    db.execute(
        f"""
        CREATE TEMP TABLE matchup_counts AS
        SELECT lpad(game_id::VARCHAR,10,'0') AS game_id, player_id, team_id,
               count(*) AS pairs, sum(pp) AS partial_possessions,
               count(*) FILTER (WHERE pp IS NULL) AS invalid_pairs,
               sum(pp*rating) AS rating_weighted, sum(pp) FILTER (WHERE rating IS NOT NULL) AS rating_pp,
               sum(pp*usage) AS usage_weighted, sum(pp) FILTER (WHERE usage IS NOT NULL) AS usage_pp,
               sum(pp*creation) AS creation_weighted,
               sum(pp) FILTER (WHERE creation IS NOT NULL) AS creation_pp,
               sum(percentage_defender_total_time*rating) FILTER (WHERE pp IS NOT NULL) AS rating_time_weighted,
               sum(percentage_defender_total_time) FILTER (WHERE rating IS NOT NULL AND pp IS NOT NULL) AS rating_time,
               sum(pp) FILTER (WHERE usage >= 0.25) AS high_usage_pp,
               sum(pp) FILTER (WHERE off_position IN ('G','F','C')) AS position_pp,
               sum(pp) FILTER (WHERE off_position = 'G') AS guard_pp,
               sum(pp) FILTER (WHERE off_position = 'F') AS forward_pp,
               sum(pp) FILTER (WHERE off_position = 'C') AS center_pp,
               sum(matchup_field_goals_attempted-matchup_three_pointers_attempted)
                   FILTER (WHERE pp IS NOT NULL AND matchup_field_goals_attempted >= matchup_three_pointers_attempted
                       AND matchup_three_pointers_attempted >= 0) AS two_fga,
               sum(matchup_field_goals_made-matchup_three_pointers_made)
                   FILTER (WHERE pp IS NOT NULL AND matchup_field_goals_made >= matchup_three_pointers_made
                       AND matchup_three_pointers_made >= 0) AS two_fgm,
               sum(pp) FILTER (WHERE pp IS NOT NULL AND matchup_field_goals_attempted >= matchup_three_pointers_attempted
                       AND matchup_three_pointers_attempted >= 0) AS two_fga_pp,
               {fields}
        FROM pairs GROUP BY ALL;
        CREATE TEMP TABLE defender_game AS
        SELECT b.*, ?::VARCHAR AS evidence_tier, ?::DATE AS visible_from,
               CASE WHEN m.pairs IS NULL THEN 'missing'
                    WHEN m.partial_possessions IS NULL THEN 'invalid'
                    WHEN m.partial_possessions = 0 THEN 'zero_exposure' ELSE 'observed' END AS status,
               m.* EXCLUDE (game_id,player_id,team_id,high_usage_pp,guard_pp,forward_pp,center_pp),
               CASE WHEN m.usage_pp > 0 THEN coalesce(high_usage_pp,0) END AS star_pp,
               CASE WHEN m.position_pp > 0 THEN coalesce(guard_pp,0) END AS guard_pp,
               CASE WHEN m.position_pp > 0 THEN coalesce(forward_pp,0) END AS forward_pp,
               CASE WHEN m.position_pp > 0 THEN coalesce(center_pp,0) END AS center_pp
        FROM box_days b LEFT JOIN matchup_counts m USING (game_id,player_id,team_id);
    """,
        [tier.value, visible_from],
    )


def build_season(raw: Path, output: Path, season: int, cutoff: date) -> dict[str, Any]:
    source, digest = source_path(raw, season)
    if sha256_path(source) != digest:
        raise ValueError(f"{source} does not match its pinned hash")
    current, _ = _box_paths(raw, season)
    previous, _ = _box_paths(raw, season - 1)
    file = output / f"{season}.parquet"
    if file.exists():
        raise FileExistsError(file)
    with duckdb.connect() as db:
        db.execute("SET threads=2")
        build(db, source, current, previous, cutoff)
        db.execute(
            f"COPY (SELECT * FROM defender_game ORDER BY game_date,game_id,player_id) TO {_quote(str(file))}"
        )
        coverage = db.sql(
            "SELECT status,count(*) FROM defender_game GROUP BY 1 ORDER BY 1"
        ).fetchall()
    return {
        "season": season,
        "cutoff": cutoff.isoformat(),
        "coverage": coverage,
        "source_sha256": digest,
        "output_sha256": sha256_path(file),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cutoff", type=date.fromisoformat, required=True)
    parser.add_argument("--seasons", type=int, nargs="+", default=list(range(2017, 2026)))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    results = [build_season(args.raw, args.output, year, args.cutoff) for year in args.seasons]
    (args.output / "manifest.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
