"""Synthetic tests for bil.models.m12_impact_v2 (#684). No data reads."""

from __future__ import annotations

import hashlib
import json
from datetime import date

import numpy as np
import pytest

from bil.models.m12_impact import (
    CHANNEL_INDEX,
    CHANNEL_NAMES,
    INCLUDED_CHANNELS,
    FoldSpec,
    ImpactConfig,
    PossessionPanel,
    PriorExample,
    SkillFeatures,
    _rating_row,
    build_panel,
    evaluate_fold,
    fit_separate_priors,
)
from bil.models.m12_impact_v2 import (
    AGE_COLUMN_INDICES,
    RATING_FIELDNAMES,
    ArmConfig,
    DictFeatureSource,
    ExampleV2,
    FeatureRow,
    ProviderFeatureSource,
    V1PriorAdapter,
    build_final_config,
    build_fold_data_v2,
    evaluate_fold_v2,
    fit_priors_v2,
    verify_config_gate,
)
from bil.models.m12_v2_features import V2_COLUMNS
from bil.models.m12_v2_panel import PanelV2

PLAYERS = list(range(100, 120))
OPENINGS = {2019: date(2019, 10, 22), 2020: date(2020, 12, 22), 2021: date(2021, 10, 19)}


def _synthetic_panel() -> tuple[PossessionPanel, PanelV2]:
    rng = np.random.default_rng(684)
    seasons: list[int] = []
    known: list[int] = []
    games: list[int] = []
    y: list[float] = []
    seg_poss: list[int] = []
    seg_share: list[float] = []
    seg_off: list[list[int]] = []
    seg_def: list[list[int]] = []
    poss_index = 0
    game_code = 1000
    for season in (2019, 2020, 2021, 2022):
        opening = OPENINGS.get(season, date(season, 10, 19))
        for week in range(8):
            day_ord = opening.toordinal() + week * 7
            for _ in range(6):
                off = rng.choice(PLAYERS, size=5, replace=False).tolist()
                dfn = rng.choice(
                    [p for p in PLAYERS if p not in off], size=5, replace=False
                ).tolist()
                eff_off = sum((p % 7) - 3 for p in off) * 0.7
                eff_def = sum((p % 5) - 2 for p in dfn) * 0.5
                seasons.append(season)
                known.append(day_ord)
                games.append(game_code)
                y.append(100.0 + eff_off - eff_def + float(rng.normal(0, 8)))
                seg_poss.append(poss_index)
                seg_share.append(1.0)
                seg_off.append([int(p) for p in off])
                seg_def.append([int(p) for p in dfn])
                poss_index += 1
            game_code += 1
    n = len(seasons)
    rng_ctx = np.random.default_rng(7)
    context = np.zeros((n, 8), dtype=np.float64)
    designated = rng_ctx.choice(np.array([-1.0, 1.0]), size=n)
    context[:, 0] = designated
    context[:, 1] = np.clip(rng_ctx.normal(size=n), -20.0, 20.0)
    context[:, 2:] = (rng_ctx.random(size=(n, 6)) > 0.3).astype(np.float64)
    base = build_panel(
        player_ids=PLAYERS,
        season=np.asarray(seasons, dtype=np.int64),
        known_ord=np.asarray(known, dtype=np.int64),
        game_code=np.asarray(games, dtype=np.int64),
        regular=np.ones(n, dtype=bool),
        y_pp100=np.asarray(y, dtype=np.float64),
        offense_team=np.full(n, "AAA", dtype=object),
        defense_team=np.full(n, "BBB", dtype=object),
        seg_possession=np.asarray(seg_poss, dtype=np.int64),
        seg_share=np.asarray(seg_share, dtype=np.float64),
        seg_offense=np.asarray(seg_off, dtype=np.int64),
        seg_defense=np.asarray(seg_def, dtype=np.int64),
    )
    panel_v2 = PanelV2(
        base=base,
        possession_seq=np.arange(n, dtype=np.int64),
        stream_revision=np.zeros(n, dtype=np.int64),
        game_id=np.asarray([str(g) for g in games], dtype=object),
        stratum_code=np.zeros(n, dtype=np.int64),
        context=context,
        offense_home_designated=designated,
        neutral_unknown=np.ones(n, dtype=bool),
        y_luck_pp100=np.asarray(y, dtype=np.float64) * 0.99,
    )
    return base, panel_v2


