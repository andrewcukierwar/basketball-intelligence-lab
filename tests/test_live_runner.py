"""The 2026-27 nightly runner (#865). Small made-up inputs; the full replay is run by hand."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data import live_reports, live_slate
from bil.data import season_extension as extension
from bil.data.availability_report import PlayerStatus, Report, TeamSubmission
from bil.data.pilot_sources import sha256_file
from bil.data.season_extension import ExtensionError
from bil.evaluation import bil_joint_run as batch
from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_strength as st
from bil.evaluation.sub13_baseline import Forecast
from bil.live import export, joint, run, steps
from bil.models import bil_xrapm_pure as model
from bil.models import sub13_v4 as v4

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
        assert set(graph) <= set(steps.STEPS)
        assert all(set(needs) <= set(graph) for needs in graph.values())


def test_one_run_at_a_time(tmp_path: Path) -> None:
    with run.only_one(tmp_path), pytest.raises(run.Waiting), run.only_one(tmp_path):
        pass


# --- what is due --------------------------------------------------------------------------


def settings(root: Path) -> Any:
    return SimpleNamespace(output=root / "out", reports=root / "reports", model="joint")


def night(root: Path, day: date = DAY, no_games: bool = False, now: str = "2026-12-21T17:00:00+00:00") -> Path:  # noqa: E501  # fmt: skip
    folder = root / "out/runs" / day.isoformat() / "nightly-1"
    (folder / "season").mkdir(parents=True)
    (folder / "done.json").write_text(json.dumps({"no_games": no_games}))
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
    early = datetime(2026, 12, 21, 13, 38, tzinfo=UTC)
    assert run.due(c, DAY, early) is None  # 8:38 in New York
    night(tmp_path)
    assert run.due(c, DAY, at) is None  # no report since the build
    stored_report(tmp_path, "2026-12-21T23:05:00+00:00")
    assert run.due(c, DAY, at) == "refresh"
    assert run.due(c, DAY, at + timedelta(hours=1)) is None  # every game has started


def test_nothing_is_due_on_a_day_without_games(tmp_path: Path) -> None:
    night(tmp_path, no_games=True)
    stored_report(tmp_path, "2026-12-21T23:05:00+00:00")
    assert run.due(settings(tmp_path), DAY, CLOCK + timedelta(minutes=10)) is None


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
    new, old = (published(tmp_path, n, f"2026-12-21T{h}:00:00+00:00") for n, h in (("b", 21), ("a", 20)))  # noqa: E501  # fmt: skip
    assert export.point(tmp_path, *new)
    assert not export.point(tmp_path, *old)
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
    assert (row["cutoff_passed"], row["made_before_tip"]) == (True, True)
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


# --- health ------------------------------------------------------------------------------------


def test_status_reports_a_missing_build_and_a_missing_export(tmp_path: Path) -> None:
    found, _ = run.problems(settings(tmp_path), CLOCK)
    assert found == ["today's nightly build has not finished", "nothing has been published"]


# --- the live split of BIL-Joint against its batch build ------------------------------------------


@pytest.fixture
def joint_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Two games on two days with real side ratings and stand-ins for the slow data steps."""
    home, away = str(model.FIRST_TEAM_ID), str(model.FIRST_TEAM_ID + 1)
    random = np.random.default_rng(865)
    first = DAY.toordinal()
    snapshots = {
        first + i: model.Snapshot(
            first + i, first + i - 1, np.array([1, 2, 3, 4]), *random.normal(size=(2, 4)),
            *random.normal(size=(2, model.TEAMS)), np.full((4, 3), 0.5),
        )
        for i in (0, 1)
    }  # fmt: skip

    def shared(played: float) -> Any:
        minutes = {(g, t): {p: played, p + 1: 48.0 - played}
                   for g in (10, 11) for t, p in ((home, 1), (away, 3))}  # fmt: skip
        return SimpleNamespace(minutes=minutes)

    def capture(s: Any, data: Path, ratings: Path, panel: Path, got: dict[str, Any]) -> Any:
        got["xpts_by_yr"] = {y: {(1, 1): 1.0} for y in v4.AUDITED_SHOT_SHA256}
        weeks = tuple(st.Week(2026, first + i, (10 + i,), np.arange(4), ()) for i in (0, 1))
        sides = {g: (home, away) for g in (10, 11)}
        return None, st.Inputs(np.arange(4), (home, away), (), (), (), weeks, dict(s.minutes), sides, {})  # noqa: E501  # fmt: skip

    def head(s: Any, arms: Any, weights: Any, sides: Any) -> dict[int, Forecast]:
        assert set(weights) == {weekly.KALMAN}
        return {g: Forecast(arms[weekly.KALMAN][g] + sum(sides[g]) / 7, 0.5) for g in sides}

    def every_arm(s: Any, arms: Any, xrapm: Any, kalman: Any) -> dict[str, Any]:
        own = {weekly.KALMAN: model.side_features(kalman)[0]}
        return {k: head(s, own, {weekly.KALMAN: 1.0}, kalman) for k in ("kalman", "xrapm4_kalman")}

    monkeypatch.setattr(weekly, "refuse_outside_ratings", lambda data: None)
    monkeypatch.setattr(daily, "capture", capture)
    monkeypatch.setattr(daily, "solve_season", lambda days, year: None)
    monkeypatch.setattr(weekly, "xrapm_games", lambda days, solved: ({}, {}))
    monkeypatch.setattr(weekly, "forecast", head)
    monkeypatch.setattr(weekly, "arm_forecasts", every_arm)
    monkeypatch.setattr(batch, "rate", lambda *_: snapshots)
    monkeypatch.setattr(joint, "rate", lambda *_: (snapshots, None, None))
    monkeypatch.setattr(live, "adjusted", lambda s, made, spreads: {
        g: Forecast(f.margin + sum(spreads[DAY].values()), f.probability) for g, f in made.items()
    })  # fmt: skip
    return SimpleNamespace(shared=shared, snapshots=snapshots, paths=(tmp_path,) * 3)


