"""Offline adapter for the pinned pbpstats version used by the pilot."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast
from unittest.mock import Mock, patch

from pbpstats.data_loader.stats_nba.enhanced_pbp.loader import (  # type: ignore[import-untyped]
    StatsNbaEnhancedPbpLoader,
)
from pbpstats.data_loader.stats_nba.possessions.file import (  # type: ignore[import-untyped]
    StatsNbaPossessionFileLoader,
)
from pbpstats.data_loader.stats_nba.possessions.loader import (  # type: ignore[import-untyped]
    StatsNbaPossessionLoader,
)
from pbpstats.resources.enhanced_pbp import (  # type: ignore[import-untyped]
    InvalidNumberOfStartersException,
)
from pbpstats.resources.enhanced_pbp.foul import Foul  # type: ignore[import-untyped]
from pbpstats.resources.enhanced_pbp.rebound import (  # type: ignore[import-untyped]
    EventOrderError,
    Rebound,
)
from pbpstats.resources.enhanced_pbp.start_of_period import StartOfPeriod as _BaseStartOfPeriod  # type: ignore[import-untyped]
from pbpstats.resources.enhanced_pbp.stats_nba.jump_ball import StatsJumpBall  # type: ignore[import-untyped]
from pbpstats.resources.enhanced_pbp.stats_nba.start_of_period import (  # type: ignore[import-untyped]
    StatsStartOfPeriod,
)

from bil.data.pilot_inputs import GameBox, GameIssue, RawEvent, event_payload, shot_payload

# v7 (#491): jump-ball-first periods (the 1996-97 V2 format omits the period-start
# marker in many games) borrow the period-start starter machinery; see parse_game.
# v8 (#491): normalize accepts a jump ball at the full period clock as establishing
# the period (previously missing_period_start); see pilot_normalize.timed_events.
# v9 (#491): duplicate period-start rows at the same full clock are inert in
# timed_events (previously unresolved_clock_reset); see pilot_normalize.timed_events.
PARSER_VERSION = "pbpstats-1.3.11-bil-v9"

# Starter choices for ambiguous periods, keyed by (period, team ID).
Starters = dict[tuple[int, int], tuple[int, ...]]
MIN_KNOWN_STARTERS = 3
# liveData substitutions at each period's starting clock, keyed by (period, team ID), as
# (outgoing, incoming). An absent key means no such substitution was logged.
BetweenPeriods = dict[tuple[int, int], tuple[frozenset[int], frozenset[int]]]


class StarterGap(GameIssue):
    """Events alone do not establish five starters for one or both teams in a period."""

    def __init__(self, period: int, partial: dict[int, tuple[int, ...]]) -> None:
        super().__init__("unresolved_starters", "Offline period starters are ambiguous")
        self.period = period
        self.partial = partial


class ParserEvent(Protocol):
    event_num: int
    event_type: int
    period: int

    @property
    def current_players(self) -> dict[int, list[int]]: ...
    @property
    def score(self) -> dict[int, int]: ...
    @property
    def seconds_remaining(self) -> float: ...
    @property
    def count_as_possession(self) -> bool: ...


class ParserPossession(Protocol):
    events: list[ParserEvent]

    @property
    def offense_team_id(self) -> int: ...


@dataclass(frozen=True)
class ParseResult:
    events: list[ParserEvent]
    possessions: list[ParserPossession]
    # True when the archived V3 action order replaced the V2 file order.
    v3_order: bool
    # Indices into ``possessions`` that the parser would reject as back-to-back possessions.
    unresolved_possessions: frozenset[int]
    # (period, team ID) pairs whose starters came from liveData between-period substitutions.
    livedata_starters: frozenset[tuple[int, int]] = frozenset()


def _record_back_to_back(flagged: set[int]) -> Callable[[object], None]:
    """Record, rather than raise, the parser's back-to-back possession check.

    This mirrors ``_check_that_possessions_alternate`` in pbpstats 1.3.11, including its flagrant
    foul exemption, and flags both possessions in each offending pair.
    """

    def check(loader: object) -> None:
        items = cast(list[object], getattr(loader, "items"))
        for index, possession in enumerate(items):
            if getattr(possession, "previous_possession") is not None:
                pair = index - 1, index
            elif getattr(possession, "next_possession") is not None:
                pair = index, index + 1
            else:
                continue
            first, second = (items[i] for i in pair)
            if getattr(first, "offense_team_id") != getattr(second, "offense_team_id"):
                continue
            nearby = list(getattr(first, "events"))
            before = getattr(first, "previous_possession")
            if before is not None:
                nearby += getattr(before, "events")
            if any(isinstance(event, Foul) and event.is_flagrant for event in nearby):
                continue
            flagged.update(pair)

    return check


def _archived_order(event_order: list[int], applied: list[bool]) -> Callable[[object], None]:
    """Replace the parser's live data.nba.com reorder with the pinned V3 action order."""

    def reorder(loader: object) -> None:
        data = cast(dict[str, list[dict[str, list[object]]]], getattr(loader, "source_data"))
        table = data["resultSets"][0]
        index = cast(list[str], table["headers"]).index("EVENTNUM")
        rows = cast(list[list[object]], table["rowSet"])
        by_num = {cast(int, row[index]): row for row in rows}
        if (
            len(by_num) != len(rows)
            or len(event_order) != len(set(event_order))
            or set(event_order) != by_num.keys()
        ):
            raise GameIssue(
                "unresolved_event_order", "Archived V3 order does not cover the V2 events"
            )
        table["rowSet"] = [by_num[event_num] for event_num in event_order]
        getattr(loader, "_save_data_to_file")()
        applied.append(True)

    return reorder


