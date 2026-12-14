"""Issue #643 ARC placement tests: synthetic, filesystem-free regressions."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation.m12_arc_prior import (
    BOOTSTRAP_SEED,
    DEF_LEAF_IDX,
    DEV_CUTOFF,
    OFF_LEAF_IDX,
    PLACEMENT_CENTERED,
    EbvBySeason,
    centered_prior_fit,
    decayed_leaves_at,
    ebv_side_sums,
    extended_examples,
    fit_feature_prior,
    main,
    oof_residualization,
    shuffled_leaves,
    stale_leaves,
    step0_compare,
    validate_dev_fit_origin,
    validate_placement,
)
from bil.models.m12_ablations import (
    ARC_FROZEN_S_D,
    ARC_FROZEN_S_O,
    EbvGameRows,
    action_adjusted_examples,
    decayed_ebv_at,
)
from bil.models.m12_impact import CHANNEL_NAMES, PriorExample, prior_predict
from bil.models.m12_impact_ftaware import fit_priors_ftaware


def _examples(n: int = 40, *, seed: int = 7) -> list[PriorExample]:
    rng = np.random.default_rng(seed)
    out: list[PriorExample] = []
    for i in range(n):
        feats = rng.normal(0.5, 0.1, size=len(CHANNEL_NAMES))
        out.append(
            PriorExample(
                player_id=1000 + i,
                features=feats,
                target_off=float(feats[0] * 2.0 + rng.normal(0, 0.5)),
                target_def=float(feats[1] * 2.0 + rng.normal(0, 0.5)),
                exposure_off=1000.0,
                exposure_def=1000.0,
                prior_appearances=5,
                season=2019,
            )
        )
    return out


def _rows() -> EbvGameRows:
    # Player 1 made-shot conversion leaf; player 2 negative selection leaf.
    # A row exactly on the cutoff must be excluded (strictly earlier only).
    cutoff = date(2019, 10, 1).toordinal()
    day = np.asarray([cutoff - 30, cutoff - 30, cutoff], dtype=np.int64)
    pid = np.asarray([1, 2, 1], dtype=np.int64)
    leaves = np.zeros((3, 8), dtype=np.float64)
    leaves[0, 1] = 100.0  # o_shot_conversion for player 1
    leaves[1, 0] = -100.0  # o_shot_selection for player 2
    leaves[2, 1] = 10_000.0  # on-cutoff row: must not enter
    return EbvGameRows(
        day=day,
        player_id=pid,
        o_poss=np.asarray([100.0, 100.0, 100.0]),
        d_poss=np.asarray([100.0, 100.0, 100.0]),
        leaves=leaves,
    )


def test_validate_placement_one_at_a_time() -> None:
    assert validate_placement(PLACEMENT_CENTERED) == PLACEMENT_CENTERED
    with pytest.raises(ValueError, match="one at a time"):
        validate_placement("target_augmentation+centered_lineup_prior")
    with pytest.raises(ValueError, match="one at a time"):
        validate_placement("double_credit")


def test_dev_fit_origin_fail_closed() -> None:
    validate_dev_fit_origin(date(2021, 10, 1), stress=False)
    validate_dev_fit_origin(date(2022, 10, 18), stress=False)
    assert DEV_CUTOFF == date(2023, 7, 1)
    with pytest.raises(ValueError, match="not strictly before"):
        validate_dev_fit_origin(date(2023, 7, 1), stress=False)
    with pytest.raises(ValueError, match="not strictly before"):
        validate_dev_fit_origin(date(2023, 10, 1), stress=False)
    # Stress folds are labelled separately and bypass the dev gate.
    validate_dev_fit_origin(date(2023, 10, 1), stress=True)


def test_decayed_leaves_strictly_earlier_and_conserve() -> None:
    rows = _rows()
    cutoff = date(2019, 10, 1).toordinal()
    leaves = decayed_leaves_at(rows, [1, 2, 3], cutoff)
    off_sum, _def_sum = ebv_side_sums(leaves)
    off_direct, _ = decayed_ebv_at(rows, [1, 2, 3], cutoff)
    # Leaf sums reproduce the direct imported aggregation (no double credit).
    assert np.allclose(off_sum, off_direct, atol=1e-9)
    # On-cutoff row excluded: player 1 leaf is the shrunk 100-row value, not huge.
    assert abs(float(leaves[0, 1])) < 50.0
    # Inactive player falls back to zero.
    assert np.allclose(leaves[2], 0.0)
    # Possession-weighted leaf centering: equal o_poss -> weighted means ~0.
    assert abs(float(np.mean(leaves[:, 0]))) < 1e-9
    assert abs(float(np.mean(leaves[:, 1]))) < 1e-9
    # Ownership: conversion leaf belongs to player 1, selection leaf to player 2.
    assert float(leaves[0, 1]) > 0.0 > float(leaves[1, 1])
    assert float(leaves[1, 0]) < 0.0 < float(leaves[0, 0])


def test_target_augmentation_zero_weight_identity() -> None:
    examples = _examples()
    ebv_by_season = {2019: {1000 + i: (1.0, -1.0) for i in range(len(examples))}}
    same = action_adjusted_examples(examples, ebv_by_season, 0.0)
    assert [e.target_off for e in same] == [e.target_off for e in examples]
    assert [e.target_def for e in same] == [e.target_def for e in examples]
    adj = action_adjusted_examples(examples, ebv_by_season, 1.0)
    assert adj[0].target_off == pytest.approx(examples[0].target_off + ARC_FROZEN_S_O)
    assert adj[0].target_def == pytest.approx(examples[0].target_def - ARC_FROZEN_S_D)


def test_centered_zero_weight_identity_and_scales() -> None:
    examples = _examples()
    base = fit_priors_ftaware(examples, origin=date(2021, 10, 1), channel_mode="past_only_all")
    rng = np.random.default_rng(3)
    values = np.hstack(
        [rng.normal(0.5, 0.1, size=(12, len(CHANNEL_NAMES))), rng.normal(0, 1, size=(12, 8))]
    )
    base_off, base_def = prior_predict(base, values[:, : len(CHANNEL_NAMES)])
    zero = centered_prior_fit(base, weight=0.0)
    z_off, z_def = prior_predict(zero, values)
    assert np.array_equal(z_off, base_off)
    assert np.array_equal(z_def, base_def)
    full = centered_prior_fit(base, weight=1.0)
    assert full.off_model.features[-4:] == OFF_LEAF_IDX
    assert full.def_model.features[-4:] == DEF_LEAF_IDX
    assert np.allclose(full.off_model.coefficients[-4:], ARC_FROZEN_S_O)
    assert np.allclose(full.def_model.coefficients[-4:], ARC_FROZEN_S_D)
    # Skill block copied unchanged at weight 1 without OOF residualization.
    assert np.allclose(
        full.off_model.coefficients[: len(base.off_model.coefficients)], base.off_model.coefficients
    )
    f_off, _ = prior_predict(full, values)
    assert not np.allclose(f_off, base_off)


def test_centered_side_splits_hold_other_side_fixed() -> None:
    examples = _examples()
    base = fit_priors_ftaware(examples, origin=date(2021, 10, 1), channel_mode="past_only_all")
    rng = np.random.default_rng(4)
    values = np.hstack(
        [rng.normal(0.5, 0.1, size=(12, len(CHANNEL_NAMES))), rng.normal(0, 1, size=(12, 8))]
    )
    base_off, base_def = prior_predict(base, values[:, : len(CHANNEL_NAMES)])
    off_only = centered_prior_fit(base, weight=1.0, offense_only=True)
    assert np.allclose(off_only.def_model.coefficients[-4:], 0.0)
    o_off, o_def = prior_predict(off_only, values)
    assert np.array_equal(o_def, base_def)  # defense held at box baseline
    assert not np.allclose(o_off, base_off)
    def_only = centered_prior_fit(base, weight=1.0, defense_only=True)
    d_off, d_def = prior_predict(def_only, values)
    assert np.array_equal(d_off, base_off)
    assert not np.allclose(d_def, base_def)
    with pytest.raises(ValueError, match="one side at a time"):
        centered_prior_fit(base, weight=1.0, offense_only=True, defense_only=True)
    with pytest.raises(ValueError, match="must lie in"):
        centered_prior_fit(base, weight=1.5)


def test_feature_prior_zero_ebv_is_baseline_identity() -> None:
    examples = _examples()
    origin = date(2021, 10, 1)
    base = fit_priors_ftaware(examples, origin=origin, channel_mode="past_only_all")
    players = tuple(int(e.player_id) for e in examples)
    pos_of = {pid: i for i, pid in enumerate(players)}
    zero_ext = extended_examples(examples, {2019: np.zeros((len(players), 8))}, pos_of)
    feat = fit_feature_prior(zero_ext, origin=origin, channel_mode="past_only_all")
    assert feat.off_model.features[-4:] == OFF_LEAF_IDX
    assert feat.def_model.features[-4:] == DEF_LEAF_IDX
    assert np.allclose(feat.off_model.coefficients[-4:], 0.0, atol=1e-12)
    rng = np.random.default_rng(5)
    values = np.hstack(
        [rng.normal(0.5, 0.1, size=(10, len(CHANNEL_NAMES))), rng.normal(0, 5, size=(10, 8))]
    )
    b_off, b_def = prior_predict(base, values[:, : len(CHANNEL_NAMES)])
    f_off, f_def = prior_predict(feat, values)
    assert np.allclose(f_off, b_off, atol=1e-9)
    assert np.allclose(f_def, b_def, atol=1e-9)


def test_oof_residualization_and_zero_weight() -> None:
    examples = _examples()
    origin = date(2021, 10, 1)
    base = fit_priors_ftaware(examples, origin=origin, channel_mode="past_only_all")
    players = tuple(int(e.player_id) for e in examples)
    rng = np.random.default_rng(9)
    leaves = rng.normal(0, 1.0, size=(len(players), 8))
    ebv = EbvBySeason(leaves={2019: leaves}, openings={2019: 1}, player_ids=players)
    params = oof_residualization(examples, base, ebv)
    assert set(params) == {"offense", "defense"}
    for a, b in params.values():
        assert np.isfinite(a) and np.isfinite(b)
    # Synthetic EBV is independent of box prior -> slope statistically near zero
    # (finite-sample bound only; the identity assertion below is the real check).
    assert abs(params["offense"][1]) < 1.5
    values = np.hstack(
        [rng.normal(0.5, 0.1, size=(8, len(CHANNEL_NAMES))), rng.normal(0, 1, size=(8, 8))]
    )
    base_off, _ = prior_predict(base, values[:, : len(CHANNEL_NAMES)])
    zero = centered_prior_fit(base, weight=0.0, oof=params)
    z_off, _ = prior_predict(zero, values)
    assert np.array_equal(z_off, base_off)


def test_shuffled_and_stale_placebo_structure() -> None:
    a = np.arange(24, dtype=np.float64).reshape(3, 8)
    b = np.arange(100, 124, dtype=np.float64).reshape(3, 8)
    leaves = {2019: a, 2020: b}
    shuf = shuffled_leaves(leaves, seed=BOOTSTRAP_SEED)
    for season in (2019, 2020):
        assert sorted(map(tuple, shuf[season].tolist())) == sorted(
            map(tuple, leaves[season].tolist())
        )
    assert not np.array_equal(shuf[2019], a)
    stale = stale_leaves(leaves)
    assert np.array_equal(stale[2020], a)
    assert np.allclose(stale[2019], 0.0)


def test_step0_compare_tolerance() -> None:
    ok = step0_compare(-1.7875799435025141, -1.7875799435025141)
    assert ok["within_tolerance"] is True
    assert ok["delta_vs_published"] == pytest.approx(0.0)
    bad = step0_compare(-1.0, -1.7875799435025141)
    assert bad["within_tolerance"] is False


def test_ebv_side_sums_rejects_bad_shape() -> None:
    with pytest.raises(ValueError, match="shape"):
        ebv_side_sums(np.zeros((3, 4)))


def test_cli_refuses_repo_output_before_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Layout-robust guard (#639/#644 pattern): fires before input loading.

    The inside path derives from a fake-repo cwd, so this passes identically
    in a checkout and in a pip-installed layout; the data root does not
    exist, so a missing guard would raise FileNotFoundError instead.
    """
    import bil

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "out-643"
    missing = tmp_path / "no-such-data"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(missing),
                "--split-root",
                str(missing),
                "--ftaware-root",
                str(missing),
                "--action-ev-dir",
                str(missing),
                "--output-dir",
                str(inside),
            ]
        )
    assert not inside.exists()
    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "out-643-should-not-exist"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(missing),
                "--split-root",
                str(missing),
                "--ftaware-root",
                str(missing),
                "--action-ev-dir",
                str(missing),
                "--output-dir",
                str(inside_pkg),
            ]
        )
    assert not inside_pkg.exists()


def test_cli_refuses_existing_output_before_loading(tmp_path: Path) -> None:
    out = tmp_path / "already-there-643"
    out.mkdir()
    missing = tmp_path / "no-such-data"
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        main(
            [
                "--data-root",
                str(missing),
                "--split-root",
                str(missing),
                "--ftaware-root",
                str(missing),
                "--action-ev-dir",
                str(missing),
                "--output-dir",
                str(out),
            ]
        )


def test_import_touches_no_filesystem(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src)
    proc = subprocess.run(
        [sys.executable, "-c", "import bil.evaluation.m12_arc_prior as m; print(m.VERSION)"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-arc-prior-issue-643-v1" in proc.stdout
    assert not list(tmp_path.iterdir())
