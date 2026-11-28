"""The V3 event source with V2-supplied secondary players (#163), on a synthetic game."""

from __future__ import annotations

import csv
import io
import tarfile
from pathlib import Path

import pytest
from test_pilot_v3_events import (
    A1,
    A2,
    A3,
    AWAY,
    GAME,
    H1,
    H2,
    H3,
    HOME,
    LIVE,
    ROSTER,
    _archive,
    v3,
)

from bil.data.pilot_inputs import GameIssue, RawEvent
from bil.data.pilot_v3_events import V2_HEADERS, Action, rebuild_game
from bil.data.pilot_v3_v2slots import live_from_v2, slot_mismatch, v2slots_games


def v2(
    number: int,
    kind: int,
    p1: int = 0,
    p2: int = 0,
    p3: int = 0,
    clock: str = "11:00",
    action: int = 0,
) -> dict[str, str]:
    row = dict.fromkeys(V2_HEADERS, "")
    team = {**ROSTER, **{HOME: HOME, AWAY: AWAY}}
    row.update(
        GAME_ID="0022200001",
        EVENTNUM=str(number),
        EVENTMSGTYPE=str(kind),
        EVENTMSGACTIONTYPE=str(action),
        PERIOD="1",
        PCTIMESTRING=clock,
        PLAYER1_ID=str(p1),
        PLAYER2_ID=str(p2),
        PLAYER3_ID=str(p3),
        PLAYER1_TEAM_ID=str(team.get(p1, "")),
        PLAYER2_TEAM_ID=str(team.get(p2, "")),
        PLAYER3_TEAM_ID=str(team.get(p3, "")),
    )
    return row


# V2 rows carrying exactly the secondary players the synthetic liveData in the V3 tests holds.
V2_ROWS = [
    v2(2, 12),
    v2(4, 10, H1, A1, H3, "12:00"),
    v2(14, 6, A1, H1, action=2),
    v2(12, 1, A2, A3),
    v2(17, 8, A1, A3, clock="10:58"),
]

# The game's other slot-bearing events: V2 rows with no secondary player, as V2 writes them.
COMPLETE_ROWS = [
    *V2_ROWS,
    v2(7, 2),
    v2(10, 5),
    *(v2(number, 1) for number in range(30, 38)),
]


def rows(game: list[Action], live: list[Action]) -> list[dict[str, str]]:
    events = rebuild_game("0022200001", game, live, (HOME, AWAY), HOME, ROSTER)
    return [e.fields for e in events]


def test_v2_slots_reproduce_the_livedata_rebuild() -> None:
    assert rows(GAME, live_from_v2(V2_ROWS)) == rows(GAME, LIVE)
    assert rows(GAME, live_from_v2(COMPLETE_ROWS)) == rows(GAME, LIVE)


def test_mapping_by_event_type() -> None:
    table = [
        v2(1, 1, A2, A3),
        v2(2, 2, A2, 0, H2),
        v2(3, 5, H1, A1),
        v2(4, 6, A1, H1, action=2),
        v2(5, 10, H1, A1, H3),
        v2(6, 10, H1, A1, AWAY),
        v2(7, 4, H1),
    ]
    live = {a.fields["actionNumber"]: a.fields for a in live_from_v2(table)}
    assert live["1"]["assistPersonId"] == str(A3)
    assert live["2"]["blockPersonId"] == str(H2)
    assert live["3"]["stealPersonId"] == str(A1)
    assert live["4"]["foulDrawnPersonId"] == str(H1)
    assert (live["5"]["jumpBallWonPersonId"], live["5"]["jumpBallLostPersonId"]) == (
        str(H1),
        str(A1),
    )
    assert live["5"]["jumpBallRecoverdPersonId"] == str(H3)
    # A recovering team id in PLAYER3 is the liveData teamId, not a recovering player.
    assert live["6"]["jumpBallRecoverdPersonId"] == "" and live["6"]["teamId"] == str(AWAY)
    assert live["7"]["assistPersonId"] == "" and live["7"]["personId"] == str(H1)


