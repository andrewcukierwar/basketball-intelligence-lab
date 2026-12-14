"""Issue #646 lineup embeddings / Deep Sets: synthetic regressions."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from scipy.sparse import csr_matrix

from bil.models.m12_lineup_embeddings import (
    CORE_IDX,
    DEV_CUTOFF,
    EVENT_FG3,
    FEATURE_NAMES,
    DeepSetsModel,
    FoldSpec646,
    LineupPanel,
    SkillPanel,
    StageData,
    _deepsets_loss_grad,
    _init_deepsets,
    build_stage,
    decomposition,
    deepsets_forward,
    fit_deepsets,
    fit_feature_stats,
    fit_fixed_traits,
    fit_lowrank_id,
    fit_lowrank_trait,
    fresh_masks,
    gnn_eligible,
    interaction_gate,
    library_availability,
    load_export,
    main,
    paired_week_contrast,
    require_dev_cutoff,
    require_fit_before_origin,
    set_transformer_eligible,
    standardize_features,
    validate_fold_clocks,
)

PLAYERS = tuple(range(1, 21))


def _synthetic_panel_skill(
    rng: np.random.Generator,
    *,
    n_poss: int = 4,
) -> tuple[LineupPanel, SkillPanel]:
    """One-segment possessions over players 1..20 on a single date."""
    seg_poss = np.arange(n_poss, dtype=np.int64)
    seg_offense = np.tile(np.arange(1, 6, dtype=np.int32), (n_poss, 1))
    seg_defense = np.tile(np.arange(6, 11, dtype=np.int32), (n_poss, 1))
    panel = LineupPanel(
        season=np.full(n_poss, 2021, dtype=np.int64),
        known_ord=np.full(n_poss, date(2021, 10, 19).toordinal(), dtype=np.int64),
        is_regular=np.ones(n_poss, dtype=bool),
        week_ord=np.full(n_poss, date(2021, 10, 18).toordinal(), dtype=np.int64),
        game_code=np.arange(1000, 1000 + n_poss, dtype=np.int64),
        y_pp100=rng.normal(110.0, 10.0, size=n_poss),
        off_team_code=np.zeros(n_poss, dtype=np.int64),
        def_team_code=np.ones(n_poss, dtype=np.int64),
        seg_possession=seg_poss,
        seg_share=np.ones(n_poss),
        seg_offense=seg_offense,
        seg_defense=seg_defense,
        seg_fg3a=np.zeros(n_poss, dtype=np.int64),
        seg_fta=np.zeros(n_poss, dtype=np.int64),
        player_ids=PLAYERS,
        team_labels=("TA", "TB"),
    )
    # unique player-date rows for players 1..20
    n_u = 20
    x = rng.normal(size=(n_u, len(FEATURE_NAMES)))
    seg_off_u = (seg_offense - 1).astype(np.int32)
    seg_def_u = (seg_defense - 1).astype(np.int32)
    skill = SkillPanel(
        u_ord=np.full(n_u, date(2021, 10, 19).toordinal(), dtype=np.int64),
        u_player=np.arange(1, 21, dtype=np.int64),
        x=x,
        appearances=np.full(n_u, 50, dtype=np.int64),
        fallback_rate=np.zeros(n_u),
        seg_off_u=seg_off_u,
        seg_def_u=seg_def_u,
        seg_off_code=np.array([7] * n_poss, dtype=np.int64),
        seg_pair_code=np.array([9] * n_poss, dtype=np.int64),
        spacing_own=np.full(n_poss, 0.1),
        creation_own=np.full(n_poss, 2.0),
        usage_hhi_own=np.full(n_poss, 0.3),
        protection_def=np.full(n_poss, 5.0),
        pressure_def=np.full(n_poss, 1.0),
        dominant_off_lineup=np.array([7] * n_poss, dtype=np.int64),
        dominant_pair=np.array([9] * n_poss, dtype=np.int64),
        dominant_min_appearances=np.full(n_poss, 50, dtype=np.int64),
        dominant_any_fallback=np.zeros(n_poss, dtype=bool),
        dominant_any_traded=np.zeros(n_poss, dtype=bool),
        mixed_segment=np.zeros(n_poss, dtype=bool),
        ev_fg3_present=np.zeros(n_poss),
        ev_ft_present=np.zeros(n_poss),
        ev_scoreless=np.zeros(n_poss),
    )
    return panel, skill


def _manual_stage(
    *,
    n: int,
    p_off_p: csr_matrix,
    p_def_p: csr_matrix,
    residual: FloatArrLike,
    z_u: np.ndarray | None = None,
    p_off_u: csr_matrix | None = None,
    p_def_u: csr_matrix | None = None,
    off_core: np.ndarray | None = None,
    def_core: np.ndarray | None = None,
    ev_fg3: np.ndarray | None = None,
) -> StageData:
    n_u = int(z_u.shape[0]) if z_u is not None else 10
    empty = csr_matrix((n, n_u))
    return StageData(
        rows=np.arange(n, dtype=np.int64),
        y=np.asarray(residual, dtype=np.float64) + 100.0,
        additive=np.full(n, 100.0),
        residual=np.asarray(residual, dtype=np.float64),
        z_u=np.zeros((n_u, len(FEATURE_NAMES))) if z_u is None else z_u,
        u_global=np.arange(n_u, dtype=np.int64),
        u_ord=np.zeros(n_u, dtype=np.int64),
        p_off_u=empty if p_off_u is None else p_off_u,
        p_def_u=empty if p_def_u is None else p_def_u,
        p_off_p=p_off_p,
        p_def_p=p_def_p,
        spacing_own=np.full(n, np.nan),
        creation_own=np.full(n, np.nan),
        usage_hhi_own=np.full(n, np.nan),
        protection_def=np.full(n, np.nan),
        pressure_def=np.full(n, np.nan),
        off_core=np.zeros((n, len(CORE_IDX))) if off_core is None else off_core,
        def_core=np.zeros((n, len(CORE_IDX))) if def_core is None else def_core,
        ev_fg3=np.full(n, np.nan) if ev_fg3 is None else ev_fg3,
        ev_scoreless=np.zeros(n),
        low_weight=np.zeros(n, dtype=bool),
    )


FloatArrLike = np.ndarray


def _mean_pool(n: int, lineups: np.ndarray, n_cols: int) -> csr_matrix:
    rows = np.repeat(np.arange(n), 5)
    cols = np.asarray(lineups).ravel().astype(np.int64)
    vals = np.full(n * 5, 0.2)
    return csr_matrix((vals, (rows, cols)), shape=(n, n_cols))


def test_library_availability_records_torch_status() -> None:
    table = library_availability()
    assert table["numpy"]["available"] is True
    assert "torch" in table  # recorded either way; nothing is installed


def test_import_touches_no_filesystem(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src)
    proc = subprocess.run(
        [sys.executable, "-c", "import bil.models.m12_lineup_embeddings as m; print(m.VERSION)"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-lineup-embeddings-issue-646-v1" in proc.stdout
    assert not list(tmp_path.iterdir())


def test_fold_spec_and_clocks_fail_closed() -> None:
    assert FoldSpec646(2021).inner_season == 2020
    with pytest.raises(ValueError, match="dev eval season"):
        FoldSpec646(2023)
    with pytest.raises(ValueError, match="not strictly before"):
        require_fit_before_origin(date(2021, 10, 1), date(2021, 10, 1), what="prior")
    with pytest.raises(ValueError, match="dev cutoff"):
        require_dev_cutoff(DEV_CUTOFF, what="origin")
    with pytest.raises(ValueError, match="skill parameter fit"):
        validate_fold_clocks(
            eval_season=2021,
            cutoff=date(2021, 10, 19),
            train_max_known=date(2021, 5, 16),
            inner_cutoff=date(2020, 10, 20),
            skill_fit_last_target=date(2021, 10, 19),
        )


def test_load_export_sha_pin_fails_closed(tmp_path: Path) -> None:
    bad = tmp_path / "bad-export.csv"
    bad.write_text("player_id,origin_date\n1,2021-10-19\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        load_export(bad)


def test_standardize_cold_player_maps_to_zero() -> None:
    x = np.array([[np.nan] * len(FEATURE_NAMES), [1.0] * len(FEATURE_NAMES)])
    mean, sd = fit_feature_stats(x, np.array([1]))
    z = standardize_features(x, mean, sd)
    assert np.array_equal(z[0], np.zeros(len(FEATURE_NAMES)))


def test_player_order_permutation_is_exact_via_pooling() -> None:
    rng = np.random.default_rng(3)
    panel, skill = _synthetic_panel_skill(rng)
    rows = np.arange(len(panel), dtype=np.int64)
    stage = build_stage(panel, skill, stage_rows=rows, stat_rows=rows, additive=np.zeros(len(rows)))
    panel_perm = replace(
        panel,
        seg_offense=panel.seg_offense[:, ::-1].copy(),
        seg_defense=panel.seg_defense[:, ::-1].copy(),
    )
    skill_perm = replace(
        skill,
        seg_off_u=skill.seg_off_u[:, ::-1].copy(),
        seg_def_u=skill.seg_def_u[:, ::-1].copy(),
    )
    stage_perm = build_stage(
        panel_perm, skill_perm, stage_rows=rows, stat_rows=rows, additive=np.zeros(len(rows))
    )
    assert np.array_equal(stage.p_off_u.toarray(), stage_perm.p_off_u.toarray())
    assert np.array_equal(stage.p_def_u.toarray(), stage_perm.p_def_u.toarray())
    assert np.array_equal(stage.p_off_p.toarray(), stage_perm.p_off_p.toarray())
    params = _init_deepsets(np.random.default_rng(5), dim=len(FEATURE_NAMES), event=False)
    model = DeepSetsModel(
        params=params, resid_sd=10.0, wd=0.0, event_name=None, main_weight=1.0, event_weight=0.0
    )
    pred_a = model.predict(stage)
    pred_b = model.predict(stage_perm)
    assert np.array_equal(pred_a, pred_b)  # bitwise exact, not merely close


def test_side_swap_additive_algebra_and_deepsets_bundle_handling() -> None:
    rng = np.random.default_rng(4)
    panel, skill = _synthetic_panel_skill(rng)
    n_players = len(panel.player_ids)
    effects = np.concatenate(
        [
            np.arange(1, n_players + 1, dtype=np.float64),
            np.arange(n_players, 0, -1, dtype=np.float64),
        ]
    )
    mask = np.ones(len(panel), dtype=bool)
    decomp = decomposition(
        panel, intercept=100.0, effects=effects, correction=np.zeros(len(panel)), mask=mask
    )
    pred = decomp["additive"]
    # swapped panel: offense<->defense players and teams; effects halves swap too
    panel_swap = replace(
        panel,
        seg_offense=panel.seg_defense.copy(),
        seg_defense=panel.seg_offense.copy(),
        off_team_code=panel.def_team_code.copy(),
        def_team_code=panel.off_team_code.copy(),
    )
    effects_swap = np.concatenate([effects[n_players:], effects[:n_players]])
    decomp_swap = decomposition(
        panel_swap,
        intercept=100.0,
        effects=effects_swap,
        correction=np.zeros(len(panel)),
        mask=mask,
    )
    # pred_swap = 2*intercept - pred (player sums negate)
    assert np.allclose(decomp_swap["additive"], 200.0 - pred, atol=1e-12)
    # Deep Sets: swapped pooled bundle through predict == direct swapped forward
    rows = np.arange(len(panel), dtype=np.int64)
    stage = build_stage(panel, skill, stage_rows=rows, stat_rows=rows, additive=np.zeros(len(rows)))
    stage_swap = replace(
        stage,
        p_off_u=stage.p_def_u,
        p_def_u=stage.p_off_u,
        p_off_p=stage.p_def_p,
        p_def_p=stage.p_off_p,
        off_core=stage.def_core,
        def_core=stage.off_core,
    )
    params = _init_deepsets(np.random.default_rng(6), dim=len(FEATURE_NAMES), event=False)
    model = DeepSetsModel(
        params=params, resid_sd=10.0, wd=0.0, event_name=None, main_weight=1.0, event_weight=0.0
    )
    direct, _ = deepsets_forward(params, stage.z_u, stage.p_def_u, stage.p_off_u, event=False)
    expected = np.clip(direct * 10.0, -2.0, 2.0)
    assert np.allclose(model.predict(stage_swap), expected, atol=1e-15)


def test_deepsets_gradient_matches_finite_differences() -> None:
    rng = np.random.default_rng(7)
    n, n_u, dim = 9, 7, 5
    z = rng.normal(size=(n_u, dim))
    p_off = csr_matrix(rng.random((n, n_u)) > 0.5, dtype=np.float64)
    p_def = csr_matrix(rng.random((n, n_u)) > 0.5, dtype=np.float64)
    target = rng.normal(size=n)
    ev = rng.integers(0, 2, size=n).astype(np.float64)
    mask = np.ones(n, dtype=bool)
    params = _init_deepsets(rng, dim=dim, event=True)
    _loss, grads = _deepsets_loss_grad(
        params,
        z,
        p_off,
        p_def,
        target,
        mask,
        main_weight=1.0,
        event_target=ev,
        event_mask=mask,
        event_weight=0.7,
    )
    eps = 1e-6
    checked = 0
    for key in ("W1", "W2", "Wh1", "wh2", "we", "b1"):
        arr = params[key]
        for flat_idx in (0, arr.size // 2):
            orig = float(arr.ravel()[flat_idx])
            arr.ravel()[flat_idx] = orig + eps
            loss_p, _ = _deepsets_loss_grad(
                params,
                z,
                p_off,
                p_def,
                target,
                mask,
                main_weight=1.0,
                event_target=ev,
                event_mask=mask,
                event_weight=0.7,
            )
            arr.ravel()[flat_idx] = orig - eps
            loss_m, _ = _deepsets_loss_grad(
                params,
                z,
                p_off,
                p_def,
                target,
                mask,
                main_weight=1.0,
                event_target=ev,
                event_mask=mask,
                event_weight=0.7,
            )
            arr.ravel()[flat_idx] = orig
            numeric = (loss_p - loss_m) / (2 * eps)
            analytic = float(grads[key].ravel()[flat_idx])
            assert abs(numeric - analytic) < 1e-4 + 1e-3 * abs(analytic), (
                key,
                flat_idx,
                numeric,
                analytic,
            )
            checked += 1
    assert checked >= 10


def test_lowrank_id_recovers_planted_signal_and_shuffle_destroys_it() -> None:
    rng = np.random.default_rng(11)
    n_players, dim, n_tr, n_ev = 14, 2, 600, 300

    def make(n: int, gen: np.random.Generator) -> tuple[csr_matrix, csr_matrix, np.ndarray]:
        off = np.stack([gen.choice(n_players, size=5, replace=False) for _ in range(n)])
        dfn = np.stack([gen.choice(n_players, size=5, replace=False) for _ in range(n)])
        return _mean_pool(n, off, n_players), _mean_pool(n, dfn, n_players), off

    u_true = rng.normal(size=(n_players, dim))
    v_true = rng.normal(size=(n_players, dim))
    po_tr, pd_tr, _ = make(n_tr, rng)
    po_ev, pd_ev, _ = make(n_ev, rng)
    signal_tr = 8.0 * np.sum(np.asarray(po_tr @ u_true) * np.asarray(pd_tr @ v_true), axis=1)
    signal_ev = 8.0 * np.sum(np.asarray(po_ev @ u_true) * np.asarray(pd_ev @ v_true), axis=1)
    stage_tr = _manual_stage(
        n=n_tr, p_off_p=po_tr, p_def_p=pd_tr, residual=signal_tr + rng.normal(0, 0.2, n_tr)
    )
    stage_ev = _manual_stage(n=n_ev, p_off_p=po_ev, p_def_p=pd_ev, residual=signal_ev)
    model = fit_lowrank_id(stage_tr, n_players=n_players, wd=0.01, seed=535, iters=400, lr=0.05)
    corr = model.predict(stage_ev)
    assert float(np.corrcoef(corr, signal_ev)[0, 1]) > 0.6
    assert float(np.mean((signal_ev - corr) ** 2)) < float(np.mean(signal_ev**2))
    perm = rng.permutation(n_players)
    shuffled = replace(model, u_emb=model.u_emb[perm], v_emb=model.v_emb[perm])
    corr_sh = shuffled.predict(stage_ev)
    assert abs(float(np.corrcoef(corr_sh, signal_ev)[0, 1])) < 0.35


def test_lowrank_id_cold_player_embedding_is_zero() -> None:
    rng = np.random.default_rng(12)
    n_players = 12
    # player index 11 never appears in training lineups
    off = np.stack([rng.choice(11, size=5, replace=False) for _ in range(80)])
    dfn = np.stack([rng.choice(11, size=5, replace=False) for _ in range(80)])
    stage = _manual_stage(
        n=80,
        p_off_p=_mean_pool(80, off, n_players),
        p_def_p=_mean_pool(80, dfn, n_players),
        residual=rng.normal(size=80),
    )
    model = fit_lowrank_id(stage, n_players=n_players, wd=0.01, seed=1, iters=20)
    assert np.array_equal(model.u_emb[11], np.zeros(model.u_emb.shape[1]))
    assert np.array_equal(model.v_emb[11], np.zeros(model.v_emb.shape[1]))


def test_lowrank_trait_planted_and_edge_shuffle() -> None:
    rng = np.random.default_rng(13)
    k = len(CORE_IDX)
    w_true = rng.normal(size=(k, k)) * 0.7
    n_tr, n_ev = 800, 400
    off_tr, def_tr = rng.normal(size=(n_tr, k)), rng.normal(size=(n_tr, k))
    off_ev, def_ev = rng.normal(size=(n_ev, k)), rng.normal(size=(n_ev, k))
    sig_tr = np.sum((off_tr @ w_true) * def_tr, axis=1) * 3.0
    sig_ev = np.sum((off_ev @ w_true) * def_ev, axis=1) * 3.0
    dummy = csr_matrix((n_tr, 10))
    stage_tr = _manual_stage(
        n=n_tr,
        p_off_p=dummy,
        p_def_p=dummy,
        residual=sig_tr + rng.normal(0, 0.1, n_tr),
        off_core=off_tr,
        def_core=def_tr,
    )
    stage_ev = _manual_stage(
        n=n_ev,
        p_off_p=csr_matrix((n_ev, 10)),
        p_def_p=csr_matrix((n_ev, 10)),
        residual=sig_ev,
        off_core=off_ev,
        def_core=def_ev,
    )
    model = fit_lowrank_trait(stage_tr, lam=10.0)
    corr = model.predict(stage_ev)
    assert float(np.corrcoef(corr, sig_ev)[0, 1]) > 0.5
    perm = rng.permutation(n_ev)
    stage_sh = replace(stage_ev, def_core=def_ev[perm])
    corr_sh = model.predict(stage_sh)
    assert float(np.mean((sig_ev - corr_sh) ** 2)) > float(np.mean((sig_ev - corr) ** 2))
    assert abs(float(np.corrcoef(corr_sh, sig_ev)[0, 1])) < 0.35


def test_fixed_traits_unavailable_gives_zero_correction() -> None:
    rng = np.random.default_rng(14)
    n = 60
    dummy = csr_matrix((n, 10))
    stage_tr = _manual_stage(n=n, p_off_p=dummy, p_def_p=dummy, residual=rng.normal(size=n))
    stage_tr.spacing_own[:] = rng.normal(size=n)
    stage_tr.protection_def[:] = rng.normal(size=n)
    stage_tr.creation_own[:] = rng.normal(size=n)
    stage_tr.usage_hhi_own[:] = np.abs(rng.normal(size=n))
    stage_tr.pressure_def[:] = rng.normal(size=n)
    model = fit_fixed_traits(stage_tr, lam=10.0)
    stage_ev = _manual_stage(
        n=5, p_off_p=csr_matrix((5, 10)), p_def_p=csr_matrix((5, 10)), residual=np.zeros(5)
    )
    # all trait inputs NaN (manual_stage default) -> correction exactly 0
    assert np.array_equal(model.predict(stage_ev), np.zeros(5))


def test_fresh_masks_and_decomposition_reconstruction() -> None:
    rng = np.random.default_rng(15)
    panel, skill = _synthetic_panel_skill(rng, n_poss=3)
    panel.season[:] = [2020, 2021, 2021]
    skill.dominant_off_lineup[:] = [5, 5, 9]
    skill.seg_off_code[:] = [5, 5, 9]
    skill.dominant_pair[:] = [1, 1, 2]
    skill.seg_pair_code[:] = [1, 1, 2]
    train_mask = np.array([True, False, False])
    eval_mask = np.array([False, True, True])
    masks = fresh_masks(panel, skill, train_mask=train_mask, eval_mask=eval_mask)
    assert masks["fresh_offense_lineup"].tolist() == [False, True]
    n_players = len(panel.player_ids)
    effects = rng.normal(size=2 * n_players)
    corr = rng.normal(size=3) * 0.1
    decomp = decomposition(
        panel,
        intercept=100.0,
        effects=effects,
        correction=corr[1:],
        mask=np.array([False, True, True]),
    )
    assert np.allclose(decomp["reconstructed"], decomp["additive"] + corr[1:], atol=1e-12)
    assert np.array_equal(decomp["intercept_context"], np.full(2, 100.0))


def test_deepsets_learns_planted_mean_signal() -> None:
    rng = np.random.default_rng(16)
    n_players, n_tr, n_ev = 50, 1500, 500
    z = rng.normal(size=(n_players, len(FEATURE_NAMES)))

    def make(n: int, gen: np.random.Generator) -> tuple[csr_matrix, csr_matrix, np.ndarray]:
        off = np.stack([gen.choice(n_players, size=5, replace=False) for _ in range(n)])
        dfn = np.stack([gen.choice(n_players, size=5, replace=False) for _ in range(n)])
        po, pd_ = _mean_pool(n, off, n_players), _mean_pool(n, dfn, n_players)
        sig = 20.0 * (np.asarray(po @ z[:, 0]).ravel() - np.asarray(pd_ @ z[:, 0]).ravel())
        return po, pd_, sig

    po_tr, pd_tr, sig_tr = make(n_tr, rng)
    po_ev, pd_ev, sig_ev = make(n_ev, rng)
    stage_tr = _manual_stage(
        n=n_tr,
        p_off_u=po_tr,
        p_def_u=pd_tr,
        p_off_p=po_tr,
        p_def_p=pd_tr,
        residual=sig_tr + rng.normal(0, 0.3, n_tr),
        z_u=z,
        ev_fg3=(np.asarray(po_tr @ z[:, 1]).ravel() > 0).astype(np.float64),
    )
    stage_ev = _manual_stage(
        n=n_ev,
        p_off_u=po_ev,
        p_def_u=pd_ev,
        p_off_p=po_ev,
        p_def_p=pd_ev,
        residual=sig_ev,
        z_u=z,
        ev_fg3=(np.asarray(po_ev @ z[:, 1]).ravel() > 0).astype(np.float64),
    )
    model = fit_deepsets(stage_tr, wd=0.01, seed=535, iters=150, lr=0.02)
    corr = model.predict(stage_ev)
    assert float(np.corrcoef(corr, sig_ev)[0, 1]) > 0.6
    # event-only single-task baseline on the planted fg3-present event
    ev_model = fit_deepsets(
        stage_tr,
        wd=0.01,
        seed=536,
        event_name=EVENT_FG3,
        main_weight=0.0,
        event_weight=1.0,
        iters=120,
        lr=0.02,
    )
    p_ev = ev_model.predict_event(stage_ev)
    assert np.all(np.isfinite(p_ev)) and np.all((0.0 <= p_ev) & (p_ev <= 1.0))
    brier = float(np.mean((p_ev - stage_ev.ev_fg3) ** 2))
    base_brier = float(np.mean((stage_ev.ev_fg3.mean() - stage_ev.ev_fg3) ** 2))
    assert brier < base_brier


def _gate_block(**overrides: object) -> dict[str, object]:
    block: dict[str, object] = {
        "fresh_delta_by_season": {"2021": -1.0, "2022": -0.5},
        "pooled_week_ci95": [-2.0, -0.1],
        "pooled_holm_p": 0.01,
        "coverage_paired": 1.0,
        "weeks_by_season": {"2021": 25, "2022": 25},
        "safety_ok": True,
        "shuffle_collapsed": True,
    }
    block.update(overrides)
    return block


def test_gates() -> None:
    passed = interaction_gate({"cand": _gate_block()})  # type: ignore[arg-type]
    assert passed["cand"]["supported"] is True
    failed = interaction_gate(
        {"cand": _gate_block(fresh_delta_by_season={"2021": -1.0, "2022": 0.2})}
    )  # type: ignore[arg-type]
    assert failed["cand"]["supported"] is False
    assert any("2022" in r for r in failed["cand"]["reasons"])
    elig = set_transformer_eligible(passed)
    assert elig["eligible_for_next_cycle"] is True and elig["tested_in_this_run"] is False
    assert set_transformer_eligible(failed)["eligible_for_next_cycle"] is False
    assert gnn_eligible(n_dated_edges=0, edges_informative=False)["eligible"] is False
    assert gnn_eligible(n_dated_edges=10, edges_informative=True)["eligible"] is True


def test_paired_contrast_sign_and_holm_scale() -> None:
    rng = np.random.default_rng(17)
    n = 4000
    y = rng.normal(0, 10, n)
    cand = y + rng.normal(0, 5, n) * 0.1
    ctrl = y + rng.normal(0, 5, n)
    weeks = np.repeat(np.arange(20), n // 20)
    games = np.arange(n) % 500
    out = paired_week_contrast(y, cand, ctrl, weeks, games, draws=300)
    assert out["delta_mse"] < 0
    assert out["week_ci95"] is not None and out["week_ci95"][1] < 0


def test_main_rejects_output_inside_repo_in_any_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guard fires fail-fast (before loading) from a checkout-like cwd and from the package tree."""
    import bil

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "should-not-exist-646.json"
    missing = tmp_path / "no-such-data"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(missing),
                "--split-root",
                str(missing),
                "--export",
                str(missing / "e.csv"),
                "--output",
                str(inside),
            ]
        )
    assert not inside.exists()
    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "should-not-exist-646.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(missing),
                "--split-root",
                str(missing),
                "--export",
                str(missing / "e.csv"),
                "--output",
                str(inside_pkg),
            ]
        )
    assert not inside_pkg.exists()
