"""Synthetic receipts and Parquet keys for the outcome isolation in #230."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.rapm.final_history_inputs import (
    HistorySource,
    OriginInputs,
    _earlier_points,
    _verify_projection,
)
from bil.models.rapm.multiseason import SeasonLoad, SeasonPin

CUTOFF = date(2023, 10, 1)


def projection(year: int, keys: list[tuple[str, int, int, int, str]]) -> SeasonLoad:
    game, stream, official, seq, day = zip(*keys, strict=True)
    n = len(keys)
    data = {
        "game_id": np.asarray(game, dtype=object),
        "stream_revision": np.asarray(stream, dtype=np.int64),
        "game_revision": np.asarray(official, dtype=np.int64),
        "possession_seq": np.asarray(seq, dtype=np.int64),
        "game_date": np.asarray(day, dtype="datetime64[D]"),
        "season_start_year": np.full(n, year),
        "season_type": np.full(n, "regular"),
        "offense_team_id": np.full(n, "100"),
        "period": np.ones(n, dtype=np.int64),
        "offense_home": np.full(n, True),
        "neutral": np.full(n, False),
        "neutral_unknown": np.full(n, True),
        "home_before": np.zeros(n),
        "away_before": np.zeros(n),
        "elapsed_before_ms": np.zeros(n),
        **{f"o{i}": np.full(n, i) for i in range(1, 6)},
        **{f"d{i}": np.full(n, i + 5) for i in range(1, 6)},
    }
    return SeasonLoad(
        year,
        SeasonPin(f"{year}-test", "row", "pilot", "pilot", "rows"),
        {},
        {},
        {},
        {},
        data,
        set(),
    )


def private_model(
    parent: Path, selected: SeasonLoad, records: list[tuple[Any, ...]]
) -> tuple[Path, SeasonLoad]:
    model = parent / "processed" / selected.pin.label / selected.pin.row_set / "model_row.parquet"
    model.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE model(game_id VARCHAR, stream_revision BIGINT, game_revision BIGINT,"
            " possession_seq BIGINT, game_date DATE, season_type VARCHAR,"
            " season_start_year BIGINT, model_points DOUBLE)"
        )
        connection.executemany("INSERT INTO model VALUES (?, ?, ?, ?, ?, ?, ?, ?)", records)
        connection.table("model").write_parquet(str(model))
    return model, replace(
        selected,
        row_manifest={
            "output_artifacts": [{"filename": "model_row.parquet", "sha256": sha256_file(model)}]
        },
    )


def test_outcome_query_returns_only_earlier_exact_keys_in_order(tmp_path: Path) -> None:
    key1 = ("001", 1, 4, 3, "2023-09-30")
    key2 = ("001", 1, 4, 5, "2023-09-30")
    selected = projection(2023, [key2, key1])
    model, selected = private_model(
        tmp_path,
        selected,
        [
            (*key1, "regular", 2023, 2.0),
            (*key2, "regular", 2023, 0.0),
            # Wrong streams, official revisions, dates, key and season have unusable outcomes.
            ("001", 2, 4, 3, "2023-09-30", "regular", 2023, None),
            ("001", 1, 7, 3, "2023-09-30", "regular", 2023, None),
            ("001", 1, 4, 3, "2023-10-01", "regular", 2023, None),
            ("001", 1, 4, 3, "2023-10-02", "regular", 2023, None),
            ("001", 1, 4, 4, "2023-09-30", "regular", 2023, None),
            (*key1, "playoffs", 2023, None),
            (*key1, "regular", 2022, None),
        ],
    )
    np.testing.assert_array_equal(_earlier_points(model, selected, CUTOFF), [0.0, 2.0])
    assert "model_points" not in selected.data


@pytest.mark.parametrize("played", ("2023-10-01", "2023-10-02"))
def test_no_model_file_is_opened_for_same_day_or_future_keys(tmp_path: Path, played: str) -> None:
    selected = projection(2023, [("001", 1, 4, 3, played)])
    with pytest.raises(ValueError, match="strictly earlier"):
        _earlier_points(tmp_path / "absent.parquet", selected, CUTOFF)


def test_join_rejects_missing_duplicated_and_tampered_outcomes(tmp_path: Path) -> None:
    key = ("001", 1, 4, 3, "2023-09-30")
    selected = projection(2023, [key])
    row = (*key, "regular", 2023, 2.0)
    model, registered = private_model(tmp_path, selected, [row, row])
    with pytest.raises(ValueError, match="exact registered possession keys"):
        _earlier_points(model, registered, CUTOFF)
    model, registered = private_model(
        tmp_path, selected, [("001", 1, 7, 3, "2023-09-30", "regular", 2023, 2.0)]
    )
    with pytest.raises(ValueError, match="exact registered possession keys"):
        _earlier_points(model, registered, CUTOFF)
    private_model(tmp_path, selected, [row])
    with pytest.raises(ValueError, match="unexpected input digest"):
        _earlier_points(model, registered, CUTOFF)


@pytest.mark.parametrize("invalid", (-1.0, float("nan"), float("inf"), 1e308))
def test_training_points_are_valid_per_100(tmp_path: Path, invalid: float) -> None:
    key = ("001", 1, 1, 1, "2023-09-30")
    model, selected = private_model(
        tmp_path, projection(2023, [key]), [(*key, "regular", 2023, invalid)]
    )
    with pytest.raises(ValueError, match="scale to points per 100"):
        _earlier_points(model, selected, CUTOFF)


@pytest.mark.parametrize(
    "wrong",
    [
        ("001", 1, 4, 3, "2023-09-30"),
        ("001", 2, 4, 5, "2023-09-30"),
        ("001", 1, 5, 5, "2023-09-30"),
        ("001", 1, 4, 5, "2023-10-01"),
    ],
)
def test_projection_rejects_duplicate_or_mixed_games(wrong: tuple[str, int, int, int, str]) -> None:
    selected = projection(2023, [("001", 1, 4, 3, "2023-09-30"), wrong])
    with pytest.raises(ValueError, match="duplicate or mixed-revision"):
        _verify_projection(selected)


def test_origin_keeps_loaded_forecast_outcome_free_and_chooses_one_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = HistorySource(tmp_path, tmp_path, Path(__file__).resolve().parents[1])
    prior = ("001", 1, 1, 1, "2023-06-01")
    training = ("002", 4, 2, 1, "2023-11-30")
    forecast = ("003", 1, 5, 1, "2023-12-01")
    next_block = ("004", 1, 1, 1, "2024-02-01")
    _, past = private_model(tmp_path, projection(2022, [prior]), [(*prior, "regular", 2022, 1.0)])
    _, current = private_model(
        tmp_path,
        projection(2023, [training, forecast, next_block]),
        [
            (*training, "regular", 2023, 2.0),
            (*forecast, "regular", 2023, None),
            (*next_block, "regular", 2023, None),
        ],
    )
    monkeypatch.setattr(source, "_years", lambda *_: [2022, 2023])
    monkeypatch.setattr(source, "_project", lambda year, _: {2022: past, 2023: current}[year])
    source.registry["origins"]["2023-R2"].update(career=2, w2=2, w3=2, w5=2)

    origin = source.load_origin("2023-R2")
    assert origin.cutoff == date(2023, 12, 1)
    assert origin.role == "regular"
    assert origin.forecast.data["game_id"].tolist() == ["003"]
    assert origin.forecast.data["game_revision"].tolist() == [5]
    assert "model_points" not in origin.forecast.data
    assert "model_points" not in current.data
    rows, scored = origin.assemble()
    assert scored.tolist() == [2]
    assert rows.y[:2].tolist() == [100.0, 200.0]
    assert np.isnan(rows.y[scored]).all()
    assert "model_points" not in origin.forecast.data

    current.data["game_id"][1] = "001"
    with pytest.raises(ValueError, match="overlaps"):
        source.load_origin("2023-R2")


def test_registered_scope_keeps_separate_history_sensitivities(tmp_path: Path) -> None:
    source = HistorySource(tmp_path, tmp_path, Path(__file__).resolve().parents[1])
    baseline = set(source._years(2023, "primary"))
    assert {2020, 2021, 2022, 2023} <= baseline
    assert not baseline.intersection({2001, 2002, 2003, 2011, 2012, 2013, 2017, 2024, 2025})
    assert set(source._years(2023, "conditional_16")) - baseline == {2012}
    assert set(source._years(2023, "regular_19_history")) - baseline == {2002, 2003, 2011, 2013}
    assert source._years(2021, "incumbent") == [2019, 2020, 2021]
    assert source._years(2023, "incumbent") == [2021, 2022, 2023]
    with pytest.raises(ValueError, match="unregistered RAPM history origin"):
        source.load_origin("2025-R1")


def test_capacity_uses_registered_metadata_and_generated_responses(tmp_path, monkeypatch):
    from bil.models.rapm import final_history_capacity as capacity

    training = projection(
        2024,
        [
            ("0000000001", 1, 1, 1, "2024-10-02"),
            ("0000000002", 1, 1, 1, "2024-10-12"),
            ("0000000003", 1, 1, 1, "2024-10-22"),
        ],
    )
    training.data["offense_home"] = np.asarray([True, False, True])
    score = projection(2024, [("0000000004", 1, 1, 1, "2025-04-20")])
    score.data["season_type"] = np.asarray(["playoffs"])
    cutoff = date(2025, 4, 19)
    source_origin = OriginInputs("2024-P", cutoff, 2024, "playoffs", (training,), score)
    requested = []

    class Source:
        registry = {"origins": {"2023-P": {"career": 2}, "2024-P": {"career": 3}}}

        def __init__(self, *_args):
            pass

        def project_origin(self, name):
            requested.append(name)
            return source_origin

        def load_origin(self, *_args):
            raise AssertionError("benchmark attempted to materialize archive outcomes")

    monkeypatch.setattr(capacity, "HistorySource", Source)
    monkeypatch.setattr(capacity, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(capacity, "verify_protocol", lambda *_args: {"head_commit": "synthetic"})
    output = tmp_path / "capacity.json"
    assert capacity.measure_capacity(tmp_path, output, tmp_path) == sha256_file(output)
    receipt = json.loads(output.read_bytes())
    assert requested == ["2024-P"]
    assert receipt["training_rows"] == 3
    assert receipt["evidence"] == "archive_design_with_synthetic_responses"
    assert [fit["label"] for fit in receipt["solver"]] == ["CAREER-H365", "CAREER-H730"]
    assert "model_points" not in training.data

    training.data["model_points"] = np.zeros(3)
    with pytest.raises(ValueError, match="must not contain archive outcomes"):
        capacity.measure_capacity(tmp_path, tmp_path / "invalid.json", tmp_path)
