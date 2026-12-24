"""Recover quarantined games from official evidence, without relaxing a check (#933, #935, #941).

A game is normally rejected when its play-by-play has any defect. Most defects are clerical: a
franchise written with its later ID, a period marker with the wrong clock, a rebound typed two
seconds late. This module repairs those *inputs* and hands the game back to the unchanged builder.
Every hard check still decides: final score, period scores, every player's minutes, every player's
plus-minus, five known players a side, shooters on court.

Rules, in the order they are tried (:func:`recover`):

1. **Franchise ID.** From 1996-97 to 2001-02 the source writes Charlotte's *team* rows (team
   rebounds, shot-clock turnovers) under the franchise's later New Orleans ID. It is the only rule
   applied to games that already pass, because it corrects who had the ball there too.
2. **Facts.** Period markers belong at the period's full clock and at zero; a player ID absent from
   the box is the one teammate in it with the same surname; a reference score comes from the
   official line score when V3's own marker row is missing or wrong; a box log whose plus-minus
   breaks the identity (a team's values sum to five times its margin) is replaced by the NBA's V3
   box, when that one satisfies it. A type code that contradicts its own row is corrected
   (:func:`labels`).
3. **Order.** Events are entered in EVENTNUM order and the file is sorted by clock, so an event
   typed a few seconds late lands after the play it belongs to. Candidate orders follow EVENTNUM and
   move clocks by at most a stated number of seconds.

Candidates are ranked by contradictions left, then by size. data.nba.com's event sequence (from
2017-18) settles ties. Possessions that another passing candidate tells differently, with as good a
claim, are marked ``unresolved``. An accepted game must also start every period with players the NBA lists on court at that moment.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

import duckdb

from bil.data import stats_mirror
from bil.data.pilot_inputs import GameBox, PlayerBox, RawEvent, V3Game
from bil.data.pilot_normalize import Row, Rows
from bil.data.pilot_sources import sha256_file
from bil.data.pilot_v3_native import SUFFIX, fold

VERSION = "recovery-m15-2"
CHARLOTTE, NEW_ORLEANS = "1610612766", "1610612740"
CHARLOTTE_YEARS = range(1996, 2002)
ID_COLUMNS = tuple(f"PLAYER{n}{end}" for n in (1, 2, 3) for end in ("_ID", "_TEAM_ID"))
DESCRIPTIONS = ("HOMEDESCRIPTION", "NEUTRALDESCRIPTION", "VISITORDESCRIPTION")
# Largest clock correction, in seconds, for each order candidate. Zero reorders within a clock.
SHIFTS = (0, 3, 8, 24)
# Larger corrections are not tried once some order passes.
SMALL_SHIFT = 3
BOX_LOG, BOX_CORRECTED = "player_game_logs.parquet", "box_plus_minus_corrected"
# One entry of a box correction's detail: player, logged value, corrected value.
CORRECTION = re.compile(r"(\d+) (-?\d+)->(-?\d+)")
CODES = (
    "franchise_id_alias",
    "player_id_alias",
    "event_label_repair",
    "period_marker_repair",
    "official_line_score",
    BOX_CORRECTED,
    "event_order_repair",
    "event_order_disputed",
)
# Team IDs are above every player ID.
TEAM_IDS = 1_610_000_000
START, END, SUBSTITUTION, REBOUND = "12", "13", "8", "4"
FOUL_TURNOVER, ONE_OF_ONE, ONE_OF_TWO, TWO_OF_TWO = "5", "10", "11", "12"
SHOT_CLOCK, LANE_VIOLATION = "11", "17"
TECHNICAL_THROW, AWAY_FROM_PLAY = "16", "6"
TECHNICAL_FOULS = frozenset({"11", "12", "13", "18", "19", "25", "30"})
# Free throws 1 of 2, 2 of 2, 1 of 3, 2 of 3, 3 of 3.
TRIP = ("11", "12", "13", "14", "15")
# The team's running count in "Davis No Turnover (P2.T8)".
TURNOVER_COUNT = re.compile(r"\(P\d+\.T(\d+)\)")
# Rows that can stand between a basket and its and-one.
DEAD = frozenset({"6", "7", "8", "9", "18"})
# A miss that touched no rim runs the shot clock out within this many seconds.
SHOT_CLOCK_S = 5
# Rows that can stand between a miss and its rebound.
BETWEEN = frozenset({"6", "7", "8", "9", "10", "11", "18"})
# Rows that say nothing about who has the ball, ignored when two reconstructions are compared.
SILENT = frozenset({"substitution", "timeout", "replay", "other", "period_start", "period_end"})


@dataclass(frozen=True)
class Evidence:
    """Official facts about one game, from the NBA Stats mirror."""

    # Cumulative (home, away) points at the end of each period.
    line_score: Mapping[int, tuple[int, int]] = field(default_factory=dict)
    # Everyone listed at the start of a period: the five starters, and those they replaced.
    period_start: Mapping[tuple[int, int], frozenset[int]] = field(default_factory=dict)
    names: Mapping[int, str] = field(default_factory=dict)
    plus_minus: Mapping[int, int] = field(default_factory=dict)
    # data.nba.com's own sequence number for each V2 event, from 2017-18.
    order: Mapping[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Inputs:
    """What the builder reads for one game."""

    game: GameBox
    roster: dict[int, PlayerBox]
    events: list[RawEvent]
    reference: V3Game | None
    notes: tuple[tuple[str, str], ...] = ()

    def noted(self, code: str, detail: str, **changes: object) -> Inputs:
        return replace(self, notes=(*self.notes, (code, detail)), **changes)  # type: ignore[arg-type]


def load_evidence(tables: Path, games: Iterable[str]) -> dict[str, Evidence]:
    wanted = sorted(set(games))
    with duckdb.connect() as db:
        for table in ("line_score", "period_start", "box"):
            stats_mirror.load(tables, table, db)
        db.execute("CREATE TABLE wanted AS SELECT unnest(?) AS game_id", [wanted])
        lines: dict[str, dict[int, dict[bool, int]]] = defaultdict(lambda: defaultdict(dict))
        finals: dict[str, dict[bool, int]] = defaultdict(dict)
        for game, home, period, points, final in db.execute(
            "SELECT game_id, home, period, points, final FROM line_score JOIN wanted "
            "USING (game_id) WHERE home IS NOT NULL ORDER BY period"
        ).fetchall():
            lines[game][period][home] = points
            finals[game][home] = final
        starts: dict[str, dict[tuple[int, int], set[int]]] = defaultdict(lambda: defaultdict(set))
        for game, period, team, player in db.execute(
            "SELECT game_id, period, team_id, player_id FROM period_start JOIN wanted "
            "USING (game_id)"
        ).fetchall():
            starts[game][period, team].add(player)
        names: dict[str, dict[int, str]] = defaultdict(dict)
        plus: dict[str, dict[int, int]] = defaultdict(dict)
        for game, player, name, value in db.execute(
            "SELECT game_id, player_id, player, plus_minus FROM box JOIN wanted USING (game_id)"
        ).fetchall():
            names[game][player] = name
            if value is not None:
                plus[game][player] = int(value)
    out = {}
    for game in wanted:
        total, cumulative = [0, 0], {}
        for period, sides in sorted(lines[game].items()):
            if sides.keys() != {True, False}:
                break
            total = [total[0] + sides[True], total[1] + sides[False]]
            cumulative[period] = (total[0], total[1])
        if not cumulative or total != [finals[game].get(True), finals[game].get(False)]:
            cumulative = {}  # a line score that does not add up to its own total is no evidence
        out[game] = Evidence(
            cumulative,
            {key: frozenset(players) for key, players in starts[game].items()},
            names[game],
            plus[game],
        )
    return out


# --- facts ------------------------------------------------------------------


def _clock(event: RawEvent) -> int:
    minutes, seconds = event.fields["PCTIMESTRING"].split(":")
    return int(minutes) * 60 + int(seconds)


def _kind(event: RawEvent) -> str:
    return event.fields["EVENTMSGTYPE"]


def _number(event: RawEvent) -> int:
    return int(event.fields["EVENTNUM"])


def _length(period: int) -> int:
    return 720 if period <= 4 else 300


def _with(event: RawEvent, **fields: str) -> RawEvent:
    return RawEvent({**event.fields, **fields}, event.row_numbers)


def _reclock(event: RawEvent, seconds: int) -> RawEvent:
    return _with(event, PCTIMESTRING=f"{seconds // 60}:{seconds % 60:02d}")


def franchise_ids(inputs: Inputs, year: int) -> Inputs:
    """Charlotte's own team ID in place of New Orleans's, in games Charlotte played."""
    teams = {str(inputs.game.home_id), str(inputs.game.away_id)}
    if year not in CHARLOTTE_YEARS or CHARLOTTE not in teams or NEW_ORLEANS in teams:
        return inputs
    events, changed = [], 0
    for event in inputs.events:
        wrong = {c: CHARLOTTE for c in ID_COLUMNS if event.fields.get(c) == NEW_ORLEANS}
        changed += bool(wrong)
        events.append(_with(event, **wrong) if wrong else event)
    if not changed:
        return inputs
    return inputs.noted(
        "franchise_id_alias",
        f"{changed} Charlotte team rows carried New Orleans's team ID",
        events=events,
    )


def period_markers(inputs: Inputs) -> Inputs:
    """One start row at the full clock and one end row at zero for every period."""
    by_period: dict[int, list[RawEvent]] = defaultdict(list)
    for event in inputs.events:
        by_period[int(event.fields["PERIOD"])].append(event)
    if not by_period or sorted(by_period) != list(range(1, max(by_period) + 1)):
        return inputs
    events: list[RawEvent] = []
    fixes: list[str] = []
    fresh = max(_number(e) for e in inputs.events) + 1
    for period, rows in sorted(by_period.items()):
        full = _length(period)
        starts = [e for e in rows if _kind(e) == START]
        ends = [e for e in rows if _kind(e) == END]
        middle = [e for e in rows if _kind(e) not in (START, END)]
        if starts:
            if _clock(starts[0]) != full:
                fixes.append(f"period {period} start at {starts[0].fields['PCTIMESTRING']}")
            elif rows[0] is not starts[0]:
                fixes.append(f"period {period} start after other rows")
            starts = [_reclock(e, full) for e in starts]
        elif middle and not (_kind(middle[0]) == "10" and _clock(middle[0]) == full):
            starts = [_marker(middle[0], START, fresh, full)]
            fresh += 1
            fixes.append(f"period {period} start missing")
        if not ends and middle:
            ends = [_marker(middle[-1], END, fresh, 0)]
            fresh += 1
            fixes.append(f"period {period} end missing")
        elif len(ends) > 1:
            if len({(e.fields["PCTIMESTRING"], e.fields["SCORE"]) for e in ends}) == 1:
                ends = ends[:1]
                fixes.append(f"period {period} end repeated")
        elif ends and (_clock(ends[0]) != 0 or rows[-1] is not ends[0]):
            ends = [_reclock(ends[0], 0)]
            fixes.append(f"period {period} end out of place")
        events += [*starts, *middle, *ends]
    if not fixes:
        return inputs
    return inputs.noted("period_marker_repair", "; ".join(fixes), events=events)


def _marker(near: RawEvent, kind: str, number: int, seconds: int) -> RawEvent:
    """A period marker the source lacks. It points at the neighbouring source row."""
    blank = {c: "" for c in near.fields if c not in ("GAME_ID", "PERIOD")}
    row = RawEvent({**near.fields, **blank}, list(near.row_numbers))
    row.fields.update(EVENTNUM=str(number), EVENTMSGTYPE=kind, EVENTMSGACTIONTYPE="0")
    for column in ("PLAYER1_ID", "PLAYER2_ID", "PLAYER3_ID"):
        row.fields[column] = "0"
    return _reclock(row, seconds)


def player_ids(inputs: Inputs, evidence: Evidence) -> Inputs:
    """An actor absent from the box is the one teammate in it with his printed surname.

    Someone with a play or a substitution must have a box line, so an unknown ID is a wrong ID.
    """
    strangers: dict[tuple[str, str], set[str]] = defaultdict(set)
    for event in inputs.events:
        for n in (1, 2, 3):
            text, team = event.fields[f"PLAYER{n}_ID"], event.fields[f"PLAYER{n}_TEAM_ID"]
            if not text.isdecimal() or not team or int(text) == 0:
                continue
            if int(text) not in inputs.roster and text != team:
                strangers[text, team].add(_printed(event, n))
    alias: dict[tuple[str, str], str] = {}
    for (text, team), printed in strangers.items():
        surnames = {_surname(name) for name in printed if name} - {""}
        fits = [
            player
            for player, box in inputs.roster.items()
            if str(box.team_id) == team
            and box.minutes_ms > 0
            and _surname(evidence.names.get(player, "")) in surnames
        ]
        if len(surnames) == 1 and len(fits) == 1:
            alias[text, team] = str(fits[0])
    if not alias:
        return inputs
    events = [
        _with(
            e,
            **{
                f"PLAYER{n}_ID": alias[key]
                for n in (1, 2, 3)
                if (key := (e.fields[f"PLAYER{n}_ID"], e.fields[f"PLAYER{n}_TEAM_ID"])) in alias
            },
        )
        for e in inputs.events
    ]
    reference = inputs.reference
    if reference is not None:
        # V3's substitutions carry no team, so an ID that means two players there stays as it is.
        meant = {old: new for (old, _), new in alias.items()}
        for (old, _), new in alias.items():
            if meant.get(old) != new:
                meant.pop(old, None)
        substitutions: Counter[tuple[str, str, str]] = Counter()
        for (p, t, who), n in reference.substitutions.items():
            substitutions[p, t, meant.get(who, who)] += n
        reference = replace(reference, substitutions=substitutions)
    detail = ", ".join(f"{old} is {new}" for (old, _), new in sorted(alias.items()))
    return inputs.noted("player_id_alias", detail, events=events, reference=reference)


def _printed(event: RawEvent, n: int) -> str:
    """The name on the row, or the incoming player's from ``SUB: Booker FOR Price``."""
    name = event.fields[f"PLAYER{n}_NAME"]
    if name or n != 2 or _kind(event) != SUBSTITUTION:
        return name
    text = next((event.fields[c] for c in DESCRIPTIONS if "SUB: " in event.fields[c]), "")
    return text.partition("SUB: ")[2].partition(" FOR ")[0]


