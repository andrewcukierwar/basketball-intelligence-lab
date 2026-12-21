from datetime import datetime, time

import pytest

from bil.data import injury_history as history
from bil.data.availability_report import Page
from bil.data.injury_backfill import EASTERN

PUBLISHED = datetime(2023, 10, 24, 21, 30, tzinfo=EASTERN)
TITLE = [(20, "Injury Report:"), (75, "10/24/23 09:30 PM")]
HEADER = [
    (10, "Game Date"),
    (50, "Game Time"),
    (100, "Matchup"),
    (150, "Team"),
    (210, "Player Name"),
    (290, "Current Status"),
    (350, "Reason"),
]


def pages(*rows) -> list[Page]:
    return [[(500, TITLE), (450, HEADER), *rows]]


def test_keeps_report_when_a_matchup_lists_one_team():
    report = history.parse_historical(
        pages(
            (
                400,
                [
                    (10, "10/24/2023"),
                    (50, "09:00 (ET)"),
                    (100, "SAC@UTA"),
                    (150, "Sacramento Kings"),
                    (210, "Duarte, Chris"),
                    (290, "Questionable"),
                    (350, "Injury/Illness - Left Knee; Soreness"),
                ],
            ),
            (
                380,
                [
                    (50, "10:30 (ET)"),
                    (100, "POR@LAC"),
                    (150, "Portland Trail Blazers"),
                    (350, "NOT YET SUBMITTED"),
                ],
            ),
            (
                360,
                [
                    (150, "LA Clippers"),
                    (210, "Leonard, Kawhi"),
                    (290, "Out"),
                    (350, "Injury/Illness - Knee"),
                ],
            ),
        ),
        PUBLISHED,
    )
    games = {game.matchup: game for game in report.games}
    assert games["SAC@UTA"].single_team and games["SAC@UTA"].printed_time == time(21, 0)
    assert not games["POR@LAC"].single_team and games["POR@LAC"].printed_time == time(22, 30)
    statuses = {item.team: item.status for item in report.submissions}
    assert statuses == {
        "Sacramento Kings": "reported",
        "Portland Trail Blazers": "not_submitted",
        "LA Clippers": "reported",
    }


def test_rejects_more_than_two_teams_in_a_matchup():
    with pytest.raises(ValueError, match="more than two"):
        history.parse_historical(
            pages(
                (
                    400,
                    [
                        (10, "10/24/2023"),
                        (50, "07:00 (ET)"),
                        (100, "AAA@BBB"),
                        (150, "A"),
                        (350, "NOT YET SUBMITTED"),
                    ],
                ),
                (390, [(150, "B"), (350, "NOT YET SUBMITTED")]),
                (380, [(150, "C"), (350, "NOT YET SUBMITTED")]),
            ),
            PUBLISHED,
        )


def test_game_time_carries_across_a_date_change_and_dates_may_be_out_of_order():
    report = history.parse_historical(
        pages(
            (
                400,
                [
                    (10, "10/25/2023"),
                    (50, "08:00 (ET)"),
                    (100, "BOS@DEN"),
                    (150, "Boston"),
                    (350, "NOT YET SUBMITTED"),
                ],
            ),
            (390, [(150, "Denver"), (350, "NOT YET SUBMITTED")]),
            (
                380,
                [
                    (10, "10/24/2023"),
                    (100, "LAC@IND"),
                    (150, "Clippers"),
                    (350, "NOT YET SUBMITTED"),
                ],
            ),
            (370, [(150, "Pacers"), (350, "NOT YET SUBMITTED")]),
        ),
        PUBLISHED,
    )
    assert report.dates_out_of_order
    assert {game.matchup: game.printed_time for game in report.games} == {
        "BOS@DEN": time(20, 0),
        "LAC@IND": time(20, 0),
    }


def test_printed_clock_must_match():
    with pytest.raises(ValueError, match="printed publication clock"):
        history.parse_historical(pages(), datetime(2023, 10, 24, 21, 0, tzinfo=EASTERN))


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("07:30 (ET)", time(19, 30)),
        ("12:00 (ET)", time(12, 0)),
        ("11:00 (ET)", time(23, 0)),
        ("11:59 (ET)", time(23, 59)),
        ("12:30 (ET)", time(12, 30)),
        ("00:30 (ET)", None),
        ("10:30 (ET)", time(22, 30)),
        ("1:00 (ET)", time(13, 0)),
        ("07:30", None),
        ("13:00 (ET)", None),
    ],
)
def test_game_time_reading(cell, expected):
    assert history._game_time(cell) == expected


def test_orient_maps_rotated_pages_to_reading_order():
    assert history.orient(10.0, 500.0, 0) == (500.0, 10.0)
    # /Rotate 90: rows go down increasing x, columns increase with y.
    top, lower = history.orient(64.0, 21.0, 90), history.orient(83.0, 20.0, 90)
    assert top is not None and lower is not None and top[0] > lower[0]
    assert history.orient(0.0, 0.0, 90) is None
    assert history.orient(64.0, 21.0, 270) == (64.0, -21.0)
    with pytest.raises(ValueError):
        history.orient(1.0, 1.0, 180)


