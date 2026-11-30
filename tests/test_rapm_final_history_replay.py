import json

import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.rapm import final_history_replay as replay


def write_manifest(directory, artifact):
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps({"outputs": {artifact.name: sha256_file(artifact)}}))
    return sha256_file(manifest)


def test_possession_replay_requires_the_exact_block_and_keys(tmp_path, monkeypatch):
    directory = tmp_path / "processed/expected_impact/issue-36-v1"
    directory.mkdir(parents=True)
    path = directory / "predictions.npz"
    np.savez_compressed(
        path,
        block=np.asarray(["2023-R1", "2023-R2", "2023-R1"]),
        game_id=np.asarray(["0023", "0024", "0023"]),
        possession_seq=np.asarray([2, 1, 1]),
        ei=np.asarray([5.0, 7.0, 3.0]),
    )
    monkeypatch.setattr(replay, "EI_MANIFEST", write_manifest(directory, path))
    candidate = {
        "game_id": np.asarray(["0023", "0023"]),
        "possession_seq": np.asarray([1, 2]),
        "ei": np.asarray([3.0, 5.0]),
    }
    receipt = replay.verify_possession_replay(tmp_path, "2023-R1", candidate)
    assert receipt["rows"] == 2
    assert receipt["maximum_absolute_gap"] == {"ei": 0.0}
    with pytest.raises(ValueError, match="exactly match"):
        replay.verify_possession_replay(tmp_path, "2023-R2", candidate)
    with pytest.raises(ValueError, match="above"):
        replay.verify_possession_replay(
            tmp_path, "2023-R1", {**candidate, "ei": np.asarray([3.001, 5.0])}
        )


def test_game_replay_uses_only_pinned_outer_keys_and_both_margin_anchors(tmp_path, monkeypatch):
    directory = tmp_path / "processed/team_outcomes/issue-39-v1"
    directory.mkdir(parents=True)
    path = directory / "predictions.csv"
    path.write_text(
        "game_id,season,game_id,ei_margin,team_rating_margin\n"
        "0022,2022,0022,7.0,8.0\n"
        "0023,2023,0023,3.0,2.0\n"
        "0024,2024,0024,5.0,5.5\n"
    )
    monkeypatch.setattr(replay, "TEAM_MANIFEST", write_manifest(directory, path))
    candidate = {
        "game_id": np.asarray(["0024", "0023"]),
        "ei": np.asarray([5.0, 3.0]),
        "team": np.asarray([5.5, 2.0]),
    }
    receipt = replay.verify_game_replay(tmp_path, candidate)
    assert receipt["games"] == 2
    assert receipt["maximum_absolute_gap"] == {"ei": 0.0, "team": 0.0}
    with pytest.raises(ValueError, match="gap for team"):
        replay.verify_game_replay(tmp_path, {**candidate, "team": np.asarray([5.5, 2.02])})
    with pytest.raises(ValueError, match="aligned finite"):
        replay.verify_game_replay(tmp_path, {**candidate, "team": np.asarray([5.5, np.nan])})
    path.write_text(path.read_text() + "tampering\n")
    with pytest.raises(ValueError, match="unexpected input digest"):
        replay.verify_game_replay(tmp_path, candidate)
