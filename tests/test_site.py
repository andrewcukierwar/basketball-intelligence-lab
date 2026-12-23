"""The website's data builder (#873) on a small invented season."""

import json
import math
import pickle
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pytest

from bil.data import sdv_live
from bil.data.pilot_sources import sha256_file
from bil.live import export
from bil.site import build, record, source

TODAY = date(2026, 10, 24)
OPENING = date(2026, 10, 20)
TEAMS = list(range(1610612737, 1610612767))


def final(n: int, day: date, margin: float, season: int = 2026, **more: Any) -> record.Final:
    return record.Final(str(n), season, day, "A", "B", more.get("neutral", False), margin)


PAST = [final(1000 + n, date(2025, 11, 1) + timedelta(days=n), 3.0, 2025) for n in range(4)]


def test_baselines_know_only_the_past() -> None:
    games = [*PAST, *(final(n, OPENING + timedelta(days=n), 5.0) for n in range(5))]
    changed = [*games[:-2], *(final(n, OPENING + timedelta(days=n), -30.0) for n in (3, 4))]
    a, b = record.elo(games, 2026), record.elo(changed, 2026)
    assert [a[str(n)] == b[str(n)] for n in range(5)] == [True, True, True, True, False]
    assert record.home_edge(games, 2026) == record.home_edge(changed, 2026)
    assert record.home_edge(games, 2026)["0"] == (3.0, 1.0)


def test_elo_treats_a_day_as_one_moment() -> None:
    games = [final(1, OPENING, 20.0), final(2, OPENING, 20.0), final(3, TODAY, 1.0)]
    made = record.elo(games, 2026)
    assert made["1"] == made["2"] and made["3"][0] > made["1"][0]
    assert made["1"][0] == pytest.approx(100 / 28)


def test_record_prefers_sealed_forecasts_and_counts_them() -> None:
    games = [*PAST, final(1, OPENING, 6.0), final(2, TODAY, -4.0)]
    made = record.track_record(games, 2026, {"1": (6.0, 0.7), "2": (0.0, 0.5)}, {"2": (-4.0, 0.3)}, 3)  # fmt: skip  # noqa: E501
    assert (made["games"], made["played"], made["sealed"]) == (2, 3, 1)
    assert made["rows"][0]["key"] == "jalen" and made["rows"][0]["rmse"] == 0.0
    assert made["sealed_rows"][0]["log_loss"] == pytest.approx(-math.log(0.7), abs=1e-4)  # noqa: E501
    assert [g["sealed"] for g in made["log"]] == [True, False]
    assert [r["games"] for r in made["running"]] == [1, 2]
    assert sum(b["games"] for b in made["calibration"]) == 2
    with pytest.raises(ValueError, match="without a forecast"):
        record.track_record(games, 2026, {"1": (6.0, 0.7)}, {}, 2)


def _parquet(path: Path, sql: str) -> None:
    duckdb.execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet)")


