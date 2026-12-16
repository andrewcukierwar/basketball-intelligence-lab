"""Tests for the #671 historical eval-only odds benchmark (synthetic fixtures only)."""

from __future__ import annotations

import csv
import io
import json
import stat
import zipfile
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

from bil.data import market_eval_history as meh  # noqa: E402

# --------------------------------------------------------------------- fixtures

GAMES = [
    # game_id, season_type, date, home, away, home name, away name, home_pts, away_pts
    (
        "0022100001",
        "regular-season",
        "2021-10-19",
        "MIL",
        "BKN",
        "Milwaukee Bucks",
        "Brooklyn Nets",
        127,
        104,
    ),
    (
        "0022100002",
        "regular-season",
        "2021-10-19",
        "LAL",
        "GSW",
        "Los Angeles Lakers",
        "Golden State Warriors",
        114,
        121,
    ),
    (
        "0022100003",
        "regular-season",
        "2021-10-20",
        "BOS",
        "NYK",
        "Boston Celtics",
        "New York Knicks",
        134,
        138,
    ),
    (
        "0022100004",
        "regular-season",
        "2022-01-03",
        "PHX",
        "MEM",
        "Phoenix Suns",
        "Memphis Grizzlies",
        108,
        114,
    ),
    (
        "0042100401",
        "playoffs",
        "2022-06-02",
        "GSW",
        "BOS",
        "Golden State Warriors",
        "Boston Celtics",
        108,
        120,
    ),
]
TEAM_IDS = {
    "MIL": 1610612749,
    "BKN": 1610612751,
    "LAL": 1610612747,
    "GSW": 1610612744,
    "BOS": 1610612738,
    "NYK": 1610612752,
    "PHX": 1610612756,
    "MEM": 1610612763,
}


def _write_schedule(root: Path) -> None:
    (root / "crosswalk").mkdir(parents=True)
    with duckdb.connect() as db:
        db.execute(
            "CREATE TABLE s (game_id VARCHAR, season BIGINT, season_type VARCHAR, "
            "game_date VARCHAR, home_team_id BIGINT, home_team_abbreviation VARCHAR, "
            "home_team_name VARCHAR, home_pts BIGINT, away_team_id BIGINT, "
            "away_team_abbreviation VARCHAR, away_team_name VARCHAR, away_pts BIGINT)"
        )
        for gid, kind, day, home, away, hn, an, hp, ap in GAMES:
            db.execute(
                "INSERT INTO s VALUES (?, 2022, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [gid, kind, day, TEAM_IDS[home], home, hn, hp, TEAM_IDS[away], away, an, ap],
            )
        # A preseason game and a non-NBA opponent never enter the denominator.
        db.execute(
            "INSERT INTO s VALUES ('0012100001', 2022, 'preseason', '2021-10-04', "
            "1610612749, 'MIL', 'Milwaukee Bucks', 100, 1610612751, 'BKN', 'Brooklyn Nets', 90)"
        )
        db.execute(f"COPY s TO '{root / 'nba_schedule_2022.parquet'}' (FORMAT parquet)")
        db.execute(
            "CREATE TABLE x (espn_game_id VARCHAR, nba_game_id VARCHAR, yahoo_game_id VARCHAR, "
            "match_confidence DOUBLE)"
        )
        db.execute(
            "INSERT INTO x VALUES ('401', '0022100001', 'nba.g.1', 1), "
            "('402', '0022100002', 'nba.g.2', 1), ('403', '0022100003', 'nba.g.3', 1), "
            "('404', '0022100004', NULL, 1), ('405', '0042100401', 'nba.g.5', 1), "
            "('999', '0022100003', NULL, NULL)"
        )
        db.execute(
            f"COPY x TO '{root / 'crosswalk' / 'nba_schedule_crosswalk_2022.parquet'}' "
            "(FORMAT parquet)"
        )


