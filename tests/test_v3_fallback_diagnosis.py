"""Synthetic cases for the V3-native fallback diagnosis (#253)."""

from __future__ import annotations

import csv
import io
import sys
import tarfile
from pathlib import Path

import pytest

from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import V3_FIELDS, Action
from bil.data.pilot_v3_native import live_from_v3, name_forms

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_fallback_diagnosis as d  # noqa: E402

HOME, AWAY = 1610612738, 1610612755
SMITH, SMITH_JR, YANG, H4, A1, A2 = 11, 12, 13, 14, 21, 22
ROSTER = {SMITH: HOME, SMITH_JR: HOME, YANG: HOME, H4: HOME, A1: AWAY, A2: AWAY}
MINUTES = dict.fromkeys(ROSTER, 600_000)
NAMES = {SMITH: "Smith", SMITH_JR: "Smith Jr.", YANG: "Yang", H4: "Four", A1: "Aone", A2: "Atwo"}
GAME_ID = "0022300001"


def act(
    number: int,
    kind: str,
    sub: str,
    text: str,
    person: int,
    team: int,
    clock: str = "PT10M00.00S",
    period: str = "1",
) -> Action:
    fields = dict.fromkeys(V3_FIELDS, "")
    fields.update(
        actionId=str(number),
        actionNumber=str(number),
        actionType=kind,
        subType=sub,
        description=text,
        personId=str(person),
        teamId=str(team),
        clock=clock,
        period=period,
        playerName=NAMES.get(person, ""),
    )
    return Action(number + 1, fields)


def shots(person: int, start: int, count: int = 3, period: str = "2") -> list[Action]:
    """Own actions elsewhere in the season, from which the name forms are learned."""
    word = "Hansen" if person == YANG else NAMES[person]
    return [
        act(
            start + i,
            "Missed Shot",
            "Jump Shot",
            f"MISS {word} 3PT Jump Shot",
            person,
            ROSTER[person],
            period=period,
        )
        for i in range(count)
    ]


SEASON = [a for p in ROSTER for a in shots(p, 900 + 10 * p)]


def resolver(game: list[Action]) -> d.Resolver:
    forms = name_forms([*SEASON, *game])
    season = d.season_names([{"x": [*SEASON, *game]}])
    return d.Resolver(forms, season, ROSTER, MINUTES)


def test_s0_prefers_the_exact_form_over_a_suffix_variant() -> None:
    names = resolver([])
    # The frozen forms give "Smith Jr." the suffix-free form "smith" too, so it is ambiguous.
    assert names.resolve("Smith", [HOME]) is None
    assert names.pool("Smith", [HOME]) == ({SMITH}, ["S0"])
    assert names.pool("Smith Jr.", [HOME]) == ({SMITH_JR}, ["S0"])


def test_s3_learns_a_display_form_that_differs_from_the_player_name() -> None:
    assert d.display_forms(shots(YANG, 1))[YANG] == {"hansen"}
    names = resolver([])
    assert names.resolve("Hansen", [HOME]) is None
    assert names.pool("Hansen", [HOME]) == ({YANG}, ["S3"])
    # Too few own actions teach nothing.
    assert YANG not in d.display_forms(shots(YANG, 1, count=2))


def test_s1_excludes_a_candidate_already_on_court() -> None:
    twin = {**NAMES, SMITH_JR: "Smith"}  # two players who both answer to "Smith" exactly
    game = [
        act(1, "period", "start", "Start of 1st Period", 0, 0, "PT12M00.00S"),
        act(2, "Made Shot", "Jump Shot", "Smith Jump Shot (2 PTS)", SMITH, HOME, "PT11M00.00S"),
        act(3, "Substitution", "", "SUB: Smith FOR Four", H4, HOME, "PT10M00.00S"),
    ]
    for action in game:
        if action.number("personId") == SMITH_JR:
            action.fields["playerName"] = "Smith"
    season = [
        Action(a.line, {**a.fields, "playerName": twin.get(a.number("personId"), "")})
        for a in SEASON
    ]
    forms = name_forms([*season, *game])
    names = d.Resolver(forms, d.season_names([{"x": [*season, *game]}]), ROSTER, MINUTES)
    ordered = sorted(game, key=lambda a: a.number("actionId"))
    assert names.resolve("Smith", [HOME]) is None
    # SMITH scored before the substitution, so he is on court and cannot be the one coming in.
    assert d.lineup_candidates(ordered, names) == {3: ({SMITH_JR}, ["S1"])}
    # A player without box minutes cannot come in either.
    names.minutes[SMITH_JR] = 0
    assert d.lineup_candidates(ordered, names)[3][0] == set()


