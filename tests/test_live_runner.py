"""The 2026-27 nightly runner (#865). Small made-up inputs; the full replay is run by hand."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest
from test_live_prune import make as season_day

from bil.data import live_reports, live_slate
from bil.data import season_extension as extension
from bil.data.availability_report import PlayerStatus, Report, TeamSubmission
from bil.data.pilot_sources import sha256_file
from bil.data.season_extension import ExtensionError
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_live_season as live
from bil.live import export, prune, run, steps

DAY = date(2026, 12, 21)
CLOCK = datetime(2026, 12, 21, 23, 0, tzinfo=UTC)
GAMES = {(DAY, "AAA@BBB"): ("0022600001", "1", "2")}
TEAMS = {"Aces": "1", "Bears": "2"}


def submission(team: str, players: Any = (), status: str = "reported", issues: Any = ()) -> TeamSubmission:  # noqa: E501  # fmt: skip
    listed = tuple(PlayerStatus(n, s, 0, 0.0, r) for n, s, r in players)
    return TeamSubmission(DAY, "AAA@BBB", team, status, listed, tuple(issues))


def report(*teams: TeamSubmission) -> Report:
    return Report("0" * 64, CLOCK + timedelta(minutes=5), CLOCK, teams)


# --- injury reports --------------------------------------------------------------


def test_names_match_across_order_accents_and_punctuation() -> None:
    assert live_reports.key("Dončić, Luka") == live_reports.key("Luka Doncic")
    assert live_reports.key("Brown Jr., Mikel") == live_reports.key("Mikel Brown Jr.")
    assert live_reports.key("Fox, De'Aaron") == live_reports.key("De’Aaron Fox".replace("’", "'"))
    assert live_reports.key("Smith, John") != live_reports.key("Smith, Jon")


def test_two_players_with_one_name_are_left_unmatched() -> None:
    found = live_reports._unique([("1", "A B", 7), ("1", "A B", 8), ("2", "A B", 9)])
    assert found == {("2", "a b"): 9}


def test_report_rows_keep_the_eastern_clock_and_every_player() -> None:
    made, missing = live_reports.rows(
        report(
            submission("Aces", [("Doe, Jo", "out", "G League - Two- Way"), ("Roe, Al", "available", "-")]),  # noqa: E501
            submission("Bears", status="not_submitted"),
        ), GAMES, TEAMS, {("1", "doe jo"): 5}, 2027,
    )  # fmt: skip
    table = [dict(zip(live_reports.COLUMNS, r, strict=True)) for r in made]
    assert table[0]["report_datetime"] == datetime(2026, 12, 21, 18, 0)
    assert (table[0]["person_id"], table[0]["current_status"]) == (5, "Out")
    assert table[0]["reason"] == "G League - Two-Way"
    assert (table[1]["person_id"], table[1]["match_method"]) == (None, None)
    assert table[2]["reason"] == live_reports.NOT_SUBMITTED
    assert missing == ["Roe, Al"]


def test_a_broken_team_report_is_refused_but_loose_reason_text_is_not() -> None:
    good = submission("Aces", [("Doe, Jo", "out", "")], issues=["unattributed_reason_row"])
    assert len(live_reports.rows(report(good), GAMES, TEAMS, {}, 2027)[0]) == 1
    bad = submission("Aces", [("Doe, Jo", "out", "")], issues=["invalid_player_status"])
    with pytest.raises(live_reports.ReportError, match="invalid_player_status"):
        live_reports.rows(report(bad), GAMES, TEAMS, {}, 2027)
    with pytest.raises(live_reports.ReportError, match="does not play"):
        live_reports.rows(report(submission("Cats")), GAMES, {**TEAMS, "Cats": "3"}, {}, 2027)


def test_only_verified_captures_made_by_now_are_used(tmp_path: Path) -> None:
    def capture(name: str, at: str, quality: str = "verified") -> None:
        folder = tmp_path / "2026-12-21" / name
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(json.dumps({
            "quality": quality, "availability_basis": "capture_bound", "available_at": at,
        }))  # fmt: skip

    capture("1800", "2026-12-21T23:05:00+00:00")
    capture("1900", "2026-12-22T00:05:00+00:00")
    capture("1700", "2026-12-21T22:05:00+00:00", "failed")
    now = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)
    assert [p.name for p in live_reports.captures(tmp_path, DAY, now)] == ["1800"]


# --- slate -------------------------------------------------------------------------


def write_capture(folder: Path, scores: str = "100, 90", logs: int = 2) -> Path:
    folder.mkdir()
    with duckdb.connect() as db:
        for name, query in {
            "schedule": f"SELECT '0022600001' AS game_id, DATE '2026-12-20' AS game_date, "
            f"1 AS home_team_id, 2 AS away_team_id, * FROM (VALUES ({scores})) t(home_pts, away_pts) "  # noqa: E501
            "UNION ALL SELECT '0022600002', DATE '2026-12-21', 1, 2, NULL, NULL",
            "schedule_crosswalk": "SELECT '1' AS nba_home_team_id, 11 AS home_espn_team_id, "
            "'2' AS nba_away_team_id, 12 AS away_espn_team_id",
            "espn_schedule": "SELECT 900 AS game_id, 11 AS home_id, 12 AS away_id, "
            "DATE '2026-12-21' AS game_date, false AS neutral_site, "
            "TIMESTAMPTZ '2026-12-22 00:30:00+00' AS game_date_time",
            "team_logs": f"SELECT '0022600001' AS game_id, i AS team_id FROM range({logs}) t(i)",
            "player_logs": "SELECT '0022600001' AS game_id, i AS player_id FROM range(16) t(i)",
            "pbp": "SELECT '0022600001' AS game_id",
        }.items():
            db.execute(f"COPY ({query}) TO '{folder / name}.parquet' (FORMAT parquet)")
    return folder


def test_schedule_matches_both_teams_and_gives_the_utc_tip(tmp_path: Path) -> None:
    capture = write_capture(tmp_path / "c")
    (game,) = live_slate.scheduled(capture, DAY)
    assert (game.game_id, game.home, game.away, game.espn_id) == ("0022600002", "1", "2", "900")
    assert game.tip == "2026-12-22T00:30:00+00:00"
    with pytest.raises(ExtensionError, match="no single ESPN match"):
        live_slate.scheduled(capture, DAY - timedelta(1))
    assert live_slate.scheduled(capture, DAY + timedelta(1)) == []


@pytest.mark.parametrize("repeated", [False, True])
def test_a_finished_game_missing_from_the_list_of_espn_numbers_is_matched_on_teams(tmp_path: Path, repeated: bool) -> None:  # noqa: E501  # fmt: skip
    capture, crosswalk = write_capture(tmp_path / "c"), tmp_path / "x.parquet"
    rows = "SELECT '1' AS nba_home_team_id, 11 AS home_espn_team_id, '2' AS nba_away_team_id, " \
           "12 AS away_espn_team_id, '0022600001' AS nba_game_id, '899' AS espn_game_id, " \
           "'both' AS match_method, 1.0 AS match_confidence UNION ALL " \
           "SELECT NULL, 11, NULL, 12, NULL, '900', 'espn_only', NULL"  # fmt: skip
    duckdb.execute(f"COPY ({rows}) TO '{crosswalk}' (FORMAT parquet)")
    if repeated:  # two ESPN games on one day leave no single match
        games = capture / "espn_schedule.parquet"
        twice = (
            f"SELECT * FROM '{games}' UNION ALL SELECT * REPLACE (901 AS game_id) FROM '{games}'"
        )
        duckdb.execute(f"CREATE OR REPLACE TABLE twice AS {twice}")
        duckdb.execute(f"COPY twice TO '{games}' (FORMAT parquet)")
    before = crosswalk.read_bytes()
    assert extension.fill_crosswalk(crosswalk, capture, DAY - timedelta(1)) == []  # not played yet
    added = extension.fill_crosswalk(crosswalk, capture, DAY)
    assert added == ([] if repeated else ["0022600002"])
    assert (crosswalk.read_bytes() == before) is repeated
    if not repeated:
        found = duckdb.sql(f"SELECT * FROM '{crosswalk}' WHERE espn_game_id = '900'").fetchall()
        assert found == [("1", 11, "2", 12, "0022600002", "900", "both", 1.0)]
        assert extension.fill_crosswalk(crosswalk, capture, DAY) == []


@pytest.mark.parametrize("kind", ["004", "005", "006", "001"])
def test_playoff_play_in_and_cup_games_are_matched_too(tmp_path: Path, kind: str) -> None:
    capture, crosswalk = write_capture(tmp_path / "c"), tmp_path / "x.parquet"
    games = capture / "schedule.parquet"
    duckdb.execute(
        f"CREATE OR REPLACE TABLE renamed AS SELECT * REPLACE "
        f"('{kind}' || substr(game_id, 4) AS game_id) FROM '{games}'"
    )
    duckdb.execute(f"COPY renamed TO '{games}' (FORMAT parquet)")
    rows = (
        "SELECT '1' AS nba_home_team_id, 11 AS home_espn_team_id, '2' AS nba_away_team_id, "
        "12 AS away_espn_team_id, '0022600001' AS nba_game_id, '899' AS espn_game_id, "
        "'both' AS match_method, 1.0 AS match_confidence UNION ALL "
        "SELECT NULL, 11, NULL, 12, NULL, '900', 'espn_only', NULL"
    )
    duckdb.execute(f"COPY ({rows}) TO '{crosswalk}' (FORMAT parquet)")
    added = extension.fill_crosswalk(crosswalk, capture, DAY)
    assert added == ([] if kind == "001" else [f"{kind}2600002"])


def test_an_unfinished_source_is_named_by_table(tmp_path: Path) -> None:
    yesterday = DAY - timedelta(1)
    assert steps.missing_games(write_capture(tmp_path / "a"), yesterday) == {}
    late = write_capture(tmp_path / "b", scores="NULL, NULL", logs=1)
    assert steps.missing_games(late, yesterday) == {
        "schedule": ["0022600001"], "team_logs": ["0022600001"],
    }  # fmt: skip


def small_panel(root: Path) -> dict[str, np.ndarray[Any, Any]]:
    """Two games on two days: 3 and 2 possessions, one of them with two line-ups."""
    folder = root / extension.PANEL_CACHE
    folder.mkdir(parents=True)
    first = DAY.toordinal() - 2
    arrays = {
        "year": np.array(2026), "known_ord": np.array([first] * 3 + [first + 1] * 2),
        "game_code": np.array([1, 1, 1, 2, 2]), "game_id": np.array(["0000000001"] * 3 + ["0000000002"] * 2),  # noqa: E501
        "regular": np.ones(5, dtype=bool), "stable": np.array([1, 1, 0, 1, 0], dtype=bool),
        "y_pp100": np.arange(5.0), "seg_possession": np.array([0, 1, 2, 3, 3, 4]),
        "seg_share": np.array([1, 1, 1, 0.5, 0.5, 1]), "seg_offense": np.arange(30).reshape(6, 5),
    }  # fmt: skip
    np.savez(folder / "2026-27.npz", **arrays)  # type: ignore[arg-type]
    entry = {"file": "2026-27.npz", "sha256": sha256_file(folder / "2026-27.npz")}
    (folder / "manifest.json").write_text(json.dumps({"seasons": {"2026": entry}}))
    (root / "extension.json").write_text(json.dumps({
        "slate": {"games": [{"game_id": "0022600002"}]},
        "panel_manifest_sha256": sha256_file(folder / "manifest.json"),
    }))  # fmt: skip
    return arrays


@pytest.mark.parametrize(("other", "copied"), [(False, [3, 4]), (True, [0, 1, 2])])
def test_the_rating_panel_adds_one_copied_game_on_the_day(tmp_path: Path, other: bool, copied: list[int]) -> None:  # noqa: E501  # fmt: skip
    old = small_panel(tmp_path)
    made = live_slate.rating_panel(tmp_path, DAY, other=other)
    entry = json.loads((made / "manifest.json").read_text())["seasons"]["2026"]
    assert entry["sha256"] == sha256_file(made / "2026-27.npz")
    assert entry["possessions"] == 5 + len(copied)
    with np.load(made / "2026-27.npz") as new:
        for name in ("known_ord", "y_pp100", "seg_possession", "seg_offense"):
            assert np.array_equal(new[name][: len(old[name])], old[name])
        assert set(new["known_ord"][5:]) == {DAY.toordinal()}
        assert set(new["game_code"][5:]) == {22600002} and set(new["game_id"][5:]) == {"0022600002"}
        assert new["y_pp100"][5:].tolist() == [float(i) for i in copied]
        held = new["seg_possession"][6:]
        assert set(held - 5) == set(range(len(copied)))
        assert np.array_equal(
            new["seg_offense"][6:], old["seg_offense"][np.isin(old["seg_possession"], copied)]
        )  # noqa: E501


def test_the_rating_panel_refuses_a_day_already_played(tmp_path: Path) -> None:
    small_panel(tmp_path)
    with pytest.raises(ExtensionError, match="already covers"):
        live_slate.rating_panel(tmp_path, DAY - timedelta(1))


# --- running steps --------------------------------------------------------------------


def fake_python(folder: Path, body: str) -> str:
    """Stands in for ``python -m bil.live.steps STEP ...``; the step is argument 3."""
    script, path = folder / "fake.py", folder / "fake"
    script.write_text(f"import sys, time, pathlib\nstep = sys.argv[3]\n{body}\n")
    path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    path.chmod(0o755)
    return str(path)


def test_steps_run_after_what_they_need(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    order = tmp_path / "order"
    monkeypatch.setattr(sys, "executable", fake_python(tmp_path, f"open({str(order)!r}, 'a').write(step + ' ')"))  # noqa: E501  # fmt: skip
    made = run.run_steps({"c": ("a", "b"), "a": (), "b": ("a",)}, tmp_path / "f", [])
    assert order.read_text().split() == ["a", "b", "c"]
    assert set(made.timings) == {"a", "b", "c"}


def test_a_failure_stops_the_others_and_everything_after(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    body = f"""
if step == "slow":
    time.sleep(3); pathlib.Path({str(tmp_path / "slow")!r}).touch()
