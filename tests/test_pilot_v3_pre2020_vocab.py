"""Pre-2020 V3 pairs learned from joined V2/V3 archives (#490), scoped pre-2018 by #508."""

from __future__ import annotations

import pytest
from test_pilot_v3_events import A1, AWAY, GAME, H1, HOME, LIVE, ROSTER, v3

from bil.data.pilot_inputs import GameIssue
from bil.data.pilot_v3_events import rebuild_game

# (actionType, subType, personId, teamId, description, (EVENTMSGTYPE, EVENTMSGACTIONTYPE)).
# Codes learned at 100% modal agreement and 100% period match on joined V2/V3 events in
# 2002-03, 2003-04, 2011-12, 2013-14, 2016-17 and 2017-18 (regular and playoffs).
LEARNED = [
    ("Timeout", "Short", HOME, 0, "HOME Timeout: Short", (9, 2)),
    ("Timeout", "Official", 0, 0, "Timeout: Official", (9, 4)),
    ("Timeout", "Official TV", 0, 0, "Timeout: Official TV", (9, 3)),
    ("Timeout", "", 0, 0, "Timeout: No Timeout", (9, 0)),
    ("Ejection", "Second Technical", H1, HOME, "H1 Ejection:Second Technical", (11, 1)),
    ("Ejection", "Second Flagrant Type 1", H1, HOME, "H1 Ejection:Second Flagrant Type 1", (11, 2)),
    ("Ejection", "First Flagrant Type 2", A1, AWAY, "A1 Ejection:First Flagrant Type 2", (11, 3)),
    ("Ejection", "", H1, HOME, "H1 Ejection:No Ejection", (11, 0)),
    ("Foul", "Inbound", A1, AWAY, "A1 IN.FOUL (P1.T1)", (6, 5)),
    ("Foul", "Personal Block", A1, AWAY, "A1 Personal Block Foul (P1.T1)", (6, 27)),
    ("Foul", "Shooting Block", A1, AWAY, "A1 Shooting Block Foul (P1.T1)", (6, 29)),
    ("Foul", "Elbow", A1, AWAY, "A1 ELBOW.FOUL (P1.T1)", (6, 7)),
    ("Free Throw", "Free Throw Clear Path", H1, HOME, "H1 Free Throw Clear Path (1 PTS)", (3, 17)),
    ("Rebound", "Dead Ball Rebound", H1, HOME, "H1 REBOUND (Off:1 Def:9)", (4, 2)),
    ("Violation", "", A1, AWAY, "A1 Violation:No Violation", (7, 0)),
]


@pytest.mark.parametrize(
    ("kind", "sub", "person", "team", "text", "code"),
    LEARNED,
    ids=[f"{kind}/{sub or '<empty>'}" for kind, sub, *_rest in LEARNED],
)
def test_pre2020_rule_pairs_rebuild_to_learned_v2_codes(
    kind: str, sub: str, person: int, team: int, text: str, code: tuple[int, int]
) -> None:
    action = v3(90, 90, kind, sub, person, team, text)
    events = rebuild_game("0021700001", [*GAME, action], LIVE, (HOME, AWAY), HOME, ROSTER)
    row = next(e.fields for e in events if e.fields["EVENTNUM"] == "90")
    assert (int(row["EVENTMSGTYPE"]), int(row["EVENTMSGACTIONTYPE"])) == code


@pytest.mark.parametrize(
    ("kind", "sub"),
    [("Timeout", "Advance"), ("Foul", "Bench")],
    ids=["Timeout/Advance", "Foul/Bench"],
)
def test_still_unmapped_pairs_quarantine(kind: str, sub: str) -> None:
    action = v3(90, 90, kind, sub, H1, HOME, "H1 example")
    with pytest.raises(GameIssue) as excinfo:
        rebuild_game("0021700001", [*GAME, action], LIVE, (HOME, AWAY), HOME, ROSTER)
    assert excinfo.value.code == "v3_unmapped_action"


@pytest.mark.parametrize(
    ("kind", "sub", "person", "team", "text"),
    [
        ("Violation", "", A1, AWAY, "A1 Violation:No Violation"),
        ("Timeout", "", 0, 0, "Timeout: No Timeout"),
        ("Ejection", "", H1, HOME, "H1 Ejection:No Ejection"),
        ("Timeout", "Short", HOME, 0, "HOME Timeout: Short"),
    ],
    ids=["Violation/<empty>", "Timeout/<empty>", "Ejection/<empty>", "Timeout/Short"],
)
def test_pre2020_pairs_quarantine_on_modern_seasons(
    kind: str, sub: str, person: int, team: int, text: str
) -> None:
    # #508: the pairs are season-gated (<2018), so a 2025-26 archive emitting them -
    # above all the blank-subtype wildcards - fails closed instead of mapping.
    action = v3(90, 90, kind, sub, person, team, text)
    with pytest.raises(GameIssue) as excinfo:
        rebuild_game("0022500001", [*GAME, action], LIVE, (HOME, AWAY), HOME, ROSTER)
    assert excinfo.value.code == "v3_unmapped_action"


def test_pre2020_gate_boundary_and_century_pivot() -> None:
    from bil.data.pilot_v3_events import _is_pre2020_game

    assert _is_pre2020_game("0021700001") is True  # 2017-18: last evidenced season
    assert _is_pre2020_game("0021800001") is False  # 2018-19: gated out
    assert _is_pre2020_game("0029600001") is True  # 1996-97: 19xx pivot
    assert _is_pre2020_game("0041700001") is True  # playoffs prefix
    assert _is_pre2020_game("0022500001") is False  # 2025-26 modern
    assert _is_pre2020_game("garbage") is False  # malformed ids fail closed
    assert _is_pre2020_game("1231700001") is False  # unknown prefix
