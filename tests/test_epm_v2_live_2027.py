"""Lean live EPM v2 producer (#677): synthetic checks, no private data."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bil.evaluation.m11_ratings import canonical_parquet, checked_snapshot
from bil.models.epm import v2_live_2027 as live
from bil.models.epm.v2_outer import GAMMA, _table, write_heads, write_ratings
from bil.models.epm.v2_validate import load_heads, with_heads
from bil.models.expected_impact import Ratings
from bil.models.rapm.multiseason import Rows, SeasonLoad, SeasonPin, build_matrix

FROZEN_EPM_V2 = "0745cf52e51fe10e1a032d817665566bbd438c74939c241c3ec08e25f457b633"
FROZEN_V1_REPLAY = "6de576867fd6927a2de4aef41d4265d5d2e4a566daf7e18ba53c4561113134a2"
OPENING = date(2026, 10, 1)


def test_live_config_hash_is_new_and_deterministic() -> None:
    kwargs = {
        "season": 2026,
        "spm_fit_sha256": "a" * 64,
        "rows_sha256": "b" * 64,
        "frozen_configuration_sha256": FROZEN_EPM_V2,
        "frozen_v1_replay_sha256": FROZEN_V1_REPLAY,
    }
    digest = live.live_config_hash(**kwargs)
    assert digest == live.live_config_hash(**kwargs)
    assert digest not in {FROZEN_EPM_V2, FROZEN_V1_REPLAY}
    assert digest != live.live_config_hash(**{**kwargs, "rows_sha256": "c" * 64})


def _arrays(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "game_id": np.array(["0022600001", "0022600001", "0022600002"]),
        "possession_seq": np.array([1, 2, 1]),
        "off_n": np.full(3, 5),
        "def_n": np.full(3, 5),
        "season_start_year": np.full(3, 2026),
        "weight": np.ones(3),
    }
    return {**base, **overrides}


def test_reconciled_array_checks_mirror_silver_view() -> None:
    live.check_reconciled_arrays(**_arrays())  # type: ignore[arg-type]
    for bad, match in [
        ({"weight": np.array([1.0, 0.5, 1.0])}, "unit weight"),
        ({"off_n": np.array([5, 4, 5])}, "five players"),
        ({"possession_seq": np.array([1, 1, 1])}, "keys repeat"),
        ({"season_start_year": np.array([2026, 2026, 2025])}, "season 2026"),
    ]:
        with pytest.raises(ValueError, match=match):
            live.check_reconciled_arrays(**_arrays(**bad))  # type: ignore[arg-type]


def test_live_season_dates_refuse_out_of_scope_rows() -> None:
    def load(day: str) -> SeasonLoad:
        return SimpleNamespace(
            data={"game_date": np.array([day], dtype="datetime64[D]")},
            pin=SimpleNamespace(label="2026-27"),
        )

    assert live.live_season_dates(load("2026-11-15"), 2026)[0] == np.datetime64("2026-11-15")  # type: ignore[arg-type]
    for bad in ("2026-06-30", "2027-07-01"):
        with pytest.raises(ValueError, match="out-of-scope"):
            live.live_season_dates(load(bad), 2026)  # type: ignore[arg-type]


def _synthetic_load() -> SeasonLoad:
    pin = SeasonPin("2026-27", "m" * 64, "live-feed-v1", "r" * 64, "live-feed-v1")
    data = {
        "game_id": np.array(["0022600001"] * 3 + ["0022600002"] * 3),
        "season_type": np.full(6, "regular"),
        "game_date": np.array(["2026-11-14"] * 3 + ["2026-11-15"] * 3, dtype="datetime64[D]"),
        "season_start_year": np.full(6, 2026),
        "period": np.ones(6, dtype=np.int64),
        "possession_seq": np.array([1, 2, 3, 1, 2, 3]),
        "model_points": np.array([0.0, 2.0, 3.0, 1.0, 0.0, 2.0]),
        "off_n": np.full(6, 5),
        "def_n": np.full(6, 5),
    }
    return SeasonLoad(2026, pin, {}, {}, {}, {}, data, set())


def test_mask_reconciled_load_hides_outcomes_and_keeps_private_points() -> None:
    load = _synthetic_load()
    view, private, receipt = live.mask_reconciled_load(
        load,
        weight=np.ones(6),
        stream_revision=np.ones(6, dtype=np.int64),
        game_revision=np.ones(6, dtype=np.int64),
    )
    assert np.isnan(np.asarray(view.data["model_points"], dtype=np.float64)).all()
    assert np.array_equal(private, np.array([0.0, 2.0, 3.0, 1.0, 0.0, 2.0]))
    assert receipt["rows"] == 6 and receipt["games"] == 2
    assert receipt["first_date"] == "2026-11-14" and receipt["last_date"] == "2026-11-15"
    with pytest.raises(ValueError, match="does not align"):
        live.mask_reconciled_load(
            load,
            weight=np.ones(5),
            stream_revision=np.ones(6, dtype=np.int64),
            game_revision=np.ones(6, dtype=np.int64),
        )


def _reveal_universe() -> live.LiveUniverse:
    """Minimal 2026 universe exercising only the outcome clock."""
    universe = live.LiveUniverse.__new__(live.LiveUniverse)
    n_each = 3
    days = np.repeat(
        np.array([date(2026, 11, 14), date(2026, 11, 15)], dtype="datetime64[D]"), n_each
    )
    rows = Rows(
        season=np.full(2 * n_each, 2026, dtype=np.int64),
        playoff=np.zeros(2 * n_each, dtype=bool),
        day=np.repeat([d.toordinal() for d in (date(2026, 11, 14), date(2026, 11, 15))], n_each),
        game=np.repeat([0, 1], n_each),
        game_ids=("0022600001", "0022600002"),
        team_game=np.repeat([0, 1], n_each),
        possession_seq=np.array([1, 2, 3, 1, 2, 3]),
        period=np.ones(2 * n_each, dtype=np.int64),
        y=np.full(2 * n_each, np.nan),
        offense=np.arange(1, 2 * n_each * 5 + 1).reshape(-1, 5),
        defense=np.arange(101, 101 + 2 * n_each * 5).reshape(-1, 5),
        context=np.zeros((2 * n_each, 2)),
        no_livedata=np.zeros(2 * n_each, dtype=bool),
    )
    universe.season = 2026
    universe.opening = OPENING
    universe.rows = rows
    universe.design = build_matrix(rows.offense, rows.defense)
    universe.start = 0
    universe.days = days
    universe.role = np.full(days.size, "regular")
    universe.revealed_through = None
    universe._private_points = np.array([0.0, 2.0, 3.0, 1.0, 0.0, 2.0])
    universe.view = None  # type: ignore[assignment]
    universe.data = None  # type: ignore[assignment]
    return universe


def test_reveal_is_strictly_after_ratings_and_monotone() -> None:
    universe = _reveal_universe()
    day = date(2026, 11, 14)
    assert np.isnan(universe.rows.y).all()  # nothing leaked before the fit
    out = universe.reveal(day, day + timedelta(days=1))
    assert out.tolist() == [0, 1, 2]
    assert np.array_equal(universe.rows.y[:3], [0.0, 200.0, 300.0])
    assert np.isnan(universe.rows.y[3:]).all()  # future day untouched
    with pytest.raises(ValueError, match="cannot move backwards"):
        universe.reveal(day, day + timedelta(days=1))
    nxt = day + timedelta(days=1)
    universe.reveal(nxt, nxt + timedelta(days=1))
    assert np.array_equal(universe.rows.y, [0.0, 200.0, 300.0, 100.0, 0.0, 200.0])


def test_compare_rating_fields_reports_max_delta_and_roster_gaps() -> None:
    exact = live.compare_rating_fields(
        np.array([1, 2]),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
        np.array([1, 2]),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
    )
    assert exact["max_abs_delta"] == {"o_impact": 0.0, "d_impact": 0.0, "total_impact": 0.0}
    drift = live.compare_rating_fields(
        np.array([1, 3]),
        np.array([1.5, 9.0]),
        np.array([3.0, 9.0]),
        np.array([1, 2]),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
    )
    assert drift["common_players"] == 1
    assert drift["fresh_only_players"] == 1 and drift["frozen_only_players"] == 1
    assert drift["max_abs_delta"]["o_impact"] == 0.5


def _rating() -> Ratings:
    ids = np.array([101, 202, 303], dtype=np.int64)
    return Ratings(
        cutoff=date(2026, 11, 15),
        player_ids=ids,
        prior=np.array([[0.1, -0.2], [0.3, 0.0], [-0.1, 0.4]]),
        deviation=np.array([[1.0, -1.0], [2.0, 0.5], [0.0, -0.5]]),
        exposure=np.array([10.0, 20.0, 30.0]),
        box_history=np.array([True, True, False]),
        intercept=-0.25,
        snapshot_id="synthetic",
        spm_origin="contiguous@2024-07-01",
        cold=np.array([-0.9, -0.1]),
    )


def test_canonical_write_loads_through_m12_contract_and_heads_attach(tmp_path: Path) -> None:
    digest = live.live_config_hash(
        season=2026,
        spm_fit_sha256="a" * 64,
        rows_sha256="b" * 64,
        frozen_configuration_sha256=FROZEN_EPM_V2,
        frozen_v1_replay_sha256=FROZEN_V1_REPLAY,
    )
    day = date(2026, 11, 15)
    write_ratings(tmp_path / "epm_v2.parquet", _table("epm_v2", digest, 2026, day, _rating()))
    head = {
        "model_id": "epm_v2",
        "season": 2026,
        "as_of_date": np.datetime64(day, "us"),
        "level": -0.25,
        **{g: float(i) for i, g in enumerate(GAMMA)},
        "cold_o": -0.9,
        "cold_d": -0.1,
    }
    write_heads(tmp_path / "heads.parquet", {k: np.asarray([head[k]]) for k in head})
    ratings = canonical_parquet("epm_v2", digest, tmp_path / "epm_v2.parquet")
    snap = checked_snapshot(ratings, 2026, day)
    assert snap.player_id.tolist() == [101, 202, 303]
    assert snap.o_impact.tolist() == pytest.approx([1.1, 2.3, -0.1])
    assert snap.as_of_date == day and snap.season == 2026
    attached = with_heads(ratings, load_heads(tmp_path / "heads.parquet"))
    native = attached.days[2026, day]
    assert native.cold == (-0.9, -0.1) and native.native_level == -0.25
    assert np.array_equal(native.native_gamma, np.arange(len(GAMMA), dtype=np.float64))


def test_fit_live_day_reads_gamma_from_prepare_not_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """proxy_origin returns empty `prepared`; gamma must come from universe.prepared."""
    rating = _rating()
    fake_forecast = SimpleNamespace(
        ratings={live.CANDIDATE.name: rating},
        prepared={},
        predictions=np.zeros((0, 1)),
    )
    monkeypatch.setattr(live, "proxy_origin", lambda *a, **k: fake_forecast)
    gamma = np.arange(len(GAMMA), dtype=np.float64) * 0.5
    universe = SimpleNamespace(
        season=2026,
        scored=lambda first, stop: np.zeros(0, dtype=np.int64),
        analysis=lambda log: object(),
        prepared=lambda analysis, cutoff, priors: {"raw": SimpleNamespace(gamma=gamma)},
    )
    _, head = live.fit_live_day(universe, date(2026, 11, 15))  # type: ignore[arg-type]
    assert [head[g] for g in GAMMA] == gamma.tolist()
    assert head["level"] == rating.intercept
    assert head["cold_o"] == float(rating.cold[0])


def test_output_guard_allows_only_authorized_repo_tree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "out" / "epm-v2-live-v1" / "2026-11-15"
    assert live.ensure_output_allowed(outside, repo=repo) == outside.resolve()
    allowed = repo / "data/processed/2026-27/epm-v2-live-v1/2026-11-15"
    assert live.ensure_output_allowed(allowed, repo=repo) == allowed.resolve()
    with pytest.raises(ValueError, match="refusing output inside the repo"):
        live.ensure_output_allowed(repo / "src" / "x", repo=repo)
