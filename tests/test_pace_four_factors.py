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
    build_targets,
    classify_final_ft,
    coverage_summary,
    pace48,
    possessions_est44,
    possessions_est44t,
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


def test_hand_computed_four_factors_and_pace() -> None:
    a, b = pair()
    # Opponent B dreb is 30 by default, so ORB share A = 10 / (10 + 30).
    targets = {t.team_id: t for t in build_targets([a, b])}
    row = targets["A"]
    assert row.efg_pct == pytest.approx((40 + 0.5 * 10) / 80)
    assert row.ft_rate == pytest.approx(20 / 80)  # FTA/FGA, the fourth factor
    assert row.ftm_per_fga == pytest.approx(15 / 80)  # distinct from FTA/FGA
    assert row.orb_share_box == pytest.approx(10 / 40)
    # est44t = 80 + 0.44*20 - 10 - 2 + 12 = 88.8; pace48 at 48 minutes is itself.
    assert row.poss_est44t == pytest.approx(88.8)
    assert row.pace48_primary == pytest.approx(88.8)
    assert row.tov_rate == pytest.approx(12 / 88.8)
    assert row.admitted
    assert row.poss_source == "box_est44t"


def test_ot_game_pace_is_normalised_to_48_minutes() -> None:
    # One-overtime game: 53 team minutes, 106 true possessions -> 96 per 48.
    a = box("A", "B", game_id="0022400002", minutes=53.0)
    b = box("B", "A", game_id="0022400002", minutes=53.0)
    pbp_a = PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=106, max_period=5)
    pbp_b = PbpTeamGame(game_id=b.game_id, team_id="B", accepted_possessions=104, max_period=5)
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    assert targets["A"].pace48_primary == pytest.approx(106 * 48 / 53)
    assert targets["A"].pace48_true == pytest.approx(106 * 48 / 53)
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
        game_id=a.game_id, team_id="A", accepted_possessions=89,
        fta_technical=1, fta_flagrant=0,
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
        game_id=a.game_id, team_id="A", accepted_possessions=88,
        offensive_team_rebounds=3, defensive_team_rebounds=1,
    )
    pbp_b = PbpTeamGame(
        game_id=b.game_id, team_id="B", accepted_possessions=90,
        offensive_team_rebounds=2, defensive_team_rebounds=4,
    )
    targets = {t.team_id: t for t in build_targets([a, b], [pbp_a, pbp_b])}
    row = targets["A"]
    assert row.orb_share_box == pytest.approx(10 / (10 + 30))
    # Including team rebounds: (10+3) / ((10+3) + 30 + 4) = 13/47.
    assert row.orb_share_incl_team_rebounds == pytest.approx(13 / 47)


def test_zero_denominator_quarantines_row_but_keeps_other_rates() -> None:
    a = box("A", "B", fgm=0, fga=0, fg3m=0, fg3a=0, ftm=0, fta=0)
    b = box("B", "A")
    targets = {t.team_id: t for t in build_targets([a, b])}
    row = targets["A"]
    assert row.efg_pct is None and row.ft_rate is None and row.ftm_per_fga is None
    assert row.orb_share_box == pytest.approx(10 / 40)  # unaffected denominator
    assert not row.admitted
    assert "zero_denominator:efg_pct" in row.quality_flags
    assert "zero_denominator:ft_rate" in row.quality_flags


def test_zero_orb_denominator() -> None:
    a = box("A", "B", oreb=0)
    b = box("B", "A", dreb=0)
    targets = {t.team_id: t for t in build_targets([a, b])}
    assert targets["A"].orb_share_box is None
    assert "zero_denominator:orb_share_box" in targets["A"].quality_flags
    assert not targets["A"].admitted


def test_true_pbp_is_primary_and_discrepancy_over_tolerance_quarantines() -> None:
    # est44t here is 88.8. True = 89 reconciles; true = 100 does not (>3 away).
    a, b = pair()
    ok = PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=89)
    targets = {t.team_id: t for t in build_targets([a, b], [ok])}
    assert targets["A"].poss_source == "true_pbp_accepted"
    assert targets["A"].admitted

    bad = PbpTeamGame(game_id=a.game_id, team_id="A", accepted_possessions=100)
    targets = {t.team_id: t for t in build_targets([a, b], [bad])}
    row = targets["A"]
    assert row.poss_primary == 100  # true count still published, row quarantined
    assert not row.admitted
    assert "poss_est44t_vs_true_discrepancy_over_tolerance" in row.quality_flags


def test_unresolved_pbp_falls_back_to_estimate_and_quarantines() -> None:
    a, b = pair()
    pbp = PbpTeamGame(
        game_id=a.game_id, team_id="A", accepted_possessions=89, unresolved_possessions=2
    )
    targets = {t.team_id: t for t in build_targets([a, b], [pbp])}
    row = targets["A"]
    assert row.poss_source == "box_est44t"
    assert not row.admitted
    assert "unresolved_pbp_possessions" in row.quality_flags


def test_excluded_period_end_possessions_never_count_as_true() -> None:
    # 100 accepted (incl. accepted period-end) vs 2 excluded period-end rows:
    # the true denominator is 100, never 102, and never a stable-row subset.
    a, b = pair()
    pbp = PbpTeamGame(
        game_id=a.game_id, team_id="A", accepted_possessions=100,
        excluded_period_end=2, accepted_period_end=3,
    )
    targets = {t.team_id: t for t in build_targets([a, b], [pbp])}
    assert targets["A"].poss_true == 100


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


def test_reported_possession_fallback_when_no_team_oreb() -> None:
    a = box("A", "B", team_oreb=None, poss_rep=95)
    b = box("B", "A", team_oreb=None, poss_rep=94)
    targets = {t.team_id: t for t in build_targets([a, b])}
    row = targets["A"]
    assert row.poss_source == "box_reported_poss"
    assert row.poss_primary == 95
    assert row.admitted


def test_missing_opponent_is_quarantined() -> None:
    targets = build_targets([box("A", "B")])
    assert len(targets) == 1
    assert not targets[0].admitted
    assert "missing_opponent_box" in targets[0].quality_flags
    assert targets[0].orb_share_box is None


def test_coverage_summary_counts_sources_and_overtime() -> None:
    a = box("A", "B", game_id="0022400001", minutes=53.0)
    b = box("B", "A", game_id="0022400001", minutes=53.0)
    summary = coverage_summary(build_targets([a, b]))
    assert summary["team_games"] == 2
    assert summary["games"] == 1
    assert summary["overtime_team_games"] == 2
    assert summary["by_possession_source"] == {"box_est44t": 2}
    assert summary["by_season"]["2024"]["team_games"] == 2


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