def test_game_slots_lists_every_slot_the_frozen_fallback_stops_on() -> None:
    game = [
        act(1, "period", "start", "Start of 1st Period", 0, 0, "PT12M00.00S"),
        act(2, "Jump Ball", "", "", SMITH, HOME, "PT12M00.00S"),
        act(3, "Turnover", "Lost Ball", "Aone Lost Ball Turnover", A1, AWAY, "PT11M50.00S"),
        act(4, "Substitution", "", "SUB: Hansen FOR Four", H4, HOME),
        act(
            5,
            "Foul",
            "Double Technical",
            "Double Technical - Smith Jr., Aone (J.Doe)",
            SMITH_JR,
            HOME,
        ),
    ]
    names = resolver(game)
    with pytest.raises(GameIssue):
        live_from_v3(game, name_forms(SEASON), ROSTER, blank_jumps=True)
    slots = d.game_slots(game, names)
    assert [(s.kind, s.cause) for s in slots] == [
        ("jump_ball", "blank_d3_open"),
        ("substitution", "name_unknown"),
    ]
    assert slots[0].blocker == "Turnover:Lost Ball:later"
    d.recover_slots(game, names, slots)
    # A lost ball at a later clock is no evidence (E8 is not adopted); S3 names the substitute.
    assert slots[0].recovered is None
    assert (slots[1].recovered, slots[1].rules) == (YANG, ["S3"])


@pytest.mark.parametrize(
    ("blocker", "kind", "sub", "team", "clock", "rule", "expected"),
    [
        ("Foul:Personal:later", "Foul", "Personal", AWAY, "PT11M40.00S", "E3", HOME),
        ("Foul:Offensive:later", "Foul", "Offensive", AWAY, "PT11M40.00S", "E3", AWAY),
        ("Foul:Loose Ball:same_clock", "Foul", "Loose Ball", AWAY, "PT12M00.00S", "E6", HOME),
        ("Turnover:Lost Ball:same_clock", "Turnover", "Lost Ball", HOME, "PT12M00.00S", "E7", AWAY),
        ("Turnover:Bad Pass:later", "Turnover", "Bad Pass", HOME, "PT11M40.00S", "E2", HOME),
        (
            "Violation:Kicked Ball:later",
            "Violation",
            "Kicked Ball",
            AWAY,
            "PT11M40.00S",
            "E4",
            HOME,
        ),
    ],
)
def test_blank_jump_ball_extensions(
    blocker: str, kind: str, sub: str, team: int, clock: str, rule: str, expected: int
) -> None:
    game = [
        act(2, "Jump Ball", "", "", SMITH, HOME, "PT12M00.00S"),
        act(3, "Timeout", "Regular", "Timeout", HOME, 0, clock),
        act(4, kind, sub, "text", A1 if team == AWAY else H4, team, clock),
    ]
    label, blocking = d.d3_blocker(game, 0, [HOME, AWAY])
    assert label == blocker
    assert d.implied_teams(label, blocking, [HOME, AWAY]) == {rule: expected}
    adopted = d.blank_jump_team(game, 0, [HOME, AWAY])
    assert adopted == (expected if rule in d.EXTENSIONS else None)


def test_a_later_field_goal_attempt_still_decides_through_d3() -> None:
    game = [
        act(2, "Jump Ball", "", "", SMITH, HOME, "PT12M00.00S"),
        act(3, "Missed Shot", "Jump Shot", "MISS Aone Jump Shot", A1, AWAY, "PT11M40.00S"),
    ]
    assert d.d3_blocker(game, 0, [HOME, AWAY])[0] == "resolved"
    assert d.blank_jump_team(game, 0, [HOME, AWAY]) == AWAY


