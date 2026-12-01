from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest

from bil.data.bill_mill_roster import TEAM_IDS, audit_roster_object

START = datetime(2026, 11, 27, 12, 43, tzinfo=UTC)
WRITE = START + timedelta(minutes=1)
PUBLIC = START + timedelta(minutes=2)
OBSERVED = START + timedelta(days=4)
TEAMS = sorted(TEAM_IDS)


def object_data():
    return {
        "fetched": START.isoformat(),
        "rosters": {
            str(team): {
                "resource": "commonteamroster",
                "parameters": {"TeamID": team, "LeagueID": "00", "Season": "2026-27"},
                "resultSets": [
                    {
                        "name": "CommonTeamRoster",
                        "headers": ["TeamID", "SEASON", "LeagueID", "PLAYER_ID", "PLAYER"],
                        "rowSet": [
                            [team, "2026", "00", team * 100 + i, f"Given Family{i}"]
                            for i in range(13)
                        ],
                    },
                    {"name": "Coaches", "headers": [], "rowSet": []},
                ],
            }
            for team in TEAMS
        },
    }


def audit(data, *, published=PUBLIC, observed=None):
    payload = gzip.compress(json.dumps(data).encode(), mtime=int(WRITE.timestamp()))
    return audit_roster_object(
        payload,
        expected_sha256=sha256(payload).hexdigest(),
        season_end_year=2027,
        published_at=published,
        observed_at=observed,
    )


def test_publication_never_substitutes_for_observation() -> None:
    development = audit(object_data())
    assert development.file_written_at == WRITE
    assert development.published_at == PUBLIC
    assert len(development.structurally_complete_teams) == 30
    assert not development.visible_at(OBSERVED)

    witnessed = audit(object_data(), observed=OBSERVED)
    assert not witnessed.visible_at(OBSERVED - timedelta(microseconds=1))
    assert witnessed.visible_at(OBSERVED)
    with pytest.raises(ValueError, match="clocks disagree"):
        audit(object_data(), observed=START)
    with pytest.raises(ValueError, match="clocks disagree"):
        audit(object_data(), published=START)


def test_observation_requires_pinned_bytes() -> None:
    with pytest.raises(ValueError, match="digest"):
        audit_roster_object(
            b"tampered", expected_sha256="a" * 64, season_end_year=2027, published_at=PUBLIC
        )


def test_dataset_must_identify_every_team_and_season() -> None:
    data = object_data()
    del data["rosters"][str(TEAMS[0])]
    with pytest.raises(ValueError, match="all 30"):
        audit(data)
    data = object_data()
    data["rosters"][str(TEAMS[0])]["parameters"]["Season"] = "2025-26"
    with pytest.raises(ValueError, match="different identity"):
        audit(data)
    data = object_data()
    data["rosters"][str(TEAMS[0])]["resultSets"][0]["rowSet"][0][0] = TEAMS[1]
    with pytest.raises(ValueError, match="row has invalid identity"):
        audit(data)


def test_unknown_names_and_duplicate_members_remove_affected_teams() -> None:
    data = object_data()
    rows = [data["rosters"][str(team)]["resultSets"][0]["rowSet"] for team in TEAMS[:3]]
    duplicated = rows[0][0][3]
    bad_name = rows[2][0][3]
    rows[1][0][3] = duplicated
    rows[2][0][4] = "Three Part Name"
    result = audit(data)
    assert result.unknown_players == {duplicated, bad_name}
    assert {member.player_id for member in result.members}.isdisjoint(result.unknown_players)
    assert result.structurally_complete_teams == set(map(str, TEAMS[3:]))


def test_implausibly_large_native_roster_is_rejected() -> None:
    data = object_data()
    team = TEAMS[0]
    rows = data["rosters"][str(team)]["resultSets"][0]["rowSet"]
    rows.extend([team, "2026", "00", team * 100 + i, f"Given Family{i}"] for i in range(13, 22))
    with pytest.raises(ValueError, match="more than 21"):
        audit(data)
