"""Issue #565 lineup-complementarity fixtures (synthetic, hand-computed)."""

from __future__ import annotations

import itertools
from datetime import date, timedelta

import numpy as np
import pytest

from bil.features.box import Appearance
from bil.models.m12_complementarity import (
    MAX_ABS_CORRECTION_PP100,
    TRAIT_CREATION,
    TRAIT_SPACING,
    TRAIT_USAGE_PRESSURE,
    ComplementarityModel,
    LineupTraits,
    PossessionPanel,
    TraitState,
    TraitTerm,
    _trait_verdict,
    apply_trait_term,
    audit_sparsity,
    canonical_pair_key,
    classify_slices,
    compute_possession_traits,
    fit_trait_term,
    lineup_key,
    lineup_traits_from_skills,
    main,
    paired_cluster_contrast,
    skill_rates_at,
    spacing_player,
    trait_correction,
    weighted_components,
)
from bil.models.m12_skills import (
    ChannelParams,
    PlayerGame,
    SkillsConfig,
    WalkEngine,
    default_params,
)

DAY = date(2020, 10, 20)


def skill(
    *,
    fg3_share: float | None = 0.4,
    fg3_pct: float | None = 0.35,
    ast: float | None = 4.0,
    fga: float | None = 10.0,
    dreb: float | None = 6.0,
    blk: float | None = 1.0,
    stl: float | None = 1.0,
) -> dict[str, float | None]:
    return {
        "fg3_share": fg3_share,
        "fg3_pct": fg3_pct,
        "ast_per_36": ast,
        "fga_per_36": fga,
        "dreb_per_36": dreb,
        "blk_per_36": blk,
        "stl_per_36": stl,
    }


def test_audit_hand_computed_single_game_share() -> None:
    a = ((1, 2, 3, 4, 5), (6, 7, 8, 9, 10))
    b = ((1, 2, 3, 4, 11), (6, 7, 8, 9, 12))
    records = [
        (a, "g1", 1.0),
        (a, "g1", 1.0),  # pair A: one game, weight 2
        (b, "g1", 2.0),
        (b, "g2", 1.0),  # pair B: two games, weight 3
        (canonical_pair_key(b[1], b[0]), "g1", 0.0),  # zero-weight: still g1 only for B
    ]
    out = audit_sparsity(records)
    assert out["total_weighted_exposure"] == pytest.approx(5.0)
    assert out["single_game_weighted_exposure"] == pytest.approx(2.0)
    assert out["share_single_game_weighted_exposure"] == pytest.approx(0.4)
    assert out["n_pairs"] == 2
    assert out["n_single_game_pairs"] == 1
    assert out["n_games"] == 2
    # Swapping home/away orientation must not split the pair.
    swapped = audit_sparsity([(a, "g1", 1.0), ((a[1], a[0]), "g2", 1.0)])
    assert swapped["n_pairs"] == 1
    assert swapped["share_single_game_weighted_exposure"] == pytest.approx(0.0)
    with pytest.raises(ValueError):
        audit_sparsity([(a, "g1", -1.0)])


def test_lineup_key_order_invariant_and_validates() -> None:
    assert lineup_key([5, 1, 3, 2, 4]) == (1, 2, 3, 4, 5)
    with pytest.raises(ValueError):
        lineup_key([1, 2, 3, 4])
    with pytest.raises(ValueError):
        lineup_key([1, 1, 2, 3, 4])


def test_spacing_and_protection_player_formulas() -> None:
    assert spacing_player(skill()) == pytest.approx(0.4 * 0.35)
    assert spacing_player(skill(fg3_pct=None)) is None
    traits = lineup_traits_from_skills([skill(dreb=5.0, blk=2.0)] * 5)
    assert traits.rim_protection == pytest.approx(5.0 + 2.0 * 2.0)
    assert traits.spacing == pytest.approx(0.14)