def test_double_fouls_one_name_per_team_else_no_pair_for_technicals() -> None:
    game = [
        act(5, "Foul", "Double Technical", "Double Technical - Smith, Aone (J.Doe)", SMITH, HOME),
        act(6, "Foul", "Double Technical", "Coach Foul:DOUBLE.TECHNICAL.FOUL (J.Doe)", 99, 0),
    ]
    names = resolver(game)
    slots = d.game_slots(game, names)
    assert [s.cause for s in slots] == ["names_no_pair", "unreadable"]
    d.recover_slots(game, names, slots)
    assert (slots[0].rules, slots[0].feasible) == (["F1"], [SMITH, A1])
    assert (slots[1].rules, slots[1].recovered) == (["F2"], 0)


def test_prepared_blanks_challenge_stubs_and_hides_unpaired_double_technicals() -> None:
    game = [
        act(2, "Jump Ball", "", "Coach Challenge", SMITH, HOME),
        act(6, "Foul", "Double Technical", "Coach Foul:DOUBLE.TECHNICAL.FOUL", 99, 0),
    ]
    out = d._prepared(game, d.Repairs(stubs={2}, no_pair={6}))
    assert out[0].fields["description"] == ""
    assert out[1].fields["subType"] == "F2"
    assert game[0].fields["description"] == "Coach Challenge"  # the originals are untouched


def _archive(path: Path, actions: list[Action]) -> Path:
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=["gameId", *V3_FIELDS])
    writer.writeheader()
    for action in actions:
        writer.writerow({"gameId": GAME_ID, **action.fields})
    data = text.getvalue().encode()
    with tarfile.open(path, "w:xz") as archive:
        info = tarfile.TarInfo("v3.csv")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return path


def test_simulation_supplies_repairs_only_where_the_frozen_code_fails(tmp_path: Path) -> None:
    from bil.data import pilot_v3_r4

    game = [
        act(1, "period", "start", "Start of 1st Period", 0, 0, "PT12M00.00S"),
        act(3, "Substitution", "", "SUB: Smith FOR Four", H4, HOME),
        act(4, "Substitution", "", "SUB: Aone FOR Atwo", A2, AWAY),
    ]
    archive = _archive(tmp_path / "v3.tar.xz", game)
    forms = name_forms(SEASON)
    with pytest.raises(GameIssue):
        live_from_v3(game, forms, ROSTER)
    repairs = {GAME_ID: d.Repairs(names={(3, "smith"): SMITH, (4, "aone"): A2})}
    with d.with_repairs(repairs):
        loaded = pilot_v3_r4.v3_actions(archive)
        live = pilot_v3_r4.live_from_v3(loaded[GAME_ID], forms, ROSTER, blank_jumps=True)
    incoming = [a.number("personId") for a in live if a.fields["subType"] == "in"]
    # The ambiguous name takes the repair; the resolvable one keeps the frozen answer (A1).
    assert incoming == [SMITH, A1]
    # Outside the context the frozen behaviour is back.
    with pytest.raises(GameIssue):
        pilot_v3_r4.live_from_v3(loaded[GAME_ID], forms, ROSTER, blank_jumps=True)


def test_without_livedata_withholds_both_livedata_inputs() -> None:
    from bil.data import pilot, pilot_v3_r4

    seen: list[object] = []
    original = pilot.cross_feeds
    with d.without_livedata():
        assert pilot_v3_r4.live_actions(Path("unused")) == {}
        try:
            pilot.cross_feeds(Path("missing-live"), None)
        except FileNotFoundError as error:  # pragma: no cover - must not open liveData
            seen.append(error)
    assert not seen
    assert pilot.cross_feeds is original


