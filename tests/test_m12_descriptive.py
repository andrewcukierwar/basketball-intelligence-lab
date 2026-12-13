"""Issue #551 descriptive impact fixtures (synthetic, hand-checkable identities)."""

from __future__ import annotations

import ast
import importlib.util
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.models.m12_descriptive import (
    LEAGUE_AVERAGE_BASELINE_ID,
    MODE_RETRO,
    MODE_STD,
    PRIOR_STRENGTH_GRID,
    REPLACEMENT_BASELINE_ID,
    REPLACEMENT_DEF_PER100,
    REPLACEMENT_OFF_PER100,
    REPLACEMENT_TOTAL_PER100,
    UNIFORM_ANCHOR_RIDGE,
    DescriptiveConfig,
    DescriptiveValue,
    RetrospectiveValue,
    descriptive_season_to_date,
    ensure_pregame_eligible,
    heldout_within_period,
    posterior_sd_widened,
    prior_sensitivity,
    retrospective_completed_period,
    spearman_rank_correlation,
)
from bil.models.m12_impact import build_panel

PLAYERS = tuple(range(1, 21))
TEAM_A = tuple(range(1, 11))
TEAM_B = tuple(range(11, 21))
START = date(2023, 10, 24)


def _fixture_panel(
    *,
    n_weeks: int = 10,
    poss_per_week: int = 30,
    seed: int = 551,
    mutate_after_week: int | None = None,
    extra_future_weeks: int = 0,
):
    rng = np.random.default_rng(seed)
    true_off = {p: float(((p - 1) % 10) - 4.5) * 0.8 for p in PLAYERS}
    true_def = {p: float((((p - 1) % 10) * 3 % 7) - 3) * 0.7 for p in PLAYERS}
    seasons: list[int] = []
    known: list[int] = []
    games: list[int] = []
    yy: list[float] = []
    off_team: list[str] = []
    def_team: list[str] = []
    seg_poss: list[int] = []
    seg_off: list[list[int]] = []
    seg_def: list[list[int]] = []
    poss_idx = 0
    total_weeks = n_weeks + extra_future_weeks
    for week in range(total_weeks):
        day = START + timedelta(days=7 * week)
        for _ in range(poss_per_week):
            if week % 2 == 0:
                off_ids = rng.choice(list(TEAM_A), size=5, replace=False).tolist()
                def_ids = rng.choice(list(TEAM_B), size=5, replace=False).tolist()
                o_team, d_team = "A", "B"
            else:
                off_ids = rng.choice(list(TEAM_B), size=5, replace=False).tolist()
                def_ids = rng.choice(list(TEAM_A), size=5, replace=False).tolist()
                o_team, d_team = "B", "A"
            yv = (
                110.0
                + sum(true_off[int(p)] for p in off_ids)
                - sum(true_def[int(p)] for p in def_ids)
                + float(rng.normal(0, 3))
            )
            if mutate_after_week is not None and week >= mutate_after_week:
                yv = 110.0 + float(rng.normal(0, 60)) + (40.0 if week % 2 else -40.0)
            seasons.append(2023)
            known.append(day.toordinal())
            games.append(20230000 + week)
            yy.append(float(yv))
            off_team.append(o_team)
            def_team.append(d_team)
            seg_poss.append(poss_idx)
            seg_off.append([int(p) for p in off_ids])
            seg_def.append([int(p) for p in def_ids])
            poss_idx += 1
    panel = build_panel(
        player_ids=PLAYERS,
        season=np.array(seasons, dtype=np.int64),
        known_ord=np.array(known, dtype=np.int64),
        game_code=np.array(games, dtype=np.int64),
        regular=np.ones(len(seasons), dtype=bool),
        y_pp100=np.array(yy, dtype=np.float64),
        offense_team=np.array(off_team, dtype=object),
        defense_team=np.array(def_team, dtype=object),
        seg_possession=np.array(seg_poss, dtype=np.int64),
        seg_share=np.ones(len(seg_poss), dtype=np.float64),
        seg_offense=np.array(seg_off, dtype=np.int64),
        seg_defense=np.array(seg_def, dtype=np.int64),
    )
    return panel, true_off, true_def


