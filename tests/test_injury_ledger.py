import pytest

from bil.data import injury_ledger as ledger
from bil.models.availability_minutes import _report_player_key


def key(name: str) -> str:
    return _report_player_key(name)


def pools() -> ledger.PlayerPools:
    team = {
        (2025, 1610612748): {key("Butler III, Jimmy"): {202710}, key("Herro, Tyler"): {1629639}},
        (2025, 1610612761): {key("Anunoby, OG"): {1628384}},
        (2025, 1610612747): {key("Smith, Jalen"): {1}, key("Smith Jr., Jalen"): {2}},
    }
    league = {2025: {key("James, LeBron"): {2544}, key("Brown, Kevin"): {10, 11}}}
    return ledger.PlayerPools(team, league)


def test_exact_within_team_match():
    assert pools().resolve(2025, 1610612748, "Herro, Tyler") == (1629639, "team")


@pytest.mark.parametrize(
    ("team", "printed", "expected"),
    [
        (1610612748, "Butler, Jimmy", 202710),
        (1610612761, "Anunoby, O.G.", 1628384),
    ],
)
def test_suffix_and_punctuation_fold_is_team_scoped(team, printed, expected):
    assert pools().resolve(2025, team, printed) == (expected, "team_folded")


def test_folded_collisions_fail_closed():
    assert pools().resolve(2025, 1610612747, "Smith III, Jalen") == (None, "ambiguous_team")


def test_league_fallback_requires_a_unique_key():
    assert pools().resolve(2025, 1610612748, "James, LeBron") == (2544, "league")
    assert pools().resolve(2025, 1610612748, "Brown, Kevin") == (None, "ambiguous_league")
    assert pools().resolve(2025, 1610612748, "Nobody, Real") == (None, "unmatched")


def test_fold_name_key():
    assert ledger.fold_name_key("Butler III, Jimmy") == "butler,jimmy"
    assert ledger.fold_name_key("O'Neale, Royce") == "oneale,royce"
    assert ledger.fold_name_key("Anunoby, O.G.") == ledger.fold_name_key("Anunoby, OG")


def test_team_id_requires_the_printed_name_to_match_the_game():
    game = ledger.ScheduledGame(
        "0022300001", "regular-season", 2, 1, "Utah Jazz", "Sacramento Kings", None
    )
    assert ledger._team_id(game, "Sacramento Kings") == (1, "name")
    assert ledger._team_id(game, "utah jazz") == (2, "name")
    assert ledger._team_id(game, "Boston Celtics") == (None, "team_name_mismatch")


def test_flag_and_season_helpers():
    assert ledger._flag(True) == "true" and ledger._flag(False) == "false"
    assert ledger._flag(None) is None
    assert ledger.season_end_year("2022-23") == 2023


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("Injury/Illness - Left Ankle; Sprain", "minor_soft_tissue"),
        ("Injury/Illness - Illness", "illness"),
        ("Injury/Illness - Right Knee; Surgery", "major_surgery_return"),
        ("G League - Two-Way", "g_league_two_way"),
    ],
)
def test_severity_ignores_the_injury_illness_category_prefix(reason, expected):
    assert ledger.reason_severity(reason) == expected


def test_build_refuses_an_empty_store(tmp_path):
    with pytest.raises(ValueError, match="no stored reports"):
        ledger.build_ledger(tmp_path / "store", tmp_path / "out", {}, pools())
    assert not (tmp_path / "out").exists()