def _surname(name: str) -> str:
    return SUFFIX.sub("", fold(name)).rpartition(" ")[2]


def official_periods(inputs: Inputs, evidence: Evidence) -> Inputs:
    """The official line score as reference, when it matches the box and V3's markers do not."""
    game, reference, lines = inputs.game, inputs.reference, evidence.line_score
    if reference is None or not lines or reference.periods == lines:
        return inputs
    if lines[max(lines)] != (game.home_points, game.away_points):
        return inputs
    wrong = sorted(p for p in lines if reference.periods.get(p) != lines[p])
    return inputs.noted(
        "official_line_score",
        f"V3 has no or a different score for period {', '.join(map(str, wrong))}",
        reference=replace(reference, periods=dict(lines)),
    )


def _identity(game: GameBox, roster: Mapping[int, PlayerBox]) -> bool:
    """Whether each team's plus-minus sums to five times its margin."""
    totals: Counter[int] = Counter()
    for box in roster.values():
        totals[box.team_id] += box.plus_minus
    margin = game.home_points - game.away_points
    return totals[game.home_id] == 5 * margin and totals[game.away_id] == -5 * margin


def box_plus_minus(inputs: Inputs, evidence: Evidence) -> Inputs:
    """The V3 box's plus-minus, when the log's cannot be true and the V3 box's can."""
    if _identity(inputs.game, inputs.roster):
        return inputs
    roster = {
        player: replace(box, plus_minus=evidence.plus_minus.get(player, box.plus_minus))
        for player, box in inputs.roster.items()
    }
    if not _identity(inputs.game, roster):
        return inputs
    changed = {p: roster[p].plus_minus for p in roster if roster[p] != inputs.roster[p]}
    detail = ", ".join(f"{p} {inputs.roster[p].plus_minus}->{v}" for p, v in changed.items())
    return inputs.noted(BOX_CORRECTED, detail, roster=roster)


