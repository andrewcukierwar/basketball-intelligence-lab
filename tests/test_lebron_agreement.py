import json
from pathlib import Path

import numpy as np

from bil.models.lebron.agreement import (
    Snapshot,
    choose,
    compare,
    html_table,
    snapshot_rows,
    static_rows,
    stats,
)


def test_static_rows_skip_incomplete_players_and_map_bref_ids(tmp_path: Path) -> None:
    players = [
        {"nba_id": 1, "bref_id": "a01", "minutes": 1000, "o_lebron": 1.0, "d_lebron": -0.5,
         "lebron": 0.5},
        {"nba_id": 2, "minutes": 0, "o_lebron": 1.0, "d_lebron": 0.0, "lebron": 1.0},
        {"nba_id": None, "minutes": 900, "o_lebron": 1.0, "d_lebron": 0.0, "lebron": 1.0},
    ]  # fmt: skip
    (tmp_path / "2022-23.json").write_text(json.dumps({"season": "2022-23", "players": players}))
    (tmp_path / "2022-23.receipt.json").write_text("{}")
    published, bref = static_rows(tmp_path)
    assert published.minutes == {(2022, 1): 1000.0}
    assert published.values["D-LEBRON"] == {(2022, 1): -0.5}
    assert bref == {"a01": 1}


def test_html_table_and_traded_player_weighting() -> None:
    html = (
        "<table><tr><th>x</th></tr><tr><td>1</td></tr></table>"
        "<table><tr><th>bref_id</th><th>Season</th><th>Minutes</th><th>LEBRON</th></tr>"
        "<tr><td>a01</td><td>2019-20</td><td>300</td><td>+2.0</td></tr>"
        "<tr><td>a01</td><td>2019-20</td><td>100</td><td>-2.0</td></tr>"
        "<tr><td>zz9</td><td>2019-20</td><td>500</td><td>1.0</td></tr></table>"
    )
    rows = html_table(html, "LEBRON")
    assert len(rows) == 3
    published, unmapped = snapshot_rows(rows, {"a01": 7}, ["LEBRON"])
    assert unmapped == 1
    assert published.minutes == {(2019, 7): 400.0}
    assert published.values["LEBRON"] == {(2019, 7): 1.0}


def test_choose_prefers_the_latest_off_season_snapshot() -> None:
    def snap(ts: str) -> tuple[str, Snapshot]:
        return ts, Snapshot("p", ts, Path(f"{ts}.html"))

    dates = [snap("20210301000000"), snap("20210601000000"), snap("20210901000000")]
    assert choose(2020, dates) == (dates[2][1], "off-season")
    later = [snap("20220101000000"), snap("20230101000000")]
    assert choose(2020, later) == (later[0][1], "after next season began")
    assert choose(2020, [snap("20210301000000")]) is None


def test_stats_and_compare_on_a_scaled_copy() -> None:
    ours = np.array([1.0, 2.0, 3.0, 4.0])
    out = stats(ours, 0.5 * ours, np.ones(4))
    assert out["pearson"] == out["spearman"] == out["pearson_minutes_weighted"] == 1.0
    assert out["slope_published_on_ours"] == 0.5
    assert out["mean_difference"] == 1.25
    keys = [(2020, i) for i in range(4)]
    minutes = dict.fromkeys(keys, 600.0) | {(2020, 0): 100.0}
    block = compare(dict(zip(keys, ours, strict=True)), dict(zip(keys, ours, strict=True)), minutes)
    assert block is not None
    assert block["pooled"]["n"] == 3
    assert set(block["by_season"]) == {"2020"}