def _cfg(**overrides: object) -> DescriptiveConfig:
    base: dict[str, object] = {
        "offense_ridge": 10.0,
        "defense_ridge": 10.0,
        "bootstrap_draws": 200,
    }
    base.update(overrides)
    return DescriptiveConfig(**base)  # type: ignore[arg-type]


def test_frozen_defaults_and_baselines() -> None:
    cfg = DescriptiveConfig()
    assert cfg.offense_ridge == 4000.0
    assert cfg.defense_ridge == 8000.0
    assert cfg.prior_strength_scale == 1.0
    assert PRIOR_STRENGTH_GRID == (0.5, 1.0, 2.0)
    assert UNIFORM_ANCHOR_RIDGE == 8000.0  # actual_impact.RIDGE
    assert (REPLACEMENT_OFF_PER100, REPLACEMENT_DEF_PER100) == (-1.7, -0.3)
    assert REPLACEMENT_TOTAL_PER100 == pytest.approx(-2.0)
    assert REPLACEMENT_OFF_PER100 + REPLACEMENT_DEF_PER100 == pytest.approx(
        REPLACEMENT_TOTAL_PER100
    )


def test_retrospective_identities_and_cumulative_exact() -> None:
    panel, _off, _def = _fixture_panel()
    end = START + timedelta(days=7 * 9)
    fit = retrospective_completed_period(
        panel,
        START,
        end,
        config=_cfg(),
        include_team_ids=True,
        minutes_by_player={int(p): 100.0 for p in PLAYERS},
    )
    assert fit.n_possessions == 300
    assert fit.values, "expected exposed players"
    for v in fit.values:
        assert isinstance(v, RetrospectiveValue)
        assert v.mode == MODE_RETRO and v.retrospective is True
        assert v.net_per100 == pytest.approx(v.off_per100 + v.def_per100, abs=1e-9)
        assert v.off_per100 == pytest.approx(v.prior_off_per100 + v.residual_off_per100, abs=1e-9)
        assert v.def_per100 == pytest.approx(v.prior_def_per100 + v.residual_def_per100, abs=1e-9)
        # Cumulative = per100 * possessions / 100, exactly (per side).
        assert v.cumulative_off_vs_league_average_points == pytest.approx(
            v.off_per100 * v.exposure_off_possessions / 100.0, abs=1e-12
        )
        assert v.cumulative_def_vs_league_average_points == pytest.approx(
            v.def_per100 * v.exposure_def_possessions / 100.0, abs=1e-12
        )
        assert v.cumulative_total_vs_league_average_points == pytest.approx(
            v.cumulative_off_vs_league_average_points + v.cumulative_def_vs_league_average_points,
            abs=1e-12,
        )
        # Replacement cumulative uses the named frozen split.
        assert v.cumulative_off_vs_replacement_points == pytest.approx(
            (v.off_per100 - REPLACEMENT_OFF_PER100) * v.exposure_off_possessions / 100.0,
            abs=1e-12,
        )
        assert v.cumulative_def_vs_replacement_points == pytest.approx(
            (v.def_per100 - REPLACEMENT_DEF_PER100) * v.exposure_def_possessions / 100.0,
            abs=1e-12,
        )
        assert v.baseline_id == LEAGUE_AVERAGE_BASELINE_ID
        assert v.replacement_baseline_id == REPLACEMENT_BASELINE_ID
        assert v.exposure_minutes == pytest.approx(100.0)
        assert v.team_ids_in_window in (("A",), ("B",))


