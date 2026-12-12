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
    bronze_entry_from_row,
    build_manifest,
    canonical_sources,
    coverage,
    feature_entry_from_row,
    forecast_excluded_fields,
    pregame_field_names,
    retain_core_games,
    schedule_entry_from_row,
    select_for_forecast,
    select_retrospective,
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


def test_retrospective_selector_is_explicit_labelled_and_not_promoted():
    proxy = entry(
        source=source(source_id="proxy-box", time_basis="retrospective_date_proxy"),
        revision=revision(availability_basis="unknown", available_at=None, evidence_ref=None),
    )
    manifest = build_manifest([proxy])
    strict = select_for_forecast(manifest, cutoff=CUTOFF, rating_date=RATING)
    assert not strict.entries and not strict.is_retrospective
    retro = select_retrospective(
        manifest, cutoff=CUTOFF, rating_date=RATING, label="pinned-replay-fold-2021"
    )
    assert retro.is_retrospective and retro.mode == "retrospective"
    assert retro.label == "pinned-replay-fold-2021"
    assert [item.game_id for item in retro.entries] == ["0022500001"]
    with pytest.raises(Exception, match="label"):
        select_retrospective(manifest, cutoff=CUTOFF, rating_date=RATING, label="")


def test_retrospective_selector_still_rejects_missing_and_postgame_inputs():
    missing = entry(missing_reason="quarantined_upstream")
    postgame = entry(
        revision=revision(key="game:0022500040", content_sha256=digest(b"pg")),
        game_id="0022500040",
        field_names=("home_final",),
    )
    retro = select_retrospective(
        build_manifest([missing, postgame]),
        cutoff=CUTOFF,
        rating_date=RATING,
        label="pinned-replay",
    )
    assert not retro.entries
    reasons = {reason for item in retro.quarantined for reason in item.reasons}
    assert "missing_reason_entry_not_measured" in reasons
    assert "postgame_field:home_final" in reasons
    # Without a rating date, retrospective observations are still rejected.
    no_rating = select_retrospective(
        build_manifest([entry()]), cutoff=CUTOFF, label="pinned-replay"
    )
    assert not no_rating.entries
    assert dict(no_rating.exclusions)["rating_date_required_for_forecast"] == 1


def test_schedule_kind_requires_schedule_family():
    disguised = entry(
        revision=revision(key="game:0022500050", kind="schedule", content_sha256=digest(b"sched")),
        game_id="0022500050",
    )  # default source family is "box"
    selected = select_for_forecast(build_manifest([disguised]), cutoff=CUTOFF, rating_date=RATING)
    assert not selected.entries
    assert dict(selected.exclusions)["schedule_kind_family_mismatch"] == 1


def test_real_shaped_feature_row_maps_to_keyed_retrospective_entry():
    row = {
        "game_id": "0022100001",
        "stream_revision": 2,
        "team_id": "1610612701",
        "player_id": "1620001",
        "game_date": date(2021, 10, 19),
        "observed_date": date(2021, 10, 20),
        "season_type": "regular",
        "fga": 12,
        "xfg_sum": 5.5,
    }
    built = feature_entry_from_row(
        row,
        source=source(time_basis="retrospective_date_proxy", source_id="features-test"),
        field_names=("fga", "xfg_sum"),
        source_artifact_id="a" * 64,
    )
    assert built.game_id == "0022100001"
    assert built.team_ids == ("1610612701",) and built.player_ids == ("1620001",)
    assert built.revision.revision == 2
    assert built.revision.observed_date == date(2021, 10, 20)
    assert built.revision.observed_at == eastern_origin(date(2021, 10, 20))
    assert len(built.revision.content_sha256) == 64
    manifest = build_manifest([built])
    day = date(2021, 10, 21)
    retro = select_retrospective(
        manifest, cutoff=eastern_origin(day), rating_date=day, label="real-shaped-replay"
    )
    assert [item.player_ids for item in retro.entries] == [("1620001",)]
    strict = select_for_forecast(manifest, cutoff=eastern_origin(day), rating_date=day)
    assert not strict.entries


def test_real_shaped_bronze_row_maps_clocks_and_quarantine():
    row = {
        "game_id": "0029600001",
        "revision": 1,
        "available_at": instant("2026-12-10T22:52:00Z"),
        "availability_basis": "capture_bound",
        "ingested_at": "2026-12-10 17:51:57-05:00",
        "observed_date": date(1996, 11, 1),
        "game_date": date(1996, 11, 1),
        "home_team_id": "1610612761",
        "away_team_id": "1610612762",
        "season_type": "regular",
        "quality": "quarantined",
        "finalized_at": instant("2026-12-11T05:00:00Z"),
        "actual_tip_at": instant("1996-11-02T00:30:00Z"),
    }
    accepted = bronze_entry_from_row(
        row,
        source=source(
            source_id="bronze-test",
            family="lineup",
            time_basis="retrospective_date_proxy",
            quality_tier="bronze_historical_pbp",
        ),
        field_names=("game_date", "season_type"),
        source_artifact_id="b" * 64,
    )
    assert accepted.revision.availability_basis == "capture_bound"
    assert accepted.revision.available_at == instant("2026-12-10T22:52:00Z")
    assert accepted.revision.finalized_at == instant("2026-12-11T05:00:00Z")
    assert "actual_tip_at" not in accepted.field_names
    cutoff = eastern_origin(date(1996, 12, 1))
    retro = select_retrospective(
        build_manifest([accepted]),
        cutoff=cutoff,
        rating_date=date(1996, 12, 1),
        label="bronze-replay",
    )
    assert [item.game_id for item in retro.entries] == ["0029600001"]
    quarantined = bronze_entry_from_row(
        row,
        source=accepted.source,
        field_names=("game_date",),
        source_artifact_id="b" * 64,
        missing_reason="bronze_quarantined_no_modeling_exposure",
    )
    retro_q = select_retrospective(
        build_manifest([quarantined]),
        cutoff=cutoff,
        rating_date=date(1996, 12, 1),
        label="bronze-replay",
    )
    assert not retro_q.entries


