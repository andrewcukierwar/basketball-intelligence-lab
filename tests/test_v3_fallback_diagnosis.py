"""Synthetic cases for the V3-native fallback diagnosis (#253)."""

from __future__ import annotations

import csv
import io
import sys
import tarfile
from collections import Counter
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


# --- recovery paths ---------------------------------------------------------------------------

T1, T2, T3, X5 = 31, 32, 33, 35


def custom(
    names: dict[int, str],
    roster: dict[int, int],
    game: list[Action],
    frozen: list[Action] | None = None,
) -> d.Resolver:
    """A resolver whose season knows ``names`` from shots; ``frozen`` is what the archive knew
    (the whole season when None)."""
    season = []
    for person, name in names.items():
        for i in range(3):
            fields = act(
                800 + 10 * person + i,
                "Missed Shot",
                "Jump Shot",
                f"MISS {name} 3PT Jump Shot",
                person,
                roster[person],
                period="2",
            ).fields
            season.append(Action(0, {**fields, "playerName": name}))
    return d.Resolver(
        name_forms([*(season if frozen is None else frozen), *game]),
        d.season_names([{"x": [*season, *game]}]),
        roster,
        dict.fromkeys(roster, 600_000),
    )


def _named(game: list[Action], who: dict[int, str]) -> list[Action]:
    return [
        Action(a.line, {**a.fields, "playerName": who.get(a.number("personId"), "")}) for a in game
    ]


TWINS = {SMITH: "Smith", A1: "Aone", A2: "Atwo", H4: "Four", T1: "Twin", T2: "Twin", T3: "Twin"}


def _jump_slots(game: list[Action], roster: dict[int, int]) -> tuple[d.Resolver, list[d.Slot]]:
    names = custom({p: TWINS[p] for p in roster}, roster, game)
    slots = [s for s in d.game_slots(game, names) if s.kind == "jump_ball"]
    d.recover_slots(game, names, slots)
    return names, slots


def test_j1_drops_a_recoverer_who_left_the_court_earlier_in_the_period() -> None:
    roster = {SMITH: HOME, H4: HOME, T1: HOME, T2: HOME, A1: AWAY}
    game = _named(
        [
            act(1, "period", "start", "Start of 1st Period", 0, 0, "PT12M00.00S"),
            act(2, "Substitution", "", "SUB: Four FOR Twin", T1, HOME, "PT11M00.00S"),
            act(3, "Jump Ball", "", "Jump Ball Smith vs. Aone: Tip to Twin", SMITH, HOME),
        ],
        TWINS,
    )
    _, slots = _jump_slots(game, roster)
    assert [(s.cause, s.recovered, s.rules) for s in slots] == [
        ("recovered_name_ambiguous", T2, ["J1"])
    ]


def test_j2_keeps_the_recoverer_on_the_team_d3_names() -> None:
    roster = {SMITH: HOME, T1: HOME, A1: AWAY, T3: AWAY}
    game = _named(
        [
            act(3, "Jump Ball", "", "Jump Ball Smith vs. Aone: Tip to Twin", SMITH, HOME),
            act(4, "Missed Shot", "Jump Shot", "MISS Smith Jump Shot", SMITH, HOME, "PT09M40.00S"),
        ],
        TWINS,
    )
    _, slots = _jump_slots(game, roster)
    assert [(s.recovered, s.rules) for s in slots] == [(T1, ["J2"])]


def test_j3_keeps_the_team_when_every_candidate_plays_for_it() -> None:
    roster = {SMITH: HOME, T1: HOME, T2: HOME, A1: AWAY}
    game = _named(
        [act(3, "Jump Ball", "", "Jump Ball Smith vs. Aone: Tip to Twin", SMITH, HOME)], TWINS
    )
    names, slots = _jump_slots(game, roster)
    slot = slots[0]
    assert (slot.recovered, slot.recovered_team_only, slot.rules) == (HOME, True, ["J3"])
    # The simulation must hand the frozen code a player: the lowest-numbered candidate.
    assert d.game_repairs(game, names).names == {(3, "twin"): T1}


def test_s2_uses_season_wide_forms_the_archive_lacked() -> None:
    roster = {SMITH: HOME, A1: AWAY, A2: AWAY}
    game = _named([act(4, "Substitution", "", "SUB: Aone FOR Atwo", A2, AWAY)], TWINS)
    names = custom({p: TWINS[p] for p in roster}, roster, game, [])
    names.frozen = name_forms(game)  # A1 never acted in this archive
    names.unique = d._Names(names.frozen, roster)
    slots = d.game_slots(game, names)
    assert [s.cause for s in slots] == ["name_unknown"]
    d.recover_slots(game, names, slots)
    assert (slots[0].recovered, slots[0].rules) == (A1, ["S2"])


