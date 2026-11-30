import json
from dataclasses import asdict
from datetime import date
from types import SimpleNamespace

import duckdb
import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.rapm import final_history_inner_score as scorer
from bil.models.rapm.final_history_selection import FIXED_RIDGE, INNER_ORIGINS, Specification
from bil.models.rapm.multiseason import SeasonPin


def _block(origin: str, keys: dict[str, np.ndarray]) -> scorer.FrozenBlock:
    season, _ = origin.split("-")
    return scorer.FrozenBlock(
        origin,
        date(2023, 1, 1),
        None,
        int(season),
        "receipt",
        "predictions",
        keys,
        {Specification("W2", *FIXED_RIDGE): np.array([1.0])},
    )


def _view(keys: dict[str, np.ndarray], season: int) -> SimpleNamespace:
    return SimpleNamespace(
        data={
            **keys,
            "season_type": np.array(["regular"]),
            "season_start_year": np.array([season]),
        },
        season=season,
    )


def test_canonical_projection_checks_all_eight_blocks_before_outcomes(monkeypatch):
    keys = {
        "game_id": np.array(["g"], dtype="U4"),
        "game_revision": np.array([0], dtype=np.int64),
        "stream_revision": np.array([0], dtype=np.int64),
        "possession_seq": np.array([0], dtype=np.int64),
        "game_date": np.array(["2023-01-01"], dtype="datetime64[D]"),
    }
    blocks = []
    canonical = []
    for index, origin in enumerate(INNER_ORIGINS):
        block_keys = {key: value.copy() for key, value in keys.items()}
        block_keys["game_id"][0] = f"g{index}"
        block = _block(origin, block_keys)
        block = scorer.FrozenBlock(
            block.origin,
            date(2023, 1, index + 1),
            block.stop,
            block.season,
            block.receipt_sha256,
            block.predictions_sha256,
            block.keys,
            block.predictions,
        )
        blocks.append(block)
        canonical.append(_view({key: value.copy() for key, value in block_keys.items()}, 2023))
    source = SimpleNamespace(registry=None, _project=lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        scorer, "_forecast", lambda _season, cutoff, *_args: canonical[cutoff.day - 1]
    )
    views = scorer._canonical_views(source, blocks)
    assert len(views) == 8
    assert [item[0].origin for item in views] == list(INNER_ORIGINS)


def test_canonical_projection_rejects_tampered_ordered_key(monkeypatch):
    keys = {
        "game_id": np.array(["g"], dtype="U4"),
        "game_revision": np.array([0], dtype=np.int64),
        "stream_revision": np.array([0], dtype=np.int64),
        "possession_seq": np.array([0], dtype=np.int64),
        "game_date": np.array(["2023-01-01"], dtype="datetime64[D]"),
    }
    blocks = []
    canonical = []
    for index, origin in enumerate(INNER_ORIGINS):
        block_keys = {key: value.copy() for key, value in keys.items()}
        block_keys["game_id"][0] = f"g{index}"
        block = _block(origin, block_keys)
        blocks.append(
            scorer.FrozenBlock(
                block.origin,
                date(2023, 1, index + 1),
                block.stop,
                block.season,
                block.receipt_sha256,
                block.predictions_sha256,
                block.keys,
                block.predictions,
            )
        )
        canonical.append(_view({key: value.copy() for key, value in block_keys.items()}, 2023))
    blocks[3].keys["possession_seq"][0] = 99
    monkeypatch.setattr(
        scorer, "_forecast", lambda _season, cutoff, *_args: canonical[cutoff.day - 1]
    )
    with pytest.raises(ValueError, match="ordered forecast keys"):
        scorer._canonical_views(
            SimpleNamespace(registry=None, _project=lambda *_args, **_kwargs: object()), blocks
        )


