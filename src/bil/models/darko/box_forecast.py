"""Dated preseason-independent player-game box forecast and context replay (#309)."""

from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_inputs import archive_rows, nba_game_id
from bil.data.v3_shot_mapping import shot_distance
from bil.features.box import FEATURE_CODES, FEATURES, Appearance
from bil.models.availability_minutes import EASTERN, RosterAt
from bil.models.darko.dpm import FloatArray, KalmanSkillTracker, _fit_ridge
from bil.models.darko.validation import SKILLS_BENCH, _load_all_logs_and_games, _load_kalman_params
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.multiseason import paired_delta
from bil.models.skill_context_hist import (
    ScheduledTeamGame,
    SeasonContextState,
    verified_box_folders,
)
from bil.models.team_outcomes import HISTORY_GAMES, BoxIndex, Game, project_minutes

OUTCOMES = ("points", "rebounds", "assists", "threes")
CONTEXT_GROUPS = {
    "home": ("designation",),
    "rest_travel": ("b2b", "rest_days", "venue_changed"),
    "opponent": ("opp",),
    "season_phase": ("calendar", "trend"),
    "team_change": ("moved", "team"),
}
TRAIN = 2023
TEST = 2024


@dataclass(frozen=True)
class Role:
    probability_play: float
    probability_start: float | None
    minutes_if_playing: float


def pregame_roles(
    index: BoxIndex,
    starters: Mapping[tuple[str, str], frozenset[int]],
    season: int,
    team: str,
    day: date,
    roster: RosterAt | None = None,
) -> dict[int, Role]:
    current = index.team_games.get((season, team), [])
    last = current[: bisect.bisect_left(current, (day, ""))][-HISTORY_GAMES:]
    if len(last) < HISTORY_GAMES:
        previous = index.team_games.get((season - 1, team), [])
        earlier = previous[: bisect.bisect_left(previous, (day, ""))]
        last = earlier[-(HISTORY_GAMES - len(last)) :] + last
    boxes = [index.minutes[gid, team] for _, gid in last]
    if roster is not None:
        if roster.origin.astimezone(EASTERN).date() != day or team not in roster.teams:
            raise ValueError("pregame roster must cover this day and team")
        players = {p for p, member in roster.members.items() if member.team_id == team}
    else:
        players = {p for box in boxes for p in box if index.last_team(p, day) == team}
    started = [starters[gid, team] for _, gid in last if (gid, team) in starters]
    roles = {}
    for player in sorted(players):
        minutes = [box[player] for box in boxes if player in box]
        play = (len(minutes) + 1) / (len(last) + 2)
        start = (
            (sum(player in lineup for lineup in started) + 0.5) / (len(started) + 2)
            if started
            else None
        )
        cond = (sum(minutes) + 2 * 16) / (len(minutes) + 2)
        roles[player] = Role(play, min(start, play) if start is not None else None, cond)
    return roles


def box_rates(rates: FloatArray) -> FloatArray:
    """Transform 13 neutral or adjusted box-skill rates into per-36 predictions."""
    cols = {code: rates[..., i] for i, code in enumerate(FEATURE_CODES)}
    fga = cols["fga_per_36"]
    threes = fga * cols["fg3_share"] * cols["fg3_pct"]
    twos = fga * (1 - cols["fg3_share"]) * cols["fg2_pct"]
    free_throws = cols["fta_per_36"] * cols["ft_pct"]
    return np.stack(
        (
            2 * twos + 3 * threes + free_throws,
            cols["oreb_per_36"] + cols["dreb_per_36"],
            cols["ast_per_36"],
            threes,
        ),
        axis=-1,
    )


def _shot_counts(folder: Path, season: int) -> dict[str, dict[str, FloatArray]]:
    counts: dict[str, dict[str, FloatArray]] = defaultdict(dict)
    seen = set()
    for suffix in ("", "_po"):
        path = folder / f"shotdetail{suffix}_{season}.tar.xz"
        if not path.is_file():
            continue
        for row in archive_rows(path):
            game = nba_game_id(row["GAME_ID"])
            event = (game, row["GAME_EVENT_ID"])
            if event in seen or row["SHOT_ATTEMPTED_FLAG"] != "1":
                continue
            seen.add(event)
            pid = str(int(row["PLAYER_ID"]))
            total = counts[game].setdefault(pid, np.zeros(5))
            x, y = int(row["LOC_X"]), int(row["LOC_Y"])
            if (x, y) == (0, 0) and row["SHOT_ZONE_BASIC"] == "Backcourt":
                continue
            total[0] += 1
            made = int(row["SHOT_MADE_FLAG"])
            if shot_distance(x, y) <= 4 and row["SHOT_TYPE"] == "2PT Field Goal":
                total[1] += 1
                total[2] += made
            if row["SHOT_ZONE_BASIC"] in ("Left Corner 3", "Right Corner 3"):
                total[3] += 1
                total[4] += made
    return counts