def test_s4_names_the_only_team_player_without_any_form() -> None:
    roster = {SMITH: HOME, A1: AWAY, A2: AWAY, X5: AWAY}
    game = _named([act(4, "Substitution", "", "SUB: Mystery FOR Atwo", A2, AWAY)], TWINS)
    names = custom({p: TWINS[p] for p in roster if p != X5}, roster, game, [])
    slots = d.game_slots(game, names)
    d.recover_slots(game, names, slots)
    assert (slots[0].recovered, slots[0].rules) == (X5, ["S4"])


# --- measurement against liveData -------------------------------------------------------------


def test_evaluate_jumps_and_check_measure_against_the_reference() -> None:
    game = [
        act(2, "Jump Ball", "", "", SMITH, HOME, "PT12M00.00S"),
        act(3, "Missed Shot", "Jump Shot", "MISS Aone Jump Shot", A1, AWAY, "PT11M40.00S"),
        act(4, "Jump Ball", "", "", SMITH, HOME, "PT11M00.00S"),
        act(5, "Foul", "Personal", "Aone P.FOUL", A1, AWAY, "PT10M50.00S"),
        act(6, "Jump Ball", "", "", SMITH, HOME, "PT10M00.00S"),
        act(7, "Foul", "Personal", "Aone P.FOUL", A1, AWAY, "PT09M50.00S"),
        act(8, "Jump Ball", "", "", SMITH, HOME, "PT09M00.00S"),
    ]
    ref = d.Reference(
        jump_players={(GAME_ID, n): (SMITH, A1, 0) for n in (2, 4, 6)},
        jump_team={(GAME_ID, 2): AWAY, (GAME_ID, 4): HOME},  # 6: liveData records no team
        incoming={(GAME_ID, 9): A1},
        double={(GAME_ID, 10): (SMITH, 0)},
    )
    counter: Counter[str] = Counter()
    d.evaluate_jumps(GAME_ID, game, [HOME, AWAY], ref, counter)
    # Jump ball 8 is not in the reference (liveData rejected the game) and is not counted.
    assert counter == {
        "D3:agree": 1,
        "E3:Foul:Personal:later:agree": 1,
        "E3:Foul:Personal:later:disagree": 1,
    }

    def slot(number: int, kind: str, cause: str, recovered: int | None, **extra: object) -> d.Slot:
        out = d.Slot(number, "1", "", kind, cause, "", HOME, SMITH, recovered=recovered)
        for key, value in extra.items():
            setattr(out, key, value)
        return out

    checked = [
        slot(4, "jump_ball", "blank_d3_open", HOME, recovered_team_only=True),
        slot(6, "jump_ball", "blank_d3_open", HOME, recovered_team_only=True),
        slot(9, "substitution", "name_ambiguous", A1),
        slot(10, "double_foul", "names_no_pair", 0, rules=["F2"]),
        slot(11, "substitution", "name_ambiguous", A1),
    ]
    for one in checked:
        d._check(one, GAME_ID, ref)
    assert [(s.reference, s.agrees) for s in checked] == [
        (HOME, True),
        (0, False),
        (A1, True),
        ([0, SMITH], True),
        (None, None),  # not in the reference: nothing measured
    ]


def test_load_reference_reads_team_recoveries_from_the_raw_actor(tmp_path: Path) -> None:
    import duckdb

    with duckdb.connect() as connection:
        connection.execute(
            f"COPY (SELECT '{GAME_ID}' AS game_id, true AS accepted, NULL::VARCHAR AS reason) "
            f"TO '{tmp_path / 'game_review.parquet'}' (FORMAT parquet)"
        )
        connection.execute(
            "COPY (SELECT * FROM (VALUES "
            f"('{GAME_ID}', 1, 'jump_ball', '5'), ('{GAME_ID}', 2, 'substitution', '7'), "
            f"('{GAME_ID}', 3, 'foul', '9')) t(game_id, seq, kind, source_event_id)) "
            f"TO '{tmp_path / 'event.parquet'}' (FORMAT parquet)"
        )
        connection.execute(
            "COPY (SELECT * FROM (VALUES "
            f"('{GAME_ID}', 1, 1, '{SMITH}', '{HOME}', '{SMITH}'), "
            f"('{GAME_ID}', 1, 2, '{A1}', '{AWAY}', '{A1}'), "
            f"('{GAME_ID}', 1, 3, NULL, NULL, '{AWAY}'), "
            f"('{GAME_ID}', 2, 2, '{YANG}', '{HOME}', '{YANG}'), "
            f"('{GAME_ID}', 3, 1, '{SMITH}', '{HOME}', '{SMITH}')"
            ") t(game_id, seq, slot, player_id, team_id, raw_actor_id)) "
            f"TO '{tmp_path / 'event_actor.parquet'}' (FORMAT parquet)"
        )
        ref = d.load_reference(connection, tmp_path)
    assert ref.accepted == {GAME_ID: True}
    assert ref.jump_team == {(GAME_ID, 5): AWAY}
    assert ref.jump_players == {(GAME_ID, 5): (SMITH, A1, 0)}
    assert ref.incoming == {(GAME_ID, 7): YANG}
    assert ref.double == {(GAME_ID, 9): (SMITH, 0)}


