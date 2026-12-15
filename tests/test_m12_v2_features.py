"""Issue #682: M12 v2 prior features -- leakage, age gate, rookie columns."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from bil.data.draft_history import DraftRecord
from bil.data.player_identity import AgeRecord
from bil.features.box import Appearance
from bil.models.m12_skills import CHANNELS, PlayerGame, SkillsConfig
from bil.models.m12_skills_v2 import PastOnlySkillProvider, fit_params_past_only
from bil.models.m12_v2_features import (
    AGE_GATE_MIN_PRIOR_APPEARANCES,
    CHANNEL_FALLBACK_COLUMNS,
    CHANNEL_RATE_COLUMNS,
    V2_COLUMNS,
    V2_INDEX,
    CombineRecord,
    V2FeatureProvider,
    build_prior_examples_v2,
    v2_skills_config,
)

CHANNEL_NAMES = tuple(c.name for c in CHANNELS)
ORIGIN = date(2020, 10, 20)  # season 2020


def _gid(season: int, seq: int) -> str:
    return f"002{season % 100:02d}{seq:04d}"


def _game(
    season: int,
    seq: int,
    player: str,
    day: date,
    *,
    fg3m: int = 1,
    observed: date | None = None,
) -> PlayerGame:
    appearance = Appearance(
        game_id=_gid(season, seq),
        player_id=player,
        team_id="A",
        opp_team_id="OPP",
        season_type="regular",
        game_date=day,
        minutes_ms=30 * 60_000,
        fgm=3 + fg3m,
        fga=10,
        fg3m=fg3m,
        fg3a=4,
        ftm=2,
        fta=2,
        pts=2 * (3 + fg3m) + fg3m + 2,
        oreb=1,
        dreb=4,
        ast=3,
        tov=1,
        stl=1,
        blk=0,
        pf=2,
    )
    return PlayerGame(appearance, None, observed)


def _history(player: str, season: int, count: int) -> list[PlayerGame]:
    start = date(season, 10, 22)
    return [_game(season, i + 1, player, start + timedelta(days=7 * i)) for i in range(count)]


def _age(player: int, born: date, *, known_at: datetime | None = None) -> AgeRecord:
    return AgeRecord(
        player_id=player,
        status="verified",
        birth_date=born,
        known_at=known_at or datetime(2026, 11, 29, tzinfo=timezone.utc),
        seasons=(2019, 2020),
        source_sha256=("a" * 64,),
    )


def _draft(
    player: str, *, pick: int = 5, year: int = 2019, known: date = date(2019, 7, 1)
) -> DraftRecord:
    return DraftRecord(
        player_id=player,
        player_name="Synthetic",
        draft_year=year,
        overall_pick=pick,
        round_number=1 if pick <= 30 else 2,
        round_pick=pick if pick <= 30 else pick - 30,
        known_as_of=known,
    )


def _provider(rows, **kwargs):  # type: ignore[no-untyped-def]
    kwargs.setdefault("config", SkillsConfig(history_start_season=2003, fit_seasons=(2019,)))
    return V2FeatureProvider(rows, **kwargs)


def _col(feats, name: str) -> float:  # type: ignore[no-untyped-def]
    return feats.values[V2_INDEX[name]]


def test_columns_fixed_finite_and_rate_positions() -> None:
    assert len(V2_COLUMNS) == 54
    assert len(set(V2_COLUMNS)) == 54
    assert V2_COLUMNS[:17] == CHANNEL_RATE_COLUMNS == CHANNEL_NAMES
    assert V2_COLUMNS[17:34] == CHANNEL_FALLBACK_COLUMNS
    assert V2_COLUMNS[-2:] == ("tracking_present", "hustle_present")
    provider = _provider(_history("1", 2019, 3))
    feats = provider.features("1", ORIGIN)
    assert len(feats.values) == 54
    assert all(math.isfinite(v) for v in feats.values)
    # Rate lookup by name agrees with the wrapped skill rates (or league fill).
    idx = CHANNEL_NAMES.index("ft_pct")
    assert feats.values[idx] == feats.skill.rates[idx]
    assert feats.values[17 + idx] == (1.0 if feats.skill.fallbacks[idx] else 0.0)
    rookie = provider.features("999", ORIGIN)
    assert rookie.prior_appearances == 0
    assert all(math.isfinite(v) for v in rookie.values)


def test_box_mutations_on_or_after_origin_never_change_features() -> None:
    rows = _history("1", 2019, 12)
    base = _provider(rows).features("1", ORIGIN).values
    mutated = rows + [
        _game(2020, 50, "1", ORIGIN, fg3m=4),  # same-day game
        _game(2020, 51, "1", ORIGIN + timedelta(days=3), fg3m=4),
        _game(2019, 60, "1", date(2019, 12, 30), fg3m=4, observed=date(2020, 10, 20)),
    ]
    assert _provider(mutated).features("1", ORIGIN).values == base


def test_draft_known_date_gate_and_future_mutation_inert() -> None:
    rows = _history("1", 2019, 12)
    on_origin = _draft("1", known=ORIGIN)
    feats = _provider(rows, draft_records={"1": on_origin}).features("1", ORIGIN)
    assert _col(feats, "drafted") == 0.0
    assert _col(feats, "log_pick") == 0.0
    before = _draft("1", pick=45, year=2019, known=date(2019, 7, 1))
    feats = _provider(rows, draft_records={"1": before}).features("1", ORIGIN)
    assert _col(feats, "drafted") == 1.0
    assert _col(feats, "log_pick") == pytest.approx(math.log1p(45))
    assert _col(feats, "second_round") == 1.0
    assert _col(feats, "years_since_draft") == 1.0  # season 2020 - 2019
    # A future draft row (and its pick) cannot move an earlier origin.
    future = _draft("1", pick=1, year=2021, known=date(2021, 7, 1))
    assert _provider(rows, draft_records={"1": future}).features("1", ORIGIN).values != feats.values
    no_draft = _provider(rows).features("1", ORIGIN)
    future_feats = _provider(rows, draft_records={"1": future}).features("1", ORIGIN)
    assert future_feats.values == no_draft.values
    # Undrafted (absent) encodes all-zero; years capped at 10.
    old = _draft("1", pick=60, year=2010, known=date(2010, 7, 1))
    capped = _provider(rows, draft_records={"1": old}).features("1", date(2025, 1, 15))
    assert _col(capped, "years_since_draft") == 10.0


def test_combine_known_gate_league_mean_and_future_mutation_inert() -> None:
    rows = _history("1", 2019, 12) + _history("2", 2019, 12)
    combine = {
        "1": CombineRecord("1", 78.0, 84.0, date(2019, 6, 1)),
        "2": CombineRecord("2", 80.0, 82.0, date(2019, 6, 1)),
    }
    feats = _provider(rows, combine_records=combine).features("1", ORIGIN)
    assert _col(feats, "combine_present") == 1.0
    assert _col(feats, "height_minus_league_mean") == pytest.approx(78.0 - 79.0)
    assert _col(feats, "wingspan_minus_height") == pytest.approx(6.0)
    on_origin = {"1": CombineRecord("1", 78.0, 84.0, ORIGIN)}
    absent = _provider(rows, combine_records=on_origin).features("1", ORIGIN)
    assert _col(absent, "combine_present") == 0.0
    future = dict(combine)
    future["3"] = CombineRecord("3", 120.0, 120.0, date(2021, 6, 1))
    assert _provider(rows, combine_records=future).features("1", ORIGIN).values == feats.values


def test_tracking_lagged_season_only_and_derived_columns() -> None:
    rows = _history("1", 2019, 12)
    good = {
        "usage_share": 0.28,
        "touches_36": 90.0,
        "drives_36": 12.0,
        "contests_36": 8.0,
        "deflections_36": 3.0,
        "boxouts_36": 2.0,
        "rim_fg_pct": 0.60,
        "pullup_fga_36": 3.0,
        "catch_fga_36": 5.0,
        "source_season": 2019,
        "target_season": 2020,
    }
    other = dict(good, player_id=2, rim_fg_pct=0.50)
    tracking = {2020: {"1": good, "2": other}}
    feats = _provider(rows, tracking_by_season=tracking).features("1", ORIGIN)
    assert _col(feats, "tracking_present") == 1.0
    assert _col(feats, "hustle_present") == 1.0  # trio populated in this file
    assert _col(feats, "usage_share") == pytest.approx(0.28)
    assert _col(feats, "rim_def_fg_pct_diff") == pytest.approx(0.60 - 0.55)
    assert _col(feats, "pullup_share") == pytest.approx(3.0 / 8.0)
    # Mutating the NEXT season's tracking file cannot change this origin.
    future = {
        2020: {"1": good, "2": other},
        2021: {"1": dict(good, usage_share=0.99, source_season=2020, target_season=2021)},
    }
    assert _provider(rows, tracking_by_season=future).features("1", ORIGIN).values == feats.values
    # Source/target mismatch rows are dropped, never read.
    bad = {2020: {"1": dict(good, source_season=2020, target_season=2020)}}
    provider = _provider(rows, tracking_by_season=bad)
    assert provider.tracking_dropped_rows == 1
    assert _col(provider.features("1", ORIGIN), "tracking_present") == 0.0
    # Missing metric inside a present row stays 0 with presence flagged.
    partial = _provider(rows, tracking_by_season={2020: {"1": dict(good, contests_36=None)}})
    partial_feats = partial.features("1", ORIGIN)
    assert _col(partial_feats, "tracking_present") == 1.0
    assert _col(partial_feats, "contests_36") == 0.0
    # Sole row has no contests value anywhere in the file: trio unpopulated.
    assert _col(partial_feats, "hustle_present") == 0.0


def _tracking_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "usage_share": 0.28,
        "contests_36": 8.0,
        "deflections_36": 3.0,
        "boxouts_36": 2.0,
        "rim_fg_pct": 0.60,
        "source_season": 2019,
        "target_season": 2020,
    }
    row.update(overrides)
    return row


def test_tracking_provenance_missing_fails_closed() -> None:
    # Review #682-r1 B1: None/absent provenance must drop, never admit.
    rows = _history("1", 2019, 12)
    variants = [
        _tracking_row(source_season=None),
        _tracking_row(target_season=None),
        _tracking_row(source_season=None, target_season=None),
        {k: v for k, v in _tracking_row().items() if k not in ("source_season", "target_season")},
        {k: v for k, v in _tracking_row().items() if k != "source_season"},
        _tracking_row(source_season="not-a-season"),
    ]
    for variant in variants:
        provider = _provider(rows, tracking_by_season={2020: {"1": variant}})
        feats = provider.features("1", ORIGIN)
        assert provider.tracking_dropped_rows == 1
        assert _col(feats, "tracking_present") == 0.0
        assert _col(feats, "hustle_present") == 0.0
        assert _col(feats, "usage_share") == 0.0
    # A dropped bad row must not contaminate the season rim league mean.
    good = _tracking_row(rim_fg_pct=0.60)
    bad = _tracking_row(source_season=None, rim_fg_pct=0.0, usage_share=0.99)
    provider = _provider(rows, tracking_by_season={2020: {"1": good, "2": bad}})
    feats = provider.features("1", ORIGIN)
    assert provider.tracking_dropped_rows == 1
    assert _col(feats, "rim_def_fg_pct_diff") == pytest.approx(0.0)  # mean over kept rows only


def test_tracking_loader_provenance_fails_closed(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import duckdb

    from bil.models.m12_v2_features import load_tracking_by_season

    good_path = tmp_path / "lagged_2020.parquet"
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE t (player_id BIGINT, usage_share DOUBLE, "
            "source_season BIGINT, target_season BIGINT)"
        )
        connection.execute(
            "INSERT INTO t VALUES (1, 0.28, 2019, 2020), (2, 0.99, NULL, 2020), (3, 0.5, 2019, NULL)"
        )
        connection.execute(f"COPY t TO '{good_path}' (FORMAT PARQUET)")
    no_prov_path = tmp_path / "lagged_2021.parquet"
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE u (player_id BIGINT, usage_share DOUBLE)")
        connection.execute("INSERT INTO u VALUES (1, 0.99)")
        connection.execute(f"COPY u TO '{no_prov_path}' (FORMAT PARQUET)")
    out, info = load_tracking_by_season(tmp_path, [2020, 2021])
    assert set(out[2020]) == {"1"}
    assert info["seasons"]["2020"]["dropped"] == 2
    assert out[2021] == {}
    assert info["seasons"]["2021"]["kept"] == 0
    assert info["seasons"]["2021"]["dropped"] == 1


def test_hustle_present_structural_missing() -> None:
    rows = _history("1", 2019, 12)
    # boxouts structurally zero across the whole file: trio not populated.
    zero_box = {
        "1": _tracking_row(boxouts_36=0.0),
        "2": _tracking_row(boxouts_36=None),
    }
    feats = _provider(rows, tracking_by_season={2020: zero_box}).features("1", ORIGIN)
    assert _col(feats, "tracking_present") == 1.0
    assert _col(feats, "hustle_present") == 0.0
    assert _col(feats, "contests_36") == pytest.approx(8.0)  # real channel data kept
    assert _col(feats, "boxouts_36") == 0.0
    # One populated boxouts value in the file populates the trio.
    populated = {"1": _tracking_row(boxouts_36=0.0), "2": _tracking_row(boxouts_36=2.0)}
    feats = _provider(rows, tracking_by_season={2020: populated}).features("1", ORIGIN)
    assert _col(feats, "hustle_present") == 1.0
    # No kept row for the player: both indicators 0.
    feats = _provider(rows, tracking_by_season={2020: populated}).features("999", ORIGIN)
    assert _col(feats, "tracking_present") == 0.0
    assert _col(feats, "hustle_present") == 0.0


def test_age_gate_below_at_and_without_birthdate() -> None:
    born = date(1992, 6, 15)
    ages = {1: _age(1, born), 2: _age(2, born)}
    below = _provider(_history("1", 2019, AGE_GATE_MIN_PRIOR_APPEARANCES - 1), ages=ages)
    feats = below.features("1", ORIGIN)
    prior = feats.prior_appearances
    assert prior == AGE_GATE_MIN_PRIOR_APPEARANCES - 1
    assert (_col(feats, "age_centered"), _col(feats, "age_gate")) == (0.0, 0.0)
    at = _provider(_history("1", 2019, AGE_GATE_MIN_PRIOR_APPEARANCES), ages=ages)
    feats = at.features("1", ORIGIN)
    assert feats.prior_appearances == AGE_GATE_MIN_PRIOR_APPEARANCES
    expected_age = (ORIGIN - born).days / 365.25
    assert _col(feats, "age_gate") == 1.0
    assert _col(feats, "age_centered") == pytest.approx(expected_age - 27.0)
    assert _col(feats, "age_centered_sq") == pytest.approx((expected_age - 27.0) ** 2)
    # >= gate appearances but no pinned birthdate: stays missing.
    missing = _provider(_history("1", 2019, 25), ages={})
    assert _col(missing.features("1", ORIGIN), "age_gate") == 0.0


def test_birthdate_capture_time_inert_and_below_gate_value_inert() -> None:
    rows = _history("1", 2019, 25)
    born = date(1990, 1, 1)
    early_capture = _age(1, born, known_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    late_capture = _age(1, born, known_at=datetime(2026, 11, 29, tzinfo=timezone.utc))
    a = _provider(rows, ages={1: early_capture}).features("1", ORIGIN).values
    b = _provider(rows, ages={1: late_capture}).features("1", ORIGIN).values
    assert a == b  # known_at (2026 capture) never gates the static value
    # Below the gate, even changing the birthdate value changes nothing.
    few = _history("1", 2019, 5)
    c = _provider(few, ages={1: _age(1, date(1990, 1, 1))}).features("1", ORIGIN).values
    d = _provider(few, ages={1: _age(1, date(2000, 1, 1))}).features("1", ORIGIN).values
    assert c == d
    # At/above the gate only the age columns move (ADR-0078 retrospective value).
    e = _provider(rows, ages={1: _age(1, date(2000, 1, 1))}).features("1", ORIGIN).values
    non_age = [i for i, name in enumerate(V2_COLUMNS) if not name.startswith("age_")]
    assert [a[i] for i in non_age] == [e[i] for i in non_age]
    assert a[V2_INDEX["age_centered"]] != e[V2_INDEX["age_centered"]]


def test_rookie_gets_draft_and_combine_columns() -> None:
    rows = _history("1", 2019, 3)
    draft = _draft("7", pick=3, year=2020, known=date(2020, 7, 1))
    combine = {
        "7": CombineRecord("7", 79.0, 85.0, date(2020, 6, 1)),
        "1": CombineRecord("1", 77.0, 80.0, date(2019, 6, 1)),
    }
    feats = _provider(rows, draft_records={"7": draft}, combine_records=combine).features(
        "7", ORIGIN
    )
    assert feats.prior_appearances == 0
    assert _col(feats, "drafted") == 1.0
    assert _col(feats, "log_pick") == pytest.approx(math.log1p(3))
    assert _col(feats, "years_since_draft") == 0.0
    assert _col(feats, "combine_present") == 1.0
    assert _col(feats, "age_gate") == 0.0
    assert _col(feats, "tracking_present") == 0.0
    # League mean at ORIGIN: heights known <2020-10-20 are 77 and 79 -> 78.
    assert _col(feats, "height_minus_league_mean") == pytest.approx(1.0)


def test_universe_evict_and_cache_diagnostics() -> None:
    provider = _provider(_history("1", 2019, 12))
    assert "1" in provider.universe(ORIGIN)
    first = provider.features("1", ORIGIN)
    assert provider.features("1", ORIGIN) is first
    assert provider.diagnostics()["cache_hits"] >= 1
    later = date(2020, 11, 20)
    provider.evict_before(later)
    assert provider.diagnostics()["cached_features"] == 0
    assert provider.features("1", later).origin == later


def test_saturated_refit_reuse_matches_direct_pastonly_fit() -> None:
    rows = _history("1", 2019, 12) + _history("2", 2019, 12)
    cfg = SkillsConfig(history_start_season=2003, fit_seasons=(2019,))
    provider = V2FeatureProvider(rows, config=cfg)
    early = provider.fit_at(date(2021, 10, 1))  # refit 2021-07-01 > saturation
    late = provider.fit_at(date(2024, 10, 1))  # refit reuse, refit_origin rewritten
    assert late.refit_origin == date(2024, 7, 1)
    assert late.params == early.params
    direct = fit_params_past_only(rows, date(2024, 10, 1), config=cfg)
    assert late.params == direct.params
    assert late.eligible_target_games == direct.eligible_target_games


def test_build_prior_examples_v2_mirrors_v1_shape() -> None:
    rows = _history("1", 2019, 12)
    provider = _provider(rows)
    known = date(2019, 10, 22).toordinal()
    panel = SimpleNamespace(
        regular=np.array([True, True]),
        season=np.array([2019, 2019]),
        known_ord=np.array([known, known]),
        player_ids=(1, 2),
    )
    targets = {
        2019: SimpleNamespace(
            off=np.array([1.5, -1.0]),
            dfn=np.array([0.5, 2.0]),
            exposure_off=np.array([100.0, 50.0]),
            exposure_def=np.array([100.0, 0.0]),
        )
    }
    examples = build_prior_examples_v2(panel, provider, targets, [2019])  # type: ignore[arg-type]
    assert [e.player_id for e in examples] == [1, 2]
    for example in examples:
        assert example.features.shape == (54,)
        assert bool(np.all(np.isfinite(example.features)))
    assert examples[0].prior_appearances == 0  # origin is the first game date
    assert examples[0].target_off == pytest.approx(1.5)
    # A v1 provider is rejected loudly, not silently coerced.
    v1 = PastOnlySkillProvider(rows, config=SkillsConfig(fit_seasons=(2019,)))
    with pytest.raises(TypeError):
        build_prior_examples_v2(panel, v1, targets, [2019])  # type: ignore[arg-type]


def test_v2_config_is_pre_dev_only() -> None:
    cfg = v2_skills_config()
    assert cfg.history_start_season == 2003
    assert cfg.fit_seasons == tuple(range(2003, 2021))
    assert all(s < 2021 for s in cfg.fit_seasons)
    with pytest.raises(ValueError):
        v2_skills_config((2021,))
    with pytest.raises(ValueError):
        _provider([], config=SkillsConfig(fit_seasons=(2022,)))