class FakeProvider:
    """Stateless deterministic SkillFeatures provider (any access order)."""

    def features(self, player_id: str, origin: date) -> SkillFeatures:
        pid = int(player_id)
        rates: list[float | None] = []
        sds: list[float | None] = []
        fallbacks: list[bool] = []
        for ch in range(len(CHANNEL_NAMES)):
            if ch == 3 and pid % 5 == 0:
                rates.append(None)
                sds.append(None)
            else:
                rates.append(0.05 + ((pid * 7 + ch * 3) % 11) * 0.013)
                sds.append(0.02 + ((pid + ch) % 5) * 0.004)
            fallbacks.append(pid % 4 == 0 and ch % 3 == 0)
        if pid >= 118:
            prior_app = 0
        else:
            prior_app = 2 + (pid % 9)
        return SkillFeatures(
            player_id=str(pid),
            origin=origin,
            season=origin.year if origin.month >= 7 else origin.year - 1,
            rates=tuple(rates),
            sds=tuple(sds),
            fallbacks=tuple(fallbacks),
            league_rates=tuple(0.1 for _ in CHANNEL_NAMES),
            covered_games=tuple(10 for _ in CHANNEL_NAMES),
            prior_appearances=prior_app,
            last_prior_team_id="AAA" if pid % 3 == 0 else None,
            in_prior_evidence_universe=True,
            arm_status="candidate_provisional_pre_cutoff",
        )

    def universe(self, origin: date) -> list[str]:
        return [str(p) for p in PLAYERS]

    def evict_before(self, origin: date) -> None:
        return None


def _prior_fit() -> object:
    provider = FakeProvider()
    origin = OPENINGS[2019]
    examples: list[PriorExample] = []
    for pid in PLAYERS:
        feats = provider.features(str(pid), origin)
        row = np.array([np.nan if v is None else float(v) for v in feats.rates], dtype=np.float64)
        examples.append(
            PriorExample(
                player_id=int(pid),
                features=row,
                target_off=float((pid % 7) - 3),
                target_def=float((pid % 5) - 2),
                exposure_off=400.0,
                exposure_def=400.0,
                prior_appearances=int(feats.prior_appearances),
                season=2019,
            )
        )
    return fit_separate_priors(examples, ImpactConfig())


def test_walker_equals_v1_evaluate_fold() -> None:
    base, panel_v2 = _synthetic_panel()
    prior_fit = _prior_fit()
    fold_spec = FoldSpec(2021, (2019,), 2020, "synthetic_v1_fold")
    cfg = ImpactConfig(bootstrap_draws=10, bootstrap_seed=535)
    v1_result = evaluate_fold(base, FakeProvider(), prior_fit, fold_spec, config=cfg)  # type: ignore[arg-type]
    fold = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    arm = ArmConfig(
        "test_v1",
        learner="v1",
        prior_seasons=(2019,),
        fallback_channels=tuple(CHANNEL_INDEX[n] for n in INCLUDED_CHANNELS),
    )
    result = evaluate_fold_v2(
        fold,
        ProviderFeatureSource(FakeProvider()),
        V1PriorAdapter(prior_fit),
        arm,
        emit_ratings=True,  # type: ignore[arg-type]
    )
    assert np.allclose(result.pred_combined, v1_result.eval_pred_combined, rtol=1e-7, atol=1e-6)
    assert np.allclose(result.pred_prior_only, v1_result.eval_pred_prior_only, rtol=1e-7, atol=1e-6)
    v1_ratings = {(r.origin_date, r.player_id): r for r in v1_result.ratings}
    assert len(result.ratings) == len(v1_ratings)
    for rating in result.ratings:
        ref = v1_ratings[(rating.origin_date, rating.player_id)]
        assert rating.off_per100 == pytest.approx(ref.off_per100, abs=1e-6)
        assert rating.def_per100 == pytest.approx(ref.def_per100, abs=1e-6)
        assert rating.net_per100 == pytest.approx(ref.net_per100, abs=1e-6)
        assert rating.scoring_intercept_per100 == pytest.approx(
            ref.scoring_intercept_per100, abs=1e-6
        )
        assert rating.prior_off_per100 == pytest.approx(ref.prior_off_per100, abs=1e-6)
        assert rating.residual_def_per100 == pytest.approx(ref.residual_def_per100, abs=1e-6)