def _live(root: Path, *, early: bool = False, clock_given: bool = False) -> Path:
    """One finished nightly run and its export, as ``bil.live.run`` leaves them."""
    run = root / "runs/2026-10-24/nightly-20261024T160000Z"
    capture = run / "capture"
    (run / "steps").mkdir(parents=True)
    capture.mkdir()
    for name in sdv_live.ASSETS:
        _parquet(capture / f"{name}.parquet", "SELECT 1 AS nothing")
    teams = ", ".join(f"({i}, {t})" for i, t in enumerate(TEAMS))
    _parquet(
        capture / "schedule.parquet",
        f"""
        SELECT '00226000' || lpad(CAST(i AS VARCHAR), 2, '0') AS game_id, 2027 AS season,
          CAST(DATE '2026-10-20' + CAST(i AS INTEGER) AS VARCHAR) AS game_date,
          t AS home_team_id, 'T' || i AS home_team_abbreviation, 'Team ' || i AS home_team_name,
          CASE WHEN i < 4 THEN 105 END AS home_pts, CASE WHEN i < 4 THEN 100 END AS away_pts
        FROM (VALUES {teams}) v(i, t)""",
    )
    _parquet(capture / "rosters.parquet", "SELECT * FROM (VALUES (7, 'G', 25.0, '6-3', '4'), "
             "(8, 'C', 20.0, '7-0', 'R')) v(player_id, position, age, height, exp)")  # fmt: skip
    _parquet(capture / "player_logs.parquet", "SELECT * FROM (VALUES "
             "(7, '0022600000', '2026-10-20', 30.0), (7, '0022600001', '2026-10-21', 31.0), "
             "(7, '0022600004', '2026-10-24', 40.0), (7, '0012600001', '2026-10-05', 9.0), "
             "(8, '0022600002', '2026-10-22', 5.0)) v(player_id, game_id, game_date, min)")  # fmt: skip
    (capture / "capture.json").write_text(json.dumps(
        {n: {"sha256": sha256_file(capture / f"{n}.parquet")} for n in sdv_live.ASSETS}
    ))  # fmt: skip
    _parquet(
        run / "ratings.parquet",
        """
        SELECT DATE '2026-10-20' + CAST(d AS INTEGER) AS before_games_on, p AS player_id,
          (1.0 + d)::DOUBLE AS offense, 0.5::DOUBLE AS defense,
          (1.5 + d)::DOUBLE AS net, 1.0::DOUBLE AS net_sd
        FROM range(-3, 5) t(d), (VALUES (7), (8)) v(p) WHERE p = 7 OR d >= 3""",
    )
    pool = [SimpleNamespace(game_id=22500001 + n, season=2025, day=date(2025, 11, 1 + n),
                            home_team=str(TEAMS[0]), away_team=str(TEAMS[1]), neutral=False,
                            margin=4.0) for n in range(3)]  # fmt: skip
    pool += [SimpleNamespace(game_id=22600000 + n, season=2026, day=OPENING + timedelta(days=n),
                             home_team=str(TEAMS[n]), away_team=str(TEAMS[n + 1]), neutral=False,
                             margin=5.0 if n < 4 else -99.0) for n in range(5)]  # fmt: skip
    (run / "shared.pkl").write_bytes(pickle.dumps(SimpleNamespace(pool=pool)))
    made = {str(g.game_id): [2.0, 0.6] for g in pool}
    (run / "joint.json").write_text(json.dumps({"joint_context": made}))
    for step, file in (("prepare", "ratings.parquet"), ("shared", "shared.pkl"), ("joint", "joint.json")):  # fmt: skip  # noqa: E501
        (run / f"steps/{step}.json").write_text(
            json.dumps({"files": {file: sha256_file(run / file)}})
        )  # noqa: E501
    (run / "steps/season.json").write_text(json.dumps(
        {"files": {}, "checks": {"capture_sha256": sha256_file(capture / "capture.json")}}
    ))  # fmt: skip
    folder = root / "exports/2026-10-24/20261024T160000Z-nightly"
    folder.mkdir(parents=True)
    rating = {"offense": 5.0, "defense": 0.5, "net": 5.5, "net_sd": 1.0, "rated": True}
    files = export.save(folder, {
        "games": [{"game_id": "0022600003", "margin": 9.0, "home_win_probability": 0.8,
                   "model": "joint_context"}],
        "ratings": [{"player_id": 7, "player": "Vet", "team_id": TEAMS[0], **rating},
                    {"player_id": 8, "player": "Rookie", "team_id": None, **rating},
                    {"player_id": 9, "player": "Unrated", "team_id": TEAMS[0], **rating,
                     "rated": False}],
    })  # fmt: skip
    (folder / "manifest.json").write_text(json.dumps({
        "schema": "1.0", "day": "2026-10-24", "as_of": "2026-10-24T16:00:00+00:00",
        "written_at": "2026-10-24T16:10:00+00:00", "data_through": "2026-10-23",
        "clock_given": clock_given, "label": "Experimental", "model": "joint_context",
        "source_tree": "0123456789", "nightly": run.name, "nightly_steps": None, "files": files,
        "made_before_tip": {"0022600003": early},
        "steps": {p.stem: sha256_file(p) for p in (run / "steps").glob("*.json")},
    }))  # fmt: skip
    digest = sha256_file(folder / "manifest.json")
    (run / "done.json").write_text(json.dumps(
        {"export": {"folder": str(folder), "manifest_sha256": digest}, "no_games": False}
    ))  # fmt: skip
    export.point(root, folder, digest)
    return run


def _page(folder: Path, name: str) -> Any:
    return json.loads((folder / f"{name}.json").read_text())