def _propagated_starters(
    previous: object | None,
    team: int,
    period: int,
    partial: tuple[int, ...],
    between: BetweenPeriods,
) -> tuple[int, ...] | None:
    """Carry the previous period's closing lineup through liveData between-period substitutions.

    Return the five starters only when they are consistent with the starters the period's own
    events identify: a short set must be contained in them, and a set of six must contain them.
    """
    if period == 1 or previous is None or getattr(previous, "event_type", None) != 13:
        return None
    closing = set(cast(dict[int, list[int]], getattr(previous, "current_players")).get(team, []))
    outgoing, incoming = between.get((period, team), (frozenset(), frozenset()))
    if not outgoing <= closing or incoming & (closing - outgoing):
        return None
    lineup = (closing - outgoing) | incoming
    known = set(partial)
    # Require most of the lineup from the period's own events before trusting the feed.
    if len(known) < MIN_KNOWN_STARTERS:
        return None
    if len(lineup) != 5 or not (known <= lineup if len(known) < 5 else lineup <= known):
        return None
    return tuple(sorted(lineup))


def _chosen_starters(
    teams: tuple[int, int],
    starters: Starters,
    between: BetweenPeriods | None = None,
    used: set[tuple[int, int]] | None = None,
    items: list[list[object]] | None = None,
) -> Callable[[object, object], dict[int, list[int]]]:
    """Replace the parser's live box-score starter request with recorded or explicit choices.

    liveData between-period substitutions take precedence over an explicit choice. ``used``
    collects the (period, team) pairs they settled.
    """

    def period_starters(
        period_start: object, file_directory: object = None
    ) -> dict[int, list[int]]:
        infer = getattr(period_start, "_get_period_starters_from_period_events")
        try:
            return cast(dict[int, list[int]], infer(None))
        except InvalidNumberOfStartersException:
            partial = cast(dict[int, list[int]], infer(None, ignore_missing_starters=True))
        period = cast(int, getattr(period_start, "period"))
        found = {team: tuple(partial.get(team, [])) for team in teams}
        if set(partial) - set(teams):
            raise GameIssue("unresolved_starters", "Period starters name an unknown team")
        gaps = {team: ids for team, ids in found.items() if len(ids) != 5}
        recorded = {}
        if between is not None:
            events = items[-1] if items else []
            position = next((i for i, item in enumerate(events) if item is period_start), 0)
            previous = events[position - 1] if position > 0 else None
            for team, ids in gaps.items():
                lineup = _propagated_starters(previous, team, period, ids, between)
                if lineup is not None:
                    recorded[team] = lineup
        missing = {
            team: ids
            for team, ids in gaps.items()
            if team not in recorded and (period, team) not in starters
        }
        if missing:
            raise StarterGap(period, missing)
        result = {team: list(ids) for team, ids in found.items()}
        for team in gaps:
            result[team] = list(recorded.get(team) or starters[(period, team)])
        if used is not None:
            used.update((period, team) for team in recorded)
        return result

    return period_starters


def _jumpball_team_starting_with_ball(self: object) -> int:
    """Jump-ball-first periods (1996-97 V2 omits the period-start marker): the winner has the ball.

    Mirrors the library's own rule for a period start followed by a jump ball
    (``StartOfPeriod.get_team_starting_with_ball`` returns the jump winner).
    """
    return cast(int, getattr(self, "team_id"))


