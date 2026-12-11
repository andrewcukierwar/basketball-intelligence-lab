import json
from datetime import date

import pytest

from bil.data.game_context import coach_at, load_coaches


def test_coach_appointment_rejects_same_day_and_exceptions_and_carries_tenure(tmp_path):
    path = tmp_path / "coaches.json"
    first = {
        "team_id": 1610612750,
        "head_coach_id": "1234",
        "effective_from": "2020-01-01",
        "effective_until": "2020-01-05",
        "known_on": "2020-01-01",
        "source": "appointment notice",
        "offseason_change": False,
        "midseason": True,
        "interim": True,
        "excluded_dates": {"2020-01-03": "acting coach assigned that day"},
    }
    permanent = {
        **first,
        "effective_from": "2020-01-05",
        "effective_until": "2020-01-08",
        "known_on": "2020-01-04",
        "tenure_from": "2020-01-01",
        "interim": False,
        "midseason": False,
        "excluded_dates": {},
    }
    path.write_text(json.dumps([permanent, first]))
    rows = load_coaches(path)[1610612750]
    assert coach_at(rows, date(2020, 1, 1)) is None
    assert coach_at(rows, date(2020, 1, 2))["interim"]
    assert coach_at(rows, date(2020, 1, 3)) is None
    appointed = coach_at(rows, date(2020, 1, 5))
    assert not appointed["interim"]
    assert appointed["tenure_from"] == "2020-01-01"
    assert coach_at(rows, date(2020, 1, 8)) is None

    path.write_text(json.dumps([first, permanent | {"effective_from": "2020-01-04"}]))
    with pytest.raises(ValueError, match="overlapping coaching appointments"):
        load_coaches(path)

    path.write_text(json.dumps([first, permanent | {"head_coach_id": "5678"}]))
    with pytest.raises(ValueError, match="unverified continuous coaching tenure"):
        load_coaches(path)

    path.write_text(json.dumps([first | {"interim": "false"}]))
    with pytest.raises(ValueError, match="invalid coaching appointment"):
        load_coaches(path)
