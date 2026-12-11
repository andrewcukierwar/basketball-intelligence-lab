"""Offline tests for the maintainer-run Era-1 capture script (#492). No network."""

from __future__ import annotations

import hashlib
import importlib.util
import json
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
    assert "Counter=0" in url  # nba_api default; the pilot compares against 1000 (#506)
    assert "Counter=1000" in cap.build_url(1946, "Regular Season", "P", counter=1000)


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


def test_main_stores_verbatim_response_bytes_and_manifests_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Distinctive whitespace/key order proves no re-serialization happens (#506).
    body = (
        b'{  "resultSets" : [ { "rowSet" : [[1, 2], [3, 4]], "headers" : ["A", "B"],'
        b' "name" : "LeagueGameLog" } ] }'
    )
    seen_urls: list[str] = []

    def fake_fetch(url: str) -> bytes:
        seen_urls.append(url)
        return body

    monkeypatch.setattr(cap, "_fetch", fake_fetch)
    monkeypatch.setattr(cap.time, "sleep", lambda _seconds: None)
    monkeypatch.setenv("BIL_MAINTAINER_CAPTURE", "1")
    output = tmp_path / "capture"
    assert (
        cap.main([str(output), "--pilot-only", "--confirm-maintainer-run", "--counter", "0"]) == 0
    )
    assert len(seen_urls) == 6  # 3 pilot seasons x Regular Season x P/T grains
    assert all("Counter=0" in url for url in seen_urls)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1 and len(manifest["requests"]) == 6
    for entry in manifest["requests"]:
        stored = (output / entry["name"]).read_bytes()
        assert stored == body
        assert entry["sha256"] == hashlib.sha256(body).hexdigest()
        assert entry["bytes"] == len(body)
        assert entry["rows"] == 2  # parse_payload count check, no dead transformation