def test_lineup_traits_permutation_invariant() -> None:
    players = [
        skill(ast=2.0, fga=20.0, fg3_share=0.5, fg3_pct=0.4),
        skill(ast=6.0, fga=5.0, fg3_share=0.2, fg3_pct=0.3),
        skill(ast=4.0, fga=10.0, dreb=None),
        skill(ast=8.0, fga=15.0, blk=3.0, stl=2.0),
        skill(ast=None, fga=8.0, fg3_share=None),
    ]
    base = lineup_traits_from_skills(players)
    for perm in itertools.permutations(range(5)):
        shuffled = [players[i] for i in perm]
        assert lineup_traits_from_skills(shuffled) == base
    # Hand check: creation mean over 4 known = (2+6+4+8)/4.
    assert base.creation_mean == pytest.approx(5.0)
    assert base.known_creation == 4
    assert base.known_spacing == 4  # player 5 missing fg3_share
    # HHI over known fga [20,5,10,15,8], sum 58.
    assert base.usage_sum_fga == pytest.approx(58.0)
    assert base.usage_hhi == pytest.approx(sum((v / 58.0) ** 2 for v in [20, 5, 10, 15, 8]))


def test_missing_and_few_known_players_unavailable() -> None:
    players = [
        skill(),
        skill(),
        skill(ast=None, fga=None),
        skill(ast=None, fga=None),
        skill(ast=None, fga=None),
    ]
    traits = lineup_traits_from_skills(players)
    assert traits.creation_mean is None  # only 2 known (<3)
    assert traits.usage_hhi is None
    # Zero-fallback downstream: absent traits correct by exactly 0.
    state = TraitState(offense=traits, defense=LineupTraits())
    model = ComplementarityModel(
        terms=(
            TraitTerm(name=TRAIT_CREATION, coefficient=5.0, raw_mean=1.0, raw_sd=1.0),
            TraitTerm(name=TRAIT_SPACING, coefficient=5.0, raw_mean=0.0, raw_sd=1.0),
        )
    )
    assert trait_correction(state, model) == 0.0
    assert trait_correction(None, model) == 0.0
    assert trait_correction(state, None) == 0.0
    assert trait_correction(state, ComplementarityModel()) == 0.0


def test_weighted_components_order_invariant_and_availability() -> None:
    t1 = LineupTraits(spacing=0.10, creation_mean=4.0)
    t2 = LineupTraits(spacing=0.20)
    t3 = LineupTraits(spacing=None, creation_mean=8.0)
    out = weighted_components([t1, t2, t3], [0.5, 0.25, 0.25])
    # spacing: available weight 0.75 -> (0.5*0.10+0.25*0.20)/0.75
    assert out["spacing"] == pytest.approx(0.10 / 0.75)
    # creation: t2 missing, available weight 0.75 -> (0.5*4+0.25*8)/0.75
    assert out["creation_mean"] == pytest.approx(4.0 / 0.75)
    shuffled = weighted_components([t3, t1, t2], [0.25, 0.5, 0.25])
    assert shuffled == out
    # Available weight below 0.5 -> unavailable.
    sparse = weighted_components([t1, LineupTraits()], [0.4, 0.6])
    assert sparse["spacing"] is None


def test_nonfinite_skill_values_are_missing() -> None:
    nan = float("nan")
    inf = float("inf")
    players = [
        skill(ast=nan, fg3_share=inf),
        skill(ast=2.0),
        skill(ast=4.0),
        skill(ast=6.0),
        skill(ast=inf),
    ]
    traits = lineup_traits_from_skills(players)
    assert traits.known_creation == 3  # NaN and inf counts excluded, not propagated
    assert traits.creation_mean == pytest.approx(4.0)
    assert traits.known_spacing == 4
    assert traits.spacing is not None and np.isfinite(traits.spacing)


def test_trait_correction_spacing_form_and_clip() -> None:
    own = LineupTraits(spacing=0.20)
    opp = LineupTraits(rim_protection=8.0)
    # z_spacing = (0.20-0.10)/0.05 = 2; z_prot = (8-10)/2 = -1 -> raw 3.
    term = TraitTerm(
        name=TRAIT_SPACING,
        coefficient=1.0,
        spacing_mean=0.10,
        spacing_sd=0.05,
        protection_mean=10.0,
        protection_sd=2.0,
        raw_mean=0.0,
        raw_sd=1.0,
    )
    model = ComplementarityModel(terms=(term,))
    assert trait_correction(TraitState(own, opp), model) == pytest.approx(2.0)  # 3 clipped
    small = TraitTerm(
        name=TRAIT_SPACING,
        coefficient=0.1,
        spacing_mean=0.10,
        spacing_sd=0.05,
        protection_mean=10.0,
        protection_sd=2.0,
        raw_mean=0.0,
        raw_sd=1.0,
    )
    assert trait_correction(TraitState(own, opp), ComplementarityModel((small,))) == pytest.approx(
        0.3
    )
    # Clip bound is the frozen constant.
    assert MAX_ABS_CORRECTION_PP100 == 2.0
    big = TraitTerm(name=TRAIT_USAGE_PRESSURE, coefficient=100.0, raw_mean=0.0, raw_sd=0.01)
    state = TraitState(LineupTraits(usage_hhi=0.5), LineupTraits(pressure=2.0))
    assert trait_correction(state, ComplementarityModel((big,))) == pytest.approx(2.0)


