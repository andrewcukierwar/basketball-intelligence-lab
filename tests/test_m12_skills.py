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
    # career_shrunk: same sums and same k as the no-decay candidate here.
    assert channel.arm("career_shrunk").rate == pytest.approx(0.875, abs=1e-9)
    fg3 = states[0].channel("fg3_pct")
    assert fg3.arm("candidate_decay_shrunk").rate == pytest.approx(
        fg3.arm("career_shrunk").rate, abs=1e-12
    )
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
    assert fit_a == fit_b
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


# --- scoring-weight regression: fabricated unequal-exposure targets -------------

from bil.models.m12_skills import (  # noqa: E402
    CHANNELS,
    ArmState,
    ChannelState,
    FitOutcome,
    PlayerDailyState,
    ScoredTarget,
    selection_table,
)


def _fab_arm(name: str, rate: float | None, kind: str) -> ArmState:
    if rate is None:
        return ArmState(name, None, None, None, None, 0.0, True)
    sd = 0.05 if kind == "fraction" else 1.0
    lo = max(0.0, rate - 1.645 * sd)
    hi = min(1.0, rate + 1.645 * sd) if kind == "fraction" else rate + 1.645 * sd
    return ArmState(name, rate, sd, lo, hi, 10.0, False)


def _fab_target(
    day: date,
    seq: int,
    *,
    fg3a: int,
    fg3m: int,
    cand: float | None,
    ctrl: float,
    season: int = 2021,
) -> ScoredTarget:
    appearance = app(
        gid(season, seq),
        "P1",
        "A",
        "B",
        day,
        fga=fg3a + 20,
        fgm=fg3m + 10,
        fg3a=fg3a,
        fg3m=fg3m,
    )
    channels = []
    for spec in CHANNELS:
        if spec.name == "fg3_pct":
            rates = {name: ctrl for name in ARM_ORDER}
            rates["candidate_decay_shrunk"] = cand
        else:
            base = 0.5 if spec.kind == "fraction" else 5.0
            rates = {name: base for name in ARM_ORDER}
        channels.append(
            ChannelState(
                channel=spec.name,
                kind=spec.kind,
                arms=tuple(_fab_arm(name, rates[name], spec.kind) for name in ARM_ORDER),
                career_exposure_units=10.0,
                covered_games=0,
                league_rate=0.5 if spec.kind == "fraction" else 5.0,
            )
        )
    state = PlayerDailyState(
        player_id="P1",
        origin_date=day,
        cutoff_utc=eastern_origin(day),
        season_start_year=season,
        evidence_label="retrospective_proxy_development",
        time_basis="retrospective_date_proxy",
        in_prior_evidence_universe=True,
        prior_appearances=10,
        channels_with_covered_history=0,
        last_prior_team_id="A",
        prior_team_ids=("A",),
        days_since_last_appearance=3,
        absence_proxy="0_7_days",
        injury_return_status=INJURY_UNAVAILABLE,
        age_years_proxy=None,
        age_years_strict=None,
        age_status="missing_attribute",
        age_band_proxy="missing",
        role_change=None,
        team_id_query="A",
        team_change_since_last_prior=False,
        channels=tuple(channels),
    )
    return ScoredTarget(PlayerGame(appearance), state)


