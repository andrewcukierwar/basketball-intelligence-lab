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
    "expected_three_pct": ("expected_three_makes", "expected_three_attempts", 1),
    "assist_rate": ("assists", "assists_pp", 100),
    "potential_assist_rate": ("potential_assists", "potential_assists_pp", 100),
    "foul_rate": ("fouls", "fouls_pp", 100),
    "fta_rate": ("fta", "fta_pp", 100),
    "tov_rate": ("tov", "tov_pp", 100),
    "mfg_pct": ("fgm", "fga", 1),
}
AS_OF_COUNT_COLUMNS: tuple[str, ...] = tuple(
    sorted({"partial_possessions", *(name for pair in RATES.values() for name in pair[:2])})
)
AS_OF_RATE_COLUMNS: tuple[str, ...] = (*RATES.keys(), "versatility", "three_residual_pct")
_AS_OF_DROP_COLUMNS = ("player_id", "game_date", "partial_possessions", "status", "evidence_tier")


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
    result["three_residual_pct"] = three_point_residual(counts)
    return result


def three_point_residual(counts: pd.DataFrame, *, pseudo: float = 0) -> pd.Series:
    """Observed minus shooter-expected conversion on the same defended attempts."""
    attempts = counts["expected_three_attempts"]
    made, expected = counts["three_fgm"], counts["expected_three_makes"]
    valid = (
        attempts.gt(0)
        & attempts.eq(counts["three_fga"])
        & made.ge(0)
        & made.le(attempts)
        & expected.ge(0)
        & expected.le(attempts)
    )
    return (made - expected) / (attempts + pseudo).where(valid)


def _require_columns(frame: pd.DataFrame, columns: tuple[str, ...], label: str) -> None:
    missing = [name for name in columns if name not in frame.columns]
    if missing:
        raise ValueError(f"{label} is missing required columns: {missing}")


