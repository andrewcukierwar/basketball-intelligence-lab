"""Shared M12 game contract: v6 minutes, one context head, one game scorecard (#767, #768).

Every arm enters as a per-game slot-sum net differential on the same ``Return-EB-v6``
minutes. ``forecast`` scale-matches it walk-forward and fits the v10 context head with
every rating-derived side feature set to zero, so arms differ only in their rating signal.
No market input is read. Everything here is ``retrospective_exposed``.
"""

from __future__ import annotations

import hashlib
import json
import pickle
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.sub13_reports import PINS as REPORT_PINS
from bil.data.sub13_reports import load_reports
from bil.evaluation import sub13_baseline as baseline
from bil.evaluation.sub13_baseline import DEV, SCOPES, STRESS, Forecast
from bil.evaluation.sub13_consensus_eval import _paired_week_boot, _substitute_eb_684
from bil.evaluation.sub13_development import metrics, subset
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_shotquality import build_lc_xortg_srs
from bil.evaluation.sub13_workload import workloads
from bil.models import m12_direct_margin_v2 as v2
from bil.models.sub13_consensus import compute_arm_slot_diffs, consensus_netdiff
from bil.models.sub13_v4 import V4_SLOPE_HL_DAYS, load_ledger_reason_buckets
from bil.models.sub13_v6 import (
    V6_AVAIL_FIRST_SEASON,
    compute_long_term_out_diff,
    load_sdv_reports_t30,
    merge_reports_with_sdv_backfill,
)
from bil.models.sub13_v7 import (
    compute_new_teammate_share_diff,
    extract_era_invariant_intraday,
    load_roster_events_index,
)
from bil.models.sub13_v8 import compute_season_schedule_features
from bil.models.sub13_v9 import (
    V9_CAP_ALPHA,
    V9_HEIGHT_BETA,
    V9_HEIGHT_SIGMA,
    compute_3p_style_matchup_diff,
    load_causal_player_bio,
    return_eb_v6_minutes,
)
from bil.models.sub13_v10 import fit_v10_consensus_head
from bil.models.team_outcomes import BoxIndex

INDEX_FIRST_SEASON = 2012
LEDGER = "processed/injury-ledger-669/full-v6"


@dataclass(frozen=True)
class Shared:
    """Inputs that every arm consumes unchanged."""

    pool: list[Game]
    avail: list[Game]
    minutes: dict[tuple[int, str], dict[int, float]]
    panel: dict[int, Any]
    lc_xortg_net: dict[int, float]
    lt_out_diff: dict[int, float]
    new_tm_diff: dict[int, float]
    gnum_map: dict[int, float]
    dens34_diff: dict[int, float]
    m3p_diff: dict[int, float]


def build_shared(data: Path, ratings_csv: Path, panel_cache: Path) -> Shared:
    """Rebuild the v10 pregame minutes and context features without any rating solve."""
    pool, ratings = baseline.load_pool(data, ratings_csv, STRESS[-1])
    avail = [g for g in pool if g.season >= DEV[0]]
    games_18 = [g for g in pool if g.season >= V6_AVAIL_FIRST_SEASON]
    _, logs, _ = v2.load_extended_games_and_logs(
        data, list(range(INDEX_FIRST_SEASON, STRESS[-1] + 1))
    )
    index_warm = BoxIndex.build(logs)
    del logs
    reports_669 = load_reports(data / LEDGER, lead_minutes=30)
    ids = {g.game_id for g in avail}
    reason_669 = load_ledger_reason_buckets(
        data / LEDGER, ids, lead_minutes=30, expected_pins=REPORT_PINS
    )
    origins = {g.game_id: reports_669[g.game_id].origin for g in avail if g.game_id in reports_669}
    sdv_reports, sdv_reasons, _ = load_sdv_reports_t30(
        data, games_18, lead_minutes=30, origin_overrides=origins
    )
    reports, reasons, _ = merge_reports_with_sdv_backfill(
        games_18, reports_669, reason_669, sdv_reports, sdv_reasons
    )
    panel = workloads(games_18, index_warm, reports)
    lt_out = compute_long_term_out_diff(games_18, panel, reports, index_warm)
    events, arrivals = load_roster_events_index(data)
    minutes, _ = return_eb_v6_minutes(
        games_18,
        panel,
        reports,
        index_warm,
        reasons,
        {g.game_id_str: abs(float(g.margin)) for g in pool},
        events,
        arrivals,
        extract_era_invariant_intraday(data, games_18, reports),
        load_causal_player_bio(data, max(g.season for g in avail)),
        cap_alpha=V9_CAP_ALPHA,
        height_beta=V9_HEIGHT_BETA,
        height_sigma=V9_HEIGHT_SIGMA,
    )
    gnum, dens34 = compute_season_schedule_features(pool)
    lc_net, _ = build_lc_xortg_srs(pool, data, panel_cache, ratings)
    pool_v6 = _substitute_eb_684(pool, ratings, {k: v for k, v in minutes.items() if k[0] in ids})
    return Shared(
        pool=pool_v6,
        avail=[g for g in pool_v6 if g.season >= DEV[0]],
        minutes={k: dict(v) for k, v in minutes.items()},
        panel=dict(panel),
        lc_xortg_net=dict(lc_net),
        lt_out_diff=dict(lt_out),
        new_tm_diff=dict(compute_new_teammate_share_diff(games_18, minutes, index_warm)),
        gnum_map=dict(gnum),
        dens34_diff=dict(dens34),
        m3p_diff=dict(compute_3p_style_matchup_diff(pool, data)),
    )


