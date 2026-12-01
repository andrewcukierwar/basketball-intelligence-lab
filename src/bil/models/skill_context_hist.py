"""Shared schedule, context state, and model-arm definitions for #239 historical Skills context."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_inputs import nba_game_id
from bil.features.box import FEATURES, Appearance, Feature
from bil.features.box_build import PLAYER_LOG, TEAM_LOG
from bil.features.skill_bundle import SkillBundle
from bil.features.skill_context import (
    OPP_K_TEAM_GAMES,
    REST_CAP,
    RIDGE,
    TREND_WINDOW_DAYS,
    UNKNOWN_REST_DAYS,
    Adjustment,
    fit_adjustment,
    link_values,
)
from bil.features.skill_snapshot import SkillParams
from bil.models.rapm.multiseason import REPO_ROOT, SEASON_PINS
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

PROTOCOL = REPO_ROOT / "docs/research/historical-skills-context-protocol.md"
PROTOCOL_PIN = "5448db460abffa39fa8077281efc29c95483d5772faf656e4a95e4f810a839e5"
REGISTRATION = REPO_ROOT / "docs/research/final-rapm-history-inputs-v1.json"
REGISTRATION_PIN = "36cee3a185b5c581fe5ec7343928a035c25840b96012eca013ea7fef6063807f"
BUNDLE_MANIFEST_PIN = "97e083eae593e922a65e36412adc9b1f218a38a34e1dba318c0056f68e5bf529"
BUNDLE_RESULTS_PIN = "efcc73c338a138cc045a8cb2d3e5b57d7999cc0cb05a61517692e7e92db121ed"

OUTER_SEASONS = (2023, 2024)
CODES = tuple(f.code for f in FEATURES)
FEATURE_BY_CODE: dict[str, Feature] = {f.code: f for f in FEATURES}

# Practical NLL scales for the #239 primary pooled normalized test:
# 0.001 per 36-minute unit for rate stats, 0.0002 per attempt for fraction stats.
PRACTICAL_SCALE = np.asarray(
    [0.0002 if f.scale == 1 else 0.001 for f in FEATURES], dtype=np.float64
)

BUNDLE_EXPECTATIONS: dict[int, tuple[str, date, tuple[int, ...]]] = {
    2023: ("efcce2605c3d629c", date(2023, 6, 13), (2020, 2021, 2022)),
    2024: ("920be8426207cbba", date(2024, 6, 18), (2021, 2022, 2023)),
}

# (cal_start, eval_start, playoff_start, season_end) -- all half-open [start, stop)
SEASON_FOLDS: dict[int, tuple[date, date, date, date]] = {
    2023: (date(2023, 10, 1), date(2024, 1, 1), date(2024, 4, 15), date(2024, 7, 1)),
    2024: (date(2024, 10, 1), date(2025, 1, 1), date(2025, 4, 14), date(2025, 7, 1)),
}

ARMS: tuple[str, ...] = (
    "agnostic",
    "recal",
    "add_opp",
    "add_team",
    "add_rest",
    "add_seasonality",
    "add_designation",
    "full",
    "full_without_opp",
)

ARM_TERMS: dict[str, tuple[str, ...]] = {
    "agnostic": (),
    "recal": (),
    "add_opp": ("opp",),
    "add_team": ("team",),
    "add_rest": ("b2b", "rest_days"),
    "add_seasonality": ("trend", "calendar"),
    "add_designation": ("designation",),
    "full": ("opp", "team", "b2b", "rest_days", "trend", "calendar", "designation"),
    "full_without_opp": ("team", "b2b", "rest_days", "trend", "calendar", "designation"),
}

MIN_CAL_APPEARANCES = 1000
CALENDAR_DAYS = 196.0


@dataclass(frozen=True)
class ScheduledTeamGame:
    """One team's side of a scheduled game from team_game_logs.parquet."""

    season: int
    game_id: str
    game_date: date
    season_type: str
    team_id: str
    opp_team_id: str
    designation: float  # +1.0 home, -1.0 away, 0.0 unknown
    designation_known: bool


@dataclass(frozen=True)
class ScheduleAudit:
    games: tuple[ScheduledTeamGame, ...]
    total_games: int
    known_designation_games: int
    unknown_designation_games: int
    calibration_games: int
    regular_eval_games: int
    playoff_games: int


