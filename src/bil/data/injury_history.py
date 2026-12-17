"""Era-tolerant parsing of historical official NBA injury report PDFs (#669).

The live #55/#170 path keeps using :mod:`bil.data.availability_report` unchanged and strict.
This module reuses that parser's row model and adds what older reports need:

* Rotated pages. Through 2022-23 the league's iTextSharp writer drew landscape tables on a
  portrait page with ``/Rotate 90``; text rows then run along x instead of y. Coordinates are
  mapped back so the header-derived column logic applies unchanged.
* Printed game times. Each game's ``Game Time`` cell (e.g. ``07:30 (ET)``) is kept, so the
  ledger can compare the report's publication clock with the scheduled tip it printed.
* Teams missing from a printed matchup. Some reports list only one team of a game. The live
  parser rejects the whole report; here the report is kept and the game is flagged
  ``single_team_matchup`` so consumers treat the unlisted team as unknown, never as healthy.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Set
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from importlib import import_module
from io import BytesIO
from typing import Any

from bil.data.availability_report import (
    HEADER,
    MATCHUP,
    PLAYER_STATUSES,
    PUBLICATION,
    Fragment,
    Page,
    PlayerStatus,
    TeamSubmission,
    _page_rows,
    _reason_only,
    _Team,
    _wrapped_reason_links,
)

# Rotated (iTextSharp, through 2022-23) tables print data cells about 1pt left of their header
# labels, and draw the "of N" page total at the page origin.
ROTATED_COLUMN_TOLERANCE = 1.5
# Unrotated reports split hyphenated words into fragments ("Two-" + "Way"); the live parser
# joins column fragments with a space. Rejoin a hyphen directly followed by a fragment break.
HYPHEN_BREAK = re.compile(r"(?<=\w)- (?=\w)")
GAME_TIME = re.compile(r"^(\d{1,2}):(\d{2})\s*\(ET\)$", re.I)


@dataclass(frozen=True)
class GameBlock:
    game_date: date
    matchup: str
    printed_time: time | None
    teams: tuple[str, ...]

    @property
    def single_team(self) -> bool:
        return len(self.teams) == 1


@dataclass(frozen=True)
class HistoricalReport:
    printed_clock: datetime
    pages: int
    rotated_pages: int
    submissions: tuple[TeamSubmission, ...]
    games: tuple[GameBlock, ...]
    dates_out_of_order: bool = False
    page_continuations: int = 0
    offset_reasons: int = 0
    three_line_reasons: int = 0


def _reader(payload: bytes) -> Any:
    try:
        return import_module("pypdf").PdfReader(BytesIO(payload))
    except ModuleNotFoundError as exc:  # pragma: no cover - environment guard
        raise RuntimeError("install the 'availability' extra (pypdf) to parse reports") from exc


def page_rotation(page: Any) -> int:
    return int(page.get("/Rotate", 0) or 0) % 360


def pages_any_rotation(payload: bytes) -> tuple[list[Page], int]:
    """Extract text lines like ``availability_report._pages`` for any right-angle rotation.

    Returns the pages and the number of rotated pages. For a ``/Rotate 90`` page the reading
    order runs down increasing x and columns increase with y; ``/Rotate 270`` is the mirror.
    The ordinate is negated where needed so that "above" keeps meaning a larger ordinate.
    """
    reader = _reader(payload)
    if not 1 <= len(reader.pages) <= 50:
        raise ValueError("report page count falls outside the #55 contract")
    pages: list[Page] = []
    rotated = 0
    for page in reader.pages:
        rotation = page_rotation(page)
        if rotation not in {0, 90, 270}:
            raise ValueError(f"unsupported page rotation {rotation}")
        rotated += rotation != 0
        lines: dict[float, list[Fragment]] = defaultdict(list)

        def visit(text: str, cm: list[float], tm: list[float], *_: Any) -> None:
            text = " ".join(text.split())
            if not text:
                return
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            placed = orient(x, y, rotation)
            if placed is not None:
                lines[round(placed[0], 1)].append((placed[1], text))

        page.extract_text(visitor_text=visit)
        rows = [(y, sorted(line)) for y, line in sorted(lines.items(), reverse=True)]
        pages.append(widen_rotated_header(rows) if rotation else rows)
    return pages, rotated


def orient(x: float, y: float, rotation: int) -> tuple[float, float] | None:
    """Map device coordinates to ``(ordinate, abscissa)`` in reading order.

    For ``/Rotate 90`` rows run down increasing x and columns increase with y; ``/Rotate 270``
    mirrors that. The ordinate is negated where needed so "above" keeps meaning larger.
    Fragments drawn at the origin of a rotated page (the "of N" page total) are dropped.
    """
    if rotation == 0:
        return y, x
    if x == 0 and y == 0:
        return None
    if rotation == 90:
        return -x, y
    if rotation == 270:
        return x, -y
    raise ValueError(f"unsupported page rotation {rotation}")


def widen_rotated_header(rows: Page) -> Page:
    """Shift header labels left so cells printed ~1pt left of their label stay in column."""
    return [
        (
            ordinate,
            [(x - ROTATED_COLUMN_TOLERANCE, text) for x, text in line]
            if " ".join(text for _, text in line).casefold() == HEADER
            else line,
        )
        for ordinate, line in rows
    ]


def printed_clock(pages: list[Page]) -> datetime:
    """Return the first page's printed ``Injury Report: MM/DD/YY HH:MM AM`` clock (naive ET)."""
    for _, line in pages[0] if pages else []:
        match = PUBLICATION.fullmatch(" ".join(text for _, text in line))
        if match:
            return datetime.strptime(match[1].upper(), "%m/%d/%y %I:%M %p")
    raise ValueError("missing printed report publication clock")


