"""Fixtures for pace/Four Factors reconciliation (#552).

Covers the five required reproducible fixtures (OT, technical free throws,
a missed final free throw, a team rebound, zero denominator) plus the
admission/quarantine rules. All expected values are hand-computed.
"""

from __future__ import annotations

import math

import pytest

from bil.data.pace_four_factors import (
    BoxTeamGame,
    PbpTeamGame,
    SyntheticPossessionEvent,
    build_targets,
    classify_final_ft,
    coverage_summary,
    pace48,
    pbp_team_game_from_events,
    possessions_est44,
    possessions_est44t,
    reconciliation_summary,
)


def box(
    team: str = "A",
    opp: str = "B",
    *,
    game_id: str = "0022400001",
    minutes: float = 48.0,
    fgm: int = 40,
    fga: int = 80,
    fg3m: int = 10,
    fg3a: int = 30,
    ftm: int = 15,
    fta: int = 20,
    oreb: int = 10,
    dreb: int = 30,
    tov: int = 12,
    team_oreb: int | None = 2,
    poss_rep: int | None = None,
    source: str = "historical_box",
) -> BoxTeamGame:
    return BoxTeamGame(
        game_id=game_id,
        team_id=team,
        opp_team_id=opp,
        season_start_year=2024,
        minutes=minutes,
        fgm=fgm,
        fga=fga,
        fg3m=fg3m,
        fg3a=fg3a,
        ftm=ftm,
        fta=fta,
        oreb=oreb,
        dreb=dreb,
        reb=oreb + dreb,
        tov=tov,
        possession_reported=poss_rep,
        team_oreb=team_oreb,
        source=source,
    )


def pair(a: BoxTeamGame | None = None, b: BoxTeamGame | None = None) -> list[BoxTeamGame]:
    return [a or box("A", "B"), b or box("B", "A", minutes=(a.minutes if a else 48.0))]


def true_pair(game_id: str = "0022400001", possessions: int = 89) -> list[PbpTeamGame]:
    return [
        PbpTeamGame(game_id=game_id, team_id="A", accepted_possessions=possessions),
        PbpTeamGame(game_id=game_id, team_id="B", accepted_possessions=possessions),
    ]


def test_hand_computed_four_factors_and_pace() -> None:
    a, b = pair()
    # Opponent B dreb is 30 by default, so ORB share A = 10 / (10 + 30).
    targets = {t.team_id: t for t in build_targets([a, b], true_pair())}
    row = targets["A"]
    assert row.efg_pct == pytest.approx((40 + 0.5 * 10) / 80)
    assert row.ft_rate == pytest.approx(20 / 80)  # FTA/FGA, the fourth factor
    assert row.ftm_per_fga == pytest.approx(15 / 80)  # distinct from FTA/FGA
    assert row.orb_share_box == pytest.approx(10 / 40)
    # est44t = 80 + 0.44*20 - 10 - 2 + 12 = 88.8 (published, within tolerance
    # of the true 89); headline pace/TOV use the true count.
    assert row.poss_est44t == pytest.approx(88.8)
    assert row.poss_true == 89
    assert row.pace48_primary == pytest.approx(89)
    assert row.tov_rate == pytest.approx(12 / 89)
    assert row.admitted
    assert row.poss_source == "true_pbp_accepted"


def test_ot_game_pace_is_normalised_to_48_minutes() -> None:
    # One-overtime game: 53 team minutes, 106 true possessions -> 96 per 48.
    ot_counts = {"fgm": 48, "fga": 97, "fg3m": 12, "fg3a": 35}
    a = box("A", "B", game_id="0022400002", minutes=53.0, **ot_counts)
    b = box("B", "A", game_id="0022400002", minutes=53.0, **ot_counts)
    pbp_a = PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=106, max_period=5)
    pbp_b = PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=104, max_period=5)
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    assert targets["A"].pace48_primary == pytest.approx(106 * 48 / 53)
    assert targets["A"].pace48_true == pytest.approx(106 * 48 / 53)
    assert targets["A"].admitted and targets["B"].admitted
    assert pace48(106, 53.0) == pytest.approx(96.0)
    # Raw possession count is preserved separately from the normalised pace.
    assert targets["A"].poss_primary == 106


