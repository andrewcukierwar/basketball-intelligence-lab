"""Pregame projection and first-sample invariants for the readable shadow."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pytest

from bil.evaluation import readable_shadow_977 as shadow
from bil.evaluation.readable_977 import check, project
from bil.models.m12_direct_margin_v2 import GameExampleV2 as Game


def example():
    return Game(
        22600001,
        "0022600001",
        2026,
        date(2026, 12, 23),
        "1610612737",
        "1610612738",
        False,
        -99.0,
        0.0,
        0.0,
        100.0,
    )


def test_team_terms_player_centering_unrated_and_snapshot_date():
    g = example()
    # Reversed index; centered player 10 is +1 on O and +2 on D.
    ratings = (
        np.array([1, 0]),
        np.array([3.0, 5.0]),
        np.array([-1.0, 3.0]),
        np.array([4.0, 2.0]),
        np.array([0.0, 1.0]),
    )
    rotation = {(g.game_id, g.home_team): {10: 240}, (g.game_id, g.away_team): {11: 240}}
    day = g.day.toordinal()
    players = np.array([10, 20])
    with pytest.raises(KeyError):
        project([g], rotation, players, {day + 1: ratings})
    result = project([g], rotation, players, {day: ratings})
    # 1 net team term + five times the difference from the 15th percentile.
    assert result[g.game_id] == pytest.approx(1 + 5 * (3 + 2.1))
    rotation[g.game_id, g.home_team][10] = 235
    with pytest.raises(ValueError, match="rotation"):
        project([g], rotation, players, {day: ratings})


def test_archive_parity_is_required(tmp_path):
    f = tmp_path / "ref.json"
    f.write_text('{"1":4}')
    check({1: 4.0}, f)
    with pytest.raises(ValueError, match="mismatch"):
        check({1: 4.1}, f)


def test_only_prior_official_finals_are_labels(tmp_path):
    g = example()
    later = replace(g, game_id=22600002, day=date(2026, 12, 25))
    f = tmp_path / "schedule.parquet"
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT '0022600001' game_id,'2026-12-23' game_date,
        1610612737 home_team_id,1610612738 away_team_id,104 home_pts,96 away_pts,
        'W' home_wl,'L' away_wl) TO '{f}'""")
    assert [r.margin for r in shadow.panel([later, g], f, later.day)] == [8.0, 0.0]
    with pytest.raises(ValueError, match="final"):
        shadow.panel([replace(g, home_team="wrong")], f, later.day)
    with pytest.raises(ValueError, match="final"):
        shadow.panel([later], f, later.day + timedelta(days=1))


def test_first_real_pre_tip_sample_only(tmp_path):
    now = datetime.now(UTC)
    row = {
        "game_id": "0022600001",
        "tip_utc": now.isoformat(),
        "as_of": now.isoformat(),
        "written_at": now.isoformat(),
    }
    assert shadow.record(tmp_path, row) == "late"
    assert not list(tmp_path.iterdir())
    future = (now + timedelta(hours=2)).isoformat()
    row["tip_utc"] = future
    with pytest.raises(ValueError, match="source time"):
        shadow.record(tmp_path, row | {"written_at": future})
    assert shadow.record(tmp_path, row | {"readable": 5}) == "recorded"
    assert shadow.record(tmp_path, row | {"readable": 8}) == "existing"
    (file,) = tmp_path.iterdir()
    kept = json.loads(file.read_text())
    assert kept["readable"] == 5 and now <= datetime.fromisoformat(
        kept["recorded_at"]
    ) < datetime.fromisoformat(future)


def test_replayed_source_is_rejected_before_loading(tmp_path):
    with pytest.raises(ValueError, match="real-clock"):
        shadow.sample(
            SimpleNamespace(manifest={"clock_given": True}, run=Path("run")), Path("."), tmp_path
        )


def test_context_retained_once_and_fades_to_v2():
    from bil.evaluation.taper_978 import paired, taper

    # v2 already includes 2 points of context. Early mix = (6 + 2 + 4) / 2.
    assert [taper(n, 6, 4, 2) for n in (1, 30, 45, 60, 82)] == [6, 6, 5, 4, 4]
    with pytest.raises(ValueError):
        taper(83, 6, 4, 2)
    g = example()
    i = str(g.game_id)
    joint = {"joint_context": {i: [5]}, "joint": {i: [3]}}
    old = {i: {"day": str(g.day), "home": g.home_team, "away": g.away_team, "v1": [5], "v2": [4]}}
    assert paired(g, 45, 6, joint, old) == 5
    old[i]["v1"] = [4.9]
    with pytest.raises(ValueError, match="mismatched"):
        paired(g, 45, 6, joint, old)


