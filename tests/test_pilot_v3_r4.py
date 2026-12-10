"""Synthetic cases for the revision-4 V3 source candidate (#191)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from test_pilot_v3_events import A3, AWAY, GAME, H1, H3, HOME, LIVE, ROSTER, _archive, live, v3
from test_pilot_v3_native import FORMS, TEXT, _game

from bil.data import pilot
from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_sources import has_livedata
from bil.data.pilot_v3_events import Action, rebuild_game
from bil.data.pilot_v3_native import live_from_v3, recovering_team
from bil.data.pilot_v3_r4 import ClockOffer, livedata_clocks, map_bench, r4_games

TEAMS = (HOME, AWAY)
BENCH_TEXT = "CELTICS Non-Unsportsmanlike Tech Foul - Bench"


def _bench(text: str) -> list[Action]:
    return [
        *GAME,
        v3(40, 40, "Foul", "Bench", HOME, 0, text, "PT00M20.00S"),
        v3(41, 41, "Free Throw", "Free Throw Technical", 21, AWAY, "A1 Free Throw Technical"),
    ]


def test_bench_technical_becomes_a_team_non_unsportsmanlike_technical() -> None:
    mapped = map_bench(_bench(BENCH_TEXT))
    rows = rebuild_game("0022500001", mapped, LIVE, TEAMS, HOME, ROSTER)
    row = next(e.fields for e in rows if e.fields["EVENTNUM"] == "40")
    assert (row["EVENTMSGTYPE"], row["EVENTMSGACTIONTYPE"]) == ("6", "12")
    # The V2 team-actor form, as for a delay-of-game technical.
    assert (row["PERSON1TYPE"], row["PLAYER1_ID"], row["PLAYER1_TEAM_ID"]) == ("2", str(HOME), "")


def test_other_bench_text_stays_unmapped() -> None:
    mapped = map_bench(_bench("CELTICS Bench Foul"))
    with pytest.raises(GameIssue) as excinfo:
        rebuild_game("0022500001", mapped, LIVE, TEAMS, HOME, ROSTER)
    assert excinfo.value.code == "v3_unmapped_action"


def _ordered(actions: list[Action]) -> list[Action]:
    return sorted(actions, key=lambda a: a.number("actionId"))


def test_recovering_team_is_the_next_later_shooter() -> None:
    ordered = _ordered(GAME)  # jump ball at 12:00, then an away miss at 11:00
    assert recovering_team(ordered, 1, TEAMS) == AWAY
    # A substitution in between is skipped.
    with_sub = _ordered(
        [*GAME, v3(2, 5, "Substitution", "", H1, HOME, "SUB: X FOR Y", "PT12M00.00S")]
    )
    assert recovering_team(with_sub, 1, TEAMS) == AWAY


@pytest.mark.parametrize(
    "between",
    [
        v3(2, 5, "Foul", "Loose Ball", H1, HOME, "H1 L.B.FOUL", "PT11M30.00S"),
        v3(2, 5, "Turnover", "Lost Ball", H1, HOME, "H1 Lost Ball Turnover", "PT11M30.00S"),
        v3(2, 5, "Missed Shot", "Layup", H1, HOME, "MISS H1 Layup", "PT12M00.00S"),  # same clock
    ],
)
def test_recovering_team_abstains_on_anything_else_first(between: Action) -> None:
    ordered = _ordered([*GAME, between])
    jump = next(i for i, a in enumerate(ordered) if a.fields["actionType"] == "Jump Ball")
    assert recovering_team(ordered, jump, TEAMS) is None


def test_blank_jump_ball_takes_the_recovering_team_only_under_the_rule() -> None:
    game = _game({4: ""})
    with pytest.raises(GameIssue):
        live_from_v3(game, FORMS, ROSTER)
    slots = live_from_v3(game, FORMS, ROSTER, blank_jumps=True)
    jump = next(a for a in slots if a.fields["actionNumber"] == "4")
    assert (jump.fields["teamId"], jump.fields["jumpBallRecoverdPersonId"]) == (str(AWAY), "")
    rows = rebuild_game("0022500001", game, slots, TEAMS, HOME, ROSTER)
    row = next(e.fields for e in rows if e.fields["EVENTNUM"] == "4")
    # The V2 form for a ball tipped out of bounds: PLAYER3 is the team, with no team id.
    assert (row["PLAYER1_ID"], row["PLAYER3_ID"], row["PLAYER3_TEAM_ID"]) == (
        str(H1),
        str(AWAY),
        "",
    )


def test_livedata_clocks_replace_only_bounded_non_jump_differences() -> None:
    feed = [
        live(4, "jumpball", "recovered", clock="PT11M55.00S"),
        live(9, "rebound", "defensive", clock="PT10M50.00S"),  # V3 11:00, within 24 s
        live(10, "turnover", "badpass", clock="PT10M00.00S"),  # V3 11:00, beyond 24 s
    ]
    reclocked, changes = livedata_clocks(GAME, feed)
    assert changes == ((9, "PT11M00.00S", "PT10M50.00S"),)
    clocks = {a.number("actionNumber"): a.fields["clock"] for a in reclocked}
    assert (clocks[4], clocks[9], clocks[10]) == ("PT12M00.00S", "PT10M50.00S", "PT11M00.00S")


def test_provenance_names_each_rule_that_touched_the_game() -> None:
    from bil.data.pilot_v3_r4 import provenance

    blank = _game({4: ""})
    assert provenance(_bench(BENCH_TEXT), fallback=False) == ("v3_bench_technical",)
    assert provenance(blank, fallback=True) == ("v3_native_fallback", "v3_blank_jump_rule")
    assert provenance(GAME, fallback=False) == ()


def test_existing_archive_sources_keep_their_revision_and_uri() -> None:
    from bil.data.pilot_sources import ARCHIVE_BASE, ARCHIVE_REVISION, SEASONS, season_sources

    for year in SEASONS:
        for source in season_sources(year):
            if source.publisher == "shufinskiy":
                assert source.revision == ARCHIVE_REVISION
                assert source.uri == f"{ARCHIVE_BASE}/{source.name}"


def _fallback_game(text: dict[int, str]) -> list[Action]:
    # Extra baskets give H3/A3 a ``playerName`` form in the archive itself: r4_games derives
    # name forms from the whole archive (unlike FORMS passed to live_from_v3 directly), and
    # their running scores keep the votes that fix the home team.
    extra = [
        v3(
            38,
            38,
            "Made Shot",
            "Jump Shot",
            H3,
            HOME,
            "Hthree Jump Shot",
            "PT00M30.00S",
            ("11", "10"),
            name="Hthree",
        ),
        v3(
            39,
            39,
            "Made Shot",
            "Jump Shot",
            A3,
            AWAY,
            "Athree Jump Shot",
            "PT00M30.00S",
            ("11", "12"),
            name="Athree",
        ),
    ]
    return [*_game(text), *extra]


def test_r4_games_without_livedata_archive_takes_the_native_fallback(tmp_path: Path) -> None:
    v3_path = _archive(tmp_path / "nbastatsv3_2017.tar.xz", _fallback_game(TEXT))
    boxes = {"0022200001": ((HOME, AWAY), HOME, ROSTER)}
    offers: dict[str, ClockOffer] = {}
    labels: dict[str, tuple[str, ...]] = {}
    [(game_id, events)] = r4_games(v3_path, None, boxes, offers, labels)
    assert game_id == "0022200001"
    assert not isinstance(events, GameIssue)
    assert labels == {"0022200001": ("v3_native_fallback",)}
    assert offers == {}
    jump = next(e.fields for e in events if e.fields["EVENTNUM"] == "4")
    # Secondary players come from the V3 text, with no liveData at all.
    assert (jump["PLAYER1_ID"], jump["PLAYER3_ID"], jump["PLAYER3_TEAM_ID"]) == (
        str(H1),
        str(H3),
        str(HOME),
    )


def test_r4_games_without_livedata_archive_uses_the_blank_jump_rule(tmp_path: Path) -> None:
    v3_path = _archive(tmp_path / "nbastatsv3_2017.tar.xz", _fallback_game({4: ""}))
    boxes = {"0022200001": ((HOME, AWAY), HOME, ROSTER)}
    offers: dict[str, ClockOffer] = {}
    labels: dict[str, tuple[str, ...]] = {}
    [(game_id, events)] = r4_games(v3_path, None, boxes, offers, labels)
    assert game_id == "0022200001"
    assert not isinstance(events, GameIssue)
    assert labels == {"0022200001": ("v3_native_fallback", "v3_blank_jump_rule")}
    assert offers == {}
    jump = next(e.fields for e in events if e.fields["EVENTNUM"] == "4")
    # Rule D3: the recovering team is the next attempt's team (the away miss that follows).
    assert (jump["PLAYER3_ID"], jump["PLAYER3_TEAM_ID"]) == (str(AWAY), "")


def _patch_season_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    game = SimpleNamespace(home_id=HOME, away_id=AWAY, home_designated=True)
    player = SimpleNamespace(team_id=HOME)
    monkeypatch.setattr(
        pilot,
        "box_scores",
        lambda *args, **kwargs: (
            {"0021700002": game},
            {"0021700002": {H1: player}},
        ),
    )
    monkeypatch.setattr(pilot, "shot_rows", lambda *args, **kwargs: {})
    monkeypatch.setattr(pilot, "v3_games", lambda *args, **kwargs: {})
    monkeypatch.setattr(pilot, "cross_feeds", lambda *args, **kwargs: {})


def test_v3r4_dispatch_passes_no_live_path_without_a_livedata_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not has_livedata(2017)  # the premise: no cdnnba archive is pinned for 2017-18
    _patch_season_feeds(monkeypatch)
    captured: dict[str, object] = {}

    def fake_r4(
        v3_path: Path, live_path: Path | None, boxes: object, offers: object, labels: object
    ) -> None:
        captured["v3_path"] = v3_path
        captured["live_path"] = live_path
        raise RuntimeError("captured dispatch")

    monkeypatch.setattr(pilot, "r4_games", fake_r4)
    rows = pilot._season_games(
        None,  # type: ignore[arg-type]
        tmp_path,
        {},
        {"0021700002"},
        tmp_path,
        "0" * 64,
        "now",
        season_start_year=2017,
        event_source="v3r4",
    )
    with pytest.raises(RuntimeError, match="captured dispatch"):
        next(iter(rows))
    assert captured["v3_path"] == tmp_path / "nbastatsv3_2017.tar.xz"
    assert captured["live_path"] is None


@pytest.mark.parametrize("event_source", ["v3", "v3heave", "v3heavefb"])
def test_other_v3_dispatches_still_need_the_livedata_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, event_source: str
) -> None:
    _patch_season_feeds(monkeypatch)
    rows = pilot._season_games(
        None,  # type: ignore[arg-type]
        tmp_path,
        {},
        {"0021700002"},
        tmp_path,
        "0" * 64,
        "now",
        season_start_year=2017,
        event_source=event_source,
    )
    with pytest.raises(ValueError, match="needs the season's liveData archive"):
        next(iter(rows))