def test_paired_nll_is_exposure_weighted_and_equals_arm_diff() -> None:
    # Regression (lead review at 2568a08): paired NLL must be
    # sum(delta NLL)/sum(exposure) on identical supported keys, while MAE
    # stays an equal-row mean. Old equal-row NLL averaging gave +0.22 here;
    # exposure weighting gives about -1.72, exactly the arm difference.
    t1 = _fab_target(date(2021, 10, 19), 1, fg3a=100, fg3m=90, cand=0.9, ctrl=0.1)
    t2 = _fab_target(date(2021, 10, 26), 2, fg3a=1, fg3m=0, cand=0.9, ctrl=0.1)
    # Unavailable candidate: excluded from every arm, never zero-loss/diluted.
    t3 = _fab_target(date(2021, 11, 2), 3, fg3a=10, fg3m=5, cand=None, ctrl=0.1)
    scored = score_targets([t1, t2, t3], draws=50, seed=535)
    entry = scored["slices"]["dev_pooled"]["fg3_pct"]
    assert entry["rows_scored"] == 2
    assert entry["rows_excluded_any_arm_unavailable"] == 1
    cand_nll = entry["arms"]["candidate_decay_shrunk"]["nll_per_unit"]
    ctrl_nll = entry["arms"]["prior_season"]["nll_per_unit"]
    contrast = entry["contrasts"]["candidate_minus_prior_season"]
    assert contrast["n_paired"] == 2
    assert contrast["paired_exposure_units"] == pytest.approx(101.0)
    assert contrast["delta_nll_per_unit"] == pytest.approx(cand_nll - ctrl_nll, rel=1e-9)
    assert contrast["delta_nll_per_unit"] < -1.0  # exposure-weighted, not equal-row
    # MAE contrast stays equal-row: (-0.8 + 0.8) / 2 = 0.
    assert contrast["delta_mae_rate"] == pytest.approx(0.0, abs=1e-12)
    # Breakdowns carry predictive coverage + counts; injury coverage unavailable.
    bd = scored["slice_breakdowns_pooled"]
    cell = bd["team_change_since_last_prior"]["false"]["channels"]["fg3_pct"]
    assert cell["rows"] == 2
    assert cell["coverage_denominator_rows"] == 2
    assert cell["candidate_predictive_interval90_coverage"] is not None
    injury_cell = bd["injury_return_status"][INJURY_UNAVAILABLE]["channels"]["fg3_pct"]
    assert injury_cell["rows"] == 2
    assert injury_cell["candidate_predictive_interval90_coverage"] is None
    assert injury_cell["coverage_status"] == INJURY_UNAVAILABLE
    # Mean selection and uncertainty holdback are separate fields.
    fit = FitOutcome(
        params=default_params(),
        age_factors={},
        age_factor_evidence={},
        fit_targets={},
        fit_cold_rows={},
    )
    table = selection_table(scored, fit)
    assert table["fg3_pct"]["uncertainty_holdback"] is True
    assert table["fg3_pct"]["uncertainty_evidence_basis"] == "dev_pooled_2021_22_and_2022_23_only"
    assert table["fg3_pct"]["cold_dev_coverage_denominator_rows"] == 2
    assert (
        table["fg3_pct"]["uncertainty_selection"]
        == "hold_back_uncertified_from_downstream_uncertainty"
    )
    assert "selection_recommendation" in table["fg3_pct"]


# --- Opus review regressions -------------------------------------------------


def test_delayed_row_does_not_move_last_date_team_or_last10_backwards() -> None:
    rows = history_rows()  # P1 team A, last played 2020-11-17 in this fixture
    rows.append(
        game(
            gid(2021, 1),
            "P1",
            "A",
            date(2021, 10, 20),
            zones=PlayerZoneCounts(rim_att=10, rim_made=5),
            fg3m=1,
        )
    )
    delayed = PlayerGame(
        app(gid(2020, 900), "P1", "OLDTEAM", "OPP", date(2021, 3, 1), fg3m=0),
        PlayerZoneCounts(rim_att=100, rim_made=0),
        observed_date=date(2021, 11, 5),
    )
    rows = [*rows, delayed]
    state = build_daily_states(rows, date(2021, 12, 1), 2021, ["P1"], params=forced_params())[0]
    assert state.last_prior_team_id == "A"
    assert state.days_since_last_appearance == 42  # 2021-10-20 -> 2021-12-01
    assert state.prior_appearances == 7
    rim = state.channel("rim_pct")
    # Delayed rim 0/100 counts in career sums once eligible...
    assert rim.arm("career").rate == pytest.approx(55 / 160)
    # ...but not in the by-played-date last-10 window.
    assert rim.arm("last_10").rate == pytest.approx(55 / 60)


