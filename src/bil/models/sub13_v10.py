"""M12 v3 Iteration 9 (#756, v3-xRAPM-v10): Three-family Kalman current-impact consensus,
asymmetric unit-scaled xSPM, and non-additive Offense x Opponent-Defense matchup interaction.

Extends #754 (v3-xRAPM-v9) with three strictly-causal additions:
1. External free strictly-causal 3rd model family (`sdv_current_impact`) from SHA-256-pinned
   `sportsdataverse/sportsdataverse-data` `nba_current_impact_{2013..2026}.parquet` releases
   (BB-D39 sequential possession Kalman filter fitted on 2007-2013 + walk-forward REML box prior
   trained on 1997..s-1), entering `consensus_netdiff` as an 11-arm 3-family consensus
   (0.25 Core6 / 0.50 v10 hierarchical xRAPM / 0.25 sdv_current_impact).
2. Unit-SD rescaling on #754's 8 low-variance BPM2/height interaction columns (cols 74..77 * 8.0,
   cols 78..81 * 2.5) paired with asymmetric O/D ridge penalties in the coupled joint xSPM solve
   (pen_o = 15,000.0, pen_d = 35,000.0).
3. Non-additive Offense x Opponent-Defense matchup interaction `od_prod_diff`
   (`(ho * (-ad) - ao * (-hd)) / 10.0`, pen = 300.0) built from the unified conditional (2/3, 1/3)
   `(v10, sdv_current_impact)` O/D blend (matching the exact 0.50 : 0.25 consensus ratio), with a
   second candidate mode (`v10_3fam_warm_odp`) applying the same (2/3, 1/3) blend across all
   seasons >= 2016 to `warm_v10_net` (used by Stage 1 on 2016-2020) and `warm_v10_od_asym`
   (used by Stage 1 col 14 on all seasons >= 2016).

Every Cholesky solve uses numpy.linalg.cholesky + scipy.linalg.solve_triangular via
`v4._cho_solve_691` (#691 guard).
"""

from __future__ import annotations

import bisect
import hashlib
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy import sparse  # type: ignore[import-untyped]

from bil.evaluation.sub13_baseline import DEV, Forecast, require_keys
from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_workload import Panel
from bil.models import (
    m12_direct_margin_v2 as v2,
)
from bil.models import (
    sub13_consensus as cons,
)
from bil.models import (
    sub13_v4 as v4,
)
from bil.models import (
    sub13_v6 as v6,
)
from bil.models import (
    sub13_v7 as v7,
)
from bil.models import (
    sub13_v8 as v8,
)
from bil.models import (
    sub13_v9 as v9,
)
from bil.models import (
    sub13_xrapm as xrapm_base,
)
from bil.models.team_outcomes import BoxIndex, project_minutes

FloatArray = NDArray[np.float64]

V10_VERSION = "v3-xrapm-v10-756"

# Asymmetric O/D xSPM penalties and unit-SD rescaling factors for cols 74..81
V10_XSPM_PEN_O = 15_000.0
V10_XSPM_PEN_D = 35_000.0
V10_BPM2_INTERACT_SCALE = 8.0
V10_HEIGHT_INTERACT_SCALE = 2.5

# Conditional (v10, sdv_current_impact) O/D blend weight: 0.25 / (0.50 + 0.25) = 1/3
V10_CI_OD_WEIGHT = 1.0 / 3.0

# Stage-1 ridge penalty for non-additive Offense x Opponent-Defense matchup interaction
V10_PENALTY_OD_PROD = 300.0

# 11-arm 3-family consensus (0.25 Core6, 0.50 v10 xRAPM, 0.25 sdv_current_impact)
V10_SDV_CI_ARM = "sdv_current_impact"
V10_ALL11_ARMS: tuple[str, ...] = (*v8.V8_ALL10_ARMS, V10_SDV_CI_ARM)
V10_3FAM_WEIGHTS: dict[str, float] = {
    **{arm: 0.25 / len(cons.CORE6_ARMS) for arm in cons.CORE6_ARMS},
    **{arm: 0.50 / len(v8.V8_XRAPM_ARMS) for arm in v8.V8_XRAPM_ARMS},
    V10_SDV_CI_ARM: 0.25,
}

# SHA-256 pins for public sportsdataverse/sportsdataverse-data nba_current_impact_{2013..2026}.parquet
SDV_CURRENT_IMPACT_SUBDIR = Path("raw/sdv-current-impact-756")
SDV_CURRENT_IMPACT_FIRST_EY = 2013
SDV_CURRENT_IMPACT_SHA256: dict[int, str] = {
    2013: "80e2a53d7cb50632bd21334e5eabf242a0226aacf6bc4dd9dea2c2fc3ca58077",
    2014: "90ae0b16e29197e59a4ce92e7da1f4eac9c1d654f537e69bd5433fab30b97451",
    2015: "e5954f42ddefc02b1eb427b4495cf73193f35271105c12fb017af8263e073302",
    2016: "3544f7503734a5831ce53994936f961e98e9a1314d164fbe3f4b3a558a544403",
    2017: "bed0caf1f217d9b5970bc14293cdc943b87eea97f22597da86f431fa456e4bca",
    2018: "867fb3cd13efd6711d88091add797270ff8e79f1e083148350ba28cbca0c2f09",
    2019: "e83d7b83bce02a8e16c0bd6465e80ca0df2958262b6728c8dd2a4278b89c9664",
    2020: "6467fef21b2c980db442b787edeafba63b2b4d18941f300c0504ee9ab6b6d22f",
    2021: "f21692bcf0305733fa4260433bb8c76c808b00c72bc1a46a5e019c06912689b5",
    2022: "47b9ac9c557350cf18af6fa0f61a11084ec278cf402c035829ee0b4e15aca7c5",
    2023: "d14087cc51b6f31537aa3389e6bc3c7ef32795e8d9749c1c5a218ba8b05fda31",
    2024: "92d05f43c4e6ec7db947c9842e55d596975366fb0daa3a286ef02fabfe9ec6e5",
    2025: "7a291b1a1fceba238d991dac047756cd85a5bed839bafe0bee21cd47c492e95a",
    2026: "929b8ba1d8d35bc40ae90180b5fff734619f50fd3c0388dd1cb942f7c2ddfe1a",
}

