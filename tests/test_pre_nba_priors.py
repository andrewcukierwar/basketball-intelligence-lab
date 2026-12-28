"""Offline tests for the #674 NCAA mirror pin and G League capture (synthetic data only)."""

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

from bil.data import pre_nba_priors as pn
from bil.data.local_capture import FetchResponse, PoliteClient
from bil.data.maintainer_capture import run_capture

ENV = {"BIL_MAINTAINER_CAPTURE": "1"}


def _parquet(tmp: Path, name: str, columns: Mapping[str, str], rows: list[tuple]) -> bytes:
    path = tmp / f"src-{name}"
    con = duckdb.connect()
    con.execute("create table t (" + ", ".join(f"{c} {t}" for c, t in columns.items()) + ")")
    if rows:
        con.executemany(f"insert into t values ({', '.join('?' for _ in columns)})", rows)
    con.execute(f"copy t to '{path}' (format parquet)")
    return path.read_bytes()


NBA_XW = {
    "espn_athlete_id": "VARCHAR",
    "nba_player_id": "VARCHAR",
    "nba_player_name": "VARCHAR",
    "match_method": "VARCHAR",
}
MBB_XW = {"ncaa_player_id": "VARCHAR", "espn_athlete_id": "VARCHAR"}
BOX = {
    "game_date": "VARCHAR",
    "contest_id": "VARCHAR",
    "player_id": "VARCHAR",
    "team_ncaa_team_id": "VARCHAR",
    "team": "VARCHAR",
    "clean_name": "VARCHAR",
    **{c: "DOUBLE" for c in pn.NCAA_COUNT_COLUMNS},
}


def _box_row(date_text: str, contest: str, pid: str, name: str, pts: float) -> tuple:
    counts = [1.0] * len(pn.NCAA_COUNT_COLUMNS)
    counts[pn.NCAA_COUNT_COLUMNS.index("pts")] = pts
    return (date_text, contest, pid, "T1", "State", name, *counts)


@pytest.fixture
def mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict]:
    monkeypatch.setitem(
        pn.MIRROR_KINDS,
        "ncaa_box",
        ("ncaa_mbb_player_box", "box_{year}.parquet", range(2019, 2020)),
    )
    monkeypatch.setitem(
        pn.MIRROR_KINDS, "mbb_crosswalk", ("mbb_crosswalk", "mxw_{year}.parquet", range(2019, 2020))
    )
    monkeypatch.setitem(
        pn.MIRROR_KINDS, "nba_crosswalk", ("nba_crosswalk", "nxw_{year}.parquet", range(2020, 2021))
    )
    files = {
        ("nba_crosswalk", 2020): _parquet(
            tmp_path,
            "nxw",
            NBA_XW,
            [
                ("e1", "101", "Ann Able Jr.", "exact_name"),
                ("e2", "102", "Bea Baker", "exact_name"),
                ("e3", "103", "Cal Cole", "exact_name"),  # NCAA name differs: dropped
                ("e9", "109", "Nobody", "unmatched"),  # unmatched rows never link
                ("e5", "105", "Dup One", "exact_name"),
                ("e5", "106", "Dup Two", "exact_name"),  # ESPN id -> two NBA ids
                ("e7", "107", "Fay Fox", "fuzzy_jw"),  # excluded match method
                ("e8", "108", "Gus Gray", "exact_name"),  # two ESPN ids, one NBA player...
                ("e8b", "108", "Gus Gray", "exact_name"),
            ],
        ),
        ("mbb_crosswalk", 2019): _parquet(
            tmp_path,
            "mxw",
            MBB_XW,
            [
                ("n1", "e1"),
                ("n2", "e2"),
                ("n3", "e3"),
                ("n4", "e9"),
                ("n5", "e5"),
                ("n7", "e7"),
                ("n8", "e8"),
                ("n8b", "e8b"),  # ...both with lines in the same season: dropped
            ],
        ),
        ("ncaa_box", 2019): _parquet(
            tmp_path,
            "box",
            BOX,
            [
                _box_row("11/06/2018", "g1", "n1", "Ann Able", 10.0),
                _box_row("03/20/2019", "g2", "n1", "Ann Able", 20.0),
                _box_row("11/06/2018", "g1", "n2", "Bea Baker", 5.0),
                _box_row("11/06/2018", "g1", "n3", "Dan Drew", 7.0),
                _box_row("11/06/2018", "g1", "n4", "Nobody", 1.0),
                _box_row("11/06/2018", "g1", "n5", "Dup One", 1.0),
                _box_row("11/06/2018", "g1", "n6", "No Crosswalk", 1.0),
                _box_row("11/06/2018", "g1", "n7", "Fay Fox", 1.0),
                _box_row("11/06/2018", "g1", "n8", "Gus Gray", 1.0),
                _box_row("11/06/2018", "g1", "n8b", "Gus Gray", 1.0),
                _box_row("11/06/2018", "g1", None, "Lost Row", 1.0),
            ],
        ),
    }
    pins = {}
    blobs = {}
    for i, (key, data) in enumerate(sorted(files.items())):
        pins[key] = (hashlib.sha256(data).hexdigest(), len(data), 500 + i)
        blobs[pn.asset(*key)[1]] = data
    dest = tmp_path / "mirror"
    pn.capture_mirror(dest, pins=pins, fetch=blobs.__getitem__)
    return dest, pins