def test_fit_trait_term_shrinkage_and_unsupported_zero() -> None:
    rng = np.random.default_rng(3)
    x = rng.normal(0.0, 1.0, 2000)
    resid = 2.0 * x + rng.normal(0.0, 1.0, 2000)
    fit = fit_trait_term(TRAIT_CREATION, x, resid, ridge=10_000.0, min_available=100)
    # OLS slope ~2 on standardised x; ridge 10000 vs sum z^2 ~2000 -> shrunk to ~1/3.
    assert 0.3 < fit.term.coefficient < 0.9
    assert fit.reason == "supported"
    corr, _clipped = apply_trait_term(fit.term, x[:5])
    assert np.all(np.abs(corr) <= MAX_ABS_CORRECTION_PP100 + 1e-12)
    # Coverage gate: half unavailable -> coefficient exactly 0.
    x_sparse = x.copy()
    x_sparse[:1500] = np.nan
    bad = fit_trait_term(TRAIT_CREATION, x_sparse, resid, min_available=100)
    assert bad.term.coefficient == 0.0
    assert bad.reason == "unsupported_coverage_below_threshold"
    corr0, clip0 = apply_trait_term(bad.term, x[:3])
    assert np.all(corr0 == 0.0) and not clip0.any()
    # Degenerate training SD -> exactly 0.
    flat = fit_trait_term(TRAIT_CREATION, np.ones(2000), resid, min_available=100)
    assert flat.term.coefficient == 0.0


def test_unseen_slice_logic() -> None:
    dom_off = np.array([10, 11, 12, 10])
    dom_pair = np.array([20, 21, 22, 21])
    masks = classify_slices(dom_off, dom_pair, {10}, {20, 21})
    assert masks["unseen_offense_lineup"].tolist() == [False, True, True, False]
    assert masks["repeat_offense_lineup"].tolist() == [True, False, False, True]
    assert masks["unseen_pair_diagnostic"].tolist() == [False, False, True, False]


def test_paired_cluster_contrast_point_matches_metrics() -> None:
    rng = np.random.default_rng(11)
    y = rng.normal(100.0, 20.0, 120)
    cand = y + rng.normal(0.0, 5.0, 120)
    ctrl = y + rng.normal(0.0, 10.0, 120)
    games = np.repeat(np.arange(12), 10)
    weeks = np.repeat(np.arange(6), 20)
    out = paired_cluster_contrast(y, cand, ctrl, games, weeks, draws=200, seed=535)
    expect_mse = float(np.mean((cand - y) ** 2) - np.mean((ctrl - y) ** 2))
    assert out["delta_mse"] == pytest.approx(expect_mse)
    assert out["game_ci95"] is not None and out["game_ci95"][0] < out["game_ci95"][1]
    assert out["week_ci95_sensitivity"] is not None
    empty = paired_cluster_contrast(
        np.array([]), np.array([]), np.array([]), np.array([], dtype=int), np.array([], dtype=int)
    )
    assert empty["n"] == 0