def _moment(event: RawEvent) -> tuple[str, str]:
    return event.fields["PERIOD"], event.fields["PCTIMESTRING"]


def labels(inputs: Inputs) -> Inputs:
    """Type codes that contradict the row's own text or its neighbours, mostly in 2017-18.

    * A turnover coded "No Turnover" that raises the team's printed turnover count by one, by a
      player who fouled at that clock, is an offensive foul. The parser would otherwise miss the
      change of possession.
    * A free throw coded "1 of 1" beside the same shooter's "2 of 2" is the first of two.
    * An and-one belongs at the clock of its basket, which is at most three seconds away.
    * A single free throw that completes no basket, against a team just charged with a technical
      that has no free throw of its own, is that technical's. If more throws than technicals are
      unexplained, none is relabeled.
    * A shooter's two free throws coded "1 of 1" at one clock, after a single foul, are the first
      and second of two. So is a single one followed by his team's lane violation, which cost the
      second.
    * A team that runs out the shot clock right after its miss still had the ball, so the team
      rebound between them was not the other side's.
    * An away-from-play foul that alone gives the other team two free throws is an ordinary
      penalty foul. The real penalty is one free throw, and the team keeps the ball.
    * The free throws of one trip are taken in the order they are numbered.
    """
    events, fixes = _free_throw_order(inputs.events)
    fouls = {(_moment(e), e.fields["PLAYER1_ID"]) for e in events if _kind(e) == "6"}
    counts = Counter(
        (_side(e), n) for e in events if _kind(e) == "5" and (n := _turnover_count(e)) is not None
    )
    thrown: dict[tuple[object, str], list[str]] = defaultdict(list)
    for event in events:
        if _kind(event) == "3":
            key = (_moment(event), event.fields["PLAYER1_ID"])
            thrown[key].append(event.fields["EVENTMSGACTIONTYPE"])
    technical = _technical_throws(events, thrown)
    lanes = {
        (_moment(e), e.fields["PLAYER1_TEAM_ID"])
        for e in events
        if _kind(e) == "5" and e.fields["EVENTMSGACTIONTYPE"] == LANE_VIOLATION
    }
    opened: set[tuple[object, str]] = set()
    for i, event in enumerate(events):
        kind, action = _kind(event), event.fields["EVENTMSGACTIONTYPE"]
        player = event.fields["PLAYER1_ID"]
        if kind == "5" and action == "0" and (_moment(event), player) in fouls:
            count = _turnover_count(event)
            raises = count == 1 or (count is not None and counts[_side(event), count - 1] > 0)
            if count is not None and raises and counts[_side(event), count] == 1:
                events[i] = _with(event, EVENTMSGACTIONTYPE=FOUL_TURNOVER)
                fixes.append(f"{_number(event)} is a foul turnover")
        elif kind == "3" and action == ONE_OF_ONE:
            trip = thrown[_moment(event), player]
            others = [a for a in trip if a not in (ONE_OF_ONE, TECHNICAL_THROW)]
            basket = _and_one(events, i)
            if others == [TWO_OF_TWO] and trip.count(ONE_OF_ONE) == 1:
                events[i] = _with(event, EVENTMSGACTIONTYPE=ONE_OF_TWO)
                fixes.append(f"{_number(event)} is free throw 1 of 2")
            elif others:
                continue
            elif trip.count(ONE_OF_ONE) == 2:
                if basket is None and _awards(events, event) == 1:
                    first = (_moment(event), player) not in opened
                    opened.add((_moment(event), player))
                    events[i] = _with(event, EVENTMSGACTIONTYPE=ONE_OF_TWO if first else TWO_OF_TWO)
                    fixes.append(f"{_number(event)} is free throw {1 if first else 2} of 2")
            elif basket is not None:
                late = basket < i and _moment(events[basket]) != _moment(event)
                if late and all(_kind(e) in DEAD for e in events[basket + 1 : i]):
                    fixes.append(f"{_number(events[basket])} at the clock of its and-one")
                    for j in range(basket, i):
                        events[j] = _reclock(events[j], _clock(event))
            elif _number(event) in technical:
                # The parser reads "Technical" from the text.
                text = {
                    c: event.fields[c].replace("Free Throw 1 of 1", "Free Throw Technical")
                    for c in DESCRIPTIONS
                }
                events[i] = _with(event, EVENTMSGACTIONTYPE=TECHNICAL_THROW, **text)
                fixes.append(f"{_number(event)} is a technical free throw")
            elif (_moment(event), event.fields["PLAYER1_TEAM_ID"]) in lanes:
                events[i] = _with(event, EVENTMSGACTIONTYPE=ONE_OF_TWO)
                fixes.append(f"{_number(event)} is free throw 1 of 2")
        elif kind == "5" and action == SHOT_CLOCK:
            rebound = _lost_rebound(events, i)
            if rebound is not None:
                events[rebound] = _with(events[rebound], PLAYER1_ID=player)
                fixes.append(f"{_number(events[rebound])} is a rebound by the team that ran out")
        elif kind == "6" and action == AWAY_FROM_PLAY and _penalty(events, event):
            events[i] = _with(event, EVENTMSGACTIONTYPE="1")
            fixes.append(f"{_number(event)} is a penalty foul")
    if not fixes:
        return inputs
    return inputs.noted("event_label_repair", "; ".join(fixes), events=events)


