"""Draft picks, college links, EuroLeague lines and their two tests, offline (#939)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from bil.data import college_links_939 as cl
from bil.data import draft_picks_939 as dp
from bil.data import euroleague_939 as el
from bil.evaluation import pick_incentive_939 as pi
from bil.evaluation import rookie_lines_939 as rl

PAGE = """
== Draft selections ==
{|
! Rnd. !! Pick
|-
| 1 || 1 || [[Ann Lee]] || G || [[Boston Celtics]] || [[Boston College]]
|-
| 1 || 2 || [[Bo Ray]] || F || [[Los Angeles Lakers]] {{small|(from [[Utah Jazz|Utah]])}}{{refn|group=a|July 1, 2019: Utah to {{x|y}} Lakers. February 2, 2021: again}} || Duke
|-
| 2 || 31 || [[Cy Doe]] || F || [[Miami Heat]] || Duke
|}
== Notable undrafted players ==
"""


def test_picks_read_the_team_that_made_the_pick_and_the_one_it_came_from() -> None:
    first, second = dp.picks(2021, PAGE)
    assert (first["own_team_id"], first["traded"]) == (dp.TEAMS["Boston"], False)
    assert second["own_team_id"] == dp.TEAMS["Utah"]
    assert second["holder_team_id"] == dp.TEAMS["Los Angeles Lakers"]
    assert second["first_trade"] == "2019-07-01"
    with pytest.raises(dp.PickError):
        list(dp.picks(2021, "nothing"))
    with pytest.raises(dp.PickError):
        dp.check([first, second])


@pytest.mark.parametrize(
    ("said", "day"),
    [
        # Portland's pick left on the day of the draft. The other trade was about Dallas's pick
        ("Hours before the start of the draft, Utah acquired the 3rd pick from Portland. Previously, "
         "Utah acquired a pick on June 24, 2004, from Dallas.", "draft"),
        ("On June 24, 2004, Denver acquired the pick from Orlando. Previously, Orlando acquired a "
         "pick on August 1, 2001, from Portland.", "2001-08-01"),
        ("He became a citizen on May 5, 2001. March 1, 2004: Portland to Utah", "2004-03-01"),
        ("nothing dated", None),
    ],
)  # fmt: skip
def test_the_trade_that_names_the_team_gives_the_date(said: str, day: str | None) -> None:
    assert dp.left_on(said, "Portland") == day


def test_dates_read_by_hand_replace_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(dp.READ, (2021, 2), "draft")
    made = list(dp.picks(2021, PAGE))[1]
    assert (made["first_trade"], made["on_draft_day"], made["read_by_hand"]) == (None, True, True)
    assert dp.READ[2005, 6] == "draft"  # Utah's own pick left on the day of the draft


def test_a_later_trade_of_the_right_pick_is_set_by_hand() -> None:
    """The first trade that names the team was of its 2018 pick, or of the other team's pick."""
    cleveland = (
        "February 18, 2016: Cleveland to Portland *Portland acquired a future first-round pick "
        "January 6, 2017: Cleveland to Portland *Cleveland reacquired its own 2018 first-round pick"
    )
    assert dp.left_on(cleveland, "Cleveland") == "2016-02-18"
    assert (dp.READ[2017, 26], dp.READ[2023, 20]) == ("2017-01-06", "2023-02-09")


def test_dates_the_pages_have_wrong_come_from_the_league_log() -> None:
    assert dp.READ[2019, 27] == "2018-07-13"  # Faried to Brooklyn
    assert dp.READ[2022, 22] == "2019-07-06"  # Conley to Utah
    assert dp.READ[2024, 26] == "2019-07-10"  # George to the Clippers


def test_a_pick_that_left_after_march_1_was_still_owned(tmp_path: Path) -> None:
    rows = [
        ("2021-02-28", False, 2),
        ("2021-03-01", False, 2),
        (None, True, 2),
        (None, False, 2),
        ("2020-01-01", False, None),
    ]  # noqa: E501
    table = [{"draft": 2021, "own_team_id": i, "holder_team_id": h or i, "traded": True, "first_trade": d,
              "on_draft_day": on} for i, (d, on, h) in enumerate(rows, 10)]  # fmt: skip
    pq.write_table(pa.Table.from_pylist(table), tmp_path / "p.parquet")
    assert pi.gone(tmp_path / "p.parquet") == {(2021, 10), (2021, 13)}


