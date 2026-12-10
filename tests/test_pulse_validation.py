from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pytest

from bil.evaluation import m11_inputs, m11_run
from bil.evaluation.m11_ratings import from_records
from bil.models.pulse import current, season
from bil.models.pulse import validation as v


def test_arm_tables_cover_every_registered_arm() -> None:
    assert set(v.PULSE_MODELS) == {*season.MODEL_IDS.values(), *current.MODEL_IDS.values()}
    ablations = {a for a, _ in v.POSSESSION_ABLATIONS.values()}
    assert ablations == set(v.PULSE_MODELS) - {v.SEASON_PRIMARY, v.CURRENT_PRIMARY}
    for arm, ref in v.POSSESSION_ABLATIONS.values():
        primary = v.SEASON_PRIMARY if arm.startswith("season_") else v.CURRENT_PRIMARY
        assert ref == primary
    # §7 structural head-to-heads, plus the hca/team_daily baselines on the game view.
    assert v.STRUCTURAL["current_pulse_vs_darko_dpm"] == (v.CURRENT_PRIMARY, "darko_dpm")
    assert v.STRUCTURAL["season_pulse_ahead_vs_pipm_classic"] == (v.SEASON_PRIMARY, "pipm_classic")
    assert {"current_pulse_vs_team_daily", "current_pulse_vs_hca"} <= set(v.GAME_STRUCTURAL)
    # Every game pair's reference is a widened m11_run reference.
    assert {r for _, r in v.GAME_STRUCTURAL.values()} <= set(v.SHARED_REFERENCES)
    assert {r for _, r in v.GAME_ABLATIONS.values()} <= set(v.SHARED_REFERENCES)


def test_adr_text_extracts_one_section() -> None:
    text = "# D\n\n## ADR-0001 A\n\nbody a  \n\n## ADR-0002 B\n\nbody b\n"
    assert v.adr_text("ADR-0001", text) == "## ADR-0001 A\n\nbody a\n"
    assert v.adr_text("ADR-0002", text) == "## ADR-0002 B\n\nbody b\n"
    with pytest.raises(ValueError):
        v.adr_text("ADR-0003", text)


def _daily(path: Path, rows: list[tuple[int, str, int, float, float]], hash_: str = "h") -> None:
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE t (model_id VARCHAR, config_hash VARCHAR, clock_type VARCHAR, "
            "season INTEGER, as_of_date DATE, fit_through DATE, player_id BIGINT, "
            "o_impact DOUBLE, d_impact DOUBLE, total_impact DOUBLE, uncertainty_std DOUBLE)"
        )
        for s, d, p, o, dd in rows:
            db.execute(
                "INSERT INTO t VALUES ('m', ?, 'pregame', ?, ?, ?, ?, ?, ?, ?, 1.0)",
                [hash_, s, d, d, p, o, dd, o + dd],
            )
        db.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")


def test_export_snapshots_filters_dates_and_checks(tmp_path: Path) -> None:
    src = tmp_path / "src.parquet"
    _daily(
        src,
        [(2023, "2023-11-01", 1, 1.0, -0.5), (2023, "2023-11-02", 1, 1.5, -0.5),
         (2023, "2023-11-02", 2, 0.5, 0.25)],
    )  # fmt: skip
    dates = [(2023, date(2023, 11, 2))]
    with duckdb.connect() as db:
        rows = v.export_snapshots(db, src, dates, tmp_path / "out.parquet", "h")
        assert rows == [(2023, date(2023, 11, 2), 1, 1.5, -0.5), (2023, date(2023, 11, 2), 2, 0.5, 0.25)]  # fmt: skip
        with pytest.raises(ValueError, match="config hash"):
            v.export_snapshots(db, src, dates, tmp_path / "o2.parquet", "other")
        with pytest.raises(ValueError, match="lack a snapshot"):
            v.export_snapshots(db, src, [(2023, date(2023, 11, 3))], tmp_path / "o3.parquet", "h")