def _side(event: RawEvent) -> str:
    """The team of a row's first actor, who may be the team itself."""
    return event.fields["PLAYER1_TEAM_ID"] or event.fields["PLAYER1_ID"]


def _turnover_count(event: RawEvent) -> int | None:
    """The team's running turnover count. The opponent's column may describe the steal."""
    for column in DESCRIPTIONS:
        if "STEAL" not in event.fields[column]:
            found = TURNOVER_COUNT.search(event.fields[column])
            if found:
                return int(found[1])
    return None


def _technical(event: RawEvent) -> bool:
    return _kind(event) == "6" and event.fields["EVENTMSGACTIONTYPE"] in TECHNICAL_FOULS


def _technical_throws(
    events: Sequence[RawEvent], thrown: Mapping[tuple[object, str], list[str]]
) -> set[int]:
    """Free throws coded "1 of 1" that only a technical can explain.

    A team's first delay of game is a warning, so only a later one costs a free throw. A
    technical that already has its free throw explains no other.
    """
    owed: Counter[tuple[object, str]] = Counter()
    delays: Counter[str] = Counter()
    late: list[tuple[object, str]] = []
    for event in events:
        if _technical(event):
            owed[_moment(event), _side(event)] += 1
        elif _kind(event) == "7" and any(
            "delay of game" in event.fields[c].lower() for c in DESCRIPTIONS
        ):
            delays[_side(event)] += 1
            if delays[_side(event)] > 1:
                late.append((_moment(event), _side(event)))
    for key in late:
        owed[key] = max(owed[key], 1)
    waiting: dict[tuple[object, str], list[int]] = defaultdict(list)
    for i, event in enumerate(events):
        if _kind(event) != "3":
            continue
        charged = [k for k in owed if k[0] == _moment(event) and k[1] != _side(event)]
        if event.fields["EVENTMSGACTIONTYPE"] == TECHNICAL_THROW:
            for key in charged[:1]:
                owed[key] -= 1
        elif (
            event.fields["EVENTMSGACTIONTYPE"] == ONE_OF_ONE
            and thrown[_moment(event), event.fields["PLAYER1_ID"]] == [ONE_OF_ONE]
            and _and_one(events, i) is None
            and len(charged) == 1
        ):
            waiting[charged[0]].append(_number(event))
    return {n for key, numbers in waiting.items() if len(numbers) <= owed[key] for n in numbers}


