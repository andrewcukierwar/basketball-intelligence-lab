"""Bronze (historical_pbp) tier tests (#491): additive over M1, gold untouched."""

from __future__ import annotations

from pathlib import Path

import pytest

from bil.data import season_quality as sq
from bil.data.historical_tier import (
    BRONZE_START_YEARS,
    classify_bronze,
    require_bronze,
)
from bil.data.season_quality import M1Result


def make_m1(
    year: int,
    *,
    regular: tuple[int, int] = (1189, 1189),
    playoffs: tuple[int, int] = (71, 71),
    unresolved: int = 0,
    possessions: int = 225_687,
    invariants_failed: int | None = 0,
    hard_failures: list[str] | None = None,
) -> M1Result:
    def cov(season_type: str, expected: int, accepted: int) -> dict[str, object]:
        return {
            "season": f"{year}-{(year + 1) % 100:02d}",
            "season_type": season_type,
            "expected": expected,
            "accepted": accepted,
            "quarantined": expected - accepted,
            "coverage": accepted / expected if expected else float("nan"),
            "floor": sq.GAME_COVERAGE_FLOOR,
            "meets_floor": expected > 0 and accepted / expected >= sq.GAME_COVERAGE_FLOOR,
        }

    share = unresolved / possessions if possessions else float("nan")
    return M1Result(
        year=year,
        coverage=[cov("regular", *regular), cov("playoffs", *playoffs)],
        strata=[],
        unresolved=[
            {
                "season": f"{year}-{(year + 1) % 100:02d}",
                "season_type": "season",
                "possessions": possessions,
                "accepted": possessions - unresolved,
                "excluded": 0,
                "unresolved": unresolved,
                "unresolved_share": share,
                "limit": sq.UNRESOLVED_SEASON_LIMIT,
                "above_limit": share > sq.UNRESOLVED_SEASON_LIMIT,
            }
        ],
        invariants_failed=invariants_failed,
        original_failures=[],
        hard_failures=hard_failures or [],
        warnings=[],
    )


def test_2001_02_shape_is_bronze_eligible_but_not_gold() -> None:
    # 2001-02 two-rules build: 1152/1189 regular, 63/71 playoffs, 447/225687 unresolved.
    m1 = make_m1(
        2001,
        regular=(1189, 1152),
        playoffs=(71, 63),
        unresolved=447,
        hard_failures=["2001-02 regular: game coverage 96.9% below 97%"],
    )
    result = classify_bronze(m1)
    assert result.status == "bronze_eligible"
    assert result.eligible
    assert result.gold_revised_status == "fails_hard_limit"


def test_coverage_floor_is_per_type_not_pooled() -> None:
    # Exactly 85% regular passes; playoffs at 84.9% fails alone.
    exactly = classify_bronze(make_m1(1996, regular=(200, 170), playoffs=(100, 85)))
    assert exactly.status == "bronze_eligible"
    pooled = classify_bronze(make_m1(1996, regular=(200, 200), playoffs=(100, 84)))
    assert pooled.status == "bronze_ineligible"
    assert any("playoffs" in f for f in pooled.failures)


def test_unresolved_limit_boundary() -> None:
    at = classify_bronze(make_m1(2000, unresolved=1000, possessions=200_000))  # exactly 0.5%
    assert at.status == "bronze_eligible"
    over = classify_bronze(make_m1(2000, unresolved=1001, possessions=200_000))
    assert over.status == "bronze_ineligible"
    assert any("unresolved" in f for f in over.failures)


def test_hard_checks_gate_is_never_waived() -> None:
    assert classify_bronze(make_m1(1998, invariants_failed=None)).status == "bronze_unverified"
    failed = classify_bronze(make_m1(1998, invariants_failed=1))
    assert failed.status == "bronze_ineligible"
    with pytest.raises(ValueError, match="not bronze-eligible"):
        require_bronze(failed)


