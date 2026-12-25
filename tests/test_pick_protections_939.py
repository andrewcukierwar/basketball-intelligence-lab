"""Traded first-round picks and their protections (#939)."""

from __future__ import annotations

import json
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
    assert (owed["to_team_id"], owed["protected_through"]) == (HOUSTON, 10)
    assert json.loads(owed["terms"]) == {"2024": [11, 30], "2025": [9, 30]}
    assert swap["swap"] and not swap["protected"]
    # The day stands in the row above, and the pick is Utah's though Houston gave it.
    assert (other["day"], other["to_team_id"]) == (date(2023, 2, 7), BOSTON)
    assert (other["own_team_id"], other["from_team_id"], other["protected"]) == (
        UTAH,
        HOUSTON,
        False,
    )


FREE = pp.FREE


@pytest.mark.parametrize(
    ("draft", "body", "note", "due"),
    [
        (2014, "2014 lottery-protected first-round pick", "", {2014: (15, 30)}),
        (2013, "2013 Top-3 protected first round pick", "", {2013: (4, 30)}),
        (2015, "2015 protected first-round pick", "", {2015: None}),
        (2015, "2015 unprotected first-round pick", "", {2015: FREE}),
        # Only a middle range goes, and the other year has no protection (Indiana to the Clippers)
        (2026, "2026 first-round pick", "Los Angeles will receive the pick if No. 5–9. If the pick does not "
         "convey, they will receive Indiana's 2031 first-round pick.", {2026: (5, 9), 2031: FREE}),
        # The other team gets the top of the draft (Lakers to New Orleans)
        (2021, "2021 LAL protected first-round pick", "New Orleans will receive the pick if it's No. 1-7, else "
         "they will receive the Lakers' pick in 2022. Conveyed in 2022.", {2021: (1, 7), 2022: FREE}),
        (2025, "2025 CHA protected first-round pick", "If the Charlotte pick is No. 1–14, Sacramento will instead "
         "receive the Hornets' 2026 and 2027 second-round picks.", {2025: (15, 30)}),
        (2017, "2017 New Orleans protected 1st-round pick", "Sacramento will receive New Orleans' pick if it is "
         "#4-30. If the Kings do not receive the Pelicans' pick in 2017, they will receive New Orleans' first-round "
         "pick if it's #2-30 in 2018, 2019, or 2020; if it hasn't been conveyed by 2020, Sacramento will get New "
         "Orleans' first-round pick in 2021.",
         {2017: (4, 30), 2018: (2, 30), 2019: (2, 30), 2020: (2, 30), 2021: FREE}),
        (2023, "2023 MIA protected first-round pick", "Oklahoma City will receive the pick if it's No. 15-30, else it "
         "will roll over with the same condition through 2025 and become unprotected in 2026.",
         {2023: (15, 30), 2024: (15, 30), 2025: (15, 30), 2026: FREE}),
        # Another team's pick, and years that only tell what happened
        (2022, "2022 protected first-round pick", "Portland will receive the pick if it is No. 5–14; if the pick is "
         "not conveyed, Portland will instead receive Milwaukee's 2025 first-round pick if No. 5–30.", {2022: (5, 14)}),
        (2020, "2020 BKN protected first-round pick", "Atlanta traded this pick to Minnesota on February 5, 2020.",
         {2020: None}),
    ],
)  # fmt: skip
def test_terms_of_real_notes(draft: int, body: str, note: str, due: dict[int, Any]) -> None:
    assert pp.terms(draft, None if "Lakers" in note else pp.CODES["IND"] if "Indiana" in note
                    else pp.CODES["NOP"], body, note) == due  # fmt: skip


def one(line: str, *others: int) -> dict[str, Any]:
    (row,) = pp.pick(line, date(2022, 2, 9), HOUSTON, others)
    return row


def test_a_pick_from_a_pool_is_nobodys_own() -> None:
    note = "{{refn|group=a|The least favorable of the picks originally belonging to Houston and Utah; Utah's No. 1–10.}}"
    row = one("2024 first-round pick" + note, BOSTON)
    assert row["pool"] and row["own_team_id"] is None and not row["protected"]