def _jumpball_current_players(self: object) -> dict[int, list[int]]:
    """Period-start jump balls report their starters; mid-game jump balls keep the prior lineup."""
    if hasattr(self, "period_starters"):
        return cast(dict[int, list[int]], getattr(self, "period_starters"))
    previous = getattr(self, "previous_event")
    return cast(dict[int, list[int]], previous.current_players)


JumpBallPeriodStart = _BaseStartOfPeriod._get_period_starters_from_period_events
JumpBallStartersWalk = _BaseStartOfPeriod._get_players_who_started_period_with_team_map
JumpBallSplitStarters = _BaseStartOfPeriod._split_up_starters_by_team
JumpBallCheckStarters = _BaseStartOfPeriod._check_both_teams_have_5_starters


# Scoped, not permanent (#508): importing this module must not mutate pbpstats.
# parse_game patches StatsJumpBall.current_players for its construction phase, then
# materializes affected instances into this BIL subclass before the patch exits -
# normalize_game reads current_players after parse_game returns, and the opening jump
# ball has no previous_event to delegate to. Mid-game jump balls never carry
# period_starters, are not swapped, and delegate exactly as before.
class _PeriodStartJumpBall(StatsJumpBall):  # type: ignore[misc]  # pbpstats is untyped
    current_players = property(_jumpball_current_players)