@pytest.mark.parametrize(
    ("mark", "note"),
    [
        ("{{ref label|Note1|a|a}}", "*{{note label|Note1|a|a}} On June 24, 2021, Utah traded it.<ref>May 1, 1999</ref>"),
        ("{{refn|name=deal|group=a}}", "{{refn|group=a|name=deal|June 24, 2021: Utah to Lakers}}"),
        ('<ref name="deal" group="n"/>', '<ref name="deal" group="n">June 24, 2021: Utah to Lakers</ref>'),
    ],
)  # fmt: skip
def test_a_note_is_read_wherever_the_page_keeps_it(mark: str, note: str) -> None:
    start = PAGE.index("{{refn|")
    page = PAGE[:start] + mark + PAGE[PAGE.index(" || Duke", start) :] + note
    assert list(dp.picks(2021, page))[1]["first_trade"] == "2021-06-24"


EAST = [1610612737, 1610612738, 1610612739, 1610612741, 1610612748, 1610612749, 1610612751,
        1610612752, 1610612753, 1610612754, 1610612755]  # fmt: skip


def test_the_race_is_judged_from_earlier_days_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Eleven teams of one conference; the first beats everyone and the last loses to everyone."""
    monkeypatch.setitem(pi.PLANNED, 2010, 40)
    games, n = [], 0
    for lap in range(4):
        for i, a in enumerate(EAST):
            for b in EAST[i + 1 :]:
                n += 1
                games.append(pi.Game(n, 2010, date(2010, 1, 1) + timedelta(days=30 * lap), a, b, 5))
    found = pi.standings(games)
    assert {g for g, _ in found} == {g.id for g in games if g.day.month >= 3}
    last = max(g.id for g in games)
    assert found[last, EAST[-1]] == "out"
    march = min(g for g, _ in found)
    changed = [g if g.id < march else pi.Game(g.id, 2010, g.day, g.home, g.away, -5) for g in games]
    same = {g.id for g in games if g.day == games[march - 1].day}
    again = pi.standings(changed)
    assert all(again[k] == v for k, v in found.items() if k[0] in same)
    # That a season ends early, or goes on into May, is not known or not wanted either
    early = pi.standings([g for g in games if g.id < march or g.id in same])
    assert all(found[k] == v for k, v in early.items())
    may = pi.Game(n + 1, 2010, date(2010, 5, 2), EAST[0], EAST[1], 5)
    assert (n + 1, EAST[0]) not in pi.standings([*games, may])


def test_both_teams_of_a_game_are_counted() -> None:
    g = pi.Game(1, 2020, date(2020, 3, 3), 10, 20, 4)
    state = {(1, 10): "out", (1, 20): "out"}
    assert pi.team_games([g, g], state, {(2020, 20)}, [True, False]) == [1, 1, 0]


def test_a_protected_pick_counts_as_owned_though_it_left(tmp_path: Path) -> None:
    rows = [{"draft": 2020, "team_id": t, "protected": p} for t, p in ((10, True), (20, False))]
    pq.write_table(pa.Table.from_pylist(rows), tmp_path / "s.parquet")
    left = {(2020, 10), (2020, 20)}
    still = left - pi.protected(tmp_path / "s.parquet")
    g = pi.Game(1, 2020, date(2020, 3, 3), 10, 20, 4)
    state = {(1, 10): "out", (1, 20): "out"}
    assert pi.features([g], state, left).tolist() == [[0.0, 0.0, 0.0]]
    assert pi.features([g], state, still).tolist() == [[1.0, -1.0, 0.0]]


def test_features_split_owned_and_traded_picks() -> None:
    g = pi.Game(1, 2020, date(2020, 3, 3), 10, 20, 4)
    state = {(1, 10): "out", (1, 20): "out"}
    assert pi.features([g], state, {(2020, 20)}).tolist() == [[1.0, -1.0, 0.0]]
    assert pi.features([g], {(1, 20): "settled"}, set()).tolist() == [[0.0, 0.0, -1.0]]


def test_elo_expects_from_earlier_games() -> None:
    a = pi.Game(1, 2000, date(2000, 1, 1), 1, 2, 10)
    b = pi.Game(2, 2000, date(2000, 1, 2), 1, 2, -30)
    assert pi.elo([a, b], 0.1, 3.0, 0.5).tolist() == [3.0, pytest.approx(3 + 2 * 0.1 * 7)]


def player(name: str, year: int, college: str | None, height: str = "6-6") -> dict[str, Any]:
    first, last = name.split(" ", 1)
    return {"PLAYER_FIRST_NAME": first, "PLAYER_LAST_NAME": last, "FROM_YEAR": str(year),
            "COLLEGE": college, "HEIGHT": height}  # fmt: skip


def line(name: str, team: str, season: int, i: str, espn: str | None = None) -> dict[str, Any]:
    return {"ncaa_name": name, "ncaa_team": team, "ncaa_team_id": team, "ncaa_season_end": season,
            "ncaa_player_id": i, "last_game_date": date(season, 3, 1), "espn": espn}  # fmt: skip


def linked(players: dict[int, Any], lines: list[Any], known: list[Any]) -> tuple[list[Any], Any]:
    espn = {(r["ncaa_season_end"], r["ncaa_player_id"]): r["espn"] for r in lines if r["espn"]}
    return cl.link(players, cl.Lines(lines, espn), known)


def test_a_college_link_needs_the_name_the_college_and_the_time() -> None:
    players = {
        1: player("Al Known", 2018, "Miami"), 2: player("Bo Nuñez Jr.", 2013, "Miami"),
        3: player("Cy Late", 2012, "Duke"), 4: player("Di Twice", 2013, "Duke"),
        5: player("Ed Other", 2013, "Duke"),
    }  # fmt: skip
    lines = [
        line("Al Known", "Miami (FL)", 2017, "a"), line("Bo Nunez", "Miami (FL)", 2013, "b", "77"),
        line("Bo Nunez", "Tulsa", 2011, "z", "77"), line("Cy Late", "Duke", 2014, "c"),
        line("Di Twice", "Duke", 2012, "d"), line("Di Twice", "Duke", 2012, "e"),
        line("Ed Other", "Yale", 2012, "f"),
    ]  # fmt: skip
    known = [{**lines[0], "player_id": 1}]
    found, count = linked(players, lines, known)
    assert [(r["player_id"], r["ncaa_season_end"]) for r in found] == [(2, 2011), (2, 2013)]
    assert count["unclear_players"] == 1 and count["new_players"] == 1
    # His own link may not teach the rule that Miami is "Miami (FL)"
    assert count["known_players"] == 1 and count["known_players_found"] == 0


def test_a_line_that_belongs_to_someone_else_is_not_given_twice() -> None:
    players = {1: player("Al One", 2013, "Duke"), 2: player("Al One", 2014, "Duke")}
    found, count = linked(players, [line("Al One", "Duke", 2013, "a")], [])
    assert found == [] and count["players_with_anothers_line"] == 2


def test_combine_rows_need_a_debut_and_a_height_that_fit() -> None:
    def row(i: int, year: int = 2010, tall: float | None = 77.0) -> dict[str, Any]:
        return {"player_id": i, "draft_year": year, "height_wo_shoes": tall}

    players = {
        1: player("Al Fits", 2012, None), 2: player("Bo Tall", 2012, None, "7-0"),
        3: player("Cy Old", 1990, None), 4: player("Di Own", 2010, None, ""),
        5: player("Ed Two", 2011, None), 6: player("Ed Two", 2012, None),
    }  # fmt: skip
    names = {(91, 2010): "Al Fits", (92, 2010): "Bo Tall", (93, 2010): "Cy Old", (4, 2010): "Di Own",
             (95, 2010): "Ed Two", (96, 2010): "No One"}  # fmt: skip
    made = cl.combine([row(i) for i in (91, 92, 93, 4, 95, 96)], names, players)
    assert [(r["player_id"], r["status"]) for r in made] == [
        (1, "linked"), (None, "height"), (None, "years"), (4, "linked"),
        (None, "several players"), (None, "no such name"),
    ]  # fmt: skip
    players = {7: player("Jimmer Fredette", 2011, None), 8: player("Josh Minott", 2012, None)}
    names = {(97, 2010): "James Fredette", (98, 2010): "Josh Minnott"}
    made = cl.combine([row(97), row(98)], names, players)
    assert [(r["status"], r["player_id"]) for r in made] == [("near name", None)] * 2
    assert "(7)" in made[0]["near"] and "(8)" in made[1]["near"]


def act(who: str, what: str, clock: str = "10:00", period: int = 1, team: str = "AAA", info: str = "", score: tuple[str, str] = ("", "")) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    minute = 10 * period - int(clock.split(":")[0]) + 1
    return {"PLAYER_ID": who, "PLAYTYPE": what, "MARKERTIME": clock, "PERIOD": str(period),
            "MINUTE": str(min(minute, 40)), "CODETEAM": team, "PLAYER": f"{who}, X", "PLAYINFO": info,
            "POINTS_A": score[0], "POINTS_B": score[1]}  # fmt: skip


def game() -> list[dict[str, Any]]:
    start = [act(f"{t}{i}", "D", team=t * 3) for t in "AB" for i in range(5)]
    return [
        *start,
        act(
            "A0",
            "3FGM",
            "08:00",
            info="Three Pointer (1/1 -  3 pt)",
            score=("3.0", "0.0"),
            team="AAA",
        ),  # noqa: E501
        act("A1", "AS", "08:00"),
        act("B0", "FTA", "07:00", team="BBB", info="Missed Free Throw (0/1 -  0 pt)"),
        act(
            "B0",
            "FTM",
            "07:00",
            team="BBB",
            info="Free Throw In (1/2 -  1 pt)",
            score=("3.0", "1.0"),
        ),  # noqa: E501
        act("A0", "OUT", "05:00"),
        act("A9", "IN", "05:00"),
    ]


def test_euroleague_lines_count_plays_and_minutes() -> None:
    made, wrong = el.lines(game())
    assert wrong is None
    by = {r["euroleague_id"]: r for r in made}
    assert (by["A0"]["points"], by["A0"]["threes_made"], by["A0"]["mins"]) == (3, 1, 5.0)
    assert (by["A9"]["mins"], by["A1"]["mins"], by["A1"]["assists"]) == (35.0, 40.0, 1)
    assert (by["B0"]["free_throws_attempted"], by["B0"]["points"]) == (2, 1)


def test_a_game_whose_totals_disagree_is_refused() -> None:
    plays = game()
    plays[13]["POINTS_B"] = "2.0"
    assert el.lines(plays) == ([], "score")
    plays = game()
    plays[13]["PLAYINFO"] = "Free Throw In (1/2 -  4 pt)"
    assert el.lines(plays) == ([], "player points")
    assert el.lines([p for p in game() if p["CODETEAM"] == "AAA"]) == ([], "teams")


def test_minutes_that_do_not_add_up_are_left_out() -> None:
    made, _ = el.lines(game()[:-1])  # four players from the fifth minute on
    assert {r["mins"] for r in made} == {None}  # for the other team as well
    assert el.elapsed(5, 43, "02:30") == 42.5 and el.elapsed(2, 11, "10:00") == 10.0


def late(who: str, what: str, minute: int, clock: str, team: str = "AAA") -> dict[str, Any]:
    return {**act(who, what, "05:00", 4, team), "PERIOD": "5", "MINUTE": str(minute), "MARKERTIME": clock}  # noqa: E501  # fmt: skip


def test_two_overtimes_and_records_after_the_end() -> None:
    swap = [late("A1", "OUT", 48, "02:30"), late("A8", "IN", 48, "02:30")]
    end = {**act("", "EG", "00:00", 4, ""), "PERIOD": "5"}
    made, _ = el.lines([*game(), *swap, end])
    by = {r["euroleague_id"]: r["mins"] for r in made}
    assert (by["A1"], by["A8"], by["B1"]) == (47.5, 2.5, 50.0)
    after = [late("A1", "OUT", 41, "05:00"), late("A8", "IN", 41, "05:00")]
    made, _ = el.lines([*game(), end, *after])
    by = {r["euroleague_id"]: r["mins"] for r in made}
    assert (by["A1"], by["B1"], by["A9"]) == (40.0, 40.0, 35.0)


def test_a_euroleague_link_needs_one_player_on_each_side_and_no_clash() -> None:
    def played(i: str, name: str, season: int = 2015) -> dict[str, Any]:
        return {"euroleague_id": i, "name": name, "season_end": season, "game_date": date(season, 1, 9)}  # noqa: E501  # fmt: skip

    players = {1: player("Al Fits", 2016, None), 2: player("Bo Two", 2016, None),
               3: player("Cy Both", 2016, None), 4: player("Di Before", 2013, None)}  # fmt: skip
    rows = [played("a", "FITS, AL"), played("b", "TWO, BO"), played("c", "TWO, BO"),
            played("d", "BOTH, CY"), played("e", "BEFORE, DI")]  # fmt: skip
    found, count = el.link(rows, players, {3: [date(2015, 1, 10)]}, {})
    assert found == {"a": 1}
    assert count == {"linked": 1, "several players": 1, "in both leagues at once": 1}
    college = {1: [(date(2014, 11, 9), date(2015, 3, 9))]}
    assert el.link(rows[:1], players, {}, college) == ({}, {"in college at the time": 1})


def test_only_lines_before_the_debut_are_used_and_later_debuts_do_not_matter() -> None:
    rng = np.random.default_rng(1)
    people = [{"player_id": i, "debut": 2011 + i % 16, "mins": 900.0, "pick": 1 + i % 60,
               "value": float(rng.normal())} for i in range(160)]  # fmt: skip
    lines = [{"player_id": i, "season": 2010 + i % 16, "mins": 500.0, "rates": rng.normal(size=7).tolist(),
              "source": "euroleague" if i % 3 else "college"} for i in range(160)]  # fmt: skip
    late = [{**r, "season": r["season"] + 1, "mins": 9999.0} for r in lines]
    used = rl.latest(people, [*lines, *late])
    assert used == lines
    made = rl.forecast(people, used)
    debut = np.array([r["debut"] for r in people])
    changed = [{**r, "value": 99.0} if r["debut"] >= 2020 else r for r in people]
    again = rl.forecast(changed, used)
    at = (debut >= rl.SCORED) & (debut <= 2020)
    assert np.allclose(made[at], again[at]) and not np.allclose(
        made[debut > 2020], again[debut > 2020]
    )
    assert np.isnan(made[debut < rl.SCORED]).all()