def test_native_adapter_levels_and_cold() -> None:
    day = date(2023, 11, 2)
    rows = [(2023, day, 1, 1.5, -0.5)]
    ratings = v.native_adapter("m", "h", rows, {(2023, day): 112.0}, (-1.7, -0.3))
    snap = ratings.days[2023, day]
    assert snap.native_level == 112.0 and snap.cold == (-1.7, -0.3)
    with pytest.raises(ValueError, match="No LEBRON level"):
        v.native_adapter("m", "h", rows, {})
    hca = v.level_adapter(rows, {(2023, day): 112.0}).days[2023, day]
    assert np.all(hca.o_impact == 0) and np.all(hca.d_impact == 0) and hca.native_level == 112.0


def test_possession_block_verdicts_and_context_heads() -> None:
    rng = np.random.default_rng(0)
    n = 4000
    y = rng.normal(0, 1, n)
    clusters = np.repeat(np.arange(400), 10)
    good = y + rng.normal(0, 0.1, n)
    bad = y + rng.normal(0, 1.0, n)
    refs = {r for _, r in v.STRUCTURAL.values()}
    preds = {name: bad for name in (*v.PULSE_MODELS, *refs)}
    preds[v.CURRENT_PRIMARY] = good
    block = v.possession_block(y, clusters, preds)
    assert block["ablations"]["kalman-off"]["verdict"] == "worse"
    assert block["structural"]["current_pulse_vs_lebron"]["verdict"] == "better"
    assert block["structural"]["current_pulse_vs_darko_dpm"]["verdict"].startswith("no verdict")
    assert block["structural"]["current_pulse_vs_ei_daily"]["verdict"].startswith("no verdict")


def test_spearman() -> None:
    assert v.spearman(np.array([1.0, 2, 3]), np.array([10.0, 20, 30])) == pytest.approx(1.0)
    assert v.spearman(np.array([1.0, 2, 3]), np.array([3.0, 2, 1])) == pytest.approx(-1.0)


