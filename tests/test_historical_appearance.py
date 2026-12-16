"""Tests for the #670 historical appearance sidecar (synthetic fixtures only)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest

from bil.data import historical_appearance as ha

GAME_1 = "0021400001"
GAME_2 = "0021400002"
A, B = 1610612737, 1610612738
NOW = datetime(2026, 12, 16, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("12:30", 12.5), ("0:60", 1.0), ("0:00", 0.0), ("", None), (None, None), ("7", 7.0)],
)
def test_parse_minutes(text: str | None, expected: float | None) -> None:
    assert ha.parse_minutes(text) == expected


@pytest.mark.parametrize("text", ["-1:00", "inf", "1e999", "12:-30", "12:99", "1:2:3", "nan"])
def test_parse_minutes_rejects_malformed(text: str) -> None:
    with pytest.raises(ha.AppearanceBuildError):
        ha.parse_minutes(text)


@pytest.mark.parametrize(
    ("comment", "code", "category", "status"),
    [
        ("DNP - Coach's Decision", "DNP", "coach_decision", "dnp_cd"),
        ("DND - Coach's Decision", "DND", "coach_decision", "dnp_cd"),
        ("DND - Injury/Illness", "DND", "medical", "inactive_injured"),
        ("DND - Sprained Left Ankle", "DND", "medical", "inactive_injured"),
        ("DND-Return to Competition Reconditioning", "DND", "medical", "inactive_injured"),
        ("Inactive - Injury/Illness", "INACTIVE", "medical", "inactive_injured"),
        ("DND_LEAGUE_SUSPENSION", "DND", "suspension", "unknown"),
        ("NWT - NWT - Suspension", "NWT", "suspension", "unknown"),
        ("DNP_TRADE", "DNP", "transaction", "unknown"),
        ("NWT - Personal Reasons", "NWT", "personal", "unknown"),
        ("DND - Rest", "DND", "rest", "unknown"),
        ("DND - Rest/Rehab", "DND", "medical", "inactive_injured"),
        ("NWT - Not With Team", "NWT", "not_with_team", "unknown"),
        ("NWT_HEALTH_AND_SAFETY_PROTOCOLS", "NWT", "health_safety_protocols", "unknown"),
        ("NWT - Assigned to D-League", "NWT", "g_league", "unknown"),
        ("NWT - Travel", "NWT", "other", "unknown"),
        ("NWT -", "NWT", "unspecified", "unknown"),
    ],
)
def test_classify_comment(comment: str, code: str, category: str, status: str) -> None:
    info = ha.classify_comment(comment)
    assert (info["code"], info["category"], info["status"]) == (code, category, status)
    assert (info["severity"] is not None) == (category == "medical")


def test_reason_precedence_is_first_matching_rule() -> None:
    # Documented precedence: the first non-medical rule wins; medical is the residual.
    assert ha.reason_category("Personal reasons - Sprained ankle") == "personal"
    assert ha.reason_category("Rest - Coach's Decision") == "coach_decision"
    assert ha.reason_category("Recovery") == "medical"


def test_classify_row_rejects_canonical_row_without_minutes() -> None:
    row = (GAME_1, "2014-10-28", A, 101, 2, "box", "10:00", "", False, True, None, True)
    with pytest.raises(ha.AppearanceBuildError, match="canonical row without minutes"):
        ha.classify_row(row, {"": ha.classify_comment("")})


def test_empty_comment_and_unrecognised_comment() -> None:
    assert ha.classify_comment("")["code"] is None
    with pytest.raises(ha.AppearanceBuildError, match="unrecognised"):
        ha.classify_comment("Did not play")


# --- synthetic season ---------------------------------------------------------------------


def _box_row(
    game: str, team: int, player: int, minutes: str = "", comment: str = "", position: str = ""
) -> dict[str, Any]:
    return {
        "game_id": game,
        "team_id": team,
        "person_id": player,
        "season_type_id": "2",
        "minutes": minutes,
        "comment": comment,
        "position": position,
        "side": "home" if team == A else "away",
        "season": 2015,
    }


def _starters(game: str, team: int, first: int) -> list[dict[str, Any]]:
    return [_box_row(game, team, first + i, "30:00", "", "GGFFC"[i]) for i in range(5)]


def _season_tables(*, positions: bool) -> dict[str, list[dict[str, Any]]]:
    box = []
    for game in (GAME_1, GAME_2):
        box += _starters(game, A, 100) + _starters(game, B, 200)
    box += [
        _box_row(GAME_1, A, 106, "0:00"),  # sub-second appearance, canonical has it
        _box_row(GAME_1, A, 107, "", "DNP - Coach's Decision"),
        _box_row(GAME_1, A, 108, "", "DND - Sprained Left Ankle"),
        _box_row(GAME_1, B, 206, "", "NWT - Personal"),
        _box_row(GAME_1, B, 207, "0:00"),  # zero minutes, no comment, not canonical
        _box_row(GAME_2, A, 110, "12:60"),  # signed after game 1
        _box_row(GAME_1, A, 111, "", "DNP - Coach's Decision"),
        _box_row(GAME_2, B, 111, "4:00"),  # traded from A to B between the games
        _box_row(GAME_2, B, 208, "", "DND - Coach's Decision"),
        _box_row(GAME_2, B, 209, "", "DNP - Injury/Illness"),
    ]
    if not positions:
        for row in box:
            # Before 2017-18 the box position is a roster position on most rows.
            row["position"] = "G" if row["person_id"] % 2 else ""
    inactive = [
        {"game_id": GAME_1, "team_id": A, "player_id": 109, "season_type_id": "2"},
        {"game_id": GAME_2, "team_id": A, "player_id": 109, "season_type_id": "2"},
    ]
    canon = [
        {
            "game_id": row["game_id"],
            "player_id": str(row["person_id"]),
            "team_id": str(row["team_id"]),
            "min": 0.004 if row["minutes"] == "0:00" else ha.parse_minutes(row["minutes"]),
            "game_date": "2014-10-28" if row["game_id"] == GAME_1 else "2014-10-29",
        }
        for row in box
        if not row["comment"] and row["person_id"] != 207
    ]
    lineups = []
    for game in (GAME_1, GAME_2):
        stint = {"game_id": game, "period": 1, "season": 2015}
        stint |= {f"home_player_{i + 1}": 100 + i for i in range(5)}
        stint |= {f"away_player_{i + 1}": 200 + i for i in range(5)}
        lineups.append(stint | {"action_number": 2, "order_index": 0})
        later = stint | {"action_number": 9, "order_index": 5, "home_player_1": 106}
        lineups.append(later)
    return {"box": box, "inactive": inactive, "canon": canon, "lineups": lineups}


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    ndjson = path.with_suffix(".ndjson")
    ndjson.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    with duckdb.connect() as con:
        con.execute(f"copy (select * from read_json_auto('{ndjson}')) to '{path}' (format parquet)")
    ndjson.unlink()


def _season_files(
    tmp: Path, year: int, tables: dict[str, list[dict[str, Any]]]
) -> dict[str, bytes]:
    tmp.mkdir(parents=True, exist_ok=True)
    files = {}
    for kind in ("box", "inactive", "lineups"):
        path = tmp / f"{kind}-{year}.parquet"
        _write(path, tables[kind])
        files[kind] = path.read_bytes()
    return files


def _pins(blobs: dict[int, dict[str, bytes]]) -> dict[int, dict[str, tuple[str, int, int]]]:
    return {
        year: {
            kind: (hashlib.sha256(data).hexdigest(), len(data), index)
            for index, (kind, data) in enumerate(sorted(kinds.items()))
        }
        for year, kinds in blobs.items()
    }


def _captured(
    tmp_path: Path, year: int, tables: dict[str, list[dict[str, Any]]], *, lineups: bool
) -> tuple[Path, dict[int, dict[str, tuple[str, int, int]]], Path]:
    files = _season_files(tmp_path / "src", year, tables)
    if not lineups:
        del files["lineups"]
    blobs = {year: files}
    pins = _pins(blobs)
    by_url = {ha.asset(kind, year)[1]: data for kind, data in files.items()}
    capture_dir = tmp_path / "capture"
    ha.capture(capture_dir, pins=pins, fetch=by_url.__getitem__, now=lambda: NOW)
    canon = tmp_path / "canon.parquet"
    _write(canon, tables["canon"])
    return capture_dir, pins, canon


def _build(
    tmp_path: Path, year: int, tables: dict[str, list[dict[str, Any]]]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lineups = year not in ha.POSITION_STARTER_SEASONS
    capture_dir, pins, canon = _captured(tmp_path, year, tables, lineups=lineups)
    out = tmp_path / "out"
    manifest = ha.build(capture_dir, {year: canon}, out, pins=pins)
    with duckdb.connect() as con:
        cursor = con.execute(f"select * from '{out / 'appearances.parquet'}'")
        names = [column[0] for column in cursor.description]
        rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    return rows, manifest


def _by_key(rows: list[dict[str, Any]]) -> dict[tuple[str, int, int], dict[str, Any]]:
    keyed = {(row["game_id"], row["team_id"], row["player_id"]): row for row in rows}
    assert len(keyed) == len(rows)
    return keyed


@pytest.mark.parametrize("year", [2015, 2018])
def test_build_classifies_every_listing(tmp_path: Path, year: int) -> None:
    tables = _season_tables(positions=year in ha.POSITION_STARTER_SEASONS)
    rows, manifest = _build(tmp_path, year, tables)
    got = _by_key(rows)
    expect = {
        (GAME_1, A, 100): ("played", "played", "box_played"),
        (GAME_1, A, 106): ("played", "played", "box_played"),
        (GAME_1, A, 107): ("dnp_cd", "dnp", "box_dnp"),
        (GAME_1, A, 108): ("inactive_injured", "inactive", "box_dnd"),
        (GAME_1, A, 109): ("unknown", "inactive", "inactive_list"),
        (GAME_1, A, 110): ("not_on_roster", "unknown", "absent"),
        (GAME_1, B, 206): ("unknown", "inactive", "box_nwt"),
        (GAME_1, B, 207): ("unknown", "unknown", "box_zero_minutes"),
        (GAME_2, A, 110): ("played", "played", "box_played"),
        # Team B has no inactive list in game 2, so absence is unverified.
        (GAME_2, B, 206): ("unknown", "unknown", "absent_unverified"),
        (GAME_2, A, 107): ("not_on_roster", "unknown", "absent"),
        (GAME_2, B, 111): ("played", "played", "box_played"),
        # Traded from A to B: played for B, and not on A's lists in the same game.
        (GAME_2, A, 111): ("not_on_roster", "unknown", "absent"),
        (GAME_1, B, 111): ("unknown", "unknown", "absent_unverified"),
        # contract_status follows status first: a coach's-decision DND is a legacy dnp and
        # an injured DNP a legacy inactive.
        (GAME_2, B, 208): ("dnp_cd", "dnp", "box_dnd"),
        (GAME_2, B, 209): ("inactive_injured", "inactive", "box_dnp"),
    }
    for key, (status, legacy, listing) in expect.items():
        assert (got[key]["status"], got[key]["contract_status"], got[key]["listing"]) == (
            status,
            legacy,
            listing,
        ), key
    assert got[(GAME_1, B, 206)]["reason_category"] == "personal"
    assert got[(GAME_1, A, 108)]["reason"] == "Sprained Left Ankle"
    assert got[(GAME_1, A, 106)]["minutes"] == pytest.approx(0.004)
    assert got[(GAME_2, A, 110)]["minutes"] == pytest.approx(13.0)
    assert str(got[(GAME_2, A, 110)]["game_date"]) == "2014-10-29"
    started = {key for key, row in got.items() if row["started"]}
    assert started == {
        (game, team, first + i)
        for game in (GAME_1, GAME_2)
        for team, first in ((A, 100), (B, 200))
        for i in range(5)
    }
    source = "box_position" if year in ha.POSITION_STARTER_SEASONS else "pbp_first_stint"
    assert {row["starter_source"] for row in rows} == {source}
    season = manifest["seasons"][str(year)]
    assert season["silent_drops"] == 0
    assert season["played_rows"] == season["canonical_rows"] == len(tables["canon"])
    listed = [(g, p) for (g, _, p), row in got.items() if not row["listing"].startswith("absent")]
    assert len(listed) == len(set(listed))  # a player is listed by at most one team per game
    assert {row["available_at"] for row in rows} == {NOW.isoformat()}


def test_build_output_is_read_only_and_refuses_existing_output(tmp_path: Path) -> None:
    tables = _season_tables(positions=True)
    capture_dir, pins, canon = _captured(tmp_path, 2018, tables, lineups=False)
    out = tmp_path / "out"
    manifest = ha.build(capture_dir, {2018: canon}, out, pins=pins)
    parquet = out / "appearances.parquet"
    assert not parquet.stat().st_mode & 0o222
    digest = hashlib.sha256(parquet.read_bytes()).hexdigest()
    assert manifest["outputs"]["appearances.parquet"]["sha256"] == digest
    with pytest.raises(ha.AppearanceBuildError, match="already exists"):
        ha.build(capture_dir, {2018: canon}, out, pins=pins)
    with pytest.raises(ha.AppearanceBuildError, match="cover exactly"):
        ha.build(capture_dir, {}, tmp_path / "other", pins=pins)


def _mutate(tables: dict[str, list[dict[str, Any]]], change: str) -> None:
    if change == "dnp_with_canonical_minutes":
        tables["canon"].append(
            {
                "game_id": GAME_1,
                "player_id": "107",
                "team_id": str(A),
                "min": 3.0,
                "game_date": "2014-10-28",
            }
        )
    elif change == "canonical_row_missing_from_box":
        tables["canon"].append(
            {
                "game_id": GAME_1,
                "player_id": "999",
                "team_id": str(A),
                "min": 3.0,
                "game_date": "2014-10-28",
            }
        )
    elif change == "box_inactive_overlap":
        tables["inactive"].append(
            {"game_id": GAME_1, "team_id": A, "player_id": 107, "season_type_id": "2"}
        )
    elif change == "six_starters":
        next(row for row in tables["box"] if row["person_id"] == 106)["position"] = "G"
    elif change == "canonical_game_missing_from_box":
        tables["canon"].append(
            {
                "game_id": "0021400003",
                "player_id": "1",
                "team_id": str(A),
                "min": 3.0,
                "game_date": "2014-10-30",
            }
        )


def _canon(tables: dict[str, list[dict[str, Any]]], game: str, player: int) -> dict[str, Any]:
    return next(
        row for row in tables["canon"] if row["game_id"] == game and row["player_id"] == str(player)
    )


def _mutate_more(tables: dict[str, list[dict[str, Any]]], change: str) -> None:
    if change == "canonical_duplicate":
        tables["canon"].append(dict(tables["canon"][0]))
    elif change == "canonical_null_min":
        _canon(tables, GAME_1, 101)["min"] = None
    elif change == "played_without_canonical":
        tables["canon"].remove(_canon(tables, GAME_2, 110))
    elif change == "minutes_disagree":
        _canon(tables, GAME_1, 100)["min"] = 2.0
    elif change == "wrong_type_row":
        next(row for row in tables["box"] if row["person_id"] == 107)["season_type_id"] = "1"
    elif change == "no_in_scope_games":
        for kind in ("box", "inactive", "canon", "lineups"):
            for row in tables[kind]:
                row["game_id"] = "001" + row["game_id"][3:]
                if "season_type_id" in row:
                    row["season_type_id"] = "1"
    elif change == "lineup_side_swap":
        first = tables["lineups"][0]
        first["home_player_5"], first["away_player_5"] = (
            first["away_player_5"],
            first["home_player_5"],
        )
    elif change == "lineup_unknown_starter":
        tables["lineups"][0]["home_player_5"] = 999
    else:
        _mutate(tables, change)


BOTH = (2015, 2018)
FAIL_CLOSED = [
    ("dnp_with_canonical_minutes", "DNP comment", BOTH),
    ("canonical_row_missing_from_box", "canonical row missing", BOTH),
    ("box_inactive_overlap", "overlap", BOTH),
    ("canonical_game_missing_from_box", "canonical game missing", BOTH),
    ("canonical_duplicate", "canonical duplicate", BOTH),
    ("canonical_null_min", "invalid canonical row", BOTH),
    ("played_without_canonical", "played without a canonical row", BOTH),
    ("minutes_disagree", "minutes disagree", BOTH),
    ("wrong_type_row", "season type disagrees", BOTH),
    ("no_in_scope_games", "no in-scope games", BOTH),
    ("six_starters", "exactly five starters", (2018,)),
    ("lineup_side_swap", "starter not in the box on his side", (2015,)),
    ("lineup_unknown_starter", "starter not in the box", (2015,)),
]


@pytest.mark.parametrize(
    ("change", "message", "year"),
    [(change, message, year) for change, message, years in FAIL_CLOSED for year in years],
)
def test_build_fails_closed(tmp_path: Path, change: str, message: str, year: int) -> None:
    tables = _season_tables(positions=year in ha.POSITION_STARTER_SEASONS)
    _mutate_more(tables, change)
    with pytest.raises(ha.AppearanceBuildError, match=message):
        _build(tmp_path, year, tables)
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".out.staging-*"))


def _rewrite_manifest(capture_dir: Path, edit: Any) -> None:
    path = capture_dir / "manifest.json"
    manifest = json.loads(path.read_text("utf-8"))
    edit(manifest)
    path.write_text(json.dumps(manifest), "utf-8")


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            lambda m: [a.update(retrieved_at="2014-01-01T00:00:00+00:00") for a in m["artifacts"]],
            "not postgame",
        ),
        (
            lambda m: m["artifacts"][0].update(retrieved_at="2026-12-16T00:00:00"),
            "without a timezone",
        ),
        (
            lambda m: m["artifacts"][0].update(url="https://example.org/x.parquet"),
            "differs from module pin",
        ),
        (lambda m: m["artifacts"][0].update(kind="lineups"), "differs from module pin"),
        (lambda m: m.update(version="bogus"), "this version"),
        (lambda m: m.update(schema_version=99), "this version"),
        (lambda m: m.update(captured_at="2026-12-16T00:00:00"), "without a timezone"),
        (lambda m: m["artifacts"][0].pop("retrieved_at"), "malformed"),
        (lambda m: m.pop("artifacts"), "malformed"),
    ],
)
def test_build_rejects_tampered_manifest(tmp_path: Path, edit: Any, message: str) -> None:
    tables = _season_tables(positions=True)
    capture_dir, pins, canon = _captured(tmp_path, 2018, tables, lineups=False)
    _rewrite_manifest(capture_dir, edit)
    with pytest.raises(ha.AppearanceBuildError, match=message):
        ha.build(capture_dir, {2018: canon}, tmp_path / "out", pins=pins)
    assert not (tmp_path / "out").exists()


def test_capture_rejects_unpinned_bytes_and_leaves_nothing(tmp_path: Path) -> None:
    files = _season_files(tmp_path / "src", 2018, _season_tables(positions=True))
    pins = _pins({2018: {"box": files["box"], "inactive": files["inactive"]}})
    tampered = {
        ha.asset("box", 2018)[1]: files["box"] + b"x",
        ha.asset("inactive", 2018)[1]: files["inactive"],
    }
    destination = tmp_path / "capture"
    with pytest.raises(ha.AppearanceBuildError, match="pinned bytes mismatch"):
        ha.capture(destination, pins=pins, fetch=tampered.__getitem__, now=lambda: NOW)
    assert not destination.exists()
    assert not list(tmp_path.glob(".capture.staging-*"))


def test_verify_capture_detects_tampering(tmp_path: Path) -> None:
    tables = _season_tables(positions=True)
    capture_dir, pins, _ = _captured(tmp_path, 2018, tables, lineups=False)
    assert ha.verify_capture(capture_dir, pins)["issue"] == 670
    target = capture_dir / ha.asset("box", 2018)[0]
    target.chmod(0o644)
    target.write_bytes(target.read_bytes() + b"x")
    with pytest.raises(ha.AppearanceBuildError, match="differs from its pin"):
        ha.verify_capture(capture_dir, pins)
    other = dict(pins[2018])
    other["lineups"] = ("0" * 64, 1, 1)
    with pytest.raises(ha.AppearanceBuildError, match="exactly the pinned assets"):
        ha.verify_capture(capture_dir, {2018: other})


def test_module_pins_cover_every_season_and_lineups_where_needed() -> None:
    assert sorted(ha.PINS) == list(range(2014, 2027))
    for year, kinds in ha.PINS.items():
        expected = {"box", "inactive"} | (
            set() if year in ha.POSITION_STARTER_SEASONS else {"lineups"}
        )
        assert set(kinds) == expected, year
        for sha256, size, asset_id in kinds.values():
            assert len(sha256) == 64 and size > 0 and asset_id > 0