def test_root_cause_and_recovery_classes() -> None:
    def record(check: str, slots: list[dict[str, object]], live: bool | None) -> dict[str, object]:
        return {"first_check": check, "slots": slots, "livedata_accepted": live}

    sub = {"kind": "substitution", "cause": "name_ambiguous", "recovered": SMITH}
    jump = {"kind": "jump_ball", "cause": "blank_d3_open", "recovered": None}
    assert d.root_cause(record(d.SLOT_FAILURE, [sub], True)) == "substitution_name"
    assert d.root_cause(record(d.SLOT_FAILURE, [jump], True)) == "blank_jump_ball"
    assert d.root_cause(record(d.SLOT_FAILURE, [sub, jump], True)) == "mixed:jump_ball+substitution"
    assert (
        d.root_cause(record("player_minutes_mismatch", [], False)) == "substitution_timing_minutes"
    )
    assert d.recovery_class(record(d.SLOT_FAILURE, [sub], True)) == "slots_recovered"
    assert d.recovery_class(record(d.SLOT_FAILURE, [sub, jump], True)) == "slots_partial"
    assert d.recovery_class(record(d.SLOT_FAILURE, [jump], True)) == "slots_open"
    assert d.recovery_class(record(d.SLOT_FAILURE, [sub], False)) == "shared"
    assert d.recovery_class(record("v3_period_score_mismatch", [], True)) == "livedata_evidence"


def test_floor_games_rounds_the_97_percent_floor_up() -> None:
    assert [d.floor_games(n) for n in (1230, 82, 84, 85, 100)] == [1194, 80, 82, 83, 97]


def _build(root: Path, accepted: dict[str, bool], offense: dict[str, str]) -> Path:
    """A minimal build: game_review, and one possession and one stint per game."""
    import duckdb

    root.mkdir()
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE r AS SELECT * FROM (VALUES "
            + ", ".join(f"('{g}', 'regular', {ok}, '')" for g, ok in accepted.items())
            + ") t(game_id, season_type, accepted, reason)"
        )
        connection.execute(
            "CREATE TABLE p AS SELECT * FROM (VALUES "
            + ", ".join(
                f"('{g}', 1, 1, 1, 2, '{team}', 'x', 'made_shot', 'accepted')"
                for g, team in offense.items()
            )
            + ") t(game_id, possession_seq, period, start_seq, end_seq, offense_team_id, "
            "defense_team_id, end_reason, status)"
        )
        connection.execute(
            "CREATE TABLE s AS SELECT game_id, 1 AS stint_seq, 1 AS period, 1 AS start_seq, "
            "2 AS end_seq, 0 AS start_elapsed_ms, 1 AS end_elapsed_ms, 'h' AS home_lineup_id, "
            "'a' AS away_lineup_id FROM r"
        )
        for table, name in (("r", "game_review"), ("p", "possession"), ("s", "stint")):
            connection.execute(f"COPY {table} TO '{root / name}.parquet' (FORMAT parquet)")
    return root


def test_trial_outcomes_label_whether_the_open_choice_matters(tmp_path: Path) -> None:
    games = ["g1", "g2", "g3", "g4"]
    base = _build(tmp_path / "base", dict.fromkeys(games, False), dict.fromkeys(games, "A"))
    first = _build(
        tmp_path / "t0",
        {"g1": True, "g2": True, "g3": True, "g4": False},
        {"g1": "A", "g2": "A", "g3": "C", "g4": "A"},
    )
    second = _build(
        tmp_path / "t1",
        {"g1": True, "g2": True, "g3": True, "g4": False},
        {"g1": "A", "g2": "B", "g3": "D", "g4": "A"},
    )
    live = _build(tmp_path / "live", dict.fromkeys(games, True), dict.fromkeys(games, "B"))
    found = d.trial_outcomes(base, first, second, live)
    assert found["games"] == {
        "g1": "immaterial:differs_from_livedata",
        "g2": "both_accept_differ:one_matches_livedata",
        "g3": "both_accept_differ:neither_matches_livedata",
        "g4": "neither",
    }
    assert d.unresolved_possessions(first) == {
        "regular": {"possessions": 3, "unresolved": 0, "share": 0.0}
    }