OFFSET_REASON_RISE = 4.0


def attach_offset_reasons(
    rows: list[tuple[float, list[str]]], skip: Set[float] = frozenset()
) -> tuple[list[tuple[float, list[str]]], int]:
    """Move a reason printed 4 pt above its player row onto that row.

    Rotated reports print an over-long single-line reason in a smaller font, which pdf text
    extraction places 4 pt above the player's row, either alone or on the team row above it.
    A reason moves only when it and the player row (status, no reason, no player on the
    reason's row) claim each other uniquely; anything else is left for the fail-closed path.
    """

    def lone_reason(cells: list[str]) -> bool:
        return bool(cells[6]) and not cells[4] and not cells[5]

    def bare_player(cells: list[str]) -> bool:
        return bool(cells[4]) and cells[5].casefold() in PLAYER_STATUSES and not cells[6]

    eligible = [index for index, (ordinate, _) in enumerate(rows) if ordinate not in skip]
    reasons = [index for index in eligible if lone_reason(rows[index][1])]
    players = [index for index in eligible if bare_player(rows[index][1])]

    def near(reason: int, player: int) -> bool:
        return abs(rows[reason][0] - rows[player][0] - OFFSET_REASON_RISE) <= 0.15

    pairs = []
    for reason in reasons:
        claimed = [player for player in players if near(reason, player)]
        if len(claimed) == 1 and [r for r in reasons if near(r, claimed[0])] == [reason]:
            pairs.append((reason, claimed[0]))
    if not pairs:
        return rows, 0
    updated = [(ordinate, list(cells)) for ordinate, cells in rows]
    for reason, player in pairs:
        updated[player][1][6] = updated[reason][1][6]
        updated[reason][1][6] = ""
    return [(ordinate, cells) for ordinate, cells in updated if any(cells)], len(pairs)


THREE_LINE_SPAN = 14.0