def parse_game(
    game: GameBox,
    raw: dict[int, RawEvent],
    shots: dict[int, list[tuple[int, ...]]],
    scratch: Path,
    event_order: list[int] | None = None,
    starters: Starters | None = None,
    primary_order: list[int] | None = None,
    between_periods: BetweenPeriods | None = None,
) -> ParseResult:
    """Parse one game offline.

    When the pinned parser cannot repair rebound order it requests data.nba.com event order.
    That request is replaced by the archived V3 action order of the same events, if supplied.
    The returned flag reports whether that order was applied.

    When period events do not identify five starters for a team, the parser would request a
    live box score. Instead, ``starters`` supplies the choice for that period and team, or a
    ``StarterGap`` reports the partial starters so a caller can search candidates. When
    ``between_periods`` is supplied, a gap after the first period is filled from the previous
    period's closing lineup and the liveData substitutions logged at the period's starting
    clock, if those are consistent with the period's events.

    ``primary_order`` writes the events in that order instead of V2 file order. It must cover
    exactly the V2 events.

    The parser rejects a game when consecutive possessions have the same offense, which usually
    means a source event is missing or misordered. Those possession pairs are returned as
    unresolved instead, so lineups and scoring can still be reconciled for the whole game.
    """
    for folder in ("pbp", "game_details", "overrides"):
        (scratch / folder).mkdir(exist_ok=True)
    pbp_file = scratch / "pbp" / f"stats_{game.game_id}.json"
    if primary_order is not None:
        if len(primary_order) != len(set(primary_order)) or set(primary_order) != raw.keys():
            raise GameIssue(
                "unresolved_event_order", "Archived V3 order does not cover the V2 events"
            )
        raw = {event_num: raw[event_num] for event_num in primary_order}
    pbp_file.write_text(json.dumps(event_payload(raw)), encoding="utf-8")
    for side, team_id in (("home", game.home_id), ("away", game.away_id)):
        if team_id not in shots:
            raise GameIssue("missing_shot_chart", f"Missing {side} shot chart")
        target = scratch / "game_details" / f"stats_{side}_shots_{game.game_id}.json"
        target.write_text(json.dumps(shot_payload(shots[team_id])), encoding="utf-8")

    applied: list[bool] = []
    flagged: set[int] = set()
    settled: set[tuple[int, int]] = set()
    if event_order:
        reorder = _archived_order(event_order, applied)
    else:
        reorder = Mock(
            side_effect=GameIssue("unresolved_event_order", "Offline event order is ambiguous")
        )

    # The parser does not link a period start to the previous period's end, so keep its
    # event list to find that event when starters must be carried across the break.
    loaded: list[list[object]] = []
    assign_starters = StatsNbaEnhancedPbpLoader._set_period_start_items
    chosen_starters = _chosen_starters(
        (game.home_id, game.away_id), starters or {}, between_periods, settled, loaded
    )

    def assign_all_starters(loader: object) -> None:
        assign_starters(loader)
        # The library only marks StartOfPeriod items (or item 0) as period starts, so a
        # jump-ball-first later period never receives period_starters and would inherit
        # the previous period's closing lineup. Assign it here, under the same rules.
        items = cast(list[object], getattr(loader, "items"))
        known = set(cast(list[int], getattr(loader, "start_period_indices")))
        for index, item in enumerate(items):
            if index in known or index == 0 or not isinstance(item, StatsJumpBall):
                continue
            previous = items[index - 1]
            if getattr(item, "period") != getattr(previous, "period"):
                cast(Any, item).team_starting_with_ball = getattr(item, "team_id")
                cast(Any, item).period_starters = chosen_starters(
                    item, getattr(loader, "file_directory")
                )

    def remember_items(loader: object) -> None:
        # Each pass reassigns every period's starters, so keep only the latest pass's record.
        settled.clear()
        loaded.append(cast(list[object], getattr(loader, "items")))
        assign_all_starters(loader)

    def rebuild(loader: object) -> None:
        # The parser recomputes starters after reordering, so forget the discarded pass.
        reorder(loader)
        settled.clear()

    # The pinned file parser may otherwise fall back to two live NBA endpoints.
    # The current_players patch is entered first (exited last) so it covers the whole
    # construction + resolution + materialization below; on exit mock deletes the local
    # entry and inheritance from EnhancedPbpItem is restored untouched (#508).
    with (
        patch.object(StatsJumpBall, "current_players", property(_jumpball_current_players)),
        patch.object(
            StatsStartOfPeriod,
            "_get_starters_from_boxscore_request",
            side_effect=GameIssue("unresolved_starters", "Offline period starters are ambiguous"),
        ),
        patch.object(StatsNbaEnhancedPbpLoader, "_use_data_nba_event_order", rebuild),
        patch.object(
            StatsStartOfPeriod,
            "get_period_starters",
            chosen_starters,
        ),
        # 1996-97 V2 frequently omits the period-start marker, so a period's first
        # item is the jump ball, which lacks the period-start methods the library
        # calls on it. Borrow them (winner starts with the ball; starters inferred
        # from the period's events exactly as for a StartOfPeriod item). Mid-game
        # jump balls are unaffected: they never carry period_starters.
        patch.object(
            StatsJumpBall,
            "get_team_starting_with_ball",
            _jumpball_team_starting_with_ball,
            create=True,
        ),
        patch.object(
            StatsJumpBall,
            "_get_period_starters_from_period_events",
            JumpBallPeriodStart,
            create=True,
        ),
        patch.object(
            StatsJumpBall,
            "_get_players_who_started_period_with_team_map",
            JumpBallStartersWalk,
            create=True,
        ),
        patch.object(
            StatsJumpBall, "_split_up_starters_by_team", JumpBallSplitStarters, create=True
        ),
        patch.object(
            StatsJumpBall, "_check_both_teams_have_5_starters", JumpBallCheckStarters, create=True
        ),
        patch.object(StatsJumpBall, "get_period_starters", chosen_starters, create=True),
        patch.object(StatsNbaEnhancedPbpLoader, "_set_period_start_items", remember_items),
        patch(
            "pbpstats.data_loader.stats_nba.possessions.loader."
            "StatsNbaPossessionLoader._check_that_possessions_alternate",
            _record_back_to_back(flagged),
        ),
        patch(
            "requests.sessions.Session.request",
            side_effect=GameIssue("offline_parser_request", "Parser attempted a network request"),
        ),
    ):
        try:
            loader = StatsNbaPossessionLoader(
                game.game_id, StatsNbaPossessionFileLoader(str(scratch))
            )
            events = cast(list[ParserEvent], loader.events)
            possessions = cast(list[ParserPossession], loader.items)
            # Resolve lazy parser properties while fallbacks are disabled. The parser does not
            # recheck rebound order after its fallback reorder, so check it here.
            for event in events:
                try:
                    if isinstance(event, Rebound):
                        event.missed_shot
                except EventOrderError as error:
                    raise GameIssue(
                        "unresolved_event_order",
                        "Rebound order remains unresolved",
                        event.event_num,
                    ) from error
                event.current_players
            # Materialize period-start jump balls into the BIL subclass while the scoped
            # property above is still installed, so normalize_game's post-parse reads keep
            # the starters semantics without any permanent pbpstats mutation (#508).
            for event in events:
                if isinstance(event, StatsJumpBall) and hasattr(event, "period_starters"):
                    event.__class__ = _PeriodStartJumpBall
            for possession in possessions:
                possession.offense_team_id
                possession.events[-1].count_as_possession
        except GameIssue:
            raise
        except (ValueError, KeyError, IndexError, AttributeError, TypeError) as error:
            raise GameIssue("parser_error", type(error).__name__) from error
        except Exception as error:
            if not type(error).__module__.startswith("pbpstats."):
                raise
            raise GameIssue("parser_error", type(error).__name__) from error
    return ParseResult(events, possessions, bool(applied), frozenset(flagged), frozenset(settled))
