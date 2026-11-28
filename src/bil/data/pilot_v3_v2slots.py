"""V3 events with the secondary players taken from the same game's V2 rows (#163).

``v3-live-events-2`` rebuilds V2-schema rows from V3 actions and takes the secondary players
V3 lacks (assist, steal, block, foul drawn, jump-ball players, substitution in/out) from NBA
liveData. liveData is absent from the pinned archive before 2020–21. This experimental
source, ``v3-v2slots-1``, keeps V3 actions, their order and every revision-2 rule, and
synthesizes those liveData actions from the game's V2 rows, joined by EVENTNUM. The frozen
``rebuild_game`` consumes the synthetic actions unchanged, so the two sources differ only in
where the secondary players come from.

A V2 row is trusted only where it demonstrably describes the same event. Every rebuilt event
whose type takes a V2 secondary slot (field goals, turnovers, fouls, substitutions, jump balls)
must have a V2 row with the same event number, event type and period, or the game is
quarantined as ``v3_v2_mismatch``. A missing or mismatched V2 row never leaves a slot silently
empty.

What V2 cannot supply: liveData names are left empty, so a substitution pairs with its
incoming player by event number rather than by surname; liveData ``teamId`` of a jump ball
(the recovering team) is read only when V2 PLAYER3 holds a team id. Everything else
``rebuild_game`` takes from liveData has a V2 slot.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from bil.data.pilot_inputs import GameIssue, RawEvent, archive_rows, nba_game_id
from bil.data.pilot_v3_events import LIVE_FIELDS, Action, rebuild_game, v3_actions

V2_SLOTS_VERSION = "v3-v2slots-1"
MIN_TEAM_ID = 1610612737
MAX_TEAM_ID = 1610612766
CLOCK = re.compile(r"(\d+):(\d+)")


def _int(value: str) -> int:
    return int(float(value)) if value not in ("", "NA") else 0


def _live_clock(value: str) -> str:
    match = CLOCK.fullmatch(value.strip())
    return f"PT{int(match[1]):02d}M{match[2]}.00S" if match else ""


def _is_team(player: int) -> bool:
    return MIN_TEAM_ID <= player <= MAX_TEAM_ID


def live_from_v2(rows: Sequence[Mapping[str, str]]) -> list[Action]:
    """liveData-shaped actions for one game, from its V2 rows.

    Shapes follow what ``rebuild_game`` and ``_Substitutions`` read: one row per event
    number carrying the secondary-player id field its type uses. A substitution is an ``out``
    row at the event number, its own ``in`` row, and an inert separator row, so each
    substitution forms its own batch and pairs exactly. Lines are unique negatives.
    """
    live: list[Action] = []

    def add(number: int, kind: str, sub: str, row: Mapping[str, str], **extra: str) -> None:
        fields = dict.fromkeys(LIVE_FIELDS, "")
        fields.update(
            actionNumber=str(number),
            actionType=kind,
            subType=sub,
            period=str(_int(row.get("PERIOD", ""))),
            clock=_live_clock(row.get("PCTIMESTRING", "")),
            **extra,
        )
        live.append(Action(-len(live) - 1, fields))

    for row in rows:
        number = _int(row["EVENTNUM"])
        kind = _int(row["EVENTMSGTYPE"])
        p1, p2, p3 = (_int(row[f"PLAYER{n}_ID"]) for n in (1, 2, 3))
        team1 = _int(row["PLAYER1_TEAM_ID"])
        team2 = _int(row["PLAYER2_TEAM_ID"])
        base = {"personId": str(p1), "teamId": str(team1)}
        if kind == 8:
            add(number, "substitution", "out", row, **base)
            add(
                number,
                "substitution",
                "in",
                row,
                personId=str(p2),
                teamId=str(team2 or team1),
            )
            # A non-substitution row ends the batch, so the next substitution starts its own.
            add(number, "v2slot", "", row)
        elif kind == 1:
            add(number, "v2slot", "", row, assistPersonId=str(p2), **base)
        elif kind == 2:
            add(number, "v2slot", "", row, blockPersonId=str(p3), **base)
        elif kind == 5:
            add(number, "v2slot", "", row, stealPersonId=str(p2), **base)
        elif kind == 6:
            add(
                number,
                "v2slot",
                "",
                row,
                foulDrawnPersonId=str(p2),
                personIdsFilter=f"[{p1}, {p2}]",
                **base,
            )
        elif kind == 10:
            recovered = str(p3) if p3 and not _is_team(p3) else ""
            add(
                number,
                "v2slot",
                "",
                row,
                jumpBallWonPersonId=str(p1),
                jumpBallLostPersonId=str(p2),
                jumpBallRecoverdPersonId=recovered,
                personId=recovered,
                teamId=str(p3) if _is_team(p3) else "",
            )
        else:
            add(number, "v2slot", "", row, **base)
    return live


SLOT_TYPES = frozenset({1, 2, 5, 6, 8, 10})  # V2 event types whose secondary slots V2 supplies


def slot_mismatch(events: Sequence[RawEvent], rows: Sequence[Mapping[str, str]]) -> int | None:
    """The first slot-bearing rebuilt event without a V2 row of the same number, type and period."""
    v2: dict[int, set[tuple[int, int]]] = defaultdict(set)
    for row in rows:
        v2[_int(row["EVENTNUM"])].add((_int(row["EVENTMSGTYPE"]), _int(row.get("PERIOD", ""))))
    for event in events:
        kind = _int(event.fields["EVENTMSGTYPE"])
        if kind not in SLOT_TYPES:
            continue
        number = _int(event.fields["EVENTNUM"])
        if (kind, _int(event.fields["PERIOD"])) not in v2.get(number, ()):
            return number
    return None


def v2_rows(path: Path) -> dict[str, list[dict[str, str]]]:
    games: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in archive_rows(path):
        games[nba_game_id(row["GAME_ID"])].append(row)
    return dict(games)


def v2slots_games(
    v3_path: Path,
    v2_path: Path,
    boxes: Mapping[str, tuple[tuple[int, int], int | None, Mapping[int, int]]],
) -> Iterator[tuple[str, list[RawEvent] | GameIssue]]:
    """Each box game's rebuilt V2 rows, or the GameIssue that stopped the rebuild."""
    actions = v3_actions(v3_path)
    v2 = v2_rows(v2_path)
    for game_id in sorted(actions):
        if game_id not in boxes:
            continue
        teams, home, roster = boxes[game_id]
        if game_id not in v2:
            yield game_id, GameIssue("v3_v2_missing", "The game has no V2 rows")
            continue
        try:
            events = rebuild_game(
                game_id, actions[game_id], live_from_v2(v2[game_id]), teams, home, roster
            )
        except GameIssue as issue:
            yield game_id, issue
            continue
        number = slot_mismatch(events, v2[game_id])
        if number is not None:
            yield (
                game_id,
                GameIssue(
                    "v3_v2_mismatch",
                    "A slot-bearing V3 event has no V2 row of the same number, type and period",
                    number,
                ),
            )
            continue
        yield game_id, events