# --- report arithmetic ------------------------------------------------------------------------


def test_stage_counts_split_the_games_the_rules_leave() -> None:
    games = [f"g{i:02d}" for i in range(100)]
    simulated = [
        (g, "regular", i < 90, "" if i < 90 else "v3_native_unresolved")
        for i, g in enumerate(games)
    ]
    outcome = {
        "g90": "immaterial:matches_livedata",
        "g91": "immaterial:matches_livedata",
        "g92": "both_accept_differ:one_matches_livedata",
        "g93": "both_accept_differ:one_matches_livedata",
        "g94": "both_accept_differ:neither_matches_livedata",
        "g95": "neither",
    }
    live = {g: (True, None) for g in games}
    live.update({"g00": (False, "parser_error"), "g95": (False, "x"), "g96": (False, "x")})
    classified = {
        "expected": {"regular": 100},
        "accepted": {"regular": 80},
        "livedata_accepted": {"regular": 97},
    }
    found = d.stage_counts(classified, simulated, outcome, live)["regular"]
    assert {k: v for k, v in found.items() if k != "residual_after_rules_plus_immaterial"} == {
        "expected": 100,
        "floor_games": 97,
        "frozen_fallback": 80,
        "livedata_build": 97,
        "rules": 90,
        "rules_plus_immaterial": 92,
        "margin_rules_plus_immaterial": -5,
        "material": 3,
        "oracle_upper_bound": 95,
        "shared_with_livedata": 2,
        "livedata_only_evidence": 3,
        "rules_accept_livedata_rejects": ["g00|parser_error"],
    }


def test_rule_families_and_weakening_candidates() -> None:
    def game(gid: str, kind: str, slots: list[dict[str, object]]) -> dict[str, object]:
        return {"game_id": gid, "season_type": kind, "slots": slots}

    def s(rules: list[str], recovered: int | None, implied: dict[str, int], ref: int) -> dict:
        return {"rules": rules, "recovered": recovered, "implied": implied, "reference": ref}

    games = [
        game("a", "regular", [s(["S0"], SMITH, {}, SMITH)]),
        game("b", "regular", [s(["S0"], SMITH, {}, SMITH), s(["E3"], HOME, {"E3": HOME}, HOME)]),
        game("c", "regular", [s([], None, {"E2": HOME}, HOME)]),
        game("d", "playoffs", [s([], None, {"E8": AWAY}, HOME)]),
        game("e", "regular", [s(["S0"], SMITH, {}, SMITH)]),  # not recovered by the simulation
    ]
    accepted = {"a": True, "b": True, "e": False}
    assert d.rule_families(games, accepted) == {
        "E3/E6": {"games": 1, "alone": 0},
        "S0": {"games": 2, "alone": 1},
    }
    outcome = {
        "c": "both_accept_differ:one_matches_livedata",
        "d": "both_accept_differ:one_matches_livedata",
    }
    found = d.weakening_candidates(games, outcome)
    assert found["E2"] == {"games": {"regular": 1}, "agree": {"regular": 1}}
    assert found["E2+E8"] == {
        "games": {"playoffs": 1, "regular": 1},
        "agree": {"regular": 1},
    }


# --- patching -------------------------------------------------------------------------------


def test_patches_are_restored_after_an_exception() -> None:
    from bil.data import pilot, pilot_v3_native, pilot_v3_r4

    before = (
        pilot.cross_feeds,
        pilot_v3_r4.live_actions,
        pilot_v3_r4.v3_actions,
        pilot_v3_r4.live_from_v3,
        pilot_v3_native._Names,
        pilot_v3_native.recovering_team,
    )
    with pytest.raises(ValueError), d.without_livedata(), d.with_repairs({}):
        raise ValueError("boom")
    after = (
        pilot.cross_feeds,
        pilot_v3_r4.live_actions,
        pilot_v3_r4.v3_actions,
        pilot_v3_r4.live_from_v3,
        pilot_v3_native._Names,
        pilot_v3_native.recovering_team,
    )
    assert after == before


