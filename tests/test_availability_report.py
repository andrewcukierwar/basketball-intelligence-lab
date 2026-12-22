import json
from datetime import datetime
from pathlib import Path

import pytest

from bil.data import availability_report as availability

PUBLISHED = datetime.fromisoformat("2026-11-28T19:00:00-05:00")
TITLE = [(20, "Injury Report:"), (75, "11/28/26 07:00 PM")]
HEADER = [
    (10, "Game Date"),
    (50, "Game Time"),
    (100, "Matchup"),
    (150, "Team"),
    (210, "Player Name"),
    (290, "Current Status"),
    (350, "Reason"),
]


def report_pages(status: str = "Out") -> list[availability.Page]:
    return [
        [
            (500, TITLE),
            (450, HEADER),
            (
                400,
                [
                    (10, "11/28/2026"),
                    (100, "AAA @ BBB"),
                    (150, "Alpha"),
                    (210, "Example, First"),
                    (290, status),
                ],
            ),
        ],
        [
            (500, TITLE),
            (400, [(210, "Example, Second"), (290, "Questionable")]),
            (350, [(150, "Beta"), (350, "NOT YET SUBMITTED")]),
        ],
    ]


def test_links_player_status_to_team_and_page_across_page_break():
    alpha, beta = availability.parse_pages(report_pages(), PUBLISHED)
    assert alpha.status == "reported"
    assert [(item.status, item.page) for item in alpha.players] == [("out", 1), ("questionable", 2)]
    assert alpha.matchup == beta.matchup == "AAA@BBB"
    assert beta.status == "not_submitted"
    assert beta.players == ()


def test_unknown_and_duplicate_players_invalidate_team_submission():
    pages = report_pages("Unmapped")
    pages[1].insert(2, (375, [(210, "Example, Second"), (290, "Available")]))
    alpha, beta = availability.parse_pages(pages, PUBLISHED)
    assert alpha.status == "invalid"
    assert alpha.issues == ("duplicate_player", "invalid_player_status")
    assert beta.status == "not_submitted"


def test_single_team_matchup_keeps_the_report_and_leaves_the_other_team_unknown():
    # #709: official reports sometimes print a matchup with one team and no block at all
    # for the other. The listed team stays usable; the unlisted one has no submission.
    pages = report_pages()
    pages[1].pop()
    (alpha,) = availability.parse_pages(pages, PUBLISHED)
    assert (alpha.team, alpha.matchup, alpha.status) == ("Alpha", "AAA@BBB", "reported")
    assert [item.name for item in alpha.players] == ["Example, First", "Example, Second"]


def test_single_team_matchup_does_not_invalidate_other_games():
    pages = report_pages()
    pages[1].pop()
    pages[1].append((300, [(100, "CCC @ DDD"), (150, "Gamma"), (350, "NOT YET SUBMITTED")]))
    pages[1].append((250, [(150, "Delta"), (210, "Example, Third"), (290, "Out")]))
    alpha, gamma, delta = availability.parse_pages(pages, PUBLISHED)
    assert (alpha.matchup, gamma.matchup, delta.matchup) == ("AAA@BBB", "CCC@DDD", "CCC@DDD")
    assert (gamma.status, delta.status) == ("not_submitted", "reported")


def test_rejects_matchup_with_more_than_two_teams_and_unverified_printed_clock():
    pages = report_pages()
    pages[1].append((300, [(150, "Gamma"), (350, "NOT YET SUBMITTED")]))
    with pytest.raises(ValueError, match="more than two teams"):
        availability.parse_pages(pages, PUBLISHED)
    with pytest.raises(ValueError, match="publication clock"):
        availability.parse_pages(report_pages(), PUBLISHED.replace(hour=18))


