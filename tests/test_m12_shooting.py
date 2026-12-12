"""Issue #554 shooting mix/conversion fixtures (synthetic, hand-computed)."""

from __future__ import annotations

from datetime import date

import pytest

from bil.models.m12_shooting import (
    ARM_ORDER,
    ActualTeamGame,
    BoxCounts,
    BoxHistoryRow,
    ChartTeamGame,
    ShotEvent,
    TeamGameKey,
    ZoneCounts,
    aggregate_shot_events,
    chart_category,
    cluster_bootstrap_interval,
    monday_week,
    predict_shooting,
    score_prediction,
    summarize_scores,
)

DAY = date(2021, 10, 19)


def counts(
    att: tuple[float, ...],
    made: tuple[float, ...],
    three: tuple[float, ...] | None = None,
    xfg_att: tuple[float, ...] | None = None,
    xfg_sum: tuple[float, ...] | None = None,
) -> ZoneCounts:
    return ZoneCounts(
        att=att,
        made=made,
        three_att=three or (0.0, 0.0, att[2], 0.0),
        xfg_att=xfg_att or att,
        xfg_sum=xfg_sum if xfg_sum is not None else made,
        xpts_sum=(0.0, 0.0, 0.0, 0.0),
    )


def chart_row(
    game_id: str,
    team: str,
    opp: str,
    *,
    game_day: date = date(2021, 10, 10),
    observed: date | None = None,
    row_counts: ZoneCounts | None = None,
) -> ChartTeamGame:
    return ChartTeamGame(
        game_id=game_id,
        team_id=team,
        opp_team_id=opp,
        season_start_year=2021,
        game_date=game_day,
        observed_date=observed or game_day,
        counts=row_counts or counts((40.0, 30.0, 30.0, 0.0), (24.0, 12.0, 12.0, 0.0)),
    )


def base_history() -> list[ChartTeamGame]:
    # League totals are the sum of both sides below.
    return [
        chart_row("0022100001", "A", "B"),
        chart_row("0022100002", "B", "A"),
    ]


def key(day: date = DAY, team: str = "A", opp: str = "B") -> TeamGameKey:
    suffix = "0001" if team == "A" else "0002"
    return TeamGameKey(
        game_id=f"00221{suffix}",
        team_id=team,
        opp_team_id=opp,
        season_start_year=2021,
        game_date=day,
    )


def box_row(
    game_id: str,
    team: str,
    opp: str,
    *,
    game_day: date = date(2021, 10, 10),
    observed: date | None = None,
) -> BoxHistoryRow:
    return BoxHistoryRow(
        game_id=game_id,
        team_id=team,
        opp_team_id=opp,
        season_start_year=2021,
        game_date=game_day,
        observed_date=observed,
        counts=BoxCounts(fga=80, fgm=36, fg3a=30, fg3m=12),
    )


def test_chart_category_mapping() -> None:
    assert chart_category("Restricted Area") == "rim"
    assert chart_category("In The Paint (Non-RA)") == "midrange"
    assert chart_category("Mid-Range") == "midrange"
    assert chart_category("Left Corner 3") == "three"
    assert chart_category("Above the Break 3") == "three"
    assert chart_category("Backcourt") == "unknown"
    assert chart_category(None) == "unknown"
    assert chart_category("Some New Zone") == "unknown"


def test_league_reconstruction_hand_computed() -> None:
    pred = predict_shooting(key(), base_history())
    league_arm = pred.arm("lagged_league")
    # mix .4/.3/.3/0, conv .6/.4/.4/0 -> eFG .24 + .12 + .3*.4*1.5 = .54
    assert league_arm.pred_efg == pytest.approx(0.54, abs=1e-12)
    assert league_arm.pred_made_two_rate == pytest.approx(0.36, abs=1e-12)
    assert league_arm.pred_made_three_rate == pytest.approx(0.12, abs=1e-12)
    for arm in pred.arms:
        assert sum(arm.mix) == pytest.approx(1.0, abs=1e-12)
        assert all(0.0 <= v <= 1.0 for v in arm.conv)
        assert 0.0 <= arm.pred_efg <= 1.5
        assert arm.pred_made_two_rate + arm.pred_made_three_rate <= 1.0 + 1e-9
    assert [a.name for a in pred.arms] == list(ARM_ORDER)
    assert pred.evidence_label == "retrospective_proxy_development"
    assert pred.cutoff_utc.tzinfo is not None