def test_year_gate_and_boundaries() -> None:
    assert classify_bronze(make_m1(1995)).status == "not_bronze_year"
    assert classify_bronze(make_m1(2003)).status == "not_bronze_year"
    assert classify_bronze(make_m1(1996)).status == "bronze_eligible"
    assert classify_bronze(make_m1(2002)).status == "bronze_eligible"
    assert BRONZE_START_YEARS == (1996, 1997, 1998, 1999, 2000, 2001, 2002)


def test_zero_expected_games_is_ineligible() -> None:
    result = classify_bronze(make_m1(1999, playoffs=(0, 0)))
    assert result.status == "bronze_ineligible"


def test_bronze_years_are_disjoint_from_gold_pins() -> None:
    from bil.models.rapm.multiseason import SEASON_PINS

    assert set(BRONZE_START_YEARS).isdisjoint(SEASON_PINS)


def test_explicit_none_and_negative_invariants_fail_closed() -> None:
    m1 = make_m1(1997)
    m1.coverage[0]["coverage"] = None  # type: ignore[typeddict-item]
    assert classify_bronze(m1).status == "bronze_ineligible"
    m1 = make_m1(1997, invariants_failed=-1)
    assert classify_bronze(m1).status == "bronze_ineligible"
    m1 = make_m1(1997)
    m1.unresolved[0]["unresolved_share"] = None  # type: ignore[typeddict-item]
    assert classify_bronze(m1).status == "bronze_ineligible"
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        classify_bronze(make_m1(1997), coverage_floor=1.5)


def test_duplicate_coverage_rows_keep_worst() -> None:
    m1 = make_m1(1998, regular=(200, 200))
    low = dict(m1.coverage[0])
    low["accepted"] = 100
    low["coverage"] = 0.5
    m1.coverage.append(low)
    result = classify_bronze(m1)
    assert result.status == "bronze_ineligible"


def test_bronze_requires_run_checks(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="requires --run-checks"):
        sq.run([], tmp_path / "out", bronze=True, run_checks=False)
    assert not (tmp_path / "out").exists()


# --- Era-1 mask router / masked head / identity gates (#629) ---------------------
# The tests below append to the bronze-tier file above (same contract surface);
# the bronze tests are unchanged.

from bil.data.historical_box_era1 import FIRST_RECORDED  # noqa: E402
from bil.models import historical_tier as ht  # noqa: E402


def _synthetic_features(
    n: int = 240, seed: int = 7
) -> tuple[list[dict[str, float]], object, object]:
    import numpy as np

    rng = np.random.default_rng(seed)
    codes = ht.FEATURE_UNIVERSE
    matrix = {code: rng.normal(0.0, 1.0, n) for code in codes}
    # Keep shooting fractions in a sane range; the router does not care.
    for code in ("fg_pct", "fg2_pct", "fg3_pct", "ft_pct", "fg3_share"):
        matrix[code] = rng.uniform(0.2, 0.8, n)
    rows = [{code: float(matrix[code][i]) for code in codes} for i in range(n)]
    offense = 1.5 * matrix["fga_per_36"] + 2.0 * matrix["ast_per_36"] + rng.normal(0, 0.3, n)
    defense = 1.2 * matrix["stl_per_36"] + 0.8 * matrix["dreb_per_36"] + rng.normal(0, 0.3, n)
    return rows, offense, defense


def _fit_model(
    mask: frozenset[str], rows: list[dict[str, float]], offense: object, defense: object
) -> ht.Era1MaskedModel:
    import numpy as np

    weights = np.full(len(rows), 0.5)
    return ht.Era1MaskedModel.fit(
        rows,
        np.asarray(offense, dtype=np.float64),
        np.asarray(defense, dtype=np.float64),
        weights,
        weights,
        available_mask=mask,
    )