def test_snapshot_validates_both_parent_files_before_parsing(tmp_path: Path, monkeypatch):
    manifest = {
        "quality": "verified",
        "availability_basis": "capture_bound",
        "outputs": {"report.pdf": "different-source-digest", "matchups.json": "pinned"},
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    (tmp_path / "report.pdf").write_bytes(b"arbitrary private archive")
    (tmp_path / "matchups.json").write_text("[]")
    monkeypatch.setattr(availability, "_pages", lambda *_: pytest.fail("opened an unpinned PDF"))
    with pytest.raises(ValueError, match="crosswalk digest"):
        availability.load_snapshot(tmp_path)


def test_only_paired_reason_wraps_preserve_reported_team_status():
    pages = report_pages()
    pages[1].insert(1, (407, [(350, "First line of an injury reason")]))
    pages[1].insert(3, (393, [(350, "Second line")]))
    assert availability.parse_pages(pages, PUBLISHED)[0].status == "reported"

    pages[1].insert(4, (375, [(350, "Unattributed injury reason")]))
    alpha, beta = availability.parse_pages(pages, PUBLISHED)
    assert alpha.status == "invalid"
    assert alpha.issues == ("unattributed_reason_row",)
    assert beta.status == "not_submitted"


def test_reason_with_metadata_invalidates_an_identified_team():
    pages = report_pages()
    pages[1][-1] = (350, [(150, "Beta"), (350, "Unattributed reason")])
    pages[1].append((320, [(210, "Example, Third"), (290, "Available")]))
    alpha, beta = availability.parse_pages(pages, PUBLISHED)
    assert alpha.status == "reported"
    assert beta.status == "invalid"
    assert beta.issues == ("unattributed_reason_row",)


def test_reason_with_a_matchup_but_no_team_is_rejected():
    pages = report_pages()
    pages[0].insert(2, (420, [(10, "11/28/2026"), (100, "AAA @ BBB"), (350, "Unattributed")]))
    with pytest.raises(ValueError, match="no printed team context"):
        availability.parse_pages(pages, PUBLISHED)


@pytest.mark.parametrize(
    "reason,expected",
    [
        ("", "unknown"),
        ("Rest", "rest_load_mgmt"),
        ("Load Management", "rest_load_mgmt"),
        ("Left Ankle Sprain", "minor_soft_tissue"),
        ("Right Knee Soreness", "minor_soft_tissue"),
        ("Back Spasms", "minor_soft_tissue"),
        ("Illness", "illness"),
        ("Non-COVID Illness", "illness"),
        ("Left Knee ACL Surgery", "major_surgery_return"),
        ("Left Achilles Tendinitis", "minor_soft_tissue"),
        ("Left ACL Sprain", "minor_soft_tissue"),
        ("Right Achilles Soreness", "minor_soft_tissue"),
        ("Surgical Repair", "major_surgery_return"),
        ("Post-Op ACL Reconstruction", "major_surgery_return"),
        ("Minor League Assignment", "g_league_two_way"),
        ("Right Achilles Surgery", "major_surgery_return"),
        ("G League Assignment", "g_league_two_way"),
        ("Two-Way Contract", "g_league_two_way"),
        ("League Suspension", "personal_suspension"),
        ("Personal", "personal_suspension"),
        ("Fracture", "major_surgery_return"),
        # Precedence: organisational/specific causes beat generic tissue words.
        ("G League Assignment - Ankle Sprain", "g_league_two_way"),
        ("Post-Op Knee Surgery - Rest", "major_surgery_return"),
        # #710: real printed reasons carry an "Injury/Illness - " category prefix.
        ("Injury/Illness - Left Ankle; Sprain", "minor_soft_tissue"),
        ("Injury/Illness - Right Knee; Surgery", "major_surgery_return"),
        ("Injury/Illness - Right Hamstring; Strain", "minor_soft_tissue"),
        ("Injury/Illness - Illness", "illness"),
        ("Injury/Illness - Non-COVID Illness", "illness"),
        ("Injury/Illness - Rest", "rest_load_mgmt"),
        ("Injury/Illness - Left Foot; Fracture", "major_surgery_return"),
        ("Injury/Illness-Left Ankle; Sprain", "minor_soft_tissue"),
        ("Injury/Illness \u2013 Left Ankle; Sprain", "minor_soft_tissue"),
        ("Injury/Illness", "unknown"),
        ("Injury/Illness - ", "unknown"),
        ("G League - Two-Way", "g_league_two_way"),
        ("G League - On Assignment", "g_league_two_way"),
        ("Personal Reasons", "personal_suspension"),
    ],
)
def test_classify_injury_reason_is_deterministic(reason, expected):
    assert availability.classify_injury_reason(reason) == expected
    assert availability.classify_injury_reason(reason.upper()) == expected


@pytest.mark.parametrize(
    ("tier", "reasons"),
    [
        # #721: reasons exactly as printed in the #55 snapshots.
        (
            "major_surgery_return",
            """Right Knee Arthroscopy|Right Metacarpal Fracture|Low Back Stress Reaction
            Left 5th Metatarsal Fracture (Jones Fracture)|Right Achilles Tendon Rupture / Tear
            Right MCL Tear|Lumbar Disc Herniation|Left Knee/ Torn ACL/ MCL|Right ACL Repair /""",
        ),
        (
            "rest_load_mgmt",
            """Left Knee Injury Management|Low Back/Sciatica Management
            Right Foot Plantar Fascia Injury Management""",
        ),
        (
            "minor_soft_tissue",
            """Right Plantar Fasciitis|Left Hip Impingement|Right Heel Bursitis
            Low Back Tightness|Left Ankle Tenosynovitis|Left Ankle Synovitis
            Left Hip Inflammation|Back Stiffness|Left Knee Effusion / Swelling
            Right Patellofemoral Pain Syndrome|Left Hip Pointer|Left Ankle Boney Edema""",
        ),
        (
            "unknown",
            """Right Partially torn hamstring|Concussion Protocol|Right Patella Subluxation
            Left Ankle Injury Recovery|Right Finger Splint|Face mask|Right Knee""",
        ),
    ],
)
def test_declared_mappings_for_printed_details(tier, reasons):
    for detail in reasons.replace("\n", "|").split("|"):
        reason = f"Injury/Illness - {detail.strip()}"
        assert availability.classify_injury_reason(reason) == tier, reason


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("Return to Competition Reconditioning", "rest_load_mgmt"),
        ("Not With Team", "personal_suspension"),
        ("Trade Pending", "personal_suspension"),
        ("Coach's Decision", "unknown"),
        ("-", "unknown"),
        # The first rules still win, so nothing already classified can move.
        ("Injury/Illness - Left Knee; Surgery Injury Management", "major_surgery_return"),
        ("Injury/Illness - Left Ankle; Sprain/ Fracture", "minor_soft_tissue"),
        ("Injury/Illness - Left Hamstring; Partial Tear", "unknown"),
        ("Injury/Illness - Partial ACL Tear", "unknown"),
        ("Injury/Illness - Right Knee; Partial-thickness tear", "unknown"),
        ("Injury/Illness - Right Knee; Partial Tendon Tear", "unknown"),
        ("Injury/Illness - Left Achilles; Partial Rupture", "unknown"),
        ("Injury/Illness - Left Knee; Wear and Tear", "unknown"),
    ],
)
def test_second_pass_covers_other_reasons_and_never_overrides(reason, expected):
    assert availability.classify_injury_reason(reason) == expected