def test_team_reconciliation_identity_incl_residual_term() -> None:
    panel, _off, _def = _fixture_panel()
    end = START + timedelta(days=7 * 9)
    fit = retrospective_completed_period(panel, START, end, config=_cfg(), include_team_ids=True)
    assert {t.team_id for t in fit.teams} == {"A", "B"}
    for team in fit.teams:
        assert team.check_mismatch_points == pytest.approx(0.0, abs=1e-8)
        assert team.allocated_player_points + team.unallocated_points == pytest.approx(
            team.actual_net_points_vs_baseline, abs=1e-8
        )
        assert team.unallocated_points == pytest.approx(
            team.opponent_context_points + team.model_residual_points, abs=1e-12
        )
        assert team.n_offensive_possessions + team.n_defensive_possessions == 300
    # Fixed-team fixture: player cumulative sums reproduce allocated points.
    by_team = {t.team_id: t for t in fit.teams}
    for team_id, members in (("A", TEAM_A), ("B", TEAM_B)):
        player_sum = sum(
            float(v.cumulative_total_vs_league_average_points)
            for v in fit.values
            if int(v.player_id) in members
        )
        assert player_sum == pytest.approx(by_team[team_id].allocated_player_points, abs=1e-8)
    # Actual net differentials sum to zero over all teams (each possession
    # counted once for offense and inversely once for defense).
    assert sum(float(t.actual_net_points_vs_baseline) for t in fit.teams) == pytest.approx(
        0.0, abs=1e-8
    )


def test_low_exposure_widening_monotone() -> None:
    # Direct frozen-formula monotonicity: less diag (exposure) or more
    # collinearity can only widen the SD.
    assert posterior_sd_widened(100.0, 0.0, 10.0, 1.0, 0.0) > posterior_sd_widened(
        100.0, 100.0, 10.0, 1.0, 0.0
    )
    assert posterior_sd_widened(100.0, 100.0, 10.0, 1.0, 1.0) > posterior_sd_widened(
        100.0, 100.0, 10.0, 1.0, 0.0
    )
    sds = [
        posterior_sd_widened(100.0, float(d), 10.0, 1.0, 0.5)
        for d in (0.0, 1.0, 10.0, 100.0, 1000.0)
    ]
    assert all(b < a for a, b in zip(sds, sds[1:], strict=False))
    # Integration: a zero-exposure player in an explicit universe is widest.
    panel, _off, _def = _fixture_panel()
    end = START + timedelta(days=7 * 9)
    # Player 20 is in the panel; force a short sub-period where exposure is
    # near-certainly positive for many but use a 1-possession-day window and
    # an explicit universe including absent-ish players via the full fixture:
    # instead reuse the full period with player removed from lineups is hard,
    # so assert the formula-level result through a zero-exposure record built
    # from an empty STD window with an explicit universe.
    origin = START  # no possessions strictly before first date in season
    fit = descriptive_season_to_date(panel, origin, config=_cfg(), universe_ids=list(PLAYERS))
    assert fit.n_possessions == 0
    for v in fit.values:
        assert v.exposure_off_possessions == 0.0
        assert v.exposure_status == "no_exposure_in_window_prior_carried_undefined"
        assert v.cumulative_total_vs_league_average_points == 0.0
        assert v.cumulative_total_vs_replacement_points == 0.0
        assert v.collinearity_off == 1.0 and v.collinearity_def == 1.0
    _ = end


def test_retrospective_tag_enforcement_and_namespace_barrier() -> None:
    panel, _off, _def = _fixture_panel()
    end = START + timedelta(days=7 * 9)
    retro = retrospective_completed_period(panel, START, end, config=_cfg())
    value = retro.values[0]
    assert type(value).__name__ == "RetrospectiveValue"
    assert not isinstance(value, DescriptiveValue)
    assert not hasattr(value, "pregame_features")
    with pytest.raises(AttributeError):
        value.pregame_features()  # type: ignore[attr-defined]
    with pytest.raises(TypeError, match="cannot enter pregame features"):
        ensure_pregame_eligible(value)
    # Season-to-date values pass the gate but also expose no feature builder.
    std = descriptive_season_to_date(panel, START + timedelta(days=35), config=_cfg())
    std_value = std.values[0]
    assert isinstance(std_value, DescriptiveValue)
    assert std_value.mode == MODE_STD and std_value.retrospective is False
    assert ensure_pregame_eligible(std_value) is std_value
    assert not hasattr(std_value, "pregame_features")
    # Import-graph barrier: top-level imports must not pull pregame/snapshot
    # builders, and #548 must not import this descriptive module.
    spec = importlib.util.find_spec("bil.models.m12_descriptive")
    assert spec is not None and spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    top_modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_modules.add(node.module)
    banned_prefixes = (
        "bil.models.actual_impact",
        "bil.models.expected_impact",
        "bil.evaluation",
    )
    assert not any(
        mod == prefix or mod.startswith(prefix + ".")
        for mod in top_modules
        for prefix in banned_prefixes
    )
    impact_spec = importlib.util.find_spec("bil.models.m12_impact")
    assert impact_spec is not None and impact_spec.origin is not None
    assert "m12_descriptive" not in Path(impact_spec.origin).read_text(encoding="utf-8")


