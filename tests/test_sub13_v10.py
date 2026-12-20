"""Unit tests for M12 v3 Iteration 9 (#756, v3-xRAPM-v10)."""

from __future__ import annotations

import hashlib
import math
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest
from scipy import sparse

from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_v10_eval import (
    SOURCES,
    V10_MODES,
    select_dev_candidate,
)
from bil.models import sub13_v9 as v9
from bil.models import sub13_v10 as v10
from bil.models import sub13_xrapm as xrapm_base
from bil.models.team_outcomes import BoxIndex


def _write_ci_parquet(path: Path, rows: list[tuple[Any, ...]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE t (player_id BIGINT, as_of DATE, season INTEGER, "
            "last_game_date DATE, o_current_impact DOUBLE, d_current_impact DOUBLE)"
        )
        db.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?)", rows)
        db.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_load_causal_sdv_ci_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Loader must fail closed on SHA mismatch, last_game_date >= as_of, duplicates, and NaN."""
    ci_dir = tmp_path / v10.SDV_CURRENT_IMPACT_SUBDIR
    fp = ci_dir / "nba_current_impact_2013.parquet"

    # 1. Valid file passes
    good_rows = [
        (101, date(2012, 11, 1), 2013, date(2012, 10, 31), 2.0, 1.0),
        (102, date(2012, 11, 1), 2013, None, -1.0, -0.5),
    ]
    good_sha = _write_ci_parquet(fp, good_rows)
    monkeypatch.setattr(v10, "SDV_CURRENT_IMPACT_SHA256", {2013: good_sha})
    dates, by_date, audit = v10.load_causal_sdv_current_impact(tmp_path, max_season=2012)
    assert dates == [date(2012, 11, 1).toordinal()]
    assert audit["sdv_ci_rows"] == 2
    om, dm, cn, co, cd = by_date[dates[0]]
    assert om[101] == pytest.approx(2.0)
    assert dm[102] == pytest.approx(-0.5)
    assert cn == pytest.approx(float(np.percentile([3.0, -1.5], 15.0)))
    assert co == pytest.approx(float(np.percentile([2.0, -1.0], 15.0)))
    assert cd == pytest.approx(float(np.percentile([1.0, -0.5], 15.0)))

    # 2. SHA mismatch fails closed
    monkeypatch.setattr(v10, "SDV_CURRENT_IMPACT_SHA256", {2013: "0" * 64})
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        v10.load_causal_sdv_current_impact(tmp_path, max_season=2012)

    # 3. Causality violation (last_game_date == as_of) fails closed
    leak_rows = [(101, date(2012, 11, 1), 2013, date(2012, 11, 1), 2.0, 1.0)]
    leak_sha = _write_ci_parquet(fp, leak_rows)
    monkeypatch.setattr(v10, "SDV_CURRENT_IMPACT_SHA256", {2013: leak_sha})
    with pytest.raises(ValueError, match="causality violation"):
        v10.load_causal_sdv_current_impact(tmp_path, max_season=2012)

    # 4. Duplicate (player_id, as_of) fails closed
    dup_rows = [
        (101, date(2012, 11, 1), 2013, date(2012, 10, 31), 2.0, 1.0),
        (101, date(2012, 11, 1), 2013, date(2012, 10, 30), 1.5, 0.5),
    ]
    dup_sha = _write_ci_parquet(fp, dup_rows)
    monkeypatch.setattr(v10, "SDV_CURRENT_IMPACT_SHA256", {2013: dup_sha})
    with pytest.raises(ValueError, match="duplicate"):
        v10.load_causal_sdv_current_impact(tmp_path, max_season=2012)

    # 5. Season mismatch fails closed
    bad_s_rows = [(101, date(2012, 11, 1), 2014, date(2012, 10, 31), 2.0, 1.0)]
    bad_s_sha = _write_ci_parquet(fp, bad_s_rows)
    monkeypatch.setattr(v10, "SDV_CURRENT_IMPACT_SHA256", {2013: bad_s_sha})
    with pytest.raises(ValueError, match="season mismatch"):
        v10.load_causal_sdv_current_impact(tmp_path, max_season=2012)

    # 6. Non-finite value fails closed
    nan_rows = [(101, date(2012, 11, 1), 2013, date(2012, 10, 31), float("nan"), 1.0)]
    nan_sha = _write_ci_parquet(fp, nan_rows)
    monkeypatch.setattr(v10, "SDV_CURRENT_IMPACT_SHA256", {2013: nan_sha})
    with pytest.raises(ValueError, match="nonfinite"):
        v10.load_causal_sdv_current_impact(tmp_path, max_season=2012)


def test_compute_sdv_ci_slot_and_od_strict_causality() -> None:
    """Snapshot lookup must use as_of <= g.day and never see future snapshots."""
    d0 = date(2021, 11, 1)
    d1 = date(2021, 11, 8)
    d2 = date(2021, 11, 9)
    g1 = Game(
        game_id=22100001,
        game_id_str="0022100001",
        season=2021,
        day=d1,
        home_team="1610612738",
        away_team="1610612747",
        neutral=False,
        margin=5.0,
        netdiff_slots=0.0,
        prior_netdiff_slots=0.0,
        pace_rolling=99.0,
        travel_away_log1p_km=0.0,
    )
    ci_dates = [d0.toordinal(), d1.toordinal(), d2.toordinal()]
    ci_by_date: dict[int, v10.SdvCiSnapshot] = {
        d0.toordinal(): ({1: 1.0}, {1: 0.5}, -1.0, -0.5, -0.5),
        d1.toordinal(): ({1: 4.0}, {1: 2.0}, -2.0, -1.0, -1.0),
        d2.toordinal(): ({1: 99.0}, {1: 99.0}, 50.0, 25.0, 25.0),  # future: must be ignored
    }
    eb_mins = {
        (g1.game_id, g1.home_team): {1: 48.0, 999: 24.0},  # player 999 -> cold fallback
        (g1.game_id, g1.away_team): {999: 48.0},
    }
    ci_av, ci_wn, ci_wod, ci_raw, audit = v10.compute_sdv_ci_slot_and_od(
        [g1], [g1], [g1], eb_mins, BoxIndex.build({}), ci_dates, ci_by_date
    )
    # Home: (48/48)*4 + (24/48)*(-1) = 3.5 O, (48/48)*2 + (24/48)*(-1) = 1.5 D, net = 6.0 - 1.0 = 5.0
    # Away: (48/48)*(-1) = -1.0 O, -1.0 D, net = -2.0
    assert ci_av[0] == pytest.approx(7.0)
    assert ci_wn[g1.game_id] == pytest.approx(7.0)
    assert ci_wod[g1.game_id] == pytest.approx((3.5 - (-1.0)) - (1.5 - (-1.0)))
    assert ci_raw[g1.game_id] == pytest.approx((3.5, 1.5, -1.0, -1.0))
    assert audit["sdv_ci_avail_minute_match_rate"] == pytest.approx(48.0 / 120.0)


def test_scale_v10_bpm2_interactions_and_asym_xspm_equivalence() -> None:
    """Scaling must touch only cols 74..81; symmetric pen_o=pen_d=50k must match base xSPM."""
    rng = np.random.default_rng(42)
    n_p = 12
    f82 = rng.normal(size=(n_p, v9.V9_N_SPM_FEATURES))
    f82[:, 0] = 1.0
    act = np.ones(n_p, dtype=bool)
    key = (2015, date(2015, 10, 1).toordinal())
    snaps = {key: (f82, act)}

    scaled = v10._scale_v10_bpm2_interactions(snaps)
    f_sc, _ = scaled[key]
    assert np.array_equal(f_sc[:, :74], f82[:, :74])
    assert np.allclose(f_sc[:, 74:78], f82[:, 74:78] * 8.0)
    assert np.allclose(f_sc[:, 78:82], f82[:, 78:82] * 2.5)
    # Must not mutate input
    assert not np.allclose(f82[:, 74:78], f_sc[:, 74:78])

    # Build SPD synthetic Gram matrix and compare symmetric 50k vs xrapm_base
    dim = 9 + 2 * n_p
    a_mat = rng.normal(size=(40, dim))
    gy = sparse.csr_matrix(a_mat.T @ a_mat)
    hy = rng.normal(size=dim)
    wo_base, wd_base = xrapm_base._fit_xspm_weights_for_season(
        2016, snaps, {2015: gy}, {2015: hy}, 9, 9 + n_p, pen_val=50_000.0
    )
    wo_sym, wd_sym = v10._fit_xspm_weights_asym(
        2016, snaps, {2015: gy}, {2015: hy}, 9, 9 + n_p, pen_o=50_000.0, pen_d=50_000.0
    )
    assert np.allclose(wo_sym, wo_base, atol=1e-12)
    assert np.allclose(wd_sym, wd_base, atol=1e-12)

    wo_asym, wd_asym = v10._fit_xspm_weights_asym(
        2016, snaps, {2015: gy}, {2015: hy}, 9, 9 + n_p, pen_o=15_000.0, pen_d=35_000.0
    )
    assert float(np.linalg.norm(wo_asym)) > float(np.linalg.norm(wo_sym))
    assert float(np.linalg.norm(wd_asym)) > float(np.linalg.norm(wd_sym))


def test_fit_v10_head_matches_v9_when_od_prod_zero() -> None:
    """With od_prod_diff == 0 everywhere, v10 head must reproduce v9 head within 1e-12."""
    rng = np.random.default_rng(7)
    base_day = date(2020, 10, 20)
    games: list[Game] = []
    for idx in range(180):
        season = 2020 if idx < 100 else 2021
        day = base_day + timedelta(days=idx * 2 + (180 if season == 2021 else 0))
        nd = float(rng.normal(0.0, 5.0))
        margin = 1.0 * nd + 2.0 + float(rng.normal(0.0, 10.0))
        games.append(
            Game(
                game_id=22000000 + idx,
                game_id_str=f"00{22000000 + idx}",
                season=season,
                day=day,
                home_team="1610612738",
                away_team="1610612747",
                neutral=False,
                margin=margin,
                netdiff_slots=nd,
                prior_netdiff_slots=nd,
                rest_diff_cap3=float(rng.integers(-2, 3)),
                b2b_home=int(idx % 7 == 0),
                b2b_away=int(idx % 9 == 0),
                travel_away_log1p_km=float(rng.uniform(0.0, 7.0)),
                tz_shift_away=float(rng.integers(-2, 3)),
                altitude_flag=0,
                pace_rolling=99.0 + float(rng.normal(0.0, 2.0)),
            )
        )

    cons_net = {g.game_id: g.netdiff_slots for g in games}
    lc_net = {g.game_id: float(rng.normal(0.0, 1.0)) for g in games}
    warm_net = {g.game_id: g.netdiff_slots for g in games}
    warm_od = {g.game_id: float(rng.normal(0.0, 2.0)) for g in games}
    gnum_map = {g.game_id: float((i % 82) + 1) for i, g in enumerate(games)}
    dens34 = {g.game_id: float(rng.integers(-1, 2)) for g in games}
    m3p = {g.game_id: float(rng.normal(0.0, 1.5)) for g in games}
    zero_odp = {g.game_id: 0.0 for g in games}
    nz_odp = {g.game_id: float(rng.normal(0.0, 2.0)) for g in games}

    fc_v9 = v9.fit_v9_consensus_head(
        games,
        {},
        cons_net,
        lc_net,
        warm_v9_net=warm_net,
        warm_v9_od_asym=warm_od,
        lt_out_diff={},
        new_tm_diff={},
        gnum_map=gnum_map,
        dens34_diff=dens34,
        m3p_diff=m3p,
    )
    fc_v10_zero = v10.fit_v10_consensus_head(
        games,
        {},
        cons_net,
        lc_net,
        warm_v10_net=warm_net,
        warm_v10_od_asym=warm_od,
        od_prod_diff=zero_odp,
        lt_out_diff={},
        new_tm_diff={},
        gnum_map=gnum_map,
        dens34_diff=dens34,
        m3p_diff=m3p,
    )
    fc_v10_nz = v10.fit_v10_consensus_head(
        games,
        {},
        cons_net,
        lc_net,
        warm_v10_net=warm_net,
        warm_v10_od_asym=warm_od,
        od_prod_diff=nz_odp,
        lt_out_diff={},
        new_tm_diff={},
        gnum_map=gnum_map,
        dens34_diff=dens34,
        m3p_diff=m3p,
    )

    max_m = max(abs(fc_v9[g.game_id].margin - fc_v10_zero[g.game_id].margin) for g in games)
    max_p = max(
        abs(fc_v9[g.game_id].probability - fc_v10_zero[g.game_id].probability) for g in games
    )
    assert max_m < 1e-12
    assert max_p < 1e-12
    diff_nz = max(abs(fc_v9[g.game_id].margin - fc_v10_nz[g.game_id].margin) for g in games[100:])
    assert diff_nz > 1e-3


def test_select_dev_candidate_and_weights() -> None:
    """Verify 3-family weights sum to 1.0, pin count == 14, and all 15 DEV gates enforce v9_754."""
    assert math.isclose(sum(v10.V10_3FAM_WEIGHTS.values()), 1.0, abs_tol=1e-12)
    assert set(v10.V10_3FAM_WEIGHTS.keys()) == set(v10.V10_ALL11_ARMS)
    assert len(v10.SDV_CURRENT_IMPACT_SHA256) == 14
    assert "sub13_v10" in SOURCES and "sub13_v10_eval" in SOURCES

    def _row(rmse: float, ll: float = 0.6080) -> dict[str, float]:
        return {
            "margin_rmse": rmse,
            "win_log_loss": ll,
            "bias_pred_minus_actual": 0.10,
            "win_bias": -0.005,
        }

    base_scores = {
        "2021": {
            "rotation": _row(13.65),
            "v9_754": _row(13.47),
            "v10_3fam_odp": _row(13.458),
            "v10_3fam_warm_odp": _row(13.453),
        },
        "2022": {
            "rotation": _row(12.60),
            "v9_754": _row(12.45),
            "v10_3fam_odp": _row(12.428),
            "v10_3fam_warm_odp": _row(12.433),
        },
        "pooled": {
            "rotation": _row(13.15, 0.615),
            "v3_740": _row(13.08, 0.612),
            "v3_742": _row(13.06, 0.611),
            "v4_744": _row(13.03, 0.610),
            "v6_748": _row(13.00, 0.6095),
            "v7_750": _row(12.99, 0.6092),
            "v8_752": _row(12.986, 0.6090),
            "v9_754": _row(12.9716, 0.60875),
            "v10_3fam_odp": _row(12.9535, 0.60809),
            "v10_3fam_warm_odp": _row(12.9530, 0.60796),
        },
    }
    contrasts = {
        f"{m}_minus_{c}": {"ci95": [-0.08, -0.01]}
        for m in V10_MODES
        for c in ("rotation", "v3_740")
    }
    winner, checks = select_dev_candidate(base_scores, contrasts)
    assert winner == "v10_3fam_warm_odp"
    assert all(checks[m]["passed"] for m in V10_MODES)

    # Failing v9_754 log-loss gate disqualifies candidate
    bad_scores = {k: {mk: dict(mv) for mk, mv in v.items()} for k, v in base_scores.items()}
    bad_scores["pooled"]["v10_3fam_warm_odp"]["win_log_loss"] = 0.60880
    winner2, checks2 = select_dev_candidate(bad_scores, contrasts)
    assert not checks2["v10_3fam_warm_odp"]["log_loss_beats_754"]
    assert winner2 == "v10_3fam_odp"


def test_blend_warm_v10_with_ci_applies_to_all_ge2016_seasons() -> None:
    """v10_3fam_warm_odp blends both warm_v10_net and warm_v10_od across all seasons >= 2016."""
    # gid 21900001 (2019-20 warm), gid 22100001 (2021-22 DEV), gid 22300001 (2023-24 stress),
    # gid 21600001 (missing CI fallback -> pure v10)
    wn = {21600001: 3.0, 21900001: 6.0, 22100001: 9.0, 22300001: -3.0}
    wod = {21600001: 1.5, 21900001: 3.0, 22100001: 6.0, 22300001: -6.0}
    ci_wn = {21900001: 0.0, 22100001: 3.0, 22300001: 3.0}
    ci_wod = {21900001: -3.0, 22100001: 0.0, 22300001: 0.0}

    net_b, od_b = v10.blend_warm_v10_with_ci(wn, wod, ci_wn, ci_wod)
    # Missing CI falls back to pure v10
    assert net_b[21600001] == pytest.approx(3.0)
    assert od_b[21600001] == pytest.approx(1.5)
    # All present >=2016 seasons (warm, DEV, stress) receive exact (2/3, 1/3) blend
    assert net_b[21900001] == pytest.approx(4.0)
    assert net_b[22100001] == pytest.approx(7.0)
    assert net_b[22300001] == pytest.approx(-1.0)
    assert od_b[21900001] == pytest.approx(1.0)
    assert od_b[22100001] == pytest.approx(4.0)
    assert od_b[22300001] == pytest.approx(-4.0)