def _awards(events: Sequence[RawEvent], throw: RawEvent) -> int:
    """Fouls and violations at a free throw's clock that could have given it."""
    return sum(
        _moment(e) == _moment(throw) and _kind(e) in ("6", "7") and _side(e) != _side(throw)
        for e in events
    )


def _penalty(events: Sequence[RawEvent], foul: RawEvent) -> bool:
    """Whether an away-from-play foul is the only one its two free throws can belong to."""
    now = [e for e in events if _moment(e) == _moment(foul)]
    others = [
        e for e in now if _kind(e) == "6" and _side(e) == _side(foul) and not _technical(e)
    ]  # fmt: skip
    ends = [
        e for e in now
        if _kind(e) == "3" and e.fields["EVENTMSGACTIONTYPE"] == TWO_OF_TWO
        and _side(e) != _side(foul)
    ]  # fmt: skip
    return len(others) == 1 and len(ends) == 1


def _free_throw_order(rows: Sequence[RawEvent]) -> tuple[list[RawEvent], list[str]]:
    """Sort each trip's free throws by their number, each miss with its rebound behind it."""
    trips: dict[tuple[object, str], list[int]] = defaultdict(list)
    for i, event in enumerate(rows):
        if _kind(event) == "3" and event.fields["EVENTMSGACTIONTYPE"] in TRIP:
            trips[_moment(event), event.fields["PLAYER1_ID"]].append(i)
    out = list(rows)
    fixes: list[str] = []
    blocks: list[tuple[list[RawEvent], list[RawEvent]]] = []
    for at in trips.values():
        numbers = [TRIP.index(rows[i].fields["EVENTMSGACTIONTYPE"]) for i in at]
        if numbers == sorted(numbers) or len(set(numbers)) != len(numbers):
            continue
        throws = [
            [rows[i], *([rows[i + 1]] if _missed(rows[i]) and i + 1 < len(rows)
                        and _kind(rows[i + 1]) == REBOUND else [])]
            for i in at
        ]  # fmt: skip
        ordered = [
            throw for _, throw in sorted(zip(numbers, throws, strict=True), key=lambda x: x[0])
        ]
        blocks.append(([e for t in throws for e in t], [e for t in ordered for e in t]))
        fixes.append(f"{_number(rows[at[0]])} after the free throw before it")
    for old, new in blocks:
        # Every row between two throws of a trip (substitutions, timeouts) stays where it is,
        # except that the trip's own rows fill its slots in order.
        slots = [i for i, e in enumerate(out) if any(e is row for row in old)]
        for slot, row in zip(slots, new, strict=True):
            out[slot] = row
    return out, fixes


def _lost_rebound(events: Sequence[RawEvent], turnover: int) -> int | None:
    """The other side's team rebound of the miss just before a shot-clock violation."""
    team = events[turnover].fields["PLAYER1_ID"]
    if not team.isdecimal() or int(team) < TEAM_IDS:
        return None
    rebound = None
    for i in range(turnover - 1, -1, -1):
        event = events[i]
        if event.fields["PERIOD"] != events[turnover].fields["PERIOD"]:
            return None
        if _kind(event) == REBOUND and rebound is None:
            holder = event.fields["PLAYER1_ID"]
            if int(holder) < TEAM_IDS or holder == team:
                return None
            rebound = i
        elif rebound is not None:
            soon = _clock(event) - _clock(events[turnover]) <= SHOT_CLOCK_S
            return rebound if _kind(event) == "2" and _side(event) == team and soon else None
        elif _kind(event) not in (SUBSTITUTION, "9", "18"):
            return None
    return None


def _and_one(events: Sequence[RawEvent], free_throw: int) -> int | None:
    """The shooter's basket that a single free throw completes.

    It needs an opponent's foul on him between the two, wherever the file lists it, and at most
    three seconds. A foul without a fouled player may be the one.
    """
    thrown = events[free_throw]
    shooter, period = thrown.fields["PLAYER1_ID"], thrown.fields["PERIOD"]
    near = [
        (i, e)
        for i, e in enumerate(events)
        if e.fields["PERIOD"] == period and 0 <= _clock(e) - _clock(thrown) <= SMALL_SHIFT
    ]
    fouls = [
        _clock(e)
        for _, e in near
        if _kind(e) == "6"
        and not _technical(e)
        and _side(e) != _side(thrown)
        and e.fields["PLAYER2_ID"] in (shooter, "", "0")
    ]
    baskets = [
        i
        for i, e in near
        if _kind(e) == "1"
        and e.fields["PLAYER1_ID"] == shooter
        and any(clock <= _clock(e) for clock in fouls)
    ]
    return baskets[-1] if baskets else None


def facts(inputs: Inputs, evidence: Evidence) -> Inputs:
    inputs = labels(player_ids(inputs, evidence))
    inputs = period_markers(inputs)
    inputs = official_periods(inputs, evidence)
    return box_plus_minus(inputs, evidence)


# --- order ------------------------------------------------------------------


def _kept(clocks: Sequence[int]) -> set[int]:
    """Positions of the longest run of clocks that never increases (earliest on ties)."""
    best = [1] * len(clocks)
    back = [-1] * len(clocks)
    for i, clock in enumerate(clocks):
        for j in range(i):
            if clocks[j] >= clock and best[j] + 1 > best[i]:
                best[i], back[i] = best[j] + 1, j
    at = max(range(len(clocks)), key=lambda i: (best[i], -i), default=-1)
    kept = set()
    while at >= 0:
        kept.add(at)
        at = back[at]
    return kept