def test_technical_free_throw_is_not_a_possession_trip() -> None:
    outcome = classify_final_ft(made=True, rebound="none", is_technical_or_flagrant=True)
    assert not outcome.possession_ended
    assert outcome.continuation
    # Box FTA still counts the technical attempt (official box definition),
    # while the ordinary-trip rate excludes it when class counts are known.
    a = box("A", "B", fta=21, ftm=16)
    b = box("B", "A")
    pbp_a = PbpTeamGame(
        game_id=a.game_id,
        team_id="A",
        accepted_possessions=89,
        fta_technical=1,
        fta_flagrant=0,
    )
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a])}
    row = targets["A"]
    assert row.ft_rate == pytest.approx(21 / 80)
    assert row.ftr_ordinary == pytest.approx(20 / 80)
    # The estimator's 0.44*FTA term adds 0.44 for the technical attempt;
    # against a true count of 89 the 88.8+0.44 estimate stays in tolerance.
    assert row.poss_est44 == pytest.approx(80 + 0.44 * 21 - 10 + 12)


def test_missed_final_free_throw_defensive_rebound_ends_possession() -> None:
    outcome = classify_final_ft(made=False, rebound="defensive")
    assert outcome.possession_ended
    assert outcome.end_reason == "defensive_rebound"
    assert not outcome.continuation


def test_missed_final_free_throw_offensive_rebound_continues_possession() -> None:
    outcome = classify_final_ft(made=False, rebound="offensive")
    assert not outcome.possession_ended
    assert outcome.end_reason == "offensive_continuation"
    assert outcome.continuation
    made = classify_final_ft(made=True, rebound="none")
    assert made.possession_ended and made.end_reason == "final_free_throw"
    period_end = classify_final_ft(made=False, rebound="none", period_end=True)
    assert period_end.possession_ended and period_end.end_reason == "period_end"
    with pytest.raises(ValueError, match="no rebound"):
        classify_final_ft(made=False, rebound="none")


def test_offensive_rebound_continuation_adds_no_estimated_possession() -> None:
    # One more missed FG retained by the offence: FGA +1 and OREB +1 cancel.
    assert possessions_est44t(80, 20, 10, 2, 12) == possessions_est44t(81, 20, 11, 2, 12)
    assert possessions_est44(80, 20, 10, 12) == possessions_est44(81, 20, 11, 12)


def test_team_rebound_subtracted_in_estimate_but_not_in_box_orb_share() -> None:
    # 3 offensive team rebounds on top of 10 credited: estimator subtracts
    # all 13; the published box ORB share uses credited rebounds only.
    assert possessions_est44t(80, 20, 10, 3, 12) == possessions_est44(80, 20, 10, 12) - 3
    a = box("A", "B", team_oreb=3)
    b = box("B", "A")
    pbp_a = PbpTeamGame(
        game_id=a.game_id,
        team_id="A",
        accepted_possessions=88,
        offensive_team_rebounds=3,
        defensive_team_rebounds=1,
    )
    pbp_b = PbpTeamGame(
        game_id=b.game_id,
        team_id="B",
        accepted_possessions=90,
        offensive_team_rebounds=2,
        defensive_team_rebounds=4,
    )
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    row = targets["A"]
    assert row.orb_share_box == pytest.approx(10 / (10 + 30))
    # Including team rebounds: (10+3) / ((10+3) + 30 + 4) = 13/47.
    assert row.orb_share_incl_team_rebounds == pytest.approx(13 / 47)


def test_zero_denominator_quarantines_row_but_keeps_other_rates() -> None:
    a = box("A", "B", fgm=0, fga=0, fg3m=0, fg3a=0, ftm=0, fta=0)
    b = box("B", "A")
    targets = {t.team_id: t for t in build_targets([a, b], true_pair())}
    row = targets["A"]
    assert row.efg_pct is None and row.ft_rate is None and row.ftm_per_fga is None
    assert row.orb_share_box == pytest.approx(10 / 40)  # unaffected denominator
    assert not row.admitted
    assert "zero_denominator:efg_pct" in row.quality_flags
    assert "zero_denominator:ft_rate" in row.quality_flags


