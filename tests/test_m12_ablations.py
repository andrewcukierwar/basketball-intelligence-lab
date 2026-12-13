"""Issue #550 mechanism ablations: synthetic fixtures and zero identities."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.features.box import Appearance
from bil.models.m12_ablations import (
    ARM_NAMES,
    AblationConfig,
    EbvGameRows,
    action_adjusted_examples,
    arm_verdict,
    build_feature_cache,
    build_fold_context,
    compute_prior_offset,
    credit_adjusted_examples,
    credit_blend,
    decayed_ebv_at,
    game_margins,
    holm_adjust,
    paired_mse_contrast,
    stint_predictions,
    team_exposure_matrix,
    weekly_predictions,
)
from bil.models.m12_impact import (
    FoldSpec,
    ImpactConfig,
    PriorExample,
    WalkSkillProvider,
    build_panel,
    build_prior_examples,
    evaluate_fold,
    fit_season_targets,
    fit_separate_priors,
)
from bil.models.m12_skills import (
    PlayerGame,
    PlayerZoneCounts,
    SkillsConfig,
    default_params,
)


def test_credit_fixture_team_conservation_and_zero_identity() -> None:
    weights = np.array([[400.0, 200, 0, 0], [0, 200, 500, 0], [0, 20, 50, 0]])
    anchor = np.array([1.0, 0.5, -2, -1])
    line = np.array([4.0, -0.5, -1, 2])
    projected = credit_blend(line, anchor, weights, 1.0)
    np.testing.assert_allclose(weights @ projected, weights @ anchor, atol=1e-9)
    assert not np.array_equal(projected, line)
    assert not np.array_equal(projected, anchor)
    # Zero adjustment is the exact identity; half weight is the midpoint.
    np.testing.assert_array_equal(credit_blend(line, anchor, weights, 0.0), anchor)
    half = credit_blend(line, anchor, weights, 0.5)
    np.testing.assert_allclose(half, 0.5 * anchor + 0.5 * projected, atol=1e-12)
    with pytest.raises(ValueError, match="credit weight"):
        credit_blend(line, anchor, weights, 1.5)


def test_decayed_ebv_strictly_earlier_direction_and_action_zero_identity() -> None:
    day0 = date(2020, 10, 20).toordinal()
    leaves = np.zeros((3, 8))
    leaves[0, 0] = 10.0  # player 1: positive offense action value
    leaves[1, 0] = -10.0  # player 2: negative
    leaves[2, 0] = -10000.0  # future row: must be excluded by the cutoff
    rows = EbvGameRows(
        day=np.array([day0, day0, day0 + 30]),
        player_id=np.array([1, 2, 1]),
        o_poss=np.array([100.0, 100.0, 100.0]),
        d_poss=np.array([100.0, 100.0, 100.0]),
        leaves=leaves,
    )
    off, _dfn = decayed_ebv_at(rows, (1, 2, 3), day0 + 10)
    assert off[0] > 0 > off[1]
    assert off[0] == pytest.approx(-off[1], abs=1e-12)
    assert off[2] == pytest.approx(0.0)  # unseen player: zero, not centered shift
    example = PriorExample(
        player_id=1,
        features=np.full(17, np.nan),
        target_off=1.0,
        target_def=-1.0,
        exposure_off=500.0,
        exposure_def=500.0,
        prior_appearances=5,
        season=2020,
    )
    ebv = {2020: {1: (float(off[0]), 0.0), 2: (float(off[1]), 0.0)}}
    identity = action_adjusted_examples([example], ebv, 0.0)
    assert identity[0].target_off == example.target_off
    assert identity[0].target_def == example.target_def
    adjusted = action_adjusted_examples([example], ebv, 1.0)
    assert adjusted[0].target_off > example.target_off  # positive EBV raises the target
    assert adjusted[0].target_def == example.target_def


def test_upstream_action_value_fixture() -> None:
    pytest.importorskip("duckdb")
    from bil.models.arc_loki.action_ev import (
        ActionPricing,
        PossessionEvent,
        PossessionRecord,
        score_possessions,
    )

    zones = (
        "rim",
        "paint",
        "midrange",
        "corner3",
        "atb3",
        "fallback_2pt",
        "fallback_3pt",
    )
    pricing = ActionPricing(
        season=2021,
        n_possessions=1000,
        mu=1.1,
        mu_trans=1.2,
        delta_trans=0.1,
        v_oreb=0.9,
        p_ft=0.77,
        p_oreb_ft=0.12,
        v_miss_ft=0.11,
        xpts_ft_trip={"1": 0.8, "2": 1.6, "3": 2.4},
        xpts_and1=0.85,
        ft_avg_k=2.0,
        ft_and1_share=0.15,
        ft_avg_xpts=1.65,
        p_make={z: 0.5 for z in zones},
        p_oreb={z: 0.25 for z in zones},
        v_miss={z: 0.25 for z in zones},
        xpts={z: 1.3 for z in zones},
        ast_share={z: 0.5 for z in zones},
        v_ast_sel=0.2,
        v_ast_conv=0.7,
        v_miss_avg=0.22,
        p_make_2pt_avg=0.5,
        ft_sel_avg=0.5,
        league_opp_efg=0.52,
    )
    day = date(2022, 1, 3)

    def record(pts: float, seq: int) -> PossessionRecord:
        return PossessionRecord(
            game_id=f"g{seq}",
            game_date=day,
            season_type="regular",
            possession_seq=seq,
            period=1,
            offense_team_id="A",
            defense_team_id="B",
            offense_players=("1", "2", "3", "4", "5"),
            defense_players=("6", "7", "8", "9", "10"),
            model_points=float(pts),
            end_reason="shot",
            events=(
                PossessionEvent(
                    seq=1,
                    kind="shot",
                    team_id="A",
                    pts=float(pts),
                    p1="1",
                    p2=None,
                    p3=None,
                    zone="rim",
                ),
            ),
        )

    ebv_acc, _subs, _teams = score_possessions([record(2.0, 1)], pricing)
    made = ebv_acc[("g1", day, "regular", "A", "1")]
    # Made rim shot: selection = xpts - mu = 0.2, conversion = 2 - xpts = 0.7.
    assert made[2] == pytest.approx(0.2)
    assert made[3] == pytest.approx(0.7)
    ebv_acc2, _s2, _t2 = score_possessions([record(0.0, 2)], pricing)
    missed = ebv_acc2[("g2", day, "regular", "A", "1")]
    # Missed rim shot: selection still 0.2, conversion = v_miss - xpts = -1.05,
    # and the un-rebounded miss debits possession generation by -v_miss.
    assert missed[2] == pytest.approx(0.2)
    assert missed[3] == pytest.approx(-1.05)


def test_holm_fixture_and_zero_delta_p_value() -> None:
    holm = holm_adjust({"a": 0.01, "b": 0.04, "c": 0.03}, alpha=0.05)
    assert holm["holm_adjusted_p"]["a"] == pytest.approx(0.03)
    assert holm["holm_adjusted_p"]["c"] == pytest.approx(0.06)
    assert holm["holm_adjusted_p"]["b"] == pytest.approx(0.06)
    assert holm["reject_at_alpha"] == {"a": True, "b": False, "c": False}
    y = np.array([100.0, 110.0, 90.0, 105.0] * 10)
    same = paired_mse_contrast(
        y, y.copy(), y.copy(), np.repeat(np.arange(10), 4), draws=200, seed=535
    )
    assert same["delta_mse"] == pytest.approx(0.0)
    assert same["p_two_sided"] == pytest.approx(1.0)


def test_margin_aggregation_fixture() -> None:
    games, actual, pred = game_margins(
        np.array([200.0, 100.0]),
        np.array([210.0, 90.0]),
        np.array([7, 7]),
        np.array(["A", "B"], dtype=object),
        np.array(["B", "A"], dtype=object),
    )
    assert games.tolist() == [7]
    assert actual.tolist() == pytest.approx([1.0])  # A 2.0 - B 1.0
    assert pred.tolist() == pytest.approx([1.2])


def test_arm_verdict_rules() -> None:
    cfg = AblationConfig()
    pooled = {"delta_mse": -1.0, "ci95": [-2.0, -0.1]}
    holm = {"reject_at_alpha": {"x_vs_base": True}, "holm_adjusted_p": {"x_vs_base": 0.01}}
    good = arm_verdict("x_vs_base", pooled, holm, {"f1": -1.0, "f2": -2.0}, 1.5, cfg)
    assert good["verdict"] == "retain_candidate"
    over = arm_verdict("x_vs_base", pooled, holm, {"f1": -1.0, "f2": -2.0}, 99.0, cfg)
    assert over["verdict"] == "drop_over_runtime_budget"
    flip = arm_verdict("x_vs_base", pooled, holm, {"f1": -1.0, "f2": 2.0}, 1.5, cfg)
    assert flip["verdict"] == "drop_no_repeatable_incremental_value"


def test_exclusions_absent_and_arm_names() -> None:
    import bil.models.m12_ablations as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    for token in (
        "block_filter",
        "dense_filter",
        "fit_theta",
        "solve_ebv_rapm",
        # NB3: boosted-stack / PULSE-prior-stack absence (source-level grep;
        # the module imports only pulse.kalman from the pulse package).
        "pulse.prior",
        "pulse.rolling",
        "catboost",
        "lightgbm",
        "xgboost",
        "boost",
    ):
        assert token not in source
    assert ARM_NAMES == ("base", "credit_redistribution", "action_value", "stint_updating")


def test_cli_refuses_overwrite(tmp_path: Path) -> None:
    from bil.models.m12_ablations import main

    existing = tmp_path / "evidence.json"
    existing.write_text("x")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        main(
            [
                "--data-root",
                str(tmp_path / "data"),
                "--split-root",
                str(tmp_path / "split"),
                "--action-ev-dir",
                str(tmp_path / "ebv"),
                "--output",
                str(existing),
            ]
        )


# --- synthetic panel fixtures (adapted from the #548 synthetic walk) --------


def _app(
    game_id: str, player: str, team: str, day: date, *, fg3m: int, fg3a: int = 10
) -> Appearance:
    return Appearance(
        game_id=game_id,
        player_id=player,
        team_id=team,
        opp_team_id="OPP",
        season_type="regular",
        game_date=day,
        minutes_ms=30 * 60_000,
        fgm=4 + fg3m,
        fga=10 + fg3a,
        fg3m=fg3m,
        fg3a=fg3a,
        ftm=2,
        fta=2,
        pts=2 * (4 + fg3m) + fg3m + 2,
        oreb=1,
        dreb=4,
        ast=3,
        tov=1,
        stl=1,
        blk=1,
        pf=2,
    )


def _player_games(
    players: Sequence[str],
    *,
    seasons: tuple[int, ...] = (2019, 2020),
) -> list[PlayerGame]:
    rows: list[PlayerGame] = []
    start = {
        2019: date(2019, 10, 20),
        2020: date(2020, 10, 20),
        2021: date(2021, 10, 20),
        2022: date(2022, 10, 20),
    }
    for season in seasons:
        for week in range(6):
            day = start[season] + timedelta(days=7 * week)
            for pi, pid in enumerate(players):
                fg3m = 2 + (pi % 5)
                rows.append(
                    PlayerGame(
                        _app(
                            f"002{season % 100:02d}{week * 100 + pi + 1:04d}",
                            pid,
                            "A",
                            day,
                            fg3m=fg3m,
                        ),
                        PlayerZoneCounts(
                            rim_att=10,
                            mid_att=10,
                            three_att=10,
                            rim_made=5 + (pi % 3),
                            mid_made=4,
                            three_made=fg3m,
                        ),
                    )
                )
    return rows


def _panel(players: tuple[int, ...], *, y_override: dict[int, float] | None = None):
    rng = np.random.default_rng(11)
    true_off = {p: float((i % 7) - 3) for i, p in enumerate(players)}
    true_def = {p: float(((i * 2) % 5) - 2) for i, p in enumerate(players)}
    season_dates = {
        2019: [date(2019, 10, 22) + timedelta(days=14 * i) for i in range(6)],
        2020: [date(2020, 10, 22) + timedelta(days=14 * i) for i in range(6)],
        2021: [date(2021, 10, 22) + timedelta(days=14 * i) for i in range(6)],
    }
    seasons: list[int] = []
    known: list[int] = []
    games: list[int] = []
    yy: list[float] = []
    seg_poss: list[int] = []
    seg_off: list[list[int]] = []
    seg_def: list[list[int]] = []
    off_teams: list[str] = []
    def_teams: list[str] = []
    poss_idx = 0
    game_seq = 0
    for season in sorted(season_dates):
        for day in season_dates[season]:
            game_seq += 1
            for rep in range(25):
                lineup = rng.choice(list(players), size=10, replace=False).tolist()
                off_ids = lineup[:5]
                def_ids = lineup[5:]
                yv = (
                    110.0
                    + sum(true_off.get(int(p), 0.0) for p in off_ids)
                    - sum(true_def.get(int(p), 0.0) for p in def_ids)
                    + float(rng.normal(0, 4))
                )
                if y_override is not None and poss_idx in y_override:
                    yv = y_override[poss_idx]
                seasons.append(season)
                known.append(day.toordinal())
                games.append(22000000 + season * 1000 + game_seq)
                yy.append(yv)
                seg_poss.append(poss_idx)
                seg_off.append([int(p) for p in off_ids])
                seg_def.append([int(p) for p in def_ids])
                if rep % 2 == 0:
                    off_teams.append("A")
                    def_teams.append("B")
                else:
                    off_teams.append("B")
                    def_teams.append("A")
                poss_idx += 1
    return build_panel(
        player_ids=tuple(sorted(players)),
        season=np.array(seasons, dtype=np.int64),
        known_ord=np.array(known, dtype=np.int64),
        game_code=np.array(games, dtype=np.int64),
        regular=np.ones(len(seasons), dtype=bool),
        y_pp100=np.array(yy, dtype=np.float64),
        offense_team=np.array(off_teams, dtype=object),
        defense_team=np.array(def_teams, dtype=object),
        seg_possession=np.array(seg_poss, dtype=np.int64),
        seg_share=np.ones(len(seg_poss), dtype=np.float64),
        seg_offense=np.array(seg_off, dtype=np.int64),
        seg_defense=np.array(seg_def, dtype=np.int64),
    )


def _fixture():
    players = tuple(range(1, 21))
    rows = _player_games([str(p) for p in players], seasons=(2019, 2020))
    panel = _panel(players)
    cfg = ImpactConfig(
        offense_ridge=10.0,
        defense_ridge=10.0,
        prior_min_possessions=10,
        bootstrap_draws=200,
        bootstrap_seed=535,
    )
    targets = {2019: fit_season_targets(panel, 2019, cfg)}
    params = default_params(SkillsConfig())
    provider0 = WalkSkillProvider(rows, params, selection_map=None)
    examples = build_prior_examples(panel, provider0, targets, (2019,))
    prior_fit = fit_separate_priors(examples, cfg)
    fold = FoldSpec(2021, (2019,), 2020, "synthetic_2021")
    return panel, rows, params, prior_fit, fold, cfg, examples


def test_credit_adjusted_examples_zero_and_conservation() -> None:
    panel, _rows, _params, prior_fit, _fold, _cfg, examples = _fixture()
    zero = credit_adjusted_examples(examples, panel, prior_fit, 0.0)
    np.testing.assert_array_equal(
        np.array([e.target_off for e in zero]), np.array([e.target_off for e in examples])
    )
    np.testing.assert_array_equal(
        np.array([e.target_def for e in zero]), np.array([e.target_def for e in examples])
    )
    full = credit_adjusted_examples(examples, panel, prior_fit, 1.0)
    player_ids = [int(e.player_id) for e in examples]
    for side, attr in (("offense", "target_off"), ("defense", "target_def")):
        exposure = team_exposure_matrix(panel, 2019, side, player_ids)
        old = np.array([getattr(e, attr) for e in examples], dtype=np.float64)
        new = np.array([getattr(e, attr) for e in full], dtype=np.float64)
        np.testing.assert_allclose(exposure @ new, exposure @ old, atol=1e-6)


def test_baseline_equality_with_548_control_path() -> None:
    panel, rows, params, prior_fit, fold, cfg, _examples = _fixture()
    # #548 control path.
    provider_548 = WalkSkillProvider(rows, params, selection_map=None)
    result_548 = evaluate_fold(panel, provider_548, prior_fit, fold, config=cfg)
    # Ablation baseline path (weekly evaluator with the same prior offset).
    provider = WalkSkillProvider(rows, params, selection_map=None)
    ctx = build_fold_context(panel, fold)
    cache = build_feature_cache(ctx, provider)
    offset = compute_prior_offset(ctx, cache, prior_fit)
    ablation_cfg = AblationConfig(impact=cfg, bootstrap_draws=200)
    pred, _info = weekly_predictions(ctx, offset, ablation_cfg)
    np.testing.assert_allclose(
        pred[ctx.eval_mask], result_548.eval_pred_combined, atol=1e-8, rtol=0.0
    )
    # Stint-disabled delegates to the weekly baseline exactly.
    pred_off, info_off = stint_predictions(
        ctx, offset, AblationConfig(impact=cfg, stint_enabled=False)
    )
    np.testing.assert_array_equal(pred_off, pred)
    assert info_off["cadence"] == "weekly_expanding_refit_stint_disabled_identity"


def _tiny_stint_panel(eval_y: float) -> object:
    players = tuple(range(1, 11))
    d_train1 = date(2020, 10, 20).toordinal()
    d_train2 = date(2020, 10, 27).toordinal()
    d_eval = date(2021, 10, 20).toordinal()
    seasons = np.array([2020, 2020, 2020, 2020, 2021], dtype=np.int64)
    known = np.array([d_train1, d_train1, d_train2, d_train2, d_eval], dtype=np.int64)
    # Train residuals rise 130 -> 150; the eval level (strictly earlier mean)
    # is 140 and the second train date's level-centered innovation is +20.
    y = np.array([130.0, 130.0, 150.0, 150.0, float(eval_y)])
    seg_off = np.array([[1, 2, 3, 4, 5]] * 5, dtype=np.int64)
    seg_def = np.array([[6, 7, 8, 9, 10]] * 5, dtype=np.int64)
    return build_panel(
        player_ids=players,
        season=seasons,
        known_ord=known,
        game_code=np.array([1, 1, 2, 2, 3], dtype=np.int64),
        regular=np.ones(5, dtype=bool),
        y_pp100=y,
        offense_team=np.array(["A"] * 5, dtype=object),
        defense_team=np.array(["B"] * 5, dtype=object),
        seg_possession=np.array([0, 1, 2, 3, 4], dtype=np.int64),
        seg_share=np.ones(5, dtype=np.float64),
        seg_offense=seg_off,
        seg_defense=seg_def,
    )


def test_stint_fixture_direction_and_future_mutation_invariance() -> None:
    fold = FoldSpec(2021, (2019,), 2020, "tiny")
    panel = _tiny_stint_panel(130.0)
    ctx = build_fold_context(panel, fold)  # type: ignore[arg-type]
    offset = np.zeros(int(ctx.y.size), dtype=np.float64)
    cfg = AblationConfig(impact=ImpactConfig(offense_ridge=10.0, defense_ridge=10.0))
    pred, info = stint_predictions(ctx, offset, cfg)
    assert info["n_directed_stint_observations"] >= 1
    # Eval possession: strictly-earlier level is 140; the +20 level-centered
    # innovation on the second train date must push the stint delta (and
    # therefore the prediction) above the level, without double-counting it.
    assert pred[ctx.eval_mask][0] > 140.0
    assert pred[ctx.eval_mask][0] < 200.0
    # Mutating the eval-date outcome cannot move any prediction (snapshots are
    # strictly-before-date; the mutated date enters only later snapshots).
    panel_mut = _tiny_stint_panel(-500.0)
    ctx_mut = build_fold_context(panel_mut, fold)  # type: ignore[arg-type]
    pred_mut, _info_mut = stint_predictions(ctx_mut, offset, cfg)
    np.testing.assert_array_equal(pred_mut, pred)


def test_stint_z_level_centered_discriminating(monkeypatch: pytest.MonkeyPatch) -> None:
    """NB1 regression: stint z handed to diag_filter must be level-centered.

    Many training observations sit at a constant large residual level
    (130pp100).  With centering every observation's z is exactly 0; without
    it the mean z is 130 and the eval prediction double-counts the level
    (~260).  The earlier (140, 200) range assertion on the rising-level
    fixture could not discriminate (140.04 with centering vs 140.53
    without), so this test spies on the z actually passed to diag_filter.
    """
    import bil.models.m12_ablations as abl

    players = tuple(range(1, 11))
    train_dates = [date(2020, 10, 20) + timedelta(days=7 * i) for i in range(10)]
    seasons_list: list[int] = []
    known_list: list[int] = []
    y_list: list[float] = []
    for day in train_dates:
        for _ in range(2):
            seasons_list.append(2020)
            known_list.append(day.toordinal())
            y_list.append(130.0)
    seasons_list.append(2021)
    known_list.append(date(2021, 10, 20).toordinal())
    y_list.append(130.0)
    n_poss = len(y_list)
    panel = build_panel(
        player_ids=players,
        season=np.array(seasons_list, dtype=np.int64),
        known_ord=np.array(known_list, dtype=np.int64),
        game_code=np.arange(1, n_poss + 1, dtype=np.int64),
        regular=np.ones(n_poss, dtype=bool),
        y_pp100=np.array(y_list, dtype=np.float64),
        offense_team=np.array(["A"] * n_poss, dtype=object),
        defense_team=np.array(["B"] * n_poss, dtype=object),
        seg_possession=np.arange(n_poss, dtype=np.int64),
        seg_share=np.ones(n_poss, dtype=np.float64),
        seg_offense=np.array([[1, 2, 3, 4, 5]] * n_poss, dtype=np.int64),
        seg_defense=np.array([[6, 7, 8, 9, 10]] * n_poss, dtype=np.int64),
    )
    ctx = build_fold_context(panel, FoldSpec(2021, (2019,), 2020, "tiny"))
    captured: dict[str, np.ndarray] = {}
    real_diag_filter = abl.diag_filter

    def _spy(panel_arg: object, theta: object, **kwargs: object) -> object:
        captured["z"] = np.array(panel_arg.z, dtype=np.float64)  # type: ignore[attr-defined]
        return real_diag_filter(panel_arg, theta, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(abl, "diag_filter", _spy)
    offset = np.zeros(int(ctx.y.size), dtype=np.float64)
    pred, _info = stint_predictions(ctx, offset, AblationConfig())
    z_seen = captured["z"]
    assert z_seen.size >= 10
    # The discriminating assertion: uncentered z would have mean 130.
    assert float(np.mean(z_seen)) == pytest.approx(0.0, abs=1e-9)
    # Level carried exactly once: eval prediction is the 130 level, not ~260.
    assert pred[ctx.eval_mask][0] == pytest.approx(130.0, abs=1.0)


def test_stint_zero_share_segment_group_dropped() -> None:
    # Regression: a zero-share split segment must not create an n=0 Kalman obs.
    players = tuple(range(1, 11))
    panel = build_panel(
        player_ids=players,
        season=np.array([2020, 2021], dtype=np.int64),
        known_ord=np.array(
            [date(2020, 10, 20).toordinal(), date(2021, 10, 20).toordinal()], dtype=np.int64
        ),
        game_code=np.array([1, 2], dtype=np.int64),
        regular=np.ones(2, dtype=bool),
        y_pp100=np.array([130.0, 100.0]),
        offense_team=np.array(["A", "A"], dtype=object),
        defense_team=np.array(["B", "B"], dtype=object),
        seg_possession=np.array([0, 0, 1], dtype=np.int64),
        seg_share=np.array([0.0, 1.0, 1.0]),
        seg_offense=np.array([[1, 2, 3, 4, 5], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5]], dtype=np.int64),
        seg_defense=np.array(
            [[10, 9, 8, 7, 6], [6, 7, 8, 9, 10], [6, 7, 8, 9, 10]], dtype=np.int64
        ),
    )
    ctx = build_fold_context(panel, FoldSpec(2021, (2019,), 2020, "tiny"))
    offset = np.zeros(int(ctx.y.size), dtype=np.float64)
    pred, _info = stint_predictions(ctx, offset, AblationConfig())
    assert np.all(np.isfinite(pred[ctx.eval_mask]))


def test_stint_arm_runs_on_synthetic_fold() -> None:
    panel, rows, params, prior_fit, fold, cfg, _examples = _fixture()
    provider = WalkSkillProvider(rows, params, selection_map=None)
    ctx = build_fold_context(panel, fold)
    cache = build_feature_cache(ctx, provider)
    offset = compute_prior_offset(ctx, cache, prior_fit)
    ablation_cfg = AblationConfig(impact=cfg, bootstrap_draws=200)
    pred, info = stint_predictions(ctx, offset, ablation_cfg)
    assert np.all(np.isfinite(pred[ctx.eval_mask]))
    assert info["stint_enabled"] is True
    assert info["n_directed_stint_observations"] > 0