SdvCiSnapshot = tuple[dict[int, float], dict[int, float], float, float, float]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_causal_sdv_current_impact(
    data_root: Path,
    max_season: int,
) -> tuple[list[int], dict[int, SdvCiSnapshot], dict[str, object]]:
    """Load SHA-256-verified, strictly-causal sportsdataverse `nba_current_impact` snapshots.

    Loads only end-year files ``2013 .. max_season + 1`` (so DEV ``max_season = 2022`` reads
    strictly ``2013..2023`` and never touches stress seasons ``2024..2026``). Fails closed on
    any SHA-256 mismatch, season mismatch, duplicate ``(player_id, as_of)``, null/non-finite
    rating, or ``last_game_date >= as_of`` causality violation.
    """
    max_ey = max_season + 1
    ci_dir = data_root / SDV_CURRENT_IMPACT_SUBDIR
    ci_by_date: dict[int, SdvCiSnapshot] = {}
    seasons_loaded: list[int] = []
    rows_total = 0

    for ey in range(SDV_CURRENT_IMPACT_FIRST_EY, max_ey + 1):
        expected_sha = SDV_CURRENT_IMPACT_SHA256.get(ey)
        if expected_sha is None:
            raise ValueError(f"missing SHA-256 pin for nba_current_impact_{ey}.parquet")
        fp = ci_dir / f"nba_current_impact_{ey}.parquet"
        if not fp.exists():
            raise FileNotFoundError(f"missing pinned sdv current impact file: {fp}")
        actual_sha = _sha256_file(fp)
        if actual_sha != expected_sha:
            raise ValueError(
                f"SHA-256 mismatch for nba_current_impact_{ey}.parquet: "
                f"{actual_sha} != {expected_sha}"
            )
        with duckdb.connect() as db:
            rows = db.execute(
                "SELECT player_id, as_of, season, last_game_date, "
                "o_current_impact, d_current_impact "
                "FROM read_parquet(?)",
                [str(fp)],
            ).fetchall()

        by_asof: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
        seen_keys: set[tuple[int, int]] = set()
        for pid_raw, as_of_raw, season_raw, lgd_raw, oci_raw, dci_raw in rows:
            rows_total += 1
            if int(season_raw) != ey:
                raise ValueError(
                    f"season mismatch in nba_current_impact_{ey}.parquet: {season_raw}"
                )
            if not isinstance(as_of_raw, date):
                raise TypeError(f"expected date as_of in {ey}, got {type(as_of_raw)}")
            if lgd_raw is not None:
                if not isinstance(lgd_raw, date):
                    raise TypeError(f"expected date last_game_date in {ey}, got {type(lgd_raw)}")
                if lgd_raw >= as_of_raw:
                    raise ValueError(
                        f"causality violation in nba_current_impact_{ey}.parquet: "
                        f"last_game_date={lgd_raw} >= as_of={as_of_raw}"
                    )
            if oci_raw is None or dci_raw is None:
                raise ValueError(f"null o/d_current_impact in nba_current_impact_{ey}.parquet")
            oci = float(oci_raw)
            dci = float(dci_raw)
            if not (math.isfinite(oci) and math.isfinite(dci)):
                raise ValueError(f"nonfinite o/d_current_impact in nba_current_impact_{ey}.parquet")
            pid = int(pid_raw)
            d_ord = as_of_raw.toordinal()
            key = (pid, d_ord)
            if key in seen_keys:
                raise ValueError(f"duplicate (player_id, as_of)={key} in {ey}")
            seen_keys.add(key)
            by_asof[d_ord].append((pid, oci, dci))

        for d_ord, rlist in by_asof.items():
            if d_ord in ci_by_date:
                raise ValueError(f"duplicate snapshot date {date.fromordinal(d_ord)} across files")
            om = {p: o for p, o, _ in rlist}
            dm = {p: d for p, _, d in rlist}
            o_arr = np.array([o for _, o, _ in rlist], dtype=np.float64)
            d_arr = np.array([d for _, _, d in rlist], dtype=np.float64)
            net_arr = o_arr + d_arr
            ci_by_date[d_ord] = (
                om,
                dm,
                float(np.percentile(net_arr, 15.0)),
                float(np.percentile(o_arr, 15.0)),
                float(np.percentile(d_arr, 15.0)),
            )
        seasons_loaded.append(ey)

    ci_dates = sorted(ci_by_date.keys())
    audit: dict[str, object] = {
        "sdv_ci_seasons_loaded": seasons_loaded,
        "sdv_ci_rows": rows_total,
        "sdv_ci_snapshots": len(ci_dates),
    }
    return ci_dates, ci_by_date, audit


