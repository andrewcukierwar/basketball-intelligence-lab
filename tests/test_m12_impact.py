"""Issue #548 daily impact fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation.eligibility import eastern_origin
from bil.features.box import Appearance
from bil.models.m12_impact import (
    CHANNEL_INDEX,
    DEFENSE_CHANNELS,
    HELD_BACK_CHANNELS,
    OFFENSE_CHANNELS,
    FoldSpec,
    ImpactConfig,
    ImpactRating,
    PriorExample,
    WalkSkillProvider,
    build_panel,
    build_prior_examples,
    centered_intercept,
    channel_inclusion_table,
    default_folds,
    evaluate_fold,
    extract_skill_features,
    fit_season_targets,
    fit_separate_priors,
    prior_feature_variance,
    prior_predict,
    recenter_effects,
    residual_posterior_variance,
    verdict_from_folds,
)
from bil.models.m12_luck import build_fractional_design
from bil.models.m12_skills import (
    ARM_ORDER,
    ArmState,
    ChannelState,
    PlayerDailyState,
    PlayerGame,
    PlayerZoneCounts,
    SkillsConfig,
    default_params,
)
from bil.models.spm import LinearPrior


def _arm(name: str, rate: float, sd: float = 0.05, fallback: bool = False) -> ArmState:
    return ArmState(name, rate, sd, max(0.0, rate - 0.08), rate + 0.08, 10.0, fallback)


def _fab_state(
    player_id: str,
    origin: date,
    *,
    rates: dict[str, float] | None = None,
    candidate_rates: dict[str, float] | None = None,
    sds: dict[str, float] | None = None,
    fallbacks: set[str] | None = None,
    prior_appearances: int = 10,
    last_team: str | None = "A",
    season: int = 2023,
) -> PlayerDailyState:
    rates = rates or {}
    candidate_rates = candidate_rates or {}
    sds = sds or {}
    fallbacks = fallbacks or set()
    from bil.models.m12_skills import CHANNELS

    channels = []
    for spec in CHANNELS:
        base = rates.get(spec.name, 0.5 if spec.kind == "fraction" else 5.0)
        cand = candidate_rates.get(spec.name, base)
        sd = sds.get(spec.name, 0.05 if spec.kind == "fraction" else 1.0)
        arms = []
        for arm_name in ARM_ORDER:
            rate = cand if arm_name == "candidate_decay_shrunk" else base
            arms.append(_arm(arm_name, rate, sd, spec.name in fallbacks))
        channels.append(
            ChannelState(
                channel=spec.name,
                kind=spec.kind,
                arms=tuple(arms),
                career_exposure_units=100.0,
                covered_games=5,
                league_rate=base,
            )
        )
    return PlayerDailyState(
        player_id=player_id,
        origin_date=origin,
        cutoff_utc=eastern_origin(origin),
        season_start_year=season,
        evidence_label="retrospective_proxy_development",
        time_basis="retrospective_date_proxy",
        in_prior_evidence_universe=prior_appearances > 0,
        prior_appearances=prior_appearances,
        channels_with_covered_history=17,
        last_prior_team_id=last_team,
        prior_team_ids=(last_team,) if last_team else (),
        days_since_last_appearance=3 if prior_appearances else None,
        absence_proxy="0_7_days" if prior_appearances else "no_prior_appearance",
        injury_return_status="unavailable_no_witnessed_injury_data",
        age_years_proxy=None,
        age_years_strict=None,
        age_status="missing_attribute",
        age_band_proxy="missing",
        role_change=None,
        team_id_query=None,
        team_change_since_last_prior=None,
        channels=tuple(channels),
    )


def test_default_solver_and_inclusion_table() -> None:
    cfg = ImpactConfig()
    assert cfg.offense_ridge == 4000.0
    assert cfg.defense_ridge == 8000.0
    assert set(HELD_BACK_CHANNELS) == {"ft_pct", "stl_per_36"}
    assert "ft_pct" not in OFFENSE_CHANNELS and "stl_per_36" not in DEFENSE_CHANNELS
    assert len(OFFENSE_CHANNELS) == 12
    assert DEFENSE_CHANNELS == ("dreb_per_36", "blk_per_36", "pf_per_36")
    table = {row["channel"]: row for row in channel_inclusion_table()}
    assert table["ft_pct"]["included"] is False
    assert table["stl_per_36"]["included"] is False
    assert table["fg3_pct"]["side"] == "offense"
    assert table["rim_pct"]["side"] == "offense"
    assert table["blk_per_36"]["side"] == "defense"
    assert len(table) == 17


def test_rating_identities_and_validation() -> None:
    base = dict(
        player_id="1",
        origin_date=date(2023, 10, 24),
        season_start_year=2023,
        team_id_at_origin="A",
        team_source="last_prior_appearance_team",
        off_per100=3.0,
        def_per100=2.0,
        net_per100=5.0,
        prior_off_per100=1.0,
        prior_def_per100=0.5,
        residual_off_per100=2.0,
        residual_def_per100=1.5,
        uncertainty_off_per100=1.0,
        uncertainty_def_per100=1.5,
        uncertainty_net_per100=float(np.sqrt(1.0 + 2.25)),
        scoring_intercept_per100=110.0,
        exposure_off_before_origin=100.0,
        exposure_def_before_origin=90.0,
        residual_exposure_off=50.0,
        residual_exposure_def=40.0,
        prior_appearances=10,
        fallback_status="supported",
        skills_fallback_any_included=False,
        in_prior_evidence_universe=True,
        appearing_on_origin_date=True,
        residual_fit_through="2023-04-01",
        arm_status="selected_post_cutoff",
    )
    rating = ImpactRating(**base)  # type: ignore[arg-type]
    assert rating.net_per100 == rating.off_per100 + rating.def_per100
    assert rating.off_per100 == rating.prior_off_per100 + rating.residual_off_per100
    with pytest.raises(ValueError, match="net must equal"):
        ImpactRating(**{**base, "net_per100": 5.5})  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="off must equal"):
        ImpactRating(**{**base, "residual_off_per100": 2.5})  # type: ignore[arg-type]


def test_recenter_weighted_zero_and_intercept_preservation() -> None:
    rng = np.random.default_rng(7)
    players = tuple(range(1, 21))
    off = rng.normal(0, 3, 20)
    dfn = rng.normal(0, 3, 20)
    w_off = rng.uniform(0, 100, 20)
    w_def = rng.uniform(0, 100, 20)
    w_off[0] = 0.0
    off_c, def_c, c_off, c_def = recenter_effects(off, dfn, w_off, w_def)
    assert float(np.sum(w_off * off_c) / np.sum(w_off)) == pytest.approx(0.0, abs=1e-12)
    assert float(np.sum(w_def * def_c) / np.sum(w_def)) == pytest.approx(0.0, abs=1e-12)
    assert c_off == pytest.approx(float(np.sum(w_off * off) / np.sum(w_off)))
    # Possession predictions invariant under centering + intercept adjustment.
    seg_poss = np.array([0, 1])
    shares = np.array([1.0, 1.0])
    seg_off = np.array([[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]])
    seg_def = np.array([[6, 7, 8, 9, 10], [1, 2, 3, 4, 5]])
    design = build_fractional_design(seg_poss, shares, seg_off, seg_def, players, 2)
    effects = np.concatenate([off, dfn])
    intercept = 111.0
    raw_pred = np.asarray(intercept + design[:, 1:] @ effects).ravel()
    centered_effects = np.concatenate([off_c, def_c])
    new_intercept = centered_intercept(intercept, c_off, c_def)
    centered_pred = np.asarray(new_intercept + design[:, 1:] @ centered_effects).ravel()
    assert centered_pred == pytest.approx(raw_pred, abs=1e-9)
    # Zero-weight side: constant stays zero.
    _, _, c0, _ = recenter_effects(off, dfn, np.zeros(20), w_def)
    assert c0 == 0.0


def test_prior_fit_excludes_held_back_channels() -> None:
    rng = np.random.default_rng(3)
    examples: list[PriorExample] = []
    for i in range(60):
        feats = np.full(17, np.nan)
        fg3 = rng.uniform(0.25, 0.45)
        blk = rng.uniform(0, 3)
        feats[CHANNEL_INDEX["fg3_pct"]] = fg3
        feats[CHANNEL_INDEX["blk_per_36"]] = blk
        feats[CHANNEL_INDEX["ft_pct"]] = rng.uniform(0.6, 0.9)
        feats[CHANNEL_INDEX["stl_per_36"]] = rng.uniform(0, 3)
        for name in OFFENSE_CHANNELS + DEFENSE_CHANNELS:
            if np.isnan(feats[CHANNEL_INDEX[name]]):
                feats[CHANNEL_INDEX[name]] = rng.uniform(0.3, 0.6)
        examples.append(
            PriorExample(
                player_id=i + 1,
                features=feats,
                target_off=30.0 * (fg3 - 0.35),
                target_def=2.0 * blk - 3.0,
                exposure_off=500.0,
                exposure_def=500.0,
                prior_appearances=10,
                season=2019,
            )
        )
    fit = fit_separate_priors(examples, ImpactConfig(prior_min_possessions=250))
    assert CHANNEL_INDEX["ft_pct"] not in fit.off_model.features
    assert CHANNEL_INDEX["stl_per_36"] not in fit.def_model.features
    values = np.vstack([e.features for e in examples[:5]]).copy()
    off1, def1 = prior_predict(fit, values)
    values[:, CHANNEL_INDEX["ft_pct"]] = 0.01
    values[:, CHANNEL_INDEX["stl_per_36"]] = 99.0
    off2, def2 = prior_predict(fit, values)
    assert off1 == pytest.approx(off2)
    assert def1 == pytest.approx(def2)
    # Low-exposure / cold examples are not training rows.
    assert fit.n_off == 60 and fit.n_def == 60


def test_prior_sd_propagation_and_residual_variance_hand_computed() -> None:
    model = LinearPrior(
        features=(CHANNEL_INDEX["fg3_pct"], CHANNEL_INDEX["blk_per_36"]),
        mean=np.array([0.35, 1.0]),
        scale=np.array([0.05, 0.5]),
        coefficients=np.array([2.0, -1.0]),
        intercept=0.0,
    )
    sds = np.full((1, 17), np.nan)
    sds[0, CHANNEL_INDEX["fg3_pct"]] = 0.02
    sds[0, CHANNEL_INDEX["blk_per_36"]] = 0.4
    mask = np.zeros(17, dtype=bool)
    mask[CHANNEL_INDEX["fg3_pct"]] = True  # blk unsupported -> excluded
    var = prior_feature_variance(model, sds, mask)
    # (2/0.05)^2 * 0.02^2 = 1600*0.0004 = 0.64
    assert var[0] == pytest.approx(0.64)
    mask[CHANNEL_INDEX["blk_per_36"]] = True
    var2 = prior_feature_variance(model, sds, mask)
    # + (-1/0.5)^2*0.4^2 = 4*0.16=0.64 -> total 1.28
    assert var2[0] == pytest.approx(1.28)
    assert residual_posterior_variance(np.array([100.0, 0.0]), 4000.0, 200.0) == pytest.approx(
        np.array([200.0 / 4100.0, 200.0 / 4000.0])
    )


def test_selection_cutoff_uses_candidate_before_cutoff() -> None:
    state_pre = _fab_state(
        "1",
        date(2022, 10, 18),
        rates={"fg3_pct": 0.90},
        candidate_rates={"fg3_pct": 0.30},
        season=2022,
    )
    selection = {"fg3_pct": "prior_season"}
    feats_pre = extract_skill_features(state_pre, selection_map=selection)
    assert feats_pre.rates[CHANNEL_INDEX["fg3_pct"]] == pytest.approx(0.30)
    assert feats_pre.arm_status == "candidate_provisional_pre_cutoff"
    state_post = _fab_state(
        "1",
        date(2023, 10, 24),
        rates={"fg3_pct": 0.90},
        candidate_rates={"fg3_pct": 0.30},
        season=2023,
    )
    feats_post = extract_skill_features(state_post, selection_map=selection)
    assert feats_post.rates[CHANNEL_INDEX["fg3_pct"]] == pytest.approx(0.90)
    assert feats_post.arm_status == "selected_post_cutoff"


def test_panel_exposure_before_is_strictly_earlier() -> None:
    panel = build_panel(
        player_ids=tuple(range(1, 21)),
        season=np.array([2020, 2020]),
        known_ord=np.array([date(2020, 10, 20).toordinal(), date(2020, 10, 27).toordinal()]),
        game_code=np.array([1, 2]),
        regular=np.array([True, True]),
        y_pp100=np.array([100.0, 110.0]),
        seg_possession=np.array([0, 1]),
        seg_share=np.array([1.0, 1.0]),
        seg_offense=np.array([[1, 2, 3, 4, 5], [1, 2, 3, 4, 5]]),
        seg_defense=np.array([[6, 7, 8, 9, 10], [6, 7, 8, 9, 10]]),
    )
    assert panel.exposure_before(1, date(2020, 10, 20).toordinal(), offense=True) == 0.0
    assert panel.exposure_before(1, date(2020, 10, 27).toordinal(), offense=True) == 1.0
    assert panel.exposure_before(6, date(2020, 10, 27).toordinal(), offense=False) == 1.0
    assert panel.exposure_before(999, date(2020, 10, 27).toordinal(), offense=True) == 0.0


def test_fold_spec_disjointness() -> None:
    with pytest.raises(ValueError, match="prior-fit seasons must end before"):
        FoldSpec(2023, (2021,), 2021, "bad")
    with pytest.raises(ValueError, match="must start before"):
        FoldSpec(2023, (2019,), 2023, "bad2")
    folds = default_folds()
    for fold in folds:
        assert max(fold.prior_seasons) < fold.residual_start_season < fold.eval_season
        assert fold.eval_season not in fold.prior_seasons
    assert folds[0].exploratory is True
    assert all(not f.exploratory for f in folds[1:])


# --- synthetic panel + player-game walk -------------------------------------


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
    team_of: Callable[[str, int], str] | None = None,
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
                fg3m = 2 + (pi % 5)  # player skill gradient
                team = team_of(pid, season) if team_of else "A"
                rows.append(
                    PlayerGame(
                        _app(
                            f"002{season % 100:02d}{week * 100 + pi + 1:04d}",
                            pid,
                            team,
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


def _panel(
    players: tuple[int, ...],
    *,
    extra_eval_player: int | None = None,
    seed: int = 11,
    future_season: bool = False,
):
    rng = np.random.default_rng(seed)
    true_off = {p: float((i % 7) - 3) for i, p in enumerate(players)}
    true_def = {p: float(((i * 2) % 5) - 2) for i, p in enumerate(players)}
    season_dates = {
        2019: [date(2019, 10, 22) + timedelta(days=14 * i) for i in range(6)],
        2020: [date(2020, 10, 22) + timedelta(days=14 * i) for i in range(6)],
        2021: [date(2021, 10, 22) + timedelta(days=14 * i) for i in range(6)],
    }
    if future_season:
        season_dates[2022] = [date(2022, 10, 22) + timedelta(days=14 * i) for i in range(3)]
    seasons: list[int] = []
    known: list[int] = []
    games: list[int] = []
    yy: list[float] = []
    seg_poss: list[int] = []
    seg_off: list[list[int]] = []
    seg_def: list[list[int]] = []
    poss_idx = 0
    game_seq = 0
    for season in sorted(season_dates):
        for day in season_dates[season]:
            game_seq += 1
            for _ in range(25):
                lineup = rng.choice(list(players), size=10, replace=False).tolist()
                if extra_eval_player is not None and season == 2021 and _ % 5 == 0:
                    lineup[0] = extra_eval_player
                off_ids = lineup[:5]
                def_ids = lineup[5:]
                yv = (
                    110.0
                    + sum(true_off.get(int(p), 0.0) for p in off_ids)
                    - sum(true_def.get(int(p), 0.0) for p in def_ids)
                    + float(rng.normal(0, 4))
                )
                seasons.append(season)
                known.append(day.toordinal())
                games.append(22000000 + season * 1000 + game_seq)
                yy.append(yv)
                seg_poss.append(poss_idx)
                seg_off.append([int(p) for p in off_ids])
                seg_def.append([int(p) for p in def_ids])
                poss_idx += 1
    all_players = tuple(
        sorted(set(players) | ({extra_eval_player} if extra_eval_player else set()))
    )
    panel = build_panel(
        player_ids=all_players,
        season=np.array(seasons, dtype=np.int64),
        known_ord=np.array(known, dtype=np.int64),
        game_code=np.array(games, dtype=np.int64),
        regular=np.ones(len(seasons), dtype=bool),
        y_pp100=np.array(yy, dtype=np.float64),
        seg_possession=np.array(seg_poss, dtype=np.int64),
        seg_share=np.ones(len(seg_poss), dtype=np.float64),
        seg_offense=np.array(seg_off, dtype=np.int64),
        seg_defense=np.array(seg_def, dtype=np.int64),
    )
    return panel


def _run_synthetic_walk(
    *,
    player_game_rows: list[PlayerGame] | None = None,
    future_season: bool = False,
    extra_eval_player: int | None = None,
):
    players = tuple(range(1, 21))
    # PlayerGames need seasons 2019/2020 history; 2021 appearances only via
    # the walk's own prior games if supplied by caller.
    if player_game_rows is None:
        player_game_rows = _player_games([str(p) for p in players], seasons=(2019, 2020))
    panel = _panel(players, extra_eval_player=extra_eval_player, future_season=future_season)
    cfg = ImpactConfig(
        offense_ridge=10.0,
        defense_ridge=10.0,
        prior_min_possessions=10,
        bootstrap_draws=200,
        bootstrap_seed=535,
    )
    targets = {2019: fit_season_targets(panel, 2019, cfg)}
    params = default_params(SkillsConfig())
    provider0 = WalkSkillProvider(player_game_rows, params, selection_map=None)
    examples = build_prior_examples(panel, provider0, targets, (2019,))
    prior_fit = fit_separate_priors(examples, cfg)
    fold = FoldSpec(2021, (2019,), 2020, "synthetic_2021")
    provider = WalkSkillProvider(player_game_rows, params, selection_map=None)
    result = evaluate_fold(panel, provider, prior_fit, fold, config=cfg)
    return result, panel, prior_fit


def test_synthetic_walk_identities_and_checkpoint_centering() -> None:
    result, _panel_obj, _fit = _run_synthetic_walk(extra_eval_player=21)
    assert result.ratings, "expected daily ratings"
    for rating in result.ratings:
        assert rating.net_per100 == pytest.approx(rating.off_per100 + rating.def_per100, abs=1e-9)
        assert rating.off_per100 == pytest.approx(
            rating.prior_off_per100 + rating.residual_off_per100, abs=1e-9
        )
        assert rating.def_per100 == pytest.approx(
            rating.prior_def_per100 + rating.residual_def_per100, abs=1e-9
        )
        assert rating.uncertainty_off_per100 >= 0
    # Checkpoint residual centering: exposure-weighted mean over train players is zero.
    for checkpoint in result.checkpoints:
        off_c = checkpoint.residual_off - checkpoint.c_resid_off
        def_c = checkpoint.residual_def - checkpoint.c_resid_def
        w_off = checkpoint.exposure_off
        w_def = checkpoint.exposure_def
        if w_off.sum() > 0:
            assert float(np.sum(w_off * off_c) / np.sum(w_off)) == pytest.approx(0.0, abs=1e-9)
        if w_def.sum() > 0:
            assert float(np.sum(w_def * def_c) / np.sum(w_def)) == pytest.approx(0.0, abs=1e-9)
        # Intercept preservation identity is in centered_intercept itself.
        assert checkpoint.intercept_combined_centered == pytest.approx(
            checkpoint.intercept_residual
            + 5 * (checkpoint.c_prior_off + checkpoint.c_resid_off)
            - 5 * (checkpoint.c_prior_def + checkpoint.c_resid_def),
            abs=1e-9,
        )
    # Metrics cover all three arms on identical eval possessions.
    assert result.metrics["n"] > 0
    assert set(result.metrics["arms"]) == {"combined", "prior_only", "on_court_only"}
    assert "combined_minus_prior_only" in result.contrasts
    assert "combined_minus_on_court_only" in result.contrasts


def test_cold_start_player_included_with_fallback() -> None:
    result, _panel_obj, _fit = _run_synthetic_walk(extra_eval_player=21)
    cold = [r for r in result.ratings if r.player_id == "21"]
    assert cold, "debut player 21 must appear in daily ratings on appearing dates"
    for rating in cold:
        assert rating.prior_appearances == 0
        assert rating.fallback_status == "cold_no_prior_appearance"
        assert np.isfinite(rating.off_per100) and np.isfinite(rating.def_per100)
    # On the first appearing date the checkpoint was trained strictly before
    # that date, so the debut player's residual exposure is exactly zero.
    first = cold[0]
    assert first.residual_exposure_off == 0.0
    assert first.residual_exposure_def == 0.0
    # Established players are supported (or no-residual at first checkpoint is
    # impossible because 2020 train precedes 2021 eval for the same players).
    established = [r for r in result.ratings if r.player_id == "1"]
    assert established and all(r.prior_appearances > 0 for r in established)


def test_future_mutation_invariance_through_walk() -> None:
    base, _p1, _f1 = _run_synthetic_walk()
    players = [str(p) for p in range(1, 21)]
    rows = _player_games(players, seasons=(2019, 2020))
    # Wild games strictly after every eval origin (2022 season): they must
    # not move any 2021 rating.  (Same-day/earlier games legitimately affect
    # later origins and are covered by the #546 walk tests.)
    future = _player_games(players, seasons=(2022,))
    wild: list[PlayerGame] = []
    for row in future:
        app = row.appearance
        wild_app = Appearance(
            game_id=app.game_id,
            player_id=app.player_id,
            team_id="ZZZ",
            opp_team_id=app.opp_team_id,
            season_type="regular",
            game_date=app.game_date,
            minutes_ms=app.minutes_ms,
            fgm=0,
            fga=1,
            fg3m=0,
            fg3a=1,
            ftm=0,
            fta=0,
            pts=0,
            oreb=0,
            dreb=0,
            ast=0,
            tov=9,
            stl=0,
            blk=0,
            pf=6,
        )
        wild.append(PlayerGame(wild_app, PlayerZoneCounts(rim_att=50, rim_made=0)))
    mutated_rows = rows + wild
    mutated, _p2, _f2 = _run_synthetic_walk(player_game_rows=mutated_rows, future_season=True)
    by_key_base = {(r.origin_date, r.player_id): r for r in base.ratings}
    by_key_mut = {(r.origin_date, r.player_id): r for r in mutated.ratings}
    assert set(by_key_base) == set(by_key_mut)
    for key in by_key_base:
        # Full dataclass equality: future/same-day mutations cannot move earlier states.
        assert by_key_mut[key] == by_key_base[key]
    assert mutated.metrics["arms"]["combined"]["mse"] == pytest.approx(
        base.metrics["arms"]["combined"]["mse"], abs=1e-9
    )


def test_deterministic_under_fixed_seed() -> None:
    first, _p1, _f1 = _run_synthetic_walk()
    second, _p2, _f2 = _run_synthetic_walk()
    assert first.ratings == second.ratings
    assert first.contrasts["combined_minus_prior_only"]["delta_mse"] == pytest.approx(
        second.contrasts["combined_minus_prior_only"]["delta_mse"], abs=1e-12
    )


def test_team_transition_preserves_evidence() -> None:
    players = [str(p) for p in range(1, 21)]
    # Same stats history, different team labels: team is never a filter.
    rows_a = _player_games(players, seasons=(2019, 2020))
    rows_b = _player_games(
        players, seasons=(2019, 2020), team_of=lambda pid, season: "B" if pid == "1" else "A"
    )
    params = default_params(SkillsConfig())
    prov_a = WalkSkillProvider(rows_a, params, selection_map=None)
    prov_b = WalkSkillProvider(rows_b, params, selection_map=None)
    origin = date(2021, 10, 22)
    fa = prov_a.features("1", origin)
    fb = prov_b.features("1", origin)
    assert fa.rates == fb.rates
    assert fa.prior_appearances == fb.prior_appearances
    assert fa.last_prior_team_id == "A"
    assert fb.last_prior_team_id == "B"
    # A traded player's pre-trade history still counts after a new-team game:
    # add one 2021 game for player 1 on team B before a later origin.
    rows_trade = list(rows_a)
    rows_trade.append(
        PlayerGame(
            _app("0022100999", "1", "B", date(2021, 10, 25), fg3m=4),
            PlayerZoneCounts(
                rim_att=10, mid_att=10, three_att=10, rim_made=5, mid_made=4, three_made=4
            ),
        )
    )
    prov_t = WalkSkillProvider(rows_trade, params, selection_map=None)
    after = prov_t.features("1", date(2021, 11, 1))
    assert after.prior_appearances == fa.prior_appearances + 1
    assert after.last_prior_team_id == "B"
    # fg3 candidate rate still reflects the full (pre-trade + trade) history.
    assert after.rates[CHANNEL_INDEX["fg3_pct"]] is not None


def test_verdict_from_folds_rule() -> None:
    def con(delta: float, lf: float) -> dict:
        return {"delta_mse": delta, "delta_level_free_mse": lf, "week_ci95": [0.0, 1.0]}

    good = {
        label: {
            "contrasts": {
                "combined_minus_prior_only": con(-1.0, -0.5),
                "combined_minus_on_court_only": con(-2.0, -1.0),
            }
        }
        for label in ("gold_2023_24", "gold_2024_25", "silver_2025_26")
    }
    assert verdict_from_folds(good)["verdict"].startswith("combined_improves")
    bad = dict(good)
    bad["silver_2025_26"] = {
        "contrasts": {
            "combined_minus_prior_only": con(1.0, -0.5),
            "combined_minus_on_court_only": con(-2.0, -1.0),
        }
    }
    assert verdict_from_folds(bad)["verdict"].startswith("combined_not_supported")


def test_cli_refuses_overwrite_and_inside_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bil.models.m12_impact import main

    existing = tmp_path / "rates.csv"
    existing.write_text("x")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        main(
            [
                "--data-root",
                str(tmp_path / "data"),
                "--split-root",
                str(tmp_path / "split"),
                "--output",
                str(tmp_path / "evidence.json"),
                "--ratings-output",
                str(existing),
            ]
        )
    # Inside-repo outputs are refused when cwd is a repo root.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
    monkeypatch.chdir(repo)
    with pytest.raises(ValueError, match="outside the repository"):
        main(
            [
                "--data-root",
                str(tmp_path / "data"),
                "--split-root",
                str(tmp_path / "split"),
                "--output",
                str(repo / "evidence.json"),
                "--ratings-output",
                str(tmp_path / "rates.csv"),
            ]
        )
