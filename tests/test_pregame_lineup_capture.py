"""Pre-tip lineup capture (#489): ESPN summary polling, strict pre-tip guard, join rates."""

from __future__ import annotations

import json
import stat
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bil.data.local_capture import (
    ESPN_SCOREBOARD_URL,
    FetchResponse,
    PoliteClient,
    lineup_join_coverage,
    object_path,
    parse_pregame_lineups,
    run_pregame_lineup_capture,
)
from bil.models.availability_489_eval import assemble_capture_records

NOW = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)

SCOREBOARD = {
    "events": [
        {
            "id": "401859100",
            "date": "2026-12-01T00:30:00Z",
            "competitions": [
                {
                    "competitors": [
                        {"homeAway": "home", "team": {"id": "2", "abbreviation": "BOS"}},
                        {"homeAway": "away", "team": {"id": "25", "abbreviation": "NYK"}},
                    ],
                    "odds": [
                        {
                            "provider": {"name": "DraftKings"},
                            "details": "BOS -5.5",
                            "spread": -5.5,
                            "overUnder": 224.5,
                            "moneyline": {"home": -200, "away": 170},
                        }
                    ],
                }
            ],
        },
        {
            "id": "401859101",
            "date": "2026-11-30T23:00:00Z",
            "competitions": [{"competitors": [], "odds": []}],
        },
    ]
}

SUMMARY = {
    "rosters": [
        {
            "team": {"id": "2"},
            "athletes": [
                {"id": "4065658", "starter": True, "position": "PG"},
                {"id": "4065717", "starter": True, "position": "SF"},
                {"id": "9999999", "starter": False, "didNotPlay": True},
            ],
        },
        {
            "team": {"id": "25"},
            "athletes": [{"id": "3134908", "starter": True, "position": "C"}],
        },
    ]
}


def _bytes(payload: object) -> bytes:
    return json.dumps(payload).encode()


def test_receipt_builder_uses_latest_lineup_at_origin_and_independent_closing(tmp_path: Path):
    store = tmp_path / "captures"
    market = tmp_path / "market"
    team_ids = ("2", "25")
    full_rosters = [
        {
            "team": {"id": team},
            "athletes": [{"id": str(100 * side + spot), "starter": True} for spot in range(1, 6)],
        }
        for side, team in enumerate(team_ids, 1)
    ]
    identities = {
        item["id"]: int(item["id"]) + 1000 for team in full_rosters for item in team["athletes"]
    }
    athlete_map = tmp_path / "athletes.json"
    athlete_map.write_text(
        json.dumps({"known_at": NOW.isoformat(), "athlete_to_player": identities})
    )

    def capture(minute: int, rosters: list, details: str) -> None:
        def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
            if url == ESPN_SCOREBOARD_URL:
                scoreboard = json.loads(_bytes(SCOREBOARD))
                scoreboard["events"][0]["competitions"][0]["odds"][0]["details"] = details
                return FetchResponse(200, _bytes(scoreboard), {}, url)
            assert url.endswith("event=401859100")
            return FetchResponse(200, _bytes({"rosters": rosters}), {}, url)

        run_pregame_lineup_capture(
            store,
            client=PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0),
            now_fn=lambda: NOW + timedelta(minutes=minute),
            market_store=market,
        )

    game = {
        "game_id": "0022600001",
        "espn_event_id": "401859100",
        "espn_home_team_id": "2",
        "espn_away_team_id": "25",
        "origin_at": (NOW + timedelta(minutes=20)).isoformat(),
        "actual_tip_at": (NOW + timedelta(minutes=25)).isoformat(),
        "arms": {"baseline": {"1101": 22.0}},
        "closing_home_spread": -99.0,
    }
    unknown_tip = {
        **game,
        "game_id": "0022600002",
        "espn_event_id": "401859101",
        "actual_tip_at": None,
    }
    capture(10, full_rosters, "BOS -4")
    capture(23, full_rosters, "BOS -6")
    capture(27, full_rosters, "BOS -9")  # before scheduled tip, but after actual tip
    records, coverage = assemble_capture_records(
        [game, unknown_tip], store, market, athlete_map, provider="DraftKings"
    )
    first = records[0]
    assert first["confirmed_starters"] == {
        "2": [1101, 1102, 1103, 1104, 1105],
        "25": [1201, 1202, 1203, 1204, 1205],
    }
    assert first["lineup_captured_at"] == (NOW + timedelta(minutes=10)).isoformat()
    assert first["closing_home_spread"] == -6
    assert first["arms"] == game["arms"]
    assert coverage["complete_lineup_rate"] == 0.5
    assert records[1]["lineup_status"] == "unknown_actual_tip"
    assert "closing_home_spread" not in records[1]

    capture(18, [], "BOS -5")  # successful empty update supersedes the prior roster snapshot
    records, coverage = assemble_capture_records(
        [game], store, market, athlete_map, provider="DraftKings"
    )
    assert records[0]["lineup_status"] == "incomplete_starters"
    assert coverage["games_with_complete_lineups"] == 0
    assert records[0]["closing_home_spread"] == -6

    # Receipts without per-event observation clocks would hide empty fetches; refuse them.
    manifest = sorted((store / "captures" / "pregame-lineups").glob("*/manifest.json"))[-1]
    legacy = json.loads(manifest.read_bytes())
    del legacy["lineup_observed_utc_by_event"]
    manifest.chmod(0o644)
    manifest.write_text(json.dumps(legacy))
    with pytest.raises(ValueError, match="per-event observation clocks"):
        assemble_capture_records([game], store, market, athlete_map, provider="DraftKings")


