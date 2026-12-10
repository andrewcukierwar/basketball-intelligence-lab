"""Offline tests for the maintainer-run Era-1 capture script (#492). No network."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "capture_era1", Path(__file__).parents[1] / "scripts" / "capture_era1_nba_stats.py"
)
assert _spec is not None and _spec.loader is not None
cap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cap)


def test_guard_refuses_without_maintainer_confirmation() -> None:
    with pytest.raises(SystemExit, match="maintainer-run"):
        cap.guard({}, confirmed=True)
    with pytest.raises(SystemExit, match="maintainer-run"):
        cap.guard({"BIL_MAINTAINER_CAPTURE": "1"}, confirmed=False)
    cap.guard({"BIL_MAINTAINER_CAPTURE": "1"}, confirmed=True)  # both present: ok


def test_build_url_shape() -> None:
    url = cap.build_url(1946, "Regular Season", "P")
    assert url.startswith("https://stats.nba.com/stats/leaguegamelog?")
    assert "Season=1946-47" in url and "PlayerOrTeam=P" in url and "LeagueID=00" in url


def test_parse_payload_requires_leaguegamelog_result_set() -> None:
    payload = {"resultSets": [{"name": "LeagueGameLog", "headers": ["A", "B"], "rowSet": [[1, 2]]}]}
    assert cap.parse_payload(payload) == [{"A": 1, "B": 2}]
    with pytest.raises(ValueError, match="no LeagueGameLog"):
        cap.parse_payload({"resultSets": []})


def test_era_null_map_by_season() -> None:
    row = {
        "REB": 0,
        "MIN": 0,
        "OREB": 0,
        "STL": 0,
        "TOV": 0,
        "FG3M": 0,
        "FG3A": 0,
        "FG3_PCT": 0.0,
        "PTS": 30,
        "AST": 5,
    }
    early = cap.canonical_row(dict(row), grain="P", season_start_year=1946)
    assert early["PTS"] == 30 and early["AST"] == 5
    for col in ("REB", "MIN", "OREB", "STL", "TOV", "FG3M", "FG3A", "FG3_PCT"):
        assert early[col] is None, col
    mid = cap.canonical_row(dict(row), grain="P", season_start_year=1975)
    assert mid["REB"] == 0 and mid["MIN"] == 0 and mid["STL"] == 0  # recorded (value kept verbatim)
    assert mid["TOV"] is None and mid["FG3M"] is None  # player TOV/3PT not yet recorded
    team75 = cap.canonical_row(dict(row), grain="T", season_start_year=1975)
    assert team75["TOV"] == 0  # team TOV recorded from 1973-74 (pilot must verify)
    modern = cap.canonical_row(dict(row), grain="P", season_start_year=1993)
    assert modern["TOV"] == 0 and modern["FG3M"] == 0


def test_plus_minus_placeholder_nullification() -> None:
    rows = [{"PLUS_MINUS": 0}, {"PLUS_MINUS": 0}]
    assert all(r["PLUS_MINUS"] is None for r in cap.nullify_placeholder_plus_minus(rows))
    mixed = [{"PLUS_MINUS": 0}, {"PLUS_MINUS": 5}]
    assert cap.nullify_placeholder_plus_minus(mixed)[1]["PLUS_MINUS"] == 5