def test_pin_table_covers_every_asset() -> None:
    assert set(pn.MIRROR_PINS) == set(pn.mirror_keys())
    assert len(pn.MIRROR_PINS) == 17 + 17 + 26
    with pytest.raises(pn.PreNbaError):
        pn.parse_pin_table("ncaa_box 1999 1 2 abc")


def test_surname_agreement() -> None:
    assert pn.surnames_agree("Ed Polite, Jr.", "Ed Polite Jr.")
    assert pn.surnames_agree("David Jones", "David Jones Garcia")
    assert pn.surnames_agree("Francis Lācis", "Francis Lacis")
    assert not pn.surnames_agree("Dan Drew", "Cal Cole")
    assert not pn.surnames_agree(None, "Cal Cole")


def test_ncaa_chain_links_only_deterministic_agreeing_ids(mirror: tuple[Path, dict]) -> None:
    dest, pins = mirror
    paths = pn.verify_mirror(dest, pins)
    maps = pn.identity_maps(paths)
    assert maps.quarantined["espn_ids_with_several_nba_ids"] == 1
    assert maps.quarantined["espn_ids_with_excluded_match_rows"] == 2  # fuzzy_jw, unmatched
    assert "e7" not in maps.espn_to_nba and maps.espn_to_nba["e8"][0] == 108
    lines = pn.ncaa_season_lines(paths[("ncaa_box", 2019)], 2019)
    linked, counts = pn.link_ncaa(lines, maps)
    assert {r["player_id"] for r in linked} == {101, 102}
    assert counts == {
        "lines": 9,
        "with_espn": 8,
        "with_nba": 2,
        "surname_conflict": 1,
        "several_ncaa_ids_in_one_season": 2,
    }
    assert pn.rows_without_player_id(paths[("ncaa_box", 2019)]) == 1
    ann = next(r for r in linked if r["player_id"] == 101)
    assert ann["games"] == 2 and ann["pts"] == 30.0
    assert ann["first_game_date"] == date(2018, 11, 6)
    assert ann["last_game_date"] == date(2019, 3, 20)


def test_ncaa_as_of_needs_every_game_before_origin(mirror: tuple[Path, dict]) -> None:
    dest, pins = mirror
    paths = pn.verify_mirror(dest, pins)
    linked, _ = pn.link_ncaa(
        pn.ncaa_season_lines(paths[("ncaa_box", 2019)], 2019), pn.identity_maps(paths)
    )
    assert {r["player_id"] for r in pn.ncaa_rows_as_of(linked, date(2019, 3, 20))} == {102}
    assert {r["player_id"] for r in pn.ncaa_rows_as_of(linked, date(2019, 3, 21))} == {101, 102}


def test_mirror_capture_rejects_changed_bytes(tmp_path: Path, mirror: tuple[Path, dict]) -> None:
    _, pins = mirror
    with pytest.raises(pn.PreNbaError, match="mismatch"):
        pn.capture_mirror(tmp_path / "x", pins=pins, fetch=lambda url: b"changed")
    assert not (tmp_path / "x").exists()
    with pytest.raises(pn.PreNbaError, match="not a SportsDataverse"):
        pn._github_fetch("https://stats.nba.com/stats/x")