def test_selection_keeps_simpler_on_exact_tie_with_career_shrunk() -> None:
    from bil.models.m12_skills import CONTROLS

    arms = {name: {"nll_per_unit": 0.66} for name in ARM_ORDER}
    arms["candidate_decay_shrunk"] = {"nll_per_unit": 0.65}
    arms["career_shrunk"] = {"nll_per_unit": 0.65}
    contrasts = {
        f"candidate_minus_{c}": {
            "delta_nll_per_unit": 0.0 if c == "career_shrunk" else -0.01,
            "nll_week_ci95": [-0.001, 0.001] if c == "career_shrunk" else [-0.02, -0.005],
            "delta_mae_rate": 0.0,
            "mae_week_ci95": None,
            "n_paired": 100,
            "weeks": 10,
        }
        for c in CONTROLS
    }
    entry = {
        "arms": arms,
        "contrasts": contrasts,
        "rows_scored": 100,
        "rows_excluded_any_arm_unavailable": 0,
    }
    scored = {"primary": {"dev_pooled:fg3_pct": entry}, "slice_breakdowns_pooled": {}}
    fit = FitOutcome(
        params=default_params(),
        age_factors={},
        age_factor_evidence={},
        fit_targets={},
        fit_cold_rows={},
    )
    table = selection_table(scored, fit)
    assert table["fg3_pct"]["selection_recommendation"] == "simpler_career_shrunk"
    # All controls are present in the summary (last_10 and league_lagged too).
    dev = table["fg3_pct"]["dev_pooled"]
    assert dev is not None
    assert "candidate_minus_last_10" in dev
    assert "candidate_minus_league_lagged" in dev
    assert "candidate_minus_career_shrunk" in dev


def test_veteran_aging_fit_descriptive_and_never_applied() -> None:
    def aged_game(season: int, seq: int, player: str, day: date) -> PlayerGame:
        return game(gid(season, seq), player, "A", day, fga=20, fgm=6, fg3a=10, fg3m=2)

    rows: list[PlayerGame] = []
    for i in range(3):
        rows.append(aged_game(2019, i + 1, "1", date(2019, 10, 20) + timedelta(days=7 * i)))
        rows.append(aged_game(2019, 100 + i, "2", date(2019, 10, 20) + timedelta(days=7 * i)))
    for i in range(3):
        rows.append(aged_game(2020, i + 1, "1", date(2020, 10, 20) + timedelta(days=7 * i)))
        rows.append(aged_game(2020, 100 + i, "2", date(2020, 10, 20) + timedelta(days=7 * i)))
    known = datetime(2026, 11, 24, tzinfo=UTC)
    ages = {
        1: AgeRecord(1, "verified", date(1988, 1, 1), known, (2019,), ("a" * 64,)),
        2: AgeRecord(2, "verified", date(2002, 6, 1), known, (2019,), ("b" * 64,)),
    }
    fit = fit_params(rows, ages=ages, config=SkillsConfig(fit_seasons=(2020,)))
    # Veteran (2020 targets with career history) factors fitted by proxy band.
    assert ("fg3_pct", "30_33") in fit.veteran_age_factors
    assert fit.veteran_age_factor_evidence[("fg3_pct", "30_33")]["expected_events"] > 0
    assert ("fg3_pct", "34_plus") in fit.veteran_age_factors
    assert fit.veteran_age_factors[("fg3_pct", "34_plus")] == 1.0  # sparse -> no-age fallback
    # Rookie factors still fitted alongside; neither is applied via proxy age
    # at a historical origin (strict age unavailable -> league prior stands).
    assert set(fit.age_factors) == set(fit.veteran_age_factors)