if step == "after": pathlib.Path({str(tmp_path / "after")!r}).touch()
if step == "bad": print("broken input"); sys.exit(1)"""
    monkeypatch.setattr(sys, "executable", fake_python(tmp_path, body))
    with pytest.raises(run.RunError, match="bad failed.*broken input"):
        run.run_steps({"slow": (), "bad": (), "after": ("bad",)}, tmp_path / "f", [])
    assert not (tmp_path / "slow").exists() and not (tmp_path / "after").exists()


def test_late_sources_wait_and_empty_days_finish(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    codes = f"sys.exit({steps.NOT_READY} if step == 'late' else {steps.NO_GAMES})"
    monkeypatch.setattr(sys, "executable", fake_python(tmp_path, codes))
    with pytest.raises(run.Waiting):
        run.run_steps({"late": ()}, tmp_path / "a", [])
    assert run.run_steps({"off": (), "next": ("off",)}, tmp_path / "b", []).no_games


def test_every_graph_ends_in_an_export_of_known_steps() -> None:
    for graph in (run.NIGHTLY, run.REFRESH):
        assert list(graph)[-1] == "export"
        assert set(graph) <= {*steps.STEPS, *run.PROGRAM}
        assert all(set(needs) <= set(graph) for needs in graph.values())


def test_one_run_at_a_time(tmp_path: Path) -> None:
    with run.only_one(tmp_path), pytest.raises(run.Busy), run.only_one(tmp_path):
        pass


# --- what is due --------------------------------------------------------------------------


def settings(root: Path) -> Any:
    return SimpleNamespace(
        output=root / "out", reports=root / "reports", model="joint", witness=False
    )


def night(root: Path, day: date = DAY, no_games: bool = False, now: str = "2026-12-21T17:00:00+00:00") -> Path:  # noqa: E501  # fmt: skip
    folder = root / "out/runs" / day.isoformat() / "nightly-1"
    (folder / "season").mkdir(parents=True)
    (folder / "done.json").write_text(json.dumps({"no_games": no_games, "export": None}))
    (folder / "run.json").write_text(json.dumps({"now": now, "capture": None}))
    (folder / "season/extension.json").write_text(
        json.dumps({"slate": {"games": [{"tip": "2026-12-22T00:00:00+00:00"}]}})
    )
    return folder


def stored_report(root: Path, at: str) -> None:
    folder = root / "reports/2026-12-21" / at.replace(":", "")
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({
        "quality": "verified", "availability_basis": "capture_bound", "available_at": at,
    }))  # fmt: skip


def test_due_builds_once_then_follows_new_reports_until_the_last_tip(tmp_path: Path) -> None:
    c = settings(tmp_path)
    at = datetime(2026, 12, 21, 23, 10, tzinfo=UTC)
    assert run.due(c, DAY, at) == "nightly"
    early = datetime(2026, 12, 21, 12, 38, tzinfo=UTC)
    assert run.due(c, DAY, early) is None  # 7:38 in New York
    assert run.due(c, DAY, early + timedelta(minutes=30)) == "nightly"
    night(tmp_path)
    assert run.due(c, DAY, at) is None  # no report since the build
    stored_report(tmp_path, "2026-12-21T23:05:00+00:00")
    assert run.due(c, DAY, at) == "refresh"
    assert run.due(c, DAY, at + timedelta(hours=1)) is None  # every game has started


def test_nothing_is_due_on_a_day_without_games(tmp_path: Path) -> None:
    night(tmp_path, no_games=True)
    stored_report(tmp_path, "2026-12-21T23:05:00+00:00")
    assert run.due(settings(tmp_path), DAY, CLOCK + timedelta(minutes=10)) is None


def report_files(root: Path, tips: dict[str, str]) -> tuple[Path, Path, Path]:
    """A season folder, a download and one stored capture for two games on the day."""
    season, capture, store = root / "season", root / "capture", root / "store"
    target = season / "data" / extension.COPIES["injury_report"]
    target.parent.mkdir(parents=True)
    capture.mkdir()
    (season / "extension.json").write_text(json.dumps({
        "files": {}, "slate": {"games": [{"game_id": g, "tip": t} for g, t in tips.items()]},
    }))  # fmt: skip
    old = [
        (2027, datetime(2026, 12, 21, 9), DAY, None, m, *m.split("@"), n, "Doe, Jo", "Questionable",
         "", None, None, g, int(t), p, "exact")
        for g, m, n, t, p in (("0022600001", "AAA@BBB", "Aces", "1", 5),
                              ("0022600001", "AAA@BBB", "Bears", "2", 6),
                              ("0022600002", "CCC@DDD", "Cats", "3", 7),
                              ("0022600002", "CCC@DDD", "Dogs", "4", 8))
    ]  # fmt: skip
    kinds = ("INT TIMESTAMP DATE VARCHAR VARCHAR VARCHAR VARCHAR VARCHAR VARCHAR VARCHAR VARCHAR "
             "VARCHAR VARCHAR VARCHAR BIGINT BIGINT VARCHAR").split()  # fmt: skip
    with duckdb.connect() as db:
        fields = ", ".join(f"{c} {k}" for c, k in zip(live_reports.COLUMNS, kinds, strict=True))
        db.execute(f"CREATE TABLE r ({fields})")
        db.executemany(f"INSERT INTO r VALUES ({','.join('?' * 17)})", old)
        db.execute(f"COPY r TO '{capture}/injury_report.parquet' (FORMAT parquet)")
        db.execute(
            "COPY (SELECT * FROM (VALUES ('0022600001', DATE '2026-12-21', 1, 2), "
            "('0022600002', DATE '2026-12-21', 3, 4)) "
            "t(game_id, game_date, away_team_id, home_team_id)) "
            f"TO '{capture}/schedule.parquet' (FORMAT parquet)"
        )
        db.execute(
            "COPY (SELECT 1 AS team_id, 'Jo Doe' AS player, 5 AS player_id) "
            f"TO '{capture}/rosters.parquet' (FORMAT parquet)"
        )
    stored_report(root, "2026-12-21T23:05:00+00:00")
    (root / "reports").rename(store)
    return season, capture, store


def test_a_report_retrieved_after_a_games_cutoff_is_kept_from_that_game_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    """Printed at 23:00, retrieved at 23:05. The first game closed at 23:00, the second is open."""
    tips = {"0022600001": "2026-12-21T23:30:00+00:00", "0022600002": "2026-12-22T00:30:00+00:00"}
    season, capture, store = report_files(tmp_path, tips)
    fresh = report(*(
        TeamSubmission(DAY, m, n, "reported", (PlayerStatus("Doe, Jo", "out", 0, 0.0, "-"),), ())
        for m, n in (("AAA@BBB", "Aces"), ("AAA@BBB", "Bears"), ("CCC@DDD", "Cats"), ("CCC@DDD", "Dogs"))  # noqa: E501
    ))  # fmt: skip
    monkeypatch.setattr(live_reports.reports, "load_snapshot", lambda folder: fresh)
    late = datetime(2026, 12, 22, 4, 0, tzinfo=UTC)
    made = live_reports.update(season, capture, store, DAY, late)
    target = season / "data" / extension.COPIES["injury_report"]
    with duckdb.connect() as db:
        seen = db.execute(
            "SELECT DISTINCT game_id FROM read_parquet(?) WHERE current_status = 'Out'",
            [str(target)],
        ).fetchall()
    assert seen == [("0022600002",)]
    assert list(made["too_late_for"].values()) == [["0022600001"]]
    assert made["rows_added"] == 2


# --- what a run keeps, and when a refresh may use a night ----------------------------------------


def test_a_run_keeps_the_transactions_page_and_reports_it_used(tmp_path: Path) -> None:
    store, inputs = tmp_path / "store", tmp_path / "inputs"
    for name, seen in (("a", "2026-12-20T16:00:00+00:00"), ("b", "2026-12-21T21:30:00+00:00")):
        (store / "objects").mkdir(parents=True, exist_ok=True)
        (store / f"objects/{name}.json").write_text(name)
        folder = store / "captures/pregame" / seen
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text(json.dumps({"entries": [{
            "key": "nba_player_movement", "ok": True, "observed_utc": seen,
            "object_relpath": f"objects/{name}.json",
            "sha256": sha256_file(store / f"objects/{name}.json"),
        }]}))  # fmt: skip
    now = datetime(2026, 12, 21, 17, tzinfo=UTC)
    path, seen_at = steps.newest_movement(store, now, inputs)
    assert path == inputs / "objects/a.json" and path.read_text() == "a"
    shutil.rmtree(store)
    again = steps.newest_movement(inputs, now, tmp_path / "again")
    assert (again[0].read_text(), again[1]) == ("a", seen_at)

    stored_report(tmp_path, "2026-12-21T16:05:00+00:00")
    stored_report(tmp_path, "2026-12-21T18:05:00+00:00")
    kept = steps.keep_reports(tmp_path / "reports", inputs / "reports", DAY, now)
    assert len(live_reports.captures(kept, DAY, now + timedelta(hours=5))) == 1


@pytest.fixture
def sealed_night(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(weekly, "source_tree", lambda: "tree")
    monkeypatch.setattr(steps.sdv_live, "ASSETS", {"injury_report": "", "rosters": ""})
    return seal(tmp_path / "nightly-1")


def seal(night: Path, stale: bool = False) -> Path:
    """A finished night with every link from ``done.json`` down to its download."""
    receipts = {}
    for name in ("steps", "capture", "export", "season"):
        (night / name).mkdir(parents=True)
    held = {}
    for name in ("injury_report", "rosters"):
        (night / f"capture/{name}.parquet").write_text(name)
        held[name] = {"sha256": sha256_file(night / f"capture/{name}.parquet")}
    (night / "capture/capture.json").write_text(json.dumps(held))
    checks = {
        "capture_sha256": sha256_file(night / "capture/capture.json"),
        "movement": {"observed": "2026-12-20T02:00:00+00:00", "stale_accepted": stale},
    }
    for step in ("season", "ratings", "prepare", "impact"):
        (night / f"{step}.out").write_text(step)
        path = night / f"steps/{step}.json"
        path.write_text(json.dumps({
            "source_tree": "tree", "checks": checks,
            "files": {f"{step}.out": sha256_file(night / f"{step}.out")},
        }))  # fmt: skip
        receipts[step] = sha256_file(path)
    (night / "export/manifest.json").write_text(json.dumps({"steps": receipts}))
    (night / "done.json").write_text(json.dumps({"export": {
        "folder": str(night / "export"),
        "manifest_sha256": sha256_file(night / "export/manifest.json"),
    }}))  # fmt: skip
    return night


def test_a_refresh_accepts_an_untouched_night_only_when_finished(sealed_night: Path) -> None:
    assert set(steps.verified(sealed_night)) == {"season", "ratings", "prepare", "impact"}
    (sealed_night / "done.json").unlink()
    with pytest.raises(ValueError, match="did not finish"):
        steps.verified(sealed_night)


@pytest.mark.parametrize(
    "changed",
    ["impact.out", "capture/injury_report.parquet", "capture/rosters.parquet",
     "capture/capture.json", "steps/season.json", "export/manifest.json"],
)  # fmt: skip
def test_a_refresh_refuses_any_changed_link(sealed_night: Path, changed: str) -> None:
    path = sealed_night / changed
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match="changed after"):
        steps.verified(sealed_night)


def test_a_refresh_refuses_a_night_made_by_other_code(sealed_night: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    monkeypatch.setattr(weekly, "source_tree", lambda: "newer")
    with pytest.raises(ValueError, match="other code"):
        steps.verified(sealed_night)


def test_a_refresh_stops_when_the_transactions_page_has_grown_too_old(sealed_night: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    """31 hours old at the nightly build, 41 at the refresh, unless the night allowed it."""
    monkeypatch.setattr(live_reports, "update", lambda *_: {"made": True})
    c = SimpleNamespace(reports=tmp_path / "none")

    def refresh(name: str, hour: int, night: Path = sealed_night) -> dict[str, Any]:
        (tmp_path / name).mkdir()
        at = datetime(2026, 12, 21, hour, tzinfo=UTC)
        a = SimpleNamespace(folder=tmp_path / name, nightly=night, day=DAY, now=at)
        return steps.reports(c, a)  # type: ignore[arg-type]

    assert refresh("a", 9)["made"]
    with pytest.raises(ValueError, match="last captured 2026-12-20T02"):
        refresh("b", 19)
    (sealed_night / "run.json").write_text(json.dumps({"accept_stale_movements": True}))
    with pytest.raises(ValueError, match="last captured"):
        refresh("c", 19)  # only a night built with permission has it, not an edited one
    assert refresh("d", 19, seal(tmp_path / "nightly-2", stale=True))["made"]


# --- exports --------------------------------------------------------------------------------


def published(root: Path, name: str, as_of: str) -> tuple[Path, dict[str, Any]]:
    folder = root / "exports" / name
    folder.mkdir(parents=True)
    files = export.save(folder, {"games": [{"game_id": "1", "margin": 1.5}]})
    manifest = {"files": files, "as_of": as_of, "day": "2026-12-21"}
    (folder / "manifest.json").write_text(json.dumps(manifest))
    return folder, manifest


def test_changed_or_extra_export_files_are_refused(tmp_path: Path) -> None:
    folder, _ = published(tmp_path, "a", "2026-12-21T20:00:00+00:00")
    export.verify(folder)
    (folder / "extra.json").write_text("{}")
    with pytest.raises(export.ExportError, match="exactly the listed files"):
        export.verify(folder)
    (folder / "extra.json").unlink()
    (folder / "games.json").write_text("[]")
    with pytest.raises(export.ExportError, match="changed after"):
        export.verify(folder)


def test_latest_never_moves_back(tmp_path: Path) -> None:
    new, old = (published(tmp_path, n, f"2026-12-21T{h}:00:00+00:00")[0] for n, h in (("b", 21), ("a", 20)))  # noqa: E501  # fmt: skip
    assert export.point(tmp_path, new, sha256_file(new / "manifest.json"))
    assert not export.point(tmp_path, old, sha256_file(old / "manifest.json"))
    assert json.loads((tmp_path / "latest.json").read_text())["folder"] == "exports/b"
    found = run.last_export(tmp_path)
    assert found is not None and found["day"] == "2026-12-21"


def test_same_rows_give_the_same_files(tmp_path: Path) -> None:
    a, b = (published(tmp_path, n, "2026-12-21T20:00:00+00:00")[0] for n in "ab")
    assert run.differences(a, b) == []


def day_forecast(margin: float = 4.0, total: float = 230.0) -> dict[str, Any]:
    wide = np.linspace(-20, 20, 7)[None]
    return {
        "games": [{"id": 22600002, "home": "1", "away": "2", "neutral": False}],
        "pace": np.array([100.0]), "total": np.array([total]), "blowout": np.array([0.2]),
        "quantiles": {k: v + wide for k, v in
                      (("margin", margin), ("total", total), ("home", 117.0), ("away", 113.0))},
    }  # fmt: skip


def slate_record() -> dict[str, Any]:
    return {
        "day": "2026-12-21",
        "games": [{"game_id": "0022600002", "tip": "2026-12-22T00:00:00+00:00"}],
    }  # noqa: E501


def export_games(day: dict[str, Any], margin: float, chance: float, now: datetime) -> list[dict[str, Any]]:  # noqa: E501  # fmt: skip
    made = {"joint": {"22600002": [margin, chance]}, "v10": {"22600002": [3.0, 0.6]}}
    return export.games(day, slate_record(), {"1": "AAA", "2": "BBB"}, made, "joint", {}, now)


def test_game_rows_add_up_and_say_when_they_were_made() -> None:
    (row,) = export_games(day_forecast(), 4.0, 0.64, datetime(2026, 12, 21, 23, 40, tzinfo=UTC))
    assert row["home_points"] - row["away_points"] == pytest.approx(row["margin"])
    assert row["home_points"] + row["away_points"] == pytest.approx(row["total"])
    assert (row["cutoff_passed"], row["reports_current"]) == (True, False)
    assert (row["home_report_in"], row["report_published_utc"]) == (False, None)
    assert row["shadow_v10_margin"] == 3.0


@pytest.mark.parametrize(
    ("margin", "chance", "total"),
    [(60.0, 0.9, 230.0), (4.0, 1.0, 230.0), (4.0, 0.6, 20.0), (float("nan"), 0.6, 230.0)],
)
def test_impossible_forecasts_stop_the_export(margin: float, chance: float, total: float) -> None:
    with pytest.raises(export.ExportError):
        export_games(day_forecast(total=total), margin, chance, CLOCK)


def test_a_missing_game_stops_the_export() -> None:
    day = day_forecast()
    day["games"][0]["id"] = 22600009
    with pytest.raises(export.ExportError, match="exactly the day's games"):
        export_games(day, 4.0, 0.6, CLOCK)


def test_every_rostered_player_is_listed_even_without_a_rating(tmp_path: Path) -> None:
    with duckdb.connect() as db:
        db.execute(
            "COPY (SELECT * FROM (VALUES (1, 'A', 10), (2, 'B', 10), (3, 'C', 10), (3, 'C', 20)) "
            f"t(player_id, player, team_id)) TO '{tmp_path}/rosters.parquet' (FORMAT parquet)"
        )
        db.execute(
            "COPY (SELECT DATE '2026-12-21' - n::INT AS before_games_on, p AS player_id, "
            "1.0 + n AS offense, 2.0 AS defense, 3.0 + n AS net, 0.5 AS offense_sd, "
            "0.5 AS defense_sd, 0.7 AS net_sd FROM range(2) d(n), (VALUES (1), (3), (9)) q(p)) "
            f"TO '{tmp_path}/ratings.parquet' (FORMAT parquet)"
        )
    made = export.ratings(tmp_path / "ratings.parquet", tmp_path, DAY)
    assert [(r["player_id"], r["team_id"], r["rated"], r["offense"]) for r in made] == [
        (1, 10, True, 1.0), (2, 10, False, None), (3, None, True, 1.0),
    ]  # fmt: skip


def test_game_credit_is_named_as_hindsight(tmp_path: Path) -> None:
    from bil.live import postgame_step

    parts = ("total", "offence", "defence", *postgame_step.COMPONENTS)
    row = {f"postgame_{w}_{n}": 0.123456 for w in ("points", "wpa") for n in parts}
    rows = [{"player_id": p, "game_id": "0022600001", **row} for p in (9, 5)]
    postgame_step.save(rows, tmp_path / "a.parquet")
    made = export.game_credit(tmp_path / "a.parquet", {5: "A B"})
    assert [(r["player_id"], r["player"]) for r in made] == [(5, "A B"), (9, None)]
    assert made[0]["postgame_wpa_offense"] == 0.12346 and len(made[0]) == 9
    assert all(k.startswith("postgame_") for k in list(made[0])[3:])
    postgame_step.save([], tmp_path / "b.parquet")
    assert export.game_credit(tmp_path / "b.parquet", {}) == []


def test_a_column_keeps_its_type_when_every_value_is_missing() -> None:
    made = export._table([{"game_id": "1", "report_status": None}])
    assert str(made.schema.field("report_status").type) == "string"
    with pytest.raises(export.ExportError, match="margin is empty"):
        export._table([{"game_id": "1", "margin": None}])


# --- health ------------------------------------------------------------------------------------


def test_status_reports_a_missing_build_and_a_missing_export(tmp_path: Path) -> None:
    found, _ = run.problems(settings(tmp_path), CLOCK)
    assert found == ["today's nightly build has not finished", "nothing has been published"]


# --- repeated failures and outside timestamps --------------------------------------------------


def test_tick_gives_up_after_three_failures_and_status_says_so(tmp_path: Path) -> None:
    c = settings(tmp_path)
    at = datetime(2026, 12, 21, 23, 10, tzinfo=UTC)
    for i in range(run.TRIES):
        assert run.due(c, DAY, at) == "nightly"
        folder = c.output / "runs" / DAY.isoformat() / f"nightly-{i}"
        folder.mkdir(parents=True)
        (folder / "failed.json").write_text("{}")
    assert run.due(c, DAY, at) is None
    assert any("no longer starts it" in p for p in run.problems(c, at)[0])


def test_the_afternoon_build_comes_whatever_failed_in_the_morning(tmp_path: Path) -> None:
    c = settings(tmp_path)
    morning, afternoon = (datetime(2026, 12, 21, h, 8, tzinfo=UTC) for h in (15, 19))
    for i in range(run.TRIES):
        folder = c.output / "runs" / DAY.isoformat() / f"nightly-{i}"
        (folder / "capture").mkdir(parents=True)
        (folder / "capture/capture.json").write_text("{}")
        (folder / "run.json").write_text(json.dumps({"now": morning.isoformat()}))
    assert run.due(c, DAY, morning) is None
    assert any("waits until 14:00" in p for p in run.problems(c, morning)[0])
    assert run.due(c, DAY, afternoon) == "nightly"
    assert run.problems(c, afternoon)[0] == [run.UNFINISHED, "nothing has been published"]


@pytest.mark.parametrize("error", [run.RunError("broken"), run.Waiting("late")])
def test_only_real_failures_are_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:  # noqa: E501  # fmt: skip
    def stop(*_: Any) -> None:
        raise error

    monkeypatch.setattr(run, "run_steps", stop)
    monkeypatch.setattr(run, "private_output", lambda folder: None)
    (tmp_path / "config.json").write_text("{}")
    morning = CLOCK - timedelta(hours=8)
    with pytest.raises(type(error)):
        run.nightly(settings(tmp_path), tmp_path / "config.json", DAY, morning, {})
    waited = isinstance(error, run.Waiting)
    # Before 14:00 New York time a try that broke during the download is free. Later it counts, and
    # so does one that broke further on.
    assert run.failures(tmp_path / "out", DAY, morning) == 0
    with pytest.raises(type(error)):
        run.nightly(settings(tmp_path), tmp_path / "config.json", DAY, CLOCK, {})
    assert run.failures(tmp_path / "out", DAY, morning) == (0 if waited else 1)
    for folder in (tmp_path / "out/runs" / DAY.isoformat()).iterdir():
        (folder / "capture").mkdir()  # the download was whole, so something else broke
        (folder / "capture/capture.json").write_text("{}")
    assert run.failures(tmp_path / "out", DAY, morning) == (0 if waited else 2)
    assert run.failures(tmp_path / "out", DAY, CLOCK) == (0 if waited else 1)  # the later one


def test_only_the_manifest_is_sent_for_an_outside_timestamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    folder, _ = published(tmp_path, "a", "2026-12-21T20:00:00+00:00")
    asked, cut = [], [True]

    def sign(directory: Path, manifest: Path) -> tuple[datetime, str, list[Any]]:
        asked.append(manifest)
        (directory / "manifest.tsq").write_bytes(b"question")
        (directory / "manifest.tsr").write_bytes(b"signed")
        if cut.pop():
            raise KeyboardInterrupt  # stopped after the answer, before it was checked
        return CLOCK, "freetsa", []

    monkeypatch.setattr(run.rfc3161_receipts, "timestamp_with_fallback", sign)
    with pytest.raises(KeyboardInterrupt):
        run.witness(folder)
    assert not (folder / "manifest.tsr").exists()
    cut.append(False)
    assert run.witness(folder) == f"freetsa {CLOCK.isoformat()}"
    assert asked == [folder / "manifest.json"] * 2
    assert (folder / "manifest.tsr").read_bytes() == b"signed"
    export.verify(folder)  # the receipt beside the files does not break the check


def test_only_an_intact_state_from_the_same_code_is_continued(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    monkeypatch.setattr(weekly, "source_tree", lambda: "tree")
    assert steps.saved_filter(tmp_path) is None
    live.save(tmp_path / "filter.pkl", "state")
    (tmp_path / "steps").mkdir()

    def receipt(tree: str, digest: str) -> None:
        record = {"source_tree": tree, "files": {"filter.pkl": digest}}
        (tmp_path / "steps/prepare.json").write_text(json.dumps(record))

    digest = sha256_file(tmp_path / "filter.pkl")
    receipt("tree", digest)
    assert steps.saved_filter(tmp_path) == "state"
    receipt("tree", "0" * 64)
    assert steps.saved_filter(tmp_path) is None
    receipt("older", digest)
    assert steps.saved_filter(tmp_path) is None


# --- health while nothing runs -------------------------------------------------------------------


def served(root: Path, now: datetime, published: list[str | None], movement: str) -> Any:
    """A finished night whose export has one game per report time, all at 23:30 UTC."""
    c = settings(root)
    folder = night(root)
    games = [{
        "game_id": str(i), "tip_utc": "2026-12-21T23:30:00+00:00", "home_report_in": p is not None,
        "away_report_in": p is not None, "report_published_utc": p,
    } for i, p in enumerate(published)]  # fmt: skip
    target = c.output / "exports/a"
    target.mkdir(parents=True)
    manifest = {
        "files": export.save(target, {"games": games}), "as_of": now.isoformat(),
        "day": "2026-12-21", "kind": "nightly", "data_through": "2026-12-20", "model": "joint",
        "reports": {"latest_report": "2026-12-21T18:00:00-05:00"},
    }  # fmt: skip
    (target / "manifest.json").write_text(json.dumps(manifest))
    (folder / "steps").mkdir()
    (folder / "capture").mkdir()
    (folder / "capture/capture.json").write_text("{}")
    (folder / "done.json").write_text(json.dumps({"no_games": False, "export": {
        "folder": str(target), "manifest_sha256": sha256_file(target / "manifest.json"),
    }}))  # fmt: skip
    (folder / "steps/season.json").write_text(
        json.dumps({"checks": {"movement": {"observed": movement}}})
    )
    run.serve(c.output, folder)
    return c


def alerts(c: Any) -> list[str]:
    path = c.output / "alerts.jsonl"
    return (
        [json.loads(x)["message"] for x in path.read_text().splitlines()] if path.exists() else []
    )


def test_a_fresh_report_for_one_game_does_not_hide_an_old_one_for_another(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 23, 10, tzinfo=UTC)
    times = ["2026-12-21T23:00:00+00:00", "2026-12-21T20:00:00+00:00", None]
    c = served(tmp_path, now, times, "2026-12-21T16:00:00+00:00")
    found, _ = run.problems(c, now)
    assert found == [
        "starts within an hour, a team's injury report is missing: ['2']",
        "starts within an hour, the injury report is old: ['1']",
    ]


def test_tick_alerts_once_per_problem_even_when_nothing_is_due(tmp_path: Path, capsys: Any) -> None:
    now = datetime(2026, 12, 21, 23, 10, tzinfo=UTC)
    c = served(tmp_path, now, ["2026-12-21T23:00:00+00:00"], "2026-12-18T16:00:00+00:00")
    assert run.due(c, DAY, now) is None
    assert run.watch(c, now) and run.watch(c, now + timedelta(minutes=5))
    assert alerts(c) == ["the transactions page was last captured 2026-12-18T16:00:00+00:00"]


def test_a_late_source_is_not_an_alert_before_its_time(tmp_path: Path, capsys: Any) -> None:
    c = served(tmp_path, CLOCK, ["2026-12-21T23:00:00+00:00"], "2026-12-21T16:00:00+00:00")
    shutil.rmtree(c.output / "runs")
    assert not run.watch(c, datetime(2026, 12, 21, 16, tzinfo=UTC))
    assert run.watch(c, datetime(2026, 12, 21, 20, tzinfo=UTC))
    assert alerts(c) == [run.UNFINISHED]


def test_a_build_cut_off_by_a_crash_counts_but_waiting_does_not(tmp_path: Path) -> None:
    for name, file in (
        ("nightly-1", None),
        ("nightly-2", "waiting.json"),
        ("nightly-3", "failed.json"),
    ):  # noqa: E501
        folder = tmp_path / "runs" / DAY.isoformat() / name
        folder.mkdir(parents=True)
        if file:
            (folder / file).write_text("{}")
    assert run.failures(tmp_path, DAY, CLOCK) == 2


@pytest.mark.parametrize("record", [None, "", '{"now": null}'])
def test_mornings_cut_off_at_once_leave_the_fallback_its_tries(tmp_path: Path, record: str | None) -> None:  # noqa: E501  # fmt: skip
    for stamp in ("130800", "133800", "140800"):  # 8:08, 8:38 and 9:08 in New York
        folder = tmp_path / f"runs/{DAY}/nightly-20261221T{stamp}Z"
        folder.mkdir(parents=True)
        if record is not None:
            (folder / "run.json").write_text(record)
    assert run.failures(tmp_path, DAY, datetime(2026, 12, 21, 19, 8, tzinfo=UTC)) == 0
    (tmp_path / f"runs/{DAY}/nightly-20261221T190800Z").mkdir()  # 14:08
    assert run.failures(tmp_path, DAY, datetime(2026, 12, 21, 19, 38, tzinfo=UTC)) == 1


# --- replay ------------------------------------------------------------------------------------


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("pruned", [False, True])
def test_a_replay_needs_only_what_the_run_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh: bool, pruned: bool) -> None:  # noqa: E501  # fmt: skip
    """The sources, the settings file and the night before are gone by then."""
    real = steps.Config.load

    def fake(graph: Any, folder: Path, arguments: list[str]) -> run.Result:
        given = dict(zip(arguments[::2], arguments[1::2], strict=False))
        config.write_text(json.dumps({**raw, "model": "v10"}))  # an edit while the run goes on
        c = real(Path(given["--config"]))
        steps.copy(Path(given["--capture"]), folder / "capture")
        now = datetime.fromisoformat(given["--now"])
        kept = steps.keep_reports(c.reports, folder / "inputs/reports", DAY, now)
        used = [p.name for p in live_reports.captures(kept, DAY, now)]
        target = c.output / f"exports/2026-12-21/{folder.name[8:]}-nightly"
        target.mkdir(parents=True)
        (folder / "season/684").mkdir(parents=True)
        (folder / "filter.pkl").write_text("large")
        files = export.save(target, {"games": [{
            "used": len(used), "capture": (folder / "capture/x").read_text(), "model": c.model,
        }]})  # fmt: skip
        (folder / "steps").mkdir()
        (folder / "steps/season.json").write_text('{"checks": {}, "files": {}}')
        manifest = {"files": files, "as_of": given["--now"], "day": "2026-12-21",
                    "config_sha256": sha256_file(folder / "config.json"),
                    "steps": {"season": sha256_file(folder / "steps/season.json")}}  # fmt: skip
        (target / "manifest.json").write_text(json.dumps(manifest))
        (folder / "steps/export.json").write_text(json.dumps({"checks": {
            "folder": str(target), "manifest_sha256": sha256_file(target / "manifest.json"),
        }}))  # fmt: skip
        seen.append("--previous" in arguments)
        return run.Result()

    seen: list[bool] = []
    monkeypatch.setattr(run, "run_steps", fake)
    monkeypatch.setattr(run, "private_output", lambda folder: None)
    raw = {k: str(tmp_path / k) for k in steps.Config.__dataclass_fields__}
    raw |= {"sealed": {k: str(tmp_path / k) for k in live.SEALED}, "model": "joint",
            "shadows": ["v10"], "totals": "full", "witness": False}  # fmt: skip
    config = tmp_path / "config.json"
    config.write_text(json.dumps(raw))
    (tmp_path / "download").mkdir()
    (tmp_path / "download/x").write_text("tables")
    (tmp_path / "before").mkdir()
    stored_report(tmp_path, "2026-12-21T22:05:00+00:00")
    made = run.start(real(config), config, DAY, CLOCK, "nightly", {
        "capture": str(tmp_path / "download"), "previous": str(tmp_path / "before"),
    })  # fmt: skip
    folder = Path(json.loads((made / "steps/export.json").read_text())["checks"]["folder"])
    games = json.loads((folder / "games.json").read_text())
    assert games[0]["model"] == "joint"  # as it was when the run started
    if pruned:  # both nights; the one before only in part
        season_day(tmp_path / "output", date(2026, 12, 22))
        prune.prune(tmp_path / "output", 1)
        assert not (made / "season").exists() and not (made / "filter.pkl").exists()
        (tmp_path / "pruned.json").write_text("{}")
    elif not fresh:
        shutil.rmtree(tmp_path / "before")
    stored_report(tmp_path, "2026-12-21T22:35:00+00:00")
    shutil.rmtree(tmp_path / "download")
    config.unlink()
    result = run.replay(made, tmp_path / "again", fresh)
    assert result["files_that_differ"] == []
    assert seen == [True, False]
    receipt = made / "steps/season.json"
    for text in ('{"checks": {}}', None):  # edited, then gone
        receipt.write_text(text) if text else receipt.unlink()
        with pytest.raises(run.RunError, match="season receipt of .* changed"):
            run.replay(made, tmp_path / "damaged")
    (made / "config.json").write_text(json.dumps({**raw, "model": "v10"}))
    with pytest.raises(run.RunError, match="settings of .* changed"):
        run.replay(made, tmp_path / "third")


# --- recovery ------------------------------------------------------------------------------------


def test_an_interrupted_publication_is_finished_later(tmp_path: Path) -> None:
    c = served(tmp_path, CLOCK, ["2026-12-21T23:00:00+00:00"], "2026-12-21T16:00:00+00:00")
    pointer = (c.output / "latest.json").read_text()
    (c.output / "latest.json").unlink()
    last = run.newest(c.output, DAY)
    assert last is not None
    run.serve(c.output, last)
    assert (c.output / "latest.json").read_text() == pointer


def test_the_next_tick_reports_a_changed_manifest_instead_of_accepting_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # noqa: E501  # fmt: skip
    c = served(tmp_path, CLOCK, ["2026-12-21T23:00:00+00:00"], "2026-12-21T16:00:00+00:00")
    pointer = (c.output / "latest.json").read_text()
    path = c.output / "exports/a/manifest.json"
    path.write_text(path.read_text().replace('"joint"', '"v10"'))
    monkeypatch.setattr(run.Config, "load", lambda path: c)
    command = ["tick", "--config", str(tmp_path / "c.json"), "--now", CLOCK.isoformat()]
    assert run.main(command) == 1
    assert run.main(command) == 1
    assert (c.output / "latest.json").read_text() == pointer
    assert alerts(c) == ["the manifest of a changed after it was published",
                         "latest.json does not match its export"]  # fmt: skip


def test_a_failed_tick_still_checks_what_is_published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # noqa: E501  # fmt: skip
    now = datetime(2026, 12, 21, 23, 10, tzinfo=UTC)
    c = served(tmp_path, now, ["2026-12-21T20:00:00+00:00"], "2026-12-21T16:00:00+00:00")

    def fail(*_: Any) -> None:
        raise run.RunError("broken")

    monkeypatch.setattr(run.Config, "load", lambda path: c)
    monkeypatch.setattr(run, "due", fail)
    assert run.main(["tick", "--config", str(tmp_path / "c.json"), "--now", now.isoformat()]) == 1
    assert alerts(c) == ["tick for 2026-12-21: broken",
                         "starts within an hour, the injury report is old: ['0']"]  # fmt: skip


@pytest.mark.parametrize(
    "record", ["", '{"no_games": false, "exp', "null", '{"no_games": false, "export": {}}']
)
def test_a_half_written_finish_is_not_served_and_does_not_block_a_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any, record: str) -> None:  # noqa: E501  # fmt: skip
    c = served(tmp_path, CLOCK, ["2026-12-21T23:00:00+00:00"], "2026-12-21T16:00:00+00:00")
    pointer = (c.output / "latest.json").read_text()
    folder = c.output / "runs" / DAY.isoformat() / "nightly-1"
    (folder / "done.json").write_text(record)
    assert (
        run.newest(c.output, DAY) is None and run.last_night(c.output, DAY + timedelta(1)) is None
    )
    assert run.failures(c.output, DAY, CLOCK - timedelta(hours=8)) == 1

    def build(*_: Any) -> Path:
        made = c.output / "runs" / DAY.isoformat() / "nightly-2"
        made.mkdir()
        (made / "done.json").write_text(json.dumps({"no_games": True, "export": None}))
        return made

    monkeypatch.setattr(run.Config, "load", lambda path: c)
    monkeypatch.setattr(run, "nightly", build)
    c.witness = False
    command = ["nightly", "--config", str(tmp_path / "c.json"), "--now", CLOCK.isoformat()]
    assert run.main(command) == 0
    assert (c.output / "latest.json").read_text() == pointer


def finished_today(c: Any, name: str, hour: int, **more: Any) -> Path:
    """A finished run of the real today with its export."""
    today = datetime.now(run.ET).date().isoformat()
    folder, target = c.output / "runs" / today / f"nightly-{name}", c.output / "exports" / name
    folder.mkdir(parents=True)
    target.mkdir(parents=True)
    at = f"{today}T{hour:02d}:00:00+00:00"
    manifest = {"files": export.save(target, {"games": [{"game_id": "1"}]}), "as_of": at,
                "day": today, "clock_given": False, **more}  # fmt: skip
    (target / "manifest.json").write_text(json.dumps(manifest))
    (folder / "run.json").write_text(json.dumps({"now": at}))
    (folder / "done.json").write_text(json.dumps({"no_games": False, "export": {
        "folder": str(target), "manifest_sha256": sha256_file(target / "manifest.json"),
    }}))  # fmt: skip
    run.serve(c.output, folder)
    return folder


@pytest.fixture
def real_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Stand-ins for the signing services and the site."""
    c = settings(tmp_path)
    c.witness = True
    monkeypatch.setattr(run.Config, "load", lambda path: c)
    monkeypatch.setattr(run, "watch", lambda c, now, more: more)
    asked: list[str] = []
    working = {"sign": True, "site": True}

    def witness(directory: Path) -> str:
        asked.append(f"sign {directory.name}")
        if not working["sign"]:
            raise OSError("no network")
        (directory / "manifest.tsr").write_bytes(b"signed")
        return "freetsa now"

    def verify(receipt: Path, manifest: Path) -> None:
        if receipt.read_bytes() != b"signed":
            raise run.rfc3161_receipts.ReceiptError("junk")

    def build(root: Path) -> None:
        folder = root / json.loads((root / "latest.json").read_text())["folder"]
        asked.append(f"site {folder.name}")
        if not working["site"]:
            raise run.RunError("broken page")
        receipt = folder / "manifest.tsr"
        (root / "site/one").mkdir(parents=True, exist_ok=True)
        (root / "site/one/edition.json").write_text(json.dumps({
            "manifest_sha256": sha256_file(folder / "manifest.json"),
            "receipt_sha256": sha256_file(receipt) if receipt.exists() else None,
        }))  # fmt: skip
        (root / "site/latest.json").write_text('{"folder": "one"}')

    monkeypatch.setattr(run, "witness", witness)
    monkeypatch.setattr(run.rfc3161_receipts, "verify_receipt", verify)
    monkeypatch.setattr(run, "build_site", build)
    return SimpleNamespace(
        c=c, asked=asked, working=working, tick=["tick", "--config", str(tmp_path / "c.json")]
    )