def compute_sdv_ci_slot_and_od(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    games_18_plus: Sequence[Game],
    eb_v6_minutes: Mapping[tuple[int, str], Mapping[int, float]],
    index_warm: BoxIndex,
    ci_dates: Sequence[int],
    ci_by_date: Mapping[int, SdvCiSnapshot],
) -> tuple[
    FloatArray,
    dict[int, float],
    dict[int, float],
    dict[int, tuple[float, float, float, float]],
    dict[str, object],
]:
    """Project strictly-causal ``sdv_current_impact`` net and O/D onto all pool and avail games.

    For each game ``g``, looks up the latest snapshot with ``as_of_ord <= g.day.toordinal()``.
    Combined with the fail-closed ``last_game_date < as_of`` check at load time, every rating
    depends strictly on games played before ``g.day``.
    """
    av_idx = {g.game_id: i for i, g in enumerate(avail_games)}
    g18_ids = {g.game_id for g in games_18_plus}
    ci_avail = np.zeros(len(avail_games), dtype=np.float64)
    ci_warm_net: dict[int, float] = {}
    ci_warm_od: dict[int, float] = {}
    ci_raw_od: dict[int, tuple[float, float, float, float]] = {}

    hit_m_tot = 0.0
    all_m_tot = 0.0
    avail_matched_games = 0

    for g in pool:
        pos = bisect.bisect_right(ci_dates, g.day.toordinal()) - 1
        if pos < 0:
            if g.game_id in av_idx:
                raise ValueError(f"missing prior sdv_current_impact snapshot for game {g.game_id}")
            continue
        om, dm, cn, co, cd = ci_by_date[ci_dates[pos]]
        if g.game_id in g18_ids:
            hm = eb_v6_minutes[(g.game_id, g.home_team)]
            am = eb_v6_minutes[(g.game_id, g.away_team)]
        else:
            hm = project_minutes(index_warm, g.season, g.home_team, g.day).minutes
            am = project_minutes(index_warm, g.season, g.away_team, g.day).minutes

        def _team_proj(
            mins_map: Mapping[int, float],
        ) -> tuple[float, float, float, float, float]:
            o_s = d_s = n_s = h_m = t_m = 0.0
            for p, m in mins_map.items():
                if m <= 0.0:
                    continue
                t_m += m
                if p in om:
                    ov = om[p]
                    dv = dm[p]
                    o_s += (m / 48.0) * ov
                    d_s += (m / 48.0) * dv
                    n_s += (m / 48.0) * (ov + dv)
                    h_m += m
                else:
                    o_s += (m / 48.0) * co
                    d_s += (m / 48.0) * cd
                    n_s += (m / 48.0) * cn
            return o_s, d_s, n_s, h_m, t_m

        ho, hd, hn, h_hm, h_tm = _team_proj(hm)
        ao, ad, an, a_hm, a_tm = _team_proj(am)
        ci_warm_net[g.game_id] = hn - an
        ci_warm_od[g.game_id] = (ho - ao) - (hd - ad)
        ci_raw_od[g.game_id] = (ho, hd, ao, ad)
        if g.game_id in av_idx:
            ci_avail[av_idx[g.game_id]] = hn - an
            hit_m_tot += h_hm + a_hm
            all_m_tot += h_tm + a_tm
            avail_matched_games += 1

    if not np.isfinite(ci_avail).all():
        raise ValueError("nonfinite sdv_current_impact avail slot diffs")
    if avail_matched_games != len(avail_games):
        raise ValueError(
            f"sdv_current_impact avail coverage mismatch: {avail_matched_games} != {len(avail_games)}"
        )

    audit: dict[str, object] = {
        "sdv_ci_avail_games": avail_matched_games,
        "sdv_ci_warm_games": len(ci_warm_net),
        "sdv_ci_avail_minute_match_rate": hit_m_tot / max(all_m_tot, 1.0),
    }
    return ci_avail, ci_warm_net, ci_warm_od, ci_raw_od, audit


def _scale_v10_bpm2_interactions(
    snaps_82: Mapping[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]],
) -> dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]]:
    """Rescale #754's 8 low-variance BPM2/height interaction columns (cols 74..81) to ~unit SD."""
    out: dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]] = {}
    for key, (f82, act_mask) in snaps_82.items():
        if f82.shape[1] != v9.V9_N_SPM_FEATURES:
            raise ValueError(f"expected {v9.V9_N_SPM_FEATURES} features, got {f82.shape[1]}")
        f_scaled = f82.copy()
        f_scaled[:, 74:78] *= V10_BPM2_INTERACT_SCALE
        f_scaled[:, 78:82] *= V10_HEIGHT_INTERACT_SCALE
        out[key] = (f_scaled, act_mask)
    return out


def _fit_xspm_weights_asym(
    eval_season: int,
    feat_snaps: Mapping[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]],
    season_g: Mapping[int, Any],
    season_h: Mapping[int, FloatArray],
    off_base: int,
    def_base: int,
    *,
    pen_o: float = V10_XSPM_PEN_O,
    pen_d: float = V10_XSPM_PEN_D,
) -> tuple[FloatArray, FloatArray]:
    """Fit coupled possession-level xSPM_O and xSPM_D strictly on seasons < eval_season.

    Identical to ``xrapm_base._fit_xspm_weights_for_season`` except for separate offensive
    (``pen_o``) and defensive (``pen_d``) ridge penalties and solving via ``v4._cho_solve_691``.
    Slices sparse ``season_g[tr_s]`` strictly onto players appearing in ``tr_s`` for exact
    dev-to-stress BLAS parity.
    """
    sample_f = next(iter(feat_snaps.values()))[0]
    k_feat = sample_f.shape[1]
    d_red = 9 + 2 * k_feat
    g_red = np.zeros((d_red, d_red), dtype=np.float64)
    h_red = np.zeros(d_red, dtype=np.float64)

    for tr_s in range(xrapm_base.XRAPM_SPM_FIRST_TRAIN, eval_season):
        f_tr_full, _ = feat_snaps[(tr_s, date(tr_s, 10, 1).toordinal())]
        gy = season_g[tr_s]
        hy = season_h[tr_s]
        gy_oo_full = gy[off_base:def_base, off_base:def_base]
        gy_dd_full = gy[def_base:, def_base:]
        seen_tr = np.flatnonzero(
            (np.asarray(gy_oo_full.diagonal()).ravel() > 0.0)
            | (np.asarray(gy_dd_full.diagonal()).ravel() > 0.0)
        )
        f_tr = f_tr_full[seen_tr]
        off_idx = off_base + seen_tr
        def_idx = def_base + seen_tr

        g_cc = gy[:9, :9].toarray()
        g_co = np.asarray(gy[:9, off_idx] @ f_tr)
        g_cd = np.asarray(gy[:9, def_idx] @ f_tr)
        g_oo = np.asarray(f_tr.T @ (gy[off_idx, :][:, off_idx] @ f_tr))
        g_od = np.asarray(f_tr.T @ (gy[off_idx, :][:, def_idx] @ f_tr))
        g_dd = np.asarray(f_tr.T @ (gy[def_idx, :][:, def_idx] @ f_tr))
        g_red += np.block([[g_cc, g_co, g_cd], [g_co.T, g_oo, g_od], [g_cd.T, g_od.T, g_dd]])
        h_red += np.concatenate([hy[:9], f_tr.T @ hy[off_idx], f_tr.T @ hy[def_idx]])

    pen_spm = np.concatenate([np.full(9, 10.0), np.full(k_feat, pen_o), np.full(k_feat, pen_d)])
    pen_spm[0] = 1e-6
    pen_spm[9] = 1e6
    pen_spm[9 + k_feat] = 1e6
    sol = v4._cho_solve_691(g_red + np.diag(pen_spm), h_red)
    return sol[9 : 9 + k_feat], sol[9 + k_feat :]