def test_substitutions_pair_exactly_inside_one_stoppage() -> None:
    subs = [v2(40, 8, A1, A3), v2(41, 8, A2, A1), v2(42, 8, H1, H3)]
    live = live_from_v2([v2(17, 8, A1, A3), *subs])
    kinds = [(a.fields["subType"], a.fields["personId"]) for a in live if a.fields["subType"]]
    assert kinds[2:] == [
        ("out", str(A1)),
        ("in", str(A3)),
        ("out", str(A2)),
        ("in", str(A1)),
        ("out", str(H1)),
        ("in", str(H3)),
    ]
    assert len({a.line for a in live}) == len(live)
    game = [
        v3(41, 40, "Substitution", "", A1, AWAY, "SUB: X FOR Y"),
        v3(42, 41, "Substitution", "", A2, AWAY, "SUB: Q FOR R"),
        v3(43, 42, "Substitution", "", H1, HOME, "SUB: S FOR T"),
        *GAME,
    ]
    out = {e["EVENTNUM"]: e for e in rows(game, live)}
    assert [out[n]["PLAYER2_ID"] for n in ("40", "41", "42")] == [str(A3), str(A1), str(H3)]
    assert out["41"]["PLAYER2_TEAM_ID"] == str(AWAY)


def test_double_foul_pair_is_the_v2_player_pair() -> None:
    [action] = live_from_v2([v2(5, 6, H1, A1, action=6)])
    assert [int(p) for p in action.fields["personIdsFilter"].strip("[]").split(", ")] == [H1, A1]


def test_missing_v2_event_and_missing_game(tmp_path: Path) -> None:
    unpaired = [r for r in V2_ROWS if r["EVENTNUM"] != "17"]
    with pytest.raises(GameIssue) as excinfo:
        rows(GAME, live_from_v2(unpaired))
    assert excinfo.value.code == "v3_substitution_unpaired"
    # rebuild_game alone would leave the secondary slots empty; slot_mismatch catches it.
    bare = rows(GAME, live_from_v2([v2(17, 8, A1, A3)]))
    assert {e["EVENTNUM"]: e["PLAYER2_ID"] for e in bare}["12"] == "0"
    bare_events = [RawEvent(e, []) for e in bare]
    assert slot_mismatch(bare_events, [v2(17, 8, A1, A3)]) is not None
    assert slot_mismatch([RawEvent(e, []) for e in rows(GAME, LIVE)], COMPLETE_ROWS) is None
    v3_path = _archive(tmp_path / "nbastatsv3_2017.tar.xz", GAME)
    v2_path = tmp_path / "nbastats_2017.tar.xz"
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(V2_HEADERS))
    writer.writeheader()
    for row in COMPLETE_ROWS:
        writer.writerow({**row, "GAME_ID": "22200001"})
    data = stream.getvalue().encode()
    with tarfile.open(v2_path, "w:xz") as archive:
        member = tarfile.TarInfo("nbastats_2017.csv")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    boxes = {"0022200001": ((HOME, AWAY), HOME, ROSTER)}
    [(game_id, events)] = v2slots_games(v3_path, v2_path, boxes)
    assert game_id == "0022200001" and not isinstance(events, GameIssue)
    assert [e.fields for e in events] == rows(GAME, LIVE)
    # A V2 row of another type at a slot-bearing event number quarantines the game.
    retyped = tmp_path / "nbastats_retyped_2017.tar.xz"
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(V2_HEADERS))
    writer.writeheader()
    for row in COMPLETE_ROWS:
        changed = {"EVENTMSGTYPE": "4"} if row["EVENTMSGTYPE"] == "1" else {}
        writer.writerow({**row, **changed, "GAME_ID": "22200001"})
    data = stream.getvalue().encode()
    with tarfile.open(retyped, "w:xz") as archive:
        member = tarfile.TarInfo("nbastats_2017.csv")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    [(_, wrong)] = v2slots_games(v3_path, retyped, boxes)
    assert isinstance(wrong, GameIssue) and wrong.code == "v3_v2_mismatch"
    # A game absent from the V2 file quarantines.
    other = _archive(tmp_path / "nbastatsv3_2018.tar.xz", GAME, game_id="22200002")
    [(_, gone)] = v2slots_games(other, v2_path, {"0022200002": ((HOME, AWAY), HOME, ROSTER)})
    assert isinstance(gone, GameIssue) and gone.code == "v3_v2_missing"
