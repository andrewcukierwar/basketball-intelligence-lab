"""Issue #309 pregame roster replay with dated #170 rosters and #303 outcomes."""

from __future__ import annotations

import argparse
import csv
import gzip
import json
from datetime import date, datetime, time
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.pragmatic_roster import load_local_capture_movements, pragmatic_roster_at
from bil.features.box import FEATURE_CODES
from bil.features.box_build import load_appearances
from bil.models.availability_170_runner import load_bill_mill_day_snapshots
from bil.models.availability_minutes import EASTERN
from bil.models.darko.box_forecast import OUTCOMES, _observed_starters, box_rates, pregame_roles
from bil.models.darko.dpm import KalmanSkillTracker
from bil.models.darko.validation import SKILLS_BENCH, _load_all_logs_and_games, _load_kalman_params
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.team_outcomes import BoxIndex, project_minutes


def _outcomes(crosswalk: Path, objects: Path) -> dict[tuple[str, str, int], tuple[bool, bool]]:
    manifest = json.loads((crosswalk / "crosswalk_manifest.json").read_text())
    for filename in (
        "game_crosswalk.parquet",
        "player_crosswalk.parquet",
        "player_game_logs.parquet",
        "team_game_logs.parquet",
    ):
        actual = sha256((crosswalk / filename).read_bytes()).hexdigest()
        if actual != manifest["outputs"][filename]["sha256"]:
            raise ValueError(f"Unexpected #303 artifact revision for {filename}")
    digest = manifest["inputs"]["sdv_espn_player_box"]["sha256"]
    source = objects / digest[:2] / f"{digest}.parquet"
    if sha256(source.read_bytes()).hexdigest() != digest:
        raise ValueError("ESPN role label source does not match the #303 pin")
    with duckdb.connect() as db:
        rows = db.execute(
            """
            SELECT g.nba_game_id, CASE WHEN CAST(e.team_id AS VARCHAR) = g.espn_home_team_id
                THEN g.home_team_id ELSE g.away_team_id END,
                CAST(p.nba_player_id AS BIGINT), e.starter, e.did_not_play
            FROM read_parquet(?) e
            JOIN read_parquet(?) g ON CAST(e.game_id AS VARCHAR) = g.espn_game_id
            JOIN read_parquet(?) p ON CAST(e.athlete_id AS VARCHAR) = p.espn_athlete_id
            WHERE g.admitted AND p.nba_player_id IS NOT NULL
                AND CAST(e.team_id AS VARCHAR) IN (g.espn_home_team_id, g.espn_away_team_id)
            """,
            [
                str(source),
                str(crosswalk / "game_crosswalk.parquet"),
                str(crosswalk / "player_crosswalk.parquet"),
            ],
        ).fetchall()
    labels = {(gid, team, pid): (bool(started), bool(dnp)) for gid, team, pid, started, dnp in rows}
    if len(labels) != len(rows):
        raise ValueError("Duplicate #303 labels for one NBA game, team and player")
    return labels