def _dict_source(panel_v2: PanelV2, provider: FakeProvider) -> DictFeatureSource:
    base = panel_v2.base
    rows: dict[tuple[int, int], FeatureRow] = {}
    universes: dict[int, list[int]] = {}
    for day_ord in sorted({int(d) for d in base.known_ord.tolist()}):
        day = date.fromordinal(day_ord)
        pids = {int(p) for p in provider.universe(day)} | set(PLAYERS)
        universes[day_ord] = [int(p) for p in provider.universe(day)]
        for pid in sorted(pids):
            feats = provider.features(str(pid), day)
            values = np.zeros(len(V2_COLUMNS), dtype=np.float64)
            for j, rate in enumerate(feats.rates):
                values[j] = float(rate) if rate is not None else 0.1
            rows[(day_ord, int(pid))] = FeatureRow(
                player_id=int(pid),
                day_ord=day_ord,
                values=values,
                rates=np.array(
                    [np.nan if v is None else float(v) for v in feats.rates], dtype=np.float64
                ),
                sds=np.array(
                    [np.nan if v is None else float(v) for v in feats.sds], dtype=np.float64
                ),
                fallbacks=tuple(feats.fallbacks),
                prior_appearances=int(feats.prior_appearances),
                last_prior_team=feats.last_prior_team_id,
                in_universe=True,
                appearing=True,
                arm_status=str(feats.arm_status),
            )
    return DictFeatureSource(rows, universes)