def test_router_mask_boundaries_follow_canonicalizer_null_map() -> None:
    assert FIRST_RECORDED["reb"] == 1950
    assert FIRST_RECORDED["minutes"] == 1951
    assert ht.mask_from_season(1946) == frozenset()
    assert ht.mask_from_season(1950) == frozenset({"reb"})
    assert ht.mask_from_season(1951) == frozenset({"minutes", "reb"})
    assert ht.mask_from_season(1972) == ht.mask_from_season(1951)
    mask_1973 = ht.mask_from_season(1973)
    assert {"oreb", "dreb", "stl", "blk"} <= mask_1973
    assert "tov" not in mask_1973 and "fg3a" not in mask_1973
    assert "tov" in ht.mask_from_season(1977) and "fg3a" not in ht.mask_from_season(1977)
    assert "fg3a" in ht.mask_from_season(1979)
    assert ht.mask_class_for_season(1946) == "1946_pre_minutes_no_reb"
    assert ht.mask_class_for_season(1950) == "1950_total_reb_pre_minutes"
    assert ht.mask_class_for_season(1960) == "1951_minutes_total_reb"
    assert ht.mask_class_for_season(1975) == "1973_split_reb_no_tov_no_3pa"
    assert ht.mask_class_for_season(1978) == "1977_tov_no_3pa"
    assert ht.mask_class_for_season(1990) == "1979_full"


def test_router_precedence_per_sub_era() -> None:
    cases = {
        1946: ("per_game_count_offense", "per_game_count_defense"),
        1950: ("per_game_count_offense", "per_game_count_defense_with_reb"),
        1960: ("totalreb_per36_offense", "totalreb_per36_defense"),
        1975: ("pre_tov_per36_offense", "full_per36_defense"),
        1978: ("no3pa_per36_offense", "full_per36_defense"),
        1990: ("full_per36_offense", "full_per36_defense"),
    }
    for season, (offense_head, defense_head) in cases.items():
        heads = ht.select_heads(ht.mask_from_season(season))
        assert heads["offense"].head_id == offense_head, season
        assert heads["defense"].head_id == defense_head, season
        mask = ht.mask_from_season(season)
        assert heads["offense"].required_mask <= mask
        assert heads["defense"].required_mask <= mask
        # Most-specific-first: no earlier head in the ladder also fits.
        for side in ("offense", "defense"):
            ladder = ht.SIDE_HEADS[side]
            chosen = ladder.index(heads[side])
            assert all(spec.required_mask - mask for spec in ladder[:chosen])


def test_module_source_bans_mean_filling_path() -> None:
    source = Path(ht.__file__).read_text(encoding="utf-8")
    assert "LinearPrior" not in source
    assert "bil.models.spm" not in source
    assert "from bil.models import spm" not in source
    assert "import duckdb" not in source.split("def summarize_count_rows")[0]


def test_masked_feature_absent_excluded_prediction_finite_flagged_by_head() -> None:
    rows, offense, defense = _synthetic_features()
    full = _fit_model(ht.SUBERA_MASKS["1979_full"], rows, offense, defense)
    masked = _fit_model(ht.SUBERA_MASKS["1946_pre_minutes_no_reb"], rows, offense, defense)
    assert "stl_per_36" not in masked.heads["defense"].feature_codes
    assert "tov_per_36" not in masked.heads["offense"].feature_codes
    assert not (
        set(masked.heads["offense"].feature_codes) & {"tov_per_36", "oreb_per_36", "fg3_pct"}
    )
    assert "tov_per_36" in full.heads["offense"].feature_codes
    pred = masked.predict_one(rows[0])
    assert pred.offense_head_id == "per_game_count_offense"
    assert pred.mask_class == "1946_pre_minutes_no_reb"
    assert pred.training_label == ht.TRAINING_LABEL_SIMULATION
    assert pred.offense == pred.offense and pred.defense == pred.defense  # finite, not NaN
    assert abs(pred.offense) != float("inf") and abs(pred.defense) != float("inf")


