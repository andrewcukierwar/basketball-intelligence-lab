"""Offline tests for the #674 ESPN G League capture (synthetic payloads, no network)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data import gleague_espn_674 as g
from bil.data.local_capture import FetchResponse, PoliteClient
from bil.data.pre_nba_priors import IdentityMaps

ENV = {"BIL_MAINTAINER_CAPTURE": "1"}


def _scoreboard(season: int, events: list[dict[str, Any]]) -> bytes:
    return json.dumps(
        {"leagues": [{"slug": "nba-development", "season": {"year": season}}], "events": events}
    ).encode()


def _event(event_id: str, start: str, season: int = 2023, kind: int = 2, done: bool = True):
    return {
        "id": event_id,
        "date": start,
        "season": {"year": season, "type": kind},
        "status": {"type": {"completed": done}},
    }


STATS_OK = ["31", "27", "11-15", "1-2", "3-10", "8", "3", "0", "1", "1", "2", "6", "1", "+23"]


def _athlete(athlete_id: str, stats: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "athlete": {"id": athlete_id, "displayName": f"A{athlete_id}"},
        "starter": True,
        "didNotPlay": False,
        "stats": stats,
        **extra,
    }


def _summary(
    event_id: str = "401",
    *,
    completed: bool = True,
    home: list[dict[str, Any]] | None = None,
    away: list[dict[str, Any]] | None = None,
    keys: tuple[str, ...] = g.BOX_KEYS,
    season_type: int = 2,
) -> bytes:
    home = home if home is not None else [_athlete("11", STATS_OK)]
    away = (
        away
        if away is not None
        else [_athlete("22", ["10", "4", "2-3", "0-1", "0-0"] + ["1"] * 8 + ["-5"])]
    )
    return json.dumps(
        {
            "header": {
                "id": event_id,
                "league": {"slug": "nba-development"},
                "season": {"year": 2023, "type": season_type},
                "competitions": [
                    {
                        "date": "2023-01-16T23:00Z",
                        "status": {"type": {"completed": completed}},
                        "competitors": [
                            {"team": {"id": "1"}, "homeAway": "home"},
                            {"team": {"id": "2"}, "homeAway": "away"},
                        ],
                    }
                ],
            },
            "boxscore": {
                "players": [
                    {"team": {"id": "1"}, "statistics": [{"keys": list(keys), "athletes": home}]},
                    {"team": {"id": "2"}, "statistics": [{"keys": list(keys), "athletes": away}]},
                ]
            },
        }
    ).encode()


def test_probe_days_are_third_saturdays_except_the_bubble() -> None:
    assert g.probe_day(2023) == date(2023, 1, 21)
    assert g.probe_day(2023).weekday() == 5
    assert g.probe_day(2021) == date(2021, 2, 20)
    first, last = g.season_window(2021)
    assert first <= date(2021, 2, 10) and date(2021, 3, 11) <= last
    assert len(g.season_days(2023)) == 198


def test_parse_scoreboard_accepts_the_day_and_the_next_eastern_day() -> None:
    raw = _scoreboard(
        2023,
        [_event("1", "2023-01-16T18:00Z"), _event("2", "2023-01-17T06:30Z", done=False)],
    )
    season, events = g.parse_scoreboard(date(2023, 1, 16), raw)
    assert season == 2023
    assert [(e.event_id, e.completed) for e in events] == [("1", True)]  # unfinished skipped
    postponed = {"id": "3", "status": {"type": {"completed": False}}}  # no date, no season
    assert len(g.parse_scoreboard(date(2023, 1, 16), _scoreboard(2023, [postponed]))[1]) == 0
    late = _scoreboard(2023, [_event("4", "2023-01-17T06:30Z")])  # 01:30 Eastern next day
    assert len(g.parse_scoreboard(date(2023, 1, 16), late)[1]) == 1


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        (json.dumps({"leagues": [{"slug": "nba"}], "events": []}).encode(), "not a G League"),
        (_scoreboard(2023, [_event("1", "2023-01-19T18:00Z")]), "not on the day"),
        (_scoreboard(2023, [_event("x", "2023-01-16T18:00Z")]), "numeric id"),
        (
            _scoreboard(2023, [_event("1", "2023-01-16T18:00Z"), _event("1", "2023-01-16T19:00Z")]),
            "duplicate",
        ),
    ],
)
def test_parse_scoreboard_rejects(raw: bytes, match: str) -> None:
    with pytest.raises(g.GLeagueEspnError, match=match):
        g.parse_scoreboard(date(2023, 1, 16), raw)
    assert g.validate_scoreboard(date(2023, 1, 16))(raw)[0] is False


def test_validators_reject_rather_than_crash_on_any_malformed_payload() -> None:
    day = date(2023, 1, 16)
    bad_scoreboards = [
        b"[]",
        b"not json",
        _scoreboard(2023, ["x"]),  # type: ignore[list-item]
        _scoreboard(2023, [_event("1", "2023-01-16T18:00")]),  # no timezone
    ]
    for raw in bad_scoreboards:
        assert g.validate_scoreboard(day)(raw)[0] is False
    for raw in (b"[]", b"{}", b"null", json.dumps({"header": []}).encode()):
        assert g.validate_summary("401")(raw)[0] is False


def test_empty_day_reporting_the_current_season_means_no_coverage() -> None:
    assert g.parse_scoreboard(date(2017, 1, 14), _scoreboard(2027, [])) == (2027, [])


def test_parse_summary_rows_and_single_free_throw_points() -> None:
    dnp = {"athlete": {"id": "33"}, "didNotPlay": True, "stats": []}
    rows = g.parse_summary("401", _summary(home=[_athlete("11", STATS_OK), dnp]))
    assert [r["espn_athlete_id"] for r in rows] == [11, 22]
    first = rows[0]
    assert first["home"] is True and first["opponent_espn_id"] == 2
    assert (first["fgm"], first["fga"], first["fg3m"], first["ftm"], first["fta"]) == (
        11,
        15,
        1,
        3,
        10,
    )
    assert first["plus_minus"] == 23 and rows[1]["plus_minus"] == -5
    assert first["ft_points"] == 27 - 2 * 10 - 3  # 4 points from 3 made free throws
    assert first["game_date"] == "2023-01-16" and first["season_type"] == "regular-season"
    counts = g.consistency(rows)
    assert counts == {
        "rows": 2,
        "ft_points_out_of_range": 0,
        "ft_points_above_ftm": 1,
        "rebounds_mismatch": 1,
    }


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        (_summary(completed=False), "not completed"),
        (_summary(event_id="999"), "header id"),
        (_summary(keys=g.BOX_KEYS[:-1]), "unexpected box score columns"),
        (_summary(home=[_athlete("11", ["1", "2", "5-4"] + ["0"] * 11)]), "makes exceed"),
        (
            _summary(home=[_athlete("11", ["1", "2", "1-2", "2-2", "0-0"] + ["0"] * 9)]),
            "threes exceed",
        ),
        (_summary(home=[_athlete("22", STATS_OK)]), "duplicate athlete"),
        (_summary(home=[_athlete("11", ["x"] + STATS_OK[1:])]), "whole number"),
        (_summary(home=[], away=[]), "no players"),
    ],
)
def test_parse_summary_rejects(raw: bytes, match: str) -> None:
    event_id = "401"
    with pytest.raises(g.GLeagueEspnError, match=match):
        g.parse_summary(event_id, raw)
    assert g.validate_summary(event_id)(raw)[0] is False


def test_blank_minutes_and_plus_minus_are_null() -> None:
    blank = ["--", "4", "2-3", "0-1", "0-0", "1", "1", "1", "1", "1", "0", "1", "1", "--"]
    rows = g.parse_summary("401", _summary(home=[_athlete("11", blank)]))
    assert (rows[0]["minutes"], rows[0]["plus_minus"]) == (None, None)


def test_summary_requests_keep_completed_in_scope_games() -> None:
    events = {
        e.event_id: e
        for e in (
            g.Event("1", "2023-01-16T18:00Z", 2023, 2, True),
            g.Event("2", "2023-01-16T19:00Z", 2023, 2, False),
            g.Event("3", "2023-04-10T19:00Z", 2023, 3, True),
            g.Event("4", "2022-10-20T19:00Z", 2023, 1, True),
            g.Event("5", "2024-01-16T19:00Z", 2024, 2, True),
        )
    }
    keys = [r.key for r in g.summary_requests(events, [2023])]
    assert keys == ["summary:1", "summary:3"]


class FakeNet:
    def __init__(self, routes: Mapping[str, bytes]) -> None:
        self.routes = dict(routes)
        self.calls: list[str] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        self.calls.append(url)
        if url.startswith(f"{g.BASE}/scoreboard"):
            body = self.routes.get(url, _scoreboard(2023, []))
        else:
            body = self.routes[url]
        return FetchResponse(status=200, body=body, headers={}, final_url=url)


def _capture(store: Path, net: FakeNet, days: list[date], seasons: list[int]) -> None:
    client = PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1)
    common: dict[str, Any] = {
        "client": client,
        "version": g.VERSION,
        "attribution": g.ATTRIBUTION,
        "confirmed": True,
        "env": ENV,
        "max_requests": 100,
    }
    stamps = iter(datetime(2026, 12, 21, 12, 0, n, tzinfo=UTC) for n in range(0, 60))
    common["now_fn"] = lambda: next(stamps)
    g.run_capture(store, g.scoreboard_requests(days), **common)
    events = g.captured_events(store)
    g.run_capture(
        store, g.scoreboard_requests(days) + g.summary_requests(events, seasons), **common
    )


def test_capture_then_build_links_nba_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    day = date(2023, 1, 16)
    net = FakeNet(
        {
            g.scoreboard_url(day): _scoreboard(2023, [_event("401", "2023-01-16T23:00Z")]),
            g.summary_url("401"): _summary(),
        }
    )
    store = tmp_path / "store"
    _capture(store, net, [day, date(2023, 1, 17)], [2023])
    assert net.calls.count(g.summary_url("401")) == 1
    report = g.probe_report(store, [2023])
    assert report["2023"] == {"day": "2023-01-21", "captured": False}

    maps = IdentityMaps(ncaa_to_espn={}, espn_to_nba={"11": (1630001, ("A11",))}, quarantined={})
    monkeypatch.setattr(g, "verify_mirror", lambda mirror, pins: {})
    monkeypatch.setattr(g, "identity_maps", lambda paths: maps)
    record = g.build(tmp_path / "v1", store=store, mirror_dir=tmp_path / "mirror")
    assert record["rows"] == 2 and record["games"] == 1 and record["completed_games_listed"] == 1
    assert record["by_season"]["2023:regular-season"]["athletes_with_nba_id"] == 1
    assert record["by_season"]["2023:regular-season"]["completed_games_listed"] == 1
    table = tmp_path / "v1" / "gleague_espn_player_game.parquet"
    assert table.stat().st_mode & 0o777 == 0o444
    linked = duckdb.connect().execute(
        "select espn_athlete_id, nba_player_id from read_parquet(?) order by 1", [str(table)]
    )
    assert linked.fetchall() == [(11, 1630001), (22, None)]
    again = g.build(tmp_path / "v2", store=store, mirror_dir=tmp_path / "mirror")
    assert again["files"] == record["files"]
    with pytest.raises(g.GLeagueEspnError, match="already exists"):
        g.build(tmp_path / "v1", store=store, mirror_dir=tmp_path / "mirror")


def test_capture_all_discovers_games_and_stops_when_nothing_is_pending(tmp_path: Path) -> None:
    day = date(2022, 10, 20)  # inside the 2023 window
    net = FakeNet(
        {
            g.scoreboard_url(day): _scoreboard(2023, [_event("401", "2022-10-20T23:00Z")]),
            g.summary_url("401"): _summary(),
        }
    )
    client = PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1)
    stamps = iter(datetime(2026, 12, 21, 12, n // 60, n % 60, tzinfo=UTC) for n in range(3600))
    store = tmp_path / "store"
    passes = g.capture_all(
        store,
        [2023],
        client=client,
        max_requests=1000,
        confirmed=True,
        env=ENV,
        now_fn=lambda: next(stamps),
        sleep_fn=lambda _: None,
    )
    assert [p["pending_at_start"] for p in passes] == [198, 1]
    assert net.calls.count(g.summary_url("401")) == 1
    capped = g.capture_all(
        tmp_path / "capped",
        [2023],
        client=client,
        max_requests=5,
        confirmed=True,
        env=ENV,
        now_fn=lambda: next(stamps),
        sleep_fn=lambda _: None,
    )
    assert [p["stop_reason"] for p in capped] == ["max_requests"]
    with pytest.raises(SystemExit):
        g.capture_all(tmp_path / "x", [2023], client=client, max_requests=1, confirmed=True, env={})
    with pytest.raises(SystemExit):
        g.capture_all(
            tmp_path / "y", [2023], client=client, max_requests=1, confirmed=False, env=ENV
        )


def test_capture_all_does_not_hammer_a_permanently_bad_request(tmp_path: Path) -> None:
    day = date(2022, 10, 20)
    net = FakeNet(
        {
            g.scoreboard_url(day): _scoreboard(2023, [_event("401", "2022-10-20T23:00Z")]),
            g.summary_url("401"): b"[]",
        }
    )
    client = PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1)
    stamps = iter(datetime(2026, 12, 21, 13, n // 60, n % 60, tzinfo=UTC) for n in range(3600))
    passes = g.capture_all(
        tmp_path / "store",
        [2023],
        client=client,
        max_requests=300,
        confirmed=True,
        env=ENV,
        now_fn=lambda: next(stamps),
        sleep_fn=lambda _: None,
    )
    assert len(passes) == 2
    assert net.calls.count(g.summary_url("401")) == 1


def test_run_probe_fetches_one_box_score_per_covered_season(tmp_path: Path) -> None:
    day = g.probe_day(2023)
    net = FakeNet(
        {
            g.scoreboard_url(day): _scoreboard(
                2023, [_event("402", f"{day}T20:00Z"), _event("401", f"{day}T18:00Z")]
            ),
            g.summary_url("401"): _summary("401"),
            g.scoreboard_url(g.probe_day(2017)): _scoreboard(2027, []),
        }
    )
    client = PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1)
    stamps = iter(datetime(2026, 12, 21, 14, n // 60, n % 60, tzinfo=UTC) for n in range(3600))
    report = g.run_probe(
        tmp_path / "store",
        [2017, 2023],
        client=client,
        confirmed=True,
        env=ENV,
        now_fn=lambda: next(stamps),
        sleep_fn=lambda _: None,
    )
    assert report["2017"]["covered"] is False and "box_score_ok" not in report["2017"]
    assert report["2023"]["covered"] is True
    assert (report["2023"]["box_score_event"], report["2023"]["box_score_ok"]) == ("401", True)
    assert net.calls.count(g.summary_url("402")) == 0


def test_capture_refuses_without_the_maintainer_flags(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        g.main(["probe", str(tmp_path / "s")])


def test_rows_as_of_applies_date_and_receipt() -> None:
    rows = [
        {"game_date": "2023-01-16", "received_utc": "2026-12-21T12:00:00Z"},
        {"game_date": "2023-01-20", "received_utc": "2026-12-21T12:00:00Z"},
    ]
    assert len(g.rows_as_of(rows, date(2023, 1, 18))) == 1
    strict = datetime(2023, 1, 18, 23, 0, tzinfo=UTC)
    assert g.rows_as_of(rows, date(2023, 1, 18), strict) == []  # back-captured: never strict
    with pytest.raises(g.GLeagueEspnError, match="next UTC day"):
        g.rows_as_of(rows, date(2023, 1, 18), datetime(2023, 1, 25, tzinfo=UTC))


PLACEHOLDER = ["--", "0", "0-0", "0-0", "0-0"] + ["0"] * 9


def _anonymous(stats: list[str]) -> dict[str, Any]:
    return {"athlete": {"id": None, "displayName": None}, "didNotPlay": False, "stats": stats}


def test_espn_placeholder_row_is_skipped() -> None:
    raw = _summary(home=[_athlete("11", STATS_OK), _anonymous(PLACEHOLDER)])
    assert {r["espn_athlete_id"] for r in g.parse_summary("401", raw)} == {11, 22}
    assert g.validate_summary("401")(raw)[0] is True


def test_anonymous_row_with_recorded_stats_still_fails() -> None:
    raw = _summary(home=[_athlete("11", STATS_OK), _anonymous(["5", "2"] + PLACEHOLDER[2:])])
    with pytest.raises(g.GLeagueEspnError, match="athlete id"):
        g.parse_summary("401", raw)


@pytest.mark.parametrize(
    "person",
    [{"id": "0", "displayName": None}, {"id": 0}, {"id": None, "displayName": "Named Player"}],
)
def test_placeholder_stats_with_an_id_or_name_still_fail(person: dict[str, Any]) -> None:
    row = {"athlete": person, "didNotPlay": False, "stats": PLACEHOLDER}
    with pytest.raises(g.GLeagueEspnError):
        g.parse_summary("401", _summary(home=[_athlete("11", STATS_OK), row]))


@pytest.mark.parametrize("row", [{"athlete": {"id": ""}}, {}, {"athlete": None}])
def test_missing_or_empty_id_placeholders_are_skipped(row: dict[str, Any]) -> None:
    row = {**row, "didNotPlay": False, "stats": PLACEHOLDER}
    rows = g.parse_summary("401", _summary(home=[_athlete("11", STATS_OK), row]))
    assert {r["espn_athlete_id"] for r in rows} == {11, 22}


def test_short_placeholder_line_still_fails() -> None:
    row = {"athlete": {"id": None}, "didNotPlay": False, "stats": PLACEHOLDER[:3]}
    with pytest.raises(g.GLeagueEspnError):
        g.parse_summary("401", _summary(home=[_athlete("11", STATS_OK), row]))


def test_real_player_with_an_all_zero_line_is_kept() -> None:
    rows = g.parse_summary("401", _summary(home=[_athlete("11", PLACEHOLDER)]))
    assert 11 in {r["espn_athlete_id"] for r in rows}