# --- G League ------------------------------------------------------------------------------

HEADERS = ["SEASON_ID", "PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "TEAM_ABBREVIATION", "GAME_ID",
           "GAME_DATE", "MATCHUP", "WL", "MIN", *pn.GLEAGUE_COUNT_FIELDS]  # fmt: skip


def gleague_payload(
    spec: pn.GLeagueSpec, games: list[tuple[int, str, str]], *, echo: bool = True, **kw: Any
) -> bytes:
    rows = [
        ["22025", pid, f"P{pid}", 1612709900, "AAA", gid, gdate, "AAA vs. BBB", "W", 30.5]
        + [1] * len(pn.GLEAGUE_COUNT_FIELDS)
        for pid, gid, gdate in games
    ]
    body: dict[str, Any] = {
        "resource": "leaguegamelog",
        "resultSets": [{"name": "LeagueGameLog", "headers": HEADERS, "rowSet": rows}],
    }
    if echo:
        body["parameters"] = pn.gleague_params(spec)
    body.update(kw)
    return json.dumps(body).encode()


SPEC = pn.GLeagueSpec(2025, "regular-season")
GAMES = [(101, "2022400001", "2024-11-08"), (101, "2022400002", "2025-01-10"),
         (777, "2022400002", "2025-01-10")]  # fmt: skip


def test_gleague_specs_and_url() -> None:
    assert len(pn.gleague_specs(range(2016, 2027))) == 22
    with pytest.raises(pn.PreNbaError):
        pn.gleague_specs([2027])
    query = parse_qs(urlparse(pn.gleague_url(SPEC)).query, keep_blank_values=True)
    assert query["LeagueID"] == ["20"] and query["PlayerOrTeam"] == ["P"]
    assert query["Season"] == ["2024-25"] and query["SeasonType"] == ["Regular Season"]


def test_parse_gleague_and_rejections() -> None:
    rows = pn.parse_gleague(SPEC, gleague_payload(SPEC, GAMES))
    assert len(rows) == 3 and rows[0]["minutes"] == 30.5 and rows[0]["pts"] == 1
    assert rows[0]["game_date"] == "2024-11-08"
    for bad_id in ("0022400001", "1022400001", "2022300001", "2042400001"):
        # NBA, WNBA, wrong season, playoffs ID in a regular-season log
        payload = gleague_payload(SPEC, [(101, bad_id, "2024-11-08")])
        assert "G League game" in str(pn.validate_gleague(SPEC, payload)[1])
    flag = json.loads(gleague_payload(SPEC, GAMES))
    flag["resultSets"][0]["rowSet"][0][10] = True  # a bool count
    assert not pn.validate_gleague(SPEC, json.dumps(flag).encode())[0]
    for bad in ("nan", "inf", "12:75", "-3", True):
        with pytest.raises(pn.PreNbaError):
            pn._minutes(bad)
    other = pn.GLeagueSpec(2025, "playoffs")
    assert "echoed SeasonType" in str(pn.validate_gleague(SPEC, gleague_payload(other, GAMES))[1])
    assert not pn.validate_gleague(SPEC, gleague_payload(SPEC, []))[0]
    assert not pn.validate_gleague(SPEC, gleague_payload(SPEC, GAMES + GAMES[:1]))[0]
    assert not pn.validate_gleague(SPEC, b"<html>")[0]
    assert pn.validate_gleague(SPEC, gleague_payload(SPEC, GAMES, echo=False)) == (True, None)
    assert pn._minutes("12:30") == 12.5 and pn._minutes("") is None and pn._minutes("7") == 7.0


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


def _gleague_store(store: Path) -> Path:
    net = FakeNet({pn.gleague_url(SPEC): gleague_payload(SPEC, GAMES)})
    run_capture(
        store,
        pn.gleague_requests([SPEC]),
        client=PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1),
        version=pn.VERSION,
        attribution="NBA.com",
        max_requests=10,
        confirmed=True,
        env=ENV,
        now_fn=Clock(),
    )
    return store