def _xlsx(rows: list[list[str | float]]) -> bytes:
    header = [
        "Date",
        "Rot",
        "VH",
        "Team",
        "1st",
        "2nd",
        "3rd",
        "4th",
        "Final",
        "Open",
        "Close",
        "ML",
        "2H",
    ]
    strings: list[str] = []

    def cell(ref: str, value: str | float) -> str:
        if isinstance(value, str):
            if value not in strings:
                strings.append(value)
            return f'<c r="{ref}" t="s"><v>{strings.index(value)}</v></c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    cols = "ABCDEFGHIJKLM"
    body = []
    for i, row in enumerate([header, *rows], start=1):
        cells = "".join(cell(f"{cols[j]}{i}", v) for j, v in enumerate(row) if v != "")
        body.append(f'<row r="{i}">{cells}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    sheet = f"<worksheet {ns}><sheetData>{''.join(body)}</sheetData></worksheet>"
    shared = f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
        archive.writestr("xl/sharedStrings.xml", shared)
    return buf.getvalue()


def _row(
    mmdd: int, rot: int, vh: str, team: str, open_: str | float, close: str | float, ml: str | float
) -> list[str | float]:
    return [mmdd, rot, vh, team, "", "", "", "", "", open_, close, ml, ""]


SBR_ROWS = [
    # MIL -1.5 home favourite at the open, BKN favoured at the close (carrier flips)
    _row(1019, 501, "V", "Brooklyn", 240.5, 1.5, -125),
    _row(1019, 502, "H", "Milwaukee", 1.5, 233.5, 105),
    # pick'em at the open
    _row(1019, 503, "V", "GoldenState", "pk", 3.5, -160),
    _row(1019, 504, "H", "LALakers", 229, 228.5, 140),
    # an orphan home row breaks consecutive pairing and must be skipped
    _row(1020, 600, "H", "Toronto", 5, 210, -200),
    _row(1020, 505, "V", "NewYork", 218, 220, 150),
    _row(1020, 506, "H", "Boston", 3, 2.5, -170),
    # crosses into the new calendar year
    _row(103, 507, "V", "Memphis", 222, 221, 120),
    _row(103, 508, "H", "Phoenix", 2, 2.5, -140),
    # neutral-site pair listed home-first: needs the neutral swap
    _row(602, 509, "N", "GoldenState", 4, 3.5, -165),
    _row(602, 510, "N", "Boston", 213, 212, 145),
]


def _parquet(path: Path, ddl: str, inserts: list[str]) -> bytes:
    with duckdb.connect() as db:
        db.execute(f"CREATE TABLE t ({ddl})")
        for stmt in inserts:
            db.execute(f"INSERT INTO t VALUES {stmt}")
        db.execute(f"COPY t TO '{path}' (FORMAT parquet)")
    return path.read_bytes()


def _csv(rows: list[dict[str, object]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


@pytest.fixture()
def env(tmp_path: Path) -> dict[str, object]:
    schedule = tmp_path / "sdv"
    _write_schedule(schedule)
    files = tmp_path / "files"
    files.mkdir()
    payloads: dict[str, bytes] = {}
    payloads["sbr"] = _xlsx(SBR_ROWS)
    payloads["hoopr"] = _parquet(
        files / "h.parquet",
        "game_id BIGINT, home_point DOUBLE, over_under DOUBLE, commence_time VARCHAR, "
        "snapshot VARCHAR, match_method VARCHAR, n_books BIGINT",
        [
            "(401, -1.0, 234.0, '2021-10-19T23:40:00Z', '2021-10-19T23:30:00Z', 'exact', 9)",
            # snapshot at commence: rejected
            "(402, 3.0, 229.0, '2021-10-20T02:10:00Z', '2021-10-20T02:10:00Z', 'exact', 9)",
            # flipped match: rejected
            "(403, 2.5, 220.0, '2021-10-20T23:40:00Z', '2021-10-20T23:30:00Z', 'flipped', 9)",
            # wildly off consensus for MEM@PHX: skipped as an outlier against 2 others
            "(404, 9.5, 221.0, '2022-01-04T02:10:00Z', '2022-01-04T02:00:00Z', 'exact', 9)",
            # naive-free but unknown ESPN id: unjoined
            "(777, 1.0, 200.0, '2022-01-04T02:10:00Z', '2022-01-04T02:00:00Z', 'exact', 9)",
        ],
    )
    yahoo_base = {
        "": 0,
        "game_id": "",
        "game_date": "",
        "away_team": "",
        "home_team": "",
        "spread_home_points": "",
        "total_over_points": "",
        "money_home_odds": "",
        "money_away_odds": "",
        "pregame_odds": "",
    }
    payloads["yahoo"] = _csv(
        [
            {
                **yahoo_base,
                "game_id": "nba.g.2",
                "game_date": "2021-10-19-10:00",
                "away_team": "Golden State",
                "home_team": "LA Lakers",
                "spread_home_points": 3.5,
                "total_over_points": 229.0,
                "pregame_odds": "-3.5, O/U 229",
                "money_home_odds": 140,
                "money_away_odds": -160,
            },
            # identical duplicate collapses
            {
                **yahoo_base,
                "game_id": "nba.g.2",
                "game_date": "2021-10-19-10:00",
                "away_team": "Golden State",
                "home_team": "LA Lakers",
                "spread_home_points": 3.5,
                "total_over_points": 229.0,
                "pregame_odds": "-3.5, O/U 229",
                "money_home_odds": 140,
                "money_away_odds": -160,
            },
            # no crosswalk id: falls back to date + teams
            {
                **yahoo_base,
                "game_id": "nba.g.unknown",
                "game_date": "2022-01-03-10:00",
                "away_team": "Memphis",
                "home_team": "Phoenix",
                "spread_home_points": -2.0,
                "total_over_points": 221.5,
                "pregame_odds": "-2, O/U 221.5",
                "money_home_odds": -135,
                "money_away_odds": 115,
            },
            # spread says home favoured by 14.5 but the moneyline favours the away side
            {
                **yahoo_base,
                "game_id": "nba.g.3",
                "game_date": "2021-10-20-10:00",
                "away_team": "New York",
                "home_team": "Boston",
                "spread_home_points": -14.5,
                "total_over_points": 220.0,
                "money_home_odds": 170,
                "money_away_odds": -210,
                "pregame_odds": "-14.5, O/U 220",
            },
            # live line stored instead of the pregame one: spread and total dropped
            {
                **yahoo_base,
                "game_id": "nba.g.5",
                "game_date": "2022-06-02-10:00",
                "away_team": "Boston",
                "home_team": "Golden State",
                "spread_home_points": -1.5,
                "total_over_points": 200.5,
                "money_home_odds": -150,
                "money_away_odds": 130,
                "pregame_odds": "-3.5, O/U 212",
            },
        ]
    )
    payloads["llim"] = _parquet(
        files / "l.parquet",
        "season INTEGER, game_id VARCHAR, provider_id VARCHAR, open_spread DOUBLE, "
        "open_total DOUBLE, open_home_moneyline INTEGER, open_away_moneyline INTEGER, "
        "close_spread DOUBLE, close_total DOUBLE, close_home_moneyline INTEGER, "
        "close_away_moneyline INTEGER, espn_event_id VARCHAR",
        [
            "(2022, '0022100004', '100', -2.0, 222.0, -130, 110, -2.5, 221.0, -140, 120, '404')",
            # consensus rows are ignored (duplicate of the Odds API file)
            "(2022, '0022100004', 'odds_api_consensus', NULL, NULL, NULL, NULL, -2.5, 221.0, "
            "NULL, NULL, '404')",
        ],
    )
    sources = []
    for key, kind, sid, espn in (
        ("sbr", "sbr_xlsx", "sbr_xlsx", False),
        ("hoopr", "hoopr_parquet", "oddsapi_consensus", False),
        ("yahoo", "yahoo_csv", "yahoo_betmgm", False),
        ("llim", "llimllib_parquet", "espn_books", True),
    ):
        data = payloads[key]
        (files / f"{key}.bin").write_bytes(data)
        sources.append(
            meh.PinnedSource(
                key=key,
                source_id=sid,
                kind=kind,
                end_year=2022,
                url=f"https://raw.githubusercontent.com/example/{key}",
                sha256=sha256(data).hexdigest(),
                size=len(data),
                provenance="test",
                rights="test",
                espn_derived=espn,
            )
        )
    return {"tmp": tmp_path, "schedule": schedule, "files": files, "sources": sources}


def _build(env: dict[str, object]) -> tuple[Path, dict[str, object]]:
    tmp = env["tmp"]
    assert isinstance(tmp, Path)
    store, out = tmp / "store", tmp / "out"
    sources = env["sources"]
    assert isinstance(sources, list)
    manifest = meh.pin_sources(store, local_dirs=[env["files"]], sources=sources)  # type: ignore[list-item]
    assert manifest["missing"] == []
    built = meh.build(store, env["schedule"], out, sources=sources, end_years=(2022,))  # type: ignore[arg-type]
    return out, built


def _lines(out: Path) -> dict[tuple[str, str, str], tuple[object, ...]]:
    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT game_id, market, phase, value, source_id, skipped_outliers, espn_derived "
            f"FROM read_parquet('{out / 'lines.parquet'}')"
        ).fetchall()
    return {(r[0], r[1], r[2]): r[3:] for r in rows}


# ------------------------------------------------------------------------ tests


def test_sbr_line_assigns_spread_and_total_by_column() -> None:
    assert meh._sbr_line("240.5", "1.5") == (-1.5, 240.5, "ok")  # home favoured
    assert meh._sbr_line("1.5", "233.5") == (1.5, 233.5, "ok")  # away favoured
    assert meh._sbr_line("pk", "229") == (0.0, 229.0, "ok")
    assert meh._sbr_line("PK", "47.5") == (0.0, None, "pk_total_unreadable")
    assert meh._sbr_line("47.5", "3") == (None, None, "ambiguous")
    assert meh._sbr_line("", "3")[2] == "missing"
    assert meh._sbr_line("NL", "210")[2] == "missing"


def test_american_to_prob_removes_vig() -> None:
    p = meh.american_to_prob(-110, -110)
    assert p == pytest.approx(0.5)
    fav = meh.american_to_prob(-200, 170)
    assert fav is not None and 0.6 < fav < 0.7
    assert meh.american_to_prob(50, -110) is None  # not a valid American price


def test_build_lines_precedence_and_guards(env: dict[str, object]) -> None:
    out, manifest = _build(env)
    lines = _lines(out)
    # Odds API consensus outranks SBR for closing spread/total.
    assert lines[("0022100001", "spread", "close")][:2] == (-1.0, "oddsapi_consensus")
    # SBR carrier flip: BKN favoured at close (+1.5 home), MIL favoured at open.
    assert lines[("0022100001", "spread", "open")][:2] == (-1.5, "sbr_xlsx")
    # Odds API snapshot at commence is rejected, so Yahoo's line is used.
    assert lines[("0022100002", "spread", "close")][:2] == (3.5, "yahoo_betmgm")
    assert lines[("0022100002", "spread", "open")][:2] == (0.0, "sbr_xlsx")
    # Flipped Odds API row rejected; Yahoo spread/ML conflict excluded; SBR used.
    assert lines[("0022100003", "spread", "close")][:2] == (-2.5, "sbr_xlsx")
    assert lines[("0022100003", "moneyline", "close")][1] == "sbr_xlsx"
    # Outlier Odds API spread skipped against SBR, Yahoo and DraftKings.
    phx = lines[("0022100004", "spread", "close")]
    assert phx[1] == "yahoo_betmgm" and "oddsapi_consensus" in str(phx[2])
    # Neutral-site SBR pair listed home-first is swapped onto canonical orientation.
    assert lines[("0042100401", "spread", "close")][:2] == (-3.5, "sbr_xlsx")
    # ESPN-derived rows only fill gaps: the DraftKings open ML is the only open ML.
    assert lines[("0022100004", "moneyline", "open")][1:] == ("espn_draftkings", "", True)
    # Yahoo's live line for the Finals game was dropped; its moneyline was kept.
    assert lines[("0042100401", "moneyline", "close")][1] == "yahoo_betmgm"


def test_build_stats_and_coverage(env: dict[str, object]) -> None:
    out, manifest = _build(env)
    report = json.loads((out / "coverage.json").read_text())
    stats = report["parse_stats"]
    assert stats["hoopr_rejected_snapshot_not_before_commence"] == 1
    assert stats["hoopr_rejected_non_exact_match"] == 1
    assert stats["hoopr_unjoined"] == 1
    assert stats["sbr_orphan_rows"] == 1
    assert stats["dedupe_identical_yahoo_betmgm"] == 1
    assert stats["flag_spread_moneyline_conflict_yahoo_betmgm"] == 1
    assert stats["yahoo_spread_not_pregame"] == 1
    assert stats["yahoo_total_not_pregame"] == 1
    table = report["coverage"]["table"]
    close_spread = next(
        r
        for r in table
        if r["segment"] == "all" and r["market"] == "spread" and r["phase"] == "close"
    )
    assert close_spread["denominator"] == 5  # preseason excluded
    assert close_spread["joined"] == 5
    assert close_spread["by_source"]["sbr_xlsx"] == 5
    acceptance = report["coverage"]["acceptance"]
    assert [r["season"] for r in acceptance][:3] == ["2021-22"] * 3
    # Only 2021-22 is in this fixture, so later AC seasons have no denominator and fail.
    assert manifest["ac_pass"] is False


def test_objects_are_read_only_and_pins_fail_closed(env: dict[str, object], tmp_path: Path) -> None:
    sources = env["sources"]
    assert isinstance(sources, list)
    store = tmp_path / "store2"
    meh.pin_sources(store, local_dirs=[env["files"]], sources=sources)
    obj = meh.object_path(store, sources[0])
    assert stat.S_IMODE(obj.stat().st_mode) == 0o444
    bad = replace(sources[0], sha256="0" * 64)
    manifest = meh.pin_sources(tmp_path / "store3", local_dirs=[env["files"]], sources=[bad])
    assert manifest["missing"] == ["sbr"]


def test_pin_rejects_wrong_size(env: dict[str, object], tmp_path: Path) -> None:
    sources = env["sources"]
    assert isinstance(sources, list)
    bad = replace(sources[0], size=sources[0].size + 1)
    with pytest.raises(ValueError, match="do not match"):
        meh.pin_sources(tmp_path / "s", local_dirs=[env["files"]], sources=[bad])


def test_download_refuses_hosts_outside_allow_list() -> None:
    with pytest.raises(ValueError, match="non-allow-listed"):
        meh._download("https://site.api.espn.com/apis/x")
    with pytest.raises(ValueError, match="non-allow-listed"):
        meh._download("http://raw.githubusercontent.com/x")


def test_build_refuses_non_empty_output(env: dict[str, object]) -> None:
    out, _ = _build(env)
    with pytest.raises(FileExistsError):
        meh.build(
            env["tmp"] / "store", env["schedule"], out, sources=env["sources"], end_years=(2022,)
        )  # type: ignore[operator,arg-type]


def test_corrupt_object_is_refused(env: dict[str, object]) -> None:
    out, _ = _build(env)
    tmp = env["tmp"]
    assert isinstance(tmp, Path)
    sources = env["sources"]
    assert isinstance(sources, list)
    obj = meh.object_path(tmp / "store", sources[1])
    obj.chmod(0o644)
    obj.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="differs from its pin"):
        meh.build(tmp / "store", env["schedule"], tmp / "out2", sources=sources, end_years=(2022,))  # type: ignore[arg-type]


def test_registry_pins_are_well_formed() -> None:
    keys = [s.key for s in meh.SOURCES]
    assert len(keys) == len(set(keys))
    for source in meh.SOURCES:
        assert len(source.sha256) == 64 and source.size > 0
        assert source.espn_derived == (source.kind == "llimllib_parquet")
    for (market, phase), order in meh.PRECEDENCE.items():
        assert market in meh.MARKETS and phase in meh.PHASES
        espn = [i for i, s in enumerate(order) if s in meh.ESPN_SOURCE_IDS]
        assert espn and min(espn) > max(
            i for i, s in enumerate(order) if s not in meh.ESPN_SOURCE_IDS
        ), "ESPN-derived sources must rank last (gap fill only)"


def test_store_paths_are_covered_by_the_lineage_scan() -> None:
    assert "market-eval" in str(meh.DEFAULT_STORE)
    assert "market-eval" in str(meh.DEFAULT_OUT_ROOT)
    assert "market_eval" in meh.__name__


def _q(source: str, spread: float, phase: str = "close") -> meh.Quote:
    return meh.Quote("G", source, "k", phase, home_spread=spread)


def test_outlier_rule_is_robust_with_three_sources() -> None:
    # One bad quote must not knock out the two that agree (review B1).
    lines = meh.select_lines(
        [_q("oddsapi_consensus", 6.5), _q("flashscore_consensus", 6.5), _q("yahoo_betmgm", 13.5)]
    )
    spread = [r for r in lines if r["market"] == "spread"]
    assert [(r["value"], r["source_id"]) for r in spread] == [(6.5, "oddsapi_consensus")]
    lines = meh.select_lines(
        [_q("oddsapi_consensus", 13.5), _q("flashscore_consensus", 6.5), _q("yahoo_betmgm", 6.0)]
    )
    spread = [r for r in lines if r["market"] == "spread"]
    assert spread[0]["source_id"] == "flashscore_consensus"
    assert spread[0]["skipped_outliers"] == "oddsapi_consensus"


def test_espn_sources_never_vote_out_a_primary_quote() -> None:
    # Review B2: two ESPN books must not displace the only non-ESPN quote.
    lines = meh.select_lines(
        [
            _q("flashscore_consensus", -1.5, "open"),
            _q("espn_draftkings", 2.5, "open"),
            _q("espn_espnbet", 1.5, "open"),
        ]
    )
    spread = [r for r in lines if r["market"] == "spread"]
    assert [(r["value"], r["source_id"], r["espn_derived"]) for r in spread] == [
        (-1.5, "flashscore_consensus", False)
    ]
    only_espn = meh.select_lines(
        [_q("espn_espnbet", 1.5, "open"), _q("espn_draftkings", 2.5, "open")]
    )
    assert only_espn[0]["source_id"] == "espn_draftkings" and only_espn[0]["espn_derived"]


def test_no_consensus_emits_no_line() -> None:
    stats = meh.ParseStats()
    quotes = [
        _q("oddsapi_consensus", 0.0),
        _q("flashscore_consensus", 10.0),
        _q("yahoo_betmgm", 0.0),
        _q("sbr_xlsx", 10.0),
    ]
    assert [r for r in meh.select_lines(quotes, stats) if r["market"] == "spread"] == []
    assert stats.counts["no_consensus_spread_close"] == 1


def test_signs_ok_gate() -> None:
    good = {"n": 100, "corr": -0.45, "by_source": {"a:close": {"n": 50, "corr": -0.4}}}
    assert meh.signs_ok(good)
    flipped = {**good, "by_source": {"a:close": {"n": 50, "corr": 0.4}}}
    assert not meh.signs_ok(flipped)
    small = {**good, "by_source": {"a:close": {"n": 5, "corr": 0.4}}}
    assert meh.signs_ok(small)  # too few games to judge


def test_redirects_are_allow_listed() -> None:
    assert meh._allowed_url("https://huggingface.co/datasets/x")
    assert not meh._allowed_url("https://cas-bridge.xethub.hf.co/x")
    assert meh._allowed_url("https://cas-bridge.xethub.hf.co/x", redirect=True)
    assert not meh._allowed_url("https://evil.example/x", redirect=True)
    assert not meh._allowed_url("http://web.archive.org/x")