def entry_order(
    rows: Sequence[RawEvent], limit: int, order: Mapping[int, int] = MappingProxyType({})
) -> tuple[list[RawEvent], list[str]]:
    """One period's rows in EVENTNUM order, with clocks moved by at most ``limit`` seconds.

    With ``order``, data.nba.com's sequence is followed instead. A row it lacks stays behind the
    row entered before it.

    A row whose clock would have to move further was entered late, not timed wrongly. It keeps
    its clock and goes after the other rows of that clock.
    """
    start = [e for e in rows if _kind(e) == START]
    end = [e for e in rows if _kind(e) == END]
    middle = sorted((e for e in rows if _kind(e) not in (START, END)), key=_number)
    if order:
        keys, last = {}, 0
        for event in middle:
            last = order.get(_number(event), last)
            keys[_number(event)] = last
        middle.sort(key=lambda e: keys[_number(e)])
    kept = _kept([_clock(e) for e in middle])
    placed: list[RawEvent] = []
    late: list[RawEvent] = []
    moves: list[str] = []
    for i, event in enumerate(middle):
        clock = _clock(event)
        if i not in kept:
            before = [_clock(e) for e in placed[-1:]]
            after = next((_clock(middle[j]) for j in range(i + 1, len(middle)) if j in kept), 0)
            high = before[0] if before else _length(int(event.fields["PERIOD"]))
            valid = min(max(clock, after), high)
            if abs(valid - clock) > limit:
                late.append(event)
                continue
            if valid != clock:
                moves.append(f"{_number(event)} {clock}->{valid}")
                event = _reclock(event, valid)
        placed.append(event)
    for event in late:
        clock = _clock(event)
        at = sum(_clock(e) >= clock for e in placed)
        placed.insert(at, event)
    return [*start, *placed, *end], moves


def _missed(event: RawEvent) -> bool:
    return _kind(event) == "2" or (
        _kind(event) == "3" and any("MISS" in event.fields[c] for c in DESCRIPTIONS)
    )


def attach_rebounds(
    rows: Sequence[RawEvent], limit: int, strict: bool = False
) -> tuple[list[RawEvent], list[str]]:
    """Put a rebound that follows no miss right after the miss entered just before it.

    With ``strict``, nothing at all may stand between them (the parser cannot read a lane
    violation there), the miss may also have been entered just after its rebound, and a *team*
    rebound for which no miss is left is dropped: it is a dead ball, not a play.
    """
    between = frozenset[str]() if strict else BETWEEN
    out = list(rows)
    moves: list[str] = []

    def miss_before(position: int) -> int | None:
        at = position - 1
        while at >= 0 and _kind(out[at]) in between:
            at -= 1
        return at if at >= 0 and _missed(out[at]) else None

    for rebound in [e for e in rows if _kind(e) == REBOUND]:
        here = next(i for i, e in enumerate(out) if e is rebound)
        if miss_before(here) is not None:
            continue
        taken = {m for i, e in enumerate(out) if _kind(e) == REBOUND
                 and (m := miss_before(i)) is not None}  # fmt: skip
        open_misses = [
            i
            for i, e in enumerate(out)
            if _missed(e)
            and i not in taken
            and (strict or _number(e) < _number(rebound))
            and abs(_clock(e) - _clock(rebound)) <= limit
        ]
        if not open_misses:
            if strict and int(rebound.fields["PLAYER1_ID"]) > TEAM_IDS:
                moves.append(f"{_number(rebound)} dropped")
                out = [e for e in out if e is not rebound]
            continue
        # The latest miss entered before the rebound, else the earliest one entered after it.
        miss = max(
            open_misses,
            key=lambda i: (
                _number(out[i]) < _number(rebound),
                -abs(_number(out[i]) - _number(rebound)),
            ),
        )
        body = [e for e in out if e is not rebound]
        at = next(i for i, e in enumerate(body) if e is out[miss]) + 1
        low = _clock(body[at]) if at < len(body) else 0
        clock = min(max(_clock(rebound), low), _clock(body[at - 1]))
        moved = f" {_clock(rebound)}->{clock}" if clock != _clock(rebound) else ""
        moves.append(f"{_number(rebound)}{moved} after {_number(body[at - 1])}")
        out = [*body[:at], _reclock(rebound, clock), *body[at:]]
    return out, moves


def orders(
    inputs: Inputs,
    only: str | None = None,
    shifts: Sequence[int] = SHIFTS,
    sequence: Mapping[int, int] | None = None,
    source: Sequence[RawEvent] | None = None,
) -> list[tuple[int, Inputs]]:
    """Candidate event orders and their largest clock change from ``source``, smallest first.

    ``source`` is by default the events given. With ``only``, just that period is reordered.
    """
    clocks = {_number(e): _clock(e) for e in source or inputs.events}
    found: list[tuple[int, Inputs]] = []
    by_period: dict[str, list[RawEvent]] = defaultdict(list)
    for event in inputs.events:
        by_period[event.fields["PERIOD"]].append(event)
    seen = [inputs.events]
    # How to sort (None keeps the file's order), and whether rebounds must touch their misses.
    sorts: list[tuple[str, Mapping[int, int] | None]] = [("file order", None), ("entry order", {})]
    if sequence:
        sorts.append(("data.nba order", sequence))
    modes = [(label, sort, False) for label, sort in sorts]
    modes += [(f"{label}, rebounds next to misses", sort, True) for label, sort in sorts]
    for limit in shifts:
        for label, sort, strict in modes:
            events: list[RawEvent] = []
            moves: list[str] = []
            for period, rows in by_period.items():
                moved: list[str] = []
                if only not in (None, period):
                    events += rows
                    continue
                if sort is not None:
                    rows, moved = entry_order(rows, limit, sort)
                rows, attached = attach_rebounds(rows, max(limit, 3), strict)
                events += rows
                moves += moved + attached
            if any(_same(events, other) for other in seen):
                continue
            seen.append(events)
            reference = inputs.reference
            if reference is not None:
                reference = replace(reference, order=list(dict.fromkeys(map(_number, events))))
            change = max(abs(_clock(e) - clocks[_number(e)]) for e in events)
            where = f"period {only}, " if only else ""
            detail = f"{where}{label}, clocks moved at most {change} s: "
            detail += "; ".join(moves) or "same clocks"
            candidate = inputs.noted(
                "event_order_repair", detail, events=events, reference=reference
            )
            found.append((change, candidate))
    return sorted(found, key=lambda item: item[0])


def _same(left: Sequence[RawEvent], right: Sequence[RawEvent]) -> bool:
    return [(_number(e), e.fields["PCTIMESTRING"]) for e in left] == [
        (_number(e), e.fields["PCTIMESTRING"]) for e in right
    ]


