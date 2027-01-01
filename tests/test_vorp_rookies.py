"""Local synthetic fixtures only: no NBA results or ratings files needed."""

import runpy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

mod = runpy.run_path(str(Path(__file__).parents[1] / "scripts/vorp_rookies.py"))
project = mod["project"]


@pytest.fixture
def data(tmp_path):
    def write(name, columns, rows):
        path = tmp_path / "processed" / f"{name}.parquet"
        path.parent.mkdir(exist_ok=True, parents=True)
        pd.DataFrame(rows, columns=["player_id", *columns]).to_parquet(path)

    picks = ["draft_year", "overall_pick"]
    write("nba-enrich-v2/draft_history", picks, [(1, 2023, 1), (2, 2025, 30)])
    write("m15-draft-2026-v1/draft_supplement", picks, [(3, 2026, 1), (4, 2026, 45), (5, 2027, 5)])
    write(
        "nba-enrich-v2/player_index",
        ["from_year", "height_in"],
        [(1, 2023, 80), (2, 2025, 76), (8, 2002, 84)],
    )
    write(
        "player-age-v2-2026-11-29/player_age",
        ["birth_date"],
        [(1, "2003-02-01"), (2, "2003-02-01"), (3, "2007-02-01")],
    )
    new = "m15-newcomers-2027-v1"
    write(f"{new}/players", ["height_in"], [(3, 83)])
    body = ["season_end", *mod["BODY"]]
    write("nba-enrich-v2/draft_combine", body, [(1, 2024, 79, 200, 82, 105)])
    write(f"{new}/combine", body, [(3, 2027, 82, 220, 86, 110), (5, 2028, 90, 260, 92, 120)])
    college = ["ncaa_season_end", "o_poss", *mod["COLLEGE"]]

    def row(pid, year, makes):
        return [pid, year, 500, makes, *([10] * (len(mod["COLLEGE"]) - 1))]

    write(
        "pre-nba-674/v4/ncaa_player_season",
        college,
        [row(1, 2023, 20), row(1, 2024, 90), row(3, 2026, 50)],
    )
    write("college-links-939-v1/ncaa_player_season", college, [row(6, 2026, 40), row(5, 2027, 95)])
    return tmp_path


def test_prospect_season_keys(data):
    index = pd.read_parquet(data / "processed/nba-enrich-v2/player_index.parquet").set_index(
        "player_id"
    )
    years = pd.Series({1: 2023, 3: 2026, 4: 2026, 5: 2026, 6: 2026}).rename_axis("player_id")
    x = mod["_features"](data / "processed", years, index)
    assert x.index.tolist() == [1, 3, 4, 6]
    assert x.loc[[1, 3, 6], "nc_fgm"].tolist() == [4, 10, 8]
    assert x["first"].tolist() == [1, 1, 0, 0]
    assert x.loc[3, "height_in"] == 82


def test_projection_cutoff_and_schema(data):
    def box(pid, year, scale):
        return dict(player_id=pid, year=year, poss=200, **{k: scale for k in mod["STATS"]})

    boxes = pd.DataFrame([box(1, 2023, 10), box(1, 2023, 30), box(2, 2025, 16), box(2, 2025, 14)])
    ids = np.array([4, 3, 3, 1, 5, 6, 999])
    result = project(data, boxes, ids)
    assert result.index.tolist() == [4, 3, 6]
    assert result.index.name == "player_id" and result.index.dtype.kind == "i"
    assert result.columns.tolist() == [*mod["STATS"], "poss", "age", "height_in"]
    assert np.isfinite(result).all().all() and result.poss.eq(100).all()
    assert result.loc[3, "age"] == pytest.approx(20, abs=0.01)
    assert result.loc[4, "age"] == pytest.approx(22, abs=0.01)
    assert result.ast.between(7.5, 10).all()
    np.testing.assert_allclose(result.pts, 2 * result.fgm + result.fg3m + result.ftm)
    extra = pd.DataFrame([box(1, 2024, 999), box(3, 2026, 999), box(8, 2022, 999)] * 2)
    pd.testing.assert_frame_equal(result, project(data, pd.concat([boxes, extra]), ids))
    pd.testing.assert_frame_equal(result.loc[[3]], project(data, boxes, np.array([3])))
    assert project(data, boxes, np.array([1, 999])).empty