def test_trait_correction_nan_bounds_and_invalid_max_abs() -> None:
    nan = float("nan")
    inf = float("inf")
    populated = TraitState(
        LineupTraits(spacing=0.2, creation_mean=5.0, usage_hhi=0.4),
        LineupTraits(rim_protection=8.0, pressure=1.5),
    )
    # Zero coefficient on a fully populated state -> exactly 0.0.
    zero_model = ComplementarityModel(
        terms=(TraitTerm(name=TRAIT_CREATION, coefficient=0.0, raw_mean=1.0, raw_sd=1.0),)
    )
    assert trait_correction(populated, zero_model) == 0.0
    # NaN trait input -> exactly 0.0 (never NaN out of the bound).
    nan_state = TraitState(
        LineupTraits(spacing=nan, creation_mean=nan, usage_hhi=inf),
        LineupTraits(rim_protection=nan, pressure=nan),
    )
    model = ComplementarityModel(
        terms=(
            TraitTerm(
                name=TRAIT_SPACING,
                coefficient=1.0,
                spacing_mean=0.1,
                spacing_sd=0.05,
                protection_mean=10.0,
                protection_sd=2.0,
                raw_mean=0.0,
                raw_sd=1.0,
            ),
            TraitTerm(name=TRAIT_CREATION, coefficient=2.0, raw_mean=0.0, raw_sd=1.0),
            TraitTerm(name=TRAIT_USAGE_PRESSURE, coefficient=2.0, raw_mean=0.0, raw_sd=1.0),
        )
    )
    assert trait_correction(nan_state, model) == 0.0
    # Non-finite coefficient / standardisation are skipped.
    bad_terms = ComplementarityModel(
        terms=(
            TraitTerm(name=TRAIT_CREATION, coefficient=nan, raw_mean=0.0, raw_sd=1.0),
            TraitTerm(name=TRAIT_USAGE_PRESSURE, coefficient=1.0, raw_mean=nan, raw_sd=1.0),
            TraitTerm(name=TRAIT_SPACING, coefficient=1.0, raw_sd=inf),
        )
    )
    assert trait_correction(populated, bad_terms) == 0.0
    # raw_sd <= 0 -> skipped.
    degenerate = ComplementarityModel(
        terms=(TraitTerm(name=TRAIT_CREATION, coefficient=5.0, raw_mean=0.0, raw_sd=0.0),)
    )
    assert trait_correction(populated, degenerate) == 0.0
    # Negative clip bound.
    neg = ComplementarityModel(
        terms=(TraitTerm(name=TRAIT_CREATION, coefficient=-100.0, raw_mean=0.0, raw_sd=0.01),)
    )
    assert trait_correction(populated, neg) == pytest.approx(-2.0)
    # Invalid bound rejected even on the zero-fallback path.
    for bad_bound in (-1.0, nan, inf):
        with pytest.raises(ValueError, match="max_abs"):
            trait_correction(None, None, max_abs=bad_bound)


def test_paired_single_cluster_ci_is_none() -> None:
    y = np.array([100.0, 110.0, 90.0, 105.0])
    cand = y + 1.0
    ctrl = y + 3.0
    out = paired_cluster_contrast(
        y, cand, ctrl, np.array([7, 7, 7, 7]), np.array([3, 3, 3, 3]), draws=50, seed=535
    )
    assert out["delta_mse"] is not None and out["game_ci95"] is None
    assert out["week_ci95_sensitivity"] is None
    assert out["games"] == 1 and out["weeks"] == 1


def _synthetic_panel(
    *,
    seg_possession: np.ndarray,
    seasons: np.ndarray,
    known_ords: np.ndarray,
) -> PossessionPanel:
    n_poss = int(len(known_ords))
    n_seg = int(len(seg_possession))
    return PossessionPanel(
        season=seasons.astype(np.int64),
        known_ord=known_ords.astype(np.int64),
        is_playoff=np.zeros(n_poss, dtype=bool),
        week_ord=known_ords.astype(np.int64),
        game_code=np.arange(n_poss, dtype=np.int64),
        y_pp100=np.full(n_poss, 100.0),
        seg_possession=seg_possession.astype(np.int64),
        seg_share=np.full(n_seg, 1.0),
        seg_offense=np.tile(np.arange(1, 6, dtype=np.int32), (n_seg, 1)),
        seg_defense=np.tile(np.arange(6, 11, dtype=np.int32), (n_seg, 1)),
        player_ids=tuple(range(1, 11)),
    )


def test_compute_traits_rejects_malformed_panels() -> None:
    params = default_params(SkillsConfig())
    day_ord = DAY.toordinal()
    shuffled = _synthetic_panel(
        seg_possession=np.array([1, 0]),
        seasons=np.array([2023, 2023]),
        known_ords=np.array([day_ord, day_ord]),
    )
    with pytest.raises(ValueError, match="non-decreasing"):
        compute_possession_traits(shuffled, [], params)
    mixed_season = _synthetic_panel(
        seg_possession=np.array([0, 1]),
        seasons=np.array([2023, 2024]),
        known_ords=np.array([day_ord, day_ord]),
    )
    with pytest.raises(ValueError, match="exactly one season"):
        compute_possession_traits(mixed_season, [], params)