# --- acceptance -------------------------------------------------------------


def starters_agree(rows: Rows, evidence: Evidence) -> bool:
    """Every period opens with players the NBA lists on court at that moment."""
    lineups = {row["lineup_id"]: row for row in rows["lineup"]}
    opened: set[object] = set()
    for stint in rows["stint"]:
        period = stint["period"]
        if period in opened:
            continue
        opened.add(period)
        for side in ("home_lineup_id", "away_lineup_id"):
            lineup = lineups[stint[side]]
            listed = evidence.period_start.get((int(str(period)), int(str(lineup["team_id"]))))
            five = {int(p) for p in lineup["player_ids"]}  # type: ignore[attr-defined]
            if listed is not None and len(listed) >= 5 and not five <= listed:
                return False
    return True


def _possessions(rows: Rows) -> dict[int, tuple[object, ...]]:
    """What each possession says: who had the ball, which plays, and who was on court."""
    seqs: dict[int, list[Row]] = defaultdict(list)
    bounds = [(int(str(p["start_seq"])), int(str(p["end_seq"])), int(str(p["possession_seq"])))
              for p in rows["possession"]]  # fmt: skip
    events = {int(str(e["seq"])): e for e in rows["event"]}
    for start, stop, number in bounds:
        seqs[number] = [events[i] for i in range(start, stop)]
    stints = [(int(str(s["start_seq"])), s["home_lineup_id"], s["away_lineup_id"])
              for s in rows["stint"]]  # fmt: skip
    out: dict[int, tuple[object, ...]] = {}
    for possession in rows["possession"]:
        number = int(str(possession["possession_seq"]))
        first = int(str(possession["start_seq"]))
        lineup = max((s for s in stints if s[0] <= first), key=lambda s: s[0])[1:]
        plays = frozenset(e["source_event_id"] for e in seqs[number] if e["kind"] not in SILENT)
        out[number] = (
            possession["period"], possession["offense_team_id"], possession["status"], plays, lineup
        )  # fmt: skip
    return out


def leave_unresolved(possessions: list[Row], allocations: list[Row], numbers: set[object]) -> int:
    """Mark possessions unresolved and detach their scores. Return how many changed."""
    changed = 0
    for possession in possessions:
        if possession["possession_seq"] in numbers and possession["status"] != "unresolved":
            possession["status"] = "unresolved"
            changed += 1
    for score in allocations:
        if score["possession_seq"] in numbers:
            score.update(possession_seq=None, possession_reason="unresolved")
    return changed


@dataclass(frozen=True)
class Candidate:
    """A reconstruction that passed every check."""

    contradictions: int
    # Largest clock change; -1 for repaired facts alone, -2 for the game as filed.
    change: int
    rows: Rows
    inputs: Inputs

    @property
    def rank(self) -> tuple[int, int]:
        return self.contradictions, self.change


def _disputed(chosen: Candidate, other: Candidate, order: Mapping[int, int]) -> set[int]:
    """The possessions of ``chosen`` that ``other`` tells differently, with as good a claim.

    ``other`` has none in a period where it runs against data.nba.com's sequence more often. Nor,
    if it has more contradictions, where its own telling is one of them. Elsewhere its
    contradictions prove nothing.
    """
    mine, theirs = _possessions(chosen.rows), _possessions(other.rows)
    told = set(theirs.values())
    here, there = _descents(chosen.inputs, order), _descents(other.inputs, order)
    out = set()
    for number, said in mine.items():
        period, _, _, plays, _ = said
        if said in told or there[str(period)] > here[str(period)]:
            continue
        if other.contradictions > chosen.contradictions and any(
            status == "unresolved" and plays & where  # type: ignore[operator]
            for _, _, status, where, _ in theirs.values()
        ):
            continue
        out.add(number)
    return out


Build = Callable[[Inputs], Rows]


def _accepted(rows: Rows) -> bool:
    return bool(rows["game_review"][0]["accepted"])


def _unresolved(rows: Rows) -> int:
    return sum(p["status"] == "unresolved" for p in rows["possession"])


def _descents(inputs: Inputs, order: Mapping[int, int]) -> Counter[str]:
    """How often neighbouring events of each period run against data.nba.com's sequence."""
    known = [(e.fields["PERIOD"], order[_number(e)]) for e in inputs.events if _number(e) in order]
    return Counter(p for (p, one), (q, two) in pairwise(known) if p == q and two < one)


def _doubtful(rows: Rows) -> set[str]:
    return {str(p["period"]) for p in rows["possession"] if p["status"] == "unresolved"}


def recover(inputs: Inputs, evidence: Evidence, year: int, build: Build) -> Rows:
    """Build one game, repairing its inputs only as far as it takes to pass every check.

    An unresolved possession is a contradiction in the log: one team has the ball and the other
    shoots. So the order that passes with the fewest of them is chosen, then the one that moves
    clocks least. What the other orders dispute with as good a claim is left unresolved.
    """
    inputs = franchise_ids(inputs, year)
    first = build(inputs)
    if _accepted(first) and not _unresolved(first):
        return _annotate(first, inputs.notes)
    passed: list[Candidate] = []

    def attempt(candidate: Inputs, change: int) -> None:
        rows = build(candidate)
        if _accepted(rows) and starters_agree(rows, evidence):
            passed.append(Candidate(_unresolved(rows), change, rows, candidate))

    if _accepted(first):
        passed.append(Candidate(_unresolved(first), -2, first, inputs))
        repaired = labels(inputs)
    else:
        repaired = facts(inputs, evidence)
    if repaired.notes != inputs.notes:
        attempt(repaired, -1)
    for change, candidate in orders(repaired, sequence=evidence.order):
        # Every order of one size is tried, because equals that disagree must be found.
        if passed:
            best = min(passed, key=lambda c: c.rank)
            if change > (best.change if not best.contradictions
                         else max(SMALL_SHIFT, passed[0].change)):  # fmt: skip
                break
        attempt(candidate, change)
    if not passed:
        return _annotate(first, inputs.notes)
    best = min(passed, key=lambda c: c.rank)
    for period in sorted(_doubtful(best.rows)):
        for change, candidate in orders(
            best.inputs, period, (0, SMALL_SHIFT), evidence.order, repaired.events
        ):
            attempt(candidate, change)
        best = min(passed, key=lambda c: c.rank)

    # data.nba.com numbers its events independently, so it can settle a tie between orders.
    def against(candidate: Candidate) -> int:
        return _descents(candidate.inputs, evidence.order).total()

    chosen = min(passed, key=lambda c: (*c.rank, against(c)))
    disputed: set[int] = set()
    for other in passed:
        # A larger clock change has a claim only if data.nba.com's sequence speaks for it.
        if other is not chosen and (
            other.change <= chosen.change or against(other) < against(chosen)
        ):
            disputed |= _disputed(chosen, other, evidence.order)
    rows, notes = chosen.rows, chosen.inputs.notes
    count = leave_unresolved(rows["possession"], rows["score_allocation"], set(disputed))
    if count:
        notes = (*notes, ("event_order_disputed", f"{count} possessions left unresolved"))
    return _annotate(rows, notes)


