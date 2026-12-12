import json
from datetime import date

import pytest

from bil.data.game_context import game_night_coach, load_coaches, pregame_coach

TEAM = 1610612750
INTERIM = {
    "team_id": TEAM,
    "head_coach_id": "1234",
    "identity_season_end_year": 2020,
    "coach_name": "Interim Coach",
    "effective_from": "2020-01-01",
    "effective_until": "2020-01-05",
    "known_on": "2020-01-01",
    "source": "appointment notice",
    "offseason_change": False,
    "midseason": True,
    "interim": True,
    "excluded_dates": {"2020-01-03": "absence report", "2020-01-04": "absence report"},
    "acting_coaches": {
        "2020-01-03": {
            "coach_name": "Acting Coach",
            "head_coach_id": "999",
            "identity_season_end_year": 2020,
            "source": "game recap",
            "known_on": "2020-01-03",
        },
        "2020-01-04": {
            "coach_name": "Acting Coach",
            "head_coach_id": "999",
            "identity_season_end_year": 2020,
            "source": "pregame report",
            "known_on": "2020-01-03",
        },
    },
}
PERMANENT = {
    **INTERIM,
    "effective_from": "2020-01-05",
    "effective_until": "2020-01-08",
    "known_on": "2020-01-04",
    "tenure_from": "2020-01-01",
    "interim": False,
    "midseason": False,
    "excluded_dates": {},
    "acting_coaches": {},
}


def _load(tmp_path, rows):
    path = tmp_path / "coaches.json"
    path.write_text(json.dumps(rows))
    return load_coaches(path)[TEAM]


def test_pregame_coach_uses_only_information_before_the_game_date(tmp_path):
    rows = _load(tmp_path, [PERMANENT, INTERIM])
    assert pregame_coach(rows, date(2020, 1, 1)) is None
    coach, role = pregame_coach(rows, date(2020, 1, 2))
    assert (coach["interim"], role) == (True, "appointed")
    # A game-day absence is unknown pregame, so the appointed coach is still expected.
    coach, role = pregame_coach(rows, date(2020, 1, 3))
    assert (coach["head_coach_id"], role) == ("1234", "appointed")
    # A stand-in reported the day before is the pregame expectation.
    coach, role = pregame_coach(rows, date(2020, 1, 4))
    assert (coach["head_coach_id"], role) == ("999", "acting")
    coach, role = pregame_coach(rows, date(2020, 1, 5))
    assert (coach["interim"], coach["tenure_from"], role) == (False, "2020-01-01", "appointed")
    # An ending interval still counts pregame on its last date.
    coach, _ = pregame_coach(rows, date(2020, 1, 8))
    assert coach["effective_until"] == "2020-01-08"
    assert pregame_coach(rows, date(2020, 1, 9)) is None


def test_same_day_change_keeps_outgoing_coach_pregame(tmp_path):
    rows = _load(
        tmp_path,
        [
            INTERIM,
            PERMANENT
            | {
                "known_on": "2020-01-05",
                "tenure_from": "2020-01-05",
                "head_coach_id": "5678",
                "coach_name": "New Coach",
            },
        ],
    )
    coach, _ = pregame_coach(rows, date(2020, 1, 5))
    assert coach["head_coach_id"] == "1234"
    coach, role = game_night_coach(rows, date(2020, 1, 5))
    assert (coach["head_coach_id"], role) == ("5678", "appointed")


def test_game_night_coach_reports_who_coached(tmp_path):
    rows = _load(
        tmp_path,
        [
            INTERIM
            | {"excluded_dates": {**INTERIM["excluded_dates"], "2020-01-02": "absence report"}}
        ],
    )
    assert game_night_coach(rows, date(2019, 12, 31)) is None
    # Known on the appointment date, but the game-night record ignores known_on.
    coach, role = game_night_coach(rows, date(2020, 1, 1))
    assert (coach["head_coach_id"], role) == ("1234", "appointed")
    coach, role = game_night_coach(rows, date(2020, 1, 3))
    assert (coach["coach_name"], role) == ("Acting Coach", "acting")
    # An absence whose stand-in is not yet identified.
    assert game_night_coach(rows, date(2020, 1, 2)) == (None, "acting")


def test_identity_gap_appointment_keeps_name_and_tenure(tmp_path):
    no_id = {"head_coach_id": None, "identity_season_end_year": None}
    gap = INTERIM | no_id | {"identity_gap": "no identity row"}
    rows = _load(tmp_path, [gap, PERMANENT | no_id | {"identity_gap": "no row"}])
    coach, _ = pregame_coach(rows, date(2020, 1, 6))
    assert (coach["head_coach_id"], coach["coach_name"]) == (None, "Interim Coach")
    with pytest.raises(ValueError, match="unverified continuous coaching tenure"):
        _load(tmp_path, [gap, PERMANENT])


@pytest.mark.parametrize(
    "bad",
    [
        {"interim": "false"},
        {"head_coach_id": None},
        {"head_coach_id": "01234"},
        {"head_coach_id": 1234},
        {"identity_season_end_year": None},
        {"head_coach_id": None, "identity_gap": "no row", "identity_season_end_year": 2020},
        {
            "acting_coaches": {
                "2020-01-03": INTERIM["acting_coaches"]["2020-01-03"] | {"head_coach_id": 999}
            }
        },
        {
            "acting_coaches": {
                "2020-01-03": {"coach_name": "A", "source": "s", "known_on": "2020-01-03"}
            }
        },
        {"acting_coaches": {"2020-01-02": INTERIM["acting_coaches"]["2020-01-03"]}},
        {
            "acting_coaches": {
                "2020-01-03": INTERIM["acting_coaches"]["2020-01-03"] | {"known_on": "2020-01-04"}
            }
        },
        {
            "acting_coaches": {
                "2020-01-03": INTERIM["acting_coaches"]["2020-01-03"] | {"source": " "}
            }
        },
        {
            "acting_coaches": {
                "2020-01-03": INTERIM["acting_coaches"]["2020-01-03"]
                | {"identity_season_end_year": None}
            }
        },
    ],
)
def test_invalid_appointments_are_rejected(tmp_path, bad):
    with pytest.raises(ValueError, match="invalid coaching appointment"):
        _load(tmp_path, [INTERIM | bad])


def test_overlap_and_tenure_chain_are_enforced(tmp_path):
    with pytest.raises(ValueError, match="overlapping coaching appointments"):
        _load(tmp_path, [INTERIM, PERMANENT | {"effective_from": "2020-01-04"}])
    with pytest.raises(ValueError, match="unverified continuous coaching tenure"):
        _load(tmp_path, [INTERIM, PERMANENT | {"head_coach_id": "5678"}])


def test_successor_known_before_the_day_wins_over_outgoing_coach(tmp_path):
    successor = PERMANENT | {"tenure_from": "2020-01-05", "head_coach_id": "5678"}
    rows = _load(tmp_path, [INTERIM, successor])
    coach, _ = pregame_coach(rows, date(2020, 1, 5))
    assert coach["head_coach_id"] == "5678"