def test_missing_required_feature_routes_down_ladder_not_intercept_or_filled() -> None:
    rows, offense, defense = _synthetic_features()
    model = _fit_model(ht.SUBERA_MASKS["1979_full"], rows, offense, defense)
    broken = dict(rows[0])
    broken["ast_per_36"] = None  # type: ignore[assignment]
    pred = model.predict_one(broken)
    # Every per-36 offense head needs ast_per_36; the per-game-count head
    # (ast_per_game present) is the most specific complete head -- scored by
    # that head, never filled and never an intercept while a complete head exists.
    assert pred.offense_head_id == "per_game_count_offense"
    assert not pred.offense_intercept_fallback
    assert pred.offense_missing_features == ("ast_per_36",)
    assert not pred.defense_intercept_fallback
    # All inputs missing on both sides -> both intercept-only heads, flagged.
    empty = {code: None for code in ht.FEATURE_UNIVERSE}
    pred_empty = model.predict_one(empty)  # type: ignore[arg-type]
    assert pred_empty.offense_intercept_fallback and pred_empty.defense_intercept_fallback
    assert pred_empty.offense_head_id == "intercept_only_offense"
    assert pred_empty.defense_head_id == "intercept_only_defense"
    assert pred_empty.offense == model.ladder["offense"][-1].intercept
    assert pred_empty.defense == model.ladder["defense"][-1].intercept


def test_zero_3pa_row_routes_to_no3pa_head_not_intercept() -> None:
    rows, offense, defense = _synthetic_features()
    # Ten training rows with undefined fg3_pct (zero recorded 3PA): excluded
    # from the full head only, counted per head, present for no3pa training.
    train_rows = [dict(row) for row in rows]  # type: ignore[arg-type]
    for row in train_rows[:10]:
        row["fg3_pct"] = None  # type: ignore[assignment]
    model = _fit_model(ht.SUBERA_MASKS["1979_full"], train_rows, offense, defense)  # type: ignore[arg-type]
    ladder = {head.head_id: head for head in model.ladder["offense"]}
    assert ladder["full_per36_offense"].n_excluded_train == 10
    assert ladder["no3pa_per36_offense"].n_excluded_train == 0

    row = dict(rows[0])
    row["fg3_pct"] = None  # type: ignore[assignment]
    pred = model.predict_one(row)  # type: ignore[arg-type]
    assert pred.offense_head_id == "no3pa_per36_offense"
    assert not pred.offense_intercept_fallback
    assert pred.offense_missing_features == ("fg3_pct",)
    assert pred.offense == ht.predict_side(ladder["no3pa_per36_offense"], row).value
    assert pred.offense == pred.offense and abs(pred.offense) != float("inf")


def test_router_refuses_to_borrow_a_fuller_head_for_a_thinner_mask() -> None:
    rows, offense, defense = _synthetic_features()
    model = _fit_model(ht.SUBERA_MASKS["1979_full"], rows, offense, defense)
    with pytest.raises(ValueError, match="train the fallback head"):
        model.predict_one(rows[0], available_mask=ht.SUBERA_MASKS["1951_minutes_total_reb"])


def test_pre_minutes_aggregation_never_fabricates_per36() -> None:
    rows = [
        {
            "season_start_year": 1948,
            "person_id": 99,
            "minutes": None,
            "fgm": 4,
            "fga": 10,
            "fg3m": None,
            "fg3a": None,
            "ftm": 2,
            "fta": 2,
            "oreb": None,
            "dreb": None,
            "reb": None,
            "ast": 3,
            "tov": None,
            "stl": None,
            "blk": None,
            "pf": 2,
            "pts": 10,
            "games_started": None,
        },
        {
            "season_start_year": 1948,
            "person_id": 99,
            "minutes": None,
            "fgm": 6,
            "fga": 12,
            "fg3m": None,
            "fg3a": None,
            "ftm": 0,
            "fta": 1,
            "oreb": None,
            "dreb": None,
            "reb": None,
            "ast": 1,
            "tov": None,
            "stl": None,
            "blk": None,
            "pf": 4,
            "pts": 12,
            "games_started": None,
        },
    ]
    (player,) = ht.aggregate_player_seasons(rows, available_mask=ht.mask_from_season(1948))
    assert player.appearances == 2
    assert player.minutes_total is None
    assert player.features["pts_per_game"] == 11.0
    assert player.features["fg2_pct"] == 10 / 22  # pre-3PT degradation
    assert player.features["fg3_pct"] is None
    for code in ht.PER36_FIELD_BY_CODE:
        assert player.features[code] is None, code
    assert player.features["reb_per_game"] is None  # pre-1950: no rebound at all