def as_of_features(
    frame: pd.DataFrame,
    requests: pd.DataFrame,
    *,
    league_pseudo: float = 50.0,
    residual_pseudo: float = 50.0,
    window_days: int = 365,
    evidence_tier: str = Tier.RETROSPECTIVE.value,
) -> pd.DataFrame:
    """Strictly-prior trailing-window matchup rates for each (player, date) request.

    ``frame`` is a defender-game counts frame (the ``build`` output grain) with
    ``player_id``, ``game_date`` and every column in ``AS_OF_COUNT_COLUMNS``.
    ``requests`` carries ``player_id`` and ``game_date`` in the desired output
    order. Only game dates strictly before a request date and at least
    ``window_days`` before it contribute, for both the player history and the
    league-mean conversion denominators. The league window ends the day before
    the request. Conversion rates shrink toward that prior league mean with
    ``league_pseudo`` attempts; the 3P residual uses ``residual_pseudo``.

    Returns one row per request, in request order, with ``player_id``,
    ``game_date``, every rate in ``AS_OF_RATE_COLUMNS``, the window
    ``partial_possessions`` exposure, a ``status`` (``missing`` when no game
    falls in the window, ``invalid`` when games fall in the window but expose
    no usable partial possessions, ``zero_exposure`` for a known exact zero,
    otherwise ``observed``) and ``evidence_tier`` (the tier of the latest
    in-window game when the frame carries one, else ``evidence_tier``).
    """
    if not np.isfinite(league_pseudo) or league_pseudo < 0:
        raise ValueError("league_pseudo must be finite and non-negative")
    if not np.isfinite(residual_pseudo) or residual_pseudo < 0:
        raise ValueError("residual_pseudo must be finite and non-negative")
    if window_days <= 0:
        raise ValueError("window_days must be positive")
    _require_columns(frame, ("player_id", "game_date", *AS_OF_COUNT_COLUMNS), "frame")
    _require_columns(requests, ("player_id", "game_date"), "requests")
    requests = requests.copy()
    requests["game_date"] = pd.to_datetime(requests["game_date"]).astype("datetime64[us]")
    requests["player_id"] = requests["player_id"].astype("int64")
    missing_rates = pd.DataFrame(
        {name: np.full(len(requests), np.nan) for name in AS_OF_RATE_COLUMNS}
    )
    if len(frame) == 0 or len(requests) == 0:
        output = pd.DataFrame(
            {"player_id": requests["player_id"].to_numpy(), "game_date": requests["game_date"]}
        )
        return pd.concat(
            [
                output,
                missing_rates,
                pd.DataFrame(
                    {
                        "partial_possessions": np.full(len(requests), np.nan),
                        "status": ["missing"] * len(requests),
                        "evidence_tier": [evidence_tier] * len(requests),
                    }
                ),
            ],
            axis=1,
        ).reset_index(drop=True)
    counts_frame = frame.copy()
    counts_frame["game_date"] = pd.to_datetime(counts_frame["game_date"]).astype("datetime64[us]")
    counts_frame["player_id"] = counts_frame["player_id"].astype("int64")
    days = counts_frame.groupby(["player_id", "game_date"], as_index=False)[
        list(AS_OF_COUNT_COLUMNS)
    ].sum(min_count=1)
    days["_present"] = 1.0
    days = days.sort_values(["player_id", "game_date"])
    history = pd.concat(
        [
            days[["player_id", "game_date"]],
            days[list(AS_OF_COUNT_COLUMNS)].fillna(0).groupby(days["player_id"]).cumsum(),
            days[list(AS_OF_COUNT_COLUMNS)]
            .notna()
            .groupby(days["player_id"])
            .cumsum()
            .add_prefix("known_"),
            days["_present"].groupby(days["player_id"]).cumsum().rename("_present_cum"),
        ],
        axis=1,
    )

    def cumulative(query: pd.DataFrame) -> pd.DataFrame:
        return (
            pd.merge_asof(
                query.assign(row_number=np.arange(len(query))).sort_values("game_date"),
                history.sort_values("game_date"),
                on="game_date",
                by="player_id",
                allow_exact_matches=False,
            )
            .sort_values("row_number")
            .reset_index(drop=True)
        )

    recent = cumulative(requests)
    earlier = cumulative(
        requests.assign(game_date=requests.game_date - pd.Timedelta(days=window_days))
    )
    support = [f"known_{name}" for name in AS_OF_COUNT_COLUMNS]
    known = recent[support].sub(earlier[support].fillna(0)).set_axis(AS_OF_COUNT_COLUMNS, axis=1)
    result = (
        recent[list(AS_OF_COUNT_COLUMNS)]
        .sub(earlier[list(AS_OF_COUNT_COLUMNS)].fillna(0))
        .where(known > 0)
    )
    presence = recent["_present_cum"] - earlier["_present_cum"].fillna(0)
    # EB conversion means are learned on the same earlier sample, at each request date.
    # Pool means from all defenders on that date, including those outside the requested lineup.
    league = days.groupby("game_date")[
        ["fgm", "fga", "two_fgm", "two_fga", "three_fgm", "three_fga"]
    ].sum()
    date_index = pd.DatetimeIndex(requests.game_date)
    date_totals = league.cumsum()
    end = date_totals.reindex(date_index - pd.Timedelta(days=1), method="ffill").reset_index(
        drop=True
    )
    start = date_totals.reindex(
        date_index - pd.Timedelta(days=window_days + 1), method="ffill"
    ).reset_index(drop=True)
    league = end - start.fillna(0)
    rates = matchup_rates(result)
    for key, prefix in {"mfg_pct": "", "two_fg_pct": "two_", "three_fg_pct": "three_"}.items():
        made, attempts = prefix + "fgm", prefix + "fga"
        mean = league[made] / league[attempts].where(league[attempts] > 0)
        rates[key] = (result[made] + league_pseudo * mean) / (
            result[attempts] + league_pseudo
        ).where(result[attempts] > 0)
    rates["three_residual_pct"] = three_point_residual(result, pseudo=residual_pseudo)
    exposure = result["partial_possessions"]
    status = np.where(
        presence.fillna(0).to_numpy(dtype=float) <= 0,
        "missing",
        np.where(
            exposure.isna().to_numpy(),
            "invalid",
            np.where(exposure.to_numpy(dtype=float) == 0, "zero_exposure", "observed"),
        ),
    )
    tier_values: pd.Series = pd.Series([evidence_tier] * len(requests), dtype=object)
    if "evidence_tier" in counts_frame.columns:
        tier_days = counts_frame.groupby(["player_id", "game_date"], as_index=False)[
            "evidence_tier"
        ].first()
        merged_tier = (
            pd.merge_asof(
                requests.assign(row_number=np.arange(len(requests))).sort_values("game_date"),
                tier_days.sort_values("game_date"),
                on="game_date",
                by="player_id",
                allow_exact_matches=False,
            )
            .sort_values("row_number")
            .reset_index(drop=True)["evidence_tier"]
        )
        tier_values = merged_tier.where(presence.fillna(0).to_numpy() > 0, evidence_tier)
        tier_values = tier_values.fillna(evidence_tier)
    output = pd.DataFrame(
        {"player_id": requests["player_id"].to_numpy(), "game_date": requests["game_date"]}
    )
    return pd.concat(
        [
            output,
            rates.reset_index(drop=True),
            pd.DataFrame(
                {
                    "partial_possessions": exposure.to_numpy(dtype=float),
                    "status": status,
                    "evidence_tier": tier_values.to_numpy(dtype=object),
                }
            ),
        ],
        axis=1,
    ).reset_index(drop=True)