def _verdict_gold() -> dict[str, object]:
    return {
        "all_regular": {
            "delta_mse": -1.0,
            "game_ci95": [-2.0, -0.1],
            "delta_level_free_mse_point_diagnostic": -0.5,
        },
        "unseen_offense_lineup": {"delta_mse": -1.2},
        "repeat_offense_lineup": {"delta_mse": -0.5},
    }


def _verdict_folds(
    name: str,
    *,
    silver_delta: float,
    silver_ci: list[float],
    corrs: dict[int, float],
) -> dict[str, object]:
    folds: dict[str, object] = {}
    gold_cis = {2023: [-3.8, -2.15], 2024: [-1.23, 0.27]}
    for year in (2023, 2024, 2025):
        if year == 2025:
            delta, ci = silver_delta, silver_ci
        else:
            delta, ci = -1.0, gold_cis[year]
        folds[str(year)] = {
            "traits": {
                name: {
                    "slices": {
                        "all_regular": {
                            "n": 100,
                            "delta_mse": delta,
                            "game_ci95": ci,
                            "week_ci95_sensitivity": ci,
                        },
                        "unseen_offense_lineup": {"delta_mse": delta},
                    },
                    "eval_correction": {"corr_with_additive_pred_eval_diagnostic": corrs[year]},
                }
            }
        }
    return folds


def test_trait_verdict_branches_distinguish_traits() -> None:
    gold = _verdict_gold()
    # Silver-reversal branch: frozen Gold boolean stays True, carry-forward blocks.
    usage_folds = _verdict_folds(
        TRAIT_USAGE_PRESSURE,
        silver_delta=1.632,
        silver_ci=[0.867, 2.388],
        corrs={2023: 0.019, 2024: 0.135, 2025: 0.195},
    )
    usage = _trait_verdict(TRAIT_USAGE_PRESSURE, gold, usage_folds)
    assert usage["supported_descriptive"] is True
    assert usage["verdict"] == "supported_descriptive_gold_only"
    assert usage["season_stability_descriptive"]["silver_harmful_reversal_descriptive"] is True
    assert usage["carry_forward_recommendation"] == "do_not_carry_forward_without_new_frozen_test"
    assert usage["season_stability_descriptive"]["gold_folds_with_game_ci_crossing_zero"] == [2024]
    assert usage["form_and_strength_caveat"]["uncentred_raw_product"] is True
    assert usage["form_and_strength_caveat"]["main_effect_strength_correlated"] is False
    # High-correlation caveat branch.
    creation_folds = _verdict_folds(
        TRAIT_CREATION,
        silver_delta=-1.574,
        silver_ci=[-2.521, -0.649],
        corrs={2023: 0.381, 2024: 0.350, 2025: 0.261},
    )
    creation = _trait_verdict(TRAIT_CREATION, gold, creation_folds)
    assert creation["supported_descriptive"] is True
    assert creation["season_stability_descriptive"]["silver_harmful_reversal_descriptive"] is False
    assert creation["carry_forward_recommendation"] == "descriptive_gold_support_retrospective_only"
    caveat = creation["form_and_strength_caveat"]
    assert caveat["main_effect_strength_correlated"] is True
    assert caveat["pure_interaction_attribution"] == "unestablished_strength_correlated"
    assert caveat["max_abs_corr_gold_folds"] == pytest.approx(0.381)
    # Clean centred branch.
    spacing_folds = _verdict_folds(
        TRAIT_SPACING,
        silver_delta=-0.477,
        silver_ci=[-1.014, 0.069],
        corrs={2023: 0.094, 2024: 0.085, 2025: 0.123},
    )
    spacing = _trait_verdict(TRAIT_SPACING, gold, spacing_folds)
    assert spacing["supported_descriptive"] is True
    scaveat = spacing["form_and_strength_caveat"]
    assert scaveat["uncentred_raw_product"] is False
    assert scaveat["main_effect_strength_correlated"] is False
    assert scaveat["pure_interaction_attribution"] == "centred_difference_form"
    # Machine-readable notes/fields must differ where diagnostics differ.
    notes = {str(usage["note"]), str(creation["note"]), str(spacing["note"])}
    assert len(notes) == 3
    for verdict in (usage, creation, spacing):
        assert verdict["trait"] in str(verdict["note"])
        assert verdict["carry_forward_recommendation"] in str(verdict["note"])


