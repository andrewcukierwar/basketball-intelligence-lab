"""#543 §3 estimator tests: protocol §4 fixtures FX1-FX3 and fallbacks."""

from datetime import date, datetime, timedelta, timezone

import pytest

from bil.data.availability_report import PlayerStatus, TeamSubmission
from bil.models.availability_minutes import Member, _adjust
from bil.models.availability_role_minutes import (
    DirectHistory,
    GameRecord,
    StintRecord,
    StreamRecord,
    build_direct_history,
    build_prospective_history,
    direct_transitions,
    in_history_window,
    is_regular_game,
    proportional_minutes,
    prospective_stream,
    proxy_stream,
    role_minutes,
    snap_support,
    substitution_shares,
    tier_for_minutes,
)

NAMES = ["X", "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "Z"]
PID = {name: index + 1 for index, name in enumerate(NAMES)}
ROWS = {
    "X": {"A": 8, "B": 3, "C": 2, "D": 6, "E": 5, "F": 2, "Z": 2},
    "A": {"B": 4, "C": 3, "D": 5, "E": 6, "F": 3, "G": 2, "H": 1, "Z": 1, "X": 3},
    "B": {"A": 5, "C": 4, "D": 3, "E": 4, "F": 2, "G": 2, "H": 1, "I": 1, "X": 1},
    "D": {"A": 3, "B": 2, "C": 2, "E": 8, "F": 5, "G": 2, "H": 1, "Z": 1, "X": 1},
    "E": {"A": 4, "B": 3, "C": 3, "D": 5, "F": 4, "G": 3, "H": 2, "I": 1},
    "Z": {"A": 2, "B": 1, "C": 1, "D": 2, "E": 3, "F": 2, "G": 1, "J": 1},
}
BBAR = {"X": 31, "A": 29, "B": 27, "D": 21, "E": 19, "Z": 18}
BASE = {
    "X": 34,
    "A": 32,
    "B": 28,
    "C": 24,
    "D": 22,
    "E": 20,
    "F": 18,
    "G": 16,
    "H": 14,
    "I": 12,
    "J": 10,
    "K": 10,
}


def fx_history(rows=None, extra=()):
    rows = ROWS if rows is None else rows
    transitions = []
    for leaver, receivers in rows.items():
        for receiver, count in receivers.items():
            transitions += [((PID[leaver],), (PID[receiver],))] * count
    transitions += list(extra)
    return build_direct_history(transitions, {PID[k]: float(v) for k, v in BBAR.items()})


def fx_baseline(extra=None):
    baseline = {PID[name]: float(value) for name, value in BASE.items()}
    if extra:
        baseline.update(extra)
    return baseline


def fx_roster(baseline):
    return sorted(baseline)


def by_name(minutes):
    return {NAMES[player - 1]: value for player, value in minutes.items()}


def rounded(minutes, places=2):
    return {name: round(value, places) for name, value in sorted(by_name(minutes).items())}


def test_fx1_pooling_exact():
    history = fx_history()
    assert history.support[PID["X"]] == 28
    assert history.support[PID["D"]] == 25
    result = role_minutes(fx_baseline(), {PID["X"]: 0.0}, fx_roster(fx_baseline()), history)
    assert result.label == "role_redistribution"
    shares = {NAMES[r - 1]: round(v, 4) for (x, r), v in result.shares.items() if x == PID["X"]}
    assert shares == {
        "A": 0.2703,
        "B": 0.1104,
        "C": 0.0886,
        "D": 0.2156,
        "E": 0.1950,
        "F": 0.0879,
        "G": 0.0182,
        "H": 0.0091,
        "I": 0.0040,
        "J": 0.0010,
        "K": 0.0,
    }
    assert rounded(result.emitted) == {
        "X": 0.0,
        "A": 41.19,
        "B": 31.75,
        "C": 27.01,
        "D": 29.33,
        "E": 26.63,
        "F": 20.99,
        "G": 16.62,
        "H": 14.31,
        "I": 12.14,
        "J": 10.04,
        "K": 10.0,
    }
    assert rounded(result.proportional) == {
        "X": 0.0,
        "A": 37.28,
        "B": 32.62,
        "C": 27.96,
        "D": 25.63,
        "E": 23.30,
        "F": 20.97,
        "G": 18.64,
        "H": 16.31,
        "I": 13.98,
        "J": 11.65,
        "K": 11.65,
    }
    assert abs(sum(result.emitted.values()) - 240.0) < 1e-9


def test_fx2_simultaneous_absences_exact():
    baseline = fx_baseline()
    result = role_minutes(
        baseline, {PID["X"]: 0.0, PID["D"]: 0.5}, fx_roster(baseline), fx_history()
    )
    assert result.label == "role_redistribution"
    assert rounded(result.emitted) == {
        "X": 0.0,
        "A": 45.06,
        "B": 33.79,
        "C": 28.98,
        "D": 11.00,
        "E": 31.84,
        "F": 24.14,
        "G": 17.90,
        "H": 14.95,
        "I": 12.26,
        "J": 10.10,
        "K": 10.00,
    }
    # Downgraded D keeps exactly a_D in the candidate (not learned sharing).
    assert result.emitted[PID["D"]] == 11.0
    assert rounded(result.proportional)["D"] == 13.54
    for leaver, expected in (
        (
            "X",
            {
                "A": 0.3368,
                "B": 0.1395,
                "C": 0.1149,
                "E": 0.2485,
                "F": 0.1136,
                "G": 0.0264,
                "H": 0.0132,
                "I": 0.0058,
                "J": 0.0015,
                "K": 0.0,
            },
        ),
        (
            "D",
            {
                "A": 0.1459,
                "B": 0.0950,
                "C": 0.0977,
                "E": 0.3085,
                "F": 0.2067,
                "G": 0.0910,
                "H": 0.0455,
                "I": 0.0055,
                "J": 0.0042,
                "K": 0.0,
            },
        ),
    ):
        shares = {
            NAMES[r - 1]: round(v, 4) for (x, r), v in result.shares.items() if x == PID[leaver]
        }
        assert shares == expected


def test_fx3a_thin_history_falls_back_to_proportional_exactly():
    rows = {name: dict(receivers) for name, receivers in ROWS.items()}
    rows["D"] = {"A": 2, "E": 5}  # N_D = 7 < 20
    baseline = fx_baseline()
    result = role_minutes(
        baseline, {PID["X"]: 0.0, PID["D"]: 0.5}, fx_roster(baseline), fx_history(rows)
    )
    assert result.label == "thin_history"
    assert result.emitted == result.proportional
    assert result.candidate is None


def test_fx3b_infeasible_cap_falls_back_and_logs_would_be():
    # V30 S40 T38 U36 W34 Y32 Z30; shares S.30/T.70 -> S49/T59 > 48.
    ids = {name: 101 + i for i, name in enumerate(["V", "S", "T", "U", "W", "Y", "Z"])}
    baseline = {
        ids[n]: float(v)
        for n, v in zip(
            ["V", "S", "T", "U", "W", "Y", "Z"], [30, 40, 38, 36, 34, 32, 30], strict=True
        )
    }
    transitions = [((ids["V"],), (ids["S"],))] * 30 + [((ids["V"],), (ids["T"],))] * 70
    history = build_direct_history(transitions, {ids["V"]: 30.0})
    result = role_minutes(baseline, {ids["V"]: 0.0}, sorted(baseline), history)
    assert result.label == "infeasible_cap"
    assert result.candidate is not None
    assert result.candidate[ids["S"]] == pytest.approx(49.0)
    assert result.candidate[ids["T"]] == pytest.approx(59.0)
    assert result.emitted == result.proportional
    assert result.emitted[ids["S"]] == pytest.approx(240 * 40 / 210)


def test_fx3c_cold_player_stays_zero_even_with_history():
    cold = 99
    # FX3c: nine X entries point at the cold player (b=0); never at K (b=10).
    history = fx_history(extra=[((PID["X"],), (cold,))] * 9)
    assert history.weights[(PID["X"], cold)] == 9.0
    baseline = fx_baseline({cold: 0.0})
    result = role_minutes(baseline, {PID["X"]: 0.0}, [*fx_roster(fx_baseline()), cold], history)
    assert result.label == "role_redistribution"
    assert result.emitted[cold] == 0.0
    assert cold not in result.receivers
    others = {player: value for player, value in result.emitted.items() if player != cold}
    assert (
        others
        == role_minutes(
            fx_baseline(), {PID["X"]: 0.0}, fx_roster(fx_baseline()), fx_history()
        ).emitted
    )


def test_fx3d_no_eligible_receiver():
    baseline = fx_baseline()
    multipliers = {
        PID["X"]: 0.0,
        **{player: 0.5 for player in fx_roster(baseline) if player != PID["X"]},
    }
    result = role_minutes(baseline, multipliers, fx_roster(baseline), fx_history())
    assert result.label == "no_eligible_receiver"
    assert result.emitted == result.proportional


def test_no_vacancy_and_undefined_share_thin():
    baseline = fx_baseline()
    result = role_minutes(baseline, {}, fx_roster(baseline), fx_history())
    assert result.label == "no_vacancy"
    assert result.emitted == result.proportional == baseline
    # All X history went outside R: sum_R u == 0 -> thin_history, not a pass.
    history = build_direct_history([((PID["X"],), (PID["Z"],))] * 25, {PID["X"]: 31.0})
    result = role_minutes(baseline, {PID["X"]: 0.0}, fx_roster(baseline), history)
    assert result.label == "thin_history"
    assert result.emitted == result.proportional
    assert (
        substitution_shares(
            PID["X"], baseline_minutes=34.0, receivers=fx_roster(baseline), history=history
        )
        is None
    )


def test_no_source_and_traded_vacated_player_are_thin():
    baseline = fx_baseline()
    no_source = DirectHistory(has_source=False)
    result = role_minutes(baseline, {PID["X"]: 0.0}, fx_roster(baseline), no_source)
    assert result.label == "thin_history"
    # A traded-in vacated player has no same-team leaver history on this team.
    history = fx_history()
    traded = PID["X"]
    without = DirectHistory(
        weights={k: v for k, v in history.weights.items() if k[0] != traded},
        support={k: v for k, v in history.support.items() if k != traded},
        historical_tier=history.historical_tier,
    )
    result = role_minutes(baseline, {traded: 0.0}, fx_roster(baseline), without)
    assert result.label == "thin_history"


def test_k_for_k_fractional_counts_and_skips():
    history = build_direct_history(
        [((1, 2), (3, 4)), ((5,), (6, 7)), ((8, 8), (9,)), ((), (10,))],
        {1: 30.0, 2: 20.0, 5: 10.0},
    )
    assert history.weights[(1, 3)] == 0.5
    assert history.weights[(2, 4)] == 0.5
    assert history.support == {1: 1.0, 2: 1.0}
    assert history.skipped_transitions == 3
    assert history.historical_tier[1] == "A"
    assert tier_for_minutes(25.0) == "A"
    assert tier_for_minutes(15.0) == "B"
    assert tier_for_minutes(14.9) == "C"
    assert tier_for_minutes(0.0) is None


def test_direct_transition_extraction_same_period_only():
    def stint(seq, period, home, away):
        return StintRecord("0020000001", 1, seq, period, seq * 1000, home, away)

    stints = [
        stint(1, 1, (1, 2, 3, 4, 5), (6, 7, 8, 9, 10)),
        stint(2, 1, (1, 2, 3, 4, 11), (6, 7, 8, 9, 10)),
        stint(3, 2, (1, 2, 3, 12, 11), (6, 7, 8, 9, 13)),
    ]
    transitions = direct_transitions(stints)
    assert len(transitions) == 1
    assert transitions[0].out_players == (5,)
    assert transitions[0].in_players == (11,)
    assert transitions[0].pre_lineup == (1, 2, 3, 4, 5)


def test_proportional_parity_with_frozen_170_adjust():
    baseline = {1: 120.0, 2: 80.0, 3: 40.0}
    members = {
        1: Member(1, "h", "One, Test"),
        2: Member(2, "h", "Two, Test"),
        3: Member(3, "h", "Three, Test"),
    }
    submission = TeamSubmission(
        game_date=date(2026, 1, 3),
        matchup="AAA@BBB",
        team="Home",
        status="reported",
        players=(
            PlayerStatus("Two, Test", "questionable", 1, 1.0),
            PlayerStatus("Three, Test", "out", 1, 2.0),
        ),
        issues=(),
    )
    expected, label, _ = _adjust(baseline, members, submission)
    assert label == "availability"
    result = role_minutes(baseline, {2: 0.5, 3: 0.0}, [1, 2, 3], DirectHistory(has_source=False))
    assert result.label == "thin_history"
    for player, value in expected.items():
        assert result.emitted[player] == pytest.approx(value)
    assert result.emitted[3] == 0.0


def test_clock_selection_and_regular_filter():
    origin = datetime(2024, 11, 1, 0, 30, tzinfo=timezone.utc)
    early = StreamRecord(
        "0020000001", 1, 1, origin - timedelta(days=2), date(2024, 10, 20), True, "accepted"
    )
    late = StreamRecord(
        "0020000001", 2, 1, origin + timedelta(days=30), date(2024, 10, 30), True, "accepted"
    )
    incomplete = StreamRecord(
        "0020000001", 3, 1, origin - timedelta(hours=1), date(2024, 10, 31), False, "accepted"
    )
    assert prospective_stream([early, late, incomplete], origin) is early
    assert prospective_stream([late], origin) is None
    assert proxy_stream([early, late, incomplete], date(2024, 10, 25)) is early
    assert proxy_stream([early], date(2024, 10, 20)) is None  # strict observed < dev_date
    game = GameRecord("0020000001", date(2024, 10, 30), "regular", "h", "a", 1)
    assert is_regular_game(game)
    assert (
        is_regular_game(GameRecord("0040000001", date(2024, 10, 30), "regular", "h", "a", 1))
        is False
    )
    assert in_history_window(
        date(2023, 11, 2), date(2024, 11, 1)
    )  # exactly -365d window edge in range
    assert not in_history_window(date(2024, 11, 1), date(2024, 11, 1))
    assert not in_history_window(date(2023, 11, 1), date(2024, 11, 1))


def test_baseline_contract_validation():
    with pytest.raises(ValueError):
        role_minutes({1: 100.0}, {}, [1, 2], DirectHistory())
    with pytest.raises(ValueError):
        role_minutes({1: 240.0}, {}, [2], DirectHistory())


def test_all_zero_baseline_is_unavailable_not_no_vacancy():
    with pytest.raises(ValueError, match="all-zero baseline is unavailable"):
        role_minutes({1: 0.0, 2: 0.0}, {}, [1, 2], DirectHistory())
    with pytest.raises(ValueError, match="all-zero baseline is unavailable"):
        role_minutes({}, {}, [1, 2], DirectHistory())
    with pytest.raises(ValueError, match="all-zero baseline is unavailable"):
        proportional_minutes({1: 0.0, 2: 0.0}, {}, [1, 2])


def test_support_roundoff_snaps_to_integer_at_threshold():
    # Mathematically integral counts corrupted only by float roundoff.
    assert snap_support(19.999999999999996) == 20.0
    assert snap_support(20.000000000000004) == 20.0
    assert snap_support(19.999999) == 19.999999  # real shortfall is not snapped
    assert snap_support(19.5) == 19.5
    # Repeated 1/3 and 1/5 accumulation in the builder lands exactly on 20.
    for size in (3, 5):
        leavers = tuple(range(1, size + 1))
        receivers = tuple(range(size + 1, 2 * size + 1))
        history = build_direct_history([(leavers, receivers)] * 20, {1: 30.0})
        assert history.support[1] == 20.0
    # Candidate path: a support of 19.999...996 for a true-20 vacated player
    # must not fall back to thin_history.
    baseline = fx_baseline()
    base_history = fx_history()
    history = DirectHistory(
        weights=base_history.weights,
        support={
            player: (19.999999999999996 if player == PID["X"] else value)
            for player, value in base_history.support.items()
        },
        historical_tier=base_history.historical_tier,
    )
    result = role_minutes(baseline, {PID["X"]: 0.0}, fx_roster(baseline), history)
    assert result.label == "role_redistribution"


def test_direct_transitions_never_invent_subs_across_stint_seq_gaps():
    def stint(seq, period, home, away):
        return StintRecord("0020000001", 1, seq, period, seq * 1000, home, away)

    gapped = [
        stint(1, 1, (1, 2, 3, 4, 5), (6, 7, 8, 9, 10)),
        stint(3, 1, (1, 2, 3, 4, 11), (6, 7, 8, 9, 10)),
    ]
    assert direct_transitions(gapped) == ()
    duplicated = [
        stint(1, 1, (1, 2, 3, 4, 5), (6, 7, 8, 9, 10)),
        stint(1, 1, (1, 2, 3, 4, 11), (6, 7, 8, 9, 10)),
    ]
    assert direct_transitions(duplicated) == ()


ORIGIN = datetime(2024, 11, 15, 23, 30, tzinfo=timezone.utc)  # 2024-11-15 in New York
TEAM = "TEAM"
OPP = "OPP"
AWAY = (21, 22, 23, 24, 25)
LINEUP_A = (1, 2, 3, 4, 5)
LINEUP_B = (6, 2, 3, 4, 5)
LINEUP_C = (7, 2, 3, 4, 5)
BBAR_BY_PLAYER = {1: 30.0, 6: 10.0}


def _stints(game_id, revision, lineups, home=True):
    rows = []
    for index, lineup in enumerate(lineups, start=1):
        home_players, away_players = (lineup, AWAY) if home else (AWAY, lineup)
        rows.append(
            StintRecord(game_id, revision, index, 1, index * 60_000, home_players, away_players)
        )
    return rows


def _alternating(game_id, revision, pairs, home=True):
    # 2*pairs transitions alternating direction: `pairs` in each direction.
    lineups = [LINEUP_A if index % 2 == 0 else LINEUP_B for index in range(2 * pairs + 1)]
    return _stints(game_id, revision, lineups, home=home)


def _game(game_id, day, home=TEAM, away=OPP, season_type="regular", revision=1):
    return GameRecord(game_id, day, season_type, home, away, revision)


def _stream(game_id, revision, available_at, *, official=1, complete=True, quality="accepted"):
    return StreamRecord(
        game_id, revision, official, available_at, date(2024, 10, 20), complete, quality
    )


def _clean_prospective_records():
    games = [_game("0022400100", date(2024, 10, 20))]
    streams = [_stream("0022400100", 1, ORIGIN - timedelta(days=5))]
    stints = _alternating("0022400100", 1, 20)
    return games, streams, stints


def test_prospective_builder_future_stints_cannot_change_history_or_forecast():
    games, streams, stints = _clean_prospective_records()
    clean = build_prospective_history(
        games, streams, stints, team_id=TEAM, origin=ORIGIN, historical_bbar=BBAR_BY_PLAYER
    )
    assert clean.support == {1: 20.0, 6: 20.0}
    assert clean.weights[(1, 6)] == 20.0
    assert clean.historical_tier == {1: "A", 6: "C"}

    # Pollute with evidence that must never reach an origin-time history:
    # a later revision of the same game, future and same-day games, an
    # incomplete stream, a bulk-captured (late available_at) game, a game
    # just outside the 365-day window, and the opponent's home game.
    def bogus_stints(gid, rev):
        return _stints(gid, rev, [LINEUP_A, LINEUP_C])

    extra_games = [
        _game("0022400200", date(2024, 12, 1)),
        _game("0022400300", date(2024, 11, 15)),
        _game("0022400400", date(2024, 11, 1)),
        _game("0022400500", date(2024, 11, 5)),
        _game("0022400600", date(2023, 11, 15)),
        _game("0022400700", date(2024, 11, 10), home=OPP, away="OTHER"),
    ]
    extra_streams = [
        _stream("0022400100", 2, ORIGIN + timedelta(days=1)),
        _stream("0022400200", 1, ORIGIN - timedelta(days=1)),
        _stream("0022400300", 1, ORIGIN - timedelta(hours=1)),
        _stream("0022400400", 1, ORIGIN - timedelta(days=2), complete=False),
        _stream("0022400500", 1, ORIGIN + timedelta(days=30)),
        _stream("0022400600", 1, ORIGIN - timedelta(days=3)),
        _stream("0022400700", 1, ORIGIN - timedelta(days=2)),
    ]
    extra_stint_rows = (
        bogus_stints("0022400100", 2)
        + [
            row
            for gid in ("0022400200", "0022400300", "0022400400", "0022400500", "0022400600")
            for row in bogus_stints(gid, 1)
        ]
        + _stints("0022400700", 1, [LINEUP_A, LINEUP_C], home=False)
    )
    polluted = build_prospective_history(
        [*games, *extra_games],
        [*streams, *extra_streams],
        [*stints, *extra_stint_rows],
        team_id=TEAM,
        origin=ORIGIN,
        historical_bbar=BBAR_BY_PLAYER,
    )
    assert polluted == clean

    # End to end: the frozen forecast at origin is identical either way.
    baseline = {1: 30.0, 2: 45.0, 3: 45.0, 4: 45.0, 5: 45.0, 6: 10.0, 7: 20.0}
    roster = sorted(baseline)
    expected = role_minutes(baseline, {1: 0.0}, roster, clean)
    actual = role_minutes(baseline, {1: 0.0}, roster, polluted)
    assert actual.label == expected.label == "role_redistribution"
    assert actual.emitted == expected.emitted
    assert actual.emitted[6] == pytest.approx(40.0)
    assert actual.emitted[1] == 0.0


def test_prospective_builder_window_edges_and_no_source():
    inside = build_prospective_history(
        [_game("0022400100", date(2023, 11, 16))],
        [_stream("0022400100", 1, ORIGIN - timedelta(days=5))],
        _stints("0022400100", 1, [LINEUP_A, LINEUP_B]),
        team_id=TEAM,
        origin=ORIGIN,
        historical_bbar={1: 30.0},
    )
    assert inside.has_source and inside.weights == {(1, 6): 1.0}
    outside = build_prospective_history(
        [_game("0022400100", date(2023, 11, 15))],
        [_stream("0022400100", 1, ORIGIN - timedelta(days=5))],
        _stints("0022400100", 1, [LINEUP_A, LINEUP_B]),
        team_id=TEAM,
        origin=ORIGIN,
        historical_bbar={1: 30.0},
    )
    assert not outside.has_source and outside.weights == {}
    # Bulk-capture clock: available_at after origin joins nothing (thin source).
    late = build_prospective_history(
        [_game("0022400100", date(2024, 10, 20))],
        [_stream("0022400100", 1, ORIGIN + timedelta(days=365))],
        _stints("0022400100", 1, [LINEUP_A, LINEUP_B]),
        team_id=TEAM,
        origin=ORIGIN,
        historical_bbar={1: 30.0},
    )
    assert not late.has_source


def test_prospective_builder_rejects_ambiguous_evidence():
    games, streams, stints = _clean_prospective_records()
    kwargs = dict(team_id=TEAM, origin=ORIGIN, historical_bbar=BBAR_BY_PLAYER)
    with pytest.raises(ValueError, match="duplicate game record"):
        build_prospective_history([games[0], games[0]], streams, stints, **kwargs)
    tied = [
        _stream("0022400100", 2, ORIGIN - timedelta(days=1)),
        StreamRecord(
            "0022400100", 2, 1, ORIGIN - timedelta(days=1), date(2024, 10, 21), True, "accepted"
        ),
    ]
    with pytest.raises(ValueError, match="ambiguous stream revision tie"):
        build_prospective_history(games, [*streams, *tied], stints, **kwargs)
    with pytest.raises(ValueError, match="joins missing game revision"):
        build_prospective_history(
            games,
            [_stream("0022400100", 1, ORIGIN - timedelta(days=5), official=9)],
            stints,
            **kwargs,
        )
    with pytest.raises(ValueError, match="duplicate stint_seq"):
        build_prospective_history(games, streams, [*stints, stints[-1]], **kwargs)
    with pytest.raises(ValueError, match="both sides"):
        build_prospective_history(
            [_game("0022400100", date(2024, 10, 20), home=TEAM, away=TEAM)],
            streams,
            stints,
            **kwargs,
        )