def test_parse_pregame_lineups_extracts_starters():
    rows = parse_pregame_lineups(_bytes(SUMMARY), "401859100", NOW)
    assert len(rows) == 4
    starters = [r for r in rows if r["starter"]]
    assert {r["espn_athlete_id"] for r in starters} == {"4065658", "4065717", "3134908"}
    assert all(r["espn_event_id"] == "401859100" for r in rows)
    assert rows[0]["captured_at"].endswith("Z")
    assert parse_pregame_lineups(_bytes({"header": {}}), "401859100", NOW) == []


def test_parse_nested_box_lineup_only_when_summary_still_pregame():
    payload = {
        "header": {
            "id": "401859100",
            "competitions": [{"status": {"type": {"state": "pre"}}}],
        },
        "boxscore": {
            "players": [
                {
                    "team": {"id": "2"},
                    "statistics": [
                        {
                            "athletes": [
                                {"athlete": {"id": "4065658"}, "starter": True},
                                {"athlete": {"id": "4065717"}, "starter": "false"},
                            ]
                        }
                    ],
                }
            ],
        },
    }
    rows = parse_pregame_lineups(_bytes(payload), "401859100", NOW)
    assert [(r["espn_athlete_id"], r["starter"]) for r in rows] == [
        ("4065658", True),
        ("4065717", False),
    ]
    assert parse_pregame_lineups(_bytes(payload), "401859101", NOW) == []
    payload["header"]["competitions"][0]["status"]["type"]["state"] = "post"
    assert parse_pregame_lineups(_bytes(payload), "401859100", NOW) == []


def test_lineup_join_coverage_rates():
    rows = parse_pregame_lineups(_bytes(SUMMARY), "401859100", NOW)
    coverage = lineup_join_coverage(
        rows,
        athlete_to_player={"4065658": 1627885, "4065717": 1627759, "3134908": 1629028},
        event_to_game={"401859100": "0022600001"},
        scheduled_event_ids=["401859100", "401859101"],
    )
    assert coverage["scheduled_events"] == 2
    assert coverage["scheduled_joined_events"] == 1
    assert coverage["scheduled_join_rate"] == 0.5
    assert coverage["athlete_rows"] == 4
    assert coverage["athlete_join_rate"] == 0.75
    assert coverage["starter_join_rate"] == 1.0
    assert coverage["event_join_rate"] == 1.0
    assert coverage["unmatched_athletes"] == ["9999999"]