def _games(n: int, season: int = 2023, playoff: bool = False) -> list[SimpleNamespace]:
    rng = np.random.default_rng(1)
    return [
        SimpleNamespace(margin=float(m), day=date(season, 11, 1) + timedelta(days=i // 5),
                        season=season, playoff=playoff)
        for i, m in enumerate(rng.normal(0, 12, n))
    ]  # fmt: skip


def _preds(games: list[SimpleNamespace]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    margin = np.array([g.margin for g in games])
    rng = np.random.default_rng(2)
    names = {*v.PULSE_MODELS, *(r for _, r in v.GAME_STRUCTURAL.values())}
    out = {n: (margin * 0.3 + rng.normal(0, 3, margin.size), np.full(margin.size, 0.5))
           for n in names}  # fmt: skip
    out[v.CURRENT_PRIMARY] = (margin * 0.6, np.full(margin.size, 0.5))
    return out


def test_game_mse_block_decides_on_mse_seed_2023() -> None:
    games = _games(600)
    block = v.game_mse_block(games, _preds(games))
    pair = block["paired"]["current_pulse_vs_hca"]
    assert pair["verdict"] == "better" and pair["ci95_game"][1] < 0
    assert block["paired"]["ablation:kalman-off"]["verdict"] == "worse"
    margin = np.array([g.margin for g in games])
    expected = np.mean((margin * 0.6 - margin) ** 2)
    assert block["margin_mse"][v.CURRENT_PRIMARY] == pytest.approx(expected)


def test_game_mse_maps_calls_and_checks_benchmark(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(v, "COHORTS", {"gold": ((2023,), "x")})
    games = _games(300)
    preds = _preds(games)
    calls = [(games, preds)] * len(m11_run.SLOTS) + [(_games(50, playoff=True), preds)]
    margin = np.array([g.margin for g in games])
    arms = {n: {"margin_rmse": float(np.sqrt(np.mean((m - margin) ** 2)))}
            for n, (m, _) in preds.items()}  # fmt: skip
    bench = {"cohorts": {"gold": {"games": {s: {"arms": arms} for s in m11_run.SLOTS}}}}
    out = v.game_mse(calls, bench)
    assert set(out["gold"]) == set(m11_run.SLOTS)
    arms[v.CURRENT_PRIMARY] = {"margin_rmse": 0.0}
    with pytest.raises(ValueError, match="differ from M11"):
        v.game_mse(calls, bench)


def test_captured_games_restores() -> None:
    original = getattr(m11_run, "game_scores")  # noqa: B009
    calls: list[tuple[object, dict[str, tuple[object, object]]]] = []
    with v.captured_games(calls):
        assert getattr(m11_run, "game_scores") is not original
    assert getattr(m11_run, "game_scores") is original


def test_widened_references_restore_and_comparator_cold(tmp_path: Path) -> None:
    day = date(2023, 11, 2)
    original_refs = m11_run.REFERENCES
    original_loader = m11_inputs.canonical_parquet
    base = from_records("xpm", "h", [(2023, day, 1, 1.0, 0.0, None)])

    def fake(model: str, config_hash: str, path: Path) -> object:
        return (
            base if model == "xpm" else from_records(model, "h", [(2023, day, 1, 1.0, 0.0, None)])
        )

    m11_inputs.canonical_parquet = fake  # type: ignore[assignment]
    try:
        with v.widened_references():
            assert m11_run.REFERENCES == v.SHARED_REFERENCES
            xpm = m11_inputs.canonical_parquet("xpm", "h", tmp_path).days[2023, day]  # type: ignore[attr-defined]
            bpm = m11_inputs.canonical_parquet("bpm_bpm2", "h", tmp_path).days[2023, day]  # type: ignore[attr-defined]
            pulse = m11_inputs.canonical_parquet(v.CURRENT_PRIMARY, "h", tmp_path).days[2023, day]  # type: ignore[attr-defined]
            assert xpm.game_cold == -2.0 and xpm.cold == (0.0, 0.0)
            assert bpm.cold == (-1.7, -0.3) and bpm.game_cold is None  # sum(cold) = -2
            assert pulse.cold == (0.0, 0.0) and pulse.game_cold is None
        assert m11_run.REFERENCES == original_refs
        assert m11_inputs.canonical_parquet is fake
    finally:
        m11_inputs.canonical_parquet = original_loader


def test_comparator_cold_matches_bpm_validation() -> None:
    from bil.models.xpm import validation as xpm

    assert v.COMPARATOR_COLD["bpm_bpm2"] == xpm.BPM_COLD
    assert v.COMPARATOR_COLD["pipm_classic"] == xpm.BPM_COLD
    assert v.COMPARATOR_GAME_COLD["xpm"] == xpm.GAME_COLD


def test_comparator_paths_return_parquet_config_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bil.data.pilot_sources import sha256_file

    research = tmp_path / "research"
    research.mkdir()
    (research / "f.json").write_text("{}")
    root = tmp_path / "proc" / "c" / "native"
    root.mkdir(parents=True)
    _daily(root / "xpm.parquet", [(2023, "2023-11-01", 1, 1.0, 0.0)], hash_="cfg")
    (root / "native.json").write_text(
        '{"freeze_sha256": "%s", "exports_sha256": {"xpm": "%s"}}'
        % (sha256_file(research / "f.json"), sha256_file(root / "xpm.parquet"))
    )
    monkeypatch.setattr(v, "RESEARCH", research)
    monkeypatch.setattr(v, "CANONICAL_COMPARATORS", {"xpm": ("c/native", "f.json")})
    assert v.comparator_paths(tmp_path / "proc") == {"xpm": (root / "xpm.parquet", "cfg")}