def latest(frame: pd.DataFrame, requests: pd.DataFrame) -> tuple[pd.DataFrame, NDArray[np.float64]]:
    """Legacy (rates, exposure) view of :func:`as_of_features` with default settings."""
    features = as_of_features(frame, requests)
    rates = features.drop(columns=list(_AS_OF_DROP_COLUMNS))
    return rates, features["partial_possessions"].to_numpy(dtype=float)


def permute_dates_within_player(frame: pd.DataFrame, *, seed: int) -> pd.DataFrame:
    """Shuffle game dates among each player's rows (one season frame)."""
    _require_columns(frame, ("player_id", "game_date"), "frame")
    result = frame.reset_index(drop=True).copy()
    rng = np.random.default_rng(seed)
    dates = result["game_date"].to_numpy().copy()
    for positions in result.groupby("player_id", sort=False).indices.values():
        positions = np.asarray(positions)
        dates[positions] = dates[rng.permutation(positions)]
    result["game_date"] = dates
    result.index = frame.index
    return result


def permute_feature_vectors(frame: pd.DataFrame, *, seed: int) -> pd.DataFrame:
    """Shuffle count vectors across all rows of one season frame."""
    _require_columns(frame, AS_OF_COUNT_COLUMNS, "frame")
    result = frame.reset_index(drop=True).copy()
    rng = np.random.default_rng(seed)
    values = result[list(AS_OF_COUNT_COLUMNS)].to_numpy(dtype=float, copy=True)
    result[list(AS_OF_COUNT_COLUMNS)] = values[rng.permutation(len(result))]
    result.index = frame.index
    return result


