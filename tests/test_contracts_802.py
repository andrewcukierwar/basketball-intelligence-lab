"""The pinned salary file and what the trade page makes of it (#802, ADR-0113)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from bil.data import contracts_802
from bil.site import roster

HEAD = "Player,spotrac_id,nba_id,Pos,Age,2026-27,2027-28,2028-29,2029-30,2030-31,2031-32,Team\n"
ROWS = (
    "Here,1,1,PG,25.0,40000000.0,42000000.0,0.0,0.0,0.0,0.0,ATL\n"
    "Moved,2,2,C,30.0,10000000.0,0.0,0.0,0.0,0.0,0.0,ATL\n"
    "Moved WAIVED,2,2,0.0,0.0,5000000.0,1000000.0,0.0,0.0,0.0,0.0,BOS\n"
    "Injured,3,3,SF,28.0,20000000.0,0.0,0.0,0.0,0.0,0.0,BOS\n"
    "Two-way,4,4,SF,22.0,0.0,0.0,0.0,0.0,0.0,0.0,BOS\n"
    "Unknown,5,,C,20.0,3000000.0,0.0,0.0,0.0,0.0,0.0,ATL\n"
    "Khalifa Diop,6,,C,24.0,1000000.0,0.0,0.0,0.0,0.0,0.0,ATL\n"
)


def test_contracts_and_money_that_stays_with_a_team() -> None:
    made = contracts_802.read((HEAD + ROWS).encode())
    assert made["players"] == {
        "1": {"team": "ATL", "pay": [40.0, 42.0]}, "2": {"team": "ATL", "pay": [10.0]},
        "3": {"team": "BOS", "pay": [20.0]}, "4": {"team": "BOS", "pay": []},
        "1631215": {"team": "ATL", "pay": [1.0]},
    }  # fmt: skip
    assert made["fixed"] == {"ATL": 3.0, "BOS": 5.0}


@pytest.mark.parametrize(
    "row",
    [
        "Here,1,1,PG,25.0,1000000.0,0.0,0.0,0.0,0.0,0.0,BOS\n",  # a second contract
        "New,9,9,PG,25.0,1000000.0,0.0,0.0,0.0,0.0,0.0,SEA\n",
        "New,9,9,PG,25.0,1000000.0,0.0,2000000.0,0.0,0.0,0.0,BOS\n",
        "New,9,9,PG,25.0,1000000.0,0.0,1.0,0.0,0.0,0.0,BOS\\n",
        "New,9,9,PG,25.0,-1.0,0.0,0.0,0.0,0.0,0.0,BOS\\n",
        "New,9,9,PG,25.0,-1000000.0,0.0,0.0,0.0,0.0,0.0,BOS\n",
    ],
)
def test_a_strange_row_is_refused(row: str) -> None:
    with pytest.raises(contracts_802.SalaryError):
        contracts_802.read((HEAD + ROWS + row).encode())


def test_only_the_pinned_file_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    body = (HEAD + ROWS).encode()
    with pytest.raises(contracts_802.SalaryError):
        contracts_802.capture(tmp_path, lambda url, user_agent: body)
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(contracts_802, "SIZE", len(body))
    with pytest.raises(contracts_802.SalaryError):  # the right size, another file
        contracts_802.capture(tmp_path, lambda url, user_agent: body)
    monkeypatch.setattr(contracts_802, "SHA256", hashlib.sha256(body).hexdigest())
    contracts_802.capture(tmp_path, lambda url, user_agent: body)
    assert [f.name for f in tmp_path.iterdir()] == ["salaries.json"]


def test_a_team_pays_its_players_of_today_and_everyone_who_is_missing() -> None:
    def player(who: int, team: int) -> dict[str, Any]:
        return {"id": who, "name": str(who), "team": team, "minutes": 30.0, "share": 0.8,
                "experience": 5, "net": [3.0] * 6, "sd": [1.0] * 6}  # fmt: skip

    held = {
        "day": "2026-12-23", "teams": ["ATL", "BOS"], "spare": -1.0, "win_per_point": 0.03,
        "players": [player(1, 0), player(2, 1), player(4, 1)],  # player 2 was traded since
        "picks": {"points": {str(y): [1.0] * 30 for y in (1, 2, 3, 4)},
                  "drafted": 1, "from": 1, "to": 2},
    }  # fmt: skip
    file = contracts_802.read((HEAD + ROWS).encode())
    pay, others = roster.salaries(file, held)
    assert others == {"ATL": 4.0, "BOS": 25.0}  # an unlisted Diop; waived money and an injury
    listed = roster.listing(held, pay, others, "a file")
    assert listed["payrolls"] == {"ATL": 44.0, "BOS": 35.0} and listed["salaries"] == "a file"
    [atl, bos] = roster.payrolls(held, pay, {2: "ATL"}, others)
    assert (atl["before"], atl["after"], bos["before"], bos["after"]) == (44, 54, 35, 25)
    assert roster.listing(held, pay)["payrolls"] == {}  # a reader's file may not be whole
    assert roster.salaries({**file, "season": 2025}, held) == ({}, {})