def _observed_starters(processed: Path) -> dict[tuple[str, str], frozenset[int]]:
    result: dict[tuple[str, str], frozenset[int]] = {}
    with duckdb.connect() as db:
        for season in (TRAIN, TEST):
            label = f"{season}-{(season + 1) % 100:02d}"
            root = processed / label / "issue-52-v1"
            stints, lineups = root / "stint.parquet", root / "lineup.parquet"
            for gid, team, players in db.execute(
                """SELECT s.game_id, l.team_id, l.player_ids
                FROM read_parquet(?) s JOIN read_parquet(?) l
                  ON s.game_id = l.game_id AND s.stream_revision = l.stream_revision
                  AND l.lineup_id IN (s.home_lineup_id, s.away_lineup_id)
                WHERE s.stint_seq = 1 AND s.period = 1 AND s.start_elapsed_ms = 0""",
                [str(stints), str(lineups)],
            ).fetchall():
                key = (str(gid), str(team))
                lineup = frozenset(int(p) for p in players)
                if len(lineup) == 5:
                    if key in result and result[key] != lineup:
                        raise ValueError(f"Conflicting opening lineups for {key}")
                    result[key] = lineup
    return result


def _form_shots(total: FloatArray) -> FloatArray:
    attempts, rim, rim_made, corner, corner_made = total
    return np.array(
        [
            (rim + 20 * 0.28) / (attempts + 20),
            (rim_made + 10 * 0.65) / (rim + 10),
            (corner + 20 * 0.08) / (attempts + 20),
            (corner_made + 10 * 0.37) / (corner + 10),
        ]
    )