def attach_three_line_reasons(
    rows: list[tuple[float, list[str]]], skip: Set[float] = frozenset()
) -> tuple[list[tuple[float, list[str]]], int]:
    """Join a three-line reason: first line 14 pt above the player row, last 14 pt below.

    The middle line prints on the player's row. Both outer lines must be reason-only rows that
    no other player row could claim, as with the live parser's two-line (±7 pt) rule.
    """

    def lone_reason(cells: list[str]) -> bool:
        return bool(cells[6]) and not any(cells[:6])

    eligible = [index for index, (ordinate, _) in enumerate(rows) if ordinate not in skip]
    reasons = [index for index in eligible if lone_reason(rows[index][1])]
    players = [
        index
        for index in eligible
        if rows[index][1][4]
        and rows[index][1][5].casefold() in PLAYER_STATUSES
        and rows[index][1][6]
    ]

    def at(player: int, rise: float) -> list[int]:
        target = rows[player][0] + rise
        return [index for index in reasons if abs(rows[index][0] - target) <= 0.15]

    claims: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for player in players:
        firsts, lasts = at(player, THREE_LINE_SPAN), at(player, -THREE_LINE_SPAN)
        if len(firsts) == len(lasts) == 1:
            triple = (firsts[0], player, lasts[0])
            claims[firsts[0]].append(triple)
            claims[lasts[0]].append(triple)
    triples = {
        found[0]
        for found in claims.values()
        if len(found) == 1 and len(claims[found[0][0]]) == len(claims[found[0][2]]) == 1
    }
    if not triples:
        return rows, 0
    updated = [(ordinate, list(cells)) for ordinate, cells in rows]
    dropped: set[int] = set()
    for above, player, below in triples:
        parts = (updated[above][1][6], updated[player][1][6], updated[below][1][6])
        updated[player][1][6] = " ".join(parts)
        dropped |= {above, below}
    kept = [row for index, row in enumerate(updated) if index not in dropped]
    return kept, len(triples)


def join_hyphen_breaks(cell: str) -> str:
    """``"G League - Two- Way"`` → ``"G League - Two-Way"``; spaced dashes are left alone."""
    return HYPHEN_BREAK.sub("-", cell)


def _game_time(cell: str) -> time | None:
    match = GAME_TIME.fullmatch(cell.strip())
    if match is None:
        return None
    hour, minute = int(match[1]), int(match[2])
    # Report game times are clocks printed without AM/PM. 12:xx is noon (weekend, holiday
    # and international games) and 1:00-11:59 are PM: from 2025-26 the league schedules
    # 11:00 PM ET tips, and all 18 games printed "11:00" in 2021-22 to 2026-27 tipped at
    # 23:00 ET (#669).
    if 1 <= hour <= 11:
        hour += 12
    elif hour != 12:
        return None
    return time(hour, minute)


