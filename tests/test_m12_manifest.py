"""Point-in-time manifest fixtures for #537 (future, same-day, roster, missing)."""

from dataclasses import replace
from datetime import date

import pytest

from bil.evaluation.eligibility import Revision, ValidationError, digest, eastern_origin, instant
from bil.evaluation.m12_manifest import (
    EvidenceEntry,
    EvidenceSource,
    assert_forecast_fields,
    build_manifest,
    canonical_sources,
    coverage,
    retain_core_games,
    select_for_forecast,
)

RATING = date(2025, 11, 3)
CUTOFF = eastern_origin(RATING)


def source(**overrides):
    fields = {
        "source_id": "test-box",
        "family": "box",
        "version": "test-v1",
        "rights": "private_research_only",
        "quality_tier": "gold",
        "time_basis": "witnessed_availability",
        "units": (("minutes", "minutes"),),
        "fallback": "core_retained_explicit_missing",
        "freshness_rule": "observed_strictly_before_rating_date",
        "release_clock": "published_before_cutoff",
    }
    fields.update(overrides)
    return EvidenceSource(**fields)


def revision(**overrides):
    fields = {
        "key": "game:0022500001",
        "revision": 1,
        "source_artifact_id": "test-artifact",
        "content_sha256": digest(b"rev1"),
        "kind": "observation",
        "availability_basis": "published",
        "available_at": instant("2025-11-03T04:59:00Z"),
        "evidence_ref": "test/publication",
        "observed_date": date(2025, 11, 2),
        "observed_at": instant("2025-11-03T04:00:00Z"),
    }
    fields.update(overrides)
    return Revision(**fields)


def entry(**overrides):
    fields = {
        "source": source(),
        "revision": revision(),
        "game_id": "0022500001",
        "team_ids": ("1610612701", "1610612702"),
        "player_ids": ("p1", "p2", "p3", "p4", "p5"),
        "field_names": ("minutes", "points"),
    }
    fields.update(overrides)
    return EvidenceEntry(**fields)


def test_future_revision_and_roster_change_leave_earlier_selection_unchanged():
    first = entry()
    roster_change = entry(
        revision=revision(
            revision=2,
            content_sha256=digest(b"rev2-roster"),
            available_at=instant("2025-11-04T04:59:00Z"),
            observed_date=date(2025, 11, 3),
        ),
        player_ids=("p1", "p2", "p3", "p4", "p6"),
    )
    later_game = entry(
        revision=revision(
            key="game:0022500002",
            content_sha256=digest(b"future-game"),
            available_at=instant("2025-11-05T04:59:00Z"),
            observed_date=date(2025, 11, 4),
        ),
        game_id="0022500002",
    )
    early = select_for_forecast(
        build_manifest([first, roster_change, later_game]), cutoff=CUTOFF, rating_date=RATING
    )
    assert [item.player_ids for item in early.entries] == [first.player_ids]
    assert dict(early.exclusions)["available_after_cutoff"] == 2
    # Mutating later rows (even their content hash) cannot change the early pick.
    mutated = replace(
        roster_change, revision=replace(roster_change.revision, content_sha256=digest(b"x"))
    )
    again = select_for_forecast(build_manifest([first, mutated]), cutoff=CUTOFF, rating_date=RATING)
    assert [item.record() for item in again.entries] == [item.record() for item in early.entries]
    # After the roster change is available, the new roster is selected.
    later_cutoff = instant("2025-11-04T05:00:00Z")
    later = select_for_forecast(
        build_manifest([first, roster_change]), cutoff=later_cutoff, rating_date=date(2025, 11, 4)
    )
    assert [item.player_ids for item in later.entries] == [roster_change.player_ids]


def test_same_day_outcome_is_excluded_from_features():
    same_day = entry(
        revision=revision(observed_date=RATING, observed_at=instant("2025-11-03T20:00:00Z"))
    )
    selected = select_for_forecast(build_manifest([same_day]), cutoff=CUTOFF, rating_date=RATING)
    assert not selected.entries
    assert dict(selected.exclusions)["same_or_later_played_date"] == 1


def test_untraceable_input_is_quarantined_never_selected():
    untraceable = entry(revision=revision(content_sha256="not-a-digest"))
    missing_key = entry(
        revision=revision(key="game:0022500009"),
        game_id="",
    )
    manifest = build_manifest([untraceable, missing_key, entry()])
    assert len(manifest.entries) == 1
    reasons = {reason for item in manifest.quarantined for reason in item.reasons}
    assert "missing_canonical_game_key" in reasons
    assert any("SHA-256" in reason or "digest" in reason for reason in reasons)
    selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
    assert len(selected.entries) == 1
    assert selected.quarantined == manifest.quarantined