def test_shrinkage_toward_league_hand_computed() -> None:
    history = base_history()
    # Extra hot rim history for team A only: 10 rim attempts, 10 makes.
    history.append(
        chart_row(
            "0022100003",
            "A",
            "B",
            row_counts=counts(
                (10.0, 0.0, 0.0, 0.0), (10.0, 0.0, 0.0, 0.0), three=(0.0, 0.0, 0.0, 0.0)
            ),
        )
    )
    pred = predict_shooting(key(), history)
    assert pred.team is not None and pred.league is not None
    # League rim conv = (24+24+10) / (40+40+10) = 58/90; team shrunk with
    # the same rows included in the league prior is not the fixture target,
    # so instead check shrinkage pulls the raw 1.0 team rate toward league:
    raw = 1.0
    shrunk = pred.team.conv[0]
    assert pred.league.conv[0] < shrunk < raw
    # Exact frozen formula against the (known) league rim rate:
    league_rim = 58.0 / 90.0
    # Team A rim: 40 + 10 attempts, 24 + 10 makes; prior of 100 at league rate.
    assert shrunk == pytest.approx((34.0 + 100.0 * league_rim) / (50.0 + 100.0), abs=1e-12)


def test_strictly_earlier_only_future_and_same_day_excluded() -> None:
    base = predict_shooting(key(), base_history())
    poisoned = counts((1000.0, 0.0, 0.0, 0.0), (1000.0, 0.0, 0.0, 0.0), three=(0.0, 0.0, 0.0, 0.0))
    history = base_history() + [
        # Same-day game: Eastern midnight cutoff excludes it.
        chart_row("0022100099", "A", "B", game_day=DAY, row_counts=poisoned),
        # Future game.
        chart_row("0022100098", "A", "B", game_day=date(2021, 10, 20), row_counts=poisoned),
        # Played earlier but observed on the target day (retrospective lag).
        chart_row(
            "0022100097", "A", "B", game_day=date(2021, 10, 18), observed=DAY, row_counts=poisoned
        ),
        # Playoff row never trains a regular-season target.
        chart_row("0042100096", "A", "B", row_counts=poisoned),
    ]
    assert predict_shooting(key(), history) == base
    # Box history obeys the same cutoff.
    box_base = predict_shooting(key(), base_history(), [box_row("0022100001", "A", "B")])
    box_poison = predict_shooting(
        key(),
        base_history(),
        [box_row("0022100001", "A", "B"), box_row("0022100099", "A", "B", game_day=DAY)],
    )
    assert box_poison == box_base


def test_current_day_mutation_proof_eastern_midnight() -> None:
    """Mutating any same-day/future history leaves the prediction unchanged.

    The daily origin is Eastern midnight on game_date: a row played on the
    target day, or played earlier but observed on/after that midnight, must
    be invisible to the pregame path no matter how extreme its counts are.
    """
    history = base_history()
    box_history = [box_row("0022100001", "A", "B")]
    before = predict_shooting(key(), history, box_history)
    extreme = counts((10000.0, 0.0, 0.0, 0.0), (10000.0, 0.0, 0.0, 0.0), three=(0.0, 0.0, 0.0, 0.0))
    mutated = history + [
        chart_row("0022100099", "A", "B", game_day=DAY, row_counts=extreme),
        chart_row("0022100098", "B", "A", game_day=DAY, row_counts=extreme),
        chart_row(
            "0022100097",
            "A",
            "B",
            game_day=date(2021, 10, 18),
            observed=date(2021, 10, 20),
            row_counts=extreme,
        ),
    ]
    mutated_box = box_history + [
        box_row("0022100099", "A", "B", game_day=DAY),
        box_row("0022100098", "A", "B", game_day=date(2021, 10, 18), observed=DAY),
    ]
    after = predict_shooting(key(), mutated, mutated_box)
    assert after == before
    assert after.cutoff_utc.isoformat().startswith("2021-10-19T04:00:00")
    assert after.flags == before.flags