def test_single_line_reason_is_captured_and_classified():
    pages = report_pages()
    pages[0][2] = (
        400,
        [
            (10, "11/28/2026"),
            (100, "AAA @ BBB"),
            (150, "Alpha"),
            (210, "Example, First"),
            (290, "Out"),
            (350, "Left Ankle Sprain"),
        ],
    )
    alpha, _beta = availability.parse_pages(pages, PUBLISHED)
    first = alpha.players[0]
    assert first.reason == "Left Ankle Sprain"
    assert first.severity == "minor_soft_tissue"
    # Players printed without a reason stay unknown (fail-closed, never guessed).
    assert alpha.players[1].reason == "" and alpha.players[1].severity == "unknown"


def test_wrapped_reason_fragments_join_onto_the_player_row():
    pages = report_pages()
    pages[1].insert(1, (407, [(350, "Left Ankle")]))
    pages[1].insert(3, (393, [(350, "Sprain")]))
    alpha, _beta = availability.parse_pages(pages, PUBLISHED)
    second = alpha.players[1]
    assert second.reason == "Left Ankle Sprain"
    assert second.severity == "minor_soft_tissue"


def test_wrapped_reason_joins_first_player_of_a_team():
    # The above-fragment prints before the first player's team cell; the join
    # must still land on that player (link-keyed, not team-context-keyed).
    pages = report_pages()
    pages[0].insert(2, (407, [(350, "Left Ankle")]))
    pages[0].insert(4, (393, [(350, "Sprain")]))
    alpha, _beta = availability.parse_pages(pages, PUBLISHED)
    first = alpha.players[0]
    assert first.reason == "Left Ankle Sprain"
    assert first.severity == "minor_soft_tissue"


def test_wrapped_reason_is_not_stolen_by_a_neighbouring_player():
    pages = report_pages()
    pages[0].insert(2, (407, [(350, "Left Ankle")]))
    pages[0].insert(4, (393, [(350, "Sprain")]))
    # Neighbour 14pt below the wrapped player: exactly 7pt from the lower
    # fragment, so the fragment is ambiguously claimed and must join nobody.
    pages[0].insert(5, (386, [(210, "Example, Neighbour"), (290, "Available")]))
    alpha, _beta = availability.parse_pages(pages, PUBLISHED)
    by_name = {p.name: p for p in alpha.players}
    assert by_name["Example, Neighbour"].reason == ""
    assert "Sprain" not in by_name["Example, Neighbour"].reason