def verified_box_folders(data: Path) -> dict[int, Path]:
    """Verify all five #215 box snapshot manifests and parquet digests."""
    registration = read_json(checked_file(REGISTRATION, REGISTRATION_PIN))
    folders: dict[int, Path] = {}
    for season in (2020, 2021, 2022, 2023, 2024):
        pin = registration["box"][str(season)]
        folder = data / "raw" / SEASON_PINS[season].label / str(pin["snapshot"])
        manifest = read_json(checked_file(folder / "snapshot.json", pin["snapshot_sha256"]))
        if manifest["season_start_year"] != season:
            raise ValueError(f"box snapshot season mismatch for {season}")
        assets = {row["name"]: row["sha256"] for row in manifest["artifacts"]}
        for fname in (PLAYER_LOG, TEAM_LOG):
            checked_file(folder / fname, assets[fname])
        folders[season] = folder
    return folders


def load_pinned_bundles(data: Path) -> dict[int, SkillBundle]:
    """Verify #125 manifest/results and project only the 2023-24 and 2024-25 bundles."""
    root = data / "processed/expected_impact/issue-125-v1"
    manifest = read_json(checked_file(root / "manifest.json", BUNDLE_MANIFEST_PIN))
    if manifest["outputs"]["results.json"] != BUNDLE_RESULTS_PIN:
        raise ValueError("#125 manifest results.json digest mismatch")
    results = read_json(checked_file(root / "results.json", BUNDLE_RESULTS_PIN))
    by_season: dict[int, SkillBundle] = {}
    bundles_obj = results["bundles"]
    records = bundles_obj.values() if isinstance(bundles_obj, Mapping) else bundles_obj
    for record in records:
        season = int(record["scoring_season"])
        if season not in BUNDLE_EXPECTATIONS:
            continue
        fields = dict(record)
        for field in ("outcomes_through", "fit_cutoff"):
            fields[field] = date.fromisoformat(fields[field])
        fields["history_seasons"] = tuple(int(s) for s in fields["history_seasons"])
        fields["params"] = {code: SkillParams(**p) for code, p in fields["params"].items()}
        bundle = SkillBundle(**fields)
        exp_id, exp_cutoff, exp_hist = BUNDLE_EXPECTATIONS[season]
        if (
            bundle.fit_id != exp_id
            or bundle.fit_cutoff != exp_cutoff
            or bundle.history_seasons != exp_hist
        ):
            raise ValueError(f"#125 bundle for {season} differs from registered #239 metadata")
        by_season[season] = bundle
    if set(by_season) != set(OUTER_SEASONS):
        raise ValueError("missing required #125 outer bundles")
    return by_season


def load_schedule(folder: Path, season: int) -> ScheduleAudit:
    """Read team-side schedule from team_game_logs.parquet and enforce reciprocity."""
    cal_start, eval_start, po_start, end_date = SEASON_FOLDS[season]
    with duckdb.connect() as db:
        rows = db.execute(
            """SELECT game_id, team_id, game_date, home
               FROM read_parquet(?)
               WHERE left(game_id, 3) IN ('002', '004')
               ORDER BY 3, 1, CAST(team_id AS BIGINT)""",
            [str(folder / TEAM_LOG)],
        ).fetchall()
    by_game: dict[str, list[tuple[str, date, bool | None]]] = defaultdict(list)
    for raw_gid, raw_tid, gdate, home in rows:
        gid = nba_game_id(raw_gid)
        if not (cal_start <= gdate < end_date):
            raise ValueError(f"game {gid} date {gdate} outside {season} fold window")
        by_game[gid].append((str(int(raw_tid)), gdate, None if home is None else bool(home)))

    scheduled: list[ScheduledTeamGame] = []
    team_dates: set[tuple[str, date]] = set()
    known_games = 0
    unknown_games = 0
    cal_games = 0
    reg_eval_games = 0
    po_games = 0
    for gid, pair in sorted(by_game.items(), key=lambda kv: (kv[1][0][1], kv[0])):
        if len(pair) != 2 or pair[0][1] != pair[1][1] or pair[0][0] == pair[1][0]:
            raise ValueError(f"non-reciprocal team schedule rows for {gid}")
        gdate = pair[0][1]
        stype = "playoffs" if gid.startswith("004") else "regular"
        h0, h1 = pair[0][2], pair[1][2]
        if h0 is not None and h1 is not None and h0 != h1:
            desigs = (1.0 if h0 else -1.0, 1.0 if h1 else -1.0)
            known = True
            known_games += 1
        elif h0 is None and h1 is None:
            desigs = (0.0, 0.0)
            known = False
            unknown_games += 1
        else:
            raise ValueError(f"malformed designation pair for {gid}: {(h0, h1)}")

        if gdate < eval_start:
            cal_games += 1
        elif gdate < po_start:
            reg_eval_games += 1
        else:
            po_games += 1

        for idx in (0, 1):
            tid = pair[idx][0]
            opp = pair[1 - idx][0]
            if (tid, gdate) in team_dates:
                raise ValueError(f"duplicate team date {(tid, gdate)}")
            team_dates.add((tid, gdate))
            scheduled.append(
                ScheduledTeamGame(
                    season=season,
                    game_id=gid,
                    game_date=gdate,
                    season_type=stype,
                    team_id=tid,
                    opp_team_id=opp,
                    designation=desigs[idx],
                    designation_known=known,
                )
            )
    scheduled.sort(key=lambda g: (g.game_date, g.game_id, int(g.team_id)))
    return ScheduleAudit(
        games=tuple(scheduled),
        total_games=len(by_game),
        known_designation_games=known_games,
        unknown_designation_games=unknown_games,
        calibration_games=cal_games,
        regular_eval_games=reg_eval_games,
        playoff_games=po_games,
    )


