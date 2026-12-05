import json
from pathlib import Path

import numpy as np
import pytest

from bil.models.lebron import agreement
from bil.models.lebron.agreement import (
    Snapshot,
    _rank,
    choose,
    compare,
    crosswalk,
    html_table,
    latest_static,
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


def test_spearman_uses_average_ranks_for_ties() -> None:
    np.testing.assert_array_equal(_rank(np.array([2.0, 1.0, 2.0, 3.0])), [2.5, 1.0, 2.5, 4.0])
    # Row order cannot change a tied comparison.
    ours = np.array([1.0, 2.0, 2.0, 3.0, 4.0])
    theirs = np.array([1.0, 3.0, 2.0, 3.0, 5.0])
    w = np.ones(5)
    order = np.array([4, 2, 0, 3, 1])
    assert stats(ours, theirs, w)["spearman"] == stats(ours[order], theirs[order], w)["spearman"]


def test_html_table_keeps_rows_with_duplicate_headers() -> None:
    html = (
        "<table><tr><th>Season</th><th>LEBRON</th><th>Tier</th><th>Tier</th></tr>"
        "<tr><td>2020-21</td><td>1.5</td><td>A</td><td>B</td></tr>"
        "<tr><td>2020-21</td><td>0.5</td><td>C</td><td>D</td></tr></table>"
    )
    rows = html_table(html, "LEBRON")
    assert rows == [
        {"Season": "2020-21", "LEBRON": "1.5", "Tier": "A", "Tier.1": "B"},
        {"Season": "2020-21", "LEBRON": "0.5", "Tier": "C", "Tier.1": "D"},
    ]


def test_crosswalk_adds_ids_from_tables_without_overriding() -> None:
    tables = [[{"bref_id": "old01", "NBA ID": "11"}, {"bref_id": "a01", "NBA ID": "99"}]]
    assert crosswalk(tables, {"a01": 7}) == {"a01": 7, "old01": 11}


def test_latest_static_picks_the_newest_capture_with_season_files(tmp_path: Path) -> None:
    for day, files in (("2026-12-01", True), ("2026-12-04", True), ("2026-12-09", False)):
        folder = tmp_path / day / "static"
        folder.mkdir(parents=True)
        if files:
            (folder / "2022-23.json").write_text("{}")
    assert latest_static(tmp_path) == tmp_path / "2026-12-04" / "static"


def test_run_refuses_before_the_freeze_is_committed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agreement, "_committed", lambda path: False)
    with pytest.raises(RuntimeError, match="not committed"):
        agreement.run(tmp_path, tmp_path, tmp_path / "out.json")
    assert not (tmp_path / "out.json").exists()


def test_zero_prior_ratings_split_offense_and_defense_and_center_on_the_season() -> None:
    from datetime import date

    from bil.models.lebron import rapm
    from bil.models.rapm.multiseason import build_matrix

    rng = np.random.default_rng(8)
    n = 3000
    draws = np.array([rng.permutation(np.arange(1, 13))[:10] for _ in range(n)])
    off, dfn = np.sort(draws[:, :5], axis=1), np.sort(draws[:, 5:], axis=1)
    noise = rng.normal(0, 10, n)
    y = {f"{t}:{c}": 100.0 + noise for t in rapm.TARGETS for c in ("season", "asof")}
    for c in ("season", "asof"):
        y[f"shooter:{c}"] = y[f"shooter:{c}"] + 5.0 * (off == 2).any(axis=1)
        y[f"team:{c}"] = y[f"team:{c}"] - 5.0 * (dfn == 11).any(axis=1)
    start = date(2020, 12, 22).toordinal()
    rows = rapm.Rows(
        season=np.full(n, 2020, dtype=np.int64),
        day=np.repeat(np.arange(start, start + 30), n // 30).astype(np.int64),
        y=y,
        design=build_matrix(off, dfn),
    )
    lambdas = {c: {"shooter": 0.001, "team": 0.001} for c in ("classic", "2026")}
    out = agreement.zero_prior_ratings(rows, [2020, 2021], lambdas, 365.0)
    o, d = out["classic_zero_prior_off"], out["classic_zero_prior_def"]
    assert {k[0] for k in o} == {2020}  # a season without rows adds nothing
    assert o[(2020, 2)] == max(o.values()) and d[(2020, 11)] == max(d.values())
    counts = np.asarray(rows.design.on_court.sum(axis=0)).ravel()
    m = rows.design.size
    for name, w in (("classic_zero_prior_off", counts[:m]), ("2026_zero_prior_def", counts[m:])):
        values = np.array([out[name][(2020, p)] for p in rows.design.player_ids])
        assert float((values * w).sum()) == pytest.approx(0.0, abs=1e-6)
    total = out["classic_zero_prior_total"][(2020, 2)]
    assert total == pytest.approx(o[(2020, 2)] + d[(2020, 2)])