def test_pregame_export_universe_cutoff_and_selection() -> None:
    import csv as _csv

    from bil.models.m12_skills import (
        SELECTION_LABEL_PROVISIONAL,
        SELECTION_LABEL_SELECTED,
        _write_pregame_csv,
        build_pregame_daily_export,
    )

    rows = history_rows()
    for i in range(2):
        rows.append(
            game(gid(2022, 200 + i), "P1", "A", date(2022, 10, 20) + timedelta(days=7 * i), fg3m=1)
        )
        rows.append(
            game(gid(2022, 300 + i), "P2", "B", date(2022, 10, 20) + timedelta(days=7 * i), fg3m=1)
        )
    params = forced_params()
    # Pre-cutoff: no selection admissible; provisional candidate, universe only.
    states, selected, uncertainty, label = build_pregame_daily_export(
        rows, date(2020, 12, 1), params=params
    )
    assert {s.player_id for s in states} == {"P1", "P2"}
    assert all(s.team_id_query is None and s.team_change_since_last_prior is None for s in states)
    assert label == SELECTION_LABEL_PROVISIONAL
    assert set(selected.values()) == {"candidate_decay_shrunk"}
    assert set(uncertainty.values()) == {"no_certification_pre_cutoff"}
    with pytest.raises(ValueError, match="cutoff"):
        build_pregame_daily_export(
            rows, date(2020, 12, 1), params=params, selection={"rim_pct": "prior_season"}
        )
    with pytest.raises(ValueError, match="cutoff"):
        build_pregame_daily_export(
            rows,
            date(2020, 12, 1),
            params=params,
            uncertainty_status={"rim_pct": "dev_supported_no_holdback"},
        )
    # Post-cutoff with selection: selected arm follows the map; CSV is wide.
    states2, selected2, uncertainty2, label2 = build_pregame_daily_export(
        rows,
        date(2023, 10, 1),
        params=params,
        selection={"rim_pct": "prior_season"},
        uncertainty_status={"rim_pct": "dev_supported_no_holdback"},
    )
    assert label2 == SELECTION_LABEL_SELECTED
    assert {s.player_id for s in states2} == {"P1", "P2"}
    assert selected2["rim_pct"] == "prior_season"
    assert selected2["fg3_pct"] == "candidate_decay_shrunk"
    assert uncertainty2["rim_pct"] == "dev_supported_no_holdback"
    assert uncertainty2["fg3_pct"] == "withheld_no_dev_uncertainty_status_supplied"
    assert all(len(s.channels) == 17 for s in states2)
    assert all(len(s.channels[0].arms) == len(ARM_ORDER) for s in states2)
    import tempfile
    from pathlib import Path as _Path

    with tempfile.TemporaryDirectory() as tmp:
        out = _Path(tmp) / "pregame.csv"
        assert _write_pregame_csv(out, states2, selected2, uncertainty2, label2) == 2
        with out.open(newline="") as handle:
            reader = _csv.DictReader(handle)
            assert "age_years_proxy" not in (reader.fieldnames or [])
            assert "age_band_proxy" not in (reader.fieldnames or [])
            read_rows = list(reader)
        assert read_rows[0]["row_kind"] == "pregame_daily_prior_evidence_universe"
        assert read_rows[0]["team_id"] == ""
        assert read_rows[0]["selected_rim_pct_arm"] == "prior_season"
        assert read_rows[0]["selected_rim_pct_uncertainty_status"] == "dev_supported_no_holdback"
        assert read_rows[0]["candidate_decay_shrunk_rim_pct_rate"] != ""
        assert read_rows[0]["career_shrunk_rim_pct_rate"] != ""
        assert read_rows[0]["selected_rim_pct_rate"] != ""


def test_gold_silver_mutation_cannot_change_dev_uncertainty_decision() -> None:
    # Regression (lead follow-up): downstream uncertainty status rests on
    # dev (2021-22, 2022-23) evidence only. Mutating Gold outcomes must
    # leave dev evidence and the uncertainty selection byte-identical,
    # while pooled descriptive breakdowns do move.
    dev1 = _fab_target(date(2021, 10, 19), 1, fg3a=100, fg3m=90, cand=0.9, ctrl=0.1)
    dev2 = _fab_target(date(2021, 10, 26), 2, fg3a=1, fg3m=0, cand=0.9, ctrl=0.1)
    gold_a = _fab_target(date(2024, 10, 22), 7, fg3a=10, fg3m=9, cand=0.9, ctrl=0.1, season=2024)
    gold_b = _fab_target(date(2024, 10, 22), 7, fg3a=10, fg3m=10, cand=0.1, ctrl=0.9, season=2024)
    silver = _fab_target(date(2025, 10, 21), 8, fg3a=10, fg3m=5, cand=0.5, ctrl=0.5, season=2025)
    fit = FitOutcome(
        params=default_params(),
        age_factors={},
        age_factor_evidence={},
        fit_targets={},
        fit_cold_rows={},
    )
    scored_a = score_targets([dev1, dev2, gold_a, silver], draws=20, seed=535)
    scored_b = score_targets([dev1, dev2, gold_b, silver], draws=20, seed=535)
    assert scored_a["uncertainty_evidence_dev"] == scored_b["uncertainty_evidence_dev"]
    table_a = selection_table(scored_a, fit)["fg3_pct"]
    table_b = selection_table(scored_b, fit)["fg3_pct"]
    for field in (
        "cold_dev_predictive_interval90_coverage",
        "cold_dev_coverage_denominator_rows",
        "low_history_1_4_dev_predictive_interval90_coverage",
        "low_history_1_4_dev_denominator_rows",
        "uncertainty_holdback",
        "uncertainty_holdback_reason",
        "uncertainty_selection",
        "uncertainty_evidence_basis",
        "selection_recommendation",
    ):
        assert table_a[field] == table_b[field], field
    # The mutation is real: pooled descriptive coverage does move.
    pooled_a = scored_a["slice_breakdowns_pooled"]["history_covered_games"]["cold_0"]["channels"][
        "fg3_pct"
    ]["candidate_predictive_interval90_coverage"]
    pooled_b = scored_b["slice_breakdowns_pooled"]["history_covered_games"]["cold_0"]["channels"][
        "fg3_pct"
    ]["candidate_predictive_interval90_coverage"]
    assert pooled_a != pooled_b