def test_lineup_capture_skips_post_tip_and_records_market(tmp_path: Path):
    fetched: list[str] = []

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        fetched.append(url)
        if url == ESPN_SCOREBOARD_URL:
            return FetchResponse(200, _bytes(SCOREBOARD), {}, url)
        if "summary?event=401859100" in url:
            return FetchResponse(200, _bytes(SUMMARY), {}, url)
        raise AssertionError(f"unexpected fetch (post-tip?) : {url}")

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    market_store = tmp_path / "market-eval"
    manifest = run_pregame_lineup_capture(
        tmp_path / "store",
        client=client,
        now_fn=lambda: NOW,
        event_ids=["401859100", "401859101"],
        market_store=market_store,
    )
    assert manifest["failures"] == []
    assert manifest["lineup_rows"] == 4
    assert manifest["starter_rows"] == 3
    assert manifest["skipped_post_tip_events"] == ["401859101"]
    assert not any("401859101" in url for url in fetched)
    assert manifest["market_eval"]["accepted"] == 1
    # Summary payload is content-addressed and immutable (0444).
    summary_entry = next(e for e in manifest["entries"] if e["key"] == "summary_401859100")
    stored = object_path(tmp_path / "store", summary_entry["sha256"])
    assert stat.S_IMODE(stored.stat().st_mode) == 0o444


def test_lineup_capture_unknown_tip_explicit_id_is_never_fetched(tmp_path: Path):
    fetched: list[str] = []

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        fetched.append(url)
        if url == ESPN_SCOREBOARD_URL:
            return FetchResponse(200, _bytes(SCOREBOARD), {}, url)
        raise AssertionError(f"unexpected fetch: {url}")

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    manifest = run_pregame_lineup_capture(
        tmp_path / "store", client=client, now_fn=lambda: NOW, event_ids=["999999999"]
    )
    assert manifest["skipped_unknown_tip_events"] == ["999999999"]
    assert manifest["lineup_rows"] == 0
    assert not any("summary" in url for url in fetched)


def test_lineup_capture_naive_clock_refused(tmp_path: Path):
    client = PoliteClient(
        fetcher=lambda url, headers, timeout: FetchResponse(200, b"{}", {}, url),
        min_interval=0.0,
        jitter=0.0,
        max_retries=1,
    )
    try:
        run_pregame_lineup_capture(
            tmp_path / "store", client=client, now_fn=lambda: datetime(2026, 12, 1)
        )
        raise AssertionError("naive clock accepted")
    except Exception as exc:  # noqa: BLE001 - assert the refusal type below
        assert "timezone-aware" in str(exc)


def test_lineup_capture_discards_payload_when_tip_crosses_during_fetch(tmp_path: Path):
    from datetime import timedelta

    tip = NOW + timedelta(minutes=30)
    ticks = iter(
        [
            NOW,  # run start
            NOW,  # scoreboard observed
            NOW,  # pre-fetch check
            tip + timedelta(minutes=1),  # post-fetch: crossed
            tip + timedelta(minutes=1),  # (spare)
            tip + timedelta(minutes=1),
        ]
    )

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        if url == ESPN_SCOREBOARD_URL:
            return FetchResponse(200, _bytes(SCOREBOARD), {}, url)
        return FetchResponse(200, _bytes(SUMMARY), {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    manifest = run_pregame_lineup_capture(
        tmp_path / "store",
        client=client,
        now_fn=lambda: next(ticks),
        event_ids=["401859100"],
    )
    assert manifest["discarded_crossed_tip_events"] == ["401859100"]
    assert manifest["lineup_rows"] == 0