def test_gleague_as_of(tmp_path: Path) -> None:
    rows = pn.read_gleague_rows(_gleague_store(tmp_path))
    assert len(rows) == 3 and all(r["received_utc"] for r in rows)
    assert len(pn.gleague_rows_as_of(rows, date(2025, 1, 10))) == 1
    assert len(pn.gleague_rows_as_of(rows, date(2025, 1, 11))) == 3
    # Strict tier: received 2026-12-20, after a 2025 origin.
    assert pn.gleague_rows_as_of(rows, date(2025, 1, 11), datetime(2025, 1, 11, tzinfo=UTC)) == []
    later = datetime(2027, 1, 1, tzinfo=UTC)
    assert len(pn.gleague_rows_as_of(rows, date(2027, 1, 1), later)) == 3
    with pytest.raises(pn.PreNbaError):
        pn.gleague_rows_as_of(rows, date(2025, 1, 11), datetime(2025, 1, 11))
    with pytest.raises(pn.PreNbaError, match="next UTC day"):
        pn.gleague_rows_as_of(rows, date(2025, 1, 11), later)


def test_cli_gleague_refuses_without_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BIL_MAINTAINER_CAPTURE", raising=False)
    with pytest.raises(SystemExit, match="maintainer-run"):
        pn.main(["capture-gleague", str(tmp_path / "s"), "--confirm-maintainer-run"])
    assert not (tmp_path / "s").exists()


def test_build_end_to_end(tmp_path: Path, mirror: tuple[Path, dict]) -> None:
    dest, pins = mirror
    store = _gleague_store(tmp_path / "g")
    appearances = tmp_path / "app.parquet"
    duckdb.connect().execute(
        "copy (select * from (values (101::bigint, date '2019-10-23', 2020::smallint, true), "
        "(102, date '2019-10-24', 2020, true), (103, date '2019-10-25', 2020, true)) "
        f"t(player_id, game_date, season_end, canonical_played)) to '{appearances}'"
    )
    out = tmp_path / "out"
    record = pn.build(out, mirror_dir=dest, gleague_store=store, appearances=appearances, pins=pins)
    ncaa = record["ncaa"]["debut_coverage"]
    assert ncaa["debuts"] == 3 and ncaa["with_prior"] == 2  # 101 and 102 have NCAA lines
    gleague = record["gleague"]["debut_coverage"]
    assert gleague["with_prior"] == 0  # 101's G League games came after his 2019 debut
    assert record["gleague"]["players"] == 2
    assert set(record["files"]) == {"ncaa_player_season.parquet", "gleague_player_game.parquet"}
    assert not (out / "coverage.json").stat().st_mode & 0o222
    assert record["appearances_sha256"] == hashlib.sha256(appearances.read_bytes()).hexdigest()
    assert len(record["gleague"]["capture_logs_sha256"]) == 1
    assert record["ncaa"]["link_counts"]["box_rows_without_player_id"] == 1
    count = (
        duckdb.connect()
        .execute(f"select count(*) from '{out / 'ncaa_player_season.parquet'}'")
        .fetchall()
    )
    assert count == [(2,)]
    with pytest.raises(pn.PreNbaError, match="exists"):
        pn.build(out, mirror_dir=dest, gleague_store=None, appearances=None, pins=pins)