def test_end_to_end_scoring_reconstructs_keys_before_outcomes_and_freezes_selection(
    tmp_path, monkeypatch
):
    registry = {"origins": {}}
    for origin in INNER_ORIGINS:
        year, block = origin.split("-")
        month = {"R1": 10, "R2": 12, "R3": 2, "R4": 4}[block]
        cutoff = date(int(year) + (month < 10), month, 1)
        registry["origins"][origin] = {"cutoff": cutoff.isoformat()}

    blocks_by_season = {}
    for season in (2021, 2022):
        origins = [origin for origin in INNER_ORIGINS if origin.startswith(str(season))]
        date_values = [registry["origins"][origin]["cutoff"] for origin in origins]
        game_ids = [f"{season}{block:06d}" for block in range(4)]
        view = {
            "game_id": np.asarray(game_ids),
            "game_revision": np.full(4, 2),
            "stream_revision": np.ones(4, dtype=np.int64),
            "possession_seq": np.ones(4, dtype=np.int64),
            "game_date": np.asarray(date_values, dtype="datetime64[D]"),
            "season_type": np.full(4, "regular"),
            "season_start_year": np.full(4, season),
        }
        folder = tmp_path / "processed" / f"season-{season}" / "rows"
        folder.mkdir(parents=True)
        model = folder / "model_row.parquet"
        with duckdb.connect() as connection:
            connection.execute(
                "CREATE TABLE model(game_id VARCHAR, game_revision BIGINT, "
                "stream_revision BIGINT, possession_seq BIGINT, game_date DATE, "
                "season_type VARCHAR, season_start_year BIGINT, model_points DOUBLE)"
            )
            connection.executemany(
                "INSERT INTO model VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (game, 2, 1, 1, day, "regular", season, 2.0)
                    for game, day in zip(game_ids, date_values)
                ]
                + [(game_ids[0], 2, 17, 1, date_values[0], "regular", season, None)],
            )
            connection.table("model").write_parquet(str(model))
        pin = scorer.SeasonLoad(
            season=season,
            pin=SeasonPin(f"season-{season}", "", "", "", "rows"),
            row_manifest={
                "output_artifacts": [{"filename": model.name, "sha256": sha256_file(model)}]
            },
            pilot_digests={},
            audit={},
            coverage={},
            data=view,
            no_livedata_games=set(),
        )
        blocks_by_season[season] = pin

    protocol = {"head_commit": "b" * 40, "sha256": scorer.PROTOCOL_SHA256}
    fit_commit = "a" * 40
    specs = {
        f"{spec.window}__{spec.offense_ridge:g}_{spec.defense_ridge:g}": spec
        for spec in scorer.inner_grid()
    }
    predecessor = None
    forecasts = []
    for origin in INNER_ORIGINS:
        year, block = origin.split("-")
        cutoff = registry["origins"][origin]["cutoff"]
        indices = slice(int(block[1]) - 1, int(block[1]))
        directory = tmp_path / origin
        directory.mkdir()
        arrays = {field: blocks_by_season[int(year)].data[field][indices] for field in scorer.KEYS}
        for name in specs:
            arrays[name] = np.asarray([200.0 if name == "CAREER-H365__8000_8000" else 199.0])
        np.savez_compressed(directory / "predictions.npz", **arrays)
        scorer.write_json(
            directory / "receipt.json",
            {
                "origin": origin,
                "cutoff": cutoff,
                "inputs": {
                    "cohort": "primary",
                    "registration_sha256": scorer.REGISTRATION_SHA256,
                    "preflight": scorer.PREFLIGHT_PINS,
                    "inner_budget": {
                        "fits_used": len(specs) * len(INNER_ORIGINS),
                        "seconds_used": 3.0,
                    },
                    "protocol": {**protocol, "head_commit": fit_commit},
                    "previous_inner_receipt_sha256": predecessor,
                },
                "specifications": {name: asdict(spec) for name, spec in specs.items()},
                "possessions": 1,
                "predictions_sha256": sha256_file(directory / "predictions.npz"),
            },
        )
        predecessor = sha256_file(directory / "receipt.json")
        forecasts.append((directory, predecessor))

    monkeypatch.setattr(scorer, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(scorer, "preflight_budget", lambda *_: (22, 230.0))
    monkeypatch.setattr(scorer, "perf_counter", lambda: 10.0)
    monkeypatch.setattr(scorer, "verify_protocol", lambda *_args: protocol)
    monkeypatch.setattr(
        scorer,
        "HistorySource",
        lambda *_args: SimpleNamespace(
            registry=registry, _project=lambda year, matched: blocks_by_season[year]
        ),
    )
    answer = tmp_path / "selection.json"
    pin = scorer.score_inner_grid(
        tmp_path, forecasts, answer, fit_commit_sha=fit_commit, repo=tmp_path
    )
    assert pin == sha256_file(answer)
    receipt = json.loads(answer.read_bytes())
    assert receipt["selection"]["career_window"] == "CAREER-H365"
    assert receipt["selection"]["pooled_mse_per_arm"]["CAREER-H365__8000_8000"] == 0.0
    repeat = tmp_path / "repeat.json"
    assert (
        scorer.score_inner_grid(
            tmp_path, forecasts, repeat, fit_commit_sha=fit_commit, repo=tmp_path
        )
        == pin
    )

    (forecasts[-1][0] / "predictions.npz").write_bytes(b"tampered")

    def no_outcomes(*_args):
        raise AssertionError("opened outcomes before validating all forecast pins")

    monkeypatch.setattr(scorer, "_scored_points", no_outcomes)
    with pytest.raises(ValueError, match="unexpected input digest"):
        scorer.score_inner_grid(
            tmp_path,
            forecasts,
            tmp_path / "rejected.json",
            fit_commit_sha=fit_commit,
            repo=tmp_path,
        )
