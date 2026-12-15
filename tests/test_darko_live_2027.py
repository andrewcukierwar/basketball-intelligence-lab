"""Synthetic tests for the lean 2026-27 darko_dpm producer (#676)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.evaluation.m11_ratings import canonical_parquet, checked_snapshot
from bil.models.darko.dpm import BoxDPMFit, RidgeModel
from bil.models.darko.kalman_skills import StatKalmanParams
from bil.models.darko.live_2027 import (
    LIVE_VERSION,
    assert_crosswalk_exact,
    box_fit_params_hash,
    compute_config_hash,
    snapshot_rows,
    temporal_payload,
    write_origin,
)
from bil.models.darko.live_2027 import (
    season_of as _season_of,
)
from bil.models.lebron.validation import DARKO_ARCHIVE_SHA256
from bil.models.rapm.multiseason import TEMPORAL_BY_NAME


def _params() -> dict[str, StatKalmanParams]:
    return {
        "x": StatKalmanParams(
            feature_code="x",
            prior_mean=0.0,
            prior_var=1.0,
            obs_var=2.0,
            q_day=0.001,
            q_off=0.01,
            rho_off=0.1,
            w_ref=10.0,
        )
    }


def _box_fit(coef: float = 1.0) -> BoxDPMFit:
    return BoxDPMFit(
        model_kind="ridge",
        train_cutoff=date(2023, 7, 1),
        feature_names=("x",),
        mean=np.array([0.0]),
        scale=np.array([1.0]),
        ridge_off=RidgeModel(coef=np.array([coef]), intercept=0.0),
        ridge_def=RidgeModel(coef=np.array([coef]), intercept=0.0),
        gbdt_off=None,
        gbdt_def=None,
        base_off_var=1.0,
        base_def_var=1.0,
        hyperparams={"ridge_alpha": 100.0},
        train_rows=10,
    )


def test_config_hash_new_deterministic_and_sensitive() -> None:
    temporal = TEMPORAL_BY_NAME["H730"]
    h1 = compute_config_hash(
        box_hash=box_fit_params_hash(_box_fit()),
        kalman_params=_params(),
        temporal=temporal,
        offense_ridge=6000.0,
        defense_ridge=12000.0,
    )
    h2 = compute_config_hash(
        box_hash=box_fit_params_hash(_box_fit()),
        kalman_params=_params(),
        temporal=temporal,
        offense_ridge=6000.0,
        defense_ridge=12000.0,
    )
    assert h1 == h2
    assert len(h1) == 64
    assert h1 != DARKO_ARCHIVE_SHA256
    changed = compute_config_hash(
        box_hash=box_fit_params_hash(_box_fit(2.0)),
        kalman_params=_params(),
        temporal=temporal,
        offense_ridge=6000.0,
        defense_ridge=12000.0,
    )
    assert changed != h1
    changed_ridge = compute_config_hash(
        box_hash=box_fit_params_hash(_box_fit()),
        kalman_params=_params(),
        temporal=temporal,
        offense_ridge=6001.0,
        defense_ridge=12000.0,
    )
    assert changed_ridge != h1
    assert temporal_payload(temporal)["name"] == "H730"
    assert LIVE_VERSION == "darko-live-2027-v1"


def test_season_of() -> None:
    assert _season_of(date(2026, 11, 15)) == 2026
    assert _season_of(date(2026, 4, 12)) == 2025


class _Snap:
    cutoff = date(2026, 11, 15)
    player_ids = np.array([101, 202], dtype=np.int64)
    offense = np.array([1.5, -0.5])
    defense = np.array([0.5, 2.0])
    total_std = np.array([0.3, 0.4])


def test_write_origin_roundtrip_through_canonical_and_checked(tmp_path: Path) -> None:
    config = "a" * 64
    rows = snapshot_rows(_Snap(), season=2026, config_hash=config, fit_through=date(2026, 11, 14))  # type: ignore[arg-type]
    origin_dir = write_origin(tmp_path / "out", rows["as_of_date"], rows, {"version": LIVE_VERSION})
    assert (origin_dir / "ratings.parquet").exists()
    adapter = canonical_parquet("darko_dpm", config, origin_dir / "ratings.parquet")
    snap = checked_snapshot(adapter, 2026, date(2026, 11, 15))
    assert snap.player_id.tolist() == [101, 202]
    assert snap.total_impact.tolist() == [2.0, 1.5]
    # exclusive-create: a second write to the same origin must refuse
    with pytest.raises(FileExistsError):
        write_origin(tmp_path / "out", rows["as_of_date"], rows, {"version": LIVE_VERSION})


def test_snapshot_rows_rejects_fit_through_on_cutoff() -> None:
    with pytest.raises(ValueError, match="fit_through"):
        snapshot_rows(_Snap(), season=2026, config_hash="b" * 64, fit_through=date(2026, 11, 15))  # type: ignore[arg-type]


def _write_crosswalk(directory: Path, statuses: list[str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as conn:
        conn.execute(
            "CREATE TABLE cw (espn_athlete_id VARCHAR, nba_player_id VARCHAR, match_status VARCHAR)"
        )
        conn.execute("INSERT INTO cw VALUES (?, ?, ?)", ["1", "101", statuses[0]])
        conn.execute(f"COPY cw TO '{directory / 'player_crosswalk.parquet'}' (FORMAT parquet)")
        conn.execute("CREATE TABLE logs (player_id VARCHAR, game_date DATE)")
        conn.execute("INSERT INTO logs VALUES ('101', DATE '2026-11-01')")
        conn.execute(f"COPY logs TO '{directory / 'player_game_logs.parquet'}' (FORMAT parquet)")


def test_assert_crosswalk_exact(tmp_path: Path) -> None:
    directory = tmp_path / "cw"
    _write_crosswalk(directory, ["exact"])
    info = assert_crosswalk_exact(directory)
    assert info["match_status_counts"] == {"exact": 1}
    _write_crosswalk(directory, ["fuzzy"])
    with pytest.raises(ValueError, match="not all-exact"):
        assert_crosswalk_exact(directory)