def run(raw: Path, processed: Path, output: Path, forecasts: Path) -> dict[str, Any]:
    addendum = parse_config(ADDENDUM.read_text())
    logs, games = _load_all_logs_and_games(raw, addendum)
    folder = verified_box_folders(raw.parent)
    path = processed / SKILLS_BENCH.relative_to("data/processed")
    params = _load_kalman_params(path)
    common = tuple(params[c].prior_mean for c in FEATURE_CODES)
    tracker = KalmanSkillTracker([a for s in sorted(logs) for a in logs[s]], params, {})
    index = BoxIndex.build(logs)
    starters = _observed_starters(processed)
    pace_reference = 100.0
    history: dict[str, FloatArray] = defaultdict(lambda: np.zeros(5))
    coverage: dict[str, Any] = {}
    # The earliest scored season benefits from shot history from the immediately prior season.
    warm_folder = raw / "2022-23" / "issue-5-v2"
    warm = _shot_counts(warm_folder, 2022)
    for shot_game in warm.values():
        for shot_pid, counts in shot_game.items():
            history[shot_pid] += counts
    del warm
    panel: list[dict[str, Any]] = []
    missing: dict[str, int] = defaultdict(int)
    for season in (TRAIN, TEST):
        shots = _shot_counts(folder[season], season)
        with duckdb.connect() as db:
            observed_pace = dict(
                db.execute(
                    "SELECT game_id, avg(pace) FROM read_parquet(?) WHERE pace > 0 GROUP BY game_id",
                    [str(folder[season] / "team_game_logs.parquet")],
                ).fetchall()
            )
        pace_history: dict[str, list[float]] = defaultdict(list)
        games_by_day: dict[date, list[Game]] = defaultdict(list)
        apps_by_day: dict[date, list[Appearance]] = defaultdict(list)
        for g in games:
            if g.season == season:
                games_by_day[g.day].append(g)
        for box in logs[season]:
            apps_by_day[box.game_date].append(box)
        state = SeasonContextState(season)
        venue_by_team: dict[str, str | None] = {}
        known_shot_appearances = 0
        for day, matches in sorted(games_by_day.items()):
            by_key = {(a.game_id, a.team_id, int(a.player_id)): a for a in apps_by_day[day]}
            schedule = []
            for g in matches:
                for team, opp in (g.teams, reversed(g.teams)):
                    sign = 0.0 if g.home is None else (1.0 if team == g.home else -1.0)
                    schedule.append(
                        ScheduledTeamGame(
                            season,
                            g.game_id,
                            day,
                            "playoffs" if g.playoff else "regular",
                            team,
                            opp,
                            sign,
                            g.home is not None,
                        )
                    )
            context, _ = state.features_for_day(day, schedule)
            skills = tracker.advance_to(day)
            venues = {g.game_id: g.home for g in matches}
            for i, team_game in enumerate(schedule):
                gid, team = team_game.game_id, team_game.team_id
                if team_game.season_type != "regular":
                    continue
                prior_pace = pace_history[team][-10:] + pace_history[team_game.opp_team_id][-10:]
                pace_estimate = float(np.mean(prior_pace)) if prior_pace else pace_reference
                roles = pregame_roles(index, starters, season, team, day)
                baseline_minutes = project_minutes(index, season, team, day).minutes
                actual_minutes = index.minutes.get((gid, team), {})
                missing["observed_players_outside_historical_candidate_pool"] += len(
                    set(actual_minutes) - roles.keys()
                )
                opening = starters.get((gid, team))
                for pid, role in roles.items():
                    key = str(pid)
                    a = by_key.get((gid, team, pid))
                    played_minutes = a.minutes_ms / 60000.0 if a else 0.0
                    old_team = index.last_team(pid, day)
                    before_day = bisect.bisect_left(index.player_days.get(pid, []), day)
                    prev_teams = index.player_teams.get(pid, [])[
                        max(0, before_day - 5) : before_day
                    ]
                    recent_move = old_team is not None and (
                        old_team != team or any(t != team for t in prev_teams)
                    )
                    venue = venues[gid]
                    prev_venue = venue_by_team.get(team)
                    travel = float(
                        venue is not None and prev_venue is not None and venue != prev_venue
                    )
                    features = {}
                    for code in FEATURE_CODES:
                        features[code] = {
                            **{term: float(values[i]) for term, values in context[code].items()},
                            "moved": float(recent_move),
                            "venue_changed": travel,
                        }
                    known_shot_appearances += int(played_minutes > 0 and key in shots.get(gid, {}))
                    raw_outcome = (
                        [
                            a.pts,
                            (
                                a.oreb + a.dreb
                                if a.oreb is not None and a.dreb is not None
                                else None
                            ),
                            a.ast,
                            a.fg3m,
                        ]
                        if a
                        else [0] * 4
                    )
                    panel.append(
                        {
                            "game": gid,
                            "day": day.isoformat(),
                            "player": pid,
                            "team": team,
                            "season": season,
                            "role": role,
                            "pace": pace_estimate,
                            "minutes": played_minutes,
                            "baseline_minutes": baseline_minutes.get(pid, 0.0),
                            "opening": None if opening is None else pid in opening,
                            "features": features,
                            "history_shots": int(history[key][0]),
                            "shot_mix": _form_shots(history[key]),
                            "moved": recent_move,
                            "neutral": skills.means.get(key, common),
                            "actual": raw_outcome,
                            "stat_num": [f.numerator(a) if a else None for f in FEATURES],
                            "stat_den": [f.denominator(a) if a else None for f in FEATURES],
                        }
                    )
            state.ingest_day(day, schedule, apps_by_day[day])
            for game_side in schedule:
                venue_by_team[game_side.team_id] = venues[game_side.game_id]
                if team_pace := observed_pace.get(game_side.game_id):
                    pace_history[game_side.team_id].append(team_pace)
            for g in matches:
                for shot_pid, count in shots.get(g.game_id, {}).items():
                    history[shot_pid] += count
        coverage[str(season)] = {
            "shot_games": len(shots),
            "chart_matched_positive_minute_candidate_rows": known_shot_appearances,
            "all_regular_positive_minute_box_rows": sum(
                a.minutes_ms > 0 and a.season_type == "regular" for a in logs[season]
            ),
            "team_games_with_opening_lineups": sum(
                (g.game_id, team) in starters
                for g in games
                if g.season == season
                for team in g.teams
            ),
        }

    neutral = np.asarray([r["neutral"] for r in panel])
    actual = np.asarray([r["actual"] for r in panel], dtype=np.float64)
    minutes = np.asarray([r["minutes"] for r in panel])
    role_p = np.asarray([r["role"].probability_play for r in panel])
    conditional_min = np.asarray([r["role"].minutes_if_playing for r in panel])
    minutes_baseline = np.array([r["baseline_minutes"] for r in panel])
    moved = np.asarray([r["moved"] for r in panel], dtype=np.bool_)
    train = np.asarray([r["season"] == TRAIN for r in panel], dtype=np.bool_)
    test = ~train
    pace_ratio = np.asarray([r["pace"] / pace_reference for r in panel])
    stats_n = np.asarray([r["stat_num"] for r in panel], dtype=np.float64)
    stats_d = np.asarray([r["stat_den"] for r in panel], dtype=np.float64)
    all_terms = tuple(t for terms in CONTEXT_GROUPS.values() for t in terms)
    groups = {**CONTEXT_GROUPS, "all_context": all_terms}
    rates = {"neutral": box_rates(neutral)}
    stat_mse: dict[str, Any] = {}
    for name, terms in groups.items():
        candidate = neutral.copy()
        stat_mse[name] = {}
        for j, f in enumerate(FEATURES):
            x = np.asarray([[r["features"][f.code][t] for t in terms] for r in panel])
            fit = train & (minutes > 0) & np.isfinite(stats_n[:, j]) & (stats_d[:, j] > 0)
            valid = (minutes > 0) & np.isfinite(stats_n[:, j]) & (stats_d[:, j] > 0)
            exposure = stats_d[fit, j]
            target = stats_n[fit, j] * f.scale / exposure
            model = _fit_ridge(x[fit], target - neutral[fit, j], exposure / exposure.mean(), 200.0)
            candidate[:, j] += model.predict(x)
            candidate[:, j] = np.clip(candidate[:, j], 0, 1 if f.scale == 1 else np.inf)
            v = test & valid
            score_target = stats_n[v, j] * f.scale / stats_d[v, j]
            stat_mse[name][f.code] = {
                arm: float(np.average((values[v, j] - score_target) ** 2, weights=stats_d[v, j]))
                for arm, values in (("neutral", neutral), ("context", candidate))
            }
        rates[name] = box_rates(candidate)

    past_shot = np.asarray([r["history_shots"] for r in panel])
    mix = np.asarray([r["shot_mix"] for r in panel])
    rates["context_plus_shot_mix"] = rates["all_context"].copy()
    for j in (0, 3):
        fit = train & (past_shot >= 20) & (minutes > 0) & np.isfinite(actual[:, j])
        base = np.column_stack((mix, rates["all_context"][:, j]))
        weight = minutes[fit]
        response = 36 * actual[fit, j] / weight - rates["all_context"][fit, j]
        model = _fit_ridge(base[fit], response, weight / weight.mean(), 200.0)
        apply = past_shot >= 20
        rates["context_plus_shot_mix"][apply, j] = np.maximum(
            0.0, rates["all_context"][apply, j] + model.predict(base[apply])
        )

    scores: dict[str, Any] = {}
    game_ids = np.array([r["game"] for r in panel])
    neutral_totals = rates["neutral"] * (minutes_baseline * pace_ratio / 36)[:, None]
    for arm, strike in rates.items():
        pred = strike * (minutes_baseline * pace_ratio / 36)[:, None]
        oracle_diagnostic = strike * (minutes * pace_ratio / 36)[:, None]
        scores[arm] = {}
        for j, stat in enumerate(OUTCOMES):
            scores[arm][stat] = {}
            for label, sample in (("all_candidates", test), ("recent_move", test & moved)):
                valid = sample & np.isfinite(actual[:, j])
                played = valid & (minutes > 0)
                scores[arm][stat][label] = {
                    "rows": int(valid.sum()),
                    "paired_box_mse_vs_neutral": paired_delta(
                        actual[valid, j],
                        pred[valid, j],
                        neutral_totals[valid, j],
                        {"game": game_ids[valid]},
                        resamples=1000,
                    ),
                    "box_rmse": float(np.sqrt(np.mean((pred[valid, j] - actual[valid, j]) ** 2))),
                    "conditional_rate_mse": float(
                        np.average(
                            (strike[played, j] - 36 * actual[played, j] / minutes[played]) ** 2,
                            weights=minutes[played],
                        )
                    ),
                    "actual_minutes_diagnostic_rmse": float(
                        np.sqrt(np.mean((oracle_diagnostic[played, j] - actual[played, j]) ** 2))
                    ),
                }
    shot_results = {}
    shot_supported = test & (past_shot >= 20)
    scale = minutes_baseline * pace_ratio / 36
    for stat in ("points", "threes"):
        j = OUTCOMES.index(stat)
        keep = shot_supported & np.isfinite(actual[:, j])
        shot_results[stat] = {
            "matched_supported_rows": int(keep.sum()),
            "mse_delta_vs_all_context": paired_delta(
                actual[keep, j],
                rates["context_plus_shot_mix"][keep, j] * scale[keep],
                rates["all_context"][keep, j] * scale[keep],
                {"game": game_ids[keep]},
            ),
        }
    opening_eligible = np.array(
        [r["opening"] is not None and r["role"].probability_start is not None for r in panel]
    )
    opening_p = np.array([r["role"].probability_start for r in panel], dtype=np.float64)
    opening_y = np.array([r["opening"] for r in panel], dtype=np.float64)
    opening_eval = test & opening_eligible
    played = minutes > 0
    played_test = test & played
    p_play_base = float(np.mean(played[train]))
    p_start_base = float(np.mean(opening_y[train & opening_eligible]))
    point_residual = actual[:, 0] - neutral_totals[:, 0]
    point_scale = np.sqrt(1 + minutes_baseline)
    scaled_resid = np.abs(point_residual) / point_scale
    stable_width = float(np.quantile(scaled_resid[train & ~moved & np.isfinite(scaled_resid)], 0.9))
    uncertainty = {}
    for label, group in (("after_move", moved), ("stable", ~moved)):
        calibrate = train & group & np.isfinite(point_residual)
        score = test & group & np.isfinite(point_residual)
        width = max(stable_width, float(np.quantile(scaled_resid[calibrate], 0.9)))
        uncertainty[label] = {
            "points_interval_multiplier": width,
            "coverage_90": float(np.mean(scaled_resid[score] <= width)),
        }
    with gzip.open(forecasts, "wt", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            (
                "as_of",
                "game_id",
                "team_id",
                "player_id",
                "eligibility_basis",
                "p_play_proxy",
                "p_opening_lineup_proxy",
                "conditional_minutes",
                "expected_minutes_39",
                "projected_pace",
                *OUTCOMES,
                "points_lower_90",
                "points_upper_90",
            )
        )
        for row_index in np.flatnonzero(test).tolist():
            i = int(row_index)
            r = panel[i]
            projected = neutral_totals[i]
            width = uncertainty["after_move" if moved[i] else "stable"][
                "points_interval_multiplier"
            ]
            width *= float(point_scale[i])
            writer.writerow(
                (
                    r["day"],
                    r["game"],
                    r["team"],
                    r["player"],
                    "recent_team_box_history",
                    role_p[i],
                    r["role"].probability_start,
                    conditional_min[i],
                    minutes_baseline[i],
                    r["pace"],
                    *projected.tolist(),
                    max(0.0, projected[0] - width),
                    projected[0] + width,
                )
            )
    result = {
        "protocol": "2023–24 fit and 2024–25 chronological evaluation; no dated historical roster evidence",
        "minutes_played_rows": int(played_test.sum()),
        "zero_minute_proxy_rows_not_eligible_dnp": int((test & ~played_test).sum()),
        "eligible_dnp": None,
        "role_proxy_play_constant_brier": float(np.mean((p_play_base - played[test]) ** 2)),
        "role_proxy_start_constant_brier": float(
            np.mean((p_start_base - opening_y[opening_eval]) ** 2)
        ),
        "minutes_39_expected_mae_on_positive_minute_rows": float(
            np.mean(np.abs(minutes[played_test] - minutes_baseline[played_test]))
        ),
        "minutes_role_expected_mae_all_candidates": float(
            np.mean(np.abs(minutes[test] - conditional_min[test] * role_p[test]))
        ),
        "minutes_39_expected_mae_all_candidates": float(
            np.mean(np.abs(minutes[test] - minutes_baseline[test]))
        ),
        "role_proxy_play_brier": float(np.mean((role_p[test] - played_test[test]) ** 2)),
        "role_proxy_start_rows": int(opening_eval.sum()),
        "role_proxy_start_brier": float(
            np.mean((opening_p[opening_eval] - opening_y[opening_eval]) ** 2)
        ),
        "minutes_conditional_mae": float(
            np.mean(np.abs(minutes[played_test] - conditional_min[played_test]))
        ),
        "missingness": dict(missing),
        "shot_coverage": coverage,
        "shot_mix_increment": shot_results,
        "exposure_weighted_skill_mse": stat_mse,
        "box_results": scores,
        "point_uncertainty": uncertainty,
    }
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--forecasts", type=Path, required=True)
    args = parser.parse_args()
    run(args.raw, args.processed, args.output, args.forecasts)