def test_duplicate_revision_is_quarantined_and_digest_is_order_stable():
    duplicate = entry()
    manifest = build_manifest([entry(), duplicate])
    assert len(manifest.entries) == 1
    assert manifest.quarantined[0].reasons == ("duplicate_canonical_revision",)
    other = entry(
        revision=revision(key="game:0022500003", content_sha256=digest(b"other")),
        game_id="0022500003",
    )
    forward = build_manifest([entry(), other])
    backward = build_manifest([other, entry()])
    assert forward.digest_sha256 == backward.digest_sha256


def test_retrospective_proxy_is_labelled_and_excluded_strictly():
    proxy_source = source(
        source_id="proxy-box",
        time_basis="retrospective_date_proxy",
        release_clock="retrospective_cutoff_2026-07-01",
    )
    proxy = entry(
        source=proxy_source,
        revision=revision(availability_basis="unknown", available_at=None, evidence_ref=None),
    )
    manifest = build_manifest([proxy])
    assert len(manifest.entries) == 1
    assert manifest.entries[0].record()["time_basis"] == "retrospective_date_proxy"
    selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
    assert not selected.entries
    assert dict(selected.exclusions)["availability_unknown"] == 1
    # Claiming witnessed availability without evidence is quarantined.
    fake_witnessed = entry(
        revision=revision(availability_basis="unknown", available_at=None, evidence_ref=None)
    )
    fake_manifest = build_manifest([fake_witnessed])
    assert not fake_manifest.entries
    assert (
        "witnessed_availability_requires_availability_evidence"
        in fake_manifest.quarantined[0].reasons
    )


def test_postgame_fields_and_disallowed_paths_are_rejected_from_forecasts():
    with pytest.raises(ValidationError, match="postgame field"):
        assert_forecast_fields(["minutes", "postgame_attendance"])
    with pytest.raises(ValidationError, match="postgame field"):
        assert_forecast_fields(["final_margin"])
    postgame = entry(field_names=("minutes", "final_home_points"))
    bad_path = entry(
        revision=revision(key="game:0022500010", content_sha256=digest(b"path")),
        game_id="0022500010",
        artifact_path="data/outcomes/final.parquet",
    )
    manifest = build_manifest(
        [
            postgame,
            bad_path,
            entry(
                revision=revision(key="game:0022500011", content_sha256=digest(b"ok")),
                game_id="0022500011",
            ),
        ]
    )
    selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
    assert [item.game_id for item in selected.entries] == ["0022500011"]
    reasons = {reason for item in selected.quarantined for reason in item.reasons}
    assert "postgame_field:final_home_points" in reasons
    assert "disallowed_data_path" in reasons


def test_missing_optional_input_keeps_core_game_and_is_not_a_zero():
    rows = retain_core_games(
        ["g1", "g2"],
        {"shot": {"g1"}, "matchup": {"g1", "g2"}},
        {"shot": "no_shot_pin_for_season", "matchup": "no_matchup_row"},
        {
            "shot": "box_lineup_core_retained_missing_shot_explicit_never_zero",
            "matchup": "box_lineup_core_retained_missing_matchup_explicit_never_zero",
        },
    )
    assert [row.core_retained for row in rows] == [True, True]
    assert rows[1].present_families == ("matchup",)
    assert rows[1].missing == (
        (
            "shot",
            "no_shot_pin_for_season",
            "box_lineup_core_retained_missing_shot_explicit_never_zero",
        ),
    )
    empty = coverage([], [])
    assert empty.rate is None
    assert empty.record()["rate"] is None
    partial = coverage(["a", "b", "c"], ["b", "outside"])
    assert (partial.numerator, partial.denominator, partial.present_outside_denominator) == (
        1,
        3,
        1,
    )
    assert partial.rate == pytest.approx(1 / 3)


def test_missing_reason_and_fallback_are_required_for_optional_families():
    with pytest.raises(ValidationError, match="fallback required"):
        retain_core_games(["g1"], {"shot": set()}, {"shot": "missing"}, {})


def test_canonical_sources_cover_core_optional_extensions_and_witnessed_slot():
    sources = canonical_sources()
    assert all(not item.validate() for item in sources)
    by_family = {}
    for item in sources:
        by_family.setdefault(item.family, set()).add(item.source_id)
    assert by_family["box"] == {"features-v2.1:player_game"}
    assert by_family["lineup"] >= {"features-v2.1:lineup_game"}
    assert {"shot", "matchup", "lagged_tracking", "schedule_pregame_context"} <= set(by_family)
    assert {item.required_for_core for item in sources if item.family in {"box", "lineup"}} <= {
        True,
        False,
    }
    bronze = next(item for item in sources if item.source_id == "issue-491-bronze")
    assert bronze.quality_tier == "bronze_historical_pbp"
    extension = next(item for item in sources if item.source_id == "stint-split-v1-issue490")
    assert extension.quality_tier == "regular_only_extension"
    assert "never_pooled_as_playoffs" in extension.fallback
    witnessed = next(item for item in sources if item.family == "pregame_availability")
    assert witnessed.time_basis == "witnessed_availability"
    assert all(
        item.time_basis != "witnessed_availability" or item.family == "pregame_availability"
        for item in sources
    )
