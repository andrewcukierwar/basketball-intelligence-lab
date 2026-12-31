"""No private inputs or network access."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import vorp_joint as joint
import vorp_preview as preview


def test_boxes_do_not_see_today_or_other_players():
    b = pd.DataFrame({k: [2, 5, 7, 8, 3] for k in joint.COUNTS})
    b["player_id"] = [1, 1, 1, 1, 2]
    b["game_date"] = pd.to_datetime(
        ["2015-01-01", "2015-01-02", "2015-01-02", "2015-01-03", "2015-01-01"]
    )
    before, final = joint.rolling(b, 1)
    np.testing.assert_allclose(before.pts, [0, 1, 1, 6.5, 0])
    np.testing.assert_allclose(final.pts, [14.5, 3])


def test_joint_cross_products_equal_expanded_possessions_with_signed_defense():
    boxes = pd.DataFrame({"player_id": np.arange(10)})
    skills = pd.DataFrame({"x": np.arange(10) * 0.2})
    row = np.arange(10)
    panel = dict(
        row=np.array([row, row[::-1]]),
        n=np.array([2.0, 1.0]),
        pts=np.array([3.0, 2.0]),
        year=np.array([2025, 2025]),
        home=np.array([3, 3]),
        h=np.array([1, -1]),
    )
    players, gram, rhs = joint.equations(panel, boxes, skills, 5)
    np.testing.assert_array_equal(players, row)
    # Two home possessions for the first lineup, one away possession for the reverse.
    first = np.r_[np.zeros(22), 1, 1, np.ones(5), np.zeros(10), -np.ones(5), 1, 2, -7]
    second = np.r_[
        np.zeros(22), 1, -1, np.zeros(5), np.ones(5), -np.ones(5), np.zeros(5), -1, 7, -2
    ]
    design = np.stack([first, first, second])
    y = np.array([100, 200, 200])
    np.testing.assert_allclose(gram, design.T @ design, atol=1e-12)
    np.testing.assert_allclose(rhs, design.T @ y, atol=1e-12)


def test_external_ids_need_unambiguous_matches():
    roster = pd.DataFrame({"Player": ["Test Jr.", "B"]}, index=[-1, 4])
    draft = pd.DataFrame({"player_id": [2], "player_name": ["Tést"]})
    assert preview.identity(roster, draft).tolist() == [2, 4]
    with pytest.raises(ValueError):
        preview.identity(roster, pd.concat([draft, draft]))
    with pytest.raises(ValueError):
        preview.identity(roster, draft.assign(player_id=4))
    with pytest.raises(ValueError):
        preview.identity(roster, draft.assign(player_name="C"))


def test_held_values_never_affect_calibration_or_normalization():
    ids = [1, -5, 2, 10, 3]
    x = pd.DataFrame({"skill": [1, 4, 2, np.nan, 3]}, index=ids)
    y = pd.DataFrame({"off": [1.0, 2.0, 2.0, 5.0, 3.0], "def": 0.0}, index=ids)
    fit = preview.calibrate(x, y, 5)
    x.loc[-5, "skill"] = 1000
    y.loc[[-5, 10], "off"] = 5000
    pd.testing.assert_frame_equal(fit, preview.calibrate(x, y, 5))
    assert preview.apply(x, fit).loc[10, "off"] == pytest.approx(2)


def test_exact_requires_both_sides_full_precision_and_all_players():
    ref = pd.DataFrame({"off": [0.25, 0.0], "def": [-0.25, 0.0], "total": [0.0, 0.0]}, index=[2, 3])
    pred = ref.copy()
    pred.loc[2, ["off", "def"]] = [0.251, -0.251]
    got = preview.score(ref, pred.iloc[::-1])
    assert got["all_exact"] == 1
    assert got["off"]["same_2dp"] == got["total"]["exact"] == 2
    for invalid in [pred.iloc[:1], pd.concat([pred, pred]), pred.assign(total=np.nan)]:
        with pytest.raises(ValueError):
            preview.score(ref, invalid)


def test_calibration_cannot_mask_an_independent_failure():
    exact = {"n": 3, "all_exact": 3}
    miss = {"n": 3, "all_exact": 2}
    for a, b in [(exact, miss), (miss, exact)]:
        with pytest.raises(SystemExit, match="NOT EXACT"):
            preview.require_exact({"preview": a, "joint": b}, 3)
    preview.require_exact({"preview": exact, "joint": exact}, 3)


def test_opt_in_export_only_uses_advertised_season_resources(tmp_path):
    import json

    import vorp_export

    called = []

    def fake(path):
        called.append(path)
        return json.dumps(
            {
                "seasons": [
                    {"season": 2025, "players": True, "games": True},
                    {"season": 2026, "players": True, "draft": True},
                ]
            }
        ).encode()

    out = tmp_path / "private"
    vorp_export.export(out, 0, fetch=fake)
    assert called == [
        "seasons",
        "quality",
        "seasons/2025/players",
        "seasons/2026/players",
        "seasons/2026/draft",
    ]
    assert [
        json.loads(row)["path"] for row in (out / "receipts.jsonl").read_text().splitlines()
    ] == called
    with pytest.raises(FileExistsError):
        vorp_export.export(out, 0, fetch=fake)