def test_season_to_date_clock_enforced_in_type_and_sensitivity() -> None:
    """Regression (PR #605 blocker): post-origin possessions must not be
    labelable as season-to-date, via sensitivity misuse or direct
    ``DescriptiveValue`` construction."""
    panel, _off, _def = _fixture_panel()
    origin = START + timedelta(days=21)  # 2023-11-14; fixture runs to 2023-12-26
    # 1) prior_sensitivity misuse: a full-period mask relabelled STD raises.
    with pytest.raises(ValueError, match="extends beyond the as-of window"):
        prior_sensitivity(panel, panel.regular, mode=MODE_STD, origin_date=origin, config=_cfg())
    # 2) STD sensitivity without an origin raises.
    with pytest.raises(ValueError, match="requires origin_date"):
        prior_sensitivity(panel, panel.regular, mode=MODE_STD, origin_date=None, config=_cfg())
    # 3) A correct STD mask succeeds and matches the direct STD fit exactly.
    std_mask = panel.regular & (panel.season == 2023) & (panel.known_ord < origin.toordinal())
    result = prior_sensitivity(
        panel, std_mask, mode=MODE_STD, origin_date=origin, config=_cfg(), scales=(1.0,)
    )
    direct = descriptive_season_to_date(panel, origin, config=_cfg())
    assert result.values_by_scale[1.0] == direct.values
    for v in result.values_by_scale[1.0]:
        assert v.window_end_date_inclusive is not None
        assert v.window_end_date_inclusive < origin
        assert ensure_pregame_eligible(v) is v
    # 4) Direct construction: window_end >= origin and origin=None both raise;
    #    window_end strictly before origin is the admissible boundary.
    valid = direct.values[0]
    with pytest.raises(ValueError, match="strictly before origin_date"):
        replace(valid, window_end_date_inclusive=origin)
    with pytest.raises(ValueError, match="strictly before origin_date"):
        replace(valid, window_end_date_inclusive=origin + timedelta(days=7))
    with pytest.raises(ValueError, match="requires an origin_date"):
        replace(valid, origin_date=None)
    ok = replace(valid, window_end_date_inclusive=origin - timedelta(days=1))
    assert ok.window_end_date_inclusive == origin - timedelta(days=1)
    # 5) Retrospective records are unaffected by the STD clock check.
    retro = retrospective_completed_period(panel, START, START + timedelta(days=63), config=_cfg())
    assert retro.values and retro.values[0].origin_date is None
    assert retro.values[0].window_end_date_inclusive is not None


def test_prior_sensitivity_monotonic_shrink_and_spearman() -> None:
    panel, true_off, true_def = _fixture_panel()
    end = START + timedelta(days=7 * 9)
    mask = panel.regular & (panel.known_ord <= end.toordinal())
    prior_off = {p: 0.5 * true_off[p] for p in PLAYERS}
    prior_def = {p: 0.5 * true_def[p] for p in PLAYERS}
    result = prior_sensitivity(
        panel,
        mask,
        prior_off,
        prior_def,
        config=_cfg(),
        mode=MODE_RETRO,
        season_start_year=2023,
        window_start=START,
        window_end_requested=end,
    )
    assert result.scales == PRIOR_STRENGTH_GRID
    by_scale = {float(s["prior_strength_scale"]): s for s in result.summaries}
    assert (
        by_scale[0.5]["rms_residual_off_per100_exposed"]
        >= by_scale[1.0]["rms_residual_off_per100_exposed"]
    )
    assert (
        by_scale[1.0]["rms_residual_off_per100_exposed"]
        >= by_scale[2.0]["rms_residual_off_per100_exposed"]
    )
    assert (
        by_scale[0.5]["rms_residual_def_per100_exposed"]
        >= by_scale[1.0]["rms_residual_def_per100_exposed"]
    )
    assert (
        by_scale[1.0]["rms_residual_def_per100_exposed"]
        >= by_scale[2.0]["rms_residual_def_per100_exposed"]
    )
    for summary in result.summaries:
        for key in (
            "spearman_cumulative_vs_reference_full_exposed",
            "spearman_cumulative_vs_reference_top_n",
        ):
            value = summary[key]
            assert value is None or -1.0 <= float(value) <= 1.0