def compute_v10_xrapm_suite(
    pool: Sequence[Game],
    avail_games: Sequence[Game],
    eb_v6_minutes: Mapping[tuple[int, str], Mapping[int, float]],
    index: BoxIndex,
    data_root: Path,
    panel_cache_dir: Path,
    bio_by_ey: Mapping[int, Mapping[int, tuple[float | None, float | None]]],
    ci_raw_od: Mapping[int, tuple[float, float, float, float]],
    *,
    playoff_weight: float = v8.V8_PLAYOFF_WEIGHT,
    team_lam: float = v8.V8_TEAM_LAM,
    pen_o: float = V10_XSPM_PEN_O,
    pen_d: float = V10_XSPM_PEN_D,
    ci_od_weight: float = V10_CI_OD_WEIGHT,
) -> tuple[
    dict[str, FloatArray],
    dict[int, float],
    dict[int, float],
    dict[int, float],
    dict[str, object],
]:
    """Compute strictly-causal v10 hierarchical Team+Player xRAPM suite and O×D matchup product.

    Identical to ``sub13_v9.compute_v9_xrapm_suite`` except for:
    - Unit-SD rescaling on cols 74..81 (`8.0` / `2.5`) and asymmetric O/D xSPM ridge (`15k`/`35k`).
    - Computing non-additive Offense × Opponent-Defense interaction ``od_prod_diff`` from the
      unified conditional ``(1 - ci_od_weight, ci_od_weight)`` = ``(2/3, 1/3)`` blend of v10 and
      ``sdv_current_impact`` team O/D ratings.
    """
    if not avail_games:
        empty_sl = {arm: np.empty(0, dtype=np.float64) for arm in v8.V8_XRAPM_ARMS}
        return empty_sl, {}, {}, {}, {"games": 0}

    all_teams = sorted({g.home_team for g in pool} | {g.away_team for g in pool})
    n_tm = len(all_teams)

    last_season = max(g.season for g in avail_games)
    seasons = list(range(xrapm_base.XRAPM_FIRST_SEASON, last_season + 1))

    xpts_by_yr = v4._build_shooter_skill_xpts_deltas(data_root, seasons)
    (
        all_pids,
        pid_to_idx,
        first_seen,
        reg_blocks,
        hier_blocks,
        po_blocks,
        starters,
    ) = v8._load_panel_blocks_v8(panel_cache_dir, xpts_by_yr, seasons, all_teams)

    p_shots = xrapm_base.build_player_spatial_shots(data_root, seasons)
    birth_ord, draft_info, ncaa_by_pid, syn_by_pid_yr, matchup_map = (
        xrapm_base._load_auxiliary_priors(data_root, last_season)
    )
    events = xrapm_base._load_player_events(
        data_root, seasons, pid_to_idx, starters, p_shots, matchup_map
    )
    m_full = v4._load_full_matchups_11(data_root, last_season)
    pg_map = v7._load_audited_player_game(data_root, seasons)

    pool_warm = [g for g in pool if g.season >= v4.V4_WARM_FIRST_SEASON]
    by_wk: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, g in enumerate(pool_warm):
        by_wk[(g.season, g.week_monday_ord)].append(i)
    sorted_wks = sorted(by_wk.items())

    week_cutoffs = [
        (s, min(pool_warm[i].day.toordinal() for i in idxs)) for (s, _wk), idxs in sorted_wks
    ]
    train_cutoffs = [
        (yr, date(yr, 10, 1).toordinal())
        for yr in range(xrapm_base.XRAPM_SPM_FIRST_TRAIN, last_season + 1)
    ]
    all_cutoffs = train_cutoffs + week_cutoffs

    base_snaps = xrapm_base._build_causal_feature_snapshots(
        all_pids,
        pid_to_idx,
        first_seen,
        events,
        all_cutoffs,
        birth_ord,
        draft_info,
        ncaa_by_pid,
        syn_by_pid_yr,
    )
    snaps_65 = v4._append_unit_matchups_11(
        all_pids, pid_to_idx, base_snaps, events, all_cutoffs, m_full
    )
    del base_snaps
    snaps_70 = v7._append_audited_pg_5(all_pids, pid_to_idx, snaps_65, events, all_cutoffs, pg_map)
    del snaps_65
    snaps_82 = v9._append_bpm2_anthropometrics_12(all_pids, snaps_70, birth_ord, bio_by_ey)
    del snaps_70
    feat_snaps = _scale_v10_bpm2_interactions(snaps_82)
    del snaps_82

    n_p = len(all_pids)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p
    pl_o_base, pl_d_base = 9 + 2 * n_tm, 9 + 2 * n_tm + n_p
    sorted_reg = sorted(reg_blocks.items())
    sorted_hier = sorted(hier_blocks.items())
    sorted_po = sorted(po_blocks.items())

    season_g: dict[int, Any] = {}
    season_hl: dict[int, FloatArray] = {}
    season_ha: dict[int, FloatArray] = {}
    season_hb: dict[int, FloatArray] = {}
    for yr in range(xrapm_base.XRAPM_SPM_FIRST_TRAIN, last_season):
        gy: Any = sparse.csr_matrix((dim, dim), dtype=np.float64)
        hly = np.zeros(dim, dtype=np.float64)
        hay = np.zeros(dim, dtype=np.float64)
        hby = np.zeros(dim, dtype=np.float64)
        for (y_, _wk), (gw, hlw, haw, hbw, _mm) in sorted_reg:
            if y_ == yr:
                gy = gy + gw
                hly += hlw
                hay += haw
                hby += hbw
        season_g[yr] = gy.tocsr()
        season_hl[yr] = hly
        season_ha[yr] = hay
        season_hb[yr] = hby

    spm_l: dict[int, tuple[FloatArray, FloatArray]] = {}
    spm_a: dict[int, tuple[FloatArray, FloatArray]] = {}
    spm_b: dict[int, tuple[FloatArray, FloatArray]] = {}
    for s in range(v4.V4_WARM_FIRST_SEASON, last_season + 1):
        spm_l[s] = _fit_xspm_weights_asym(
            s, feat_snaps, season_g, season_hl, off_base, def_base, pen_o=pen_o, pen_d=pen_d
        )
        spm_a[s] = _fit_xspm_weights_asym(
            s, feat_snaps, season_g, season_ha, off_base, def_base, pen_o=pen_o, pen_d=pen_d
        )
        spm_b[s] = _fit_xspm_weights_asym(
            s, feat_snaps, season_g, season_hb, off_base, def_base, pen_o=pen_o, pen_d=pen_d
        )
    del season_g, season_hl, season_ha, season_hb

    av_idx_by_gid = {g.game_id: i for i, g in enumerate(avail_games)}
    n_av = len(avail_games)
    avail_slots: dict[str, FloatArray] = {
        arm: np.zeros(n_av, dtype=np.float64) for arm in v8.V8_XRAPM_ARMS
    }
    warm_v10_net: dict[int, float] = {}
    warm_v10_od: dict[int, float] = {}
    od_prod_diff: dict[int, float] = {}

    warm_p39_cache: dict[tuple[int, str], Mapping[int, float]] = {}
    for g in pool_warm:
        if g.game_id not in av_idx_by_gid:
            warm_p39_cache[(g.game_id, g.home_team)] = project_minutes(
                index, g.season, g.home_team, g.day
            ).minutes
            warm_p39_cache[(g.game_id, g.away_team)] = project_minutes(
                index, g.season, g.away_team, g.day
            ).minutes

    def _agg(m_dict: Mapping[int, float], r_map: Mapping[int, float], cold_v: float) -> float:
        return math.fsum((m / 48.0) * r_map.get(p, cold_v) for p, m in m_dict.items())

    for (season, _wk), idxs in sorted_wks:
        cutoff = min(pool_warm[i].day.toordinal() for i in idxs)
        f_mat, active_mask = feat_snaps[(season, cutoff)]
        act_idx = np.flatnonzero(active_mask)
        n_act = len(act_idx)
        f_act = f_mat[act_idx]

        priors: list[tuple[FloatArray, FloatArray]] = []
        for spm in (spm_l, spm_a, spm_b):
            po = f_act @ spm[season][0]
            pd = f_act @ spm[season][1]
            po = po - float(np.mean(po))
            pd = pd - float(np.mean(pd))
            priors.append((po, pd))

        xspm_act_vec = priors[1][0] + priors[1][1]
        xspm_act_map = {int(all_pids[act_idx[j]]): float(xspm_act_vec[j]) for j in range(n_act)}
        xspm_act_cold = float(np.percentile(xspm_act_vec, 15))

        keep_cols = np.concatenate(
            [np.arange(9, dtype=np.int64), off_base + act_idx, def_base + act_idx]
        )
        keep_h = np.concatenate(
            [np.arange(9 + 2 * n_tm, dtype=np.int64), pl_o_base + act_idx, pl_d_base + act_idx]
        )
        dim_ha = len(keep_h)
        p_idx_in_h = np.concatenate(
            [np.arange(9, dtype=np.int64), np.arange(9 + 2 * n_tm, dim_ha, dtype=np.int64)]
        )

        gh = np.zeros((dim_ha, dim_ha), dtype=np.float64)
        hl_acc = np.zeros(dim_ha, dtype=np.float64)
        ha_acc = np.zeros(dim_ha, dtype=np.float64)
        hb_acc = np.zeros(dim_ha, dtype=np.float64)

        for (yr, _w), (gw, hlw, haw, hbw, max_m) in sorted_reg:
            if max_m > cutoff or yr >= season:
                continue
            age_s = season - yr
            if age_s < 0 or age_s > xrapm_base.XRAPM_MAX_SEASON_AGE:
                continue
            w = (xrapm_base.XRAPM_SEASON_DECAY**age_s) * (
                2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
            )
            g_sub = gw[keep_cols, :][:, keep_cols].tocoo()
            gh[p_idx_in_h[g_sub.row], p_idx_in_h[g_sub.col]] += w * g_sub.data
            hl_acc[p_idx_in_h] += w * hlw[keep_cols]
            ha_acc[p_idx_in_h] += w * haw[keep_cols]
            hb_acc[p_idx_in_h] += w * hbw[keep_cols]

        for (yr, _w), (gw, hlw, haw, hbw, max_m) in sorted_hier:
            if yr != season or max_m > cutoff:
                continue
            w = 2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL)
            g_sub = gw[keep_h, :][:, keep_h].tocoo()
            gh[g_sub.row, g_sub.col] += w * g_sub.data
            hl_acc += w * hlw[keep_h]
            ha_acc += w * haw[keep_h]
            hb_acc += w * hbw[keep_h]

        if playoff_weight > 0.0:
            for yr, (gpo, hlpo, hapo, hbpo, max_m) in sorted_po:
                if max_m > cutoff or yr >= season:
                    continue
                age_s = season - yr
                if age_s < 0 or age_s > xrapm_base.XRAPM_MAX_SEASON_AGE:
                    continue
                w = (
                    float(playoff_weight)
                    * (xrapm_base.XRAPM_SEASON_DECAY**age_s)
                    * (2.0 ** (-max(0, cutoff - max_m) / xrapm_base.XRAPM_DAY_HL))
                )
                g_sub = gpo[keep_cols, :][:, keep_cols].tocoo()
                gh[p_idx_in_h[g_sub.row], p_idx_in_h[g_sub.col]] += w * g_sub.data
                hl_acc[p_idx_in_h] += w * hlpo[keep_cols]
                ha_acc[p_idx_in_h] += w * hapo[keep_cols]
                hb_acc[p_idx_in_h] += w * hbpo[keep_cols]

        pen = np.concatenate(
            [
                np.full(9, 10.0),
                np.full(2 * n_tm, float(team_lam)),
                np.full(n_act, xrapm_base.XRAPM_LAM_O),
                np.full(n_act, xrapm_base.XRAPM_LAM_D),
            ]
        )
        pen[0] = 1e-6
        lhs_wk = gh + np.diag(pen)

        h_p: list[tuple[FloatArray, FloatArray]] = []
        h_t: list[tuple[FloatArray, FloatArray]] = []
        for h_vec, (po, pd) in zip((hl_acc, ha_acc, hb_acc), priors, strict=True):
            rhs_wk = h_vec.copy()
            rhs_wk[9 + 2 * n_tm : 9 + 2 * n_tm + n_act] += xrapm_base.XRAPM_LAM_O * po
            rhs_wk[9 + 2 * n_tm + n_act :] += xrapm_base.XRAPM_LAM_D * pd
            sol = v4._cho_solve_691(lhs_wk, rhs_wk)
            to = sol[9 : 9 + n_tm]
            td = sol[9 + n_tm : 9 + 2 * n_tm]
            to = to - float(np.mean(to))
            td = td - float(np.mean(td))
            ov = sol[9 + 2 * n_tm : 9 + 2 * n_tm + n_act]
            dv = sol[9 + 2 * n_tm + n_act :]
            ov = ov - float(np.mean(ov))
            dv = dv - float(np.mean(dv))
            h_p.append((ov, dv))
            h_t.append((to, td))

        (lo, ld), (ao, ad_), (bo, bd) = h_p
        (tlo, tld), (tao, tad), (tbo, tbd) = h_t

        p_maps = {
            "v3_xrapm_luck": (
                {int(all_pids[act_idx[j]]): float((lo + ld)[j]) for j in range(n_act)},
                float(np.percentile(lo + ld, 15)),
            ),
            "v3_xrapm_actual": (
                {int(all_pids[act_idx[j]]): float((ao + ad_)[j]) for j in range(n_act)},
                float(np.percentile(ao + ad_, 15)),
            ),
            "v3_xrapm_blend50": (
                {int(all_pids[act_idx[j]]): float((bo + bd)[j]) for j in range(n_act)},
                float(np.percentile(bo + bd, 15)),
            ),
        }
        t_maps = {
            "v3_xrapm_luck": {all_teams[j]: float(tlo[j] + tld[j]) for j in range(n_tm)},
            "v3_xrapm_actual": {all_teams[j]: float(tao[j] + tad[j]) for j in range(n_tm)},
            "v3_xrapm_blend50": {all_teams[j]: float(tbo[j] + tbd[j]) for j in range(n_tm)},
        }

        o_avg = (lo + ao + bo) / 3.0
        d_avg = (ld + ad_ + bd) / 3.0
        to_avg = (tlo + tao + tbo) / 3.0
        td_avg = (tld + tad + tbd) / 3.0
        om = {int(all_pids[act_idx[j]]): float(o_avg[j]) for j in range(n_act)}
        dm = {int(all_pids[act_idx[j]]): float(d_avg[j]) for j in range(n_act)}
        co = float(np.percentile(o_avg, 15))
        cd = float(np.percentile(d_avg, 15))
        tm_o = {all_teams[j]: float(to_avg[j]) for j in range(n_tm)}
        tm_d = {all_teams[j]: float(td_avg[j]) for j in range(n_tm)}

        for i in idxs:
            g = pool_warm[i]
            if g.game_id in av_idx_by_gid:
                hm = eb_v6_minutes[(g.game_id, g.home_team)]
                am = eb_v6_minutes[(g.game_id, g.away_team)]
                ai = av_idx_by_gid[g.game_id]
                for arm in ("v3_xrapm_luck", "v3_xrapm_actual", "v3_xrapm_blend50"):
                    mp_r, cl = p_maps[arm]
                    tm_diff = t_maps[arm][g.home_team] - t_maps[arm][g.away_team]
                    avail_slots[arm][ai] = (_agg(hm, mp_r, cl) - _agg(am, mp_r, cl)) + tm_diff
                avail_slots["v3_xspm_actual"][ai] = _agg(hm, xspm_act_map, xspm_act_cold) - _agg(
                    am, xspm_act_map, xspm_act_cold
                )
            else:
                hm = warm_p39_cache[(g.game_id, g.home_team)]
                am = warm_p39_cache[(g.game_id, g.away_team)]

            ho = _agg(hm, om, co) + tm_o[g.home_team]
            ao_ = _agg(am, om, co) + tm_o[g.away_team]
            hd = _agg(hm, dm, cd) + tm_d[g.home_team]
            ad__ = _agg(am, dm, cd) + tm_d[g.away_team]
            warm_v10_net[g.game_id] = (ho + hd) - (ao_ + ad__)
            warm_v10_od[g.game_id] = (ho - ao_) - (hd - ad__)

            ci_od = ci_raw_od.get(g.game_id)
            if ci_od is not None and ci_od_weight > 0.0:
                cho, chd, cao, cad = ci_od
                w_v = 1.0 - ci_od_weight
                bho = w_v * ho + ci_od_weight * cho
                bhd = w_v * hd + ci_od_weight * chd
                bao = w_v * ao_ + ci_od_weight * cao
                bad = w_v * ad__ + ci_od_weight * cad
                od_prod_diff[g.game_id] = (bho * (-bad) - bao * (-bhd)) / 10.0
            else:
                od_prod_diff[g.game_id] = (ho * (-ad__) - ao_ * (-hd)) / 10.0

    for arm, arr in avail_slots.items():
        if not np.isfinite(arr).all():
            raise ValueError(f"nonfinite v10 xRAPM slot diffs for arm={arm}")

    audit: dict[str, object] = {
        "version": V10_VERSION,
        "seasons_loaded": seasons,
        "players_total": n_p,
        "teams_total": n_tm,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_wks),
        "playoff_seasons_loaded": sorted(po_blocks.keys()),
        "playoff_weight": float(playoff_weight),
        "n_spm_features": v9.V9_N_SPM_FEATURES,
        "xspm_pen_o": float(pen_o),
        "xspm_pen_d": float(pen_d),
        "bpm2_interact_scale": V10_BPM2_INTERACT_SCALE,
        "height_interact_scale": V10_HEIGHT_INTERACT_SCALE,
        "ci_od_weight": float(ci_od_weight),
        "team_lam": float(team_lam),
        "lam_o": xrapm_base.XRAPM_LAM_O,
        "lam_d": xrapm_base.XRAPM_LAM_D,
    }
    return avail_slots, warm_v10_net, warm_v10_od, od_prod_diff, audit


