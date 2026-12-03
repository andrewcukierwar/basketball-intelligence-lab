"""End-to-end #170 availability-aware pregame minutes and matched EI team-outcome benchmark.

Wires together:
* Private `#55` pregame injury PDF snapshots and daily schedules (`availability-55/`).
* ADR-0051 pragmatic rosters (`bil.data.pragmatic_roster`: Bill Mill daily rosters with the
  maintainer-approved 5-player alias ledger, or Mac mini `postgame_github` SDV rosters, plus
  timestamped `NBA_Player_Movement.json` snapshots).
* Strictly earlier postgame box logs (`2025-26` + `#303` `2026-27` ESPN box crosswalk).
* Frozen `#304` EI ratings (strictly predating the evaluation window) + frozen `#39` pace and
  margin calibration so minutes/availability effects are completely isolated from rating refresh.

Reports:
1. Coverage funnel, unmatched report player counts, and trade-seed diagnostics.
2. Player-level minutes MAE and RMSE (candidate availability-aware vs. 10-game rolling baseline)
   with paired game-cluster bootstrap 95% confidence intervals.
3. Matched EI team-game margin RMSE, win log loss, Brier, and calibration comparing:
   - `ei_baseline_minutes` (frozen EI + 10-game rolling minutes),
   - `ei_availability_minutes` (frozen EI + `#170` availability-aware minutes), and
   - `ei_oracle_realized_minutes` (separately labeled realized-minutes diagnostic upper bound).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.pragmatic_roster import (
    build_snapshot_from_bill_mill,
    load_local_capture_movements,
    pragmatic_roster_at,
)
from bil.features.box import Appearance
from bil.features.box_build import load_appearances
from bil.models.availability_benchmark import benchmark_forecasts
from bil.models.availability_minutes import (
    EASTERN,
    BoxAt,
    BoxGameCapture,
    GameForecast,
    Pregame,
    ReportParent,
    RosterSnapshot,
    box_at,
    forecast_minutes,
    load_game_report,
)
from bil.models.refresh_cadence import _published_games
from bil.models.team_outcomes import (
    Snapshot,
    metrics,
    normal_cdf,
    paired,
    team_games,
    team_net,
)

VERSION = "availability-benchmark-issue-170-v1"
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 17001


def load_frozen_ei_snapshot(ratings_csv: Path) -> Snapshot:
    """Load a frozen `#43`/`#304` `ratings.csv` artifact into a `team_outcomes.Snapshot`."""
    total: dict[int, float] = {}
    as_of_val: date | None = None
    cold_val: float | None = None
    snap_id = ratings_csv.parent.name
    with ratings_csv.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            pid = int(row["player_id"])
            total[pid] = float(row["rating_total"])
            if as_of_val is None:
                as_of_val = date.fromisoformat(row["as_of"])
            if cold_val is None:
                cold_val = float(row["cold_offense"]) + float(row["cold_defense"])
    if as_of_val is None or cold_val is None:
        raise ValueError(f"empty frozen EI ratings file: {ratings_csv}")
    return Snapshot(as_of=as_of_val, total=total, cold=cold_val, snapshot_id=snap_id)


def load_bill_mill_day_snapshots(
    alias_study_dir: Path,
    *,
    season_end_year: int = 2027,
) -> dict[date, RosterSnapshot]:
    """Load pinned daily Bill Mill roster snapshots using ADR-0051 pragmatic aliases."""
    manifest = json.loads((alias_study_dir / "manifest.json").read_text(encoding="utf-8"))
    out: dict[date, RosterSnapshot] = {}
    for day_str, meta in sorted(manifest.items()):
        day = date.fromisoformat(day_str)
        gz_path = alias_study_dir / f"{day_str}.json.gz"
        published = parsedate_to_datetime(meta["last_modified"]).astimezone(UTC)
        obs_raw = meta.get("project_observed_at")
        observed = datetime.fromisoformat(obs_raw).astimezone(UTC) if obs_raw else published
        built = build_snapshot_from_bill_mill(
            gz_path.read_bytes(),
            expected_sha256=str(meta["sha256"]),
            season_end_year=season_end_year,
            published_at=published,
            observed_at=observed,
        )
        out[day] = built.snapshot
    return out


def load_availability_day_games(
    availability_root: Path,
    day: date,
    *,
    season: int = 2026,
) -> tuple[list[Pregame], list[ReportParent]]:
    """Load scheduled regular-season games and verified `#55` report parents for `day`."""
    day_str = day.isoformat()
    sched_dir = availability_root / "schedule" / day_str
    manifest_path = sched_dir / "manifest.json"
    if not manifest_path.exists():
        return [], []
    manifest_bytes = manifest_path.read_bytes()
    sched_manifest_sha = sha256(manifest_bytes).hexdigest()
    meta = json.loads(manifest_bytes)
    sched_retrieved = datetime.fromisoformat(meta["retrieved_at"]).astimezone(UTC)

    with duckdb.connect() as conn:
        team_rows = conn.execute(
            "SELECT CAST(team_id AS VARCHAR), CAST(nba_abbrev AS VARCHAR), CAST(full_name AS VARCHAR) "
            "FROM read_parquet(?)",
            [str(sched_dir / "team_seasons.parquet")],
        ).fetchall()
        abbr_by_id = {tid: abbr for tid, abbr, _ in team_rows}
        name_by_id = {tid: name for tid, _, name in team_rows}

        game_rows = conn.execute(
            "SELECT CAST(game_id AS VARCHAR), game_date, start_time, "
            "CAST(home_team_id AS VARCHAR), CAST(away_team_id AS VARCHAR) "
            "FROM read_parquet(?) "
            "WHERE game_date = ? AND left(CAST(game_id AS VARCHAR), 3) IN ('002', '004') "
            "ORDER BY start_time, game_id",
            [str(sched_dir / "schedule.parquet"), day],
        ).fetchall()

    games: list[Pregame] = []
    for gid, _gdate, start_time, home_id, away_id in game_rows:
        tip = start_time.astimezone(EASTERN)
        matchup = f"{abbr_by_id[away_id]}@{abbr_by_id[home_id]}"
        games.append(
            Pregame(
                season=season,
                game_id=gid,
                matchup=matchup,
                scheduled_tip=tip,
                schedule_available_at=sched_retrieved,
                schedule_sha256=sched_manifest_sha,
                home_id=home_id,
                away_id=away_id,
                home_report_name=name_by_id[home_id],
                away_report_name=name_by_id[away_id],
            )
        )

    parents: list[ReportParent] = []
    snap_root = availability_root / "snapshots" / day_str
    if snap_root.exists():
        for snap_dir in sorted(p for p in snap_root.iterdir() if p.is_dir()):
            if (
                not (snap_dir / "manifest.json").exists()
                or not (snap_dir / "matchups.json").exists()
            ):
                continue
            for g in games:
                try:
                    parents.append(load_game_report(snap_dir, g))
                except ValueError:
                    continue
    return games, parents


def build_box_captures_from_logs(
    apps: Sequence[Appearance],
    *,
    season: int,
    source_sha256: str,
) -> list[BoxGameCapture]:
    """Group postgame box `Appearance` rows by `game_id` with next-morning availability clocks."""
    by_game: dict[str, list[Appearance]] = defaultdict(list)
    for a in apps:
        by_game[a.game_id].append(a)
    captures: list[BoxGameCapture] = []
    for gid, rows in sorted(by_game.items()):
        gday = rows[0].game_date
        # Postgame boxes are available after the game date completes (08:00 UTC next morning).
        avail = datetime(gday.year, gday.month, gday.day, 8, 0, tzinfo=UTC) + timedelta(days=1)
        captures.append(
            BoxGameCapture(
                season=season,
                game_id=gid,
                available_at=avail,
                sha256=source_sha256,
                rows=tuple(rows),
            )
        )
    return captures


def paired_minutes_bootstrap(
    forecasts: Sequence[GameForecast],
    actual_minutes: Mapping[tuple[str, str], Mapping[int, float]],
    *,
    usable_only: bool = False,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Game-cluster paired bootstrap 95% CI for candidate minus baseline player minutes MAE/RMSE."""
    usable_labels = {"availability", "availability_with_unmatched"}
    game_b_abs: list[float] = []
    game_c_abs: list[float] = []
    game_b_sq: list[float] = []
    game_c_sq: list[float] = []
    game_n: list[int] = []

    for fc in forecasts:
        b_abs = 0.0
        c_abs = 0.0
        b_sq = 0.0
        c_sq = 0.0
        n_obs = 0
        for tid, tf in fc.teams.items():
            if usable_only and tf.coverage not in usable_labels:
                continue
            actual = actual_minutes.get((fc.game_id, tid))
            if actual is None:
                continue
            for p in sorted(set(tf.baseline) | set(tf.candidate) | set(actual)):
                act = actual.get(p, 0.0)
                be = tf.baseline.get(p, 0.0) - act
                ce = tf.candidate.get(p, 0.0) - act
                b_abs += abs(be)
                c_abs += abs(ce)
                b_sq += be * be
                c_sq += ce * ce
                n_obs += 1
        if n_obs > 0:
            game_b_abs.append(b_abs)
            game_c_abs.append(c_abs)
            game_b_sq.append(b_sq)
            game_c_sq.append(c_sq)
            game_n.append(n_obs)

    k = len(game_n)
    if k == 0:
        return {
            "games": 0,
            "delta_mae": None,
            "mae_ci95_game": None,
            "delta_rmse": None,
            "rmse_ci95_game": None,
        }

    ba = np.asarray(game_b_abs, dtype=np.float64)
    ca = np.asarray(game_c_abs, dtype=np.float64)
    bs = np.asarray(game_b_sq, dtype=np.float64)
    cs = np.asarray(game_c_sq, dtype=np.float64)
    gn = np.asarray(game_n, dtype=np.float64)

    tot_n = float(gn.sum())
    d_mae = float((ca.sum() - ba.sum()) / tot_n)
    d_rmse = float(math.sqrt(cs.sum() / tot_n) - math.sqrt(bs.sum() / tot_n))

    rng = np.random.default_rng(seed)
    idx = rng.integers(0, k, size=(draws, k))
    n_draw = gn[idx].sum(axis=1)
    mae_draw = (ca[idx].sum(axis=1) - ba[idx].sum(axis=1)) / n_draw
    rmse_draw = np.sqrt(cs[idx].sum(axis=1) / n_draw) - np.sqrt(bs[idx].sum(axis=1) / n_draw)
    return {
        "games": k,
        "player_rows": int(tot_n),
        "delta_mae": round(d_mae, 4),
        "mae_ci95_game": [
            round(float(np.quantile(mae_draw, 0.025)), 4),
            round(float(np.quantile(mae_draw, 0.975)), 4),
        ],
        "delta_rmse": round(d_rmse, 4),
        "rmse_ci95_game": [
            round(float(np.quantile(rmse_draw, 0.025)), 4),
            round(float(np.quantile(rmse_draw, 0.975)), 4),
        ],
    }