def test_zero_orb_denominator() -> None:
    a = box("A", "B", oreb=0)
    b = box("B", "A", dreb=0)
    pbp_a = PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=99)
    pbp_b = PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=89)
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    assert targets["A"].orb_share_box is None
    assert "zero_denominator:orb_share_box" in targets["A"].quality_flags
    assert not targets["A"].admitted


def test_true_pbp_is_primary_and_discrepancy_over_tolerance_quarantines() -> None:
    # est44t here is 88.8. True = 89 reconciles; true = 100 does not (>3 away).
    a, b = pair()
    targets = {t.team_id: t for t in build_targets([a, b], true_pair())}
    assert targets["A"].poss_source == "true_pbp_accepted"
    assert targets["A"].admitted and targets["B"].admitted

    bad_a = PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=100)
    bad_b = PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=89)
    targets = {t.team_id: t for t in build_targets([a, b], [bad_a, bad_b])}
    row = targets["A"]
    assert row.poss_primary == 100  # true count still published, row quarantined
    assert not row.admitted
    assert "poss_est44t_vs_true_discrepancy_over_tolerance" in row.quality_flags


def test_unresolved_pbp_falls_back_to_estimate_and_quarantines_both_sides() -> None:
    a, b = pair()
    pbp_a = PbpTeamGame(
        game_id=a.game_id, team_id="A", accepted_possessions=89, unresolved_possessions=2
    )
    pbp_b = PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=89)
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    row = targets["A"]
    assert row.poss_source == "box_est44t"  # estimate still published
    assert not row.admitted
    assert "unresolved_pbp_possessions" in row.quality_flags
    # B's own evidence is clean, but A's unresolved possessions are missing
    # opponent evidence for B, so B is quarantined symmetrically.
    assert not targets["B"].admitted
    assert "opponent_unresolved_pbp_possessions" in targets["B"].quality_flags


def test_excluded_period_end_possessions_never_count_as_true() -> None:
    # 89 accepted (incl. accepted period-end) vs 2 excluded period-end rows:
    # the true denominator is 89, never 91, and never a stable-row subset.
    a, b = pair()
    pbp_a = PbpTeamGame(
        game_id=a.game_id,
        team_id="A",
        accepted_possessions=89,
        excluded_period_end=2,
        accepted_period_end=3,
    )
    pbp_b = PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=89)
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    assert targets["A"].poss_true == 89
    assert targets["A"].admitted


def test_303_schema_without_team_oreb_or_reported_poss_is_approx_only() -> None:
    # The #303 live box schema: no poss column, no team_oreb column.
    a = box("A", "B", team_oreb=None, poss_rep=None, source="live_303")
    b = box("B", "A", team_oreb=None, poss_rep=None, source="live_303")
    targets = {t.team_id: t for t in build_targets([a, b])}
    row = targets["A"]
    assert row.poss_source == "box_est44_no_team_oreb"
    assert row.poss_est44t is None and row.poss_reported is None
    assert row.pace48_primary == pytest.approx(80 + 0.44 * 20 - 10 + 12)
    assert row.efg_pct is not None  # box ratios are exact; pace is the approximation
    assert not row.admitted
    assert "box_approx_no_team_oreb" in row.quality_flags


def test_reported_possession_published_but_not_admitted_without_true() -> None:
    a = box("A", "B", team_oreb=None, poss_rep=95)
    b = box("B", "A", team_oreb=None, poss_rep=94)
    targets = {t.team_id: t for t in build_targets([a, b])}
    row = targets["A"]
    assert row.poss_source == "box_reported_poss"
    assert row.poss_primary == 95
    assert not row.admitted
    assert "missing_true_pbp" in row.quality_flags


def test_missing_opponent_is_quarantined() -> None:
    targets = build_targets([box("A", "B")])
    assert len(targets) == 1
    assert not targets[0].admitted
    assert "missing_opponent_box" in targets[0].quality_flags
    assert targets[0].orb_share_box is None


