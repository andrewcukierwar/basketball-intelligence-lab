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
from bil.data.pilot_normalize import CreditChoice, Rows, TimedEvent, choose_box_credits
from bil.data.pilot_recovery import Evidence, Inputs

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
    assert actions(pr.labels(inputs(foul, counted))) == ["1", pr.FOUL_TURNOVER]
    # Without the foul, or when another turnover already has that number, nothing is inferred.
    assert pr.labels(inputs(counted)).notes == ()
    same = row(3, "5", "4:00", 2, HOME, action="1", text="Price Bad Pass Turnover (P1.T8)")
    assert pr.labels(inputs(foul, counted, same)).notes == ()


def test_free_throw_codes_follow_the_trip() -> None:
    first = row(1, "3", "5:00", 1, HOME, action="10")
    second = row(2, "3", "5:00", 1, HOME, action="12")
    assert actions(pr.labels(inputs(first, second))) == ["11", "12"]
    assert actions(pr.labels(inputs(first, row(2, "3", "5:00", 1, HOME, action="10")))) == [
        "11",
        "12",
    ]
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
            {"seq": n, "kind": "shot", "source_event_id": str(n)}
            for n in range(1, len(statuses) + 1)
        ],
        "stint": [
            {"period": 1, "start_seq": 1, "home_lineup_id": "h", "away_lineup_id": "w"}
        ],
        "lineup": [
            {"lineup_id": "h", "team_id": str(HOME), "player_ids": ["1", "2", "3", "4", "5"]},
            {"lineup_id": "w", "team_id": str(AWAY), "player_ids": ["21", "22", "23", "24", "25"]},
        ],
        "score_allocation": [
            {"possession_seq": n, "possession_reason": "control_possession"}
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
    }
    assert "event_order_disputed" in rows["game_review"][0]["strata"]

    # data.nba.com's own sequence settles it.
    known = Evidence(order={3: 1, 4: 2, 2: 3})
    settled = pr.recover(tied, known, 2017, build)
    assert settled["possession"][0]["status"] == "accepted"
    assert settled["possession"][0]["offense_team_id"] == "b"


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


class Scored:
    """The parts of a parser event that credit search reads."""

    def __init__(self, number: int) -> None:
        self.event_num, self.period = number, 1


def test_credit_ties_and_credits_without_the_shooter() -> None:
    rival = (21, 22, 23, 24, 25)
    before, after = ((1, 2, 3, 4, 5), rival), ((1, 2, 3, 4, 6), rival)

    def state(number: int, clock: int, lineup: tuple[tuple[int, ...], ...]) -> TimedEvent:
        return TimedEvent(Scored(number), number, clock, 720_000 - clock, lineup)  # type: ignore[arg-type]

    def choice(index: int, clock: int, *, benched: bool = False) -> CreditChoice:
        now, other = state(index, clock, before), state(index + 10, clock, after)
        return CreditChoice(
            index, 0, 1, now, (now,) if benched else (now, other), (other,) if benched else ()
        )

    pm = Counter({5: 2, 6: 0})
    roster = {5: PlayerBox(HOME, 0, 1), 6: PlayerBox(HOME, 0, 1)}
    tied: set[int] = set()
    pair = [choice(0, 600_000), choice(1, 500_000)]
    assert choose_box_credits(pm, roster, pair, tied)[0][0].allocation == 0
    assert tied == {0, 1}

    lone = [choice(0, 600_000, benched=True)]
    with pytest.raises(Exception, match="2 players"):
        choose_box_credits(pm, roster, lone, set())
    ((_, used),) = choose_box_credits(pm, roster, lone, set(), benched=True)
    assert used.lineups == after


def test_check_reads_recorded_box_corrections_without_touching_the_snapshot(
    tmp_path: Path,
) -> None:
    output, snapshot = tmp_path / "out", tmp_path / "snap"
    output.mkdir()
    snapshot.mkdir()
    (snapshot / "snapshot.json").write_text("{}")
    log = snapshot / pr.BOX_LOG
    duckdb.sql(
        "SELECT '0029600001' AS game_id, 7 AS player_id, -10 AS plus_minus "
        "UNION ALL SELECT '0029600001', 8, 4"
    ).write_parquet(str(log))
    raw = log.read_bytes()

    def manifest(*details: tuple[str, str]) -> None:
        games = [{"game_id": "0029600001", "code": c, "detail": d} for c, d in details]
        (output / "manifest.json").write_text(json.dumps({"recovery": {"games": games}}))

    manifest()
    with pr.corrected_snapshot(output, snapshot) as same:
        assert same == snapshot

    manifest(
        (pr.BOX_CREDIT_ERROR, "Box credits event 460, 461 to a lineup without its shooter: 7 -9->-8"),
        (pr.BOX_CORRECTED, "7 -10->-9"),
    )  # fmt: skip
    with pr.corrected_snapshot(output, snapshot) as overlay:
        query = f"SELECT player_id, plus_minus FROM '{overlay / pr.BOX_LOG}' ORDER BY 1"
        assert duckdb.sql(query).fetchall() == [(7, -8), (8, 4)]
        assert (overlay / "snapshot.json").exists()
    assert log.read_bytes() == raw

    manifest((pr.BOX_CORRECTED, "7 -11->-9"))
    with pytest.raises(ValueError, match="does not match"), pr.corrected_snapshot(output, snapshot):
        pass