def blend_warm_v10_with_ci(
    warm_v10_net: Mapping[int, float],
    warm_v10_od: Mapping[int, float],
    ci_warm_net: Mapping[int, float],
    ci_warm_od: Mapping[int, float],
    *,
    ci_weight: float = V10_CI_OD_WEIGHT,
) -> tuple[dict[int, float], dict[int, float]]:
    """Blend ``warm_v10_net`` and ``warm_v10_od`` with ``sdv_current_impact`` for all seasons >= 2016.

    Used by candidate ``v10_3fam_warm_odp``: Stage 1 reads ``warm_v10_net`` on 2016-2020
    (``cons_net`` replaces it for 2021+) and reads ``warm_v10_od`` (col 14) on all seasons >= 2016.
    """
    w_v = 1.0 - ci_weight
    net_blended = {
        gid: (
            w_v * warm_v10_net[gid] + ci_weight * ci_warm_net[gid]
            if gid in ci_warm_net
            else warm_v10_net[gid]
        )
        for gid in warm_v10_net
    }
    od_blended = {
        gid: (
            w_v * warm_v10_od[gid] + ci_weight * ci_warm_od[gid]
            if gid in ci_warm_od
            else warm_v10_od[gid]
        )
        for gid in warm_v10_od
    }
    return net_blended, od_blended