def load_shared(cache: Path, data: Path, ratings_csv: Path, panel_cache: Path) -> Shared:
    """Build once, then reuse. The cache is private output of this module only."""
    if cache.exists():
        with cache.open("rb") as stream:
            shared = pickle.load(stream)  # noqa: S301 - written by this function
        if not isinstance(shared, Shared):
            raise ValueError("unexpected shared cache contents")
        return shared
    shared = build_shared(data, ratings_csv, panel_cache)
    with cache.open("xb") as stream:
        pickle.dump(shared, stream)
    return shared


def shared_digest(shared: Shared) -> str:
    """Digest of every game-level and minute input that all arms must see identically."""
    features = (
        shared.lc_xortg_net,
        shared.lt_out_diff,
        shared.new_tm_diff,
        shared.gnum_map,
        shared.dens34_diff,
        shared.m3p_diff,
    )
    payload = {
        "games": [
            (g.game_id, g.netdiff_slots, g.margin, g.rest_diff_cap3, g.pace_rolling)
            for g in shared.pool
        ],
        "minutes": sorted((k[0], k[1], sorted(v.items())) for k, v in shared.minutes.items()),
        "features": [sorted(f.items()) for f in features],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def arm_signal(shared: Shared, adapter: Any, name: str) -> np.ndarray:
    """Per-game home-minus-away slot-sum net rating on the shared minutes."""
    return compute_arm_slot_diffs(shared.avail, shared.minutes, {name: adapter}, (name,))[name]


def forecast(shared: Shared, signal: np.ndarray) -> dict[int, Forecast]:
    """Fit the common head to one rating signal (ordered like ``shared.avail``)."""
    if signal.shape != (len(shared.avail),) or not np.isfinite(signal).all():
        raise ValueError("signal must be finite and cover every 2021-25 game in order")
    net = consensus_netdiff(
        shared.pool,
        shared.avail,
        {"arm": signal},
        ("arm",),
        w684=0.0,
        slope_hl_days=V4_SLOPE_HL_DAYS,
    )
    # Before 2021 every arm trains on the same #684 slot sums and no rating side features.
    zeros = {g.game_id: 0.0 for g in shared.pool}
    return fit_v10_consensus_head(
        shared.pool,
        shared.panel,
        net,
        shared.lc_xortg_net,
        warm_v10_net={g.game_id: float(g.netdiff_slots) for g in shared.pool},
        warm_v10_od_asym=zeros,
        od_prod_diff=zeros,
        lt_out_diff=shared.lt_out_diff,
        new_tm_diff=shared.new_tm_diff,
        gnum_map=shared.gnum_map,
        dens34_diff=shared.dens34_diff,
        m3p_diff=shared.m3p_diff,
    )


def calibration_slope(y: np.ndarray, probability: np.ndarray) -> float:
    """Slope of a logistic fit of the outcome on the forecast logit; 1 is calibrated."""
    p = np.clip(probability, 1e-9, 1 - 1e-9)
    x = np.column_stack([np.ones_like(p), np.log(p / (1 - p))])
    beta = np.zeros(2)
    for _ in range(50):
        mu = 1.0 / (1.0 + np.exp(-(x @ beta)))
        step = np.linalg.solve(x.T @ (x * (mu * (1 - mu))[:, None]) + 1e-12 * np.eye(2),
                               x.T @ (y - mu))  # fmt: skip
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-10:
            break
    return float(beta[1])


def scopes(games: Sequence[Game]) -> dict[str, list[Game]]:
    """Scorecard periods present in ``games``."""
    out = {str(year): [g for g in games if g.season == year] for year in (*DEV, *STRESS)}
    out["dev"] = [g for g in games if g.season in DEV]
    for name, years in SCOPES.items():
        out["combined" if name == "all" else name] = [g for g in games if g.season in years]
    return {name: rows for name, rows in out.items() if rows}


def scorecard(
    games: Sequence[Game],
    forecasts: Mapping[str, Mapping[int, Forecast]],
    contrasts: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    """Game metrics per period and week-clustered paired differences."""
    result: dict[str, Any] = {}
    for period, rows in scopes(games).items():
        y = np.array([g.margin > 0 for g in rows], dtype=np.float64)
        arms: dict[str, Any] = {}
        for name, fc in forecasts.items():
            stats = metrics(rows, subset(rows, fc))
            stats["calibration_slope"] = calibration_slope(
                y, np.array([fc[g.game_id].probability for g in rows])
            )
            arms[name] = stats
        result[period] = {"games": len(rows), "arms": arms}
        result[period]["paired"] = {
            f"{a}_minus_{b}": _paired_week_boot(
                rows, subset(rows, forecasts[a]), subset(rows, forecasts[b])
            )
            for a, b in contrasts
        }
    return result