def test_opponent_defense_component_uses_rows_against_opp() -> None:
    history = base_history() + [
        # C shoots hot against B (the target opponent): B's allowed rim conv
        # rises, which must enter via the opponent component for team A.
        chart_row(
            "0022100004",
            "C",
            "B",
            row_counts=counts(
                (10.0, 0.0, 0.0, 0.0), (10.0, 0.0, 0.0, 0.0), three=(0.0, 0.0, 0.0, 0.0)
            ),
        ),
        # C cold against D must not affect B's defensive component.
        chart_row(
            "0022100005",
            "C",
            "D",
            row_counts=counts(
                (10.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0), three=(0.0, 0.0, 0.0, 0.0)
            ),
        ),
    ]
    pred = predict_shooting(key(), history)
    assert pred.opponent is not None
    assert pred.opponent.prior_attempts == pytest.approx(110.0, abs=1e-9)


def test_team_chart_missing_falls_back_to_league_component() -> None:
    pred = predict_shooting(key(team="Z", opp="B"), base_history())
    assert "team_chart_missing" in pred.flags
    assert pred.team is not None and pred.league is not None
    assert pred.team.mix == pytest.approx(pred.league.mix)
    assert pred.team.conv == pytest.approx(pred.league.conv)


def test_unknown_bucket_preserved_in_mix_and_scoring() -> None:
    row_counts = counts((40.0, 30.0, 20.0, 10.0), (24.0, 12.0, 8.0, 2.0))
    history = [
        chart_row("0022100001", "A", "B", row_counts=row_counts),
        chart_row("0022100002", "B", "A", row_counts=row_counts),
    ]
    pred = predict_shooting(key(), history)
    assert pred.arm("combined").mix[3] == pytest.approx(0.1, abs=1e-9)
    actual = ActualTeamGame(
        key=pred_key(pred),
        box=BoxCounts(fga=100, fgm=46, fg3a=25, fg3m=10),
        chart=row_counts,
    )
    scored = score_prediction(pred, actual)
    assert scored.arm("combined").mix_logloss is not None
    assert scored.chart_attempts == 100.0


def pred_key(pred: object) -> TeamGameKey:
    return TeamGameKey(
        game_id=pred.game_id,  # type: ignore[attr-defined]
        team_id=pred.team_id,  # type: ignore[attr-defined]
        opp_team_id=pred.opp_team_id,  # type: ignore[attr-defined]
        season_start_year=pred.season_start_year,  # type: ignore[attr-defined]
        game_date=pred.game_date,  # type: ignore[attr-defined]
    )


def test_aggregate_shot_events_heaves_unknown_and_duplicates() -> None:
    def ev(
        seq: int,
        zone: str | None,
        *,
        made: int | None = 1,
        three: int = 0,
        shot_class: str = "fg2",
        team: str = "A",
    ) -> ShotEvent:
        return ShotEvent(
            game_id="0022100001",
            team_id=team,
            game_date=DAY,
            observed_date=DAY,
            zone=zone,
            shot_class=shot_class,
            made=made,
            three=three or 0,
            xfg=0.5,
            xpts=1.0,
            stream_revision=1,
            seq=seq,
            season_start_year=2021,
        )

    rows = [
        ev(1, "Restricted Area"),
        ev(2, None),  # unmapped -> unknown
        ev(3, "Backcourt", three=1),
        ev(4, None, made=None, shot_class="team_heave", three=0),
        ev(5, "Mid-Range", team="B"),
    ]
    aggregated, diag = aggregate_shot_events(rows)
    a_row = aggregated[("0022100001", "A")]
    assert a_row.counts.att == (1.0, 0.0, 0.0, 2.0)
    assert a_row.team_heave_attempts == 1
    assert diag["team_heave_attempts"] == 1
    assert a_row.opp_team_id == "B"
    with pytest.raises(ValueError, match="duplicate"):
        aggregate_shot_events([ev(1, "Mid-Range"), ev(1, "Mid-Range")])
    # Chart-unmatched non-heave row: unknown attempt, unknown outcome,
    # never counted as a miss.
    unmatched, unmatched_diag = aggregate_shot_events([ev(9, "Mid-Range", made=None)])
    only = unmatched[("0022100001", "A")]
    assert only.counts.att == (0.0, 0.0, 0.0, 1.0)
    assert only.counts.made_unknown == (0.0, 0.0, 0.0, 1.0)
    assert only.counts.made == (0.0, 0.0, 0.0, 0.0)
    assert unmatched_diag["made_unknown_attempts"] == 1


