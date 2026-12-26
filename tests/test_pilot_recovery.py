"""Synthetic tests of input repairs for quarantined games (#933, #935, #941, #942)."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
import pytest

from bil.data import pilot_recovery as pr
from bil.data.pilot_inputs import GameBox, PlayerBox, RawEvent, V3Game
from bil.data.pilot_normalize import Rows
from bil.data.pilot_recovery import Evidence, Inputs
from bil.data.pilot_sources import sha256_file

HOME, AWAY = 1610612738, 1610612766
GAME = GameBox("0029600001", date(1996, 11, 1), HOME, AWAY, 100, 90)


def row(num: int, kind: str, clock: str, player: int = 0, team: int = 0, *, action: str = "0",
        text: str = "", period: int = 1, second: int = 0, name: str = "") -> RawEvent:  # fmt: skip
    fields = {
        "GAME_ID": GAME.game_id,
        "EVENTNUM": str(num),
        "EVENTMSGTYPE": kind,
        "EVENTMSGACTIONTYPE": action,
        "PERIOD": str(period),
        "PCTIMESTRING": clock,
        "HOMEDESCRIPTION": text,
        "NEUTRALDESCRIPTION": "",
        "VISITORDESCRIPTION": "",
        "SCORE": "",
    }
    for n, who in ((1, player), (2, second), (3, 0)):
        fields[f"PLAYER{n}_ID"] = str(who)
        fields[f"PLAYER{n}_TEAM_ID"] = str(team) if who and team else ""
        fields[f"PLAYER{n}_NAME"] = name if n == 1 else ""
    return RawEvent(fields, [num])


def inputs(*events: RawEvent, **changes: object) -> Inputs:
    roster = {p: PlayerBox(HOME, 60_000, 0) for p in range(1, 6)}
    roster |= {p: PlayerBox(AWAY, 60_000, 0) for p in range(21, 26)}
    made = Inputs(GAME, roster, list(events), V3Game({1: (100, 90)}, Counter()))
    return replace(made, **changes)  # type: ignore[arg-type]


def numbers(events: list[RawEvent]) -> list[int]:
    return [int(e.fields["EVENTNUM"]) for e in events]


def clocks(events: list[RawEvent]) -> list[str]:
    return [e.fields["PCTIMESTRING"] for e in events]


def actions(found: Inputs) -> list[str]:
    return [e.fields["EVENTMSGACTIONTYPE"] for e in found.events]


def test_franchise_rule_only_changes_charlotte_games_before_2002() -> None:
    rebound = row(1, "4", "5:00", int(pr.NEW_ORLEANS))
    fixed = pr.franchise_ids(inputs(rebound), 1996)
    assert fixed.events[0].fields["PLAYER1_ID"] == pr.CHARLOTTE
    assert fixed.notes[0][0] == "franchise_id_alias"
    assert rebound.fields["PLAYER1_ID"] == pr.NEW_ORLEANS  # the source row is not modified

    assert pr.franchise_ids(inputs(rebound), 2002).notes == ()
    other = replace(GAME, away_id=int(pr.NEW_ORLEANS))
    assert pr.franchise_ids(inputs(rebound, game=other), 1996).notes == ()


def test_unknown_player_becomes_the_one_teammate_with_his_name() -> None:
    evidence = Evidence(names={1: "Melvin Booker", 2: "Mark Price", 3: "Joe Smith"})
    entering = row(1, "8", "5:00", 2, HOME, second=775, text="SUB: Booker FOR Price")
    fixed = pr.player_ids(inputs(entering), evidence)
    assert fixed.events[0].fields["PLAYER2_ID"] == "1"
    assert fixed.notes == (("player_id_alias", "775 is 1"),)

    # Two teammates with the name leave the row alone.
    twins = Evidence(names={1: "Melvin Booker", 3: "Devin Booker"})
    assert pr.player_ids(inputs(entering), twins).notes == ()


def test_period_markers_are_restored_at_the_full_and_zero_clocks() -> None:
    start, end = row(9, "12", "11:50"), row(8, "13", "0:01")
    shot = row(2, "2", "11:50", 1, HOME)
    fixed = pr.period_markers(inputs(start, shot, end))
    assert clocks(fixed.events) == ["12:00", "11:50", "0:00"]

    missing = pr.period_markers(inputs(shot))
    assert [e.fields["EVENTMSGTYPE"] for e in missing.events] == ["12", "2", "13"]
    assert "period 1 start missing; period 1 end missing" in missing.notes[0][1]

    good = inputs(row(1, "12", "12:00"), shot, row(3, "13", "0:00"))
    assert pr.period_markers(good) is good


def test_line_score_replaces_v3_only_when_it_ends_at_the_box_final() -> None:
    wrong = inputs(reference=V3Game({1: (40, 40), 2: (0, 0)}, Counter()))
    good = pr.official_periods(wrong, Evidence(line_score={1: (50, 45), 2: (100, 90)}))
    assert good.reference is not None
    assert good.reference.periods == {1: (50, 45), 2: (100, 90)}
    assert pr.official_periods(wrong, Evidence(line_score={1: (50, 45), 2: (99, 90)})).notes == ()


def test_box_plus_minus_is_replaced_only_when_impossible_and_v3_is_possible() -> None:
    truth = {p: 10 for p in range(1, 6)} | {p: -10 for p in range(21, 26)}
    broken = {p: PlayerBox(HOME if p < 20 else AWAY, 1, v) for p, v in truth.items()}
    broken[1] = replace(broken[1], plus_minus=7)
    fixed = pr.box_plus_minus(inputs(roster=broken), Evidence(plus_minus=truth))
    assert fixed.roster[1].plus_minus == 10
    assert fixed.notes == (("box_plus_minus_corrected", "1 7->10"),)

    also_broken = Evidence(plus_minus={**truth, 2: 9})
    assert pr.box_plus_minus(inputs(roster=broken), also_broken).notes == ()
    # A log that satisfies the identity is never replaced, even if V3 differs from it.
    whole = {p: replace(b, plus_minus=truth[p]) for p, b in broken.items()}
    assert pr.box_plus_minus(inputs(roster=whole), also_broken).notes == ()


def test_counted_no_turnover_with_a_foul_becomes_a_foul_turnover() -> None:
    foul = row(1, "6", "5:00", 1, HOME, action="1")
    counted = row(2, "5", "5:00", 1, HOME, text="Davis No Turnover (P2.T8)")
    before = row(4, "5", "8:00", 3, HOME, action="1", text="Smith Bad Pass Turnover (P1.T7)")
    assert actions(pr.labels(inputs(before, foul, counted)))[1:] == ["1", pr.FOUL_TURNOVER]
    team = row(4, "5", "8:00", HOME, action="11", text="CELTICS Turnover: Shot Clock (T#7)")
    assert actions(pr.labels(inputs(team, foul, counted)))[1:] == ["1", pr.FOUL_TURNOVER]
    # A number that does not follow the one before it is not a count.
    assert pr.labels(inputs(foul, counted)).notes == ()
    # Without the foul, or when another turnover already has that number, nothing is inferred.
    assert pr.labels(inputs(before, counted)).notes == ()
    same = row(3, "5", "4:00", 2, HOME, action="1", text="Price Bad Pass Turnover (P1.T8)")
    assert pr.labels(inputs(before, foul, counted, same)).notes == ()


def test_free_throw_codes_follow_the_trip() -> None:
    first = row(1, "3", "5:00", 1, HOME, action="10")
    second = row(2, "3", "5:00", 1, HOME, action="12")
    assert actions(pr.labels(inputs(first, second))) == ["11", "12"]
    foul = row(6, "6", "5:00", 21, AWAY, action="2", second=1)
    again = row(2, "3", "5:00", 1, HOME, action="10")
    assert actions(pr.labels(inputs(foul, first, again))) == ["2", "11", "12"]
    # Two fouls may each have given one throw.
    other = row(7, "6", "5:00", 22, AWAY, action="11")
    assert pr.labels(inputs(foul, other, first, again)).notes == ()
    # Numbered throws are sorted, and a miss keeps its rebound.
    late = row(3, "3", "5:00", 1, HOME, action="12")
    miss = row(4, "3", "5:00", 1, HOME, action="11", text="MISS Davis Free Throw 1 of 2")
    fixed = pr.labels(inputs(late, miss, row(5, "4", "5:00", HOME)))
    assert numbers(fixed.events) == [4, 5, 3]


def test_single_throw_is_a_technical_an_and_one_or_left_alone() -> None:
    technical = row(1, "6", "5:00", 21, AWAY, action="11")
    throw = row(2, "3", "5:00", 1, HOME, action="10", text="Davis Free Throw 1 of 1 (3 PTS)")
    fixed = pr.labels(inputs(technical, throw))
    assert actions(fixed)[1] == pr.TECHNICAL_THROW
    # The parser recognizes a technical by its text.
    assert "Free Throw Technical" in fixed.events[1].fields["HOMEDESCRIPTION"]

    basket = row(1, "1", "5:02", 1, HOME)
    foul = row(3, "6", "5:00", 21, AWAY, action="2")
    assert clocks(pr.labels(inputs(basket, foul, throw)).events) == ["5:00"] * 3
    assert pr.labels(inputs(foul, throw)).notes == ()
    # A basket more than three seconds away is another play.
    far = row(1, "1", "5:04", 1, HOME)
    assert pr.labels(inputs(far, foul, throw)).notes == ()


def test_and_one_is_never_taken_for_the_technical_beside_it() -> None:
    # 0021700231: the shooting foul is filed after its free throw, beside a technical.
    basket = row(1, "1", "9:13", 1, HOME)
    technical = row(2, "6", "9:13", 21, AWAY, action="11")
    throw = row(3, "3", "9:13", 1, HOME, action="10", text="Simmons Free Throw 1 of 1 (3 PTS)")
    foul = row(4, "6", "9:13", 21, AWAY, action="2", second=1)
    other = row(5, "3", "9:13", 2, HOME, action="10", text="Redick Free Throw 1 of 1 (1 PTS)")
    fixed = pr.labels(inputs(basket, technical, throw, foul, other))
    assert actions(fixed) == ["0", "11", "10", "2", pr.TECHNICAL_THROW]
    # Two throws that one technical could explain: neither is chosen.
    third = row(6, "3", "9:13", 3, HOME, action="10", text="Covington Free Throw 1 of 1 (1 PTS)")
    assert pr.labels(inputs(technical, other, third)).notes == ()


def test_delay_of_game_costs_a_free_throw_when_nothing_else_can() -> None:
    # 0021700471: a delay of game between a basket's foul and its free throw.
    basket = row(1, "1", "7:14", 1, HOME)
    foul = row(2, "6", "7:14", 21, AWAY, action="2", second=1)
    delay = row(3, "7", "7:14", AWAY, text="PISTONS Violation:Delay of game Violation")
    throw = row(4, "3", "7:14", 1, HOME, action="10", text="Porzingis Free Throw 1 of 1 (3 PTS)")
    early = row(5, "7", "9:00", AWAY, text="PISTONS Violation:Delay of game Violation")
    assert pr.labels(inputs(early, basket, foul, delay, throw)).notes == ()
    # A first delay is only a warning, so beside a foul it explains nothing.
    other = row(2, "6", "7:14", 22, AWAY, action="1", second=2)
    assert pr.labels(inputs(other, delay, throw)).notes == ()
    assert actions(pr.labels(inputs(delay, throw)))[-1] == pr.TECHNICAL_THROW
    assert actions(pr.labels(inputs(early, other, delay, throw)))[-1] == pr.TECHNICAL_THROW
    # The charged team does not shoot its own technical.
    own = row(6, "3", "7:14", 21, AWAY, action="10", text="Drummond Free Throw 1 of 1 (3 PTS)")
    assert pr.labels(inputs(early, delay, own)).notes == ()


def test_away_from_play_foul_is_a_penalty_only_when_the_throws_are_its_own() -> None:
    away = row(1, "6", "5:00", 21, AWAY, action="6")
    last = row(3, "3", "5:00", 1, HOME, action="12")
    assert actions(pr.labels(inputs(away, last))) == ["1", "12"]
    second_foul = row(2, "6", "5:00", 22, AWAY, action="2", second=1)
    assert pr.labels(inputs(away, second_foul, last)).notes == ()
    theirs = row(3, "3", "5:00", 21, AWAY, action="12")
    assert pr.labels(inputs(away, theirs)).notes == ()


def test_flagrant_and_clear_path_throws_get_their_own_codes() -> None:
    foul = row(1, "6", "5:00", 21, AWAY, action="14")
    text = "Davis Free Throw {} of 2 (3 PTS)"
    pair = [
        row(n + 1, "3", "5:00", 1, HOME, action=str(10 + n), text=text.format(n)) for n in (1, 2)
    ]
    fixed = pr.labels(inputs(foul, *pair))
    assert actions(fixed) == ["14", "18", "19"]
    # The parser reads the kind from the text.
    assert "Free Throw Flagrant 1 of 2" in fixed.events[1].fields["HOMEDESCRIPTION"]
    clear = row(1, "6", "5:00", 21, AWAY, action="9")
    assert actions(pr.labels(inputs(clear, *pair))) == ["9", "25", "26"]
    # A second foul at that clock may have given them.
    other = row(4, "6", "5:00", 22, AWAY, action="2", second=1)
    assert pr.labels(inputs(foul, other, *pair)).notes == ()


def test_held_ball_turnover_belongs_at_its_jump_ball() -> None:
    jump = row(1, "10", "5:00", 1, HOME, second=21)
    jump.fields.update(PLAYER3_ID="2", PLAYER3_TEAM_ID=str(HOME))
    lost = row(2, "5", "4:57", 21, AWAY, action="2", second=1)
    assert clocks(pr.labels(inputs(jump, lost)).events) == ["5:00", "5:00"]
    timeout = row(3, "9", "5:00")
    assert numbers(pr.labels(inputs(jump, timeout, lost)).events) == [1, 2, 3]
    # Not when the winner of the jump loses the ball, another player does, or it is a later play.
    assert pr.labels(inputs(jump, row(2, "5", "4:57", 1, HOME, action="2", second=21))).notes == ()
    assert pr.labels(inputs(jump, row(2, "5", "4:57", 22, AWAY, action="2", second=3))).notes == ()
    assert pr.labels(inputs(jump, row(2, "5", "4:53", 21, AWAY, action="2", second=3))).notes == ()
    # Naming both jumpers, it may come later; and the jump may name only the team that got it.
    both = row(2, "5", "4:51", 21, AWAY, action="2", second=1)
    assert clocks(pr.labels(inputs(jump, both)).events) == ["5:00", "5:00"]
    team = row(1, "10", "5:00", 1, HOME)
    team.fields.update(PLAYER3_ID=str(HOME))
    assert clocks(pr.labels(inputs(team, lost)).events) == ["5:00", "5:00"]
    shot = row(3, "2", "4:58", 1, HOME)
    assert pr.labels(inputs(jump, shot, lost)).notes == ()


def test_teammate_fouled_for_the_loose_ball_shoots_at_the_basket_clock() -> None:
    basket, foul = row(1, "1", "5:01", 1, HOME), row(2, "6", "5:00", 21, AWAY, action="3")
    throw = row(3, "3", "5:00", 2, HOME, action="10")
    assert clocks(pr.labels(inputs(basket, foul, throw)).events) == ["5:00"] * 3
    # Not after a personal foul, which gives no throw for a basket, or the other team's basket.
    assert pr.labels(inputs(basket, row(2, "6", "5:00", 21, AWAY, action="1"), throw)).notes == ()
    assert pr.labels(inputs(row(1, "1", "5:01", 22, AWAY), foul, throw)).notes == ()


def test_lane_violation_on_the_last_free_throw_gives_the_ball_away() -> None:
    lane = row(1, "7", "5:00", 2, HOME, action="3")
    miss = row(2, "3", "5:00", 1, HOME, action="12", text="MISS Davis Free Throw 2 of 2")
    rebound = row(3, "4", "5:00", AWAY, action="1")
    assert actions(pr.labels(inputs(lane, miss, rebound))) == ["3", "12", "0"]
    assert pr.labels(inputs(miss, rebound)).notes == ()
    first = row(2, "3", "5:00", 1, HOME, action="11", text="MISS Davis Free Throw 1 of 2")
    assert pr.labels(inputs(lane, first, rebound)).notes == ()
    assert pr.labels(inputs(lane, miss, row(3, "4", "5:00", HOME, action="1"))).notes == ()


def test_take_foul_with_one_throw_is_a_transition_take() -> None:
    take = row(1, "6", "5:00", 21, AWAY, action="28")
    throw = row(2, "3", "5:00", 1, HOME, action="10")
    assert actions(pr.labels(inputs(take, throw))) == ["31", "10"]
    pair = [row(n, "3", "5:00", 1, HOME, action=str(9 + n)) for n in (2, 3)]
    assert pr.labels(inputs(take, *pair)).notes == ()
    basket = row(3, "1", "5:01", 1, HOME)
    assert "31" not in actions(pr.labels(inputs(basket, take, throw)))


def test_tellings_agree_unless_the_ball_plays_or_players_differ() -> None:
    def telling(offense: str = "a", plays: str = "12", **played: int) -> pr.Telling:
        fives = {(k, "w"): v for k, v in played.items()}
        return pr.Telling(1, offense, "accepted", frozenset(plays), fives, {})

    both, known = telling(x=9000, y=8000), set("12")
    # A substitution's clock may be moved by a second or two.
    assert both.agrees(telling(x=8000, y=9000), known)
    assert not both.agrees(telling(z=17_000), known)
    assert not both.agrees(telling(x=17_000), known)
    assert not both.agrees(telling(), known)
    one = telling(x=17_000)
    assert one.agrees(telling(), known)  # no time passed in the other
    assert one.agrees(telling(x=12_000), known)  # the same players throughout
    assert not one.agrees(telling("b", x=17_000), known)
    # A play that only one reconstruction has decides nothing.
    assert one.agrees(telling(plays="123", x=17_000), known)
    assert not one.agrees(telling(plays="1", x=17_000), known)


def test_shot_clock_violation_shows_who_kept_the_ball() -> None:
    miss = row(1, "2", "5:00", 1, HOME)
    rebound = row(2, "4", "4:59", AWAY)
    ran_out = row(3, "5", "4:58", HOME, action="11")
    fixed = pr.labels(inputs(miss, rebound, ran_out))
    assert fixed.events[1].fields["PLAYER1_ID"] == str(HOME)
    # A player's rebound, or another play in between, is not second-guessed.
    assert pr.labels(inputs(miss, row(2, "4", "4:59", 21, AWAY), ran_out)).notes == ()
    shot = row(4, "2", "4:58", 21, AWAY)
    assert pr.labels(inputs(miss, rebound, shot, ran_out)).notes == ()


def test_entry_order_moves_clocks_within_the_limit_only() -> None:
    rows = [row(1, "2", "5:00", 1, HOME), row(3, "1", "4:50", 21, AWAY), row(2, "4", "4:48", 21)]
    moved, notes = pr.entry_order(rows, 3)
    assert numbers(moved) == [1, 2, 3]
    assert clocks(moved)[1] in ("4:50", "4:48") and notes
    ordered = [int(c.split(":")[0]) * 60 + int(c.split(":")[1]) for c in clocks(moved)]
    assert ordered == sorted(ordered, reverse=True)
    # Beyond the limit the row was entered late: it keeps its clock and its place in time.
    late = [row(1, "2", "5:00", 1, HOME), row(9, "1", "4:50", 21, AWAY), row(2, "4", "1:00", 21),
            row(3, "2", "4:00", 1, HOME), row(4, "2", "3:00", 1, HOME)]  # fmt: skip
    kept, _ = pr.entry_order(late, 3)
    assert dict(zip(numbers(kept), clocks(kept), strict=True))[2] == "1:00"
    # data.nba.com's sequence can be followed instead.
    assert numbers(pr.entry_order(rows, 24, {1: 10, 2: 30, 3: 20})[0]) == [1, 3, 2]


def test_rebound_goes_behind_the_miss_entered_before_it() -> None:
    lane = row(2, "7", "5:00", 21, AWAY)
    rows = [row(1, "2", "5:00", 1, HOME), lane, row(3, "4", "5:00", 21, AWAY)]
    assert numbers(pr.attach_rebounds(rows, 3)[0]) == [1, 2, 3]
    assert numbers(pr.attach_rebounds(rows, 3, strict=True)[0]) == [1, 3, 2]
    # A team rebound with no miss left is a dead ball; a player's rebound is never dropped.
    team, player = row(4, "4", "3:00", HOME), row(5, "4", "2:00", 1, HOME)
    assert numbers(pr.attach_rebounds([team, player], 3, strict=True)[0]) == [5]


def built(accepted: bool, statuses: tuple[str, ...] = (), offense: str = "a") -> Rows:
    return {
        "game_review": [{"game_id": GAME.game_id, "accepted": accepted, "strata": []}],
        "quality_issue": [],
        "possession": [
            {"possession_seq": n, "period": 1, "start_seq": n, "end_seq": n + 1, "status": s,
             "offense_team_id": offense}
            for n, s in enumerate(statuses, 1)
        ],
        "event": [
            {"seq": n, "kind": "shot", "source_event_id": str(n), "elapsed_ms": 10_000 * n}
            for n in range(1, len(statuses) + 2)
        ],
        "stint": [
            {"period": 1, "stint_seq": 1, "start_seq": 1, "home_lineup_id": "h", "away_lineup_id": "w",
             "start_elapsed_ms": 0, "end_elapsed_ms": 720_000}
        ],
        "lineup": [
            {"lineup_id": "h", "team_id": str(HOME), "player_ids": ["1", "2", "3", "4", "5"]},
            {"lineup_id": "w", "team_id": str(AWAY), "player_ids": ["21", "22", "23", "24", "25"]},
        ],
        "score_allocation": [
            {"possession_seq": n, "possession_reason": "control_possession", "seq": n,
             "credited_stint_seq": 1}
            for n in range(1, len(statuses) + 1)
        ],
    }  # fmt: skip


OUT_OF_ORDER = inputs(
    row(1, "12", "12:00"),
    row(3, "4", "11:40", 21, AWAY),
    row(2, "2", "11:39", 1, HOME),
    row(4, "13", "0:00"),
)


def test_clean_game_is_built_once_and_left_alone() -> None:
    calls: list[Inputs] = []
    first = built(True, ("accepted",))
    assert pr.recover(OUT_OF_ORDER, Evidence(), 2003, lambda i: calls.append(i) or first) is first
    assert calls == [OUT_OF_ORDER]
    assert first["quality_issue"] == []


def test_failed_game_takes_the_order_with_fewest_contradictions() -> None:
    def build(given: Inputs) -> Rows:
        if given is OUT_OF_ORDER:
            return built(False)
        sorted_by_entry = numbers(given.events) == [1, 2, 3, 4]
        return built(True, ("accepted",) if sorted_by_entry else ("unresolved",))

    rows = pr.recover(OUT_OF_ORDER, Evidence(), 2003, build)
    assert rows["possession"][0]["status"] == "accepted"
    assert rows["game_review"][0]["strata"] == ["event_order_repair"]
    assert rows["quality_issue"][0]["severity"] == "warning"


def test_orders_that_pass_equally_leave_their_differences_unresolved() -> None:
    # Either the violation was entered first, or the rebound belongs next to the miss.
    tied = inputs(
        row(1, "12", "12:00"),
        row(3, "2", "11:40", 1, HOME),
        row(2, "7", "11:40", 21, AWAY),
        row(4, "4", "11:40", 21, AWAY),
        row(5, "13", "0:00"),
    )

    def build(given: Inputs) -> Rows:
        if given is tied:
            return built(False)
        return built(True, ("accepted",), "a" if numbers(given.events)[1] == 2 else "b")

    rows = pr.recover(tied, Evidence(), 2003, build)
    assert rows["possession"][0]["status"] == "unresolved"
    assert rows["score_allocation"][0] == {
        "possession_seq": None,
        "possession_reason": "unresolved",
        "seq": 1,
        "credited_stint_seq": 1,
    }
    assert "event_order_disputed" in rows["game_review"][0]["strata"]

    # data.nba.com's own sequence settles it.
    known = Evidence(order={3: 1, 4: 2, 2: 3})
    settled = pr.recover(tied, known, 2017, build)
    assert settled["possession"][0]["status"] == "accepted"
    assert settled["possession"][0]["offense_team_id"] == "b"


def test_a_contradiction_elsewhere_settles_nothing() -> None:
    tied = inputs(
        row(1, "12", "12:00"),
        row(3, "2", "11:40", 1, HOME),
        row(2, "7", "11:40", 21, AWAY),
        row(4, "4", "11:40", 21, AWAY),
        row(5, "13", "0:00"),
    )

    def build(given: Inputs) -> Rows:
        if given is tied:
            return built(False)
        if numbers(given.events)[1] == 2:
            return built(True, ("accepted", "accepted"), "a")
        rows = built(True, ("accepted", "unresolved"), "b")
        rows["possession"][1]["offense_team_id"] = "a"
        return rows

    # The order data.nba.com supports has one more contradiction, in the second possession.
    rows = pr.recover(tied, Evidence(order={3: 1, 4: 2, 2: 3}), 2017, build)
    assert [p["status"] for p in rows["possession"]] == ["unresolved", "accepted"]
    assert "event_order_disputed" in rows["game_review"][0]["strata"]


def test_an_unresolved_neighbour_hides_no_resolved_contradiction() -> None:
    def told(contradictions: int, *possessions: tuple[int, int, str, str]) -> pr.Candidate:
        rows = built(True, ("accepted", "accepted", "accepted"))
        rows["possession"] = [
            {"possession_seq": n, "period": 1, "start_seq": a, "end_seq": b,
             "offense_team_id": team, "status": status}
            for n, (a, b, team, status) in enumerate(possessions, 1)
        ]  # fmt: skip
        rows["score_allocation"] = []
        return pr.Candidate(contradictions, 0, rows, OUT_OF_ORDER)

    chosen = told(0, (1, 3, "a", "accepted"))
    # Event 1 is said to be the other team's: a dispute, though event 2 is unresolved there.
    assert pr._disputed(chosen, told(1, (1, 2, "b", "accepted"), (2, 3, "a", "unresolved")), {})
    # Where all it resolves agrees, its unresolved rest is no claim.
    same = told(1, (1, 2, "a", "accepted"), (2, 3, "a", "unresolved"))
    assert not pr._disputed(chosen, same, {})
    # The same team and plays, but the score of event 1 for other lineups: a claim.
    for candidate, stint in ((chosen, 1), (same, 2)):
        candidate.rows["stint"] = [
            {"period": 1, "stint_seq": n, "start_seq": 1, "home_lineup_id": five,
             "away_lineup_id": "w", "start_elapsed_ms": 0, "end_elapsed_ms": 1}
            for n, five in ((1, "h"), (2, "i"))
        ]  # fmt: skip
        candidate.rows["score_allocation"] = [
            {"seq": 1, "possession_seq": 1, "credited_stint_seq": stint}
        ]
    assert pr._disputed(chosen, same, {})
    # A resolved possession that reaches past the chosen one is a claim.
    wide = told(1, (1, 2, "a", "unresolved"), (2, 4, "a", "accepted"))
    assert pr._disputed(chosen, wide, {})


def test_tellings_must_agree_on_lineups_and_credit() -> None:
    plays = frozenset({"1"})

    def told(first: int, second: int, credited: str = "x") -> pr.Telling:
        played = {("h", "w"): first, ("i", "w"): second}
        return pr.Telling(1, "a", "accepted", plays, played, {"1": credited})

    assert told(19_000, 1_000).agrees(told(18_000, 2_000), plays)
    assert not told(19_000, 1_000).agrees(told(1_000, 19_000), plays)
    assert not told(19_000, 1_000).agrees(told(19_000, 1_000, "y"), plays)
    # A score that one of them gives to no possession is a difference too.
    unscored = pr.Telling(1, "a", "accepted", plays, {("h", "w"): 20_000}, {})
    assert not told(19_000, 1_000).agrees(unscored, plays)


def test_line_score_repair_keeps_what_v3_said() -> None:
    # 0022600101: V3's fourth period ends 106-111, the game 108-111.
    filed = V3Game({1: (54, 60), 2: (106, 111)}, Counter())
    used = V3Game({1: (54, 60), 2: (108, 111)}, Counter())
    rows = pr._annotate(built(True), [("official_line_score", "")], filed, used)
    review = rows["game_review"][0]
    assert review["v3_box_final_match"] is False
    assert review["v3_periods_match"] is False
    assert review["v3_periods_reconciled"] == 1


def test_orders_report_the_clock_change_they_make() -> None:
    # 0020000002: the rebound follows its miss only at a clock one second later.
    rows = inputs(
        row(1, "12", "12:00"),
        row(3, "4", "0:06", 21, AWAY),
        row(2, "2", "0:05", 1, HOME),
        row(4, "13", "0:00"),
    )
    found = pr.orders(rows)
    assert found[0][0] == 1
    assert "clocks moved at most 1 s: 3 6->5 after 2" in found[0][1].notes[0][1]


def test_game_that_never_passes_keeps_its_first_failure() -> None:
    first = built(False)
    results = iter([first])
    rows = pr.recover(OUT_OF_ORDER, Evidence(), 2003, lambda _: next(results, built(False)))
    assert rows is first


def test_repair_must_start_periods_with_the_listed_players() -> None:
    def build(given: Inputs) -> Rows:
        return built(given is not OUT_OF_ORDER, ("accepted",))

    good = Evidence(period_start={(1, HOME): frozenset({1, 2, 3, 4, 5, 6})})
    bad = Evidence(period_start={(1, HOME): frozenset({1, 2, 3, 4, 6})})
    assert pr.recover(OUT_OF_ORDER, good, 2003, build)["game_review"][0]["accepted"]
    assert not pr.recover(OUT_OF_ORDER, bad, 2003, build)["game_review"][0]["accepted"]


def test_check_verifies_box_corrections_without_touching_the_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output, snapshot = tmp_path / "out", tmp_path / "snap"
    output.mkdir()
    snapshot.mkdir()
    (snapshot / "snapshot.json").write_text("{}")
    log = snapshot / pr.BOX_LOG
    # Home won 6-4, so its values must sum to 10. The log's sum to 9.
    logged = [(1, HOME, 4, 6), (2, HOME, 5, 0), (21, AWAY, -10, 4)]
    values = ", ".join(f"('0029600001', {p}, {t}, {v}, {n})" for p, t, v, n in logged)
    duckdb.sql(
        f"SELECT * FROM (VALUES {values}) AS t(game_id, player_id, team_id, plus_minus, pts)"
    ).write_parquet(str(log))
    raw = log.read_bytes()
    box = {1: 4, 2: 6, 21: -10}
    monkeypatch.setattr(
        pr, "load_evidence", lambda _, games: {g: Evidence(plus_minus=box) for g in games}
    )

    def manifest(*details: str) -> None:
        games = [{"game_id": "0029600001", "code": pr.BOX_CORRECTED, "detail": d} for d in details]
        recovery = {"games": games, "evidence": {"box": sha256_file(tmp_path / "box.parquet")}}
        (output / "manifest.json").write_text(json.dumps({"recovery": recovery}))

    (tmp_path / "box.parquet").write_bytes(b"first")
    manifest()
    with pr.corrected_snapshot(output, snapshot) as same:
        assert same == snapshot

    manifest("2 5->6")
    with pytest.raises(ValueError, match="needs the mirror"):
        pr.corrected_snapshot(output, snapshot).__enter__()
    with pr.corrected_snapshot(output, snapshot, tmp_path) as overlay:
        query = f"SELECT player_id, plus_minus FROM '{overlay / pr.BOX_LOG}' ORDER BY 1"
        assert duckdb.sql(query).fetchall() == [(1, 4), (2, 6), (21, -10)]
        assert (overlay / "snapshot.json").exists()
    assert log.read_bytes() == raw

    # The manifest's word is not evidence: the mirror and the identity decide.
    manifest("2 5->7")
    with pytest.raises(ValueError, match="not the mirror's"):
        pr.corrected_snapshot(output, snapshot, tmp_path).__enter__()
    box[2] = 7
    with pytest.raises(ValueError, match="not justified"):
        pr.corrected_snapshot(output, snapshot, tmp_path).__enter__()

    # Other tables than the build's are refused.
    (tmp_path / "box.parquet").write_bytes(b"rebuilt")
    with pytest.raises(ValueError, match="not the ones"):
        pr.corrected_snapshot(output, snapshot, tmp_path).__enter__()


def test_dead_ball_presub_fallback_only_runs_when_strict_fails_and_is_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery enables dead_ball_box_credit only after strict attempts fail, and verifies it."""
    seen_flags: list[bool] = []

    def build_fail_until_dead_ball(given: Inputs) -> Rows:
        seen_flags.append(given.dead_ball_box_credit)
        if not given.dead_ball_box_credit:
            return built(False)
        rows = built(True, ("accepted",))
        rows["score_allocation"][0]["attribution_rule"] = "dead_ball_presub_box_credit"
        return rows

    rows = pr.recover(OUT_OF_ORDER, Evidence(), 2003, build_fail_until_dead_ball)
    assert seen_flags[0] is False and True in seen_flags
    assert pr.DEAD_BALL_PRESUB in rows["game_review"][0]["strata"]

    # If a strict attempt already passes, dead_ball_box_credit is never tried.
    strict_flags: list[bool] = []

    def build_strict_passes(given: Inputs) -> Rows:
        strict_flags.append(given.dead_ball_box_credit)
        return built(True, ("accepted",)) if given is not OUT_OF_ORDER else built(False)

    strict_rows = pr.recover(OUT_OF_ORDER, Evidence(), 2003, build_strict_passes)
    assert strict_rows["game_review"][0]["accepted"] is True
    assert strict_flags and all(flag is False for flag in strict_flags)

    # check_recovered_build verifies every credited_lineup_contains_shooter row against
    # manifest listing, unassigned_dead_ball, dead_ball_presub_box_credit, and earlier stint.
    output = tmp_path / "out"
    output.mkdir()
    duckdb.sql(
        "SELECT '0040200141' AS game_id, '100' AS home_team_id, '200' AS away_team_id"
    ).write_parquet(str(output / "game.parquet"))
    duckdb.sql(
        "SELECT * FROM (VALUES "
        "('0040200141', 'h1', '100', ['1','2','3','4','5']), "
        "('0040200141', 'h2', '100', ['1','2','3','4','6']), "
        "('0040200141', 'a1', '200', ['21','22','23','24','25'])"
        ") AS t(game_id, lineup_id, team_id, player_ids)"
    ).write_parquet(str(output / "lineup.parquet"))
    duckdb.sql(
        "SELECT * FROM (VALUES "
        "('0040200141', 1, 1, 2, 'h1', 'a1'), "
        "('0040200141', 2, 2, 4, 'h2', 'a1')"
        ") AS t(game_id, stint_seq, start_seq, end_seq, home_lineup_id, away_lineup_id)"
    ).write_parquet(str(output / "stint.parquet"))
    duckdb.sql(
        "SELECT '0040200141' AS game_id, 2 AS seq, 'shooter' AS role, '6' AS player_id"
    ).write_parquet(str(output / "event_actor.parquet"))

    def write_alloc(stint_seq: int, reason: str, rule: str, listed: bool = True) -> dict[str, int]:
        duckdb.sql(
            f"SELECT '0040200141' AS game_id, 2 AS seq, '100' AS scoring_team_id, "
            f"{stint_seq} AS credited_stint_seq, '{reason}' AS possession_reason, "
            f"'{rule}' AS attribution_rule"
        ).write_parquet(str(output / "score_allocation.parquet"))
        games = (
            [{"game_id": "0040200141", "code": pr.DEAD_BALL_PRESUB, "detail": "1"}]
            if listed
            else []
        )
        (output / "manifest.json").write_text(json.dumps({"recovery": {"games": games}}))
        monkeypatch.setattr(
            "bil.data.pilot_check.check_build",
            lambda *_, **__: {"credited_lineup_contains_shooter": 1, "shooters_on_court": 0},
        )
        return pr.check_recovered_build(output, tmp_path)

    # Valid pre-sub dead-ball credit (stint 1 < own stint 2) passes cleanly.
    ok = write_alloc(1, "unassigned_dead_ball", "dead_ball_presub_box_credit", listed=True)
    assert ok["credited_lineup_contains_shooter"] == 0
    assert ok["dead_ball_presub_credits_valid"] == 0

    # Non-dead-ball, wrong rule, unlisted game, or non-earlier stint all remain flagged!
    assert (
        write_alloc(1, "control_possession", "dead_ball_presub_box_credit")[
            "credited_lineup_contains_shooter"
        ]
        == 1
    )
    assert (
        write_alloc(1, "unassigned_dead_ball", "same_clock_box_credit")[
            "credited_lineup_contains_shooter"
        ]
        == 1
    )
    assert (
        write_alloc(1, "unassigned_dead_ball", "dead_ball_presub_box_credit", listed=False)[
            "credited_lineup_contains_shooter"
        ]
        == 1
    )
    assert (
        write_alloc(2, "unassigned_dead_ball", "dead_ball_presub_box_credit")[
            "credited_lineup_contains_shooter"
        ]
        == 1
    )