def test_total_reb_path_1951_72_never_splits_the_total() -> None:
    rows = [
        {
            "season_start_year": 1960,
            "person_id": 7,
            "minutes": 30.0,
            "fgm": 5,
            "fga": 12,
            "fg3m": None,
            "fg3a": None,
            "ftm": 2,
            "fta": 3,
            "oreb": None,
            "dreb": None,
            "reb": 9,
            "ast": 2,
            "tov": None,
            "stl": None,
            "blk": None,
            "pf": 3,
            "pts": 12,
        }
    ]
    (player,) = ht.aggregate_player_seasons(rows, available_mask=ht.mask_from_season(1960))
    assert player.features["reb_per_36"] == 9 * 36 / 30
    assert player.features["oreb_per_36"] is None
    assert player.features["dreb_per_36"] is None
    assert player.features["stl_per_36"] is None
    heads = ht.select_heads(ht.mask_from_season(1960))
    assert heads["defense"].head_id == "totalreb_per36_defense"
    assert "reb_per_36" in heads["defense"].features


def test_canonicalizer_rows_flow_through_router() -> None:
    from bil.data.historical_box_era1 import canonicalize_league_game_log

    headers = [
        "PLAYER_ID",
        "PLAYER_NAME",
        "TEAM_ID",
        "TEAM_NAME",
        "GAME_ID",
        "GAME_DATE",
        "MATCHUP",
        "WL",
        "MIN",
        "FGM",
        "FGA",
        "FG3M",
        "FG3A",
        "FTM",
        "FTA",
        "OREB",
        "DREB",
        "REB",
        "AST",
        "TOV",
        "STL",
        "BLK",
        "PF",
        "PTS",
        "PLUS_MINUS",
        "GS",
        "SEASON_YEAR",
    ]
    row = [
        123,
        "Example",
        1610612738,
        "BOS",
        "0024600001",
        "1946-11-01",
        "BOS vs. NYK",
        "W",
        "0",
        3,
        9,
        0,
        0,
        1,
        2,
        0,
        0,
        5,
        2,
        0,
        0,
        0,
        3,
        7,
        "0",
        "0",
        "1946-47",
    ]
    payload = {"resultSets": [{"name": "LeagueGameLog", "headers": headers, "rowSet": [row]}]}
    canonical = canonicalize_league_game_log(payload, grain="P", season_start_year=1946)
    (player,) = ht.aggregate_player_seasons(canonical, available_mask=ht.mask_from_season(1946))
    assert player.person_id == 123
    assert player.features["minutes"] if "minutes" in player.features else True
    assert player.features["pts_per_game"] == 7.0
    assert player.features["fga_per_36"] is None


