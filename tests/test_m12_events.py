"""Fixtures for M12 possession-event channels (#555).

Hand-computed stream accounting (zero opportunities, a late intentional
foul, repeated misses in one possession, an and-one, retained dead-ball
free throws), strictly-earlier / same-day / future mutation proofs for the
walk-forward forecasts, per-FGA rates above 1, and a synthetic pilot-table
loader fixture.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from bil.models.m12_events import (
    PilotCounts,
    StreamEvent,
    TeamGameEventRow,
    account_event_stream,
    build_event_rows,
    forecast_rows,
    reconstruct_rates,
    retained_possession_foul_trips,
    score_forecasts,
    with_box_team_oreb,
)


def ev(team: str, kind: str, **kwargs: object) -> StreamEvent:
    return StreamEvent(team_id=team, kind=kind, **kwargs)  # type: ignore[arg-type]


# --- stream accounting --------------------------------------------------------


def test_repeated_misses_are_continuations_of_one_possession() -> None:
    events = [
        ev("A", "missed_shot", rebound="offensive_credited"),
        ev("A", "missed_shot", rebound="offensive_team"),
        ev("A", "missed_shot", rebound="offensive_credited"),
        ev("A", "made_shot"),
        ev("B", "turnover", steal=True),
    ]
    counts = account_event_stream(events)
    a = counts["A"]
    assert a.possessions == 1  # three misses, one possession, never invented
    assert a.fga == 4 and a.fgm == 1
    assert a.reb_fg_off_credited == 2 and a.reb_fg_off_team == 1
    assert a.cont_poss_3plus == 1 and a.cont_poss_0 == 0
    assert counts["B"].possessions == 1 and counts["B"].tov_live == 1


def test_late_intentional_foul_adds_trips_not_possessions() -> None:
    events = [
        ev("A", "made_shot"),
        ev("B", "missed_shot", rebound="defensive_credited"),
        ev("B", "foul"),  # intentional foul by the defence, possession retained by A
        ev("A", "free_throw", made=True, final_ft=False),
        ev("A", "free_throw", made=True, final_ft=True),
        ev("B", "made_shot"),
    ]
    counts = account_event_stream(events)
    a, b = counts["A"], counts["B"]
    assert a.possessions == 2  # made shot + the intentional-foul trip
    assert b.possessions == 2
    assert a.fta_ordinary == 2 and a.ftm_ordinary == 2
    assert a.shooting_foul_trips == 1 and a.and_one_trips == 0
    assert b.fouls_committed == 1
    assert a.fga == 1  # FTA/FGA = 2.0 here; scoring treats it as a rate, not a probability


def test_and_one_and_retained_deadball() -> None:
    events = [
        ev("A", "made_shot"),
        ev("A", "free_throw", made=True, ft_class="ordinary"),  # and-one, same possession
        ev("B", "free_throw", made=True, ft_class="technical"),  # retained, no trip
        ev("B", "turnover", team_only=True),  # dead team turnover ends B's possession
        ev("A", "missed_shot", rebound="defensive_team"),
    ]
    counts = account_event_stream(events)
    a, b = counts["A"], counts["B"]
    assert a.possessions == 2 and a.and_one_trips == 1
    assert a.fta_ordinary == 1 and a.fga == 2
    assert b.possessions == 1  # dead-ball FT inside B's possession created none of its own
    assert b.fta_technical == 1 and b.retained_deadball_ft() == 1
    assert b.tov_dead == 1 and b.tov_team_only == 1
    assert a.reb_fg_def_team == 1


def test_missed_final_ft_offensive_rebound_continues() -> None:
    events = [
        ev("A", "free_throw", made=False, final_ft=False),
        ev("A", "free_throw", made=False, final_ft=True, rebound="offensive_credited"),
        ev("A", "made_shot"),
    ]
    counts = account_event_stream(events)
    a = counts["A"]
    assert a.possessions == 1
    assert a.nonfinal_missed_ft == 1  # the missed first attempt of the trip
    assert a.reb_ft_off_credited == 1 and a.cont_poss_1 == 1
    assert a.shooting_foul_trips == 1


def test_zero_opportunities_stream_and_rates() -> None:
    from bil.models.m12_events import StreamCounts

    events = [ev("A", "period_end"), ev("B", "turnover", steal=True)]
    counts = account_event_stream(events)
    a = counts.get("A", StreamCounts())
    assert a.possessions == 0
    assert a.fga == 0 and a.fta_ordinary == 0
    pilot = a.to_pilot_counts()
    assert pilot.fta_ordinary == 0 and pilot.and_one_trips == 0
    assert pilot.fouls_drawn is None  # stream does not attribute drawn fouls


def test_invalid_transitions_raise() -> None:
    with pytest.raises(ValueError, match="no rebound"):
        account_event_stream([ev("A", "made_shot", rebound="offensive_credited")])
    with pytest.raises(ValueError, match="inside"):
        account_event_stream(
            [
                ev("A", "missed_shot", rebound="offensive_credited"),
                ev("B", "made_shot"),
                ev("A", "made_shot"),
            ]
        )
    with pytest.raises(ValueError, match="needs a rebound"):
        account_event_stream([ev("A", "missed_shot")])


# --- merged rows / forecasts ---------------------------------------------------


def make_row(
    game_id: str,
    team_id: str,
    day: date,
    *,
    tov: int = 12,
    poss: int = 100,
    fga: int = 80,
    fta: int = 20,
    ftm: int = 15,
    oreb: int = 10,
    dreb: int = 30,
    pilot: PilotCounts | None = None,
    admitted: bool = True,
    year: int = 2021,
) -> TeamGameEventRow:
    opp = "B" if team_id == "A" else "A"
    return TeamGameEventRow(
        game_id=game_id,
        team_id=team_id,
        opp_team_id=opp,
        season_start_year=year,
        game_date=day,
        tier="gold",
        admitted=admitted,
        possessions=float(poss),
        tov=tov,
        fga=fga,
        ftm=ftm,
        fta=fta,
        oreb=oreb,
        dreb=dreb,
        team_oreb_box=None,
        pilot=pilot
        or PilotCounts(
            tov_live=6,
            tov_dead=6,
            tov_other_status=0,
            tov_team_only=0,
            fta_ordinary=18,
            fta_technical=1,
            fta_flagrant=1,
            fta_unknown_class=0,
            fouls_committed=20,
            fouls_drawn=20,
            and_one_trips=2,
            shooting_foul_trips=8,
            reb_fg_off_credited=8,
            reb_fg_off_team=2,
            reb_fg_def_credited=28,
            reb_fg_def_team=4,
            reb_ft_off_credited=0,
            reb_ft_off_team=1,
            reb_ft_def_credited=3,
            reb_ft_def_team=0,
            pilot_oreb_credited=8,
            pilot_team_oreb=3,
            pilot_dreb_credited=31,
            pilot_team_dreb=4,
        ),
        quality_flags=(),
    )


def game_rows(game_id: str, day: date, **kwargs: object) -> list[TeamGameEventRow]:
    return [make_row(game_id, "A", day, **kwargs), make_row(game_id, "B", day, **kwargs)]  # type: ignore[arg-type]


def test_reconstruct_rates_from_counts() -> None:
    day = date(2021, 10, 19)
    a, b = game_rows("0022100001", day)
    rates = reconstruct_rates(a, b)
    assert rates["tov_rate"] == pytest.approx(12 / 100)
    assert rates["ft_rate"] == pytest.approx(20 / 80)
    assert rates["ftr_ordinary"] == pytest.approx(18 / 80)
    assert rates["ft_conversion"] == pytest.approx(15 / 20)
    assert rates["tov_live_share"] == pytest.approx(0.5)
    assert rates["tov_dead_share"] == pytest.approx(0.5)
    assert rates["orb_share_box"] == pytest.approx(10 / 40)
    assert rates["orb_given_reboundable_miss"] == pytest.approx(11 / 46)
    assert rates["shooting_foul_trips_per_fga"] == pytest.approx(8 / 80)
    assert rates["fouls_drawn_per_possession"] == pytest.approx(20 / 100)
    assert rates["orb_share_incl_team_box_oreb"] is None  # box team_oreb not attached
    attached = with_box_team_oreb([a], {("0022100001", "A"): 2})[0]
    assert reconstruct_rates(attached, b)["orb_share_incl_team_box_oreb"] == pytest.approx(12 / 42)
    assert retained_possession_foul_trips(a) is None  # unsupported classification stays None


def test_orb_share_box_denominator_uses_opponent_dreb_once() -> None:
    """#602 regression: ``TeamGameEventRow.dreb`` already stores the OPPONENT's
    defensive rebounds (``build_event_rows`` sets ``dreb=target.opp_dreb``,
    where ``opp_dreb`` is the opponent box dreb). The orb_share_box
    denominator must be own oreb + that field exactly once; using
    ``opp.dreb`` double-swaps to own oreb + own dreb.

    Asymmetric fixture (box truth): A oreb=10, A own dreb=40; B oreb=20,
    B own dreb=30. Hence row A carries dreb=30 (= B dreb) and row B carries
    dreb=40 (= A dreb). True shares: A 10/(10+30)=0.25, B 20/(20+40)=1/3.
    Buggy values were A 10/(10+40)=0.20 and B 20/(20+30)=0.40.
    """
    from bil.models.m12_events import channel_actual, defense_counts, offense_counts

    day = date(2021, 10, 19)
    a = make_row("0022100001", "A", day, oreb=10, dreb=30)
    b = make_row("0022100001", "B", day, oreb=20, dreb=40)
    assert offense_counts(a, b, "orb_share_box") == (10, 40)
    assert offense_counts(b, a, "orb_share_box") == (20, 60)
    # Defence counts are the opponent's offence counts through the same fix.
    assert defense_counts(a, b, "orb_share_box") == (20, 60)
    assert defense_counts(b, a, "orb_share_box") == (10, 40)
    assert channel_actual(a, b, "orb_share_box") == (10, 40)
    assert reconstruct_rates(a, b)["orb_share_box"] == pytest.approx(10 / 40)
    assert reconstruct_rates(a, b)["orb_share_box"] != pytest.approx(10 / 50)  # buggy
    assert reconstruct_rates(b, a)["orb_share_box"] == pytest.approx(20 / 60)
    assert reconstruct_rates(b, a)["orb_share_box"] != pytest.approx(20 / 50)  # buggy
    # The team-box-oreb derivative shares the same denominator term.
    attached = with_box_team_oreb([a], {("0022100001", "A"): 2})[0]
    assert reconstruct_rates(attached, b)["orb_share_incl_team_box_oreb"] == pytest.approx(12 / 42)
    assert reconstruct_rates(attached, b)["orb_share_incl_team_box_oreb"] != pytest.approx(
        12 / 52
    )  # buggy
    # Forecast path: day-1 A control/defence priors accumulate the true
    # counts (league rate after day0 = 30/100 = 0.3 either way).
    rows = [a, b] + game_rows("0022100002", day + timedelta(days=1))
    forecasts = {(f.game_id, f.team_id): f for f in forecast_rows(rows)}
    channel = forecasts[("0022100002", "A")].channel("orb_share_box")
    assert channel.offense_denominator_prior == 40
    assert channel.offense_events_prior == 10
    # Opponent B's defence cell is A's offence counts against B: (10, 40);
    # the buggy denominator was 50 on both cells.
    assert channel.defense_denominator_prior == 40
    assert channel.defense_events_prior == 10
    assert forecasts[("0022100002", "A")].control("orb_share_box") == pytest.approx(
        (10 + 250 * 0.3) / (40 + 250)
    )


def test_zero_denominator_rates_are_none_not_zero() -> None:
    day = date(2021, 10, 19)
    a = make_row("0022100001", "A", day, fga=0, fta=0, ftm=0)
    b = make_row("0022100001", "B", day)
    rates = reconstruct_rates(a, b)
    assert rates["ft_rate"] is None and rates["ft_conversion"] is None
    assert rates["tov_rate"] == pytest.approx(12 / 100)


def test_first_game_uses_frozen_priors_with_named_modes() -> None:
    day = date(2021, 10, 19)
    forecasts = forecast_rows(game_rows("0022100001", day))
    first = forecasts[0]
    assert not hasattr(first, "admitted_target")  # grade-side metadata stays off predictions
    assert first.candidate("tov_rate") == pytest.approx(0.140)
    assert first.channel("tov_rate").candidate_mode == "frozen_prior_fallback"
    assert first.channel("tov_rate").control_mode == "frozen_prior_fallback"
    assert first.forecast_origin_utc.startswith("2021-10-19T04:00:00")
    assert first.time_basis == "retrospective_date_proxy"


def test_forecast_uses_offense_and_defense_components() -> None:
    day0 = date(2021, 10, 19)
    rows = game_rows("0022100001", day0, tov=20) + game_rows("0022100002", day0 + timedelta(days=1))
    forecasts = {(f.game_id, f.team_id): f for f in forecast_rows(rows)}
    second = forecasts[("0022100002", "A")]
    channel = second.channel("tov_rate")
    assert channel.candidate_mode == "offense_defense"
    assert channel.offense_events_prior == 20 and channel.offense_denominator_prior == 100
    assert channel.defense_events_prior == 20
    assert channel.control_mode == "trailing_team_only"
    # Control is the shrunk team-only rate, candidate also uses the defence.
    shrunk = (20 + 250 * 0.20) / (100 + 250)
    assert second.control("tov_rate") == pytest.approx(shrunk)


def test_future_mutation_cannot_change_earlier_forecasts() -> None:
    day0 = date(2021, 10, 19)
    base = (
        game_rows("0022100001", day0)
        + game_rows("0022100002", day0 + timedelta(days=2))
        + game_rows("0022100003", day0 + timedelta(days=4))
    )
    before = {(f.game_id, f.team_id): f for f in forecast_rows(base)}
    mutated = base[:-2] + game_rows("0022100003", day0 + timedelta(days=4), tov=99, fta=99)
    after = {(f.game_id, f.team_id): f for f in forecast_rows(mutated)}
    for key in before:
        if key[0] != "0022100003":
            assert before[key] == after[key]
    # Adding a further-future game also leaves earlier forecasts byte-identical.
    extended = {
        (f.game_id, f.team_id): f
        for f in forecast_rows(base + game_rows("0022100004", day0 + timedelta(days=9)))
    }
    for key in before:
        assert before[key] == extended[key]


def test_same_day_mutation_cannot_change_same_day_forecasts() -> None:
    day0 = date(2021, 10, 19)
    rows = game_rows("0022100001", day0) + game_rows("0022100002", day0)
    before = {(f.game_id, f.team_id): f for f in forecast_rows(rows)}
    mutated = game_rows("0022100001", day0) + game_rows("0022100002", day0, tov=99, fta=1)
    after = {(f.game_id, f.team_id): f for f in forecast_rows(mutated)}
    assert before == after  # state updates only after the whole date batch


def test_ft_rate_above_one_is_a_rate_not_clipped_probability() -> None:
    day0 = date(2021, 10, 19)
    crazy = game_rows("0022100001", day0, fga=10, fta=30, ftm=24)
    rows = crazy + game_rows("0022100002", day0 + timedelta(days=1))
    forecasts = {(f.game_id, f.team_id): f for f in forecast_rows(rows)}
    second = forecasts[("0022100002", "A")]
    # League rate after day 0 is 60/20 = 3.0; offence-only control is the
    # shrunk 3.0 and the multiplicative candidate stays 3*3/3 = 3.0 (> 1).
    assert second.control("ft_rate") == pytest.approx(3.0)
    assert second.candidate("ft_rate") == pytest.approx(3.0)
    scored = score_forecasts(rows, list(forecasts.values()), draws=50)
    fold = scored["folds"]["fold_2021_22"]["channels"]["ft_rate"]
    assert fold["count_score_kind"] == "poisson_nll_per_trial"
    assert fold["brier_per_trial_candidate"] is None
    prob = scored["folds"]["fold_2021_22"]["channels"]["tov_rate"]
    assert prob["count_score_kind"] == "binomial"


def test_trip_and_foul_rate_channels_scored_as_counts() -> None:
    day0 = date(2021, 10, 19)
    rows: list[TeamGameEventRow] = []
    for i in range(4):
        rows += game_rows(f"002210000{i + 1}", day0 + timedelta(days=3 * i))
    forecasts = forecast_rows(rows)
    scored = score_forecasts(rows, forecasts, draws=50)
    for name in ("shooting_foul_trips_per_fga", "fouls_drawn_per_possession"):
        channel = scored["folds"]["fold_2021_22"]["channels"][name]
        assert channel["count_score_kind"] == "poisson_nll_per_trial"
        assert channel["brier_per_trial_candidate"] is None
        assert channel["rows_scored"] == 8
        assert channel["paired_week_ci95"] is not None
        assert channel["calibration_gap_candidate_minus_actual"] is not None
    second = forecasts[-1]
    assert second.candidate("shooting_foul_trips_per_fga") > 0
    assert second.candidate("fouls_drawn_per_possession") > 0


def test_unknown_fouls_drawn_excluded_not_zero() -> None:
    from bil.models.m12_events import channel_actual

    day0 = date(2021, 10, 19)
    pilot = PilotCounts(tov_live=6, tov_dead=6, fouls_drawn=None, shooting_foul_trips=None)
    a = make_row("0022100001", "A", day0, pilot=pilot)
    b = make_row("0022100001", "B", day0, pilot=pilot)
    assert channel_actual(a, b, "fouls_drawn_per_possession") is None
    assert channel_actual(a, b, "shooting_foul_trips_per_fga") is None
    scored = score_forecasts([a, b], forecast_rows([a, b]), draws=10)
    channel = scored["folds"]["fold_2021_22"]["channels"]["fouls_drawn_per_possession"]
    assert channel["rows_scored"] == 0
    assert channel["scoring"] == "undefined_no_scored_rows"


def test_pin_verification_helpers(tmp_path: object) -> None:
    import hashlib
    import json
    from pathlib import Path

    from bil.models.m12_events import verify_pilot_artifacts, verify_sha256

    root = Path(str(tmp_path))  # type: ignore[arg-type]
    data = root / "event.parquet"
    data.write_bytes(b"events")
    digest = hashlib.sha256(b"events").hexdigest()
    verify_sha256(data, digest, label="test artifact")
    with pytest.raises(ValueError, match="differs from pin"):
        verify_sha256(data, "0" * 64, label="test artifact")
    manifest = {
        "output_artifacts": [
            {"filename": "game.parquet", "sha256": hashlib.sha256(b"g").hexdigest()},
            {"filename": "event.parquet", "sha256": digest},
            {"filename": "event_actor.parquet", "sha256": hashlib.sha256(b"a").hexdigest()},
            {"filename": "possession.parquet", "sha256": hashlib.sha256(b"p").hexdigest()},
        ]
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for name, payload in (("game", b"g"), ("event_actor", b"a"), ("possession", b"p")):
        (root / f"{name}.parquet").write_bytes(payload)
    manifest_sha = hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
    verify_pilot_artifacts(root, manifest_sha)
    with pytest.raises(ValueError, match="differs from pin"):
        verify_pilot_artifacts(root, "0" * 64)
    data.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="differs from pin"):
        verify_pilot_artifacts(root, manifest_sha)


def test_scoring_hand_computed_and_deterministic_bootstrap() -> None:
    day0 = date(2021, 10, 19)
    rows: list[TeamGameEventRow] = []
    for i in range(6):
        rows += game_rows(f"002210000{i + 1}", day0 + timedelta(days=3 * i), tov=10 + i)
    forecasts = forecast_rows(rows)
    scored = score_forecasts(rows, forecasts, draws=200, seed=535)
    again = score_forecasts(rows, forecasts, draws=200, seed=535)
    assert scored == again
    channel = scored["folds"]["fold_2021_22"]["channels"]["tov_rate"]
    assert channel["rows_scored"] == 12
    assert channel["actual_denominator"] == 1200
    assert channel["paired_week_ci95"] is not None
    assert channel["paired_game_ci95_sensitivity"] is not None


def test_build_event_rows_filters_regular_and_pairs() -> None:
    from bil.data.pace_four_factors import BoxTeamGame, PbpTeamGame, build_targets

    def box(team: str, opp: str, game_id: str) -> BoxTeamGame:
        return BoxTeamGame(
            game_id=game_id,
            team_id=team,
            opp_team_id=opp,
            season_start_year=2021,
            season_type="regular",
            game_date=date(2021, 10, 19),
            minutes=48.0,
            fgm=40,
            fga=80,
            fg3m=10,
            fg3a=30,
            ftm=15,
            fta=20,
            oreb=10,
            dreb=30,
            reb=40,
            tov=12,
            team_oreb=2,
        )

    boxes = [box("A", "B", "0022100001"), box("B", "A", "0022100001"), box("A", "B", "0042100001")]
    targets = build_targets(
        boxes,
        [
            PbpTeamGame(game_id="0022100001", team_id="A", accepted_possessions=89),
            PbpTeamGame(game_id="0022100001", team_id="B", accepted_possessions=89),
        ],
    )
    rows = build_event_rows(targets, {})
    assert [r.game_id for r in rows] == ["0022100001", "0022100001"]
    assert all("pilot_event_counts_missing" in r.quality_flags for r in rows)


def test_pilot_loader_on_synthetic_tables(tmp_path: object) -> None:
    duckdb = pytest.importorskip("duckdb")
    from pathlib import Path

    from bil.models.m12_events import load_pilot_counts

    root = Path(str(tmp_path))  # type: ignore[arg-type]
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE game (game_id VARCHAR, stream_revision INTEGER, season_start_year INTEGER,"
        " season_type VARCHAR, game_date DATE, home_team_id VARCHAR, away_team_id VARCHAR)"
    )
    con.execute(
        "INSERT INTO game VALUES ('0022100001', 1, 2021, 'regular', DATE '2021-10-19', 'A', 'B')"
    )
    con.execute(
        "CREATE TABLE possession (game_id VARCHAR, stream_revision INTEGER, possession_seq INTEGER,"
        " period INTEGER, start_seq INTEGER, end_seq INTEGER, offense_team_id VARCHAR,"
        " defense_team_id VARCHAR, end_reason VARCHAR, status VARCHAR)"
    )
    # Possession 1 (A): missed shot -> offensive credited rebound -> made shot.
    # Possession 2 (B): steal turnover (slot2 opponent player) ends it.
    con.execute(
        "INSERT INTO possession VALUES ('0022100001', 1, 1, 1, 1, 10, 'A', 'B', 'made_shot', 'accepted')"
    )
    con.execute(
        "INSERT INTO possession VALUES ('0022100001', 1, 2, 1, 10, 20, 'B', 'A', 'turnover', 'accepted')"
    )
    con.execute(
        "CREATE TABLE event (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, period INTEGER,"
        " remaining_ms INTEGER, elapsed_ms INTEGER, observed_at TIMESTAMP WITH TIME ZONE, kind VARCHAR,"
        " team_id VARCHAR, home_delta SMALLINT, away_delta SMALLINT, revises_seq INTEGER,"
        " source_event_id VARCHAR, source_refs STRUCT(artifact_id VARCHAR, locator VARCHAR)[])"
    )
    events = [
        (1, "shot", "A", 0, 0, "e1"),
        (2, "rebound", "A", 0, 0, "e2"),
        (3, "shot", "A", 2, 0, "e3"),
        (10, "turnover", "B", 0, 0, "e4"),
    ]
    for seq, kind, team, hd, ad, eid in events:
        con.execute(
            "INSERT INTO event VALUES ('0022100001', 1, ?, 1, 1000, 0, NULL, ?, ?, ?, ?, NULL, ?, [])",
            [seq, kind, team, hd, ad, eid],
        )
    con.execute(
        "CREATE TABLE event_actor (game_id VARCHAR, stream_revision INTEGER, seq INTEGER,"
        " slot SMALLINT, role VARCHAR, player_id VARCHAR, team_id VARCHAR, source_slot VARCHAR,"
        " raw_actor_id VARCHAR)"
    )
    actors = [
        (1, 1, "shooter", "p1", "A"),
        (2, 1, "other", "p2", "A"),
        (3, 1, "shooter", "p1", "A"),
        (10, 1, "other", "p3", "B"),
        (10, 2, "other", "p4", "A"),
    ]
    for seq, slot, role, player, team in actors:
        con.execute(
            "INSERT INTO event_actor VALUES ('0022100001', 1, ?, ?, ?, ?, ?, 'PLAYER1_ID', ?)",
            [seq, slot, role, player, team, player],
        )
    for name in ("game", "event", "event_actor", "possession"):
        con.execute(f"COPY {name} TO '{root / name}.parquet' (FORMAT PARQUET)")
    con.close()

    counts, diagnostics = load_pilot_counts(root, ft_classes={})
    a = counts[("0022100001", "A")]
    b = counts[("0022100001", "B")]
    assert a.reb_fg_off_credited == 1
    assert a.pilot_oreb_credited == 1
    assert a.cont_poss_1 == 1 and a.cont_poss_0 == 0
    assert b.tov_live == 1 and b.tov_dead == 0
    assert a.fta_ordinary == 0  # measured zero with classes supplied
    assert diagnostics["shot_classes_regular"] == {"unknown": 2}


def _pilot_tables(
    root: object,
    *,
    events: list[tuple[int, str, str, int, int, str]],
    actors: list[tuple[int, int, str, str | None, str]],
    possessions: list[tuple[int, int, int, int, str, str, str]],
) -> None:
    """Write game/event/event_actor/possession parquets for one synthetic game."""
    duckdb = pytest.importorskip("duckdb")
    from pathlib import Path

    base = Path(str(root))
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE game (game_id VARCHAR, stream_revision INTEGER, season_start_year INTEGER,"
        " season_type VARCHAR, game_date DATE, home_team_id VARCHAR, away_team_id VARCHAR)"
    )
    con.execute(
        "INSERT INTO game VALUES ('0022100001', 1, 2021, 'regular', DATE '2021-10-19', 'A', 'B')"
    )
    con.execute(
        "CREATE TABLE possession (game_id VARCHAR, stream_revision INTEGER, possession_seq INTEGER,"
        " period INTEGER, start_seq INTEGER, end_seq INTEGER, offense_team_id VARCHAR,"
        " defense_team_id VARCHAR, end_reason VARCHAR, status VARCHAR)"
    )
    for pseq, start, end, _period, offense, defense, end_reason in possessions:
        con.execute(
            "INSERT INTO possession VALUES ('0022100001', 1, ?, 1, ?, ?, ?, ?, ?, 'accepted')",
            [pseq, start, end, offense, defense, end_reason],
        )
    con.execute(
        "CREATE TABLE event (game_id VARCHAR, stream_revision INTEGER, seq INTEGER, period INTEGER,"
        " remaining_ms INTEGER, elapsed_ms INTEGER, observed_at TIMESTAMP WITH TIME ZONE, kind VARCHAR,"
        " team_id VARCHAR, home_delta SMALLINT, away_delta SMALLINT, revises_seq INTEGER,"
        " source_event_id VARCHAR, source_refs STRUCT(artifact_id VARCHAR, locator VARCHAR)[])"
    )
    for seq, kind, team, hd, ad, eid in events:
        con.execute(
            "INSERT INTO event VALUES ('0022100001', 1, ?, 1, 1000, 0, NULL, ?, ?, ?, ?, NULL, ?, [])",
            [seq, kind, team, hd, ad, eid],
        )
    con.execute(
        "CREATE TABLE event_actor (game_id VARCHAR, stream_revision INTEGER, seq INTEGER,"
        " slot SMALLINT, role VARCHAR, player_id VARCHAR, team_id VARCHAR, source_slot VARCHAR,"
        " raw_actor_id VARCHAR)"
    )
    for seq, slot, role, player, team in actors:
        con.execute(
            "INSERT INTO event_actor VALUES ('0022100001', 1, ?, ?, ?, ?, ?, 'PLAYER1_ID', ?)",
            [seq, slot, role, player, team, player],
        )
    for name in ("game", "event", "event_actor", "possession"):
        con.execute(f"COPY {name} TO '{base / name}.parquet' (FORMAT PARQUET)")
    con.close()


def test_real_loader_ft_ordinals_placeholders_and_trips(tmp_path: object) -> None:
    """Opus regression: placeholder rebounds and substitutions must not invent
    FT rebounds/trips; ordinal evidence identifies final attempts.

    P1 (A): FT 1of2 miss -> team-only placeholder rebound -> substitution ->
    FT 2of2 miss -> defensive credited rebound (one shooting trip).
    P2 (B): dead turnover. P3 (A): made FG -> FT 1of1 miss (and-one) ->
    offensive credited rebound -> made FG (one continuation).
    P4 (B): technical FT (retained) -> steal turnover.
    """
    from bil.models.m12_events import load_pilot_counts

    root = tmp_path  # type: ignore[assignment]
    _pilot_tables(
        root,
        events=[
            (1, "free_throw", "A", 0, 0, "f1"),
            (2, "rebound", "A", 0, 0, "r1"),  # placeholder after non-final miss
            (3, "substitution", "B", 0, 0, "sub1"),
            (4, "free_throw", "A", 0, 0, "f2"),
            (5, "rebound", "B", 0, 0, "r2"),
            (10, "turnover", "B", 0, 0, "t1"),
            (20, "shot", "A", 2, 0, "s1"),
            (21, "free_throw", "A", 0, 0, "f3"),
            (22, "rebound", "A", 0, 0, "r3"),
            (23, "shot", "A", 2, 0, "s2"),
            (30, "free_throw", "B", 0, 1, "f4"),  # technical, B shoots (away delta)
            (31, "turnover", "B", 0, 0, "t2"),
        ],
        actors=[
            (1, 1, "shooter", "p1", "A"),
            (2, 1, "other", None, "A"),
            (4, 1, "shooter", "p1", "A"),
            (5, 1, "other", "p9", "B"),
            (10, 1, "other", "p8", "B"),
            (20, 1, "shooter", "p1", "A"),
            (21, 1, "shooter", "p1", "A"),
            (22, 1, "other", "p2", "A"),
            (23, 1, "shooter", "p1", "A"),
            (30, 1, "shooter", "p8", "B"),
            (31, 1, "other", "p8", "B"),
            (31, 2, "other", "p2", "A"),
        ],
        possessions=[
            (1, 1, 10, 1, "A", "B", "defensive_rebound"),
            (2, 10, 20, 1, "B", "A", "turnover"),
            (3, 20, 30, 1, "A", "B", "made_shot"),
            (4, 30, 40, 1, "B", "A", "turnover"),
        ],
    )
    evidence = {
        ("0022100001", "f1"): ("ft", 1, 2),
        ("0022100001", "f2"): ("ft", 2, 2),
        ("0022100001", "f3"): ("ft", 1, 1),
        ("0022100001", "f4"): ("ft_technical", None, None),
        ("0022100001", "s1"): ("fg2", None, None),
        ("0022100001", "s2"): ("fg2", None, None),
    }
    counts, diagnostics = load_pilot_counts(root, ft_evidence=evidence)  # type: ignore[arg-type]
    a = counts[("0022100001", "A")]
    b = counts[("0022100001", "B")]
    # Placeholder after the non-final miss contributes to nothing.
    assert a.reb_ft_off_team == 0
    assert a.pilot_team_oreb == 0
    assert diagnostics["nonfinal_placeholder_rebounds_excluded"] == 1
    # Real final-miss outcomes only.
    assert a.reb_ft_def_credited == 1  # f2 miss -> B credited defensive rebound
    assert a.reb_ft_off_credited == 1  # f3 and-one miss -> A credited OREB
    assert a.pilot_oreb_credited == 1 and a.pilot_dreb_credited == 0
    assert b.pilot_dreb_credited == 1
    # Ordinal trips: substitution between f1/f2 does not split the trip.
    assert a.shooting_foul_trips == 1 and a.and_one_trips == 1
    assert a.nonfinal_missed_ft == 1
    assert a.fta_ordinary == 3 and a.ftm_ordinary_pilot == 0
    # Continuations: P1 has none (placeholder excluded), P3 has exactly one.
    assert a.cont_poss_0 == 1 and a.cont_poss_1 == 1
    # Retained technical FT: counted as dead-ball, creates no trip/possession.
    assert b.fta_technical == 1 and b.shooting_foul_trips == 0 and b.and_one_trips == 0
    assert b.tov_dead == 1 and b.tov_live == 1
