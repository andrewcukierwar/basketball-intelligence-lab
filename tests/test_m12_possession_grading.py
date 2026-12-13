"""Issue #607 possession-grading fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from bil.models.m12_impact import build_panel
from bil.models.m12_possession_grading import (
    BIL_COMBINED,
    BIL_CONTEXT_MATCHED,
    CONTEXT_ONLY,
    PRIOR_ONLY,
    RESIDUAL_COMPONENT,
    TEAM_DAILY,
    TEN_ARM,
    TEN_ARM_BASE,
    RatingDay,
    _home_teams,
    _possession_seqs,
    _require_outside_repo,
    aggregate_game_margin,
    bil_fold_predictions,
    common_indices,
    context_matched_bil,
    fit_linear_recalibration,
    load_ratings_csv,
    main,
    possession_from_components,
    reconciliation_stats,
    summarize_shared,
    verdicts_from_summaries,
    walk_forward_calibrate,
)


def test_possession_from_components_hand_computed() -> None:
    # Two possessions; possession 0 has segments shares .25/.75, possession 1 one segment.
    seg_poss = np.array([0, 0, 1], dtype=np.int64)
    seg_share = np.array([0.25, 0.75, 1.0])
    off = np.array([[1.0, 2.0, 3.0, 4.0, 5.0], [0.0, 0.0, 0.0, 0.0, 10.0], [2.0] * 5])
    dfn = np.array([[1.0] * 5, [4.0] * 5, [1.0] * 5])
    intercept = np.array([100.0, 110.0])
    pred = possession_from_components(intercept, seg_poss, seg_share, off, dfn, 2)
    # p0: 100 + .25*(15-5) + .75*(10-20) = 100 + 2.5 - 7.5 = 95
    # p1: 110 + (10-5) = 115
    assert pred.tolist() == pytest.approx([95.0, 115.0])


def test_possession_from_components_sign_and_share_validation() -> None:
    seg_poss = np.array([0, 0], dtype=np.int64)
    with pytest.raises(ValueError, match="sum to one"):
        possession_from_components(
            np.array([0.0]),
            seg_poss,
            np.array([0.25, 0.25]),
            np.ones((2, 5)),
            np.ones((2, 5)),
            1,
        )
    with pytest.raises(ValueError, match="non-finite"):
        possession_from_components(
            np.array([np.nan]),
            np.array([0]),
            np.array([1.0]),
            np.ones((1, 5)),
            np.ones((1, 5)),
            1,
        )


def test_common_indices_intersection_and_duplicates_fail_closed() -> None:
    left, right = common_indices([(1, 1), (1, 2), (2, 1)], [(2, 1), (1, 2), (9, 9)])
    assert left.tolist() == [1, 2]
    assert right.tolist() == [1, 0]
    with pytest.raises(ValueError, match="duplicates"):
        common_indices([(1, 1), (1, 1)], [(1, 1)])
    with pytest.raises(ValueError, match="duplicates"):
        common_indices([(1, 1)], [(1, 1), (1, 1)])
    with pytest.raises(ValueError, match="no shared keys"):
        common_indices([(1, 1)], [(2, 2)])


def test_fit_linear_recalibration_and_identity_fallback() -> None:
    pred = np.array([0.0, 1.0, 2.0, 3.0])
    y = 5.0 + 2.0 * pred
    a, b = fit_linear_recalibration(y, pred)
    assert (a, b) == pytest.approx((5.0, 2.0))
    assert fit_linear_recalibration(y, np.ones(4)) == (0.0, 1.0)
    assert fit_linear_recalibration(y[:1], pred[:1]) == (0.0, 1.0)


def _walk_fixture(
    n_weeks: int = 6, per_week: int = 10
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    known: list[int] = []
    week: list[int] = []
    pred: list[float] = []
    y: list[float] = []
    base = date(2023, 10, 23).toordinal()  # a Monday
    for w in range(n_weeks):
        for i in range(per_week):
            day = base + 7 * w + (i % 5)
            known.append(day)
            week.append(base + 7 * w)
            p = float(i - 4)
            pred.append(p)
            y.append(3.0 + 1.5 * p)  # exact linear truth, same every week
    return (
        np.array(y),
        np.array(pred),
        np.array(known, dtype=np.int64),
        np.array(week, dtype=np.int64),
    )


def test_walk_forward_uses_only_strictly_earlier_rows() -> None:
    y, pred, known, week = _walk_fixture()
    out, params = walk_forward_calibrate(y, pred, known, week, min_train=10)
    weeks_sorted = sorted(params)
    first = weeks_sorted[0]
    assert params[first]["fallback_identity"] is True  # no earlier rows
    assert params[first]["train_n"] == 0
    second = weeks_sorted[1]
    assert params[second]["train_n"] == 10
    assert params[second]["intercept"] == pytest.approx(3.0)
    assert params[second]["slope"] == pytest.approx(1.5)
    assert out[week == second].tolist() == pytest.approx(y[week == second].tolist())
    # Future mutation invariance: poison every row from week index 3 onward;
    # earlier weeks' calibrated predictions and parameters must not change.
    y2 = y.copy()
    late = week >= weeks_sorted[3]
    y2[late] = 9999.0
    out2, params2 = walk_forward_calibrate(y2, pred, known, week, min_train=10)
    early = week < weeks_sorted[3]
    assert out2[early].tolist() == pytest.approx(out[early].tolist())
    assert params2[weeks_sorted[2]] == params[weeks_sorted[2]]


def test_aggregate_game_margin_and_reconciliation_hand_computed() -> None:
    pred = np.array([100.0, 200.0, 50.0, 150.0])
    sign = np.array([1.0, -1.0, 1.0, 1.0])
    games = np.array([7, 7, 9, 9], dtype=np.int64)
    agg = aggregate_game_margin(pred, sign, games)
    # game 7: (100-200)/100 = -1 ; game 9: (50+150)/100 = 2
    assert agg == pytest.approx({7: -1.0, 9: 2.0})
    stats = reconciliation_stats(agg, {7: -1.5, 9: 2.0})
    assert stats["n_games"] == 2
    assert stats["mean_gap"] == pytest.approx(0.25)
    assert stats["mae_gap"] == pytest.approx(0.25)
    assert stats["correlation"] == pytest.approx(1.0)
    with pytest.raises(ValueError, match=r"\+/-1"):
        aggregate_game_margin(pred, np.array([1.0, 0.0, 1.0, 1.0]), games)


def _mini_panel_and_ratings(
    missing_player: bool = False,
) -> tuple[object, dict[tuple[int, int], RatingDay]]:
    # Players 101..110; two possessions on 2023-10-24 (ordinal known below).
    players = tuple(range(101, 111))
    day = date(2023, 10, 24)
    seg_poss = np.array([0, 0, 1], dtype=np.int64)
    seg_share = np.array([0.5, 0.5, 1.0])
    seg_off = np.array(
        [
            [101, 102, 103, 104, 105],
            [106, 107, 108, 109, 110],
            [101, 102, 103, 104, 105],
        ],
        dtype=np.int64,
    )
    seg_def = np.array(
        [
            [106, 107, 108, 109, 110],
            [101, 102, 103, 104, 105],
            [106, 107, 108, 109, 110],
        ],
        dtype=np.int64,
    )
    panel = build_panel(
        player_ids=players,
        season=np.array([2023, 2023], dtype=np.int64),
        known_ord=np.array([day.toordinal(), day.toordinal()], dtype=np.int64),
        game_code=np.array([555, 555], dtype=np.int64),
        regular=np.array([True, True]),
        y_pp100=np.array([100.0, 200.0]),
        offense_team=np.array(["H", "A"], dtype=object),
        defense_team=np.array(["A", "H"], dtype=object),
        stable=np.array([True, True]),
        seg_possession=seg_poss,
        seg_share=seg_share,
        seg_offense=seg_off,
        seg_defense=seg_def,
    )
    values: dict[int, tuple[float, float, float, float, float, float]] = {}
    for pid in players:
        if missing_player and pid == 110:
            continue
        # off=2, def=1, prior_off=0.5, prior_def=0.25, resid_off=1.5, resid_def=0.75
        values[pid] = (2.0, 1.0, 0.5, 0.25, 1.5, 0.75)
    ratings = {(2023, day.toordinal()): RatingDay(values=values, intercept=100.0)}
    return panel, ratings


def test_bil_fold_predictions_algebra_and_prior_identity() -> None:
    panel, ratings = _mini_panel_and_ratings()
    out = bil_fold_predictions(panel, 2023, ratings)  # type: ignore[arg-type]
    # combined: 100 + (5*2 - 5*1) = 105 (shares sum to 1 per possession)
    assert out["combined"].tolist() == pytest.approx([105.0, 105.0])
    # prior-only: 100 + (5*0.5 - 5*0.25) = 101.25 ; residual comp: 100 + (5*1.5-5*0.75)=103.75
    assert out["prior_component"].tolist() == pytest.approx([101.25, 101.25])
    assert out["residual_component"].tolist() == pytest.approx([103.75, 103.75])
    # components partition the centered effects: combined - I = (prior - I) + (resid - I)
    assert float(out["combined"][0]) - 100.0 == pytest.approx(
        (float(out["prior_component"][0]) - 100.0) + (float(out["residual_component"][0]) - 100.0)
    )
    assert out["support"].tolist() == [True, True]


def test_bil_fold_predictions_missing_player_loses_support() -> None:
    panel, ratings = _mini_panel_and_ratings(missing_player=True)
    out = bil_fold_predictions(panel, 2023, ratings)  # type: ignore[arg-type]
    # Player 110 appears in both possessions' segments with positive share.
    assert out["support"].tolist() == [False, False]


def test_summarize_shared_level_free_and_contrasts() -> None:
    y, pred, known, week = _walk_fixture(n_weeks=8, per_week=20)
    game = (known - known.min()) % 37 + 1000
    base = np.full_like(y, 100.0)
    preds = {
        BIL_COMBINED: y.copy(),  # perfect (scalar intercept 100 built into this fixture)
        # combined (=y) carries intercept 100, so its signal is y-100; on base=100 it is exact.
        BIL_CONTEXT_MATCHED: context_matched_bil(base, y.copy(), np.full_like(y, 100.0)),
        CONTEXT_ONLY: base.copy(),
        TEN_ARM: pred + 50.0,  # shifted/scaled version of the same signal
        TEN_ARM_BASE: pred + 50.0,
        PRIOR_ONLY: pred + 50.0,
        RESIDUAL_COMPONENT: pred + 50.0,
        TEAM_DAILY: pred + 50.0,
    }
    summary = summarize_shared(
        y, preds, known, week, game.astype(np.int64), draws=200, seed=535, min_train=20
    )
    assert summary["arms"][BIL_COMBINED]["mse"] == pytest.approx(0.0)
    assert summary["arms"][BIL_CONTEXT_MATCHED]["mse"] == pytest.approx(0.0)
    assert summary["arms"][CONTEXT_ONLY]["level_free_mse"] > 0
    assert summary["arms"][TEN_ARM]["level_free_mse"] > 0
    # Primary contrast is context-matched; the uncodmatched contrast is secondary.
    contrast = summary["contrasts"]["bil548_context_matched_minus_ten_arm_possession"]
    assert contrast["delta_level_free_mse"] < 0
    assert contrast["delta_level_free_week_ci95"][1] < 0
    assert "bil548_combined_minus_ten_arm_possession" in summary["contrasts"]
    # Walk-forward recalibration repairs the affine arm after the first pool exists.
    assert (
        summary["arms"][TEN_ARM]["walk_forward_calibrated"]["mse"] < summary["arms"][TEN_ARM]["mse"]
    )


def _contrast(delta: float, lo: float, hi: float) -> dict[str, object]:
    return {
        "bil548_context_matched_minus_ten_arm_possession": {
            "delta_level_free_mse": delta,
            "delta_level_free_week_ci95": [lo, hi],
        }
    }


def test_verdicts_from_summaries_branches() -> None:
    both_neg = {
        "gold_2023_24": {"contrasts": _contrast(-10.0, -20.0, -1.0)},
        "gold_2024_25": {"contrasts": _contrast(-5.0, -9.0, -0.5)},
    }
    out = verdicts_from_summaries(both_neg)
    assert out["verdict"].startswith("bil548_context_matched_level_free_advantage")
    assert out["adoption"].startswith("none_measurement_only")
    both_pos = {
        "gold_2023_24": {"contrasts": _contrast(10.0, 1.0, 20.0)},
        "gold_2024_25": {"contrasts": _contrast(5.0, 0.5, 9.0)},
    }
    assert verdicts_from_summaries(both_pos)["verdict"].startswith(
        "ten_arm_level_free_advantage_over_bil548_context_matched"
    )
    mixed = {
        "gold_2023_24": {"contrasts": _contrast(-10.0, -20.0, 1.0)},
        "gold_2024_25": {"contrasts": _contrast(-5.0, -9.0, -0.5)},
    }
    assert verdicts_from_summaries(mixed)["verdict"].startswith(
        "level_free_shared_key_grading_inconclusive"
    )


def test_context_matched_bil_algebra_hand_computed() -> None:
    # base (matched_hca) replaces the #548 scalar intercept; player signal kept.
    base = np.array([112.0, 113.0])
    combined = np.array([105.0, 95.0])  # includes scoring intercept 100
    intercept = np.array([100.0, 100.0])
    out = context_matched_bil(base, combined, intercept)
    # signals +5 and -5 on bases 112/113
    assert out.tolist() == pytest.approx([117.0, 108.0])
    # Identity: context-matched minus context-only equals combined minus intercept.
    assert (out - base).tolist() == pytest.approx((combined - intercept).tolist())
    with pytest.raises(ValueError, match="misaligned"):
        context_matched_bil(base, combined[:1], intercept)
    with pytest.raises(ValueError, match="non-finite"):
        context_matched_bil(np.array([np.nan, 1.0]), combined, intercept)


def test_bil_fold_predictions_returns_intercept_signal_split() -> None:
    panel, ratings = _mini_panel_and_ratings()
    out = bil_fold_predictions(panel, 2023, ratings)  # type: ignore[arg-type]
    assert out["intercept"].tolist() == pytest.approx([100.0, 100.0])
    signal = np.asarray(out["combined"]) - np.asarray(out["intercept"])
    assert signal.tolist() == pytest.approx([5.0, 5.0])


def test_cli_refuse_overwrite_and_outside_repo(tmp_path: object) -> None:
    from pathlib import Path

    tmp = Path(str(tmp_path))  # type: ignore[arg-type]
    existing = tmp / "evidence.json"
    existing.write_text("{}", encoding="utf-8")
    argv = [
        "--data-root",
        str(tmp),
        "--split-root",
        str(tmp),
        "--ratings-csv",
        str(tmp / "ratings.csv"),
        "--evidence-548",
        str(tmp / "evidence548.json"),
        "--reference-fixture",
        str(tmp / "fixture"),
        "--output",
        str(existing),
    ]
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        main(argv)
    # Inside-repo derivation from the module's own location (layout-independent:
    # checkout root locally, install root in the wheel layout - never cwd).
    import bil.models.m12_possession_grading as grading_module

    module_root = Path(grading_module.__file__).resolve().parents[3]
    with pytest.raises(ValueError, match="outside the repository"):
        _require_outside_repo(module_root / "evidence-inside-repo.json")


def test_load_ratings_csv_sha_fail_closed(tmp_path: object) -> None:
    import hashlib
    from pathlib import Path

    tmp = Path(str(tmp_path))  # type: ignore[arg-type]
    header = (
        "player_id,origin_date,season_start_year,off_per100,def_per100,prior_off_per100,"
        "prior_def_per100,residual_off_per100,residual_def_per100,scoring_intercept_per100\n"
    )
    day = date(2023, 10, 24).isoformat()
    good = (
        header
        + f"101,{day},2023,2,1,0.5,0.25,1.5,0.75,100\n102,{day},2023,3,1,0.5,0.25,1.5,0.75,100\n"
    )
    path = tmp / "ratings.csv"
    path.write_text(good, encoding="utf-8")
    sha = hashlib.sha256(good.encode()).hexdigest()
    parsed = load_ratings_csv(path, expected_sha256=sha)
    assert parsed[(2023, date(2023, 10, 24).toordinal())].intercept == pytest.approx(100.0)
    with pytest.raises(ValueError, match="differs from pin"):
        load_ratings_csv(path, expected_sha256="0" * 64)
    bad = (
        header
        + f"101,{day},2023,2,1,0.5,0.25,1.5,0.75,100\n102,{day},2023,3,1,0.5,0.25,1.5,0.75,99\n"
    )
    path.write_text(bad, encoding="utf-8")
    bad_sha = hashlib.sha256(bad.encode()).hexdigest()
    with pytest.raises(ValueError, match="non-constant scoring intercept"):
        load_ratings_csv(path, expected_sha256=bad_sha)


def test_possession_seqs_reconstruction_unit(tmp_path: object) -> None:
    from pathlib import Path

    import pyarrow as pa
    import pyarrow.parquet as pq

    tmp = Path(str(tmp_path))  # type: ignore[arg-type]
    day = date(2023, 10, 24)
    panel = build_panel(
        player_ids=tuple(range(101, 111)),
        season=np.array([2023, 2023], dtype=np.int64),
        known_ord=np.array([day.toordinal(), day.toordinal()], dtype=np.int64),
        game_code=np.array([555, 555], dtype=np.int64),
        regular=np.array([True, True]),
        y_pp100=np.array([200.0, 300.0]),
        offense_team=np.array(["H", "A"], dtype=object),
        defense_team=np.array(["A", "H"], dtype=object),
        stable=np.array([True, True]),
        seg_possession=np.array([0, 1], dtype=np.int64),
        seg_share=np.array([1.0, 1.0]),
        seg_offense=np.array(
            [[101, 102, 103, 104, 105], [106, 107, 108, 109, 110]], dtype=np.int64
        ),
        seg_defense=np.array(
            [[106, 107, 108, 109, 110], [101, 102, 103, 104, 105]], dtype=np.int64
        ),
    )
    split_dir = tmp / "2023-24"
    split_dir.mkdir(parents=True)
    # Rows deliberately out of order; seq 9 has two segments (cp 1 + 2).
    table = pa.table(
        {
            "game_id": [555, 555, 555],
            "stream_revision": [1, 1, 1],
            "possession_seq": [9, 7, 9],
            "game_date": [day, day, day],
            "observed_date": [day, day, day],
            "control_points": [1, 2, 2],
        }
    )
    pq.write_table(table, split_dir / "possession_segment.parquet")
    seq = _possession_seqs(tmp, (2023,), panel)  # type: ignore[arg-type]
    assert seq.tolist() == [7, 9]


def test_home_teams_resolves_registration_from_foreign_cwd(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Self-contained foreign-root fixture: identical in checkout and wheel layouts.

    Builds ``<root>/docs/research/expanded-rapm-cohort-v1.json`` (minimal valid
    registration, pin monkeypatched in the luck namespace) with the data root at
    ``<root>/data``, then runs from an unrelated cwd. Resolution must succeed via
    the data-root ancestor walk alone - no checkout/package/cwd reachability.
    """
    import hashlib
    import json
    from pathlib import Path

    import pyarrow as pa
    import pyarrow.parquet as pq

    import bil.models.lebron.luck as luck

    tmp = Path(str(tmp_path))  # type: ignore[arg-type]
    root = tmp / "foreign-root"
    registration = root / "docs" / "research" / "expanded-rapm-cohort-v1.json"
    registration.parent.mkdir(parents=True)
    payload = json.dumps(
        {
            "nested_cohorts": {"conditional_16": {"seasons": [2023]}},
            "seasons": [
                {
                    "year": 2023,
                    "label": "unused-manifest-label",
                    "pilot_build": "unused-manifest-build",
                    "pilot_manifest_sha256": "0" * 64,
                    "row_set": "unused-row-set",
                    "row_manifest_sha256": "1" * 64,
                }
            ],
        },
        sort_keys=True,
    ).encode()
    registration.write_bytes(payload)
    monkeypatch.setattr(luck, "REGISTRATION_SHA256", hashlib.sha256(payload).hexdigest())
    # season_sources appends the pinned 2023 source after the manifest entry and
    # _home_teams keeps the last source per year, so the pin's label/build win.
    pin = luck.SEASON_PINS[2023]  # type: ignore[attr-defined]
    data_root = root / "data"
    game_dir = data_root / "processed" / pin.label / pin.pilot_build
    game_dir.mkdir(parents=True)
    table = pa.table(
        {
            "game_id": ["0022300001", "0022300001", "0022300002"],
            "revision": [1, 2, 1],
            "home_team_id": ["111", "999", "222"],
        }
    )
    pq.write_table(table, game_dir / "game.parquet")
    elsewhere = tmp / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)  # foreign cwd: no registration reachable from cwd
    homes = _home_teams(data_root, (2023,))
    assert homes == {22300001: 999, 22300002: 222}  # max revision wins