def test_box_only_fallback_when_no_chart_history() -> None:
    box_history = [
        box_row("0022100001", "A", "B"),
        box_row("0022100002", "B", "A"),
    ]
    pred = predict_shooting(key(), [], box_history)
    assert "league_chart_missing_box_fallback" in pred.flags
    assert pred.league is None
    # Box league: two share 50/80, conv_two 24/50=.48; three share 30/80,
    # conv_three .4 -> eFG .625*.48 + .375*.4*1.5 = .30 + .225 = .525
    assert pred.arm("box_only_lagged_league").pred_efg == pytest.approx(0.525, abs=1e-12)
    assert pred.arm("lagged_league").pred_efg == pytest.approx(0.525, abs=1e-12)
    assert pred.arm("combined").pred_efg == pytest.approx(0.525, abs=1e-12)


def test_no_history_at_all_uses_flagged_frozen_default() -> None:
    pred = predict_shooting(key(), [])
    assert "no_prior_history_frozen_default" in pred.flags
    assert "league_chart_missing_box_fallback" in pred.flags
    for arm in pred.arms:
        assert sum(arm.mix) == pytest.approx(1.0, abs=1e-12)
        assert 0.0 <= arm.pred_efg <= 1.5


def test_xfg_arm_and_unavailable_fallback() -> None:
    # Prior xFG says rim shots were worth .9 makes (quality) everywhere.
    row_counts = counts(
        (40.0, 30.0, 30.0, 0.0),
        (24.0, 12.0, 12.0, 0.0),
        xfg_att=(40.0, 30.0, 30.0, 0.0),
        xfg_sum=(36.0, 27.0, 27.0, 0.0),
    )
    history = [
        chart_row("0022100001", "A", "B", row_counts=row_counts),
        chart_row("0022100002", "B", "A", row_counts=row_counts),
    ]
    pred = predict_shooting(key(), history)
    assert pred.arm("combined_xfg").pred_efg > pred.arm("combined").pred_efg
    assert "xfg_unavailable_combined_fallback" not in pred.flags

    no_xfg = counts(
        (40.0, 30.0, 30.0, 0.0),
        (24.0, 12.0, 12.0, 0.0),
        xfg_att=(0.0, 0.0, 0.0, 0.0),
        xfg_sum=(0.0, 0.0, 0.0, 0.0),
    )
    history2 = [
        chart_row("0022100001", "A", "B", row_counts=no_xfg),
        chart_row("0022100002", "B", "A", row_counts=no_xfg),
    ]
    pred2 = predict_shooting(key(), history2)
    assert "xfg_unavailable_combined_fallback" in pred2.flags
    assert pred2.arm("combined_xfg").pred_efg == pytest.approx(
        pred2.arm("combined").pred_efg, abs=1e-12
    )


def test_scoring_hand_computed_and_key_mismatch() -> None:
    pred = predict_shooting(key(), base_history())
    actual_counts = counts((40.0, 30.0, 30.0, 0.0), (24.0, 12.0, 12.0, 0.0))
    actual = ActualTeamGame(
        key=pred_key(pred),
        box=BoxCounts(fga=100, fgm=48, fg3a=30, fg3m=12),
        chart=actual_counts,
    )
    scored = score_prediction(pred, actual)
    combined = scored.arm("combined")
    # Actual eFG = (48 + 6)/100 = .54, exactly the predicted combined .54.
    assert scored.actual_efg == pytest.approx(0.54, abs=1e-12)
    assert combined.efg_abs_err == pytest.approx(0.0, abs=1e-12)
    # Predictions equal actual zone conv/mix here -> brier from zone counts:
    # rim (.6 vs 24/40) contributes 0 variance term per league identity.
    assert combined.conv_brier is not None and combined.conv_brier >= 0.0
    assert combined.mix_logloss is not None and combined.mix_logloss > 0.0
    assert scored.week_monday == monday_week(DAY)
    wrong = ActualTeamGame(
        key=TeamGameKey("0022109999", "A", "B", 2021, DAY),
        box=actual.box,
        chart=actual_counts,
    )
    with pytest.raises(ValueError, match="key mismatch"):
        score_prediction(pred, wrong)


def test_scoring_identical_keys_including_missing_chart() -> None:
    pred = predict_shooting(key(), base_history())
    actual = ActualTeamGame(
        key=pred_key(pred),
        box=BoxCounts(fga=100, fgm=48, fg3a=30, fg3m=12),
        chart=None,
    )
    scored = score_prediction(pred, actual)
    assert scored.arm("combined").efg_abs_err is not None
    assert scored.arm("combined").mix_logloss is None
    assert scored.chart_attempts == 0.0