def test_future_mutation_invariance() -> None:
    _base, panel_v2 = _synthetic_panel()
    prior_fit = _prior_fit()
    provider = FakeProvider()
    arm = ArmConfig("test_mut", learner="ridge", prior_seasons=(2019,))
    fold = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    result = evaluate_fold_v2(
        fold, _dict_source(panel_v2, provider), V1PriorAdapter(prior_fit), arm
    )  # type: ignore[arg-type]
    eval_days = sorted({int(d) for d in fold.known[fold.eval_rows_local].tolist()})
    cutoff_day = eval_days[len(eval_days) // 2]
    # Mutate every feature row and outcome strictly after the cutoff day.
    source2 = _dict_source(panel_v2, provider)
    mutated_rows: dict[tuple[int, int], FeatureRow] = {}
    for key, row in source2._rows.items():  # noqa: SLF001 - intentional test mutation
        if key[0] > cutoff_day:
            mutated_rows[key] = FeatureRow(
                player_id=row.player_id,
                day_ord=row.day_ord,
                values=row.values * 5.0 + 3.0,
                rates=row.rates * 4.0 + 1.0,
                sds=row.sds,
                fallbacks=row.fallbacks,
                prior_appearances=row.prior_appearances,
                last_prior_team=row.last_prior_team,
                in_universe=row.in_universe,
                appearing=row.appearing,
                arm_status=row.arm_status,
            )
        else:
            mutated_rows[key] = row
    source2._rows = mutated_rows  # noqa: SLF001
    panel_v2.base.y_pp100[panel_v2.base.known_ord > cutoff_day] += 37.0
    fold2 = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    result2 = evaluate_fold_v2(fold2, source2, V1PriorAdapter(prior_fit), arm)  # type: ignore[arg-type]
    early = fold.known[fold.eval_rows_local] <= cutoff_day
    assert np.allclose(result.pred_combined[early], result2.pred_combined[early], rtol=0, atol=1e-9)
    assert not np.allclose(result.pred_combined[~early], result2.pred_combined[~early])


def test_kalman_future_mutation_invariance_ratings() -> None:
    """r1 B2 regression: perturbing later outcomes/features/context must
    leave earlier Kalman predictions AND ratings (incl. uncertainties)
    bit-identical in every column."""
    from dataclasses import fields as dataclass_fields

    _base, panel_v2 = _synthetic_panel()
    prior_fit = _prior_fit()
    provider = FakeProvider()
    arm = ArmConfig(
        "test_kalman_mut",
        learner="kalman",
        use_context=True,
        kalman_q_mult=1.0,
        kalman_q_season_mult=0.0,
        prior_seasons=(2019,),
    )
    fold = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    result = evaluate_fold_v2(
        fold,
        _dict_source(panel_v2, provider),
        V1PriorAdapter(prior_fit),
        arm,
        emit_ratings=True,  # type: ignore[arg-type]
    )
    eval_days = sorted({int(d) for d in fold.known[fold.eval_rows_local].tolist()})
    cutoff_day = eval_days[len(eval_days) // 2]
    source2 = _dict_source(panel_v2, provider)
    mutated_rows: dict[tuple[int, int], FeatureRow] = {}
    for key, row in source2._rows.items():  # noqa: SLF001 - intentional test mutation
        if key[0] > cutoff_day:
            mutated_rows[key] = FeatureRow(
                player_id=row.player_id,
                day_ord=row.day_ord,
                values=row.values * 5.0 + 3.0,
                rates=row.rates * 4.0 + 1.0,
                sds=row.sds,
                fallbacks=row.fallbacks,
                prior_appearances=row.prior_appearances,
                last_prior_team=row.last_prior_team,
                in_universe=row.in_universe,
                appearing=row.appearing,
                arm_status=row.arm_status,
            )
        else:
            mutated_rows[key] = row
    source2._rows = mutated_rows  # noqa: SLF001
    late = panel_v2.base.known_ord > cutoff_day
    panel_v2.base.y_pp100[late] += 37.0
    panel_v2.context[late] += 5.0
    fold2 = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    result2 = evaluate_fold_v2(fold2, source2, V1PriorAdapter(prior_fit), arm, emit_ratings=True)  # type: ignore[arg-type]
    early = fold.known[fold.eval_rows_local] <= cutoff_day
    assert np.array_equal(result.pred_combined[early], result2.pred_combined[early])
    by_key2 = {(r.origin_date, r.player_id): r for r in result2.ratings}
    early_ratings = [r for r in result.ratings if r.origin_date.toordinal() <= cutoff_day]
    assert early_ratings
    for rating in early_ratings:
        ref = by_key2[(rating.origin_date, rating.player_id)]
        for f in dataclass_fields(rating):
            assert getattr(rating, f.name) == getattr(ref, f.name), (
                f.name,
                rating.origin_date,
                rating.player_id,
            )
    # Sanity: the mutation does move later rows.
    assert not np.array_equal(result.pred_combined[~early], result2.pred_combined[~early])


def test_kalman_and_context_decay_smoke() -> None:
    _base, panel_v2 = _synthetic_panel()
    prior_fit = _prior_fit()
    fold = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    source = ProviderFeatureSource(FakeProvider())
    kalman_arm = ArmConfig(
        "test_kalman",
        learner="kalman",
        use_context=True,
        kalman_q_mult=1.0,
        kalman_q_season_mult=0.0,
        prior_seasons=(2019,),
    )
    kalman_result = evaluate_fold_v2(
        fold, source, V1PriorAdapter(prior_fit), kalman_arm, emit_ratings=True
    )  # type: ignore[arg-type]
    assert np.all(np.isfinite(kalman_result.pred_combined))
    assert kalman_result.metrics["combined"]["mse"] is not None
    assert len(kalman_result.ratings) > 0
    ridge_arm = ArmConfig(
        "test_ridge", learner="ridge", use_context=True, decay_half_life=30.0, prior_seasons=(2019,)
    )
    ridge_result = evaluate_fold_v2(fold, source, V1PriorAdapter(prior_fit), ridge_arm)  # type: ignore[arg-type]
    assert np.all(np.isfinite(ridge_result.pred_combined))


def test_ratings_csv_schema_matches_v1() -> None:
    _base, panel_v2 = _synthetic_panel()
    prior_fit = _prior_fit()
    fold = build_fold_data_v2(panel_v2, 2021, (2019,), residual_start_season=2020)
    arm = ArmConfig("test_schema", learner="v1", prior_seasons=(2019,))
    result = evaluate_fold_v2(
        fold,
        ProviderFeatureSource(FakeProvider()),
        V1PriorAdapter(prior_fit),
        arm,
        emit_ratings=True,  # type: ignore[arg-type]
    )
    spec = FoldSpec(2021, (2019,), 2020, "dev_tuned_ancestry", exploratory=True)
    row = _rating_row(result.ratings[0], spec)
    assert list(row.keys()) == RATING_FIELDNAMES
    assert row["fold_label"] == "dev_tuned_ancestry"


def test_prior_v2_routing_and_noage() -> None:
    rng = np.random.default_rng(3)
    n_v2 = len(V2_COLUMNS)
    examples: list[ExampleV2] = []
    for i in range(60):
        pid = 200 + i
        rookie = i >= 30
        values = rng.normal(size=n_v2)
        for _ai in AGE_COLUMN_INDICES:
            values[_ai] = 0.0  # age columns (gated off for rookies / irrelevant here)
        rates = values[:17].copy()
        examples.append(
            ExampleV2(
                player_id=pid,
                values=values,
                rates=rates,
                target_off=float(
                    values[0] - values[AGE_COLUMN_INDICES[1]] + (2.0 if rookie else 0.0)
                ),
                target_def=float(values[1]),
                exposure_off=500.0,
                exposure_def=500.0,
                prior_appearances=0 if rookie else 25,
                season=2019,
            )
        )
    fit = fit_priors_v2(examples, 2022, mode="full", use_rookie=True)
    assert fit.n_rookie_off >= 10
    noage = fit_priors_v2(examples, 2022, mode="full_noage", use_rookie=True)
    assert set(AGE_COLUMN_INDICES).isdisjoint(noage.veteran_off.features)
    assert set(AGE_COLUMN_INDICES).issubset(set(fit.veteran_off.features))


def test_retention_rule_truncates_at_first_failure() -> None:
    pooled = {"A1": 100.0, "A2": 101.0, "A3_best": 90.0, "A4": 80.0, "A4k_best": 70.0}
    config, decisions = build_final_config(
        pooled, decay_pick=365.0, kalman_base="A4", kalman_pick=(1.0, 0.0)
    )
    assert config["final_rung_reached"] == "A1"
    assert config["prior_column_mode"] == "rate17"
    assert config["residual_learner"] == "v1"
    assert [d["retained"] for d in decisions] == [False, False, False, False]

    pooled2 = {"A1": 100.0, "A2": 99.0, "A3_best": 98.0, "A4": 97.0, "A4k_best": 96.0}
    config2, decisions2 = build_final_config(
        pooled2, decay_pick=180.0, kalman_base="A4", kalman_pick=(0.25, 1.0)
    )
    assert config2["final_rung_reached"] == "A4"
    assert config2["residual_learner"] == "kalman"
    assert config2["kalman"] == {"q_mult": 0.25, "q_season_mult": 1.0}
    assert config2["target_variant"] == "luck_context"
    assert config2["decay_half_life_days"] == 180.0
    assert all(d["retained"] for d in decisions2)


def test_config_sha_gate(tmp_path) -> None:
    config = {"version": "test", "residual_learner": "ridge"}
    config_path = tmp_path / "m12-v2-config.json"
    config_path.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sha = hashlib.sha256(config_path.read_bytes()).hexdigest()
    evidence_path = tmp_path / "dev-evidence.json"
    evidence_path.write_text(json.dumps({"frozen_config": {"sha256": sha}}), encoding="utf-8")
    loaded, got_sha = verify_config_gate(config_path, evidence_path)
    assert got_sha == sha
    assert loaded["residual_learner"] == "ridge"
    config_path.write_text(json.dumps({**config, "tampered": True}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        verify_config_gate(config_path, evidence_path)
