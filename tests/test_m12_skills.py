"""Issue #546 daily player-skill fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from bil.data.player_identity import AgeRecord
from bil.features.box import Appearance
from bil.models.m12_skills import (
    ARM_ORDER,
    INJURY_UNAVAILABLE,
    ChannelParams,
    PlayerGame,
    PlayerZoneCounts,
    SkillsConfig,
    WalkEngine,
    age_band,
    build_daily_states,
    channel_observation,
    default_params,
    eastern_origin,
    fit_params,
    score_targets,
    walk_evaluations,
)


def app(
    game_id: str,
    player: str,
    team: str,
    opp: str,
    day: date,
    *,
    minutes: float = 30.0,
    fgm: int = 4,
    fga: int = 10,
    fg3m: int = 1,
    fg3a: int = 4,
    ftm: int = 2,
    fta: int = 2,
    ast: int = 3,
    tov: int = 1,
    oreb: int = 1,
    dreb: int = 4,
    stl: int = 1,
    blk: int = 0,
    pf: int = 2,
) -> Appearance:
    two_made = fgm - fg3m
    two_att = fga - fg3a
    assert 0 <= two_made <= two_att
    return Appearance(
        game_id=game_id,
        player_id=player,
        team_id=team,
        opp_team_id=opp,
        season_type="regular",
        game_date=day,
        minutes_ms=round(minutes * 60_000),
        fgm=fgm,
        fga=fga,
        fg3m=fg3m,
        fg3a=fg3a,
        ftm=ftm,
        fta=fta,
        pts=2 * fgm + fg3m + ftm,
        oreb=oreb,
        dreb=dreb,
        ast=ast,
        tov=tov,
        stl=stl,
        blk=blk,
        pf=pf,
    )


def game(
    game_id: str,
    player: str,
    team: str,
    day: date,
    *,
    zones: PlayerZoneCounts | None = None,
    observed: date | None = None,
    **kw: object,
) -> PlayerGame:
    opp = kw.pop("opp", "OPP")
    appearance = app(game_id, player, team, str(opp), day, **kw)  # type: ignore[arg-type]
    return PlayerGame(appearance, zones, observed)


def gid(season: int, seq: int) -> str:
    return f"002{season % 100:02d}{seq:04d}"


def forced_params(hl: float | None = None, k_fraction: float = 50.0) -> dict[str, ChannelParams]:
    cfg = SkillsConfig()
    return {
        name: ChannelParams(
            name, hl, k_fraction if name in ("fg2_pct", "rim_pct") else p.k, 0, None
        )
        for name, p in default_params(cfg).items()
    }


def history_rows() -> list[PlayerGame]:
    # Season 2020: player P1 on team A, 10 rim attempts made (via zones) etc.
    rows = []
    for i in range(5):
        day = date(2020, 10, 20) + timedelta(days=7 * i)
        rows.append(
            game(
                gid(2020, i + 1),
                "P1",
                "A",
                day,
                zones=PlayerZoneCounts(
                    rim_att=10, mid_att=10, three_att=10, rim_made=10, mid_made=5, three_made=4
                ),
                fgm=10,
                fga=20,
                fg3m=4,
                fg3a=10,
            )
        )
    # League filler player on team B same dates.
    for i in range(5):
        day = date(2020, 10, 20) + timedelta(days=7 * i)
        rows.append(
            game(
                gid(2020, 100 + i),
                "P2",
                "B",
                day,
                zones=PlayerZoneCounts(
                    rim_att=10, mid_att=10, three_att=10, rim_made=5, mid_made=5, three_made=4
                ),
                fgm=10,
                fga=20,
                fg3m=4,
                fg3a=10,
            )
        )
    return rows


def test_shrinkage_toward_league_hand_computed() -> None:
    rows = history_rows()
    origin = date(2020, 12, 1)  # after all five history dates above ends 2020-11-17
    params = forced_params(hl=None, k_fraction=50.0)  # no decay -> career sums
    states = build_daily_states(rows, origin, 2020, ["P1"], params=params)
    assert len(states) == 1
    channel = states[0].channel("rim_pct")
    cand = channel.arm("candidate_decay_shrunk")
    # League rim rate over all prior games: made (50+25) / att (50+50) = 0.75
    # P1 career rim: 50 made / 50 att. Candidate = (50 + 50*0.75) / (50+50) = 0.875
    assert cand.rate == pytest.approx(0.875, abs=1e-9)
    assert channel.arm("career").rate == pytest.approx(1.0, abs=1e-9)
    assert [a.name for a in channel.arms] == list(ARM_ORDER)
    assert cand.sd is not None and 0.0 < cand.sd < 0.1
    assert cand.lo90 is not None and cand.hi90 is not None
    assert cand.lo90 <= cand.rate <= cand.hi90 <= 1.0


def test_zone_share_channels() -> None:
    rows = history_rows()
    origin = date(2020, 12, 1)
    states = build_daily_states(rows, origin, 2020, ["P1"], params=forced_params())
    state = states[0]
    assert state.channel("rim_share").arm("career").rate == pytest.approx(10 / 30)
    assert state.channel("midrange_pct").arm("career").rate == pytest.approx(0.5)
    obs_game = rows[0]
    from bil.models.m12_skills import CHANNEL_BY_NAME

    assert channel_observation(CHANNEL_BY_NAME["rim_pct"], obs_game) == (10.0, 10.0)


def test_future_and_sameday_rows_cannot_change_earlier_state() -> None:
    rows = history_rows()
    origin = date(2020, 12, 1)
    before = build_daily_states(rows, origin, 2020, ["P1", "P2"], params=forced_params())
    mutated = list(rows)
    # A huge future game and a same-day game must not move the origin state.
    mutated.append(
        game(
            gid(2020, 999),
            "P1",
            "A",
            date(2021, 1, 1),
            zones=PlayerZoneCounts(rim_att=100, rim_made=0),
            fg3m=0,
        )
    )
    mutated.append(
        game(
            gid(2020, 998),
            "P1",
            "A",
            origin,
            zones=PlayerZoneCounts(rim_att=100, rim_made=0),
            fg3m=0,
        )
    )
    # A late-observed prior game (observed on the origin date) is also excluded.
    mutated.append(
        PlayerGame(
            app(gid(2020, 997), "P1", "A", "OPP", date(2020, 11, 20), fg3m=0),
            PlayerZoneCounts(rim_att=100, rim_made=0),
            observed_date=origin,
        )
    )
    after = build_daily_states(mutated, origin, 2020, ["P1", "P2"], params=forced_params())
    assert before == after


def test_debut_cold_start_wide_uncertainty_and_universe() -> None:
    rows = history_rows()
    origin = date(2020, 12, 1)
    params = forced_params()
    states = build_daily_states(rows, origin, 2020, ["P1", "NEWGUY"], params=params)
    by_player = {s.player_id: s for s in states}
    assert by_player["P1"].in_prior_evidence_universe
    new = by_player["NEWGUY"]
    assert not new.in_prior_evidence_universe
    assert new.prior_appearances == 0
    assert new.days_since_last_appearance is None
    assert new.absence_proxy == "no_prior_appearance"
    cand = new.channel("rim_pct").arm("candidate_decay_shrunk")
    # Cold prior is the lagged league rate (0.75 in this fixture).
    assert cand.rate == pytest.approx(0.75, abs=1e-9)
    assert cand.fallback
    p1_sd = by_player["P1"].channel("rim_pct").arm("candidate_decay_shrunk").sd
    assert cand.sd is not None and p1_sd is not None and cand.sd > p1_sd
    # Career arm unavailable rate falls back to league, flagged, never a fake zero.
    career = new.channel("rim_pct").arm("career")
    assert career.rate == pytest.approx(0.75)
    assert career.fallback


def test_universe_uses_prior_season_not_future_games() -> None:
    rows = history_rows()  # all in season 2020
    # At a 2021 origin (season 2021), 2020 players are in the universe via prior season.
    states = build_daily_states(rows, date(2021, 10, 1), 2021, params=forced_params())
    assert {s.player_id for s in states} == {"P1", "P2"}
    # A player whose only appearance is after the origin is absent.
    future_only = game(gid(2021, 1), "FUTURE", "A", date(2021, 12, 1))
    states2 = build_daily_states(
        [*rows, future_only], date(2021, 10, 19), 2021, params=forced_params()
    )
    assert "FUTURE" not in {s.player_id for s in states2}


def test_missing_age_and_strict_age_unavailable() -> None:
    rows = history_rows()
    origin = date(2020, 12, 1)
    states = build_daily_states(rows, origin, 2020, ["P1"], params=forced_params(), ages={})
    state = states[0]
    assert state.age_years_proxy is None
    assert state.age_years_strict is None
    assert state.age_status == "missing_attribute"
    assert state.age_band_proxy == "missing"
    # Verified record captured after the origin: proxy labelled, strict unavailable.
    record = AgeRecord(
        player_id=1,
        status="verified",
        birth_date=date(2000, 1, 1),
        known_at=datetime(2026, 11, 24, tzinfo=UTC),
        seasons=(2020,),
        source_sha256=("a" * 64,),
    )
    states2 = build_daily_states(
        rows, origin, 2020, ["1"], params=forced_params(), ages={1: record}
    )
    assert states2[0].age_years_proxy is not None
    assert states2[0].age_years_strict is None
    assert states2[0].age_status == "verified_retrospective_capture_bound"
    assert states2[0].age_band_proxy == age_band(states2[0].age_years_proxy)


def test_injury_status_unavailable_and_absence_proxy_separate() -> None:
    rows = history_rows()
    states = build_daily_states(rows, date(2021, 6, 1), 2020, ["P1"], params=forced_params())
    state = states[0]
    assert state.injury_return_status == INJURY_UNAVAILABLE
    # Last prior game 2020-11-17; origin 2021-06-01 -> over 60 days absence proxy.
    assert state.absence_proxy == "over_60_days"
    assert state.days_since_last_appearance is not None and state.days_since_last_appearance > 60


def test_prior_season_control_and_trade_preservation() -> None:
    # Player changes team in season 2021; prior-season arm uses 2020 evidence
    # and the candidate/career arms preserve pre-trade evidence.
    rows = history_rows()
    target_day = date(2021, 10, 25)
    rows.append(game(gid(2021, 1), "P1", "NEWTEAM", target_day, fg3m=1))
    targets = walk_evaluations(rows, forced_params(), eval_seasons=(2021,))
    assert len(targets) == 1
    state = targets[0].state
    assert state.team_change_since_last_prior is True
    # Team change is scorer metadata only: no minutes-role change in this
    # fixture (30 min throughout), so the forecast inflation flag stays off.
    assert state.role_change is None
    # Prior-season rim pct for P1 (2020 complete): 50/50 = 1.0
    assert state.channel("rim_pct").arm("prior_season").rate == pytest.approx(1.0)
    # Career still includes pre-trade evidence (same 1.0 for rim in this fixture).
    assert state.channel("rim_pct").arm("career").rate == pytest.approx(1.0)


def test_role_change_inflates_uncertainty() -> None:
    # Build a player with 10 prior-season games at 10 minutes, then 10 recent
    # games at 35 minutes in the target season.
    rows: list[PlayerGame] = []
    day = date(2020, 10, 20)
    for i in range(10):
        rows.append(game(gid(2020, i + 1), "P1", "A", day + timedelta(days=3 * i), minutes=10.0))
        rows.append(game(gid(2020, 100 + i), "P2", "B", day + timedelta(days=3 * i)))
    day2 = date(2021, 10, 20)
    for i in range(10):
        rows.append(game(gid(2021, i + 1), "P1", "A", day2 + timedelta(days=3 * i), minutes=35.0))
    origin = day2 + timedelta(days=40)
    states = build_daily_states(rows, origin, 2021, ["P1"], params=forced_params())
    state = states[0]
    # Query team equals last prior team, so the flag must be the minutes role.
    assert state.role_change == "minutes_role_changed_vs_prior_season"
    plain = build_daily_states(
        rows,
        origin,
        2021,
        ["P1"],
        params=forced_params(),
        config=SkillsConfig(role_sd_inflation=1.0),
    )[0]
    assert plain.role_change == state.role_change
    cand = state.channel("fg3_pct").arm("candidate_decay_shrunk")
    cand_plain = plain.channel("fg3_pct").arm("candidate_decay_shrunk")
    assert cand.rate == pytest.approx(cand_plain.rate)
    assert cand.sd is not None and cand_plain.sd is not None
    assert cand.sd == pytest.approx(1.5 * cand_plain.sd, rel=1e-9)


def test_walk_scoring_paired_and_coverage_fields() -> None:
    rows = history_rows()
    # Targets in season 2021 for both players.
    for i, player in enumerate(("P1", "P2")):
        rows.append(
            game(
                gid(2021, 10 + i),
                player,
                "A" if player == "P1" else "B",
                date(2021, 10, 20) + timedelta(days=i),
                zones=PlayerZoneCounts(
                    rim_att=10, mid_att=10, three_att=10, rim_made=8, mid_made=5, three_made=4
                ),
            )
        )
    targets = walk_evaluations(rows, forced_params(), eval_seasons=(2021,))
    assert len(targets) == 2
    scored = score_targets(targets, draws=50, seed=535)
    entry = scored["slices"]["dev_2021_22"]["rim_pct"]
    assert entry["rows_scored"] == 2
    cand = entry["arms"]["candidate_decay_shrunk"]
    assert cand["nll_per_unit"] is not None
    assert cand["talent_interval90_coverage"] is not None
    assert "candidate_minus_prior_season" in entry["contrasts"]
    # Breakdown dimensions exist and injury is labelled unavailable there.
    notes = scored["slice_breakdowns_pooled"]["_notes"]
    assert notes["injury_return_status"] == INJURY_UNAVAILABLE


def test_fit_params_uses_only_fit_seasons() -> None:
    rows = history_rows()  # season 2020 only; add a wild 2021 season
    for i in range(3):
        rows.append(
            game(
                gid(2021, 50 + i),
                "P1",
                "A",
                date(2021, 11, 1) + timedelta(days=7 * i),
                zones=PlayerZoneCounts(rim_att=10, rim_made=0),
                fg3m=0,
            )
        )
    cfg = SkillsConfig(fit_seasons=(2020,))
    fit_a = fit_params(rows, config=cfg)
    rows_b = [r for r in rows if r.season_start_year < 2021]
    fit_b = fit_params(rows_b, config=cfg)
    # Adding evaluation-season rows cannot change parameters fitted on 2020 targets.
    assert fit_a.params["rim_pct"].half_life_days == fit_b.params["rim_pct"].half_life_days
    assert fit_a.params["rim_pct"].k == fit_b.params["rim_pct"].k
    assert set(fit_a.params) == {c for c in fit_a.params}
    assert len(fit_a.params) == 17


def test_eastern_origin_cutoff() -> None:
    assert eastern_origin(date(2021, 10, 19)).isoformat().startswith("2021-10-19T04:00:00")


def test_delayed_prior_season_revision_cannot_leak_into_new_season() -> None:
    # Regression (lead review): prior-season sums must be eligible running
    # sums. A 2020 game observed only on 2021-11-01 (delayed revision) must
    # not enter any 2021-season state at an origin on/before that date.
    rows = history_rows()  # P1 rim 50 made / 50 att in season 2020
    delayed = PlayerGame(
        app(gid(2020, 900), "P1", "A", "OPP", date(2021, 3, 1), fg3m=0),
        PlayerZoneCounts(rim_att=100, rim_made=0),
        observed_date=date(2021, 11, 1),
    )
    rows = [*rows, delayed]
    params = forced_params()
    before = build_daily_states(rows, date(2021, 10, 25), 2021, ["P1"], params=params)[0]
    assert before.channel("rim_pct").arm("prior_season").rate == pytest.approx(1.0)
    assert before.channel("rim_pct").arm("career").rate == pytest.approx(1.0)
    assert before.prior_appearances == 5
    # At an origin on the observed date itself the revision is still excluded
    # (strictly-earlier rule); after it, the revision is eligible everywhere.
    on_date = build_daily_states(rows, date(2021, 11, 1), 2021, ["P1"], params=params)[0]
    assert on_date.channel("rim_pct").arm("prior_season").rate == pytest.approx(1.0)
    after = build_daily_states(rows, date(2021, 11, 5), 2021, ["P1"], params=params)[0]
    assert after.channel("rim_pct").arm("prior_season").rate == pytest.approx(50 / 150)
    assert after.channel("rim_pct").arm("career").rate == pytest.approx(50 / 150)
    assert after.prior_appearances == 6


def test_backward_advance_and_snapshot_refused() -> None:
    rows = history_rows()
    engine = WalkEngine(rows)
    engine.advance_to(date(2020, 12, 1))
    with pytest.raises(ValueError, match="backward"):
        engine.advance_to(date(2020, 11, 1))
    with pytest.raises(ValueError, match="backward"):
        engine.snapshot("P1", date(2020, 11, 1), 2020, forced_params())
    # Re-advancing to the same date is idempotent, and forward still works.
    engine.advance_to(date(2020, 12, 1))
    state = engine.snapshot("P1", date(2020, 12, 1), 2020, forced_params())
    assert state.prior_appearances == 5


def test_target_team_never_influences_forecast() -> None:
    # Regression (lead review): the query/target team labels only the
    # retrospective trade slice. Every arm must be identical either way.
    rows = history_rows()
    origin = date(2021, 10, 25)
    plain = build_daily_states(rows, origin, 2021, ["P1"], params=forced_params())[0]
    same_team = build_daily_states(
        rows, origin, 2021, ["P1"], params=forced_params(), team_by_player={"P1": "A"}
    )[0]
    other_team = build_daily_states(
        rows, origin, 2021, ["P1"], params=forced_params(), team_by_player={"P1": "ZZZ"}
    )[0]
    assert plain.team_change_since_last_prior is None
    assert same_team.team_change_since_last_prior is False
    assert other_team.team_change_since_last_prior is True
    assert plain.role_change == same_team.role_change == other_team.role_change
    for name in ("rim_pct", "ast_per_36", "fg3_pct"):
        for arm_name in ARM_ORDER:
            a = plain.channel(name).arm(arm_name)
            b = other_team.channel(name).arm(arm_name)
            c = same_team.channel(name).arm(arm_name)
            assert (a.rate, a.sd, a.lo90, a.hi90) == (b.rate, b.sd, b.lo90, b.hi90)
            assert (a.rate, a.sd, a.lo90, a.hi90) == (c.rate, c.sd, c.lo90, c.hi90)
