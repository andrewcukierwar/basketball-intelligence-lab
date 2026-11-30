from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest

from bil.models.rapm import final_history_inner_score as scorer
from bil.models.rapm.final_history_selection import FIXED_RIDGE, INNER_ORIGINS, Specification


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
        data={**keys, "season_type": np.array(["regular"]), "season_start_year": np.array([season])},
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
            block.origin, date(2023, 1, index + 1), block.stop, block.season,
            block.receipt_sha256, block.predictions_sha256, block.keys, block.predictions
        )
        blocks.append(block)
        canonical.append(_view({key: value.copy() for key, value in block_keys.items()}, 2023))
    source = SimpleNamespace(registry=None, _project=lambda *_args, **_kwargs: object())
    monkeypatch.setattr(scorer, "_forecast", lambda _season, cutoff, *_args: canonical[cutoff.day - 1])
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
        blocks.append(scorer.FrozenBlock(
            block.origin, date(2023, 1, index + 1), block.stop, block.season,
            block.receipt_sha256, block.predictions_sha256, block.keys, block.predictions
        ))
        canonical.append(_view({key: value.copy() for key, value in block_keys.items()}, 2023))
    blocks[3].keys["possession_seq"][0] = 99
    monkeypatch.setattr(scorer, "_forecast", lambda _season, cutoff, *_args: canonical[cutoff.day - 1])
    with pytest.raises(ValueError, match="ordered forecast keys"):
        scorer._canonical_views(
            SimpleNamespace(registry=None, _project=lambda *_args, **_kwargs: object()), blocks
        )