def test_recovery_only_for_pinned_rejected_capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = pn.GLeagueSpec(2022, "regular-season")
    payload = json.loads(
        gleague_payload(
            spec,
            [
                (101, "2022100402", "2022-03-16"),
                (102, "2022100402", "2022-03-16"),
                (101, "2022100403", "2022-03-17"),
            ],
        )
    )
    payload["resultSets"][0]["rowSet"][0][HEADERS.index("MIN")] = -7
    raw = json.dumps(payload).encode()
    store = tmp_path / "capture"
    run_capture(
        store,
        pn.gleague_requests([spec]),
        client=PoliteClient(
            fetcher=FakeNet({pn.gleague_url(spec): raw}), min_interval=0, jitter=0, max_retries=1
        ),
        version=pn.VERSION,
        attribution="NBA.com",
        max_requests=1,
        confirmed=True,
        env=ENV,
        now_fn=Clock(),
    )
    assert pn.read_gleague_rows(store) == []
    with pytest.raises(pn.PreNbaError, match="missing pinned"):
        pn._recover_historical_log(store, [])
    with pytest.raises(pn.PreNbaError, match="no valid"):
        pn.build(tmp_path / "strict", mirror_dir=None, gleague_store=store, appearances=None)
    sha = hashlib.sha256(raw).hexdigest()
    monkeypatch.setattr(pn, "_REJECTED_SHA", sha)
    output = tmp_path / "v3"
    report = pn.build(
        output, mirror_dir=None, gleague_store=store, appearances=None, recover_2021_22=True
    )
    assert [r["MIN"] for r in report["recovery_2021_22"]["quarantined"]] == [-7, 30.5]
    assert duckdb.connect().execute(
        "select game_id, minutes, sha256 from read_parquet(?)",
        [str(output / "gleague_player_game.parquet")],
    ).fetchall() == [("2022100403", 30.5, sha)]
    assert pn.read_gleague_rows(store) == []
    assert not pn.validate_gleague(spec, raw)[0]
    obj = pn.object_path(store, sha)
    obj.chmod(0o600)
    obj.write_bytes(b"corrupt")
    with pytest.raises(pn.PreNbaError, match="corrupt rejected"):
        pn._recover_historical_log(store, [])


def test_replacement_requires_complete_team_minutes(tmp_path: Path) -> None:
    with pytest.raises(pn.PreNbaError, match="requires a G League store"):
        pn.build(
            tmp_path / "missing",
            mirror_dir=None,
            gleague_store=None,
            appearances=None,
            recover_2021_22=True,
        )
    rows: list[dict[str, Any]] = [
        dict(game_id=g, season_end=2022, season_type="regular-season", team_id=t, minutes=30)
        for g in pn._INCOMPLETE
        for t in (1, 2)
        for _ in range(8)
    ]
    assert pn._recover_historical_log(tmp_path, rows)["status"] == "valid replacement"
    with pytest.raises(pn.PreNbaError, match="incomplete replacement"):
        pn._recover_historical_log(tmp_path, rows[1:])


def test_box_reconciliation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pn, "_EVENTS", {"2022100402": 1234})
    obs = {"observed_utc": "2022-04-02T01:00:00Z", "received_utc": "2022-04-02T01:00:01Z"}
    excluded = [
        dict(
            GAME_ID="2022100402",
            GAME_DATE="2022-03-16",
            PLAYER_ID=i,
            TEAM_ID=i // 8 + 100,
            MATCHUP="A vs. B" if i < 8 else "B @ A",
            PLAYER_NAME=f"Player {chr(65 + i)}",
            PTS=0,
            MIN=-7,
        )
        for i in range(16)
    ]
    boxes = [
        dict(
            event_id=1234,
            game_date=x["GAME_DATE"],
            athlete_name=x["PLAYER_NAME"],
            espn_athlete_id=i + 40,
            nba_player_id=i if i else None,
            home=i < 8,
            team_espn_id=i // 8,
            minutes=30,
            sha256="espn",
            observed_utc="2022-03-17T01:00:00Z",
            received_utc="2022-03-17T01:00:01Z",
            **{k.lower(): 1 for k in pn.GLEAGUE_COUNT_FIELDS},
        )
        for i, x in enumerate(excluded)
    ]
    rows, links = pn._match_boxes(excluded, boxes.copy(), obs)
    assert len(rows) == 16 and rows[0]["pts"] == 1 and rows[0]["minutes"] == 30
    assert rows[0]["received_utc"] == obs["received_utc"] and rows[0]["sha256"] == "espn"
    assert links[0]["points_changed"] and not links[0]["id_confirmed"]
    for changes in (
        {"home": False},
        {"nba_player_id": 55},
        {"game_date": "2022-03-17"},
        {"minutes": 1},
        {"ast": None},
    ):
        with pytest.raises(pn.PreNbaError):
            pn._match_boxes(excluded, [{**boxes[0], **changes}, *boxes[1:]], obs)
    archive = tmp_path / "invalid.parquet"
    archive.write_bytes(b"bad")
    with pytest.raises(pn.PreNbaError, match="unexpected ESPN"):
        pn._replace_boxes(archive, excluded, obs)