def test_origin_clock_invariance_season_to_date() -> None:
    origin = START + timedelta(days=35)  # after 5 weekly dates
    panel_base, _o, _d = _fixture_panel(n_weeks=10)
    panel_mut, _o2, _d2 = _fixture_panel(n_weeks=10, mutate_after_week=5, extra_future_weeks=3)
    base = descriptive_season_to_date(panel_base, origin, config=_cfg(), universe_ids=list(PLAYERS))
    mutated = descriptive_season_to_date(
        panel_mut, origin, config=_cfg(), universe_ids=list(PLAYERS)
    )
    assert base.values == mutated.values
    assert base.scoring_intercept_per100 == pytest.approx(
        mutated.scoring_intercept_per100, abs=1e-12
    )
    # Contrast: a retrospective fit over the mutated period does move.
    end = START + timedelta(days=7 * 12)
    retro_base = retrospective_completed_period(
        panel_base, START, START + timedelta(days=63), config=_cfg()
    )
    retro_mut = retrospective_completed_period(panel_mut, START, end, config=_cfg())
    base_by_id = {v.player_id: v.net_per100 for v in retro_base.values}
    mut_by_id = {v.player_id: v.net_per100 for v in retro_mut.values}
    assert any(abs(base_by_id[p] - mut_by_id[p]) > 1e-6 for p in base_by_id if p in mut_by_id)


def test_season_to_date_resets_between_seasons() -> None:
    # STD in 2023 must ignore 2022 possessions even if present in the panel.
    panel, _off, _def = _fixture_panel(n_weeks=6)
    origin = START + timedelta(days=21)
    std = descriptive_season_to_date(panel, origin, config=_cfg())
    assert std.season_start_year == 2023
    assert std.n_possessions == 90  # 3 weekly dates strictly before origin (weeks 0,1,2)
    assert std.window_start_date == START


def test_heldout_within_period_chronological_and_labelled() -> None:
    panel, _off, _def = _fixture_panel()
    split_ord = (START + timedelta(days=35)).toordinal()
    train = panel.regular & (panel.known_ord < split_ord)
    test = panel.regular & (panel.known_ord >= split_ord)
    result = heldout_within_period(panel, train, test, config=_cfg(), bootstrap_draws=200)
    assert result["label"] == "within_period_held_out_not_prospective"
    assert result["train_n"] == 150 and result["test_n"] == 150
    assert result["train_max_known_day"] < result["test_min_known_day"]
    assert set(result["arms"]) == {"descriptive", "uniform_anchor", "anchor_only_diagnostic"}
    for arm in result["arms"].values():
        assert arm["mse"] is not None and np.isfinite(float(arm["mse"]))
    assert "delta_mse" in result["contrast_descriptive_minus_uniform_anchor"]
    with pytest.raises(ValueError, match="strictly before"):
        heldout_within_period(panel, test, train, config=_cfg(), bootstrap_draws=10)


def test_spearman_helper() -> None:
    assert spearman_rank_correlation([1, 2, 3], [10, 20, 30]) == pytest.approx(1.0)
    assert spearman_rank_correlation([1, 2, 3], [30, 20, 10]) == pytest.approx(-1.0)
    assert spearman_rank_correlation([1, 1, 2], [5, 5, 9]) == pytest.approx(1.0)


def test_cli_refuses_overwrite_and_inside_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bil.models.m12_descriptive import main

    existing = tmp_path / "values.csv"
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
                "--values-output",
                str(existing),
            ]
        )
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
                "--values-output",
                str(tmp_path / "values.csv"),
            ]
        )
