"""Offline tests for the #672 per-game tracking and hustle capture (synthetic payloads only)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import duckdb
import pytest

from bil.data import boxscore_tracking as bt
from bil.data.local_capture import FetchResponse, PoliteClient

GAME_A = "0022000001"
GAME_B = "0022000002"


def _stats(endpoint: bt.Endpoint, seed: int, minutes: str) -> dict[str, Any]:
    stats: dict[str, Any] = {"minutes": minutes}
    for i, field in enumerate(endpoint.fields):
        stats[field] = float(seed + i) if field in {"speed", "distance"} else seed + i
    return stats


def payload(endpoint: bt.Endpoint, game_id: str, *, empty: bool = False) -> bytes:
    def team(team_id: int, people: list[int]) -> dict[str, Any]:
        players = []
        for n, pid in enumerate(people):
            dnp = n == len(people) - 1
            players.append(
                {
                    "personId": pid,
                    "firstName": "Synthetic",
                    "familyName": f"Player{pid}",
                    "comment": "DNP - Coach's Decision" if dnp else "",
                    "statistics": _stats(endpoint, pid % 7, "0:00" if dnp else "24:30"),
                }
            )
        return {"teamId": team_id, "players": [] if empty else players, "statistics": {}}

    body = {
        "gameId": game_id,
        "homeTeamId": 1,
        "awayTeamId": 2,
        "homeTeam": team(1, [101, 102, 103]),
        "awayTeam": team(2, [201, 202]),
    }
    return json.dumps({"meta": {"version": 1}, endpoint.root: body}).encode()


class FakeNet:
    def __init__(self, responses: Mapping[str, bytes | int]) -> None:
        self.responses = dict(responses)
        self.urls: list[str] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        self.urls.append(url)
        result = self.responses.get(url, 404)
        if isinstance(result, int):
            raise HTTPError(url, result, "synthetic", {}, None)  # type: ignore[arg-type]
        return FetchResponse(status=200, body=result, headers={}, final_url=url)


def _client(net: FakeNet) -> PoliteClient:
    return PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1)


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


GAMES = [bt.Game(GAME_A, "2020-12-22"), bt.Game(GAME_B, "2020-12-23")]


def _all_ok() -> dict[str, bytes | int]:
    return {
        bt.endpoint_url(e, g.game_id): payload(e, g.game_id)
        for g in GAMES
        for e in (bt.TRACK, bt.HUSTLE)
    }


def test_guard_requires_env_and_flag() -> None:
    with pytest.raises(SystemExit, match="maintainer-run"):
        bt.guard({}, True)
    with pytest.raises(SystemExit, match="maintainer-run"):
        bt.guard({"BIL_MAINTAINER_CAPTURE": "1"}, False)
    bt.guard({"BIL_MAINTAINER_CAPTURE": "1"}, True)


def test_cli_capture_refuses_without_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BIL_MAINTAINER_CAPTURE", raising=False)
    with pytest.raises(SystemExit, match="maintainer-run"):
        bt.main(["capture", str(tmp_path / "s"), "--schedule", "x.parquet"])
    assert not (tmp_path / "s").exists()


def test_endpoint_url() -> None:
    assert bt.endpoint_url(bt.TRACK, GAME_A) == (
        "https://stats.nba.com/stats/boxscoreplayertrackv3?GameID=0022000001"
    )
    with pytest.raises(bt.TrackingCaptureError):
        bt.endpoint_url(bt.HUSTLE, "22000001&x=1")


def test_select_games_filters_and_dedupes() -> None:
    rows = [
        {"game_id": "22000002", "game_date": "2020-12-23"},
        {"game_id": "0022000001", "game_date": "2020-12-22T00:00:00"},
        {"game_id": "0022000001", "game_date": "2020-12-22"},
        {"game_id": "0012000001", "game_date": "2020-12-11"},  # preseason
        {"game_id": "0042000101", "game_date": "2021-05-22"},
        {"game_id": "0052000101", "game_date": "2021-05-18"},  # play-in
    ]
    games = bt.select_games(rows)
    assert [g.game_id for g in games] == [GAME_A, GAME_B, "0042000101"]
    assert bt.select_games(rows, before=date(2020, 12, 23)) == [bt.Game(GAME_A, "2020-12-22")]
    with pytest.raises(bt.TrackingCaptureError, match="dates"):
        bt.select_games(rows + [{"game_id": GAME_A, "game_date": "2020-12-24"}])


def test_read_schedule_rows(tmp_path: Path) -> None:
    path = tmp_path / "schedule.parquet"
    duckdb.connect().execute(
        f"copy (select '0022000001' as game_id, '2020-12-22' as game_date, 'x' as extra) "
        f"to '{path}' (format parquet)"
    )
    assert bt.read_schedule_rows([path]) == [{"game_id": GAME_A, "game_date": "2020-12-22"}]


@pytest.mark.parametrize(
    ("raw", "seconds"),
    [("26:29", 1589), ("237.000000:00", 14220), ("PT26M29.00S", 1589), ("", None), (None, None)],
)
def test_minutes_to_seconds(raw: Any, seconds: int | None) -> None:
    assert bt.minutes_to_seconds(raw) == seconds


def test_validate_payload() -> None:
    assert bt.validate_payload(bt.TRACK, GAME_A, payload(bt.TRACK, GAME_A)) == (True, None)
    ok, err = bt.validate_payload(bt.TRACK, GAME_B, payload(bt.TRACK, GAME_A))
    assert not ok and "does not match" in str(err)
    ok, err = bt.validate_payload(bt.TRACK, GAME_A, payload(bt.TRACK, GAME_A, empty=True))
    assert not ok and "no players" in str(err)
    ok, _ = bt.validate_payload(bt.TRACK, GAME_A, payload(bt.HUSTLE, GAME_A))
    assert not ok
    assert bt.validate_payload(bt.TRACK, GAME_A, b"<html>")[0] is False


def test_parse_players_columns_and_dnp() -> None:
    rows = bt.parse_players(bt.HUSTLE, GAME_A, payload(bt.HUSTLE, GAME_A))
    assert len(rows) == 5
    first = rows[0]
    assert first["person_id"] == 101 and first["is_home"] and first["opponent_team_id"] == 2
    assert "hus_contested_shots_2pt" in first and "hus_box_out_player_team_rebounds" in first
    assert first["hus_seconds"] == 1470
    dnp = [r for r in rows if r["hus_comment"]]
    assert [r["person_id"] for r in dnp] == [103, 202]
    assert all(r["hus_seconds"] == 0 for r in dnp)
    track = bt.parse_players(bt.TRACK, GAME_A, payload(bt.TRACK, GAME_A))[0]
    assert "trk_defended_at_rim_field_goals_attempted" in track


def test_parse_players_rejects_missing_field_and_duplicates() -> None:
    doc = json.loads(payload(bt.TRACK, GAME_A))
    del doc[bt.TRACK.root]["homeTeam"]["players"][0]["statistics"]["touches"]
    with pytest.raises(bt.TrackingCaptureError, match="missing"):
        bt.parse_players(bt.TRACK, GAME_A, json.dumps(doc).encode())
    doc = json.loads(payload(bt.TRACK, GAME_A))
    doc[bt.TRACK.root]["awayTeam"]["players"][0]["personId"] = 101
    with pytest.raises(bt.TrackingCaptureError, match="duplicate"):
        bt.parse_players(bt.TRACK, GAME_A, json.dumps(doc).encode())


def test_capture_is_resumable_and_records_failures(tmp_path: Path) -> None:
    responses = _all_ok()
    responses[bt.endpoint_url(bt.HUSTLE, GAME_B)] = 503
    net = FakeNet(responses)
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    first = bt.run_capture(tmp_path, GAMES, client=_client(net), now_fn=clock)
    assert first["counts"] == {"attempted": 4, "ok": 3, "failed": 1}
    assert first["stop_reason"] == "complete"
    assert all(u.startswith("https://stats.nba.com/stats/") for u in net.urls)

    net.responses[bt.endpoint_url(bt.HUSTLE, GAME_B)] = payload(bt.HUSTLE, GAME_B)
    net.urls.clear()
    second = bt.run_capture(tmp_path, GAMES, client=_client(net), now_fn=clock)
    assert net.urls == [bt.endpoint_url(bt.HUSTLE, GAME_B)]
    assert second["pairs_already_captured"] == 3
    assert second["counts"]["ok"] == 1

    runs = sorted((tmp_path / "captures").iterdir())
    assert len(runs) == 2 and all((r / "manifest.json").exists() for r in runs)
    attempts = list(bt.iter_observations(tmp_path))
    assert len(attempts) == 5
    assert [a["status"] for a in attempts if not a["ok"]] == [503]

    net.urls.clear()
    third = bt.run_capture(tmp_path, GAMES, client=_client(net), now_fn=clock)
    assert net.urls == [] and third["pairs_pending_at_start"] == 0


def test_capture_stops_on_consecutive_failures_and_cap(tmp_path: Path) -> None:
    net = FakeNet({})
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    blocked = bt.run_capture(
        tmp_path / "a", GAMES, client=_client(net), now_fn=clock, max_consecutive_failures=2
    )
    assert blocked["stop_reason"] == "consecutive_failures"
    assert blocked["counts"]["attempted"] == 2
    capped = bt.run_capture(
        tmp_path / "b", GAMES, client=_client(FakeNet(_all_ok())), now_fn=clock, max_requests=3
    )
    assert capped["stop_reason"] == "max_requests" and capped["counts"]["ok"] == 3


def test_empty_payload_is_not_counted_as_captured(tmp_path: Path) -> None:
    responses = _all_ok()
    responses[bt.endpoint_url(bt.TRACK, GAME_A)] = payload(bt.TRACK, GAME_A, empty=True)
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    bt.run_capture(tmp_path, GAMES, client=_client(FakeNet(responses)), now_fn=clock)
    assert ("track", GAME_A) not in bt.first_valid_observations(tmp_path)
    failed = [o for o in bt.iter_observations(tmp_path) if not o["ok"]]
    assert len(failed) == 1 and "validation failed" in failed[0]["error"]
    assert failed[0]["sha256"]  # the served bytes are still kept as evidence


def test_build_and_as_of(tmp_path: Path) -> None:
    store = tmp_path / "store"
    responses = _all_ok()
    responses[bt.endpoint_url(bt.HUSTLE, GAME_B)] = 503
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    bt.run_capture(store, GAMES, client=_client(FakeNet(responses)), now_fn=clock)

    rows, coverage = bt.build_rows(store)
    assert coverage["games"] == 2 and coverage["games_both_endpoints"] == 1
    assert coverage["player_rows"] == 10
    assert coverage["rows_missing_endpoint"] == {"track": 0, "hustle": 5}
    keys = [(r["game_id"], r["person_id"]) for r in rows]
    assert len(keys) == len(set(keys))

    # Retrospective tier: date rule only.
    assert {r["game_id"] for r in bt.rows_as_of(rows, date(2020, 12, 23))} == {GAME_A}
    assert len(bt.rows_as_of(rows, date(2020, 12, 24))) == 10
    # Strict tier: an origin before the December 2026 capture sees nothing, and rows missing
    # an endpoint never qualify.
    early = datetime(2020, 12, 24, tzinfo=UTC)
    assert bt.rows_as_of(rows, date(2020, 12, 24), early) == []
    late = datetime(2027, 1, 1, tzinfo=UTC)
    assert {r["game_id"] for r in bt.rows_as_of(rows, date(2020, 12, 24), late)} == {GAME_A}

    out = tmp_path / "build"
    record = bt.write_build(store, out)
    assert record["coverage"] == coverage
    table = duckdb.connect().execute(
        f"select count(*), count(distinct game_id), count(hus_deflections) "
        f"from read_parquet('{out / 'player_game.parquet'}')"
    )
    assert table.fetchone() == (10, 2, 5)
    with pytest.raises(bt.TrackingCaptureError, match="not empty"):
        bt.write_build(store, out)


# --- Regression tests for the #672 review findings ------------------------------------------


def test_drifted_payload_is_not_counted_as_captured(tmp_path: Path) -> None:
    doc = json.loads(payload(bt.HUSTLE, GAME_A))
    del doc[bt.HUSTLE.root]["homeTeam"]["players"][0]["statistics"]["boxOuts"]
    responses = _all_ok()
    responses[bt.endpoint_url(bt.HUSTLE, GAME_A)] = json.dumps(doc).encode()
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    run = bt.run_capture(tmp_path, GAMES, client=_client(FakeNet(responses)), now_fn=clock)
    assert run["counts"] == {"attempted": 4, "ok": 3, "failed": 1}
    assert ("hustle", GAME_A) not in bt.first_valid_observations(tmp_path)
    bt.build_rows(tmp_path)  # the store still builds
    bad = json.loads(payload(bt.TRACK, GAME_A))
    bad[bt.TRACK.root]["homeTeam"]["players"][0]["statistics"]["touches"] = "n/a"
    assert bt.validate_payload(bt.TRACK, GAME_A, json.dumps(bad).encode())[0] is False


def test_parquet_schema_is_declared_not_inferred(tmp_path: Path) -> None:
    store = tmp_path / "store"
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    bt.run_capture(
        store, GAMES, client=_client(FakeNet(_all_ok())), endpoints=[bt.TRACK], now_fn=clock
    )
    out = tmp_path / "build"
    bt.write_build(store, out)
    described = duckdb.connect().execute(
        f"describe select * from read_parquet('{out / 'player_game.parquet'}')"
    )
    types = {name: kind for name, kind, *_ in described.fetchall()}
    expected = {
        "hus_deflections": "DOUBLE",
        "hus_received_utc": "VARCHAR",
        "game_date": "DATE",
        "trk_seconds": "BIGINT",
    }
    assert {k: types[k] for k in expected} == expected
    assert list(types) == list(bt.output_schema())
    assert sorted(p.name for p in out.iterdir()) == ["coverage.json", "player_game.parquet"]


def test_permanently_empty_games_do_not_stall_the_queue(tmp_path: Path) -> None:
    games = [bt.Game(f"00220000{n:02d}", f"2020-12-{n + 10:02d}") for n in range(1, 8)]
    responses: dict[str, bytes | int] = {}
    for n, game in enumerate(games):
        for e in (bt.TRACK, bt.HUSTLE):
            responses[bt.endpoint_url(e, game.game_id)] = payload(e, game.game_id, empty=n < 3)
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    for _ in range(3):
        bt.run_capture(tmp_path, games, client=_client(FakeNet(responses)), now_fn=clock)
    assert len(bt.first_valid_observations(tmp_path)) == 8  # the four good games, both sides


def test_manifest_is_written_when_the_run_raises(tmp_path: Path) -> None:
    def broken(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        raise RuntimeError("incomplete read")

    client = PoliteClient(fetcher=broken, min_interval=0.0, jitter=0.0, max_retries=1)
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    with pytest.raises(RuntimeError):
        bt.run_capture(tmp_path, GAMES, client=client, now_fn=clock)
    (run_dir,) = (tmp_path / "captures").iterdir()
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["stop_reason"].startswith("error: RuntimeError")


def test_strict_clock_uses_received_time(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 12, 20, 6, 0, tzinfo=UTC))
    bt.run_capture(tmp_path, GAMES[:1], client=_client(FakeNet(_all_ok())), now_fn=clock)
    rows, _ = bt.build_rows(tmp_path)
    row = rows[0]
    assert row["trk_received_utc"] > row["trk_observed_utc"]
    between = datetime.fromisoformat(row["hus_received_utc"].replace("Z", "+00:00"))
    assert bt.rows_as_of(rows, date(2021, 1, 1), between) == []
    later = between + timedelta(seconds=1)
    assert len(bt.rows_as_of(rows, date(2021, 1, 1), later)) == 5
    with pytest.raises(bt.TrackingCaptureError, match="timezone"):
        bt.rows_as_of(rows, date(2021, 1, 1), datetime(2027, 1, 1))


def test_non_finite_values_become_null() -> None:
    raw = payload(bt.TRACK, GAME_A).replace(b'"speed": 3.0', b'"speed": NaN', 1)
    assert b"NaN" in raw
    rows = bt.parse_players(bt.TRACK, GAME_A, raw)
    assert sum(r["trk_speed"] is None for r in rows) == 1