def test_build(tmp_path: Path) -> None:
    _live(tmp_path)
    made = build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    assert _page(tmp_path / "site", "latest") == {"folder": made.name}
    assert _page(made, "edition")["season"] == "2026-27"
    page = _page(made, "players")
    vet, rookie = page["players"]
    assert page["days"] == [f"2026-10-{d}" for d in range(20, 25)]
    assert (vet["games"], vet["minutes"], vet["team"]) == (2, 61, "T0")  # not preseason or today
    assert vet["projection"] == 1.5 and vet["spark"] == [1.5, 2.5, 3.5, 4.5, 5.5]
    assert rookie["projection"] is None and rookie["spark"] == [None, None, None, 4.5, 5.5]
    assert rookie["team"] is None
    assert len(_page(made, "players/8")["history"]) == 2
    log = _page(made, "record")
    assert (log["games"], log["played"], log["sealed"]) == (4, 4, 0)  # today's game is not scored
    assert log["rows"][0]["rmse"] == 3.0


@pytest.mark.parametrize("clock_given", [False, True])
def test_only_forecasts_written_before_tip_are_sealed(tmp_path: Path, clock_given: bool) -> None:
    _live(tmp_path, early=True, clock_given=clock_given)
    made = build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    log = _page(made, "record")
    assert log["sealed"] == (0 if clock_given else 1)
    assert log["log"][0]["margin"] == (2.0 if clock_given else 9.0)


@pytest.mark.parametrize(
    ("file", "message"),
    [
        ("ratings.parquet", "changed after"), ("shared.pkl", "changed after"),
        ("joint.json", "changed after"), ("steps/joint.json", "receipt changed"),
        ("capture/rosters.parquet", "changed after"), ("capture/capture.json", "download changed"),
    ],
)  # fmt: skip
def test_refuses_changed_files(tmp_path: Path, file: str, message: str) -> None:
    with (_live(tmp_path) / file).open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ValueError, match=message):
        build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
    assert not (tmp_path / "site").exists()


def test_a_copy_reads_only_itself(tmp_path: Path) -> None:
    _live(tmp_path / "a", early=True)
    (tmp_path / "a").rename(tmp_path / "b")
    made = build.build(tmp_path / "b", datetime(2026, 10, 24, 17, tzinfo=UTC))
    assert _page(made, "record")["sealed"] == 1


def test_another_models_later_forecast_does_not_hide_the_saved_one(tmp_path: Path) -> None:
    run = _live(tmp_path, early=True)
    other = tmp_path / "exports/2026-10-24/20261024T170000Z-refresh"
    shutil.copytree(tmp_path / "exports/2026-10-24/20261024T160000Z-nightly", other)
    manifest = json.loads((other / "manifest.json").read_text())
    later = {"model": "v10", "written_at": "2026-10-24T17:10:00+00:00"}
    (other / "manifest.json").write_text(json.dumps(manifest | later))
    refresh = run.with_name("refresh-20261024T170000Z")
    refresh.mkdir()
    (refresh / "done.json").write_text(json.dumps({"no_games": False, "export": {
        "folder": str(other), "manifest_sha256": sha256_file(other / "manifest.json"),
    }}))  # fmt: skip
    assert source.sealed_forecasts(tmp_path, "joint_context").keys() == {"0022600003"}
    assert source.sealed_forecasts(tmp_path, "v10").keys() == {"0022600003"}
    assert source.sealed_forecasts(tmp_path, "joint") == {}


def test_refuses_an_export_no_run_made(tmp_path: Path) -> None:
    with pytest.raises(source.SourceError, match="no export"):
        source.Edition.open(tmp_path)
    (_live(tmp_path) / "done.json").write_text('{"export": null, "no_games": false}')
    with pytest.raises(source.SourceError, match="no finished run"):
        source.Edition.open(tmp_path)


def test_refuses_two_different_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _live(tmp_path)
    monkeypatch.setattr(build, "rows", lambda sql, *p: [{"game_id": "0022600000", "margin": 1.0}]
                        if "margin" in sql else source.rows(sql, *p))  # fmt: skip
    with pytest.raises(source.SourceError, match="different scores"):
        build.build(tmp_path, datetime(2026, 10, 24, 17, tzinfo=UTC))