def test_cash_is_no_pick_and_changes_to_a_pick_are_marked() -> None:
    cash = "Cash (was going to receive 2007 1st round pick, but it was lottery protected)"
    assert list(pp.pick(cash, date(2004, 8, 4), HOUSTON, [BOSTON])) == []
    removed = one("removal of protection on 2022 UTA first-round pick", UTAH)
    assert (removed["changes_draft"], removed["protected"]) == (2022, False)
    later = one("2023 UTA protected first-round pick deferred to 2025{{refn|group=a|Houston will now receive the "
                "pick in 2025 if it is No. 15–30, otherwise they will receive Utah's 2026 unprotected first-round pick.}}", UTAH)  # noqa: E501  # fmt: skip
    assert (later["changes_draft"], json.loads(later["terms"])) == (
        2023,
        {"2025": [15, 30], "2026": [1, 30]},
    )


def test_los_angeles_as_giver_is_the_one_in_the_trade() -> None:
    lakers = pp.CODES["LAL"]
    row = one("2027 LAL first-round pick (from Los Angeles)", lakers, UTAH)
    assert row["from_team_id"] == lakers


def trade(
    day: str, to: int, by: int, due: dict[int, Any], changes: int | None = None
) -> dict[str, Any]:
    return {
        "day": date.fromisoformat(day), "draft": min(due), "to_team_id": to, "from_team_id": by,
        "own_team_id": UTAH, "swap": False, "changes_draft": changes, "terms": json.dumps(due), "note": "",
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


TOP10 = (11, 30)


def test_a_protection_rolls_over_only_while_the_team_keeps_its_pick() -> None:
    owed = trade("2021-07-30", HOUSTON, UTAH, dict.fromkeys((2022, 2023, 2024, 2025), TOP10))
    assert states(owed) == dict.fromkeys((2022, 2023, 2024, 2025), "protected")
    assert states(owed, kept=(2022,)) == dict.fromkeys((2022, 2023), "protected")
    last = trade("2021-07-30", HOUSTON, UTAH, {2022: TOP10, 2023: FREE})
    assert states(last) == {2022: "protected", 2023: "traded"}
    # Years without an obligation stay the team's own
    assert states(trade("2021-07-30", HOUSTON, UTAH, {2022: TOP10, 2024: TOP10})) == dict.fromkeys(
        (2022, 2024), "protected"
    )


def test_only_trades_before_march_count_and_a_pick_can_come_back() -> None:
    assert states(trade("2023-02-28", HOUSTON, UTAH, {2023: FREE})) == {2023: "traded"}
    for day in ("2023-03-01", "2023-03-02"):
        assert states(trade(day, HOUSTON, UTAH, {2023: FREE})) == {}
    owed = trade("2021-07-30", HOUSTON, UTAH, {2023: TOP10, 2024: TOP10})
    assert states(owed, trade("2022-07-01", UTAH, HOUSTON, {2023: FREE})) == {}
    onward = trade("2022-07-01", BOSTON, HOUSTON, {2023: FREE})  # Houston sells it on
    assert states(owed, onward) == dict.fromkeys((2023, 2024), "protected")


def test_a_change_replaces_the_earlier_terms() -> None:
    owed = trade("2021-07-30", HOUSTON, UTAH, dict.fromkeys((2022, 2023, 2024, 2025), TOP10))
    put_off = trade("2022-02-09", HOUSTON, UTAH, {2025: TOP10, 2026: FREE}, changes=2022)
    assert states(owed, put_off, kept=(2022, 2023, 2024, 2025)) == {
        2025: "protected",
        2026: "traded",
    }
    assert states(owed, trade("2021-11-18", HOUSTON, UTAH, {2022: FREE}, changes=2022)) == {
        2022: "traded"
    }


def test_a_spring_does_not_look_at_its_own_draft() -> None:
    owed = trade("2021-07-30", HOUSTON, UTAH, dict.fromkeys((2022, 2023), TOP10))
    until = [
        {k: v for k, v in states(owed, kept=k).items() if k == 2022}
        for k in ((), (2022,), (2022, 2023))
    ]
    assert until == [{2022: "protected"}] * 3


def test_the_picks_dallas_owed_new_york_are_read_by_hand() -> None:
    dallas, york = pp.CODES["DAL"], pp.CODES["NYK"]
    ledger = [{"draft": y, "own_team_id": dallas, "holder_team_id": york if y in (2021, 2024) else dallas}
              for y in range(2019, 2027)]  # fmt: skip
    found = {s["draft"]: s["goes_from"] for s in pp.spring(list(pp.by_hand()), ledger)
             if s["team_id"] == dallas and s["traded"]}  # fmt: skip
    assert found == {2021: 1, 2023: 11, 2024: 11}