def calendar_progression(season: int, cutoff: date) -> float:
    opening = date(season, 10, 1)
    return float(np.clip((cutoff - opening).days / CALENDAR_DAYS, 0.0, 1.0))


class SeasonContextState:
    """Strictly chronological within-season team/opponent/league/rest context accumulator."""

    def __init__(self, season: int) -> None:
        self.season = season
        self.last_ingested: date | None = None
        self.own_totals: dict[str, FloatArray] = defaultdict(lambda: np.zeros((2, len(FEATURES))))
        self.allowed_totals: dict[str, FloatArray] = defaultdict(
            lambda: np.zeros((2, len(FEATURES)))
        )
        self.team_last_date: dict[str, date] = {}
        self.daily_league: dict[date, FloatArray] = {}
        self.daily_team_games: dict[date, int] = {}
        self.league_total = np.zeros((2, len(FEATURES)))
        self.team_games_total = 0

    def ingest_day(
        self,
        day: date,
        day_schedule: Sequence[ScheduledTeamGame],
        day_appearances: Sequence[Appearance],
    ) -> None:
        if self.last_ingested is not None and day <= self.last_ingested:
            raise ValueError("context state must be ingested in strictly increasing date order")
        if any(g.game_date != day for g in day_schedule):
            raise ValueError("schedule batch date mismatch")
        if any(a.game_date != day for a in day_appearances):
            raise ValueError("appearance batch date mismatch")

        sched_map = {(g.game_id, g.team_id): g for g in day_schedule}
        produced: dict[tuple[str, str], FloatArray] = {}
        for row in day_appearances:
            key = (row.game_id, row.team_id)
            if key not in sched_map:
                raise ValueError(f"appearance {key} missing from team schedule on {day}")
            tot = produced.setdefault(key, np.zeros((2, len(FEATURES))))
            for f, feature in enumerate(FEATURES):
                num, den = feature.numerator(row), feature.denominator(row)
                if num is not None and den is not None:
                    tot[0, f] += num
                    tot[1, f] += den / feature.scale

        day_sum = np.zeros((2, len(FEATURES)))
        day_tg = 0
        for g in day_schedule:
            own = produced.get((g.game_id, g.team_id), np.zeros((2, len(FEATURES))))
            opp = produced.get((g.game_id, g.opp_team_id), np.zeros((2, len(FEATURES))))
            self.own_totals[g.team_id] += own
            self.allowed_totals[g.team_id] += opp
            self.team_last_date[g.team_id] = day
            day_sum += own
            day_tg += 1

        if day_tg > 0:
            self.daily_league[day] = day_sum
            self.daily_team_games[day] = day_tg
            self.league_total += day_sum
            self.team_games_total += day_tg
        self.last_ingested = day

    def features_for_day(
        self, day: date, day_schedule: Sequence[ScheduledTeamGame]
    ) -> tuple[dict[str, dict[str, FloatArray]], dict[str, Any]]:
        """Compute strictly-earlier context columns for every scheduled team-game on `day`."""
        if self.last_ingested is not None and day <= self.last_ingested:
            raise ValueError(f"context query on {day} is not strictly after {self.last_ingested}")
        m = len(day_schedule)
        b2b = np.zeros(m, dtype=np.float64)
        rest_days = np.full(m, float(UNKNOWN_REST_DAYS), dtype=np.float64)
        rest_known = np.zeros(m, dtype=np.bool_)
        designation = np.array([g.designation for g in day_schedule], dtype=np.float64)
        designation_known = np.array([g.designation_known for g in day_schedule], dtype=np.bool_)
        cal = np.full(m, calendar_progression(self.season, day), dtype=np.float64)

        max_rest_date: date | None = None
        for i, g in enumerate(day_schedule):
            prev = self.team_last_date.get(g.team_id)
            if prev is not None:
                if prev >= day:
                    raise ValueError(f"rest source date {prev} >= {day}")
                days = (day - prev).days
                rest_known[i] = True
                b2b[i] = 1.0 if days == 1 else 0.0
                rest_days[i] = float(min(days - 1, REST_CAP))
                if max_rest_date is None or prev > max_rest_date:
                    max_rest_date = prev

        # 28-day recent league totals over [day - 28, day)
        recent_total = np.zeros((2, len(FEATURES)))
        for d, arr in self.daily_league.items():
            if 0 < (day - d).days <= TREND_WINDOW_DAYS:
                recent_total += arr

        by_code: dict[str, dict[str, FloatArray]] = {}
        for f, feature in enumerate(FEATURES):
            opp_arr = np.zeros(m, dtype=np.float64)
            team_arr = np.zeros(m, dtype=np.float64)
            trend_arr = np.zeros(m, dtype=np.float64)
            ld = self.league_total[1, f]
            if ld > 0 and self.team_games_total > 0:
                m_rate = float(self.league_total[0, f] / ld)
                link_m = float(link_values(feature, np.array([m_rate]))[0])
                k = OPP_K_TEAM_GAMES * ld / self.team_games_total
                for i, g in enumerate(day_schedule):
                    o_tot = self.allowed_totals.get(g.opp_team_id)
                    o_num = float(o_tot[0, f]) if o_tot is not None else 0.0
                    o_den = float(o_tot[1, f]) if o_tot is not None else 0.0
                    o_rate = (o_num + k * m_rate) / (o_den + k)
                    opp_arr[i] = float(link_values(feature, np.array([o_rate]))[0]) - link_m

                    t_tot = self.own_totals.get(g.team_id)
                    t_num = float(t_tot[0, f]) if t_tot is not None else 0.0
                    t_den = float(t_tot[1, f]) if t_tot is not None else 0.0
                    t_rate = (t_num + k * m_rate) / (t_den + k)
                    team_arr[i] = float(link_values(feature, np.array([t_rate]))[0]) - link_m

                rd = recent_total[1, f]
                if rd > 0:
                    r_rate = float(recent_total[0, f] / rd)
                    t_val = float(link_values(feature, np.array([r_rate]))[0]) - link_m
                    trend_arr[:] = t_val

            by_code[feature.code] = {
                "opp": opp_arr,
                "team": team_arr,
                "b2b": b2b,
                "rest_days": rest_days,
                "trend": trend_arr,
                "calendar": cal,
                "designation": designation,
                "designation_known": designation_known.astype(np.float64),
                "rest_known": rest_known.astype(np.float64),
            }

        meta = {
            "max_box_source_date": self.last_ingested.isoformat() if self.last_ingested else None,
            "max_rest_source_date": max_rest_date.isoformat() if max_rest_date else None,
            "team_games_ingested": self.team_games_total,
        }
        return by_code, meta