def fit_v10_consensus_head(
    pool: Sequence[Game],
    panel_avail: Panel,
    cons_net: Mapping[int, float],
    lc_xortg_net: Mapping[int, float],
    *,
    warm_v10_net: Mapping[int, float],
    warm_v10_od_asym: Mapping[int, float],
    od_prod_diff: Mapping[int, float],
    lt_out_diff: Mapping[int, float],
    new_tm_diff: Mapping[int, float],
    gnum_map: Mapping[int, float],
    dens34_diff: Mapping[int, float],
    m3p_diff: Mapping[int, float],
    avail_first_season: int = v6.V6_AVAIL_FIRST_SEASON,
    od_penalty: float = v4.V4_OD_PENALTY,
    od_prod_penalty: float = V10_PENALTY_OD_PROD,
    lt_out_penalty: float = v6.V6_LT_OUT_PENALTY,
    early_tau: float = v8.V8_EARLY_TAU,
    early_penalty: float = v8.V8_PENALTY_EARLY,
    dens34_penalty: float = v8.V8_PENALTY_3IN4,
    m3p_penalty: float = v9.V9_PENALTY_M3P,
    hca_dog_penalty: float = v9.V9_PENALTY_HCA_DOG,
) -> dict[int, Forecast]:
    """Fit v10 unified consensus head (24 Stage-1 cols + LC xORTG Stage 2 + HetPlatt4)."""
    n = len(pool)
    if n == 0:
        raise ValueError("empty game pool")

    y = np.array([g.margin for g in pool], dtype=np.float64)
    known = np.array([g.known_ord for g in pool], dtype=np.int64)
    days = np.array([g.day.toordinal() for g in pool], dtype=np.int64)
    years = np.array([g.season for g in pool], dtype=np.int64)
    wins = (y > 0.0).astype(np.float64)

    x_rows = np.empty((n, 24), dtype=np.float64)
    z_var = np.zeros((n, 4), dtype=np.float64)

    for i, g in enumerate(pool):
        if g.season >= DEV[0]:
            nd = float(cons_net[g.game_id])
        elif g.season >= v4.V4_WARM_FIRST_SEASON:
            nd = float(warm_v10_net[g.game_id])
        else:
            nd = float(cons_net[g.game_id])
        pace_dev = float(g.pace_rolling) - v2.PACE_CENTER
        home_ind = 0.0 if g.neutral else 1.0
        lost_30 = largest_30 = lt_30 = 0.0
        hca_inj_c = b2b_lost = new_tm = 0.0
        is_avail = False
        if g.season >= avail_first_season and g.game_id in panel_avail:
            h_w, a_w = panel_avail[g.game_id]
            if h_w.reason == "reported" or a_w.reason == "reported":
                is_avail = True
                lost_30 = (a_w.lost - h_w.lost) / 30.0
                largest_30 = (a_w.largest - h_w.largest) / 30.0
                lt_30 = float(lt_out_diff.get(g.game_id, 0.0))
                z_var[i, 0] = float(h_w.lost + a_w.lost) / 100.0
                hca_inj_c = home_ind * (float(h_w.lost + a_w.lost) - v7.V7_HCA_INJ_CENTER) / 100.0
                b2b_lost = (
                    float(g.b2b_away) * float(a_w.lost) - float(g.b2b_home) * float(h_w.lost)
                ) / 30.0
                new_tm = float(new_tm_diff.get(g.game_id, 0.0))

        gn = float(gnum_map[g.game_id])
        early_decay = math.exp(-(gn - 1.0) / early_tau)
        early_nd = nd * early_decay
        d34 = float(dens34_diff[g.game_id])
        m3p = float(m3p_diff[g.game_id])
        hca_dog = home_ind * min(0.0, nd) / 10.0

        z_var[i, 1] = max(0.0, (gn - v8.V8_LATE_START_GAME) / v8.V8_LATE_SPAN_GAMES)
        z_var[i, 2] = pace_dev / v8.V8_PACE_SCALE
        z_var[i, 3] = early_decay

        if g.season >= v4.V4_WARM_FIRST_SEASON:
            od_val = float(warm_v10_od_asym[g.game_id])
            odp_val = float(od_prod_diff[g.game_id])
        else:
            od_val = 0.0
            odp_val = 0.0

        x_rows[i] = (
            1.0,
            nd,
            home_ind,
            float(g.rest_diff_cap3),
            float(g.b2b_home),
            float(g.b2b_away),
            float(g.travel_away_log1p_km),
            float(g.tz_shift_away),
            float(g.altitude_flag),
            pace_dev,
            nd * pace_dev / 100.0,
            nd if is_avail else 0.0,
            lost_30,
            largest_30,
            od_val,
            lt_30,
            hca_inj_c,
            b2b_lost,
            new_tm,
            early_nd,
            d34,
            m3p,
            hca_dog,
            odp_val,
        )

    if not np.isfinite(x_rows).all() or not np.isfinite(z_var).all():
        raise ValueError("nonfinite design or variance matrix in v10 consensus head")

    pen = np.diag(
        np.array(
            [
                1e-6,
                10.0,
                10.0,
                100.0,
                100.0,
                100.0,
                100.0,
                100.0,
                100.0,
                100.0,
                10.0,
                cons.PENALTY_ND_AVAIL_ERA,
                cons.PENALTY_ABSENCE,
                cons.PENALTY_ABSENCE,
                float(od_penalty),
                float(lt_out_penalty),
                v7.V7_PENALTY_HCA_INJ,
                v7.V7_PENALTY_B2B_LOST,
                v7.V7_PENALTY_NEW_TM,
                float(early_penalty),
                float(dens34_penalty),
                float(m3p_penalty),
                float(hca_dog_penalty),
                float(od_prod_penalty),
            ],
            dtype=np.float64,
        )
    )

    pred1 = np.empty(n, dtype=np.float64)
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = int(days[idx[0]])
        tr = (years <= season) & (known < cutoff)
        if int(np.count_nonzero(tr)) < v2.MIN_TRAIN_GAMES:
            pred1[idx] = x_rows[idx, 1] * 0.99 + 2.0 * x_rows[idx, 2]
            continue
        x_tr = x_rows[tr]
        beta = v4._cho_solve_691(x_tr.T @ x_tr + pen, x_tr.T @ y[tr])
        pred1[idx] = x_rows[idx] @ beta

    pred = pred1.copy()
    pool_ids = {g.game_id for g in pool}
    if lc_xortg_net.keys() != pool_ids:
        raise ValueError("lc_xortg_net keys must match pool exactly")
    lc_col = np.array([float(lc_xortg_net[g.game_id]) for g in pool], dtype=np.float64)
    if not np.isfinite(lc_col).all():
        raise ValueError("nonfinite LC xORTG column")
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        if season < 2013:
            continue
        idx = list(grp)
        cutoff = int(days[idx[0]])
        tr = (years >= 2013) & (years <= season) & (known < cutoff)
        if int(np.count_nonzero(tr)) < 50:
            continue
        x2 = lc_col[tr]
        denom = float(np.dot(x2, x2)) + cons.PENALTY_LC_XORTG
        b2 = float(np.dot(x2, y[tr] - pred1[tr])) / denom
        pred[idx] = pred1[idx] + b2 * lc_col[idx]

    prob = np.empty(n, dtype=np.float64)
    for (season, _), grp in groupby(
        range(n), key=lambda i: (pool[i].season, pool[i].week_monday_ord)
    ):
        idx = list(grp)
        cutoff = int(days[idx[0]])
        cal = (years < season) & (known < cutoff)
        if int(np.count_nonzero(cal)) < v2.MIN_CALIBRATION_GAMES:
            prob[idx] = v2.win_prob_phi(pred[idx], v2.FALLBACK_SIGMA)
            continue
        params = v8.fit_het_platt_multi(pred[cal], wins[cal], z_var[cal])
        prob[idx] = v8.apply_het_platt_multi(pred[idx], z_var[idx], params)

    forecasts = {g.game_id: Forecast(float(pred[i]), float(prob[i])) for i, g in enumerate(pool)}
    require_keys(pool, forecasts)
    return forecasts