def recovery_log(db: duckdb.DuckDBPyConnection, output: Path, tables: Path) -> dict[str, object]:
    """What a build's manifest says about its repairs, by game."""
    found = db.execute(
        "SELECT i.game_id, i.code, i.detail FROM read_parquet(?) i JOIN read_parquet(?) r "
        "USING (game_id) WHERE r.accepted AND i.code IN (SELECT unnest(?)) "
        "ORDER BY i.game_id, i.issue_seq",
        [str(output / "quality_issue.parquet"), str(output / "game_review.parquet"), list(CODES)],
    ).fetchall()
    return {
        "version": VERSION,
        "evidence": {
            name: sha256_file(tables / f"{name}.parquet")
            for name in ("line_score", "period_start", "box")
        },
        "games": [{"game_id": game, "code": code, "detail": text} for game, code, text in found],
    }


@contextmanager
def corrected_snapshot(output: Path, snapshot: Path, tables: Path | None = None) -> Iterator[Path]:
    """The snapshot, with the impossible box plus-minus this build replaced by the V3 box's.

    The checks compare plus-minus with the box log. In these games the log cannot be true: a
    team's values do not sum to five times its margin. The manifest only says which games. Their
    values are read again from the mirror ``tables``, and must satisfy the identity that the
    log breaks. The snapshot is never changed.
    """
    recovery = json.loads((output / "manifest.json").read_text(encoding="utf-8")).get("recovery")
    claims = {
        (row["game_id"], int(player), int(old), int(new))
        for row in (recovery or {}).get("games", [])
        if row["code"] == BOX_CORRECTED
        for player, old, new in CORRECTION.findall(row["detail"])
    }
    if not claims:
        yield snapshot
        return
    if tables is None:
        raise ValueError("This build corrected box plus-minus; checking it needs the mirror tables")
    games = {claim[0] for claim in claims}
    evidence = load_evidence(tables, games)
    with TemporaryDirectory() as temp, duckdb.connect() as db:
        overlay = Path(temp)
        for path in snapshot.iterdir():
            if path.name != BOX_LOG:
                (overlay / path.name).symlink_to(path.resolve())
        db.execute(
            "CREATE TABLE log AS SELECT *, lpad(game_id::VARCHAR, 10, '0') AS game "
            "FROM read_parquet(?)",
            [str(snapshot / BOX_LOG)],
        )
        found = set()
        for game in sorted(games):
            logged = db.execute(
                "SELECT player_id::BIGINT, team_id::BIGINT, plus_minus::INTEGER, pts::INTEGER "
                "FROM log WHERE game = ?",
                [game],
            ).fetchall()
            box = evidence[game].plus_minus
            points: Counter[int] = Counter()
            for _, team, _, scored in logged:
                points[team] += scored
            for new, holds in ((False, False), (True, True)):
                sums: Counter[int] = Counter()
                for player, team, value, _ in logged:
                    sums[team] += box.get(player, value) if new else value
                margins = {t: 5 * (2 * points[t] - points.total()) for t in points}
                if (len(points) == 2 and all(sums[t] == margins[t] for t in points)) != holds:
                    raise ValueError(f"The plus-minus correction of {game} is not justified")
            found |= {
                (game, player, value, box[player])
                for player, _, value, _ in logged
                if box.get(player, value) != value
            }
        if found != claims:
            raise ValueError("The manifest's box corrections are not the mirror's")
        db.execute("CREATE TABLE fix (game VARCHAR, player BIGINT, old BIGINT, new BIGINT)")
        db.executemany("INSERT INTO fix VALUES (?, ?, ?, ?)", sorted(found))
        db.execute(
            "UPDATE log SET plus_minus = fix.new FROM fix "
            "WHERE log.game = fix.game AND log.player_id::BIGINT = fix.player"
        )
        db.execute(
            "COPY (SELECT * EXCLUDE (game) FROM log) TO ? (FORMAT parquet)",
            [str(overlay / BOX_LOG)],
        )
        yield overlay


def _annotate(rows: Rows, notes: Sequence[tuple[str, str]]) -> Rows:
    """Record each repair as a warning and as a stratum of the game."""
    if not notes:
        return rows
    review = rows["game_review"][0]
    labels = review["strata"]
    assert isinstance(labels, list)
    refs = [{"artifact_id": VERSION, "locator": f"game_id={review['game_id']}"}]
    if any(code == "official_line_score" for code, _ in notes):
        review["v3_periods_match"] = False  # the line score matched, V3's own markers did not
    for code, detail in notes:
        labels.append(code)
        rows["quality_issue"].append(
            {
                "game_id": review["game_id"],
                "stream_revision": 1,
                "issue_seq": len(rows["quality_issue"]) + 1,
                "domain": "chronology" if "order" in code or "marker" in code else "comparison",
                "code": code,
                "severity": "warning",
                "event_seq": None,
                "detail": detail,
                "source_refs": refs,
            }
        )
    return rows