def test_csv_distinguishes_fallback_from_equal_supported_rate(tmp_path):
    import csv

    from bil.models.m12_skills import (
        _write_pregame_csv,
        _write_state_csv,
        build_pregame_daily_export,
    )

    rows = [
        game(gid(2022, 1), "A", "T", date(2022, 10, 19), ftm=0, fta=0),
        game(gid(2022, 1), "B", "T", date(2022, 10, 19), ftm=1, fta=2),
        game(gid(2022, 2), "A", "T", date(2022, 10, 21), ftm=0, fta=0),
    ]
    params = forced_params()
    pg = tmp_path / "pregame.csv"
    batch = build_pregame_daily_export(
        rows, date(2023, 10, 1), params=params, selection={"ft_pct": "prior_season"}
    )
    _write_pregame_csv(pg, *batch)
    with pg.open() as stream:
        a, b = csv.DictReader(stream)
    assert a["player_id"] == "A" and a["prior_appearances"] == "2"
    assert a["selected_ft_pct_rate"] == b["selected_ft_pct_rate"] == "0.5"
    assert a["selected_ft_pct_fallback"] == "True" and b["selected_ft_pct_fallback"] == "False"
    assert a["selected_ft_pct_covered"] == "0" and b["selected_ft_pct_covered"] == "1"
    assert float(a["selected_ft_pct_exposure"]) == 0
    assert float(b["selected_ft_pct_exposure"]) == 2
    assert a["selected_fta_per_36_covered"] == "2"
    with pytest.raises(FileExistsError):
        _write_pregame_csv(pg, *batch)
    out = tmp_path / "scorer.csv"
    _write_state_csv(out, walk_evaluations(rows, params, eval_seasons=(2022,)))
    with out.open() as stream:
        last = list(csv.DictReader(stream))[-1]
    assert last["candidate_ft_pct_covered"] == "0"
    assert last["candidate_ft_pct_fallback"] == "True"


def test_zero_attempt_games_do_not_evict_last_ten_supported_games():
    rows = [
        game(
            gid(2021, i),
            "A",
            "T",
            date(2021, 11, 1) + timedelta(days=i),
            ftm=int(i == 0),
            fta=int(i < 10),
        )
        for i in range(12)
    ]
    state = build_daily_states(rows, date(2021, 12, 1), 2021, params=forced_params())[0]
    ch = state.channel("ft_pct")
    assert ch.covered_games == 10
    assert ch.arm("last_10").rate == pytest.approx(0.1)


@pytest.mark.parametrize("seasons", [["2021"], ["2022"], ["2023", "2024"]])
def test_pregame_selection_needs_both_development_seasons(tmp_path, seasons):
    from bil.models.m12_skills import main

    with pytest.raises(ValueError, match="both 2021 and 2022"):
        main(
            [
                "--data-root",
                str(tmp_path),
                "--output",
                str(tmp_path / "evidence.json"),
                "--pregame-origin",
                "2023-07-01",
                "--pregame-output",
                str(tmp_path / "state.csv"),
                "--seasons",
                *seasons,
            ]
        )
    assert not list(tmp_path.iterdir())


def test_unconfigured_half_life_cannot_silently_select_league_fallback():
    with pytest.raises(ValueError, match="Unsupported half-life"):
        build_daily_states(history_rows(), date(2021, 10, 1), 2021, params=forced_params(hl=31))