def test_a_refresh_equals_a_batch_build_on_the_new_minutes(tmp_path: Path, joint_world: SimpleNamespace) -> None:  # noqa: E501  # fmt: skip
    night_time, evening = joint_world.shared(30.0), joint_world.shared(12.0)
    ready = joint.prepare(night_time, *joint_world.paths, tmp_path / "ratings.parquet")[0]
    for shared in (night_time, evening):
        whole = batch.build(shared, *joint_world.paths)
        batch.write_ratings(whole.ratings, tmp_path / "again.parquet")
        base = whole.forecasts[batch.CANDIDATE]
        moved = live.adjusted(shared, base, live.net_spreads(tmp_path / "again.parquet"))
        assert joint.refresh(ready, shared) == {"joint": base, "joint_context": moved}
    assert joint.refresh(ready, evening) != joint.refresh(ready, night_time)


def test_a_rating_that_saw_its_own_day_is_refused(tmp_path: Path, joint_world: SimpleNamespace) -> None:  # noqa: E501  # fmt: skip
    day = DAY.toordinal()
    joint_world.snapshots[day] = replace(joint_world.snapshots[day], evidence_day=day)
    with pytest.raises(ValueError, match="its own day"):
        joint.prepare(joint_world.shared(30.0), *joint_world.paths, tmp_path / "ratings.parquet")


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


@pytest.mark.parametrize("error", [run.RunError("broken"), run.Waiting("late")])
def test_only_real_failures_are_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:  # noqa: E501  # fmt: skip
    def stop(*_: Any) -> None:
        raise error

    monkeypatch.setattr(run, "run_steps", stop)
    monkeypatch.setattr(run, "private_output", lambda folder: None)
    with pytest.raises(type(error)):
        run.nightly(settings(tmp_path), tmp_path / "config.json", DAY, CLOCK, {})
    assert run.failures(tmp_path / "out", DAY) == (0 if isinstance(error, run.Waiting) else 1)


def test_only_the_manifest_is_sent_for_an_outside_timestamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    assert run.witness(tmp_path) is None  # a day without games has no export
    folder, _ = published(tmp_path, "a", "2026-12-21T20:00:00+00:00")
    (tmp_path / "steps").mkdir()
    (tmp_path / "steps/export.json").write_text(json.dumps({"checks": {"folder": str(folder)}}))
    asked = []

    def sign(directory: Path, manifest: Path) -> tuple[datetime, str, list[Any]]:
        asked.append((directory, manifest))
        (directory / "manifest.tsr").write_bytes(b"signed")
        return CLOCK, "freetsa", []

    monkeypatch.setattr(run.rfc3161_receipts, "timestamp_with_fallback", sign)
    assert run.witness(tmp_path) == f"freetsa {CLOCK.isoformat()}"
    assert asked == [(folder, folder / "manifest.json")]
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