def test_coverage_summary_counts_sources_and_overtime() -> None:
    a = box("A", "B", game_id="0022400001", minutes=53.0)
    b = box("B", "A", game_id="0022400001", minutes=53.0)
    summary = coverage_summary(build_targets([a, b], true_pair()))
    assert summary["team_games"] == 2
    assert summary["games"] == 1
    assert summary["overtime_team_games"] == 2
    assert summary["admitted"] == 2
    assert summary["by_possession_source"] == {"true_pbp_accepted": 2}
    assert summary["by_season"]["2024"]["team_games"] == 2


def test_box_only_rows_without_true_pbp_quarantined_even_with_estimates() -> None:
    # Estimates and reported counts are published, but no row is headline
    # admitted without true play-by-play for its own team.
    a = box("A", "B", poss_rep=91)
    b = box("B", "A", poss_rep=90)
    targets = {t.team_id: t for t in build_targets([a, b])}
    for row in targets.values():
        assert not row.admitted
        assert row.poss_true is None
        assert "missing_true_pbp" in row.quality_flags
        assert "missing_opponent_true_pbp" in row.quality_flags
    assert targets["A"].poss_primary == pytest.approx(88.8)
    assert targets["A"].pace48_primary == pytest.approx(88.8)


def test_rejected_game_without_any_pbp_rows_quarantined_both_sides() -> None:
    # Regression for pilot-rejected games (e.g. 0022200515 in 2022-23): the
    # box rows exist, no possession rows survive, so neither side is admitted.
    a = box("A", "B", game_id="0022200515")
    b = box("B", "A", game_id="0022200515")
    targets = build_targets([a, b])
    assert len(targets) == 2
    assert all(not t.admitted for t in targets)
    assert all(t.poss_true is None for t in targets)


def test_missing_opponent_true_pbp_blocks_valid_team_symmetrically() -> None:
    a, b = pair()
    only_a = [PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=89)]
    targets = {t.team_id: t for t in build_targets([a, b], only_a)}
    assert targets["A"].poss_source == "true_pbp_accepted"
    assert targets["A"].poss_primary == 89
    assert not targets["A"].admitted
    assert "missing_opponent_true_pbp" in targets["A"].quality_flags
    assert not targets["B"].admitted
    assert "missing_true_pbp" in targets["B"].quality_flags

    only_b = [PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=89)]
    targets = {t.team_id: t for t in build_targets([a, b], only_b)}
    assert all(not t.admitted for t in targets.values())


def test_integrated_synthetic_events_drive_published_targets() -> None:
    # Event stream -> pbp_team_game_from_events (classify_final_ft inside)
    # -> build_targets published values. Hand-computed: A has 3 accepted
    # possessions (made shot; missed-final-FT offensive rebound then made
    # shot; missed-final-FT defensive rebound), B has 3 (missed shot
    # defensive rebound; technical FT then turnover; made shot). The
    # technical FT counts in B's box FTA/FGA but not in ordinary FTr and
    # does not end B's possession.
    game = "0022400099"

    def ev(team: str, kind: str, **kw: object) -> SyntheticPossessionEvent:
        return SyntheticPossessionEvent(game_id=game, team_id=team, kind=kind, **kw)  # type: ignore[arg-type]

    events = [
        ev("A", "made_shot"),
        ev("B", "missed_shot", rebound="defensive"),
        ev("A", "free_throw", made=False, final_ft=False),
        ev("A", "free_throw", made=False, final_ft=True, rebound="offensive"),
        ev("A", "made_shot"),
        ev("B", "free_throw", made=True, final_ft=True, ft_class="technical"),
        ev("B", "turnover"),
        ev("A", "free_throw", made=False, final_ft=False),
        ev("A", "free_throw", made=False, final_ft=True, rebound="defensive"),
        ev("B", "made_shot"),
    ]
    pbp_a = pbp_team_game_from_events(events, game_id=game, team_id="A")
    pbp_b = pbp_team_game_from_events(events, game_id=game, team_id="B")
    assert pbp_a.accepted_possessions == 3 and pbp_a.fta_technical == 0
    assert pbp_b.accepted_possessions == 3 and pbp_b.fta_technical == 1

    a = box(
        "A",
        "B",
        game_id=game,
        fgm=2,
        fga=2,
        fg3m=0,
        fg3a=0,
        ftm=0,
        fta=4,
        oreb=1,
        dreb=1,
        tov=0,
        team_oreb=0,
    )
    b = box(
        "B",
        "A",
        game_id=game,
        fgm=1,
        fga=2,
        fg3m=0,
        fg3a=0,
        ftm=1,
        fta=1,
        oreb=0,
        dreb=1,
        tov=1,
        team_oreb=0,
    )
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    row_a, row_b = targets["A"], targets["B"]
    assert row_a.poss_true == 3 and row_a.pace48_primary == pytest.approx(3)
    assert row_a.tov_rate == pytest.approx(0)
    assert row_a.ft_rate == pytest.approx(4 / 2)
    assert row_a.ftr_ordinary == pytest.approx(4 / 2)
    assert row_a.admitted
    assert row_b.poss_true == 3 and row_b.pace48_primary == pytest.approx(3)
    assert row_b.tov_rate == pytest.approx(1 / 3)
    assert row_b.ft_rate == pytest.approx(1 / 2)  # box FTA includes the technical
    assert row_b.ftr_ordinary == pytest.approx(0)  # ordinary trips exclude it
    assert row_b.admitted


