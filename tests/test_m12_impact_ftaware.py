"""Issue #641 FT-aware exposure isolation: synthetic regressions."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.models.m12_impact import (
    CHANNEL_NAMES,
    PriorExample,
    SkillFeatures,
    monday_week_ord,
)
from bil.models.m12_impact_ftaware import (
    DEV_CUTOFF,
    FIRST_APPEARANCE_SENTINEL,
    DualPanel,
    FTFoldSpec,
    audit_segment_shares,
    count_first_appearance_after_opening,
    fit_priors_ftaware,
    holm_adjust,
    included_channel_indices,
    k0_compare,
    main,
    prior_seasons_after_disrupted_exclusion,
    require_context_admissible,
    require_fit_before_origin,
    training_row_mask,
    walk_all_days,
    week_delta_mse_bootstrap,
)


def test_fold_spec_rejects_prior_residual_overlap() -> None:
    with pytest.raises(ValueError, match="prior-fit seasons must end before"):
        FTFoldSpec(2021, (2019, 2020), 2020, "bad")


def test_fold_spec_rejects_eval_in_prior_and_late_residual() -> None:
    # Eval-in-prior is reachable only when the residual check is not hit first:
    # prior (2021,) with residual_start 2020 fails the ordering check first.
    with pytest.raises(ValueError, match="prior-fit seasons must end before"):
        FTFoldSpec(2021, (2021,), 2020, "bad")
    with pytest.raises(ValueError, match="must start before the evaluation"):
        FTFoldSpec(2021, (2019,), 2021, "bad")


def test_fold_spec_dev_folds_fail_closed_on_or_after_2023() -> None:
    with pytest.raises(ValueError, match="strictly before 2023-07-01"):
        FTFoldSpec(2023, (2019, 2020), 2021, "bad_dev")
    # Same shape is admissible only as labelled exposed stress.
    spec = FTFoldSpec(2023, (2019, 2020), 2021, "gold", stress=True)
    assert spec.stress
    with pytest.raises(ValueError, match="both primary dev and exposed stress"):
        FTFoldSpec(2023, (2019, 2020), 2021, "bad", primary=True, stress=True)


def test_fit_dates_fail_closed() -> None:
    require_fit_before_origin(date(2021, 9, 30), date(2021, 10, 1), what="prior")
    with pytest.raises(ValueError, match="not strictly before"):
        require_fit_before_origin(date(2021, 10, 1), date(2021, 10, 1), what="prior")
    with pytest.raises(ValueError, match="not strictly before"):
        require_fit_before_origin(date(2021, 10, 2), date(2021, 10, 1), what="prior")


def test_frozen_context_head_inadmissible_at_dev_origins() -> None:
    head_fit_through = date(2023, 4, 9)  # frozen #607 head
    with pytest.raises(ValueError, match="context head"):
        require_context_admissible(head_fit_through, date(2021, 10, 19))
    with pytest.raises(ValueError, match="context head"):
        require_context_admissible(head_fit_through, date(2022, 10, 18))
    # Admissible only for post-fit stress origins.
    require_context_admissible(head_fit_through, date(2023, 10, 24))


def test_channel_inclusion_only_from_evidence_available_at_fit() -> None:
    pre = date(2021, 10, 19)
    off_all = included_channel_indices(pre, "offense", mode="past_only_all")
    def_all = included_channel_indices(pre, "defense", mode="past_only_all")
    assert CHANNEL_NAMES.index("ft_pct") in off_all
    assert CHANNEL_NAMES.index("stl_per_36") in def_all
    with pytest.raises(ValueError, match="inadmissible at pre-cutoff"):
        included_channel_indices(pre, "offense", mode="frozen_post_cutoff")
    off_frozen = included_channel_indices(
        pre, "offense", mode="frozen_post_cutoff", allow_retrospective_exclusion=True
    )
    assert CHANNEL_NAMES.index("ft_pct") not in off_frozen
    post = included_channel_indices(DEV_CUTOFF, "defense", mode="frozen_post_cutoff")
    assert CHANNEL_NAMES.index("stl_per_36") not in post


def _examples(n: int = 40) -> list[PriorExample]:
    rng = np.random.default_rng(7)
    out: list[PriorExample] = []
    for i in range(n):
        feats = rng.normal(0.5, 0.1, size=len(CHANNEL_NAMES))
        out.append(
            PriorExample(
                player_id=1000 + i,
                features=feats,
                target_off=float(rng.normal(0, 1)),
                target_def=float(rng.normal(0, 1)),
                exposure_off=1000.0,
                exposure_def=1000.0,
                prior_appearances=5,
                season=2019,
            )
        )
    return out


def test_fit_priors_pastonly_all_includes_held_back_channels() -> None:
    fit = fit_priors_ftaware(_examples(), origin=date(2021, 10, 19), channel_mode="past_only_all")
    assert "ft_pct" in fit.diagnostics["offense"]["features"]
    assert "stl_per_36" in fit.diagnostics["defense"]["features"]
    with pytest.raises(ValueError, match="inadmissible at pre-cutoff"):
        fit_priors_ftaware(
            _examples(), origin=date(2021, 10, 19), channel_mode="frozen_post_cutoff"
        )


def _segments() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]:
    # Possession 0: two segments, one zero-second (stopped clock).
    # Possession 1: single segment. Possession 2: all-zero exposure, equal split.
    seg_poss = np.asarray([0, 0, 1, 2, 2], dtype=np.int64)
    share_v1 = np.asarray([0.0, 1.0, 1.0, 0.5, 0.5])
    # FT-aware rule on possession 0: exposure [0, 10000] + base 1000 each ->
    # shares [1000, 11000]/12000.
    share_ft = np.asarray([1000.0 / 12000.0, 11000.0 / 12000.0, 1.0, 0.5, 0.5])
    exposure = np.asarray([0, 10_000, 5_000, 0, 0], dtype=np.int64)
    return seg_poss, share_v1, share_ft, exposure, 3


def test_exposure_conservation_and_zero_second_audit() -> None:
    seg_poss, share_v1, share_ft, exposure, n_poss = _segments()
    audit = audit_segment_shares(seg_poss, share_v1, share_ft, exposure, n_poss)
    assert audit["segments"] == 5
    assert audit["mixed_possessions"] == 2
    assert audit["zero_exposure_ms_segments"] == 3
    assert audit["zero_weight_v1_segments"] == 1
    assert audit["zero_weight_ft_segments"] == 0
    # All three zero-exposure segments (incl. the all-zero possession's equal
    # split) carry positive FT-aware share; only the mixed-possession segment
    # changes share versus v1.
    assert audit["zero_exposure_segments_now_positive_ft"] == 3
    assert audit["changed_weight_segments"] == 2
    assert audit["ft_mass_on_formerly_zero_v1_segments"] == pytest.approx(1000.0 / 12000.0)
    assert audit["max_weight_sum_abs_error_v1"] < 1e-9
    assert audit["max_weight_sum_abs_error_ft"] < 1e-9
    # Unit exposure conserved under both definitions.
    for shares in (share_v1, share_ft):
        totals = np.bincount(seg_poss, weights=shares, minlength=n_poss)
        assert np.allclose(totals, 1.0, atol=1e-12)


def test_all_zero_exposure_possession_splits_equally_under_both() -> None:
    seg_poss, share_v1, share_ft, _exp, _n = _segments()
    assert share_v1[3:] == pytest.approx([0.5, 0.5])
    assert share_ft[3:] == pytest.approx([0.5, 0.5])


def test_training_mask_excludes_prior_seasons_future_and_window() -> None:
    season = np.asarray([2019, 2020, 2020, 2021, 2021], dtype=np.int64)
    checkpoint = date(2021, 11, 1).toordinal()
    known = np.asarray(
        [
            date(2020, 1, 1).toordinal(),  # prior season -> excluded
            date(2020, 12, 1).toordinal(),  # residual start -> included
            date(2021, 10, 31).toordinal(),  # strictly before checkpoint -> included
            date(2021, 11, 1).toordinal(),  # on checkpoint -> excluded (not strictly earlier)
            date(2021, 11, 2).toordinal(),  # future -> excluded
        ],
        dtype=np.int64,
    )
    mask = training_row_mask(season, known, residual_start_season=2020, checkpoint_ord=checkpoint)
    assert mask.tolist() == [False, True, True, False, False]
    windowed = training_row_mask(
        season, known, residual_start_season=2020, checkpoint_ord=checkpoint, window_days=30
    )
    assert windowed.tolist() == [False, False, True, False, False]


def test_disrupted_season_exclusion_discloses_empty_pool() -> None:
    remaining, info = prior_seasons_after_disrupted_exclusion((2019,))
    assert remaining == ()
    assert info["available"] is False
    remaining2, info2 = prior_seasons_after_disrupted_exclusion((2019, 2020))
    assert remaining2 == ()
    assert info2["available"] is False
    remaining3, info3 = prior_seasons_after_disrupted_exclusion((2019, 2021))
    assert remaining3 == (2021,)
    assert info3["available"] is True


def test_holm_adjust_known_values() -> None:
    adjusted = holm_adjust({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adjusted["a"] == pytest.approx(0.03)
    assert adjusted["b"] == pytest.approx(0.06)
    assert adjusted["c"] == pytest.approx(0.06)
    assert holm_adjust({}) == {}


def test_week_bootstrap_candidate_better() -> None:
    rng = np.random.default_rng(3)
    weeks = np.repeat(np.arange(30), 100)
    y = rng.normal(100, 10, size=3000)
    ctrl = y + rng.normal(0, 5, size=3000)
    cand = y + rng.normal(0, 3, size=3000)
    out = week_delta_mse_bootstrap(y, cand, ctrl, weeks.astype(np.int64), draws=2000, seed=535)
    assert out["delta_mse"] is not None and out["delta_mse"] < 0
    assert out["ci95"] is not None and out["ci95"][1] < 0
    assert out["p_two_sided"] is not None and out["p_two_sided"] < 0.05


def test_week_bootstrap_rejects_nonfinite_predictions() -> None:
    y = np.array([1.0, 2.0])
    cand = np.array([np.nan, 2.0])
    ctrl = np.array([1.0, 2.0])
    with pytest.raises(ValueError, match="finite"):
        week_delta_mse_bootstrap(y, cand, ctrl, np.array([0, 0]), draws=10, seed=535)


def test_main_refuses_overwrite_existing_output_dir(tmp_path: Path) -> None:
    out = tmp_path / "already-there"
    out.mkdir()
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        main(
            [
                "--data-root",
                str(tmp_path),
                "--split-root",
                str(tmp_path),
                "--ftaware-root",
                str(tmp_path),
                "--output-dir",
                str(out),
            ]
        )


def _tiny_dual(
    possession_days: list[int],
    seg_offense: list[list[int]],
    seg_defense: list[list[int]],
    players: tuple[int, ...],
) -> DualPanel:
    n = len(possession_days)
    known = np.asarray(possession_days, dtype=np.int64)
    return DualPanel(
        player_ids=players,
        season=np.full(n, 2021, dtype=np.int64),
        known_ord=known,
        week_ord=np.asarray([monday_week_ord(int(d)) for d in known], dtype=np.int64),
        game_code=np.full(n, 1, dtype=np.int64),
        possession_seq=np.arange(n, dtype=np.int64),
        regular=np.ones(n, dtype=bool),
        y_pp100=np.full(n, 100.0),
        offense_team=np.asarray(["A"] * n, dtype=object),
        defense_team=np.asarray(["B"] * n, dtype=object),
        stable=np.ones(n, dtype=bool),
        seg_possession=np.arange(n, dtype=np.int64),
        seg_share_v1=np.ones(n),
        seg_share_ft=np.ones(n),
        seg_offense=np.asarray(seg_offense, dtype=np.int64),
        seg_defense=np.asarray(seg_defense, dtype=np.int64),
        seg_exposure_ms=np.full(n, 10_000, dtype=np.int64),
    )


class _FakeProvider:
    """Origin-time provider: universe is prior-evidence players 1-5 only."""

    def universe(self, origin: date) -> list[str]:
        return ["1", "2", "3", "4", "5"]

    def features(self, player_id: str, origin: date) -> SkillFeatures:
        rates = tuple(0.5 for _ in CHANNEL_NAMES)
        return SkillFeatures(
            player_id=str(player_id),
            origin=origin,
            season=2021,
            rates=rates,
            sds=tuple(0.1 for _ in CHANNEL_NAMES),
            fallbacks=tuple(False for _ in CHANNEL_NAMES),
            league_rates=rates,
            covered_games=tuple(3 for _ in CHANNEL_NAMES),
            prior_appearances=3 if str(player_id) in {"1", "2", "3", "4", "5"} else 0,
            last_prior_team_id="A",
            in_prior_evidence_universe=str(player_id) in {"1", "2", "3", "4", "5"},
            arm_status="candidate_provisional_pre_cutoff",
        )


def test_walk_eval_day_ignores_future_player_opening_extras() -> None:
    """B1 regression: fitted-target opening lists must not add future players
    to an eval opening-day roster."""
    day0 = date(2021, 10, 19).toordinal()
    day10 = date(2021, 10, 29).toordinal()
    players = tuple(range(1, 12))
    dual = _tiny_dual(
        [day0, day10],
        seg_offense=[[1, 2, 3, 4, 5], [11, 2, 3, 4, 5]],
        seg_defense=[[6, 7, 8, 9, 10], [6, 7, 8, 9, 10]],
        players=players,
    )
    # Player 11 has exposure in the fitted 2021 targets but first APPEARS on
    # day10; the opening_needed list (fitted-target membership) includes 11.
    opening_needed = {day0: np.asarray([11], dtype=np.int64)}
    walk = walk_all_days(
        _FakeProvider(),  # type: ignore[arg-type]
        dual,
        first_day_ord=day0,
        last_day_ord=day10,
        eval_seasons=(2021,),
        opening_needed=opening_needed,
    )
    assert 11 not in walk[day0].needed_ids.tolist()
    # Once player 11 actually appears, they are in the roster (appearing flag).
    assert 11 in walk[day10].needed_ids.tolist()
    idx11 = walk[day10].needed_ids.tolist().index(11)
    assert bool(walk[day10].appearing[idx11]) is True
    assert bool(walk[day10].in_universe[idx11]) is False


def test_k0_future_player_gets_declared_fallback_zero() -> None:
    """B1 regression: a cohort player absent from the opening snapshot is
    counted as a future fallback (0), not silently rated from future data."""
    day0 = date(2021, 10, 19).toordinal()
    # Alternate orientations so every player reaches >=250 exposures per side.
    offs = [[1, 2, 3, 4, 5] if i % 2 == 0 else [6, 7, 8, 9, 10] for i in range(600)]
    defs = [[6, 7, 8, 9, 10] if i % 2 == 0 else [1, 2, 3, 4, 5] for i in range(600)]
    dual = _tiny_dual([day0] * 600, seg_offense=offs, seg_defense=defs, players=tuple(range(1, 11)))
    dual.y_pp100 = np.where(np.arange(600) % 2 == 0, 100.0, 140.0)
    base_off = {pid: 0.1 * pid for pid in range(1, 10)}
    base_def = {pid: -0.05 * pid for pid in range(1, 10)}
    cand_off = {pid: v + 0.01 for pid, v in base_off.items()}
    cand_def = {pid: v + 0.01 for pid, v in base_def.items()}
    # Player 10 is in the K0 cohort (>=250 exposures) but absent at opening.
    out = k0_compare(dual, base_off, base_def, cand_off, cand_def, 2021, draws=200, seed=535)
    assert out["available"] is True
    assert out["future_player_fallback_players"] == 1
    subgroup = out["future_player_subgroup"]
    assert subgroup["n"] == 1
    assert subgroup["delta_total_rmse_candidate_minus_control"] is not None
    assert "fallback 0" in subgroup["treatment"]


def test_dual_panel_rejects_unknown_weight_name() -> None:
    dual = _tiny_dual(
        [date(2021, 10, 19).toordinal()],
        seg_offense=[[1, 2, 3, 4, 5]],
        seg_defense=[[6, 7, 8, 9, 10]],
        players=tuple(range(1, 11)),
    )
    with pytest.raises(ValueError, match="unknown weights"):
        dual.panel("ft-aware-typo")
    with pytest.raises(ValueError, match="unknown weights"):
        dual.shares("")


def test_first_appearance_count_excludes_sentinel_never_appeared() -> None:
    """B2 regression: never-appeared (sentinel) players are not counted as
    first-appearing after opening; the field definition requires an actual
    regular appearance in the eval season."""
    opening = date(2021, 10, 19).toordinal()
    first_by_pos = np.asarray(
        [
            FIRST_APPEARANCE_SENTINEL,  # never appeared in season -> excluded
            opening + 30,  # first appeared after opening -> counted
            opening,  # appeared on opening day -> not after
            opening - 5,  # appeared before opening (impossible in-season) -> not counted
            FIRST_APPEARANCE_SENTINEL,  # sentinel again -> excluded
        ],
        dtype=np.int64,
    )
    assert count_first_appearance_after_opening(first_by_pos, opening) == 1
    assert (
        count_first_appearance_after_opening(
            np.full(3, FIRST_APPEARANCE_SENTINEL, dtype=np.int64), opening
        )
        == 0
    )


def test_import_touches_no_filesystem(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src)
    proc = subprocess.run(
        [sys.executable, "-c", "import bil.models.m12_impact_ftaware as m; print(m.VERSION)"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-impact-ftaware-issue-641-v1" in proc.stdout
    assert not list(tmp_path.iterdir())
