"""Traded first-round picks and their protections (#939)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from bil.data import pick_protections_939 as pp
from bil.data.draft_picks_939 import TEAMS

UTAH, HOUSTON, BOSTON = TEAMS["Utah"], TEAMS["Houston"], TEAMS["Boston"]
PAGE = """
===Trades===
{|
!colspan=4|July
|-
|rowspan=2|{{dts|July 30}}
|To [[Utah Jazz]]<hr/>
*[[Ann Lee]]
|To '''[[Houston Rockets]]'''<hr/>
|-
|To [[Utah Jazz]]<hr/>
*[[Ann Lee]]
|To [[Houston Rockets]]<hr/>
*2024 protected first-round pick{{refn|group=a|Houston will receive the pick if it is No. 11–30 in 2024, in 2025 if No. 9–30; otherwise Utah's 2026 second-round pick.}}
*2025 first-round pick swap right
*Future first-round pick
|-
|February 7<ref>x</ref>
|colspan=2|Three-team trade
|-
|To [[Boston Celtics]]<hr/>
*2023 UTA first-round pick (from Houston)
*Draft rights to [[Bo Ray]] (2023 first-round pick)
|To [[Houston Rockets]]<hr/>
|To [[Miami Heat]]<hr/>
|}
===Free agents===
*2024 first-round pick
"""


def test_a_page_gives_each_dated_pick_with_its_day_and_range() -> None:
    owed, swap, other = pp.trades(2022, PAGE.replace("To '''[[Houston Rockets]]'''<hr/>", ""))
    assert (owed["day"], owed["draft"], owed["own_team_id"]) == (date(2022, 7, 30), 2024, UTAH)
    assert (owed["to_team_id"], owed["protected_through"], owed["years"]) == (
        HOUSTON,
        10,
        [2024, 2025],
    )
    assert swap["swap"] and not swap["protected"]
    # The day stands in the row above, and the pick is Utah's though Houston gave it.
    assert (other["day"], other["to_team_id"]) == (date(2023, 2, 7), BOSTON)
    assert (other["own_team_id"], other["from_team_id"], other["protected"]) == (
        UTAH,
        HOUSTON,
        False,
    )


@pytest.mark.parametrize(
    ("text", "last"),
    [("lottery-protected first-round pick", 14), ("receive the pick if it's No. 15-30, else", 14),
     ("protected No. 1–4", 4), ("top-three protected", 3), ("top-10 protected", 10),
     ("protected first-round pick", None), ("first-round pick", None)],
)  # fmt: skip
def test_ranges(text: str, last: int | None) -> None:
    assert pp.protected_through(text) == last


def trade(
    day: str, draft: int, to: int, by: int, years: list[int], note: str = ""
) -> dict[str, Any]:
    return {
        "day": date.fromisoformat(day), "draft": draft, "to_team_id": to, "from_team_id": by,
        "own_team_id": UTAH, "swap": False, "protected": bool(years), "protected_through": 10 if years else None,
        "years": years, "note": note,
    }  # fmt: skip


def states(*rows: dict[str, Any], kept: tuple[int, ...] = (2022, 2023, 2024)) -> dict[int, str]:
    ledger = [
        {"draft": y, "own_team_id": UTAH, "holder_team_id": UTAH if y in kept else HOUSTON}
        for y in range(2020, 2027)
    ]
    return {
        s["draft"]: "protected" if s["protected"] else "traded"
        for s in pp.spring(rows, ledger) if s["team_id"] == UTAH and s["traded"]
    }  # fmt: skip


def test_a_protection_rolls_over_only_while_the_team_keeps_its_pick() -> None:
    owed = trade("2021-07-30", 2022, HOUSTON, UTAH, [2022, 2023, 2024, 2025])
    assert states(owed) == dict.fromkeys((2022, 2023, 2024, 2025), "protected")
    assert states(owed, kept=(2022,)) == dict.fromkeys((2022, 2023), "protected")
    last = trade("2021-07-30", 2022, HOUSTON, UTAH, [2022, 2023], "unprotected in 2023")
    assert states(last) == {2022: "protected", 2023: "traded"}


def test_only_trades_before_march_count_and_a_pick_can_come_back() -> None:
    owed = trade("2021-07-30", 2023, HOUSTON, UTAH, [2023, 2024])
    assert states(trade("2023-03-02", 2023, HOUSTON, UTAH, [])) == {}
    assert states(owed, trade("2022-07-01", 2023, UTAH, HOUSTON, [])) == {}
    onward = trade("2022-07-01", 2023, BOSTON, HOUSTON, [])  # Houston sells it on
    assert states(owed, onward) == dict.fromkeys((2023, 2024), "protected")
