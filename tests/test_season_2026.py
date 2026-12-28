"""The 2026-27 extension (#861), on synthetic data; its real audit is in docs/research."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data import market_eval_season as market
from bil.data import sdv_live as live
from bil.data import season_audit as audit
from bil.data import season_extension as ext
from bil.data.pilot_sources import sha256_file
from bil.data.pilot_v3_events import Action
from bil.models import m12_live_ratings as ratings

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "docs/research/m12-season-2026.json"


def write(path: Path, query: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as db:
        db.execute(f"COPY ({query}) TO '{path}' (FORMAT parquet)")
    return path


# --- conversion -------------------------------------------------------------


@pytest.mark.parametrize(
    ("x", "y", "three", "area", "band"),
    [
        (0, 10, False, "Restricted Area", "Less Than 8 ft."),
        (0, 90, False, "In The Paint (Non-RA)", "8-16 ft."),
        (0, 200, False, "Mid-Range", "16-24 ft."),
        (0, 260, True, "Above the Break 3", "24+ ft."),
        (0, 600, True, "Backcourt", "Back Court Shot"),
    ],
)
def test_zone(x: int, y: int, three: bool, area: str, band: str) -> None:
    assert live.zone(x, y, three) == (area, band)


@pytest.mark.parametrize(
    ("x", "y", "three", "area"),
    [
        (0, 30, False, "Center(C)"),
        (100, 50, False, "Right Side(R)"),
        (-100, 50, False, "Left Side(L)"),
        (0, 120, False, "Center(C)"),
        (100, 170, False, "Right Side Center(RC)"),
        (-100, 170, False, "Left Side Center(LC)"),
        (180, -20, False, "Right Side(R)"),
        (-180, -20, False, "Left Side(L)"),
        (0, 260, True, "Center(C)"),
        (150, 210, True, "Right Side Center(RC)"),
        (-240, 90, True, "Left Side Center(LC)"),
        (-225, 10, True, "Left Side(L)"),
        (225, 10, True, "Right Side(R)"),
        (0, 600, True, "Back Court(BC)"),
    ],
)
def test_area(x: int, y: int, three: bool, area: str) -> None:
    assert live.area(x, y, *live.zone(x, y, three)) == area


def play(number: int, kind: str, person: int = 0, clock: str = "PT05M00.00S") -> dict[str, Any]:
    return {
        "game_id": "0022600001", "period": 1, "clock": clock, "action_type": kind,
        "action_number": number, "person_id": person,
    }  # fmt: skip


def test_incoming_compares_the_fives_around_a_whole_run_of_substitutions() -> None:
    home, away = frozenset({1, 2, 3, 4, 5}), frozenset({11, 12, 13, 14, 15})
    plays = [
        play(1, "Substitution", 1),
        play(2, "Substitution", 2),
        play(3, "Rebound", 3, "PT04M50.00S"),
    ]
    lineups = {
        ("0022600001", 1): (home, away),
        ("0022600001", 3): (frozenset({3, 4, 5, 6, 7}), away),
    }
    assert live.incoming(plays, 0, lineups) == {6, 7}
    assert live.incoming(plays, 1, lineups) == {6, 7}
    # The last run of a game has no row after it, so nobody is named.
    assert live.incoming(plays[:2], 0, lineups) == frozenset()


def named(game: str, person: int, name: str, initialled: str, text: str = "") -> Action:
    fields = dict.fromkeys(live.V3_COLUMNS, "")
    fields |= {
        "gameId": game, "personId": str(person), "teamId": "1", "playerName": name,
        "playerNameI": initialled, "description": text,
    }  # fmt: skip
    return Action(1, fields)


def test_a_later_game_cannot_change_the_names_an_earlier_one_uses() -> None:
    days = {"0022600001": "2026-11-01", "0022600002": "2026-11-02"}
    first = named("22600001", 7, "Akins", "C. Akins")
    later = named("22600002", 8, "Brown", "J. Brown", "Jay. Brown REBOUND")
    listed = {7: "Cam Akins", 9: "Lee Smith Jr."}
    alone = live.NamesByDay([first], days, listed)
    both = live.NamesByDay([first, later], days, listed)
    assert both.of("22600001") == alone.of("22600001")
    assert 8 not in both.of("0022600001") and "jay. brown" in both.of("0022600002")[8]
    # A listed player with no printed action yet is readable by surname, with or without a suffix.
    assert {"smith jr.", "smith", "l. smith"} <= both.of("0022600001")[9]


def test_an_ambiguous_substitute_gets_a_name_that_fits_only_him() -> None:
    days = {"0022600001": "2026-11-01"}
    listed = {1: "Jay Brown", 2: "Bo Lee", 6: "Jalen Williams", 7: "Jaylin Williams"}
    rosters = {"0022600001": dict.fromkeys(listed, 1)}
    names = live.NamesByDay([], days, listed)
    names.on = {"2026-11-01": live.NamesByDay([named("22600001", 2, "Lee", "B. Lee")], days, listed).of("22600001")}  # noqa: E501  # fmt: skip
    plays = [
        play(1, "Substitution", 1) | {"description": "SUB: Williams FOR Brown", "team_id": 1},
        play(2, "Rebound", 2, "PT04M50.00S") | {"description": "Lee REBOUND", "team_id": 1},
    ]
    lineups = {
        ("0022600001", 1): (frozenset({1, 2}), frozenset()),
        ("0022600001", 2): (frozenset({2, 7}), frozenset()),
    }
    assert live.name_substitutes(plays, lineups, rosters, names) == 1
    assert plays[0]["description"] == "SUB: jaylin williams FOR Brown"


# --- overlay ----------------------------------------------------------------


@pytest.fixture
def main(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    for relative in (
        f"{ext.SPLITS}/2025-26/x", f"{ext.CONTEXT}/manifest.json", f"{ext.DRAFT}/manifest.json",
        f"{ext.FIELDS}/game_flags.parquet", "raw/2025-26/issue/x", "processed/other/x", f"{ext.SDV}/espn/nba_schedule_2026.parquet",
        ext.COPIES["espn_schedule"],
    ):  # fmt: skip
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text("original")
    return root


def test_overlay_shows_the_old_files_and_never_writes_through_them(
    main: Path, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    ext.overlay(main, data)
    assert (data / ext.SPLITS / "2025-26/x").read_text() == "original"
    assert (data / "processed/other").is_symlink()
    assert not (data / ext.SPLITS).is_symlink()
    assert not (data / ext.DRAFT / "manifest.json").is_symlink()
    for relative in (f"{ext.CONTEXT}/manifest.json", ext.COPIES["espn_schedule"],
                     f"{ext.FIELDS}/game_flags.parquet"):  # fmt: skip
        assert (data / relative).is_symlink()
        ext._place(data, relative).write_text("new")
        assert (data / relative).read_text() == "new"
        assert (main / relative).read_text() == "original"
    (main / "processed/other/deep").mkdir()
    for relative in ("processed/other/y", "processed/other/deep/y"):
        with pytest.raises(ext.ExtensionError, match="original data folder"):
            ext._place(data, relative)
    assert set(ext._files(data)) == {
        f"{ext.CONTEXT}/manifest.json", ext.COPIES["espn_schedule"], f"{ext.DRAFT}/manifest.json",
        f"{ext.FIELDS}/game_flags.parquet",
    }  # fmt: skip


def test_fields_name_neutral_sites_cup_stages_and_fouls_drawn(tmp_path: Path) -> None:
    data, capture = tmp_path / "data", tmp_path / "capture"
    write(capture / "schedule.parquet",
          "SELECT * FROM (VALUES ('0022600001', DATE '2026-11-07', 100), ('0062600001', DATE '2026-12-11', 99), "
          "('0022600003', DATE '2026-12-20', 98), ('0022600004', DATE '2026-12-21', NULL), "
          "('0022600005', DATE '2026-12-30', 97)) t(game_id, game_date, home_pts)")  # fmt: skip
    espn = ("SELECT * FROM (VALUES (1, true, 'NBA Mexico City Game'), "
            "(2, true, 'NBA Cup {}'), (3, false, '')) t(game_id, neutral_site, notes_headline)")  # fmt: skip
    write(capture / "espn_schedule.parquet", espn.format("Championship"))
    write(data / ext.COPIES["schedule_crosswalk"],
          "SELECT *, 1 AS match_confidence FROM (VALUES ('0022600001', '1'), ('0062600001', '2')) "
          "t(nba_game_id, espn_game_id)")  # fmt: skip
    write(data / ext.SNAPSHOT / "player_game_logs.parquet",
          "SELECT '0022600001' AS game_id, 7 AS player_id, 1 AS team_id, 4 AS pfd, 2 AS pf")  # fmt: skip
    made = ext._fields(data, capture, date(2026, 12, 24))
    # A game that ESPN's list lacks is counted, never called a home game.
    assert (made["games"], made["games_without_flags"], made["neutral"], made["cup"]) == (
        3,
        1,
        2,
        1,
    )
    assert (made["fouls_drawn"], made["fouls_committed"], made["without_fouls_drawn"]) == (4, 2, 0)
    rows = duckdb.sql(
        f"SELECT * FROM '{data / ext.FIELDS / 'game_flags.parquet'}' ORDER BY game_date"
    ).fetchall()
    assert rows[0][2:] == (True, "NBA Mexico City Game", None)
    assert rows[1][2:] == (True, "NBA Cup Championship", "final")
    assert rows[2][2:] == (None, None, None)
    # A stage nobody has named yet is reported, and the build goes on.
    write(capture / "espn_schedule.parquet", espn.format("Something New"))
    for name in ("game_flags", "fouls_drawn"):
        (data / ext.FIELDS / f"{name}.parquet").unlink()
    made = ext._fields(data, capture, date(2026, 12, 24))
    assert made["cup_games_with_unknown_stage"] == ["0062600001"] and made["cup"] == 0


def test_a_changed_file_or_record_is_refused(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data/file").write_text("changed")
    record = {"version": ext.VERSION, "files": {"file": "0" * 64}}
    with pytest.raises(ext.ExtensionError, match="file differs"):
        ext._register_data(tmp_path / "data", record)
    (tmp_path / "extension.json").write_text(json.dumps(record))
    with pytest.raises(ext.ExtensionError, match="differs from its pin"):
        ext.register(tmp_path, "0" * 64)


def test_swap_reaches_every_copy_of_a_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    from bil.evaluation import sub13_shotquality
    from bil.models import bil_xrapm_pure, m12_impact_v2

    old = sub13_shotquality.PANEL_CACHE_MANIFEST_SHA256
    modules = (sub13_shotquality, bil_xrapm_pure, m12_impact_v2)
    for module in modules:
        monkeypatch.setattr(module, "PANEL_CACHE_MANIFEST_SHA256", old)
    ext._swap(old, "f" * 64)
    try:
        assert {m.PANEL_CACHE_MANIFEST_SHA256 for m in modules} == {"f" * 64}
    finally:
        ext._swap("f" * 64, old)


def test_swap_reaches_a_pin_bound_as_a_parameter_default(tmp_path: Path) -> None:
    from bil.models import sub13_v7

    old = sub13_v7.ROSTER_EVENTS_SHA256
    path = tmp_path / sub13_v7.ROSTER_EVENTS_RELPATH
    write(
        path,
        "SELECT 5 player_id, TIMESTAMPTZ '2026-12-01 05:00Z' effective_at, 'Waive' kind, "
        "'1' from_team_id, NULL::VARCHAR destination_team_id, '' block",
    )
    ext._swap(old, sha256_file(path))
    try:
        moves, _ = sub13_v7.load_roster_events_index(tmp_path)
        assert list(moves) == [5]
    finally:
        ext._swap(sha256_file(path), old)
    with pytest.raises(ValueError, match="mismatch"):
        sub13_v7.load_roster_events_index(tmp_path)


def test_a_changed_panel_file_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / ext.PANEL_CACHE
    folder.mkdir()
    (folder / "a.npz").write_text("a")
    entry = {"file": "a.npz", "sha256": sha256_file(folder / "a.npz")}
    (folder / "manifest.json").write_text(json.dumps({"seasons": {"2026": entry}}))
    record = {"panel_manifest_sha256": sha256_file(folder / "manifest.json")}
    ext.verify_panel(tmp_path, record)
    (folder / "a.npz").write_text("b")
    with pytest.raises(ext.ExtensionError, match="a.npz differs"):
        ext.verify_panel(tmp_path, record)


def test_the_new_draft_class_loads_only_for_the_live_season(tmp_path: Path) -> None:
    path = write(tmp_path / ext.COPIES["draft"], "SELECT 9 person_id, 2027 season, 1 overall_pick")

    class Module:
        @staticmethod
        def _load_auxiliary_priors(data_root: Path, last_season: int) -> Any:
            return {}, {5: (2026, 3)}

    ext._extend_draft(Module, tmp_path, sha256_file(path))
    ext._extend_draft(Module, tmp_path, sha256_file(path))  # registering twice changes nothing
    assert Module._load_auxiliary_priors(tmp_path, ext.YEAR - 1)[1] == {5: (2026, 3)}
    assert Module._load_auxiliary_priors(tmp_path, ext.YEAR)[1] == {5: (2026, 3), 9: (2027, 1)}


# --- ratings ----------------------------------------------------------------


def test_join_links_reviewed_files_and_keeps_new_ones(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    for folder, names in ((old, ("2025", "2026")), (new, ("2026",))):
        folder.mkdir()
        entries = {n: {"file": f"{n}.npz", "sha256": folder.name} for n in names}
        for n in names:
            (folder / f"{n}.npz").write_text(folder.name)
        (folder / "manifest.json").write_text(json.dumps({"seasons": entries}))
    ratings._join(old, new, "seasons")
    seasons = json.loads((new / "manifest.json").read_text())["seasons"]
    assert {k: v["sha256"] for k, v in seasons.items()} == {"2025": "old", "2026": "new"}
    assert (new / "2025.npz").read_text() == "old"
    assert (new / "2026.npz").read_text() == "new"


# --- audit ------------------------------------------------------------------


def test_shape_refuses_a_value_that_is_not_finite(tmp_path: Path) -> None:
    good = write(tmp_path / "a.parquet", "SELECT 1.5::DOUBLE v, NULL::INT w UNION ALL SELECT 2, 1")
    bad = write(tmp_path / "b.parquet", "SELECT 'nan'::DOUBLE v")
    with duckdb.connect() as db:
        types, empty = audit._shape(db, good)
        assert types == {"v": "DOUBLE", "w": "INTEGER"} and empty == {"v": 0.0, "w": 0.5}
        with pytest.raises(ext.ExtensionError, match="NaN"):
            audit._shape(db, bad)


def extension(root: Path, days: int, points: float = 1.0) -> Path:
    """A tiny extension with one game a day; ``points`` is what every table says about them."""
    root.mkdir()
    rows = (
        f"SELECT 'g' || d AS game_id, 1 AS stream_revision, 't' AS team_id, 'p' AS player_id, "
        "d AS seq, d AS possession_seq, d AS stint_seq, d AS effective_at, "
        "d AS row_sha256, "
        f"{points}::DOUBLE AS v FROM range(1, {days + 1}) t(d)"
    )
    for name in audit.TABLES:
        write(audit.path(root / "data", name), rows)
    write(root / "data" / ext.CONTEXT / "game_context.parquet", rows)
    write(root / "data" / ext.ROSTER / "roster_events.parquet", f"{rows} WHERE d = 1")
    start = date(2026, 11, 1)
    ids, ones = np.array([f"g{d}" for d in range(1, days + 1)]), np.full(days, points)
    (root / ext.PANEL_CACHE).mkdir()
    np.savez(
        root / ext.PANEL_CACHE / f"{ext.LABEL}.npz",
        game_id=ids, known_ord=start.toordinal() + np.arange(1, days + 1), y_pp100=ones,
        y_luck_pp100=ones, seg_offense=np.arange(days), seg_possession=np.arange(days),
    )  # fmt: skip
    (root / "684").mkdir()
    with (root / audit.RATINGS).open("w") as handle:
        handle.write("player_id,origin_date,season_start_year,net\n")
        for d in range(1, days + 1):
            handle.write(f"5,{start + timedelta(days=d)},{ext.YEAR},{points}\n")
    through = (start + timedelta(days=days)).isoformat()
    (root / "extension.json").write_text(json.dumps({"through": through}))
    return root


def problems(tests: list[dict[str, Any]], **changed: Any) -> list[str]:
    record = {
        "tables": {}, "possession_checks": {"ok": 0}, "context": {"released_differences": {}},
        "later_games_change_nothing": tests,
    }  # fmt: skip
    return audit.failures(record | changed)


def test_later_games_may_not_change_earlier_rows(tmp_path: Path) -> None:
    full = extension(tmp_path / "full", 5)
    same = audit.later_games_change_nothing(full, extension(tmp_path / "early", 3))
    assert problems([same]) == [] and "y_luck_pp100" in same["panel"]["columns_checked"]
    moved = audit.later_games_change_nothing(full, extension(tmp_path / "moved", 3, 2.0))
    found = {f.split(":")[0] for f in problems([moved])}
    assert found == same.keys() - {"cut"}
    with pytest.raises(ext.ExtensionError, match="stops earlier"):
        audit.later_games_change_nothing(full, full)


def test_a_game_readable_only_later_fails_the_audit(tmp_path: Path) -> None:
    full, early = extension(tmp_path / "full", 5), extension(tmp_path / "early", 3)
    file = early / ext.PANEL_CACHE / f"{ext.LABEL}.npz"
    with np.load(file) as held:
        shorter = {k: held[k][1:] for k in held.files}
    np.savez(file, **(shorter | {"seg_possession": np.arange(2)}))
    assert problems([audit.later_games_change_nothing(full, early)]) == [
        "panel: a later game changed an earlier row"
    ]


def test_an_audit_without_a_leakage_test_or_with_an_empty_column_fails() -> None:
    good = {"ratings": {"rows": 1, "rows_that_differ": 0}}
    assert problems([]) == ["no earlier extension with ratings was compared"]
    entry = {"columns_missing": [], "types_changed": [], "empty_columns": ["fga"]}
    assert "emptier" in problems([good], tables={"player_game": entry})[0]
    assert problems([good], possession_checks={}) == ["possession accounting"]


# --- market lines -----------------------------------------------------------


def test_market_coverage_counts_games_without_showing_prices(tmp_path: Path) -> None:
    query = " UNION ALL ".join(
        f"SELECT '{g}' game_id, '{p}' provider_id, "
        + ", ".join(
            f"{v} {phase}_{f}"
            for phase in ("open", "close")
            for f, v in zip(market.FIELDS, values, strict=True)
        )
        for g, p, values in (
            ("a", "100", ("-3.5", "220.5", "-160", "140")),
            ("b", "100", ("2.0", "'nan'::DOUBLE", "-120", "100")),
            ("a", "58", ("-4", "221", "-170", "150")),
        )
    )
    write(tmp_path / "betting_lines.parquet", query)
    receipt = {"sha256": sha256_file(tmp_path / "betting_lines.parquet")}
    (tmp_path / "capture.json").write_text(json.dumps(receipt))
    held = market.lines(tmp_path)
    assert held["a"]["close"]["spread"] == -3.5
    found = market.coverage(held, {"a", "b", "c"})
    assert (found["games"], found["with_a_line"], found["counts"]["close_total"]) == (3, 2, 1)
    assert (found["closing_favourite_agrees"], found["closing_favourite_disagrees"]) == (1, 1)
    (tmp_path / "capture.json").write_text(json.dumps({"sha256": "0"}))
    with pytest.raises(ValueError, match="changed"):
        market.lines(tmp_path)


# --- the committed record ---------------------------------------------------


def test_the_committed_record_is_complete_and_clean() -> None:
    record = json.loads(RECORD.read_text())
    assert record["audit"]["failures"] == []
    assert record["extension"]["through"] == record["audit"]["through"]
    pins = [*record["extension"]["files"].values(), record["ratings"]["ratings_sha256"]]
    assert len(pins) > 40 and all(len(p) == 64 for p in pins)
    needed = {*ext.COPIES.values(), f"{ext.MATCHUPS}/{ext.YEAR}.parquet"}
    assert needed <= record["extension"]["files"].keys()
    assert all(len(r["sha256"]) == 64 for r in record["extension"]["capture"].values())
    assert "prices" not in json.dumps(record["market_lines"]).lower()


_CLEAN = {
    "later_games_change_nothing": [{"ratings": {}}],
    "possession_checks": {"ok": 0},
    "context": {"released_differences": {}},
}


def _nights(file: Path, absent: int, holes: int = 0) -> None:
    """A long season of ten rows a night. The newest ``absent`` nights have none."""
    with duckdb.connect() as db:
        db.execute(f"""COPY (
            SELECT DATE '2026-10-20' + n::INT AS game_date, n >= {100 - absent} AS gone,
                CASE WHEN gone OR (n = 0 AND i < {holes}) THEN 'missing' ELSE 'observed' END
                    AS status,
                CASE WHEN status = 'observed' THEN 1.0::DOUBLE END AS rating_pp
            FROM range(100) a(n), range(10) b(i)) TO '{file}' (FORMAT parquet)""")


@pytest.mark.parametrize(("absent", "stops"), [(0, False), (1, False), (2, False), (3, True)])
def test_only_two_nights_of_matchups_may_be_late(tmp_path: Path, absent: int, stops: bool) -> None:
    file = tmp_path / "matchups.parquet"
    _nights(file, absent)
    with duckdb.connect() as db:
        late = ext.unpublished(db, audit._read(file))
        assert len(late) == absent and audit._shape(db, file, late)[1]["rating_pp"] == 0.0
    entry = {"columns_missing": [], "types_changed": [], "empty_columns": []}
    entry["nights_not_yet_published"] = late
    said = " ".join(audit.failures({**_CLEAN, "tables": {"matchups": entry}}))
    assert ("nothing for the last 3 nights" in said) is stops  # though 3% is below the 5% limit


def test_holes_in_published_nights_still_count(tmp_path: Path) -> None:
    file = tmp_path / "matchups.parquet"
    _nights(file, 2, holes=8)
    with duckdb.connect() as db:
        late = ext.unpublished(db, audit._read(file))
        assert audit._shape(db, file, late)[1]["rating_pp"] == pytest.approx(8 / 980)
        _nights(file, 100)
        with pytest.raises(ext.ExtensionError, match="nothing for any published night"):
            audit._shape(db, file, ext.unpublished(db, audit._read(file)))


@pytest.mark.parametrize(("absent", "excused"), [(1, 10), (2, 20), (3, 10)])
def test_the_watchdog_hears_of_a_longer_outage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, absent: int, excused: int
) -> None:
    def build(db: duckdb.DuckDBPyConnection, *_: object, **__: object) -> None:
        _nights(tmp_path / "m.parquet", absent)
        db.execute(
            "CREATE TEMP TABLE defender_game AS SELECT *, '1' AS game_id, 1 AS player_id "
            f"FROM '{tmp_path / 'm.parquet'}'"
        )

    monkeypatch.setattr(ext.defensive_tracking_v2, "build", build)
    monkeypatch.setattr(ext, "_place", lambda *_: tmp_path / "out.parquet")
    monkeypatch.setattr(ext.luck, "_box_paths", lambda *_: (tmp_path, tmp_path))
    found = ext._matchups(tmp_path, tmp_path, date(2027, 6, 1))
    assert found["missing"] == absent * 10
    assert found["not_yet_published"] == {"missing": excused}
