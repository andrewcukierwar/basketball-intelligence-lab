"""Issue #636 past-only parent-fit + forecast-row separation regressions."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from bil.features.box import Appearance
from bil.models.m12_direct_margin import minutes_weighted_netdiff
from bil.models.m12_impact import CHANNEL_INDEX, WalkSkillProvider, default_folds
from bil.models.m12_skills import PlayerGame, SkillsConfig, fit_params
from bil.models.m12_skills_v2 import (
    FIXED_INIT_HALF_LIFE_DAYS,
    ForecastRowError,
    PastOnlySkillProvider,
    RowRejectReason,
    admissible_selection,
    fit_params_past_only,
    load_pace_csv_v2,
    load_ratings_csv_v2,
    partition_rating_rows,
    prior_season_exposure,
    refit_origin_for,
    require_origin_not_late,
    separate_forecast_population,
)


def _game(
    game_id: str,
    player: str,
    day: date,
    *,
    fg3m: int = 1,
    fgm: int = 4,
    observed: date | None = None,
) -> PlayerGame:
    appearance = Appearance(
        game_id=game_id,
        player_id=player,
        team_id="A",
        opp_team_id="OPP",
        season_type="regular",
        game_date=day,
        minutes_ms=30 * 60_000,
        fgm=fgm,
        fga=10,
        fg3m=fg3m,
        fg3a=4,
        ftm=2,
        fta=2,
        pts=2 * fgm + fg3m + 2,
        oreb=1,
        dreb=4,
        ast=3,
        tov=1,
        stl=1,
        blk=0,
        pf=2,
    )
    return PlayerGame(appearance, None, observed)


def _gid(season: int, seq: int) -> str:
    return f"002{season % 100:02d}{seq:04d}"


def _probe_rows(after: int) -> list[PlayerGame]:
    rows = [
        _game(_gid(2018, 1), str(i), date(2019, 4, 1), fg3m=x, fgm=3 + x)
        for i, x in [(1, 4), (2, 0)]
    ]
    rows.append(_game(_gid(2019, 1), "1", date(2019, 10, 23), fg3m=after, fgm=3 + after))
    return rows


def _bytes_of(features: object) -> bytes:
    return json.dumps(features, sort_keys=True, default=str).encode()


def test_counterexample_perturbation_leaves_prior_day_byte_identical() -> None:
    origin = date(2019, 10, 22)
    rates_v2: list[tuple[float | None, ...]] = []
    rates_v1: list[float | None] = []
    for after in (0, 4):
        rows = _probe_rows(after)
        feats = PastOnlySkillProvider(rows).features("1", origin)
        rates_v2.append(feats.rates)
        v1 = WalkSkillProvider(rows, fit_params(rows).params, selection_map=None).features(
            "1", origin
        )
        rates_v1.append(v1.rates[CHANNEL_INDEX["fg3_pct"]])
    # The v1 defect reproduces: next-day 3P moves the prior-day input.
    assert rates_v1[0] == pytest.approx(0.50008972595, abs=1e-9)
    assert rates_v1[1] == pytest.approx(0.64285714286, abs=1e-9)
    # The repaired path is invariant, byte-for-byte, across all channels.
    assert rates_v2[0] == rates_v2[1]
    assert _bytes_of(rates_v2[0]) == _bytes_of(rates_v2[1])


def _season_rows(season: int, player: str = "1", vary: bool = False) -> list[PlayerGame]:
    rows: list[PlayerGame] = []
    start = date(season, 10, 22)
    for i in range(12):
        fg3m = 4 if (vary and i % 3 == 0) else 1
        rows.append(
            _game(
                _gid(season, i + 1), player, start + timedelta(days=7 * i), fg3m=fg3m, fgm=3 + fg3m
            )
        )
    return rows


def test_later_perturbations_and_row_order_leave_first_two_origins_identical() -> None:
    base = _season_rows(2018) + _season_rows(2019) + _season_rows(2020)
    origins = [date(2019, 10, 22), date(2020, 10, 20)]
    base_feats = []
    provider = PastOnlySkillProvider(base)
    for origin in origins:
        base_feats.append(provider.features("1", origin).rates)

    mutated_later = _season_rows(2020, vary=True)  # later-season outcomes changed
    extra_later = [_game(_gid(2020, 99), "1", date(2020, 10, 21), fg3m=4, fgm=7)]
    perturbed = _season_rows(2018) + _season_rows(2019) + mutated_later + extra_later
    shuffled = list(reversed(perturbed))
    provider2 = PastOnlySkillProvider(shuffled)
    # Populate the fit cache from a later origin first: must not change earlier origins.
    _ = provider2.fit_at(date(2021, 10, 19))
    got = [provider2.features("1", origin).rates for origin in origins]
    assert got == base_feats
    assert [_bytes_of(g) for g in got] == [_bytes_of(b) for b in base_feats]


def test_pre_fit_period_uses_fixed_init_and_later_matches_v1() -> None:
    rows = _season_rows(2019) + _season_rows(2020)
    cfg = SkillsConfig()
    early = fit_params_past_only(rows, date(2019, 10, 22), config=cfg)
    assert early.refit_origin == date(2019, 7, 1)
    assert early.eligible_target_games == 0
    assert len(early.fixed_init_channels) == len(early.params)
    for param in early.params.values():
        assert param.half_life_days == FIXED_INIT_HALF_LIFE_DAYS
        assert param.fit_rows == 0

    mid = fit_params_past_only(rows, date(2020, 10, 20), config=cfg)
    assert mid.refit_origin == date(2020, 7, 1)
    assert mid.eligible_target_games > 0
    assert mid.fit_targets.get("fg3_pct", 0) > 0

    late_origin = date(2021, 10, 19)
    assert refit_origin_for(late_origin) == date(2021, 7, 1)
    late = fit_params_past_only(rows, late_origin, config=cfg)
    assert late.params == fit_params(rows, config=cfg).params


def test_target_maturity_observed_date_gates_fit() -> None:
    # A 2019-season target revised in late 2020 must not enter the
    # 2020-07-01 refit, but must enter the 2021-07-01 refit.
    rows = _season_rows(2019) + _season_rows(2020)
    late_revision = _game(
        _gid(2019, 50), "2", date(2020, 3, 1), fg3m=4, fgm=7, observed=date(2020, 9, 1)
    )
    with_revision = rows + [late_revision]
    at_2020 = fit_params_past_only(with_revision, date(2020, 10, 20))
    without = fit_params_past_only(rows, date(2020, 10, 20))
    assert at_2020.params == without.params
    assert at_2020.eligible_target_games == without.eligible_target_games
    at_2021 = fit_params_past_only(with_revision, date(2021, 10, 19))
    without_2021 = fit_params_past_only(rows, date(2021, 10, 19))
    assert at_2021.eligible_target_games == without_2021.eligible_target_games + 1


def test_selection_past_only_and_exposure_table() -> None:
    assert admissible_selection(date(2023, 6, 30), {"fg3_pct": "career"}).effective_map is None
    post = admissible_selection(date(2023, 7, 1), {"fg3_pct": "career"})
    assert post.effective_map == {"fg3_pct": "career"}
    assert post.admissible

    expected_affected = {
        "exploratory_2022_23_pre_cutoff": (1, 1),
        "gold_2023_24": (2, 2),
        "gold_2024_25": (2, 3),
        "silver_2025_26": (2, 4),
    }
    for fold in default_folds():
        exposure = prior_season_exposure(fold.prior_seasons)
        affected = sum(1 for row in exposure if row["affected_by_v1_fit"])
        assert (affected, len(exposure)) == expected_affected[fold.label]


def _rating_row(player: int, net: float, **overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "player_id": player,
        "origin_date": "2023-10-24",
        "net_per100": net,
        "prior_off_per100": net / 2,
        "prior_def_per100": net / 2,
        "scoring_intercept_per100": 100.0,
        "prior_appearances": 10,
        "team_id_at_origin": "A",
        "season_start_year": 2023,
        "fold_label": "gold_2023_24",
        "in_prior_evidence_universe": "True",
        "appearing_on_origin_date": "True",
        "residual_fit_through": "2023-10-23",
        "fallback_status": "supported",
    }
    row.update(overrides)
    return row


def test_rating_row_partition_duplicate_conflict_and_appearance_only() -> None:
    rows = [
        _rating_row(1, 1.0),
        _rating_row(2, -1.0),
        _rating_row(999, 999.0, in_prior_evidence_universe="False", prior_appearances=0),  # debut
        _rating_row(1, 1.0),  # identical duplicate
        _rating_row(2, 5.0),  # conflicting duplicate
        _rating_row(3, 0.0, in_prior_evidence_universe="False", appearing_on_origin_date="False"),
        _rating_row(4, 0.0, net_per100=""),
        _rating_row(5, float("nan")),
    ]
    partition = partition_rating_rows(rows)
    table = partition.forecast_table[("gold_2023_24", date(2023, 10, 24).toordinal())]
    # Conflicting duplicate for player 2 drops the key entirely (both rows excluded).
    assert set(table) == {1}
    assert [r.player_id for r in partition.scoring_only_rows] == [999]
    reasons = [r.reason for r in partition.rejected_rows]
    assert reasons.count(RowRejectReason.DUPLICATE_KEY) == 1
    assert reasons.count(RowRejectReason.CONFLICTING_VALUES) == 2
    assert reasons.count(RowRejectReason.INVALID_UNIVERSE_FLAGS) == 1
    assert reasons.count(RowRejectReason.MISSING_FIELD) == 1
    assert reasons.count(RowRejectReason.NON_FINITE_VALUE) == 1
    assert partition.audit_counts["scoring_only_rows"] == 1

    split = separate_forecast_population(["1", "2"], ["2", "999"])
    assert split.forecast_player_ids == ("1", "2")
    assert split.scoring_only_player_ids == ("999",)
    assert split.forecast_and_appearing_player_ids == ("2",)


def test_appearance_only_exclusion_control() -> None:
    rows = [
        _rating_row(1, 2.0),
        _rating_row(2, -2.0),
        _rating_row(999, 999.0, in_prior_evidence_universe="False", prior_appearances=0),
    ]
    partition = partition_rating_rows(rows)
    forecast_day = partition.forecast_table[("gold_2023_24", date(2023, 10, 24).toordinal())]
    # Projected minutes (pregame) cover only prior-evidence players, as in #570's builder.
    home_minutes = {1: 240.0, 2: 240.0}
    away_minutes = {1: 120.0}
    full_net = {r["player_id"]: float(r["net_per100"]) for r in rows}  # type: ignore[arg-type]
    forecast_net = {pid: row.net for pid, row in forecast_day.items()}
    assert 999 not in forecast_net
    assert minutes_weighted_netdiff(home_minutes, away_minutes, full_net) == (
        minutes_weighted_netdiff(home_minutes, away_minutes, forecast_net)
    )


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> str:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_unpinned_and_late_rows_rejected(tmp_path: Path) -> None:
    fieldnames = list(_rating_row(1, 1.0))
    good = _write_csv(tmp_path / "ratings.csv", fieldnames, [_rating_row(1, 1.0)])
    table = load_ratings_csv_v2(tmp_path / "ratings.csv", expected_sha256=good)
    assert set(table[("gold_2023_24", date(2023, 10, 24).toordinal())]) == {1}

    with pytest.raises(ForecastRowError) as err:
        load_ratings_csv_v2(tmp_path / "ratings.csv", expected_sha256="0" * 64)
    assert err.value.reason is RowRejectReason.UNPINNED_HASH
    with pytest.raises(ForecastRowError) as err:
        load_ratings_csv_v2(tmp_path / "ratings.csv", require_pin=True)
    assert err.value.reason is RowRejectReason.UNPINNED_HASH

    dup = _write_csv(tmp_path / "dup.csv", fieldnames, [_rating_row(1, 1.0), _rating_row(1, 2.0)])
    with pytest.raises(ForecastRowError) as err:
        load_ratings_csv_v2(tmp_path / "dup.csv", expected_sha256=dup)
    assert err.value.reason is RowRejectReason.CONFLICTING_VALUES

    require_origin_not_late(date(2023, 10, 24), date(2023, 10, 24))
    with pytest.raises(ForecastRowError) as err:
        require_origin_not_late(date(2023, 10, 25), date(2023, 10, 24))
    assert err.value.reason is RowRejectReason.LATE_ORIGIN


def test_missing_universe_flag_rejected_unless_legacy_opt_in() -> None:
    # Reviewer probe shape: empty flag + zero prior appearances + appearing on origin.
    appearance_profile = _rating_row(
        7, 3.0, in_prior_evidence_universe="", prior_appearances=0, appearing_on_origin_date="True"
    )
    partition = partition_rating_rows([appearance_profile])
    assert partition.forecast_table == {}
    assert partition.scoring_only_rows == ()
    assert [r.reason for r in partition.rejected_rows] == [RowRejectReason.MISSING_FIELD]
    # Absent key behaves identically in strict (default) mode.
    absent = {k: v for k, v in _rating_row(8, 1.0).items() if k != "in_prior_evidence_universe"}
    assert partition_rating_rows([absent]).rejected_rows[0].reason is RowRejectReason.MISSING_FIELD
    # Legacy unflagged rows are admitted only via explicit opt-in.
    legacy = partition_rating_rows([appearance_profile], allow_legacy_unflagged=True)
    table = legacy.forecast_table[("gold_2023_24", date(2023, 10, 24).toordinal())]
    assert set(table) == {7}
    assert table[7].disposition.value == "forecast_unflagged_legacy_no_universe_flags"


def test_late_residual_row_rejected_inside_partition() -> None:
    on_origin = _rating_row(1, 1.0, residual_fit_through="2023-10-24")
    before_origin = _rating_row(2, 1.0, residual_fit_through="2023-10-23")
    partition = partition_rating_rows([on_origin, before_origin])
    table = partition.forecast_table[("gold_2023_24", date(2023, 10, 24).toordinal())]
    assert set(table) == {2}
    assert [r.reason for r in partition.rejected_rows] == [RowRejectReason.LATE_ORIGIN]


def test_missing_residual_fit_through_rejected_not_admitted() -> None:
    # Reviewer probe verbatim: no residual_fit_through column, otherwise valid,
    # prior-evidence flag True -> must NOT enter the forecast table silently.
    no_column = {k: v for k, v in _rating_row(1, 1.0).items() if k != "residual_fit_through"}
    partition = partition_rating_rows([no_column])
    assert partition.forecast_table == {}
    assert partition.scoring_only_rows == ()
    assert [r.reason for r in partition.rejected_rows] == [RowRejectReason.MISSING_FIELD]
    # Empty-string variant rejected identically; a present stale date admits.
    empty = _rating_row(1, 1.0, residual_fit_through="")
    empty_partition = partition_rating_rows([empty])
    assert empty_partition.forecast_table == {}
    assert [r.reason for r in empty_partition.rejected_rows] == [RowRejectReason.MISSING_FIELD]
    present = partition_rating_rows([_rating_row(1, 1.0, residual_fit_through="2023-10-23")])
    assert present.rejected_rows == ()
    assert set(present.forecast_table[("gold_2023_24", date(2023, 10, 24).toordinal())]) == {1}


def test_unpinned_rejected_by_default(tmp_path: Path) -> None:
    from bil.models.m12_skills_v2 import audit_ratings_csv_v2

    fieldnames = list(_rating_row(1, 1.0))
    _write_csv(tmp_path / "ratings.csv", fieldnames, [_rating_row(1, 1.0)])
    with pytest.raises(ForecastRowError) as err:
        load_ratings_csv_v2(tmp_path / "ratings.csv")
    assert err.value.reason is RowRejectReason.UNPINNED_HASH
    with pytest.raises(ForecastRowError) as err:
        audit_ratings_csv_v2(tmp_path / "ratings.csv")
    assert err.value.reason is RowRejectReason.UNPINNED_HASH
    with pytest.raises(ForecastRowError) as err:
        load_pace_csv_v2(tmp_path / "ratings.csv")
    assert err.value.reason is RowRejectReason.UNPINNED_HASH


def test_conflicting_duplicate_absent_in_audit_mode(tmp_path: Path) -> None:
    from bil.models.m12_skills_v2 import audit_ratings_csv_v2

    fieldnames = list(_rating_row(1, 1.0))
    sha = _write_csv(
        tmp_path / "ratings.csv",
        fieldnames,
        [_rating_row(1, 1.0), _rating_row(2, 1.0), _rating_row(2, 9.0)],
    )
    partition = audit_ratings_csv_v2(tmp_path / "ratings.csv", expected_sha256=sha)
    table = partition.forecast_table[("gold_2023_24", date(2023, 10, 24).toordinal())]
    assert set(table) == {1}
    conflicts = [
        r for r in partition.rejected_rows if r.reason is RowRejectReason.CONFLICTING_VALUES
    ]
    assert len(conflicts) == 2
    # Non-strict loader likewise returns no trace of the conflicting key.
    table2 = load_ratings_csv_v2(tmp_path / "ratings.csv", expected_sha256=sha, strict=False)
    assert set(table2[("gold_2023_24", date(2023, 10, 24).toordinal())]) == {1}


def test_later_new_player_and_same_day_multiplayer_perturbations_inert() -> None:
    base = _season_rows(2018) + _season_rows(2019) + _season_rows(2020)
    origin = date(2019, 10, 22)
    base_feats = PastOnlySkillProvider(base).features("1", origin).rates
    # A brand-new player whose whole history lies in later seasons.
    new_player = _season_rows(2020, player="new", vary=True) + _season_rows(2019, player="new")
    # Same-day (origin-date) games for several players with extreme lines: the walk
    # state at origin is strictly earlier, and the refit origin precedes them.
    same_day = [
        _game(_gid(2019, 50 + i), pid, origin, fg3m=4, fgm=4)
        for i, pid in enumerate(("1", "2", "new"))
    ]
    perturbed = PastOnlySkillProvider(base + new_player + same_day)
    assert perturbed.features("1", origin).rates == base_feats
    # Boundary of the maturity gate at the 2020 opening: observed 2020-06-30 enters
    # the 2020-07-01 refit; observed exactly 2020-07-01 does not.
    just_in = _game(
        _gid(2019, 60), "2", date(2020, 3, 1), fg3m=4, fgm=7, observed=date(2020, 6, 30)
    )
    just_out = _game(
        _gid(2019, 60), "2", date(2020, 3, 1), fg3m=4, fgm=7, observed=date(2020, 7, 1)
    )
    refit_in = fit_params_past_only(base + [just_in], date(2020, 10, 20))
    refit_out = fit_params_past_only(base + [just_out], date(2020, 10, 20))
    refit_base = fit_params_past_only(base, date(2020, 10, 20))
    assert refit_in.eligible_target_games == refit_base.eligible_target_games + 1
    assert refit_out.eligible_target_games == refit_base.eligible_target_games


def test_pace_rows_duplicate_conflicting_unpinned(tmp_path: Path) -> None:
    sha = _write_csv(
        tmp_path / "pace.csv",
        ["game_id", "pace_candidate"],
        [{"game_id": 1, "pace_candidate": 100.0}],
    )
    assert load_pace_csv_v2(tmp_path / "pace.csv", expected_sha256=sha) == {1: 100.0}
    dup_sha = _write_csv(
        tmp_path / "pace_dup.csv",
        ["game_id", "pace_candidate"],
        [{"game_id": 1, "pace_candidate": 100.0}, {"game_id": 1, "pace_candidate": 101.0}],
    )
    with pytest.raises(ForecastRowError) as err:
        load_pace_csv_v2(tmp_path / "pace_dup.csv", expected_sha256=dup_sha)
    assert err.value.reason is RowRejectReason.CONFLICTING_VALUES
    with pytest.raises(ForecastRowError) as err:
        load_pace_csv_v2(tmp_path / "pace.csv", require_pin=True)
    assert err.value.reason is RowRejectReason.UNPINNED_HASH