def parse_historical(pages: list[Page], published: datetime) -> HistoricalReport:
    """Parse rows like ``availability_report.parse_pages`` but keep game times and partial games.

    ``published`` must be the report's Eastern wall clock; the printed clock must equal it.
    """
    columns: list[float] = []
    teams: dict[tuple[date, str, str], _Team] = {}
    wrapped: dict[tuple[int, float], list[tuple[float, str]]] = defaultdict(list)
    tails: dict[tuple[int, float], list[str]] = defaultdict(list)
    game_times: dict[tuple[date, str], time | None] = {}
    current_time: time | None = None
    out_of_order = False
    day: date | None = None
    matchup: str | None = None
    team: _Team | None = None
    last_player: tuple[_Team, str] | None = None
    continued = offset = three_line = 0
    for page, lines in enumerate(pages, start=1):
        rows, columns = _page_rows(lines, published, columns)
        rows = [
            (ordinate, [join_hyphen_breaks(cell) for cell in cells]) for ordinate, cells in rows
        ]
        links = _wrapped_reason_links(rows)
        # Rows already paired as a two-line (±7 pt) reason are never re-paired.
        rows, moved = attach_offset_reasons(rows, set(links) | set(links.values()))
        offset += moved
        rows, joined = attach_three_line_reasons(rows, set(links) | set(links.values()))
        three_line += joined
        page_started = False
        for ordinate, cells in rows:
            if _reason_only(cells):
                if ordinate in links:
                    wrapped[(page, links[ordinate])].append((ordinate, cells[6]))
                    continue
                if not page_started and last_player is not None and last_player[0] is team:
                    # A two-line reason split by a page break: the tail prints alone at the
                    # top of the next page. Attach it to the previous page's last player.
                    # Kept apart and appended after any two-line (±7 pt) head is joined.
                    owner, key = last_player
                    player = owner.players[key]
                    tails[(player.page, player.ordinate)].append(cells[6])
                    continued += 1
                    continue
                if team is None:
                    raise ValueError("unattributed reason row has no printed team context")
                team.errors.add("unattributed_reason_row")
                continue
            page_started = True
            if cells[0]:
                next_day = datetime.strptime(cells[0], "%m/%d/%Y").date()
                if abs(next_day - published.date()) > timedelta(days=3):
                    raise ValueError("game dates disagree with the bounded report calendar")
                if day is not None and next_day < day:
                    # e.g. the 2022-12-31 reports list 1 January games first.
                    out_of_order = True
                # A blank Game Time after a new date is a merged cell: the time carries over.
                day, matchup, team = next_day, None, None
            if cells[1]:
                current_time = _game_time(cells[1])
                if current_time is None:
                    raise ValueError(f"unrecognized printed game time {cells[1]!r}")
            if cells[2]:
                if not MATCHUP.fullmatch(cells[2]):
                    raise ValueError("unrecognized printed matchup")
                if day is None:
                    raise ValueError("matchup has no printed game date")
                matchup, team = "".join(cells[2].split()), None
                game_times.setdefault((day, matchup), current_time)
            if cells[3]:
                if day is None or matchup is None:
                    raise ValueError("submitted team has no game-date and matchup context")
                team = teams.setdefault((day, matchup, cells[3]), _Team())
            if team is not None:
                team.add(cells, page, ordinate)
                key = cells[4].casefold()
                last_player = (team, key) if key and key in team.players else last_player
            elif any(cells[4:]):
                raise ValueError("status row has no printed team context")

    per_game: dict[tuple[date, str], list[str]] = defaultdict(list)
    for game_day, game, name in teams:
        per_game[game_day, game].append(name)
    if not per_game or any(len(names) > 2 for names in per_game.values()):
        raise ValueError("report matchups list more than two teams")
    if set(game_times) != set(per_game):
        raise ValueError("printed matchup has no submitted team")
    results = []
    for (game_day, game, name), builder in teams.items():
        if not builder.players and builder.marker is None:
            builder.errors.add("missing_submission_content")
        status = "invalid" if builder.errors else builder.marker or "reported"
        players: list[PlayerStatus] = []
        for player in builder.players.values():
            if not player.reason:
                parts = [
                    text
                    for _o, text in sorted(
                        wrapped.get((player.page, player.ordinate), []), reverse=True
                    )
                ]
                if parts:
                    player = replace(player, reason=" ".join(parts))
            tail = tails.get((player.page, player.ordinate))
            if tail:
                player = replace(player, reason=" ".join([player.reason, *tail]).strip())
            # Lines joined above (wrapped, continued or three-line) may end in a broken hyphen.
            player = replace(player, reason=join_hyphen_breaks(player.reason))
            players.append(player)
        results.append(
            TeamSubmission(
                game_day, game, name, status, tuple(players), tuple(sorted(builder.errors))
            )
        )
    games = tuple(
        GameBlock(game_day, game, game_times[game_day, game], tuple(names))
        for (game_day, game), names in sorted(per_game.items())
    )
    return HistoricalReport(
        published.replace(tzinfo=None),
        len(pages),
        0,
        tuple(results),
        games,
        out_of_order,
        continued,
        offset,
        three_line,
    )


MAX_SLOT_DRIFT = timedelta(minutes=60)


def parse_report_pdf(payload: bytes, url_slot: datetime) -> HistoricalReport:
    """Parse a report using its printed clock, bounded by the slot its file name encodes.

    The printed clock is authoritative: hour-only names usually print :30 but not always
    (``2025-12-21_05PM`` prints 05:45 PM). A printed clock more than an hour from the file
    name's slot is rejected as a mislabeled file.
    """
    if url_slot.utcoffset() is None:
        raise ValueError("url slot must be timezone-aware Eastern time")
    pages, rotated = pages_any_rotation(payload)
    printed = printed_clock(pages).replace(tzinfo=url_slot.tzinfo)
    if abs(printed - url_slot) > MAX_SLOT_DRIFT:
        raise ValueError("printed publication clock is more than an hour from the file name")
    report = parse_historical(pages, printed)
    return replace(report, rotated_pages=rotated)


def team_status_counts(report: HistoricalReport) -> Counter[str]:
    return Counter(item.status for item in report.submissions)