def evaluate_matched_ei_outcomes(
    games: Sequence[Pregame],
    forecasts: Mapping[str, GameForecast],
    actual_minutes: Mapping[tuple[str, str], Mapping[int, float]],
    actual_margins: Mapping[str, float],
    ei_snapshot: Snapshot,
    *,
    pace: float,
    ei_calib: Mapping[str, float],
) -> dict[str, Any]:
    """Score matched EI margins & win log loss holding EI ratings, pace, and calibration fixed."""
    scored_games = [
        g
        for g in games
        if g.game_id in forecasts
        and g.game_id in actual_margins
        and (g.game_id, g.home_id) in actual_minutes
        and (g.game_id, g.away_id) in actual_minutes
    ]
    if not scored_games:
        return {"games": 0, "arms": {}, "contrasts": {}}

    raw_base: list[float] = []
    raw_cand: list[float] = []
    raw_oracle: list[float] = []
    margins: list[float] = []

    for g in scored_games:
        fc = forecasts[g.game_id]
        h_tf = fc.teams[g.home_id]
        a_tf = fc.teams[g.away_id]
        h_act = actual_minutes[(g.game_id, g.home_id)]
        a_act = actual_minutes[(g.game_id, g.away_id)]

        raw_base.append(
            (team_net(h_tf.baseline, ei_snapshot)[0] - team_net(a_tf.baseline, ei_snapshot)[0])
            * pace
            / 100.0
        )
        raw_cand.append(
            (team_net(h_tf.candidate, ei_snapshot)[0] - team_net(a_tf.candidate, ei_snapshot)[0])
            * pace
            / 100.0
        )
        raw_oracle.append(
            (team_net(h_act, ei_snapshot)[0] - team_net(a_act, ei_snapshot)[0]) * pace / 100.0
        )
        margins.append(float(actual_margins[g.game_id]))

    a_cal = float(ei_calib["a"])
    b_cal = float(ei_calib["b"])
    sigma = float(ei_calib["sigma"])
    y = np.asarray(margins, dtype=np.float64)

    def _cal(vals: list[float]) -> tuple[np.ndarray, np.ndarray]:
        m_hat = a_cal + b_cal * np.asarray(vals, dtype=np.float64)
        return m_hat, normal_cdf(m_hat / sigma)

    pred_base = _cal(raw_base)
    pred_cand = _cal(raw_cand)
    pred_oracle = _cal(raw_oracle)
    clusters = {"game": np.arange(len(scored_games), dtype=np.int64)}

    return {
        "games": len(scored_games),
        "ei_snapshot_as_of": ei_snapshot.as_of.isoformat(),
        "ei_snapshot_id": ei_snapshot.snapshot_id,
        "arms": {
            "ei_baseline_minutes": metrics(y, pred_base[0], pred_base[1]),
            "ei_availability_minutes": metrics(y, pred_cand[0], pred_cand[1]),
            "ei_oracle_realized_minutes_diagnostic": metrics(y, pred_oracle[0], pred_oracle[1]),
        },
        "contrasts": {
            "availability_minus_baseline": paired(y, pred_cand, pred_base, clusters),
            "oracle_diagnostic_minus_baseline": paired(y, pred_oracle, pred_base, clusters),
            "oracle_diagnostic_minus_availability": paired(y, pred_oracle, pred_cand, clusters),
        },
    }