def test_mask_band_widening_monotone_in_mask_strictness_synthetic() -> None:
    import numpy as np

    rng = np.random.default_rng(535)
    seasons = np.repeat(np.arange(2018, 2023), 80).astype(np.int64)
    exposure = rng.uniform(1000, 4000, len(seasons))
    pooled: list[float] = []
    order = [
        "1979_full",
        "1977_tov_no_3pa",
        "1973_split_reb_no_tov_no_3pa",
        "1951_minutes_total_reb",
        "1950_total_reb_pre_minutes",
        "1946_pre_minutes_no_reb",
    ]
    for i, mask_class in enumerate(order):
        diff = rng.normal(0.0, 0.5 + 0.4 * i, len(seasons))
        band = ht.mask_band_table(diff, exposure, seasons, side="offense", mask_class=mask_class)
        pooled.append(float(band["rmse_pooled"]))
        assert band["coverage_pm196_loso"] is not None
        assert 0.80 <= float(band["coverage_pm196_loso"]) <= 0.99
    assert pooled == sorted(pooled)
    assert ht.mask_class_for_mask(frozenset()) == "1946_pre_minutes_no_reb"


def test_mask_band_widening_via_router_predict_path() -> None:
    """Real-path widening: LOSO bridge through fit/predict, not band-by-construction.

    Labels are generated from per-36 features, so the full head scored through
    the router must beat the pre-minutes per-game-count head on the same rows,
    and its bands must be narrower. (The synthetic band test above only
    exercises ``mask_band_table`` in isolation.)
    """
    import numpy as np

    rows, offense, defense = _synthetic_features(n=400, seed=11)
    seasons = np.repeat(np.arange(2018, 2022), 100).astype(np.int64)
    pergame_codes = {
        code
        for side in ("offense", "defense")
        for spec in ht.SIDE_HEADS[side]  # type: ignore[arg-type]
        if spec.basis == "per_game_count"
        for code in spec.features
    }
    masked_rows = [
        {code: (row[code] if code in pergame_codes else None) for code in ht.FEATURE_UNIVERSE}
        for row in rows
    ]
    result = ht.run_box_withholding_bridge(
        features_by_mask={"1979_full": rows, "1946_pre_minutes_no_reb": masked_rows},
        label_offense=np.asarray(offense, dtype=np.float64),
        label_defense=np.asarray(defense, dtype=np.float64),
        weight_offense=np.full(len(rows), 0.5),
        weight_defense=np.full(len(rows), 0.5),
        exposure_possessions=np.linspace(1000.0, 4000.0, len(rows)),
        exposure_appearances=np.full(len(rows), 40.0),
        seasons=seasons,
        players=np.arange(len(rows), dtype=np.int64),
        bootstrap_draws=200,
    )
    masked = result["masks"]["1946_pre_minutes_no_reb"]
    for side in ("offense", "defense"):
        cell = masked["sides"][side]
        assert float(cell["rmse"]) > float(cell["rmse_reference"])
        assert float(cell["band_ratio_vs_reference"]) > 1.5
        loso = cell["band"]["coverage_pm196_loso"]
        assert loso is not None and 0.80 <= float(loso) <= 0.99
    assert masked["routed_head_predictions"]["offense"] == {"per_game_count_offense": len(rows)}
    assert masked["intercept_fallback_predictions"] == {"offense": 0, "defense": 0}


def test_identity_gates_pass_and_aba_canaries_untested_without_aba_rows() -> None:
    report = ht.validate_identity_gates(
        player_dim_rows=[{"person_id": 600012, "status": "active"}, {"person_id": 42}],
        source_player_xwalk_rows=[
            {
                "source_key": "nba:42",
                "league": "NBA",
                "season_window": "1990-2000",
                "person_id": 42,
                "player_name": "Example NBA",
            },
        ],
        team_season_dim_rows=[
            {
                "season_start_year": 1950,
                "source_team_id": 1610612740,
                "franchise_team_id": 1610612766,
            },
            {
                "season_start_year": 1950,
                "source_team_id": 1610612738,
                "franchise_team_id": 1610612738,
            },
        ],
        game_xwalk_rows=[{"source_game_key": "espn:1", "nba_game_id": "0025000001"}],
    )
    assert report["overall_ok"]
    assert report["gates"]["A_player_dim"]["status"] == "pass"
    assert report["canaries"]["mikan_600012"]["status"] == "present"
    assert report["canaries"]["erving"]["status"] == "untested"
    assert "no ABA" in report["canaries"]["erving"]["reason"]
    assert report["canaries"]["barry"]["status"] == "untested"
    assert all(gate["passed"] for gate in report["gates"].values())


