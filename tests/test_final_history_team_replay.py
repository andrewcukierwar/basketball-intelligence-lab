from datetime import date, timedelta

import numpy as np

from bil.features.box import Appearance
from bil.models.rapm.final_history_team_replay import replay_team_games
from bil.models.team_outcomes import BoxIndex, Game, Snapshot


def line(game_id, day, player, team, minutes=30):
    return Appearance.from_record(
        {
            "game_id": game_id,
            "season_type": "regular",
            "game_date": day,
            "player_id": player,
            "team_id": team,
            "opp_team_id": "B" if team == "A" else "A",
            "min": minutes,
        }
    )


def test_replay_erases_target_margin_and_uses_as_of_inputs_only():
    d0 = date(2023, 10, 1)
    prior = [
        Game("prior", 2023, d0, False, "A", "B", ("A", "B"), 4.0),
    ]
    target = [Game("target", 2023, d0 + timedelta(days=2), False, "A", "B", ("A", "B"), 9999.0)]
    logs = {2023: [line("prior", d0, 1, "A"), line("prior", d0, 2, "B")]}
    snapshots = {2023: [Snapshot(d0, {1: 4.0, 2: 1.0}, 0.0, "w2")]}
    kwargs = dict(
        history=[*prior, *target],
        box_index=BoxIndex.build(logs),
        snapshots=snapshots,
        pace=100.0,
        teams=("A", "B"),
        team_config=(60.0, 1.0),
        calibration={
            "hca": {"a": 1.0, "b": 0.0, "sigma": 1.0},
            "ei": {"a": 0.0, "b": 1.0, "sigma": 1.0},
            "team_rating": {"a": 0.0, "b": 1.0, "sigma": 1.0},
        },
    )
    first = replay_team_games(target, **kwargs)
    poisoned = replay_team_games(
        [target[0].__class__(**{**target[0].__dict__, "margin": -12345.0})], **kwargs
    )
    assert first["game_id"].tolist() == ["target"]
    assert np.array_equal(first["ei"], poisoned["ei"])
    assert np.array_equal(first["team"], poisoned["team"])

    # Same-day target box lines must not be consulted by the replay.
    poisoned_index = BoxIndex.build(
        {2023: logs[2023] + [line("target", target[0].day, 99, "A", 48)]}
    )
    replayed = replay_team_games(target, **{**kwargs, "box_index": poisoned_index})
    assert np.array_equal(first["ei"], replayed["ei"])


def test_replay_rejects_missing_as_of_snapshot():
    d0 = date(2023, 10, 1)
    target = Game("target", 2023, d0, False, "A", "B", ("A", "B"), None)
    try:
        replay_team_games(
            [target],
            [],
            BoxIndex.build({}),
            {2023: []},
            pace=100,
            teams=("A", "B"),
            team_config=(60, 1),
            calibration={},
        )
    except ValueError as error:
        assert "rating snapshot" in str(error)
    else:
        raise AssertionError("missing snapshot must fail closed")


def test_game_plan_and_past_results_keep_outcomes_out_of_target_views(tmp_path, monkeypatch):
    import duckdb

    from bil.data.pilot_sources import sha256_file, write_json
    from bil.features.box_build import TEAM_LOG
    from bil.models.rapm import final_history_game_replay as archived
    from bil.models.team_outcomes import team_games

    directory = tmp_path / "processed/team_outcomes/issue-39-v1"
    directory.mkdir(parents=True)
    path = directory / "predictions.csv"
    path.write_text(
        "game_id,game_id,season,date,playoff,home,away,ei_margin,team_rating_margin\n"
        "0022300002,0022300002,2023,2023-10-03,False,20,10,hidden,hidden\n"
        "0022200001,0022200001,2022,2022-10-03,False,10,20,hidden,hidden\n"
    )
    results = directory / "results.json"
    write_json(
        results,
        {
            "pace": 99.5,
            "calibration": {"ei": {"a": 2.0, "b": 1.0}, "team_rating": {"a": 2.0, "b": 1.0}},
            "selected_team_config": {"half_life": 60, "ridge": 4},
        },
    )
    manifest = directory / "manifest.json"
    write_json(manifest, {"outputs": {p.name: sha256_file(p) for p in (path, results)}})
    monkeypatch.setattr(archived, "TEAM_MANIFEST", sha256_file(manifest))
    plan = archived.read_game_plan(tmp_path)
    assert plan.teams == ("10", "20")
    assert plan.configuration == (60, 4)
    assert plan.games == (
        Game("0022300002", 2023, date(2023, 10, 3), False, "20", "10", ("20", "10"), None),
    )

    with duckdb.connect() as connection:
        connection.execute(
            """
            CREATE TABLE team AS SELECT * FROM (VALUES
                ('0022300001', '10', DATE '2023-10-01', true, 101),
                ('0022300001', '20', DATE '2023-10-01', false, 96),
                ('0022300002', '10', DATE '2023-10-03', false, 999),
                ('0022300002', '20', DATE '2023-10-03', true, 0)
            ) rows(game_id, team_id, game_date, home, pts)
            """
        )
        connection.table("team").write_parquet(str(tmp_path / TEAM_LOG))
    earlier, _ = team_games(tmp_path, 2023, before=plan.games[0].day)
    assert [(game.game_id, game.margin) for game in earlier] == [("0022300001", 5.0)]