def run_benchmark(
    *,
    availability_root: Path,
    bill_mill_dir: Path,
    local_captures_dir: Path,
    box_2025_dir: Path,
    box_2026_dir: Path,
    ei_ratings_csv: Path,
    processed_dir: Path,
    output_json: Path,
    dates: Sequence[date],
) -> dict[str, Any]:
    """Execute the `#170` availability-aware pregame minutes & matched EI benchmark."""
    roster_snaps = load_bill_mill_day_snapshots(bill_mill_dir, season_end_year=2027)
    movements = (
        load_local_capture_movements(local_captures_dir, since_date=date(2026, 10, 1))[0]
        if local_captures_dir.exists()
        else ()
    )

    with duckdb.connect() as conn:
        apps_2025, _ = load_appearances(conn, box_2025_dir, season_start_year=2025)
        apps_2026, _ = load_appearances(conn, box_2026_dir, season_start_year=2026)

    sha_2025 = sha256((box_2025_dir / "player_game_logs.parquet").read_bytes()).hexdigest()
    sha_2026 = sha256((box_2026_dir / "player_game_logs.parquet").read_bytes()).hexdigest()
    captures = build_box_captures_from_logs(apps_2025, season=2025, source_sha256=sha_2025) + (
        build_box_captures_from_logs(apps_2026, season=2026, source_sha256=sha_2026)
    )

    actual_minutes: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)
    for a in apps_2026:
        if a.minutes_ms is not None and a.minutes_ms > 0:
            actual_minutes[(a.game_id, a.team_id)][int(a.player_id)] = (
                float(a.minutes_ms) / 60_000.0
            )

    tgames_2026, _ = team_games(box_2026_dir, 2026)
    actual_margins = {g.game_id: float(g.margin) for g in tgames_2026 if g.margin is not None}

    all_games: list[Pregame] = []
    forecasts: list[GameForecast] = []
    forecast_by_id: dict[str, GameForecast] = {}
    unmatched_movement_total = 0
    skipped_no_roster = 0
    skipped_late_schedule = 0

    for day in sorted(dates):
        day_games, day_parents = load_availability_day_games(availability_root, day, season=2026)
        snap = roster_snaps.get(day)
        if snap is None:
            skipped_no_roster += len(day_games)
            continue
        for g in day_games:
            origin = g.scheduled_tip - timedelta(minutes=30)
            if g.schedule_available_at > origin:
                skipped_late_schedule += 1
                continue
            all_games.append(g)
            roster_res = pragmatic_roster_at(snap, movements, origin)
            unmatched_movement_total += len(roster_res.unmatched_movements)
            box_state: BoxAt = box_at(captures, origin)
            fc = forecast_minutes(
                g,
                roster_res.roster,
                box_state,
                day_parents,
                origin,
                allow_unmatched_players=True,
            )
            forecasts.append(fc)
            forecast_by_id[g.game_id] = fc

    minutes_summary = benchmark_forecasts(forecasts, actual_minutes)
    minutes_ci_all = paired_minutes_bootstrap(forecasts, actual_minutes, usable_only=False)
    minutes_ci_usable = paired_minutes_bootstrap(forecasts, actual_minutes, usable_only=True)

    team_results, _ = _published_games(processed_dir)
    ei_calib = team_results["calibration"]["ei"]
    pace = float(team_results["pace"])
    ei_snap = load_frozen_ei_snapshot(ei_ratings_csv)

    ei_outcomes = evaluate_matched_ei_outcomes(
        all_games,
        forecast_by_id,
        actual_minutes,
        actual_margins,
        ei_snap,
        pace=pace,
        ei_calib=ei_calib,
    )

    payload = {
        "version": VERSION,
        "dates": [d.isoformat() for d in sorted(dates)],
        "provenance": {
            "cohort_type": "2026-27_development_availability_cohort",
            "roster_clock_note": "Bill Mill daily rosters use last_modified (~07:45 ET) for Nov 27-30 development cohort",
            "ei_ratings_csv": str(ei_ratings_csv),
            "ei_ratings_as_of": ei_snap.as_of.isoformat(),
            "box_2025_sha256": sha_2025,
            "box_2026_sha256": sha_2026,
            "skipped_no_roster_games": skipped_no_roster,
            "skipped_late_schedule_games": skipped_late_schedule,
            "unmatched_movements": unmatched_movement_total,
            "shadow_44_unchanged": True,
        },
        "minutes_benchmark": minutes_summary,
        "minutes_bootstrap_all": minutes_ci_all,
        "minutes_bootstrap_usable_only": minutes_ci_usable,
        "matched_ei_outcomes": ei_outcomes,
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run #170 availability-aware minutes benchmark")
    parser.add_argument("--availability-root", type=Path, required=True)
    parser.add_argument(
        "--bill-mill-dir",
        type=Path,
        default=Path("data/raw/bill-mill-roster-observations/alias-study-v1"),
    )
    parser.add_argument("--local-captures-dir", type=Path, default=Path("data/raw/local-captures"))
    parser.add_argument(
        "--box-2025-dir", type=Path, default=Path("data/raw/2025-26/issue-133-r3-v1")
    )
    parser.add_argument(
        "--box-2026-dir",
        type=Path,
        default=Path("data/processed/2026-27/issue-303-espn-box-crosswalk-v1"),
    )
    parser.add_argument("--ei-ratings-csv", type=Path, required=True)
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/2026-27/issue-170-availability-benchmark-v1/results.json"),
    )
    parser.add_argument(
        "--dates",
        nargs="+",
        default=["2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30"],
    )
    args = parser.parse_args(argv)
    res = run_benchmark(
        availability_root=args.availability_root,
        bill_mill_dir=args.bill_mill_dir,
        local_captures_dir=args.local_captures_dir,
        box_2025_dir=args.box_2025_dir,
        box_2026_dir=args.box_2026_dir,
        ei_ratings_csv=args.ei_ratings_csv,
        processed_dir=args.processed_dir,
        output_json=args.output,
        dates=[date.fromisoformat(d) for d in args.dates],
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
