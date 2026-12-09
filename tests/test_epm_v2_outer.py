"""EPM v2 outer export and validation helpers (#438, addendum 2)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_epm_v2 import OPENING, SEASON, _synthetic_outcomes, _universe  # noqa: F401

from bil.evaluation import m11_inputs
from bil.evaluation.m11_ratings import canonical_parquet
from bil.models.epm import v2_outer, v2_validate
from bil.models.epm.v2_run import V1, fit_origin
from bil.models.epm.v2_stage3 import proxy_origin


def test_freeze_binding_holds_at_head_and_hashes_are_distinct() -> None:
    record = v2_outer.check_freeze(Path(__file__).resolve().parents[1])
    hashes = v2_outer.config_hashes(record)
    assert hashes["epm_v2"] == record["configuration_sha256"]
    assert hashes["epm_v1_replay"] != hashes["epm_v2"]
    assert hashes == v2_outer.config_hashes(record)


def test_calendar_adds_box_only_days_and_the_terminal_snapshot() -> None:
    universe = _universe()
    played = {d.item() for d in universe.days.astype("datetime64[D]")}
    extra = OPENING + timedelta(days=2)
    assert extra not in played
    universe.current = [*universe.current, SimpleNamespace(game_date=extra)]
    days = v2_outer.calendar(universe)
    assert days[0] == OPENING and days[-1] == date(SEASON + 1, 7, 1)
    assert extra in days and played <= set(days) and days == sorted(set(days))


def test_season_dates_refuse_rows_outside_the_season() -> None:
    def load(day: str) -> Any:
        return SimpleNamespace(
            data={"game_date": np.array([day], dtype="datetime64[D]")},
            season=2025,
            pin=SimpleNamespace(label="2025-26"),
        )

    assert v2_outer.season_dates(load("2026-06-13"))[0] == np.datetime64("2026-06-13")
    for bad in ("2025-06-30", "2026-07-01"):
        with pytest.raises(ValueError):
            v2_outer.season_dates(load(bad))


def _export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, dict[str, str]]:
    """Synthetic two-origin export of both arms through the real writers."""
    universe = _universe()
    hashes = {"epm_v2": "a" * 64, "epm_v1_replay": "b" * 64}
    parts: dict[str, list[dict[str, Any]]] = {m: [] for m in v2_outer.MODELS}
    heads = []
    for day in v2_outer.calendar(universe)[:2]:
        scored = universe.scored(day, day + timedelta(days=1))
        v2 = proxy_origin(universe, day, scored, [V1])
        v1 = fit_origin(universe, day, scored, [V1])
        gamma = np.resize(np.asarray(v1.prepared["raw"].gamma), len(v2_outer.GAMMA))
        for model, forecast in (("epm_v2", v2), ("epm_v1_replay", v1)):
            rating = forecast.ratings[V1.name]
            parts[model].append(v2_outer._table(model, hashes[model], SEASON, day, rating))
            heads.append(
                {
                    "model_id": model,
                    "season": SEASON,
                    "as_of_date": np.datetime64(day, "us"),
                    "level": float(rating.intercept),
                    **{g: float(x) for g, x in zip(v2_outer.GAMMA, gamma, strict=True)},
                    "cold_o": float(rating.cold[0]),
                    "cold_d": float(rating.cold[1]),
                }
            )
        universe.reveal(day, day + timedelta(days=1))
    for model in v2_outer.MODELS:
        v2_outer.write_ratings(tmp_path / f"{model}.parquet", v2_outer._concat(parts[model]))
    v2_outer.write_heads(
        tmp_path / "heads.parquet", {k: np.asarray([h[k] for h in heads]) for k in heads[0]}
    )
    return tmp_path / "epm_v2.parquet", tmp_path / "heads.parquet", hashes


def test_export_loads_as_canonical_and_heads_attach_the_native_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, heads_path, hashes = _export(tmp_path, monkeypatch)
    ratings = canonical_parquet("epm_v2", hashes["epm_v2"], path)
    assert sorted(ratings.days) == [(SEASON, OPENING), (SEASON, OPENING + timedelta(days=1))]
    plain = ratings.days[SEASON, OPENING]
    assert plain.cold == (0.0, 0.0) and plain.native_level is None
    heads = v2_validate.load_heads(heads_path)
    attached = v2_validate.with_heads(ratings, heads)
    snap = attached.days[SEASON, OPENING]
    level, gamma, cold_o, cold_d = heads["epm_v2", SEASON, OPENING]
    assert snap.native_level == level and snap.cold == (cold_o, cold_d)
    assert np.array_equal(snap.native_gamma, gamma)
    assert np.array_equal(snap.o_impact, plain.o_impact)
    assert snap.team().cold == pytest.approx(cold_o + cold_d)


def test_native_heads_wrapper_touches_only_epm_models_and_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, _, hashes = _export(tmp_path, monkeypatch)
    from bil.evaluation import m11_ratings

    real = m11_ratings.canonical_parquet
    sentinel = object()

    def stub(model: str, config_hash: str, source: Path) -> Any:
        return real(model, config_hash, source) if model.startswith("epm_") else sentinel

    monkeypatch.setattr(m11_ratings, "canonical_parquet", stub)
    original = m11_inputs.canonical_parquet
    with v2_validate.native_heads(tmp_path):
        wrapped = m11_inputs.canonical_parquet("epm_v2", hashes["epm_v2"], path)
        assert wrapped.days[SEASON, OPENING].native_level is not None
        assert m11_inputs.canonical_parquet("bpm", "c" * 64, path) is sentinel
    assert m11_inputs.canonical_parquet is original


def test_opening_values_fall_back_to_the_cold_pair() -> None:
    snapshot = SimpleNamespace(
        player_id=np.array([3, 7]),
        o_impact=np.array([1.0, 2.0]),
        d_impact=np.array([-1.0, 0.5]),
        cold=(-0.9, -0.1),
    )
    adapter = SimpleNamespace(snapshot=lambda season, day: snapshot)
    values = v2_validate.opening_values(adapter, 2023, date(2023, 10, 1), np.array([3, 5, 7, 9]))
    assert values.tolist() == [[1.0, -1.0], [-0.9, -0.1], [2.0, 0.5], [-0.9, -0.1]]


def test_summary_keeps_only_epm_contrasts_and_shown_arms() -> None:
    def scores() -> dict[str, Any]:
        return {
            "possessions": 3,
            "mse": {"epm_v2": 1.0, "ei_daily": 2.0, "lebron": 3.0},
            "decomposition": {"epm_v2": {}, "lebron": {}},
            "paired": {"epm_v2_minus_ei_daily": {"delta": -1.0}, "lebron_minus_ei_daily": {}},
            "segments": {
                "rookie": {"possessions": 1, "mse": {"epm_v2": 1.0}, "paired": {}},
            },
        }

    games = {"projected": {"games": 2, "arms": {"epm_v2": {}, "pipm": {}}, "paired": {}}}
    bench = {
        "cohorts": {
            "gold": {
                "exposure": "previously_inspected",
                "possessions": {"context_matched": scores()},
                "games": games,
                "native": {"mse": {"epm_v2": 1.0}, "paired": {}},
                "native_minus_shared_mse": {"epm_v2": 0.1},
                "coverage": {"epm_v2": {}, "lebron": {}},
                "role_only_context_matched": {"offense_only": scores()},
            },
            "gold_playoffs": {
                "exposure": "previously_inspected",
                "possessions": {"context_matched": scores()},
                "games": games,
                "rating_checkpoints": {"2023": "2024-04-14"},
            },
        },
        "player_diagnostics": {},
    }
    summary = v2_validate.summarize(bench)["cohorts"]
    matched = summary["gold"]["possessions"]["context_matched"]
    assert set(matched["mse"]) == {"epm_v2", "ei_daily"}
    assert set(matched["paired"]) == {"epm_v2_minus_ei_daily"}
    assert "segments" in matched
    assert "segments" not in summary["gold_playoffs"]["possessions"]["context_matched"]
    assert set(summary["gold"]["games"]["projected"]["arms"]) == {"epm_v2"}
