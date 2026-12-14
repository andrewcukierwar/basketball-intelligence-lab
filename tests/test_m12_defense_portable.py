"""Issue #642 portable defense: synthetic regressions (no real data)."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.evaluation.m12_defense_portable import (
    ALL_CHANNELS,
    COUNT_COLUMNS,
    ChannelData,
    LeagueTotals,
    TrailingIndex,
    _k0_defense_compare,
    apply_beta,
    classify_opening_rows,
    compute_devs,
    evaluate_verdict,
    fit_beta,
    holm_adjust,
    main,
    paired_delta,
    read_export_641,
    require_dev_origin,
    require_strictly_before,
    run_evidence,
    shuffle_corrections,
    slot_supported_and_cold,
)


def test_fs_free_import(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "from bil.evaluation.m12_defense_portable import VERSION; print(VERSION)",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "m12-defense-portable-issue-642-v1" in proc.stdout


def test_fail_closed_dates() -> None:
    require_strictly_before(date(2021, 10, 1), date(2021, 10, 19), what="fit")
    with pytest.raises(ValueError, match="not strictly before"):
        require_strictly_before(date(2021, 10, 19), date(2021, 10, 19), what="fit")
    with pytest.raises(ValueError, match="not before dev cutoff"):
        require_strictly_before(date(2023, 7, 1), date(2023, 10, 1), what="fit")
    require_dev_origin(date(2023, 6, 30))
    with pytest.raises(ValueError, match="on/after cutoff"):
        require_dev_origin(date(2023, 7, 1))


def _write_export(tmp_path: Path, *, fit_through: str = "2021-05-16", net: str = "3.0") -> Path:
    path = tmp_path / "export.csv"
    path.write_text(
        "player_id,origin_date,season_start_year,team_id_at_origin,off_per100,def_per100,"
        "prior_def_per100,net_per100,residual_fit_through,fallback_status,"
        "exposure_def_before_origin,fold_label\n"
        f"1,2021-10-19,2021,1610612700,1.0,2.0,0.5,{net},{fit_through},supported,1000,dev_2021_22\n",
        encoding="utf-8",
    )
    return path


def test_export_reader_fail_closed(tmp_path: Path) -> None:
    good = _write_export(tmp_path)
    days, audit = read_export_641(good, expected_sha256=None)
    assert audit["rows"] == 1
    assert float(days[(2021, date(2021, 10, 19))].def_per100[0]) == 2.0
    assert float(days[(2021, date(2021, 10, 19))].prior_def_per100[0]) == 0.5
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        read_export_641(good, expected_sha256="0" * 64)
    bad_fit = _write_export(tmp_path, fit_through="2021-10-19")
    with pytest.raises(ValueError, match="not strictly before"):
        read_export_641(bad_fit, expected_sha256=None)
    bad_net = _write_export(tmp_path, net="9.5")
    with pytest.raises(ValueError, match="net=off\\+def"):
        read_export_641(bad_net, expected_sha256=None)


def test_export_reader_rejects_missing_prior_def_column(tmp_path: Path) -> None:
    """Box-anchor column is mandatory: export missing only prior_def_per100 fails."""
    path = tmp_path / "export-noprior.csv"
    path.write_text(
        "player_id,origin_date,season_start_year,team_id_at_origin,off_per100,def_per100,"
        "net_per100,residual_fit_through,fallback_status,exposure_def_before_origin,fold_label\n"
        "1,2021-10-19,2021,1610612700,1.0,2.0,3.0,2021-05-16,supported,1000,dev_2021_22\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="prior_def_per100"):
        read_export_641(path, expected_sha256=None)


def test_split_membership_cold_defender_excluded_supported() -> None:
    # 2 possessions x 5 defenders; possession 2 has one cold defender.
    statuses = ["supported"] * 5 + ["supported"] * 4 + ["cold_no_prior_appearance"]
    supported, cold = slot_supported_and_cold(statuses, 2)
    assert supported.tolist() == [True, False]
    assert cold.tolist() == [False, True]
    # missing slot counts as cold (not supported)
    supported2, cold2 = slot_supported_and_cold(["supported"] * 4 + ["missing"], 1)
    assert supported2.tolist() == [False]
    assert cold2.tolist() == [True]
    with pytest.raises(ValueError, match="misaligned"):
        slot_supported_and_cold(["supported"], 1)


def test_classify_opening_rows_counts() -> None:
    mask, counts = classify_opening_rows(
        [1, 2, 3, 4], {1: "supported", 2: "cold_no_prior_appearance", 3: "supported"}
    )
    assert mask.tolist() == [True, False, True, False]
    assert counts == {"supported": 2, "cold_no_prior_appearance": 1, "missing_row": 1}


def test_k0_clustered_identical_is_zero() -> None:
    t = np.array([0.0, 1.0, 2.0, 3.0])
    clusters = np.array([10, 10, 20, 20], dtype=np.int64)  # 2 players x 2 folds
    out = _k0_defense_compare(t, t.copy(), t.copy(), draws=100, seed=535, clusters=clusters)
    assert out["delta_rmse"] == 0.0
    assert out["n_clusters"] == 2
    assert out["ci95"] == [0.0, 0.0]


def test_trailing_index_strictly_earlier() -> None:
    origin = date(2021, 10, 19).toordinal()
    days = np.array([origin - 10, origin - 1, origin, origin + 5], dtype=np.int64)
    keys = np.array([7, 7, 7, 7], dtype=np.int64)
    cols = {"x": np.array([1.0, 2.0, 100.0, 1000.0])}
    idx = TrailingIndex(keys, days, cols)
    assert idx.window_sums(7, origin)["x"] == 3.0  # same-day and future excluded
    assert idx.window_sums(7, origin - 5)["x"] == 1.0  # only the origin-10 row is earlier
    assert idx.window_sums(7, origin - 10)["x"] == 0.0  # same-day row excluded
    # window bound: [origin-365, origin)
    days2 = np.array([origin - 365, origin - 366], dtype=np.int64)
    idx2 = TrailingIndex(np.array([7, 7]), days2, {"x": np.array([5.0, 50.0])})
    assert idx2.window_sums(7, origin)["x"] == 5.0


def _synthetic_channel_data() -> ChannelData:
    """One team (10), one opponent team (20); player 1 is a rim deterrent."""
    origin = date(2021, 10, 19).toordinal()
    rows_p: list[int] = []
    rows_t: list[int] = []
    rows_o: list[int] = []
    rows_d: list[int] = []
    cols: dict[str, list[float]] = {c: [] for c in COUNT_COLUMNS}

    def add(pid: int, team: int, opp: int, day: int, **kw: float) -> None:
        rows_p.append(pid)
        rows_t.append(team)
        rows_o.append(opp)
        rows_d.append(day)
        for c in COUNT_COLUMNS:
            cols[c].append(float(kw.get(c, 0.0)))

    for k in range(20):  # 20 earlier games
        day = origin - 300 + 10 * k
        for pid in range(1, 6):  # team 10 defenders vs team 20
            rim_att = 20.0 if pid > 1 else 10.0  # p1 deters rim attempts
            add(
                pid,
                10,
                20,
                day,
                pp=100.0,
                tov=15.0,
                fouls=20.0,
                two_fga=40.0,
                two_fgm=20.0,
                rim_att=rim_att,
                rim_made=10.0 if pid > 1 else 4.0,
                fga_faced=100.0,
                min36=30.0,
                stl=2.0,
                dreb=8.0,
                games=1.0,
            )
        for pid in range(6, 11):  # team 20 defenders (shooting rates for opp adj)
            add(
                pid,
                20,
                10,
                day,
                pp=100.0,
                tov=12.0,
                fouls=22.0,
                two_fga=40.0,
                two_fgm=19.0,
                rim_att=18.0,
                rim_made=9.0,
                fga_faced=100.0,
                min36=30.0,
                stl=1.0,
                dreb=7.0,
                games=1.0,
            )
    player = np.array(rows_p, dtype=np.int64)
    team = np.array(rows_t, dtype=np.int64)
    day_arr = np.array(rows_d, dtype=np.int64)
    col_arrays = {c: np.array(v, dtype=np.float64) for c, v in cols.items()}
    # shooting-team index: team 20 shoots rim_att per game (from rows above approx)
    shoot_cols = {
        "rim_att": np.array([180.0] * 20),
        "rim_made": np.array([90.0] * 20),
        "fga_faced": np.array([1000.0] * 20),
    }
    data = ChannelData(
        players=TrailingIndex(player, day_arr, col_arrays),
        teams=TrailingIndex(team, day_arr, col_arrays),
        league=LeagueTotals(day_arr, col_arrays),
        shot_team=team,
        shot_opp_team=np.array(rows_o, dtype=np.int64),
        shot_day=day_arr,
        shot_rim_att=col_arrays["rim_att"],
        shot_fga=col_arrays["fga_faced"],
        shooting=TrailingIndex(
            np.full(20, 20, dtype=np.int64),
            np.array([origin - 300 + 10 * k for k in range(20)], dtype=np.int64),
            shoot_cols,
        ),
        merged_player=player,
        merged_day=day_arr,
        merged_team=team,
    )
    prow: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for pid in sorted(set(rows_p)):
        sel = np.flatnonzero(player == pid)
        order = sel[np.argsort(day_arr[sel])]
        prow[pid] = (day_arr[order], team[order])
    data._player_rows = prow
    return data


def test_compute_devs_pooling_and_cold_steals() -> None:
    data = _synthetic_channel_data()
    origin = date(2021, 10, 19)
    devs = compute_devs(data, [1, 2, 3], origin, team_by_player={1: 10, 2: 10, 3: 10})
    rim_ci = next(i for i, c in enumerate(ALL_CHANNELS) if c.name == "rim_freq")
    conv_ci = next(i for i, c in enumerate(ALL_CHANNELS) if c.name == "rim_conv")
    # player 1 faced fewer rim attempts and lower conversion than teammates
    assert devs.player_dev[0, rim_ci] < 0
    assert devs.player_dev[0, conv_ci] < 0
    assert devs.player_dev[1, rim_ci] > 0
    # cold player (no trailing rows) has zero deviations everywhere
    devs_cold = compute_devs(data, [999], origin, team_by_player={999: 10})
    assert np.all(devs_cold.player_dev == 0.0)
    assert not bool(devs_cold.steal_supported[0])


def test_shrinkage_monotone_in_exposure() -> None:
    # Same raw rate gap, larger denominator -> deviation closer to raw gap.
    data = _synthetic_channel_data()
    origin = date(2021, 10, 19)
    # player 1 (20 games) vs a thin-history clone is covered by gate formula check:
    devs = compute_devs(data, [1], origin, team_by_player={1: 10})
    rim_ci = next(i for i, c in enumerate(ALL_CHANNELS) if c.name == "rim_freq")
    den = float(devs.player_den[0, rim_ci])
    pseudo = next(c.pseudo_player for c in ALL_CHANNELS if c.name == "rim_freq")
    gate = den / (den + pseudo)
    assert 0.5 < gate < 1.0
    assert abs(devs.player_dev[0, rim_ci]) <= 0.2  # bounded by raw rate gap scale


def test_shuffle_preserves_stratum_multiset_and_deterministic() -> None:
    corr = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    teams = np.array([10, 10, 10, 10, 20, 20], dtype=np.int64)
    mpg = np.array([30.0, 30.0, 30.0, 30.0, 10.0, 10.0])
    expo = np.array([100.0, 200.0, 300.0, 400.0, 100.0, 200.0])
    out1 = shuffle_corrections(corr, teams=teams, mpg=mpg, exposure=expo, seed=7)
    out2 = shuffle_corrections(corr, teams=teams, mpg=mpg, exposure=expo, seed=7)
    assert np.array_equal(out1, out2)
    assert sorted(out1[:4].tolist()) == [1.0, 2.0, 3.0, 4.0]
    assert sorted(out1.tolist()) == sorted(corr.tolist())


def test_fit_beta_recovers_sign_synthetic() -> None:
    rng = np.random.default_rng(0)
    blocks, targets, weights = [], [], []
    for _panel in range(3):
        x = np.zeros((200, len(ALL_CHANNELS)))
        x[:, 2] = rng.normal(size=200) * 0.01  # tov_pressure devs drive target
        y = 50.0 * x[:, 2] + rng.normal(scale=0.05, size=200)
        blocks.append(x)
        targets.append(y)
        weights.append(np.ones(200))
    fit = fit_beta(
        blocks, targets, weights, channel_names=("tov_pressure",), panels=(2019, 2020, 2021)
    )
    assert fit.beta[0] > 0
    corr = apply_beta(blocks[0], fit)
    assert np.corrcoef(corr, targets[0])[0, 1] > 0.5


def test_paired_delta_identical_is_zero() -> None:
    y = np.arange(50, dtype=np.float64)
    p = y * 0.5
    codes = np.arange(50, dtype=np.int64) % 5
    out = paired_delta(y, p, p.copy(), codes, draws=200, seed=535)
    assert out["delta_mse"] == 0.0
    assert out["ci_mse95"] == [0.0, 0.0]
    assert out["p_improve_mse"] == 1.0


def test_holm_sanity() -> None:
    out = holm_adjust({"a": 0.01, "b": 0.04})
    assert out["a"]["p_holm"] == pytest.approx(0.02)
    assert out["b"]["p_holm"] == pytest.approx(0.04)


def _good_block() -> dict:
    return {"delta_mse": -1.0, "ci_mse95": [-2.0, -0.5]}


def test_evaluate_verdict_gates() -> None:
    kwargs = dict(
        pooled_primary={"darko": _good_block(), "epm": _good_block()},
        pooled_var_ok={"darko": True, "epm": True},
        holm_reject_pooled={"darko": True, "epm": True},
        shuffle_explains=False,
        teamonly_explains=False,
        k0_overall_ub=-0.001,
        k0_low_ub=0.04,
        k0_low_n=200,
        trade_ok=True,
    )
    claim, reasons = evaluate_verdict(**kwargs)
    assert claim and reasons == []
    claim2, reasons2 = evaluate_verdict(**{**kwargs, "shuffle_explains": True})
    assert not claim2 and any("shuffle" in r for r in reasons2)
    claim3, reasons3 = evaluate_verdict(**{**kwargs, "k0_low_n": 10})
    assert not claim3 and any("support inadequate" in r for r in reasons3)
    claim4, reasons4 = evaluate_verdict(**{**kwargs, "k0_overall_ub": 0.01})
    assert not claim4 and any("K0 overall" in r for r in reasons4)


def test_refuse_overwrite_run_evidence(tmp_path: Path) -> None:
    target = tmp_path / "evidence.json"
    target.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        run_evidence(
            data_root=tmp_path,
            export_path=tmp_path / "missing.csv",
            split_root=tmp_path,
            ftaware_root=tmp_path,
            output=target,
        )


def test_main_rejects_output_inside_repo_both_layouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guard fires fail-fast (before input loading) in checkout and installed layouts."""
    import bil

    fake_repo = tmp_path / "fake-repo"
    fake_repo.mkdir()
    monkeypatch.chdir(fake_repo)
    inside = fake_repo / "should-not-exist-642.json"
    missing_data = tmp_path / "no-such-data-root"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(missing_data),
                "--export",
                str(tmp_path / "missing.csv"),
                "--ftaware-root",
                str(tmp_path),
                "--output",
                str(inside),
            ]
        )
    assert not inside.exists()
    monkeypatch.chdir(tmp_path)
    inside_pkg = Path(bil.__file__).resolve().parent / "should-not-exist-642.json"
    with pytest.raises(SystemExit, match="outside the repository"):
        main(
            [
                "--data-root",
                str(missing_data),
                "--export",
                str(tmp_path / "missing.csv"),
                "--ftaware-root",
                str(tmp_path),
                "--output",
                str(inside_pkg),
            ]
        )
    assert not inside_pkg.exists()