def run(data: Path, output: Path, forecasts: Path) -> dict[str, Any]:
    raw, processed = data / "raw", data / "processed"
    local = raw / "local-captures"
    roster_snaps = load_bill_mill_day_snapshots(
        raw / "bill-mill-roster-observations/alias-study-v1"
    )
    moves, _ = load_local_capture_movements(local, since_date=date(2026, 10, 1))
    crosswalk = processed / "2026-27/issue-303-espn-box-crosswalk-v1"
    labels = _outcomes(crosswalk, local / "objects")
    with duckdb.connect() as db:
        observed, _ = load_appearances(db, crosswalk, season_start_year=2026)
    box = {(a.game_id, a.team_id, int(a.player_id)): a for a in observed}
    logs, _ = _load_all_logs_and_games(raw, parse_config(ADDENDUM.read_text()))
    index = BoxIndex.build(logs)
    # The #303 retrospective export is dated after these origins. It supplies labels only.
    params = _load_kalman_params(processed / SKILLS_BENCH.relative_to("data/processed"))
    tracker = KalmanSkillTracker([a for s in sorted(logs) for a in logs[s]], params, {})
    fallback = tuple(params[f].prior_mean for f in FEATURE_CODES)
    starts = _observed_starters(processed)
    prior_start: dict[int, int] = {}
    for lineup in starts.values():
        for player in lineup:
            prior_start[player] = prior_start.get(player, 0) + 1
    covered_apps: dict[int, int] = {}
    for a in logs[2023] + logs[2024]:
        if a.minutes_ms > 0 and (a.game_id, a.team_id) in starts:
            player = int(a.player_id)
            covered_apps[player] = covered_apps.get(player, 0) + 1
    team_game_labels: dict[tuple[date, str], set[str]] = {}
    for a in observed:
        team_game_labels.setdefault((a.game_date, a.team_id), set()).add(a.game_id)
    records = []
    all_p, all_play, start_p, all_start, minute_error = [], [], [], [], []
    dnp_probs = []
    team_games_with_labels = set()
    for day, snap in sorted(roster_snaps.items()):
        origin = datetime.combine(day, time(9), tzinfo=EASTERN)
        skills = tracker.advance_to(day)
        roster = pragmatic_roster_at(snap, moves, origin).roster
        # Forecast all rostered teams at a fixed morning origin. The missing schedule
        # receipt is not reconstructed from finalized game data.
        for team in sorted(roster.teams):
            roles = pregame_roles(index, {}, 2026, team, day, roster)
            baseline = project_minutes(index, 2026, team, day).minutes
            for player, role in roles.items():
                p_play = role.probability_play
                p_start = (
                    p_play * (prior_start.get(player, 0) + 1) / (covered_apps.get(player, 0) + 3)
                )
                expected = baseline.get(player, 0.0)
                rates = box_rates(np.array(skills.means.get(str(player), fallback)))
                predicted = rates * expected / 36
                for gid in team_game_labels.get((day, team), ()):
                    key = (gid, team, player)
                    explicit_label = labels.get(key)
                    row = box.get(key)
                    played = row is not None and row.minutes_ms > 0
                    started, dnp = explicit_label if explicit_label is not None else (None, None)
                    records.append(
                        (
                            origin.isoformat(),
                            *key,
                            p_play,
                            p_start,
                            role.minutes_if_playing,
                            expected,
                            *predicted.tolist(),
                            played if explicit_label else None,
                            started,
                            dnp,
                        )
                    )
                    if explicit_label is not None:
                        team_games_with_labels.add((gid, team))
                        all_p.append(p_play)
                        all_play.append(played)
                        start_p.append(p_start)
                        all_start.append(explicit_label[0])
                        if dnp:
                            dnp_probs.append(p_play)
                        if row is not None and played:
                            minute_error.append(
                                abs(row.minutes_ms / 60000 - role.minutes_if_playing)
                            )
    if not all_p or not dnp_probs:
        raise ValueError("No matched verified roster and #303 DNP labels")
    with gzip.open(forecasts, "wt", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "as_of",
                "game_id",
                "team_id",
                "player_id",
                "p_play",
                "p_start",
                "conditional_minutes",
                "expected_minutes",
                *OUTCOMES,
                "observed_played",
                "observed_started",
                "observed_explicit_dnp",
            )
        )
        writer.writerows(records)
    result = {
        "protocol": "Fixed 09:00 ET retrospective #170 roster-clock forecasts; #303 used only for game and outcome joins",
        "roster_forecasts": len(records),
        "matched_outcomes": len(all_p),
        "matched_team_games": len(team_games_with_labels),
        "explicit_dnps": len(dnp_probs),
        "roster_rows_without_matched_label": len(records) - len(all_p),
        "play_brier": float(np.mean((np.asarray(all_p) - all_play) ** 2)),
        "start_brier": float(np.mean((np.asarray(start_p) - all_start) ** 2)),
        "conditional_minutes_mae": float(np.mean(minute_error)),
        "explicit_dnp_mean_predicted_play": float(np.mean(dnp_probs)),
    }
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--forecasts", type=Path, required=True)
    args = parser.parse_args()
    run(args.data, args.output, args.forecasts)