def test_with_repairs_refuses_to_fall_back_silently(tmp_path: Path) -> None:
    from bil.data import pilot_v3_r4

    game = [act(3, "Substitution", "", "SUB: Smith FOR Four", H4, HOME)]
    archive = _archive(tmp_path / "v3.tar.xz", game)
    forms = name_forms(SEASON)
    with d.with_repairs({}):
        loaded = pilot_v3_r4.v3_actions(archive)
        with pytest.raises(RuntimeError, match="no precomputed repairs"):
            pilot_v3_r4.live_from_v3(loaded[GAME_ID], forms, ROSTER, blank_jumps=True)
        with pytest.raises(RuntimeError, match="did not load"):
            pilot_v3_r4.live_from_v3(list(game), forms, ROSTER, blank_jumps=True)


def test_open_jump_games_is_symmetric_and_tracks_status_and_existing_unresolved(
    tmp_path: Path,
) -> None:
    import duckdb

    t0, t1 = tmp_path / "2024-25-trial0", tmp_path / "2024-25-trial1"
    t0.mkdir()
    t1.mkdir()
    with duckdb.connect() as conn:
        for folder in (t0, t1):
            conn.execute(
                f"COPY (SELECT '{GAME_ID}' AS game_id, 'regular' AS season_type) "
                f"TO '{folder / 'game_review.parquet'}' (FORMAT parquet)"
            )
            conn.execute(
                "COPY (SELECT * FROM (VALUES "
                f"('{GAME_ID}', 1, 1, 20, 0, 1000, 'h', 'a')"
                ") t(game_id, period, start_seq, end_seq, start_elapsed_ms, end_elapsed_ms, "
                "home_lineup_id, away_lineup_id)) "
                f"TO '{folder / 'stint.parquet'}' (FORMAT parquet)"
            )
        # trial0 has 1 merged possession (1..10) + status-only diff (11..15) + pre-existing unresolved (16..20).
        # trial1 splits (1..10) into (1..5) and (6..10), flips status on (11..15), keeps (16..20) unresolved.
        conn.execute(
            "COPY (SELECT * FROM (VALUES "
            f"('{GAME_ID}', 1, 1, 10, {HOME}, {AWAY}, 'miss', 'accepted'), "
            f"('{GAME_ID}', 1, 11, 15, {HOME}, {AWAY}, 'make', 'unresolved'), "
            f"('{GAME_ID}', 1, 16, 20, {AWAY}, {HOME}, 'tov', 'unresolved')"
            ") t(game_id, period, start_seq, end_seq, offense_team_id, defense_team_id, "
            "end_reason, status)) "
            f"TO '{t0 / 'possession.parquet'}' (FORMAT parquet)"
        )
        conn.execute(
            "COPY (SELECT * FROM (VALUES "
            f"('{GAME_ID}', 1, 1, 5, {HOME}, {AWAY}, 'tov', 'accepted'), "
            f"('{GAME_ID}', 1, 6, 10, {AWAY}, {HOME}, 'miss', 'accepted'), "
            f"('{GAME_ID}', 1, 11, 15, {HOME}, {AWAY}, 'make', 'accepted'), "
            f"('{GAME_ID}', 1, 16, 20, {AWAY}, {HOME}, 'tov', 'unresolved')"
            ") t(game_id, period, start_seq, end_seq, offense_team_id, defense_team_id, "
            "end_reason, status)) "
            f"TO '{t1 / 'possession.parquet'}' (FORMAT parquet)"
        )
    found = d.open_jump_games(tmp_path, "2024-25", [GAME_ID])["regular"]
    # 4 joined rows: (1..10 vs 1..5) diff, (NULL vs 6..10) diff, (11..15 status flip) diff, (16..20) unchanged unresolved
    assert found == {
        "games": 1,
        "possessions": 4,
        "affected_possessions": 3,
        "existing_unresolved": 1,
        "stints_differ": 0,
        "by_game": {GAME_ID: [4, 3, 1]},
    }


def test_mark_unresolved_option_takes_the_cheapest_material_games() -> None:
    stage = {"floor_games": 97, "rules_plus_immaterial": 95}
    simulated = {"possessions": 900, "unresolved": 0}
    # y has 1 affected + 3 existing_unresolved = 4 total; x has 2 + 0 = 2; z has 2 + 1 = 3.
    material = {"by_game": {"x": [50, 2, 0], "y": [50, 1, 3], "z": [100, 2, 1]}}
    immaterial = {"possessions": 50, "existing_unresolved": 1}
    found = d.mark_unresolved(stage, simulated, material, immaterial)
    assert found == {
        "accepted_all": 98,
        "unresolved_share_all": round((1 + 9) / 1150, 6),
        "games_needed": 2,
        "unresolved_share_needed": round((1 + 5) / 1100, 6),  # x (2) and z (3)
        "limit": 0.001,
    }