def test_cli_main_refuses_overwrite(tmp_path) -> None:  # type: ignore[no-untyped-def]
    existing = tmp_path / "evidence.json"
    payload = b'{"keep": true}\n'
    existing.write_bytes(payload)
    with pytest.raises(FileExistsError):
        main(
            [
                "--data-root",
                str(tmp_path),
                "--split-root",
                str(tmp_path),
                "--output",
                str(existing),
            ]
        )
    assert existing.read_bytes() == payload


def _app(game_id: str, player: str, team: str, day: date, **kw: object) -> Appearance:
    minutes = float(kw.get("minutes", 30.0))
    fgm = int(kw.get("fgm", 8))  # type: ignore[arg-type]
    fga = int(kw.get("fga", 16))  # type: ignore[arg-type]
    fg3m = int(kw.get("fg3m", 3))  # type: ignore[arg-type]
    fg3a = int(kw.get("fg3a", 8))  # type: ignore[arg-type]
    ftm = int(kw.get("ftm", 2))  # type: ignore[arg-type]
    fta = int(kw.get("fta", 2))  # type: ignore[arg-type]
    return Appearance(
        game_id=game_id,
        player_id=player,
        team_id=team,
        opp_team_id="OPP",
        season_type="regular",
        game_date=day,
        minutes_ms=round(minutes * 60_000),
        fgm=fgm,
        fga=fga,
        fg3m=fg3m,
        fg3a=fg3a,
        ftm=ftm,
        fta=fta,
        pts=2 * fgm + fg3m + ftm,
        oreb=int(kw.get("oreb", 1)),  # type: ignore[arg-type]
        dreb=int(kw.get("dreb", 5)),  # type: ignore[arg-type]
        ast=int(kw.get("ast", 4)),  # type: ignore[arg-type]
        tov=int(kw.get("tov", 1)),  # type: ignore[arg-type]
        stl=int(kw.get("stl", 1)),  # type: ignore[arg-type]
        blk=int(kw.get("blk", 1)),  # type: ignore[arg-type]
        pf=int(kw.get("pf", 2)),  # type: ignore[arg-type]
    )


def _game(game_id: str, player: str, team: str, day: date, **kw: object) -> PlayerGame:
    return PlayerGame(_app(game_id, player, team, day, **kw))


def test_strictly_earlier_snapshot_future_mutation_invariance() -> None:
    params = default_params(SkillsConfig())
    # Player 101 plays on DAY and DAY+7; league filler 202 provides a prior.
    rows = [
        _game("0022000001", "101", "A", DAY),
        _game("0022000101", "202", "B", DAY),
        _game("0022000002", "101", "A", DAY + timedelta(days=7), fgm=0, fg3m=0, ast=0),
    ]
    origin = DAY + timedelta(days=7)  # the DAY+7 game itself is same-day: excluded
    eng1 = WalkEngine(rows)
    before = skill_rates_at(eng1, origin, 2020, params, [101, 202])
    # Mutating/adding a future game (after origin) cannot change the origin state.
    mutated = rows + [
        _game(
            "0022000003",
            "101",
            "A",
            DAY + timedelta(days=30),
            fgm=20,
            fga=20,
            fg3m=10,
            fg3a=10,
            ast=20,
        )
    ]
    eng2 = WalkEngine(mutated)
    after = skill_rates_at(eng2, origin, 2020, params, [101, 202])
    assert before == after
    # Same-day exclusion: at DAY, no strictly-earlier game exists -> fallback None rates.
    eng3 = WalkEngine(rows)
    at_day = skill_rates_at(eng3, DAY, 2020, params, [101])
    assert at_day[101]["ast_per_36"] is None
    assert before[101]["ast_per_36"] is not None
    # A debut player with no history at all snapshots as missing, never zero.
    eng4 = WalkEngine(rows)
    debut = skill_rates_at(eng4, origin, 2020, params, [999])
    assert all(v is None for v in debut[999].values())


def test_channel_params_smoke() -> None:
    params = default_params(SkillsConfig())
    assert set(SKILL_CHANNELS_FOR_TEST) == {
        "fg3_share",
        "fg3_pct",
        "ast_per_36",
        "fga_per_36",
        "dreb_per_36",
        "blk_per_36",
        "stl_per_36",
    }
    assert isinstance(params["ast_per_36"], ChannelParams)


SKILL_CHANNELS_FOR_TEST = (
    "fg3_share",
    "fg3_pct",
    "ast_per_36",
    "fga_per_36",
    "dreb_per_36",
    "blk_per_36",
    "stl_per_36",
)
