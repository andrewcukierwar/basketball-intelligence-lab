from dataclasses import replace
from datetime import date

import numpy as np

from bil.features.box import FEATURES, Appearance
from bil.features.skill_bundle import SkillBundle, _fit_id, bundle_values, rows_digest
from bil.features.skill_snapshot import SkillParams
from bil.models.skill_age_era_baseline import baseline_days


def appearance(game, day, player, team):
    return Appearance.from_record(
        {
            "game_id": game,
            "game_date": day,
            "player_id": player,
            "team_id": team,
            "opp_team_id": 3 - team,
            "min": 38,
            "fga": 16,
            "fgm": 9,
            "fg3a": 6,
            "fg3m": 5,
            "fta": 3,
            "ftm": 2,
            "oreb": 3,
            "dreb": 2,
            "tov": 1,
            "stl": 1,
            "ast": 3,
            "blk": 0,
            "pf": 2,
        }
    )


def test_incremental_replay_matches_archived_snapshot_on_all_clocks():
    games = [
        ("0022000001", "2021-05-04"),
        ("0022100001", "2021-10-20"),
        ("0022100002", "2021-10-24"),
        ("0022100003", "2021-10-26"),
    ]
    rows = [appearance(g, d, p, p) for g, d in games for p in (1, 2)]
    rows[4] = replace(rows[4], fg3m=1, fga=10)
    params = {
        f.code: SkillParams(("day", "games", "possessions")[i % 3], 8.0, 3.0)
        for i, f in enumerate(FEATURES)
    }
    bundle = SkillBundle(
        "skills-bundle-issue-125-v1",
        2021,
        (2018, 2019, 2020),
        2020,
        date(2021, 5, 4),
        date(2021, 5, 5),
        rows_digest(rows[:2]),
        {},
        params,
        {},
        "",
    )
    bundle = replace(bundle, fit_id=_fit_id(bundle))
    rosters = {date(2021, 10, d): [2, 1, 99] for d in (20, 21, 24, 25, 26)}
    for cutoff, values in baseline_days(rows, bundle, rosters):
        expected = bundle_values(rows, bundle, cutoff, rosters[cutoff]).values
        np.testing.assert_allclose(values, expected, rtol=1e-12, atol=1e-12)
