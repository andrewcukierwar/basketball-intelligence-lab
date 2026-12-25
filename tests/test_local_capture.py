"""Offline unit tests for ADR-0051 user-operated Mac mini local capture."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest

from bil.data.local_capture import (
    CDN_BOX_TEMPLATE,
    CDN_PBP_TEMPLATE,
    CDN_SCHEDULE_URL,
    CDN_SCOREBOARD_URL,
    ESPN_INJURIES_URL,
    ESPN_SCOREBOARD_URL,
    NBA_PLAYER_MOVEMENT_URL,
    FetchResponse,
    LocalCaptureError,
    PoliteClient,
    compute_movement_diff,
    extract_completed_games,
    host_allowed,
    object_path,
    run_movement_capture,
    run_postgame_capture,
    run_pregame_capture,
    write_immutable_object,
)


def _json_bytes(obj: object) -> bytes:
    return json.dumps(obj).encode("utf-8")


def test_host_allow_list() -> None:
    assert host_allowed(CDN_SCOREBOARD_URL)
    assert host_allowed(NBA_PLAYER_MOVEMENT_URL)
    assert host_allowed(ESPN_INJURIES_URL)
    assert not host_allowed("http://cdn.nba.com/static/json/foo.json")
    assert not host_allowed("https://www.basketball-reference.com/players/")
    assert not host_allowed("https://example.com/data.json")


def test_polite_client_rejects_disallowed_host() -> None:
    client = PoliteClient(min_interval=0.0, jitter=0.0)
    with pytest.raises(LocalCaptureError, match="allow-list"):
        client.get("https://www.basketball-reference.com/leagues/NBA_2027.html")


def test_immutable_object_deduplication_and_corruption_check(tmp_path: Path) -> None:
    payload = b'{"hello": "world"}'
    d1, p1, created1 = write_immutable_object(tmp_path, payload)
    assert created1 is True
    assert p1.exists()
    assert d1 == sha256(payload).hexdigest()

    d2, p2, created2 = write_immutable_object(tmp_path, payload)
    assert created2 is False
    assert d2 == d1
    assert p2 == p1

    # Corrupt the file on disk and confirm write_immutable_object refuses to silently accept it.
    p1.chmod(0o644)
    p1.write_bytes(b'{"tampered": true}')
    with pytest.raises(LocalCaptureError, match="corrupt"):
        write_immutable_object(tmp_path, payload)


def test_extract_completed_games_filters_status_prefix_and_lookback() -> None:
    now = datetime(2026, 12, 2, 8, 30, tzinfo=UTC)
    scoreboard = _json_bytes(
        {
            "scoreboard": {
                "games": [
                    {"gameId": "0022600301", "gameStatus": 3},
                    {"gameId": "0022600302", "gameStatus": 2},  # in progress
                    {"gameId": "0012600001", "gameStatus": 3},  # preseason ignored
                ]
            }
        }
    )
    schedule = _json_bytes(
        {
            "leagueSchedule": {
                "gameDates": [
                    {
                        "gameDate": "11/20/2026 00:00:00",
                        "games": [
                            {
                                "gameId": "0022600100",
                                "gameStatus": 3,
                                "gameDateTimeUTC": "2026-11-20T01:00:00Z",
                            }
                        ],
                    },
                    {
                        "gameDate": "12/01/2026 00:00:00",
                        "games": [
                            {
                                "gameId": "0022600299",
                                "gameStatus": 3,
                                "gameDateTimeUTC": "2026-12-01T02:00:00Z",
                            },
                            {
                                "gameId": "0042600101",
                                "gameStatus": 3,
                                "gameDateTimeUTC": "2026-12-01T03:00:00Z",
                            },
                        ],
                    },
                ]
            }
        }
    )
    games = extract_completed_games(
        scoreboard_payload=scoreboard,
        schedule_payload=schedule,
        now=now,
        lookback_days=3,
    )
    assert games == ["0022600299", "0022600301", "0042600101"]


def test_postgame_capture_skips_finalized_and_records_failures(tmp_path: Path) -> None:
    now = datetime(2026, 12, 2, 8, 30, tzinfo=UTC)
    gid_ok = "0022600301"
    gid_err = "0022600302"

    fixtures: dict[str, bytes] = {
        CDN_SCOREBOARD_URL: _json_bytes(
            {
                "scoreboard": {
                    "games": [
                        {"gameId": gid_ok, "gameStatus": 3},
                        {"gameId": gid_err, "gameStatus": 3},
                    ]
                }
            }
        ),
        CDN_SCHEDULE_URL: _json_bytes({"leagueSchedule": {"gameDates": []}}),
        CDN_PBP_TEMPLATE.format(game_id=gid_ok): _json_bytes(
            {"game": {"gameId": gid_ok, "actions": [{"actionNumber": 1}]}}
        ),
        CDN_BOX_TEMPLATE.format(game_id=gid_ok): _json_bytes(
            {"game": {"gameId": gid_ok, "homeTeam": {}, "awayTeam": {}}}
        ),
    }

    calls: list[str] = []

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        calls.append(url)
        if gid_err in url:
            raise HTTPError(url, 404, "Not Found", hdrs=None, fp=None)  # type: ignore[arg-type]
        return FetchResponse(
            status=200, body=fixtures[url], headers={"etag": '"v1"'}, final_url=url
        )

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    m1 = run_postgame_capture(tmp_path, client=client, now_fn=lambda: now)

    assert m1["newly_finalized_games"] == [gid_ok]
    assert m1["skipped_finalized_games"] == []
    assert len(m1["failures"]) == 2  # pbp + box 404 for gid_err
    assert Path(m1["manifest_path"]).exists()

    # Second run skips gid_ok without re-fetching its PBP/boxscore.
    calls.clear()
    m2 = run_postgame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
    )
    assert m2["skipped_finalized_games"] == [gid_ok]
    assert not any(gid_ok in u for u in calls)


def test_pregame_capture_etag_304_and_movement_diff(tmp_path: Path) -> None:
    mv_v1 = _json_bytes(
        {
            "NBA_Player_Movement": {
                "rows": [
                    {
                        "TRANSACTION_DATE": "2026-11-30",
                        "Transaction_Type": "Signing",
                        "PLAYER_ID": 1001,
                        "TEAM_ID": 1610612738,
                        "TRANSACTION_DESCRIPTION": "Signed two-way",
                    }
                ]
            }
        }
    )
    mv_v2 = _json_bytes(
        {
            "NBA_Player_Movement": {
                "rows": [
                    {
                        "TRANSACTION_DATE": "2026-11-30",
                        "Transaction_Type": "Signing",
                        "PLAYER_ID": 1001,
                        "TEAM_ID": 1610612738,
                        "TRANSACTION_DESCRIPTION": "Signed two-way",
                    },
                    {
                        "TRANSACTION_DATE": "2026-12-01",
                        "Transaction_Type": "Trade",
                        "PLAYER_ID": 2002,
                        "TEAM_ID": 1610612747,
                        "TRANSACTION_DESCRIPTION": "Traded to LAL",
                    },
                ]
            }
        }
    )
    sb = _json_bytes({"scoreboard": {"games": []}})
    espn_inj = _json_bytes({"injuries": []})
    espn_sb = _json_bytes({"events": []})

    run_index = {"n": 0}

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        if url == NBA_PLAYER_MOVEMENT_URL:
            if run_index["n"] == 0:
                return FetchResponse(200, mv_v1, {"etag": '"mv1"'}, url)
            return FetchResponse(200, mv_v2, {"etag": '"mv2"'}, url)
        if url == ESPN_INJURIES_URL and headers.get("If-None-Match") == '"inj1"':
            return FetchResponse(304, b"", {"etag": '"inj1"'}, url)
        if url == ESPN_INJURIES_URL:
            return FetchResponse(200, espn_inj, {"etag": '"inj1"'}, url)
        if url == ESPN_SCOREBOARD_URL:
            return FetchResponse(200, espn_sb, {}, url)
        return FetchResponse(200, sb, {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    m1 = run_pregame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 1, 16, 0, tzinfo=UTC),
    )
    assert m1["failures"] == []
    assert m1["movement_diff"]["baseline_snapshot"] is True
    assert m1["movement_diff"]["current_rows"] == 1

    run_index["n"] = 1
    m2 = run_pregame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 1, 21, 30, tzinfo=UTC),
    )
    assert m2["failures"] == []
    assert m2["movement_diff"]["baseline_snapshot"] is False
    assert m2["movement_diff"]["new_rows"] == 1
    assert m2["movement_diff"]["sample_new_events"][0]["player_id"] == 2002

    inj_entry = next(e for e in m2["entries"] if e["key"] == "espn_injuries")
    assert inj_entry["status"] == 304
    assert inj_entry["not_modified"] is True
    assert object_path(tmp_path, inj_entry["sha256"]).exists()


def test_movement_job_asks_for_one_file_and_only_when_it_changed(tmp_path: Path) -> None:
    def body(*players: int) -> bytes:
        rows = [{"TRANSACTION_DATE": "2026-12-24T00:00:00", "PLAYER_ID": p} for p in players]
        return _json_bytes({"NBA_Player_Movement": {"rows": rows}})

    current = {"tag": '"a"', "body": body(1)}
    asked: list[str] = []

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        asked.append(url)
        if headers.get("If-None-Match") == current["tag"]:
            return FetchResponse(304, b"", {}, url)
        return FetchResponse(200, current["body"], {"etag": current["tag"]}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)

    def at(hour: int) -> dict[str, Any]:
        now = datetime(2026, 12, 24, hour, 7, tzinfo=UTC)
        return run_movement_capture(tmp_path, client=client, now_fn=lambda: now)

    assert at(1)["movement_diff"]["baseline_snapshot"] is True
    same = at(2)
    assert same["entries"][0]["not_modified"] is True and same["movement_diff"]["new_rows"] == 0
    current.update(tag='"b"', body=body(1, 2))
    assert at(3)["movement_diff"]["sample_new_events"][0]["player_id"] == 2
    assert set(asked) == {NBA_PLAYER_MOVEMENT_URL}
    assert len(list((tmp_path / "captures/movement").glob("*/manifest.json"))) == 3


def test_compute_movement_diff_handles_missing_payload() -> None:
    res = compute_movement_diff(None, None)
    assert res["available"] is False


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil is macOS-only")
def test_install_local_capture_launchd_dry_run(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    script = repo / "scripts" / "install_local_capture_launchd.sh"
    render_dir = tmp_path / "rendered"
    store_dir = tmp_path / "store"
    proc = subprocess.run(
        [
            "bash",
            str(script),
            "--store",
            str(store_dir),
            "--python",
            sys.executable,
            "--render-dir",
            str(render_dir),
            "--support-dir",
            str(tmp_path / "support"),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "dry run" in proc.stdout
    assert (render_dir / "com.basketball-intelligence-lab.capture-postgame-live.plist").exists()
    pregame_plist = render_dir / "com.basketball-intelligence-lab.capture-pregame-rosters.plist"
    assert pregame_plist.exists()
    assert "--no-cdn-scoreboard" in pregame_plist.read_text(encoding="utf-8")


def test_malformed_http_200_does_not_crash_or_poison_cache(tmp_path: Path) -> None:
    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        if url == NBA_PLAYER_MOVEMENT_URL:
            return FetchResponse(200, b"<html>challenge</html>", {"etag": '"bad"'}, url)
        if url == CDN_SCOREBOARD_URL:
            return FetchResponse(200, _json_bytes({"scoreboard": None}), {"etag": '"null"'}, url)
        return FetchResponse(200, _json_bytes({"ok": True}), {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    m_pre = run_pregame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 1, 16, 0, tzinfo=UTC),
    )
    assert Path(m_pre["manifest_path"]).exists()
    assert len(m_pre["failures"]) == 2
    assert m_pre["movement_diff"]["available"] is False
    cache = json.loads((tmp_path / "state" / "http_cache_pregame.json").read_text(encoding="utf-8"))
    assert NBA_PLAYER_MOVEMENT_URL not in cache
    assert CDN_SCOREBOARD_URL not in cache

    m_post = run_postgame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 2, 8, 30, tzinfo=UTC),
    )
    assert Path(m_post["manifest_path"]).exists()
    assert m_post["candidate_games"] == []
    assert len(m_post["failures"]) == 2


def test_postgame_rejects_in_progress_boxscore_and_empty_pbp(tmp_path: Path) -> None:
    gid = "0022600305"

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        if "playbyplay" in url:
            return FetchResponse(200, _json_bytes({"game": {"actions": []}}), {}, url)
        return FetchResponse(
            200,
            _json_bytes({"game": {"gameStatus": 2, "homeTeam": {}, "awayTeam": {}}}),
            {},
            url,
        )

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    m = run_postgame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 2, 8, 30, tzinfo=UTC),
        explicit_game_ids=[gid],
    )
    assert m["newly_finalized_games"] == []
    assert len(m["failures"]) == 2


def test_host_guard_blocks_disallowed_redirect() -> None:
    from urllib.request import Request

    from bil.data.local_capture import _HostGuard

    guard = _HostGuard()
    req = Request(CDN_SCOREBOARD_URL)
    with pytest.raises(HTTPError) as exc_info:
        guard.redirect_request(
            req, None, 302, "Found", {}, "https://www.basketball-reference.com/redirect"
        )
    assert exc_info.value.code == 403


def test_polite_client_retries_429_then_succeeds() -> None:
    attempts = {"n": 0}
    sleeps: list[float] = []

    def flaky_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise HTTPError(url, 429, "Too Many Requests", hdrs=None, fp=None)  # type: ignore[arg-type]
        return FetchResponse(200, b"{}", {}, url)

    client = PoliteClient(
        fetcher=flaky_fetch,
        min_interval=0.0,
        jitter=0.0,
        max_retries=2,
        sleep_fn=sleeps.append,
    )
    resp = client.get(CDN_SCOREBOARD_URL)
    assert resp.status == 200
    assert attempts["n"] == 2
    assert len(sleeps) == 1


def test_postgame_github_capture_validates_parquet_and_caches_304(tmp_path: Path) -> None:
    from bil.data.local_capture import run_postgame_github_capture

    valid_parquet = b"PAR1fake-parquet-bodyPAR1"

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        assert host_allowed(url)
        if "team_box" in url:
            return FetchResponse(200, b"<html>not parquet</html>", {"etag": '"bad"'}, url)
        if headers.get("If-None-Match") == '"pq1"':
            return FetchResponse(304, b"", {"etag": '"pq1"'}, url)
        return FetchResponse(200, valid_parquet, {"etag": '"pq1"'}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    m1 = run_postgame_github_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 2, 8, 30, tzinfo=UTC),
        season_end_year=2027,
    )
    assert m1["season_end_year"] == 2027
    assert len(m1["entries"]) == 6
    assert len(m1["failures"]) == 1
    assert m1["failures"][0]["key"] == "sdv_espn_team_box"

    m2 = run_postgame_github_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 3, 8, 30, tzinfo=UTC),
        season_end_year=2027,
    )
    ok_entries = [e for e in m2["entries"] if e["ok"]]
    assert len(ok_entries) == 5
    assert all(e["status"] == 304 and e["not_modified"] is True for e in ok_entries)


def test_pregame_capture_can_skip_cdn_scoreboard(tmp_path: Path) -> None:
    calls: list[str] = []

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        calls.append(url)
        if url == NBA_PLAYER_MOVEMENT_URL:
            return FetchResponse(200, _json_bytes({"NBA_Player_Movement": {"rows": []}}), {}, url)
        return FetchResponse(200, _json_bytes({"ok": True}), {}, url)

    client = PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1)
    manifest = run_pregame_capture(
        tmp_path,
        client=client,
        now_fn=lambda: datetime(2026, 12, 3, 16, 0, tzinfo=UTC),
        include_cdn_scoreboard=False,
    )
    assert manifest["include_cdn_scoreboard"] is False
    assert manifest["failures"] == []
    assert [e["key"] for e in manifest["entries"]] == [
        "nba_player_movement",
        "espn_injuries",
        "espn_scoreboard",
    ]
    assert CDN_SCOREBOARD_URL not in calls


def test_pregame_cli_no_cdn_scoreboard_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bil.data import local_capture

    calls: list[str] = []

    def fake_fetch(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        calls.append(url)
        if url == NBA_PLAYER_MOVEMENT_URL:
            return FetchResponse(200, _json_bytes({"NBA_Player_Movement": {"rows": []}}), {}, url)
        return FetchResponse(200, _json_bytes({"ok": True}), {}, url)

    monkeypatch.setattr(
        local_capture,
        "PoliteClient",
        lambda **_: PoliteClient(fetcher=fake_fetch, min_interval=0.0, jitter=0.0, max_retries=1),
    )
    rc = local_capture.main(
        [str(tmp_path), "pregame", "--no-cdn-scoreboard", "--min-interval", "0"]
    )
    assert rc == 0
    assert CDN_SCOREBOARD_URL not in calls
    assert calls == [NBA_PLAYER_MOVEMENT_URL, ESPN_INJURIES_URL, ESPN_SCOREBOARD_URL]