def permute_feature_vectors_within_date(frame: pd.DataFrame, *, seed: int) -> pd.DataFrame:
    """Shuffle count vectors among rows sharing a game date (one season frame)."""
    _require_columns(frame, ("game_date", *AS_OF_COUNT_COLUMNS), "frame")
    result = frame.reset_index(drop=True).copy()
    rng = np.random.default_rng(seed)
    values = result[list(AS_OF_COUNT_COLUMNS)].to_numpy(dtype=float, copy=True)
    shuffled = values.copy()
    for positions in result.groupby("game_date", sort=False).indices.values():
        positions = np.asarray(positions)
        shuffled[positions] = values[rng.permutation(positions)]
    result[list(AS_OF_COUNT_COLUMNS)] = shuffled
    result.index = frame.index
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
    previous_matchups: Path | None = None,
) -> None:
    if tier != Tier.RETROSPECTIVE or visible_from is not None:
        raise ValueError("Version visibility requires a verified capture or commit receipt")
    db.read_parquet(str(box)).create_view("current_box")
    db.read_parquet(str(previous_box)).create_view("previous_box")
    db.read_parquet(str(source)).create_view("matchups")
    if previous_matchups is not None:
        db.read_parquet([str(previous_matchups), str(source)], union_by_name=True).create_view(
            "role_matches"
        )
    else:
        db.table("matchups").create_view("role_matches")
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
                   sum(min) FILTER (WHERE pts IS NOT NULL AND ast IS NOT NULL) AS creation_minutes,
                   sum(fg3a) AS three_attempts, sum(fg3m) AS three_makes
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
                    THEN 36 * sum(creation) OVER w / sum(creation_minutes) OVER w END AS creation,
               CASE WHEN sum(three_attempts) OVER w > 0
                    THEN (sum(three_makes) OVER w + 20 * .35) / (sum(three_attempts) OVER w + 20)
                    ELSE .35 END AS expected_three
        FROM days WINDOW w AS (PARTITION BY player_id ORDER BY game_date
          RANGE BETWEEN INTERVAL '365 days' PRECEDING AND CURRENT ROW);

        CREATE TEMP TABLE role_history AS
        WITH distinct_roles AS (
            SELECT DISTINCT m.off_person_id, b.game_date::DATE AS role_date, m.off_position
            FROM role_matches m
            JOIN (SELECT game_id, player_id, game_date FROM previous_box UNION ALL
                  SELECT game_id, player_id, game_date FROM current_box) b
              ON lpad(m.game_id::VARCHAR,10,'0')=lpad(b.game_id::VARCHAR,10,'0')
              AND m.off_person_id=b.player_id::BIGINT
            WHERE m.off_position IN ('G','F','C')
        )
        SELECT off_person_id, role_date, min(off_position) AS position
        FROM distinct_roles GROUP BY 1,2 HAVING count(*)=1;

        CREATE TEMP TABLE pairs AS
        SELECT m.*, b.game_date, b.player_id, b.team_id,
               h.rating, h.usage, h.creation, p.minutes AS opponent_minutes,
               coalesce(h.expected_three,.35) AS expected_three,
               CASE WHEN m.off_position IN ('G','F','C') THEN m.off_position
                    WHEN b.game_date - r.role_date <= 365 THEN r.position END AS position,
               m.off_position IN ('G','F','C') AS raw_position,
               CASE WHEN partial_possessions >= 0 AND isfinite(partial_possessions)
                    THEN partial_possessions END AS pp
        FROM matchups m JOIN box_days b
          ON lpad(m.game_id::VARCHAR,10,'0') = b.game_id AND m.def_person_id = b.player_id
         AND m.def_team_id = b.team_id AND m.off_team_id = b.opp_team_id
        LEFT JOIN box_days p ON p.game_id = b.game_id AND p.player_id = m.off_person_id
            AND p.team_id = m.off_team_id
        ASOF LEFT JOIN opponent_history h ON m.off_person_id = h.player_id
            AND b.game_date > h.game_date
        ASOF LEFT JOIN role_history r ON m.off_person_id=r.off_person_id
            AND b.game_date > r.role_date;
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
               sum(pp) FILTER (WHERE raw_position) AS raw_position_pp,
               sum(pp) FILTER (WHERE position IS NOT NULL) AS position_pp,
               sum(pp) FILTER (WHERE position = 'G') AS guard_pp,
               sum(pp) FILTER (WHERE position = 'F') AS forward_pp,
               sum(pp) FILTER (WHERE position = 'C') AS center_pp,
               sum(matchup_three_pointers_attempted*expected_three)
                   FILTER (WHERE pp IS NOT NULL AND matchup_three_pointers_attempted >= 0)
                   AS expected_three_makes,
               sum(matchup_three_pointers_attempted)
                   FILTER (WHERE pp IS NOT NULL AND matchup_three_pointers_attempted >= 0)
                   AS expected_three_attempts,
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
    prior_matchups = None
    prior_digest = None
    if season > 2017:
        prior_matchups, prior_digest = source_path(raw, season - 1)
        if sha256_path(prior_matchups) != prior_digest:
            raise ValueError("Prior matchup archive does not match its pinned hash")
    with duckdb.connect() as db:
        db.execute("SET threads=2")
        build(db, source, current, previous, cutoff, previous_matchups=prior_matchups)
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
        "prior_matchups_sha256": prior_digest,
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