def test_non_regular_target_rejected() -> None:
    bad = TeamGameKey("0042100001", "A", "B", 2021, DAY)
    with pytest.raises(ValueError, match="regular season 002"):
        predict_shooting(bad, base_history())


def test_bootstrap_deterministic_clustered() -> None:
    values = [-0.02, -0.01, 0.0, 0.01, -0.03, 0.02, -0.01, 0.0]
    clusters = ["w1", "w1", "w1", "w1", "w2", "w2", "w2", "w2"]
    first = cluster_bootstrap_interval(values, clusters, draws=2000, seed=535)
    second = cluster_bootstrap_interval(values, clusters, draws=2000, seed=535)
    assert first == second
    assert first["estimate"] == pytest.approx(sum(values) / len(values))
    assert first["ci95"] is not None
    assert first["ci95"][0] <= first["estimate"] <= first["ci95"][1]
    assert cluster_bootstrap_interval([], [], draws=10)["estimate"] is None


def test_summarize_scores_smoke_primary_contrast() -> None:
    scores = []
    for i in range(8):
        day = date(2021, 10, 19 + i)
        game_id = f"002210{i:04d}"
        history = base_history()
        pred = predict_shooting(TeamGameKey(game_id, "A", "B", 2021, day), history)
        actual = ActualTeamGame(
            key=TeamGameKey(game_id, "A", "B", 2021, day),
            box=BoxCounts(fga=100, fgm=48, fg3a=30, fg3m=12),
            chart=counts((40.0, 30.0, 30.0, 0.0), (24.0, 12.0, 12.0, 0.0)),
        )
        scores.append(score_prediction(pred, actual))
    summary = summarize_scores(scores, bootstrap_draws=500, seed=535)
    dev = summary["dev_2021_22"]
    assert dev["efg_scored_team_games"] == 8
    contrast = dev["contrasts_efg_mae"]["combined_minus_lagged_team"]
    assert contrast["week_ci95"] is not None
    assert contrast["whole_game_ci95"] is not None
    assert dev["arms"]["combined"]["mix_logloss"] is not None


def test_predictions_csv_is_pure_pregame_for_downstream(tmp_path: object) -> None:
    import csv
    from pathlib import Path

    from bil.models.m12_shooting import _write_predictions_csv, predicted_three_share

    pred = predict_shooting(key(), base_history())
    # Hand check: three share = .3 mix * 1.0 three_frac (+ 0 elsewhere).
    assert predicted_three_share(pred.arm("lagged_league")) == pytest.approx(0.3, abs=1e-12)
    path = Path(str(tmp_path)) / "preds.csv"  # type: ignore[arg-type]
    _write_predictions_csv(path, [pred])
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        fields = reader.fieldnames or []
    assert len(rows) == 1
    # No grading fields anywhere in the downstream file.
    assert not any(f.startswith("actual") for f in fields)
    for forbidden in ("actual_efg_box", "actual_chart_attempts", "actual_team_heave_attempts"):
        assert forbidden not in fields
    row = rows[0]
    for name in ARM_ORDER:
        efg = float(row[f"pred_efg_{name}"])
        two = float(row[f"made_two_rate_{name}"])
        three = float(row[f"made_three_rate_{name}"])
        share3 = float(row[f"pred_3pa_share_{name}"])
        # Expected counts reconstruct from pure pregame output alone.
        assert efg == pytest.approx(two + 1.5 * three, abs=1e-12)
        assert 0.0 <= two + three <= 1.0
        assert 0.0 <= share3 <= 1.0
    assert float(row["pred_3pa_share_lagged_league"]) == pytest.approx(0.3, abs=1e-12)
    assert float(row["made_two_rate_lagged_league"]) == pytest.approx(0.36, abs=1e-12)


def test_monday_week() -> None:
    # 2021-10-19 was a Tuesday; its Monday is 2021-10-18.
    assert monday_week(date(2021, 10, 19)) == date(2021, 10, 18)
    assert monday_week(date(2021, 10, 18)) == date(2021, 10, 18)
    assert monday_week(date(2021, 10, 24)) == date(2021, 10, 18)