def test_reconciliation_summary_pooled_and_both_sides() -> None:
    a1, b1 = pair(box("A", "B", game_id="0022400001"), box("B", "A", game_id="0022400001"))
    a2, b2 = pair(box("A", "B", game_id="0022400002"), box("B", "A", game_id="0022400002"))
    targets = build_targets([a1, b1], true_pair()) + build_targets([a2, b2])
    summary = reconciliation_summary(targets)
    pooled = summary["pooled"]
    assert pooled["joined_team_games"] == 2
    assert pooled["joined_games"] == 1
    assert pooled["admitted"] == 2
    assert pooled["mean_true_possessions"] == pytest.approx(89)
    assert pooled["est44t"]["bias"] == pytest.approx(-0.2)
    assert pooled["est44t"]["mae"] == pytest.approx(0.2)
    assert pooled["est44t"]["within_3"] == {"count": 2, "pct": 100.0}
    assert pooled["both_sides_true_gap"]["games"] == 1
    assert pooled["both_sides_true_gap"]["mean_gap"] == pytest.approx(0)
    assert summary["by_season"]["2024"]["joined_team_games"] == 2


def test_box_adapter_reads_303_style_schema_without_poss_columns(tmp_path: object) -> None:
    duckdb = pytest.importorskip("duckdb")
    path = tmp_path / "team_game_logs.parquet"  # type: ignore[attr-defined]
    rows = [
        ("A", "B", 40, 80, 10, 30, 15, 20, 10, 30, 40, 12),
        ("B", "A", 38, 82, 9, 31, 14, 19, 9, 32, 41, 13),
    ]
    with duckdb.connect() as con:
        con.execute(
            "CREATE TABLE t (game_id VARCHAR, team_id VARCHAR, opp_team_id VARCHAR, "
            "season INTEGER, game_date DATE, min DOUBLE, fgm INTEGER, fga INTEGER, "
            "fg3m INTEGER, fg3a INTEGER, ftm INTEGER, fta INTEGER, oreb INTEGER, "
            "dreb INTEGER, reb INTEGER, tov INTEGER, pts INTEGER)"
        )
        for team, opp, fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb, reb, tov in rows:
            con.execute(
                "INSERT INTO t VALUES ('0022600001', ?, ?, 2027, DATE '2026-10-20', 48.0, "
                "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [team, opp, fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb, reb, tov, 100],
            )
        con.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")
    from bil.data.pace_four_factors import load_box_team_games

    games = load_box_team_games(path, source="live_303")  # type: ignore[arg-type]
    assert len(games) == 2
    assert games[0].season_start_year == 2026
    assert games[0].possession_reported is None and games[0].team_oreb is None
    targets = build_targets(games)
    assert all(t.poss_source == "box_est44_no_team_oreb" for t in targets)
    assert all(not t.admitted for t in targets)


def test_pace48_rejects_zero_minutes() -> None:
    assert pace48(100, 0) is None
    assert pace48(None, 48.0) is None
    assert math.isclose(pace48(96, 48.0) or 0, 96.0)