def test_shadow_requires_complete_paired_history_and_first_sample(monkeypatch, tmp_path):
    from bil.evaluation import readable_975, readable_977

    g = example()
    f = tmp_path / "schedule.parquet"
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT '0022600001' game_id,'2026-12-23' game_date,
        1610612737 home_team_id,1610612738 away_team_id,104 home_pts,96 away_pts,
        'W' home_wl,'L' away_wl) TO '{f}'""")
    game = replace(g, game_id=22600002, day=date(2026, 12, 25))
    late = replace(game, game_id=22600003)
    with pytest.raises(ValueError, match="missing from runner"):
        shadow.panel([game], f, game.day)
    output = tmp_path / "out"
    night = tmp_path / "nights" / "night"
    night.mkdir(parents=True)
    for path in [
        night / "logs.pkl",
        night / "R_v2.pkl",
        tmp_path / "manifest.json",
        tmp_path / "shared.pkl",
    ]:
        path.touch()
    now = datetime.now(UTC)
    a = (now - timedelta(minutes=5)).isoformat()
    fresh = "0022600002"
    past = "0022600003"
    archive = tmp_path / "recorded" / str(game.day) / "run.json"
    archive.parent.mkdir(parents=True)
    archive.write_text(
        json.dumps(
            {
                "written_utc": a,
                "source": "run",
                "games": {
                    "22600002": {
                        "home": g.home_team,
                        "away": g.away_team,
                        "day": str(game.day),
                        "v1": [7.0],
                        "v2": [5.0],
                    }
                },
            }
        )
    )
    (tmp_path / "joint.json").write_text(
        json.dumps({"joint_context": {"22600002": [7.0]}, "joint": {"22600002": [6.0]}})
    )
    fake = SimpleNamespace(pool=[g, game, late], gnum_map={game.game_id: 30})
    monkeypatch.setattr(shadow, "SIZES", dict.fromkeys(range(2018, 2026), 0))
    monkeypatch.setattr(readable_977, "load", lambda _: fake)
    monkeypatch.setattr(readable_977, "gaps_for", lambda *_: {})
    monkeypatch.setattr(readable_975, "readable", lambda *_: {game.game_id: 8.0})
    row = dict(
        home_team_id=g.home_team,
        away_team_id=g.away_team,
        neutral=False,
        date=str(game.day),
        model="joint_context",
        reports_current=True,
        margin=7.0,
    )
    slate = [
        dict(row, game_id=fresh, tip_utc=(now + timedelta(hours=1)).isoformat()),
        dict(row, game_id=past, tip_utc=a),
    ]
    m = dict(
        clock_given=False,
        market_input=False,
        model="joint_context",
        data_through="2026-12-23",
        made_before_tip={fresh: True, past: False},
        as_of=a,
        written_at=a,
    )
    edition = SimpleNamespace(
        manifest=m,
        night=night,
        day=game.day,
        run=Path("run"),
        export=tmp_path,
        file=lambda _, name: tmp_path / name,
        capture=lambda: tmp_path,
        table=lambda _: slate,
    )
    with pytest.raises(ValueError, match="prior-day"):
        shadow.sample(edition, night.parent, output)
    m["data_through"] = "2026-12-24"
    slate[0]["neutral"] = True
    with pytest.raises(ValueError, match="matchup"):
        shadow.sample(edition, night.parent, output)
    slate[0]["neutral"] = False
    assert sorted(shadow.sample(edition, night.parent, output)) == ["late source", "recorded"]
    assert json.loads((output / f"{fresh}.json").read_text())["taper"] == 7
    assert not (output / f"{past}.json").exists()
    assert sorted(shadow.sample(edition, night.parent, output)) == ["existing", "late source"]
    archive.unlink()
    with pytest.raises(FileNotFoundError):
        shadow.sample(edition, night.parent, output)
    assert any(
        json.loads(f.read_text()).get("error") == "FileNotFoundError"
        for f in (output / "coverage").iterdir()
    )