def test_forecast_excluded_fields_cover_real_schedule_columns():
    columns = [
        "game_id",
        "designated_home",
        "venue",
        "rest_days",
        "postgame_attendance",
        "postgame_empty_reported",
        "head_coach_id",
        "coach_tenure_days",
        "home_final",
    ]
    excluded = forecast_excluded_fields(columns)
    assert "postgame_attendance" in excluded
    assert "postgame_empty_reported" in excluded
    assert "head_coach_id" in excluded
    usable = pregame_field_names(columns)
    assert "designated_home" in usable and "postgame_attendance" not in usable
    assert_forecast_fields(usable)
    row = {
        "game_id": "0022500001",
        "team_id": "1610612701",
        "opponent_id": "1610612702",
        "game_date": date(2025, 11, 3),
        "designated_home": True,
        "postgame_attendance": 18000,
    }
    built = schedule_entry_from_row(
        row,
        source=source(
            source_id="ctx-test",
            family="schedule_pregame_context",
            time_basis="retrospective_date_proxy",
        ),
        field_names=pregame_field_names(columns),
        source_artifact_id="c" * 64,
    )
    assert built.revision.kind == "schedule"
    assert built.team_ids == ("1610612701", "1610612702")


def test_retain_core_games_measures_required_presence():
    rows = retain_core_games(
        ["g1", "g2"],
        {},
        {},
        {},
        required_presence={"box": {"g1"}, "lineup": {"g1", "g2"}},
    )
    by_game = {row.game_id: row for row in rows}
    assert by_game["g1"].core_retained is True
    assert by_game["g2"].core_retained is False
    assert by_game["g2"].missing[0][0] == "box"


def test_missing_season_artifact_uses_schedule_denominator_not_null_rate():
    schedule_games = {"0021700001", "0021700002"}
    measured = coverage(schedule_games, set())
    assert measured.numerator == 0 and measured.denominator == 2
    assert measured.rate == 0.0  # schedule denominator known; artifact absence measured
    unknown_universe = coverage([], set())
    assert unknown_universe.rate is None  # no denominator at all stays null


def test_earlier_feature_aggregate_unchanged_by_later_mutation():
    def aggregate(entries):
        return (
            len({item.game_id for item in entries}),
            len({player for item in entries for player in item.player_ids}),
        )

    first = entry()
    later_roster = entry(
        revision=revision(
            revision=2,
            content_sha256=digest(b"later-roster"),
            available_at=instant("2025-11-04T04:59:00Z"),
            observed_date=date(2025, 11, 3),
        ),
        player_ids=("p9",),
    )
    early = select_for_forecast(
        build_manifest([first, later_roster]), cutoff=CUTOFF, rating_date=RATING
    )
    mutated = replace(
        later_roster,
        revision=replace(later_roster.revision, content_sha256=digest(b"mutated")),
        player_ids=("pX", "pY"),
    )
    again = select_for_forecast(build_manifest([first, mutated]), cutoff=CUTOFF, rating_date=RATING)
    assert aggregate(again.entries) == aggregate(early.entries) == (1, 5)
    later_day = date(2025, 11, 4)
    later = select_for_forecast(
        build_manifest([first, mutated]),
        cutoff=eastern_origin(later_day),
        rating_date=later_day,
    )
    assert aggregate(later.entries) == (1, 2)


@pytest.mark.parametrize("rating", [RATING, None, date(2025, 11, 5)])
def test_future_standings_cannot_change_historical_schedule_selection(rating):
    def schedule(game, day, wins, through):
        return schedule_entry_from_row(
            {
                "game_id": game,
                "team_id": "1610612701",
                "game_date": day,
                "pregame_wins": wins,
                "standings_through": through,
            },
            source=source(family="schedule_pregame_context", time_basis="retrospective_date_proxy"),
            field_names=("game_date", "pregame_wins", "standings_through"),
            source_artifact_id="a" * 64,
        )

    current = schedule("0022500001", RATING, 2, date(2025, 11, 2))
    # November 4 UTC is still November 3 in New York.
    for later_wins in (3, 11):
        later = schedule("0022500002", date(2025, 11, 4), later_wins, RATING)
        result = select_retrospective(
            build_manifest([later, current]),
            cutoff=instant("2025-11-04T01:00:00Z"),
            rating_date=rating,
            label="historical",
        )
        assert result.entries == (current,)
        assert dict(result.exclusions)["schedule_outside_replay_date"] == 1
    with pytest.raises(ValidationError, match="standings_through"):
        schedule("0022500001", RATING, 3, RATING)