def test_rotated_header_is_widened_so_offset_cells_stay_in_column():
    rows = [
        (
            -64.0,
            [
                (21.0, "Game Date"),
                (95.3, "Game Time"),
                (169.6, "Matchup"),
                (243.9, "Team"),
                (371.27, "Player Name"),
                (498.65, "Current Status"),
                (604.79, "Reason"),
            ],
        ),
        (-83.0, [(20.0, "01/10/2023")]),
    ]
    widened = history.widen_rotated_header(rows)
    assert widened[0][1][0][0] == pytest.approx(19.5)
    assert widened[1] == rows[1]


def test_parse_report_pdf_requires_aware_slot():
    with pytest.raises(ValueError, match="timezone-aware"):
        history.parse_report_pdf(b"%PDF", datetime(2023, 10, 24, 21, 30))


def _row(y, team, player, status, reason, lead=()):
    cells = [*lead, (150, team), (210, player), (290, status), (350, reason)]
    return (y, cells)


GAME = [(10, "10/24/2023"), (50, "09:00 (ET)"), (100, "SAC@UTA")]


def test_reason_split_across_a_page_break_rejoins_its_player():
    first = [
        (500, TITLE),
        (450, HEADER),
        _row(400, "Utah Jazz", "Sexton, Collin", "Out", "Injury/Illness - Left", GAME),
    ]
    second = [(500, TITLE), (450, HEADER), (400, [(350, "Hamstring; Strain")])]
    report = history.parse_historical([first, second], PUBLISHED)
    assert report.page_continuations == 1
    (utah,) = [item for item in report.submissions if item.team == "Utah Jazz"]
    assert utah.status == "reported"
    (player,) = utah.players
    assert player.reason == "Injury/Illness - Left Hamstring; Strain"


def test_hyphenated_words_split_by_a_line_break_are_rejoined():
    assert history.join_hyphen_breaks("G League - Two- Way") == "G League - Two-Way"
    assert history.join_hyphen_breaks("Hood- Schifino, Jalen") == "Hood-Schifino, Jalen"
    assert history.join_hyphen_breaks("Injury/Illness - Rest") == "Injury/Illness - Rest"


def test_reason_printed_four_points_above_its_player_moves_onto_the_row():
    blank = ["", "", "", "", "", "", ""]
    team_row = (100.0, ["01/05/2023", "07:00 (ET)", "MEM@ORL", "Memphis Grizzlies", "", "", "Toe"])
    player = (96.0, ["", "", "", "", "Bane, Desmond", "Out", ""])
    lone = (74.0, [*blank[:6], "Left Ankle; Sprain"])
    other = (70.0, ["", "", "", "", "Clarke, Brandon", "Out", ""])
    rows, moved = history.attach_offset_reasons([team_row, player, lone, other])
    assert moved == 2
    assert [cells[6] for _, cells in rows] == ["", "Toe", "Left Ankle; Sprain"]
    assert rows[0][1][3] == "Memphis Grizzlies"  # the team row stays, minus its reason


def test_offset_reason_needs_a_bare_player_four_points_below():
    below = (92.0, ["", "", "", "", "", "", "Below"])
    player = (96.0, ["", "", "", "", "A, B", "Out", ""])
    has_reason = (120.0, ["", "", "", "", "C, D", "Out", "Own reason"])
    above_reasoned = (124.0, ["", "", "", "", "", "", "Stray"])
    rows = [above_reasoned, has_reason, player, below]
    assert history.attach_offset_reasons(rows) == (rows, 0)
    # Rows already paired as a two-line reason are skipped.
    lone = (100.0, ["", "", "", "", "", "", "Reason"])
    assert history.attach_offset_reasons([lone, player], {100.0})[1] == 0


def test_three_line_reason_joins_lines_above_and_below_its_player():
    rows = [
        (262.0, ["", "", "", "", "", "", "Injury/Illness - Left Knee, Heel; Left"]),
        (248.0, ["", "", "", "", "Smith, Jalen", "Out", "Knee Bone Bruise, Left Heel"]),
        (233.9, ["", "", "", "", "", "", "Contusion"]),
        (212.0, ["", "", "", "", "Turner, Myles", "Out", "Injury/Illness - Back; Spasms"]),
    ]
    joined, count = history.attach_three_line_reasons(rows)
    assert count == 1 and len(joined) == 2
    assert joined[0][1][6] == (
        "Injury/Illness - Left Knee, Heel; Left Knee Bone Bruise, Left Heel Contusion"
    )
    assert history.attach_three_line_reasons(rows[:2]) == (rows[:2], 0)


def test_page_continuation_extends_a_two_line_reason():
    first = [
        (500, TITLE),
        (450, HEADER),
        _row(420, "Utah Jazz", "Clarkson, Jordan", "Out", "Injury/Illness - Back; Spasms", GAME),
        (407, [(350, "Injury/Illness - Right Index Finger;")]),
        (400, [(210, "Smart, Marcus"), (290, "Out")]),
        (393, [(350, "Partial Extensor Hood Tear; Injury")]),
    ]
    second = [(500, TITLE), (450, HEADER), (400, [(350, "Management")])]
    report = history.parse_historical([first, second], PUBLISHED)
    (utah,) = [item for item in report.submissions if item.team == "Utah Jazz"]
    smart = [player for player in utah.players if player.name.startswith("Smart")][0]
    assert smart.reason == (
        "Injury/Illness - Right Index Finger; Partial Extensor Hood Tear; Injury Management"
    )
    assert utah.status == "reported" and report.page_continuations == 1