def test_the_newest_export_is_signed_and_shown_until_both_worked(real_day: Any) -> None:
    c, asked, working = real_day.c, real_day.asked, real_day.working
    finished_today(c, "a", 1)
    working.update(sign=False, site=False)
    assert run.show(c) == [] and asked == []  # no library for a site
    (c.output / "library").mkdir()
    assert run.sign(c, False) == (None, ["no outside timestamp for a"])
    assert run.show(c) == ["the site was not rebuilt for a"]
    working["site"] = True
    assert run.show(c) == []
    working["sign"] = True
    asked.clear()
    assert run.sign(c, False) == ("freetsa now", []) and run.show(c) == []
    assert asked == ["sign a", "site a"]  # the site is built again for the signature
    asked.clear()
    assert run.sign(c, False) == (None, []) and run.show(c) == [] and asked == []
    (c.output / "exports/a/manifest.tsr").write_bytes(b"")
    assert run.sign(c, False)[1] and asked == []  # a damaged signature is reported
    said = (c.output / "live.log").read_text()
    assert "signed a: freetsa now" in said and said.count("the site shows a") == 2
    assert "no network" in said and "broken page" in said and "junk" in said


def test_nothing_is_signed_when_a_clock_was_set_by_hand(real_day: Any, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # noqa: E501  # fmt: skip
    monkeypatch.setattr(run, "due", lambda *_: None)
    finished_today(real_day.c, "a", 1)
    finished_today(real_day.c, "b", 2, clock_given=True)
    yesterday = real_day.c.output / "runs/2026-12-21"
    shutil.copytree(finished_today(real_day.c, "c", 3), yesterday / "nightly-c")
    shutil.rmtree(
        real_day.c.output / "runs" / datetime.now(run.ET).date().isoformat() / "nightly-c"
    )
    run.main([*real_day.tick, "--now", datetime.now(UTC).isoformat()])
    run.main([*real_day.tick, "--day", datetime.now(run.ET).date().isoformat()])
    assert real_day.asked == []
    run.main(real_day.tick)
    assert real_day.asked == ["sign a"]


def test_a_missing_signature_is_asked_for_before_and_after_the_next_run(real_day: Any, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # noqa: E501  # fmt: skip
    """The services fail, a new export replaces the unsigned one, and both are signed later."""
    asked, wanted = real_day.asked, ["refresh"]
    finished_today(real_day.c, "a", 1)

    def refresh(*_: Any) -> Path:
        asked.append("refresh")
        return finished_today(real_day.c, "b", 2)

    monkeypatch.setattr(run, "due", lambda *_: wanted.pop() if wanted else None)
    monkeypatch.setattr(run, "refresh", refresh)
    real_day.working["sign"] = False
    assert run.main(real_day.tick) == ["no outside timestamp for b"]
    assert asked == ["sign a", "refresh", "sign b"]
    real_day.working["sign"] = True
    asked.clear()
    assert run.main(real_day.tick) == [] and asked == ["sign b", "sign a"]


@pytest.mark.parametrize(("night_by_hand", "now_by_hand"), [(True, False), (False, True), (False, False)])  # noqa: E501  # fmt: skip
def test_a_refresh_of_a_night_with_a_set_clock_counts_as_such(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, night_by_hand: bool, now_by_hand: bool) -> None:  # noqa: E501  # fmt: skip
    path = night(tmp_path) / "run.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "clock_given": night_by_hand}))
    monkeypatch.setattr(run, "start", lambda *a: a[-1])
    made: Any = run.refresh(settings(tmp_path), tmp_path / "c.json", DAY, CLOCK, now_by_hand)
    assert made["clock_given"] is (night_by_hand or now_by_hand)


def test_a_repeated_failure_alerts_once_and_a_busy_tick_only_leaves_a_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # noqa: E501  # fmt: skip
    c = served(tmp_path, CLOCK, ["2026-12-21T23:00:00+00:00"], "2026-12-21T16:00:00+00:00")

    def fail(*_: Any) -> None:
        raise run.RunError("broken")

    monkeypatch.setattr(run.Config, "load", lambda path: c)
    monkeypatch.setattr(run, "due", fail)
    command = ["tick", "--config", str(tmp_path / "c.json"), "--now", CLOCK.isoformat()]
    assert run.main(command) == run.main(command) == 1
    assert alerts(c).count("tick for 2026-12-21: broken") == 1
    before = alerts(c), (c.output / "health.json").read_bytes()
    with run.only_one(c.output):
        assert run.main(command) == 0
    assert (alerts(c), (c.output / "health.json").read_bytes()) == before
    said = (c.output / "live.log").read_text()
    assert said.count("  tick for 2026-12-21: broken") == 2 and "skipped: another run" in said


def test_a_first_day_without_games_is_not_a_problem(tmp_path: Path) -> None:
    night(tmp_path, no_games=True)
    assert run.problems(settings(tmp_path), CLOCK)[0] == []


def test_low_disk_space_is_a_problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = served(tmp_path, CLOCK, ["2026-12-21T23:00:00+00:00"], "2026-12-21T16:00:00+00:00")
    before = run.problems(c, CLOCK)[0]
    monkeypatch.setattr(run.shutil, "disk_usage", lambda _: SimpleNamespace(free=10e9))
    assert [p for p in run.problems(c, CLOCK)[0] if p not in before] == [
        "less than 40 GB of disk space is free"
    ]


def test_the_newest_run_is_found_across_time_zones(tmp_path: Path) -> None:
    for name, now in (("nightly-1", "2026-12-21T23:30:00+00:00"), ("refresh-2", "2026-12-21T19:00:00-05:00")):  # noqa: E501  # fmt: skip
        folder = tmp_path / "runs" / DAY.isoformat() / name
        folder.mkdir(parents=True)
        (folder / "done.json").write_text(json.dumps({"no_games": False, "export": None}))
        (folder / "run.json").write_text(json.dumps({"now": now}))
    last = run.newest(tmp_path, DAY)
    assert last is not None and last.name == "refresh-2"