def test_identity_gates_no_artifacts_not_passed_and_canaries_present() -> None:
    report = ht.validate_identity_gates()
    assert not report["overall_ok"]
    assert set(report["gates"]) == {
        "A_player_dim",
        "B_source_player_xwalk",
        "C_team_season_dim",
        "D_game_xwalk",
    }
    for gate in report["gates"].values():
        assert gate["status"] == "not_provided"
        assert gate["passed"] is False
    # Canaries are always emitted, even with no xwalk rows supplied at all.
    for canary in ("erving", "barry", "mikan_600012"):
        assert report["canaries"][canary]["status"] == "untested"


def test_charlotte_gate_fails_when_2740_row_absent() -> None:
    report = ht.validate_identity_gates(
        team_season_dim_rows=[
            {
                "season_start_year": 1950,
                "source_team_id": 1610612738,
                "franchise_team_id": 1610612738,
            },
        ]
    )
    gate_c = report["gates"]["C_team_season_dim"]
    assert gate_c["status"] == "fail"
    assert gate_c["passed"] is False
    assert any("Charlotte" in f and "missing" in f for f in gate_c["failures"])
    assert not report["overall_ok"]


def test_game_xwalk_source_key_zero_is_a_real_key() -> None:
    single = ht.validate_identity_gates(game_xwalk_rows=[{"source_game_key": 0}])
    assert single["gates"]["D_game_xwalk"]["status"] == "pass"
    assert single["gates"]["D_game_xwalk"]["passed"] is True

    duplicate = ht.validate_identity_gates(
        game_xwalk_rows=[{"source_game_key": 0}, {"source_game_id": 0}]
    )
    gate_d = duplicate["gates"]["D_game_xwalk"]
    assert gate_d["status"] == "fail"
    assert any("duplicate" in f for f in gate_d["failures"])


def test_identity_gate_failures() -> None:
    duplicate = ht.validate_identity_gates(
        player_dim_rows=[{"person_id": 1}, {"person_id": 1}, {"person_id": None}]
    )
    assert duplicate["gates"]["A_player_dim"]["status"] == "fail"
    assert not duplicate["overall_ok"]

    conflict = ht.validate_identity_gates(
        source_player_xwalk_rows=[
            {"source_key": "x", "league": "NBA", "season_window": "2000", "person_id": 1},
            {"source_key": "x", "league": "NBA", "season_window": "2000", "person_id": 2},
        ]
    )
    assert conflict["gates"]["B_source_player_xwalk"]["status"] == "fail"

    charlotte_wrong = ht.validate_identity_gates(
        team_season_dim_rows=[
            {
                "season_start_year": 1993,
                "source_team_id": 1610612740,
                "franchise_team_id": 1610612740,
            },
        ]
    )
    assert charlotte_wrong["gates"]["C_team_season_dim"]["status"] == "fail"
    assert any("Charlotte" in f for f in charlotte_wrong["gates"]["C_team_season_dim"]["failures"])

    unmapped = ht.validate_identity_gates(
        canonical_rows=[
            {
                "grain": "player",
                "person_id": 5,
                "team_mapping_state": "mapped",
                "franchise_team_id": None,
            }
        ]
    )
    assert unmapped["canonical_row_failures"]
    assert not unmapped["overall_ok"]  # unsupplied gates are not_provided


def test_import_is_filesystem_free_without_duckdb() -> None:
    import subprocess
    import sys

    code = (
        "import sys; sys.modules['duckdb'] = None; "
        "from bil.models.historical_tier import mask_from_season; "
        "print(sorted(mask_from_season(1960)))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "minutes" in result.stdout and "reb" in result.stdout
