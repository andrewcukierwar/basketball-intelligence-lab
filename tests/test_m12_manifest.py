"""Point-in-time manifest fixtures for #537 (future, same-day, roster, missing)."""

from dataclasses import replace
from datetime import date

import pytest

from bil.evaluation.eligibility import Revision, ValidationError, digest, eastern_origin, instant
from bil.evaluation.m12_manifest import (
    EvidenceEntry,
    EvidenceSource,
    Manifest,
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
    assert dict(selected.exclusions)["time_basis_not_witnessed:retrospective_date_proxy"] == 1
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


def test_retrospective_or_unknown_time_basis_rejected_even_with_plausible_clocks():
    for basis in ("retrospective_date_proxy", "unknown"):
        for availability in ("published", "capture_bound"):
            plausible = entry(
                source=source(source_id=f"src-{basis}", time_basis=basis),
                revision=revision(availability_basis=availability),
            )
            manifest = build_manifest([plausible])
            assert len(manifest.entries) == 1  # descriptive placeholder admitted
            selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
            assert not selected.entries
            reasons = {reason for item in selected.quarantined for reason in item.reasons}
            assert f"time_basis_not_witnessed:{basis}" in reasons


def test_missing_reason_entry_is_never_measured():
    missing = entry(missing_reason="no_pinned_shot_for_season")
    manifest = build_manifest([missing])
    assert len(manifest.entries) == 1
    selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
    assert not selected.entries
    assert dict(selected.exclusions)["missing_reason_entry_not_measured"] == 1
    # A hand-built Manifest bypassing build_manifest is re-checked at selection.
    unknown = entry(
        revision=revision(availability_basis="unknown", available_at=None, evidence_ref=None)
    )
    bypassed = select_for_forecast(
        Manifest(entries=(unknown,), quarantined=()), cutoff=CUTOFF, rating_date=RATING
    )
    assert not bypassed.entries


def test_conflicting_duplicates_quarantined_deterministically_with_no_winner():
    first = entry()
    conflicting = entry(revision=revision(content_sha256=digest(b"conflicting-content")))
    manifests = [build_manifest(order) for order in ([first, conflicting], [conflicting, first])]
    for manifest in manifests:
        assert not manifest.entries
        assert {item.reasons for item in manifest.quarantined} == {
            ("conflicting_duplicate_canonical_revision",)
        }
        selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
        assert not selected.entries
    assert manifests[0].quarantined == manifests[1].quarantined
    assert manifests[0].digest_sha256 == manifests[1].digest_sha256
    # The same protection applies when selection receives a hand-built Manifest.
    bypassed = select_for_forecast(
        Manifest(entries=(first, conflicting), quarantined=()),
        cutoff=CUTOFF,
        rating_date=RATING,
    )
    assert not bypassed.entries
    assert dict(bypassed.exclusions)["conflicting_duplicate_canonical_revision"] == 2


def test_distinct_families_under_same_game_key_are_both_selected():
    box = entry()
    lineup = entry(
        source=source(
            source_id="test-lineup",
            family="lineup",
            units=(("fga_for", "attempts"),),
        ),
        revision=revision(content_sha256=digest(b"lineup-rev1")),
        field_names=("fga_for",),
    )
    manifest = build_manifest([box, lineup])
    assert len(manifest.entries) == 2  # same key+revision, different families: no conflict
    selected = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
    assert {item.source.family for item in selected.entries} == {"box", "lineup"}
    # A later box revision must not evict the lineup family's earlier revision.
    box_rev3 = entry(
        revision=revision(revision=3, content_sha256=digest(b"box-rev3")),
    )
    later = select_for_forecast(
        build_manifest([box_rev3, lineup]), cutoff=CUTOFF, rating_date=RATING
    )
    assert {item.source.family for item in later.entries} == {"box", "lineup"}


@pytest.mark.parametrize(
    "field",
    [
        "home_final",
        "away_final",
        "finalized_at",
        "actual_tip_at",
        "actual_tip",
        "played",
        "home_score",
        "away_score",
        "margin_final",
    ],
)
def test_known_postgame_fields_are_rejected(field):
    with pytest.raises(ValidationError, match="postgame field"):
        assert_forecast_fields(["minutes", field])
    selected = select_for_forecast(
        build_manifest([entry(field_names=(field,))]), cutoff=CUTOFF, rating_date=RATING
    )
    assert not selected.entries
    assert dict(selected.exclusions)[f"postgame_field:{field}"] == 1


def test_legitimate_lagged_field_names_are_not_blanket_rejected():
    assert_forecast_fields(["minutes", "games_played", "prior_points"])


def test_disallowed_path_in_source_artifact_id_is_rejected():
    bad = entry(
        revision=revision(
            key="game:0022500020",
            content_sha256=digest(b"bad-artifact-path"),
            source_artifact_id="data/outcomes/box.parquet",
        ),
        game_id="0022500020",
    )
    plain = entry(
        revision=revision(
            key="game:0022500021",
            content_sha256=digest(b"plain-artifact"),
            source_artifact_id="plain-artifact-id",
        ),
        game_id="0022500021",
    )
    selected = select_for_forecast(build_manifest([bad, plain]), cutoff=CUTOFF, rating_date=RATING)
    assert [item.game_id for item in selected.entries] == ["0022500021"]
    assert dict(selected.exclusions)["disallowed_data_path"] == 1


def test_rating_date_omitted_rejects_observations_but_preserves_schedule():
    observation = entry()
    schedule = entry(
        source=source(source_id="test-schedule", family="schedule_pregame_context"),
        revision=revision(
            key="game:0022500030",
            kind="schedule",
            content_sha256=digest(b"schedule"),
            observed_date=None,
            observed_at=None,
        ),
        game_id="0022500030",
        field_names=("rest_days",),
    )
    selected = select_for_forecast(build_manifest([observation, schedule]), cutoff=CUTOFF)
    assert [item.game_id for item in selected.entries] == ["0022500030"]
    assert dict(selected.exclusions)["rating_date_required_for_forecast"] == 1
    # Same-day observations stay excluded without a rating date even when the
    # cutoff is moved later that day.
    same_day = entry(
        revision=revision(
            key="game:0022500031",
            content_sha256=digest(b"same-day"),
            observed_date=RATING,
            observed_at=instant("2025-11-03T20:00:00Z"),
        ),
        game_id="0022500031",
    )
    later = select_for_forecast(build_manifest([same_day]), cutoff=instant("2025-11-04T05:00:00Z"))
    assert not later.entries
    assert dict(later.exclusions)["rating_date_required_for_forecast"] == 1