def fit_arm_adjustment(
    feature: Feature,
    terms: Sequence[str],
    columns: Mapping[str, FloatArray],
    designation_known: NDArray[np.bool_],
    offset: FloatArray,
    numerator: FloatArray,
    exposure: FloatArray,
    ridge: float = RIDGE,
) -> Adjustment:
    """Fit an arm using #33 penalized MLE; map missing designation to 0 after standardization."""
    rows = np.arange(offset.size, dtype=np.int64)
    if "designation" not in terms or designation_known.all():
        return fit_adjustment(feature, terms, columns, rows, offset, numerator, exposure, ridge)
    # Protocol: standardize designation on known rows, then map unknown designation to 0.0.
    desig_vals = columns["designation"]
    known_vals = desig_vals[designation_known]
    mu = float(known_vals.mean()) if known_vals.size else 0.0
    sd = float(known_vals.std()) if known_vals.size else 0.0
    if sd <= 1e-12:
        reduced = tuple(t for t in terms if t != "designation")
        return fit_adjustment(feature, reduced, columns, rows, offset, numerator, exposure, ridge)
    # Fit on pre-standardized designation where unknown rows equal mu (so (x - mu)/sd == 0).
    patched = dict(columns)
    patched["designation"] = np.where(designation_known, desig_vals, mu)
    adj = fit_adjustment(feature, terms, patched, rows, offset, numerator, exposure, ridge)
    return adj


def eval_arm_delta(
    adj: Adjustment,
    columns: Mapping[str, FloatArray],
    designation_known: NDArray[np.bool_],
) -> FloatArray:
    """Evaluate link-scale additive adjustment delta (without base offset)."""
    m = len(designation_known)
    total = np.full(m, adj.beta0, dtype=np.float64)
    for name, b, mu, sd in zip(adj.terms, adj.beta, adj.mean, adj.std, strict=True):
        z = (columns[name] - mu) / sd
        if name == "designation":
            z = np.where(designation_known, z, 0.0)
        total = total + b * z
    return total
