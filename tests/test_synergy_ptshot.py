"""Offline tests for the #673 Synergy pin and PtShot capture (synthetic data only)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import duckdb
import pytest

from bil.data import synergy_ptshot as sp
from bil.data.local_capture import FetchResponse, PoliteClient
from bil.data.maintainer_capture import MaintainerCaptureError, run_capture

# --- Synergy -------------------------------------------------------------------------------


def _synergy_parquet(tmp: Path, name: str, rows: list[dict[str, Any]]) -> bytes:
    path = tmp / f"src-{name}"
    con = duckdb.connect()
    cols = list(sp.SYNERGY_REQUIRED) + ["player_name"]
    values = ", ".join(
        "(" + ", ".join(repr(r.get(c)) if r.get(c) is not None else "NULL" for c in cols) + ")"
        for r in rows
    )
    con.execute(
        f"copy (select * from (values {values}) t({', '.join(cols)})) to '{path}' (format parquet)"
    )
    return path.read_bytes()


def _row(player: int, team: int, poss: int, *, side: str = "offensive", **kw: Any) -> dict:
    row: dict[str, Any] = {
        "player_id": player,
        "team_id": team,
        "play_type": "Isolation",
        "type_grouping": side.title(),
        "season": 2025,
        "season_type": "regular-season",
        "per_mode": "totals",
        "player_name": f"P{player}",
    }
    row.update({c: 1 for c in sp.SYNERGY_COUNT_COLUMNS})
    row.update({c: 0.5 for c in sp.SYNERGY_RATE_COLUMNS})
    row.update(poss=poss, pts=poss)
    row.update(kw)
    return row


def _mirror(
    tmp_path: Path, files: Mapping[tuple[int, str, str], list[dict]]
) -> tuple[dict[tuple[int, str, str], tuple[str, int, int]], dict[str, bytes]]:
    pins, blobs = {}, {}
    for i, (key, rows) in enumerate(files.items()):
        name = sp.synergy_asset_name(*key)
        data = _synergy_parquet(tmp_path, name, rows)
        pins[key] = (hashlib.sha256(data).hexdigest(), len(data), 1000 + i)
        blobs[f"{sp.RELEASE_BASE}/{sp.SYNERGY_TAG}/{name}"] = data
    return pins, blobs


def test_pin_table_parses_and_covers_every_asset() -> None:
    assert set(sp.SYNERGY_PINS) == set(sp.synergy_keys())
    assert len(sp.SYNERGY_PINS) == 11 * (11 + 7)
    with pytest.raises(sp.SynergyPtShotError):
        sp.parse_pin_table("2016 offensive notaplaytype 1 2 abc")
    with pytest.raises(sp.SynergyPtShotError):
        sp.parse_pin_table("2016 offensive cut 1 2 a\n2016 offensive cut 1 2 a")


def test_capture_verify_and_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {
        (2025, "offensive", "isolation"): [
            _row(1, 10, 30),
            _row(1, 11, 10),  # traded player, second team
            _row(2, 10, 5),
            _row(267634, 1610612746, 7),  # a Synergy-side ID
        ],
        (2025, "offensive", "spotup"): [_row(1, 10, 60, play_type="Spotup")],
        (2025, "defensive", "isolation"): [_row(2, 10, 9, side="defensive")],
    }
    pins, blobs = _mirror(tmp_path, files)
    monkeypatch.setitem(sp.SYNERGY_ID_ALIASES, (2025, 267634, 1610612746), 1628462)
    dest = tmp_path / "capture"
    manifest = sp.capture_synergy(dest, pins=pins, fetch=blobs.__getitem__)
    assert len(manifest["artifacts"]) == 3
    assert not (dest / sp.synergy_asset_name(2025, "offensive", "spotup")).stat().st_mode & 0o222
    rows = sp.read_synergy_rows(dest, pins)
    assert len(rows) == 6
    alias = next(r for r in rows if r["source_player_id"] == 267634)
    assert alias["player_id"] == 1628462

    profile = {r["player_id"]: r for r in sp.synergy_profile(rows)}
    p1 = profile[1]
    assert p1["off_isolation_poss"] == 40  # summed over both teams
    assert p1["off_poss_listed"] == 100
    assert p1["off_isolation_share"] == pytest.approx(0.4)
    assert p1["off_cut_poss"] is None and p1["off_cut_share"] is None  # missing, not zero
    assert p1["def_poss_listed"] is None
    assert profile[2]["def_isolation_share"] == pytest.approx(1.0)


def test_capture_rejects_changed_bytes_and_existing_destination(tmp_path: Path) -> None:
    pins, blobs = _mirror(tmp_path, {(2025, "offensive", "cut"): [_row(1, 10, 3)]})
    tampered = {url: data + b"x" for url, data in blobs.items()}
    with pytest.raises(sp.SynergyPtShotError, match="mismatch"):
        sp.capture_synergy(tmp_path / "a", pins=pins, fetch=tampered.__getitem__)
    assert not (tmp_path / "a").exists()
    (tmp_path / "b").mkdir()
    with pytest.raises(sp.SynergyPtShotError, match="exists"):
        sp.capture_synergy(tmp_path / "b", pins=pins, fetch=blobs.__getitem__)


def test_read_rejects_rows_contradicting_the_asset(tmp_path: Path) -> None:
    key = (2025, "offensive", "cut")
    pins, blobs = _mirror(tmp_path, {key: [_row(1, 10, 3, season=2024)]})
    dest = tmp_path / "c"
    sp.capture_synergy(dest, pins=pins, fetch=blobs.__getitem__)
    sp.verify_synergy_capture(dest, pins)  # bytes match their pins
    with pytest.raises(sp.SynergyPtShotError, match="contradicts"):
        sp.read_synergy_rows(dest, pins)
    with pytest.raises(sp.SynergyPtShotError, match="does not match its pin"):
        sp.read_synergy_rows(dest)  # the real module pins


def test_pins_from_inventory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sp, "FIRST_SEASON_END", 2025)
    monkeypatch.setattr(sp, "LAST_SEASON_END", 2025)
    data = b"payload"
    inventory = [
        {"name": sp.synergy_asset_name(*k), "size": len(data), "id": 7} for k in sp.synergy_keys()
    ]
    pins = sp.pins_from_inventory(inventory, lambda url: data)
    assert len(pins) == 18
    assert pins[(2025, "offensive", "cut")] == (hashlib.sha256(data).hexdigest(), 7, 7)
    with pytest.raises(sp.SynergyPtShotError, match="no asset"):
        sp.pins_from_inventory(inventory[1:], lambda url: data)


# --- Clock ---------------------------------------------------------------------------------


def test_origin_season_end_and_lag_one() -> None:
    assert sp.origin_season_end(date(2025, 7, 31)) == 2025
    assert sp.origin_season_end(date(2025, 8, 1)) == 2026
    rows = [{"season_end": 2024}, {"season_end": 2025}]
    assert sp.prior_season_rows(rows, date(2025, 5, 1)) == [{"season_end": 2024}]
    assert sp.prior_season_rows(rows, date(2025, 10, 22)) == rows


def test_bubble_restart_stays_in_2019_20() -> None:
    # Seeding games and playoffs ran 2020-07-30 to 2020-10-11.
    for origin in (date(2020, 8, 10), date(2020, 9, 15), date(2020, 10, 11)):
        assert sp.origin_season_end(origin) == 2020
        assert sp.prior_season_rows([{"season_end": 2020}], origin) == []
    assert sp.origin_season_end(date(2020, 10, 12)) == 2021
    assert sp.prior_season_rows([{"season_end": 2020}], date(2020, 12, 22)) == [
        {"season_end": 2020}
    ]


def test_strict_tier_needs_received_before_origin() -> None:
    rows = [
        {"season_end": 2024},  # mirror row: no receipt
        {"season_end": 2024, "received_utc": "2026-12-20T00:00:00Z"},
        {"season_end": 2024, "received_utc": "2024-10-01T00:00:00Z"},
    ]
    origin = datetime(2024, 11, 1, tzinfo=UTC)
    assert sp.prior_season_rows(rows, date(2024, 11, 1), origin) == [rows[2]]
    with pytest.raises(sp.SynergyPtShotError):
        sp.prior_season_rows(rows, date(2024, 11, 1), datetime(2024, 11, 1))
    with pytest.raises(sp.SynergyPtShotError, match="next UTC day"):
        sp.prior_season_rows(rows, date(2024, 11, 2), origin)
    with pytest.raises(sp.SynergyPtShotError, match="next UTC day"):
        sp.prior_season_rows(rows, date(2024, 10, 25), origin)
    evening = datetime(2024, 11, 2, 0, 30, tzinfo=UTC)  # 7:30 PM ET on 1 November
    assert sp.prior_season_rows(rows, date(2024, 11, 1), evening) == [rows[2]]
    naive = [{"season_end": 2024, "received_utc": "2024-10-01T00:00:00"}]
    with pytest.raises(MaintainerCaptureError, match="without a timezone"):
        sp.prior_season_rows(naive, date(2024, 11, 1), origin)


# --- PtShot --------------------------------------------------------------------------------

HEADERS = [
    "PLAYER_ID",
    "PLAYER_NAME",
    "PLAYER_LAST_TEAM_ID",
    "PLAYER_LAST_TEAM_ABBREVIATION",
    "AGE",
    "GP",
    "G",
    "FGA_FREQUENCY",
    "FGM",
    "FGA",
    "FG_PCT",
    "EFG_PCT",
    "FG2A_FREQUENCY",
    "FG2M",
    "FG2A",
    "FG2_PCT",
    "FG3A_FREQUENCY",
    "FG3M",
    "FG3A",
    "FG3_PCT",
]


def ptshot_payload(
    spec: sp.PtShotSpec, fga_by_player: Mapping[int, int], *, echo: bool = True, **override: Any
) -> bytes:
    rows = []
    for pid, fga in fga_by_player.items():
        fg3a = fga // 3
        rows.append(
            [pid, f"P{pid}", 10, "AAA", 25.0, 50, 50, 1.0, fga // 2, fga, 0.5, 0.5, 0.6,
             (fga - fg3a) // 2, fga - fg3a, 0.5, 0.3, fg3a // 3, fg3a, 0.33]
        )  # fmt: skip
    body: dict[str, Any] = {
        "resource": "leaguedashptshot",
        "resultSets": [{"name": "LeagueDashPTShots", "headers": HEADERS, "rowSet": rows}],
    }
    if echo:
        body["parameters"] = sp.ptshot_params(spec)
    body.update(override)
    return json.dumps(body).encode()


def test_ptshot_specs_and_params() -> None:
    specs = sp.ptshot_specs([2025])
    assert len(specs) == 20
    assert len(sp.ptshot_specs(range(2016, 2027))) == 220
    assert len({s.key for s in specs}) == 20
    with pytest.raises(sp.SynergyPtShotError):
        sp.ptshot_specs([2027])  # in-progress season
    spec = sp.PtShotSpec(2025, "regular-season", "close_def", "0-2 Feet - Very Tight")
    query = parse_qs(urlparse(sp.ptshot_url(spec)).query, keep_blank_values=True)
    assert query["CloseDefDistRange"] == ["0-2 Feet - Very Tight"]
    assert query["Season"] == ["2024-25"] and query["SeasonType"] == ["Regular Season"]
    assert query["DribbleRange"] == [""] and len(query) == 35
    assert sp.ptshot_url(spec).startswith("https://stats.nba.com/stats/leaguedashplayerptshot?")
    with pytest.raises(sp.SynergyPtShotError):
        sp.ptshot_params(sp.PtShotSpec(2025, "regular-season", "close_def", "0-1 Feet"))


def test_parse_ptshot_valid_and_rejections() -> None:
    spec = sp.PtShotSpec(2025, "regular-season", "dribbles", "0 Dribbles")
    (row,) = sp.parse_ptshot(spec, ptshot_payload(spec, {7: 90}))
    assert row["player_id"] == 7 and row["fga"] == 90 and row["fg3a"] == 30
    assert row["dimension"] == "dribbles" and row["last_team_id"] == 10
    assert sp.validate_ptshot(spec, ptshot_payload(spec, {7: 90}, echo=False)) == (True, None)

    other = sp.PtShotSpec(2025, "regular-season", "dribbles", "1 Dribble")
    ok, err = sp.validate_ptshot(spec, ptshot_payload(other, {7: 90}))
    assert not ok and "echoed DribbleRange" in str(err)
    assert not sp.validate_ptshot(spec, ptshot_payload(spec, {}))[0]  # empty rowSet
    assert not sp.validate_ptshot(spec, b"<html>blocked</html>")[0]
    assert not sp.validate_ptshot(spec, ptshot_payload(spec, {7: 90}, resultSets=[]))[0]
    bad = json.loads(ptshot_payload(spec, {7: 90}))
    bad["resultSets"][0]["rowSet"][0][9] = -1
    assert not sp.validate_ptshot(spec, json.dumps(bad).encode())[0]
    dup = json.loads(ptshot_payload(spec, {7: 90}))
    dup["resultSets"][0]["rowSet"] *= 2
    assert not sp.validate_ptshot(spec, json.dumps(dup).encode())[0]


class FakeNet:
    def __init__(self, responses: Mapping[str, bytes]) -> None:
        self.responses = dict(responses)

    def __call__(self, url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        return FetchResponse(status=200, body=self.responses[url], headers={}, final_url=url)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 20, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _capture_ptshot(store: Path, fga: Mapping[str, Mapping[int, int]]) -> None:
    """Capture one season; ``fga`` maps dimension -> player FGA for each of its ranges."""
    specs = [s for s in sp.ptshot_specs([2025]) if s.dimension in fga]
    net = FakeNet({sp.ptshot_url(s): ptshot_payload(s, fga[s.dimension]) for s in specs})
    run_capture(
        store,
        sp.ptshot_requests(specs),
        client=PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1),
        version=sp.VERSION,
        attribution="NBA.com",
        max_requests=100,
        confirmed=True,
        env={"BIL_MAINTAINER_CAPTURE": "1"},
        now_fn=Clock(),
    )


def _store(store: Path, fga: Mapping[str, Mapping[int, int]]) -> Path:
    _capture_ptshot(store, fga)
    return store


def test_ptshot_store_rows_and_partition(tmp_path: Path) -> None:
    # Overall 100 FGA; each of 4 close_def ranges 25 -> ratio 1.0.
    _capture_ptshot(tmp_path, {"overall": {7: 100}, "close_def": {7: 25}})
    rows = sp.read_ptshot_rows(tmp_path)
    assert len(rows) == 5
    assert all(r["received_utc"] and r["sha256"] for r in rows)
    report = sp.ptshot_partition_check(rows)
    assert report["2025:regular-season:close_def"] == {
        "complete": True,
        "fga_ratio_to_overall": pytest.approx(1.0),
    }


def test_partition_check_catches_ignored_range_filter(tmp_path: Path) -> None:
    # Every range returned the overall table: ranges sum to 4x overall.
    _capture_ptshot(tmp_path, {"overall": {7: 100}, "close_def": {7: 100}})
    with pytest.raises(sp.SynergyPtShotError, match="filter ignored"):
        sp.ptshot_partition_check(sp.read_ptshot_rows(tmp_path))


def test_partition_check_catches_incomplete_or_unanchored_dimensions(tmp_path: Path) -> None:
    # Three of four ranges, each returning the overall table: caught per range.
    rows = sp.read_ptshot_rows(_store(tmp_path / "a", {"overall": {7: 100}, "close_def": {7: 100}}))
    partial = [r for r in rows if r["range_value"] != "6+ Feet - Wide Open"]
    with pytest.raises(sp.SynergyPtShotError, match="filter ignored"):
        sp.ptshot_partition_check(partial)
    # Ranges without the overall table cannot be checked.
    rows = sp.read_ptshot_rows(_store(tmp_path / "b", {"overall": {7: 100}, "close_def": {7: 25}}))
    with pytest.raises(sp.SynergyPtShotError, match="no overall"):
        sp.ptshot_partition_check([r for r in rows if r["dimension"] != "overall"])
    # A complete dimension summing past the tolerance, with no single range at the overall.
    rows = sp.read_ptshot_rows(_store(tmp_path / "c", {"overall": {7: 100}, "close_def": {7: 30}}))
    with pytest.raises(sp.SynergyPtShotError, match="x overall"):
        sp.ptshot_partition_check(rows)


def test_cli_ptshot_refuses_without_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BIL_MAINTAINER_CAPTURE", raising=False)
    with pytest.raises(SystemExit, match="maintainer-run"):
        sp.main(["capture-ptshot", str(tmp_path / "s"), "--confirm-maintainer-run"])
    assert not (tmp_path / "s").exists()


def test_build_end_to_end(tmp_path: Path) -> None:
    pins, blobs = _mirror(
        tmp_path, {(2025, "offensive", "isolation"): [_row(1, 10, 30), _row(2, 10, 5)]}
    )
    syn = tmp_path / "syn"
    sp.capture_synergy(syn, pins=pins, fetch=blobs.__getitem__)
    store = tmp_path / "pt"
    _capture_ptshot(store, {"overall": {1: 100, 3: 10}, "touch_time": {1: 33, 3: 3}})
    appearances = tmp_path / "app.parquet"
    duckdb.connect().execute(
        "copy (select * from (values (2025::smallint, 1::bigint, 2000.0, true, 'regular'), "
        "(2025, 2, 100.0, true, 'regular'), (2025, 4, 1500.0, true, 'regular'), "
        "(2025, 1, 50.0, true, 'playoffs')) "
        f"t(season_end, player_id, minutes, canonical_played, season_type)) to '{appearances}'"
    )
    out = tmp_path / "out"
    record = sp.build(
        out, synergy_dir=syn, ptshot_store=store, appearances=appearances, synergy_pins=pins
    )
    join = record["synergy"]["join"]["by_season"]["2025"]
    assert join["players"] == 2 and join["matched"] == 2
    assert join["minutes_share"] == pytest.approx(2100 / 3600)
    assert join["missing_over_1000_min"] == 1
    assert record["ptshot"]["requests_built"] == 4
    assert record["ptshot"]["join"]["matched"] == 1  # player 3 never appeared
    con = duckdb.connect()
    profile = con.execute(
        f"select player_id, off_isolation_share from '{out / 'synergy_player_profile.parquet'}'"
    ).fetchall()
    assert profile == [(1, 1.0), (2, 1.0)]
    types = dict(
        con.execute(
            f"select column_name, column_type from (describe select * from "
            f"'{out / 'synergy_player_profile.parquet'}')"
        ).fetchall()
    )
    assert types["off_cut_poss"] == "BIGINT"  # all-null column keeps its declared type
    assert set(record["files"]) == {
        "synergy_player_team_season.parquet",
        "synergy_player_profile.parquet",
        "ptshot_player_season.parquet",
    }
    with pytest.raises(sp.SynergyPtShotError, match="exists"):
        sp.build(out, synergy_dir=syn, ptshot_store=None, appearances=None)
