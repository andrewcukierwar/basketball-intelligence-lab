"""Record timed betting lines for the #783 early cohort (evaluation only, ADR-0051 and ADR-0084).

``poll`` saves ESPN's scoreboard for today and the next two Eastern dates, exactly as received,
with our clock and the server's. It never reads a line. ``status`` applies the protocol's line
rules and prints delivery counts only: whether a line arrived, never its value.

Rules: docs/research/m12-pure-prospective-plan.md, "Early cohort". No forecasting code may import
this module or name its store (tests/test_line_logger_lineage.py), and it imports nothing from
the rest of the package, so a job can run it from a copy of this one file.

Installing it as a live job needs the maintainer's written approval.
"""

from __future__ import annotations

import argparse
import fcntl
import gzip
import json
import math
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

VERSION = "line-logger-783-v1"
EASTERN = ZoneInfo("America/New_York")
SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
USER_AGENT = "scoreboard-logger/1.0"
DAYS_AHEAD = 2
TIMEOUT_SECONDS = 30
MAX_BODY_BYTES = 20_000_000

QUALIFY_AT = time(20, 30)  # evening before: schedule fixed
STAMP_DEADLINE = time(21, 0)  # evening before: latest outside timestamp
PAIRED_DEADLINE = time(10, 0)  # game day
CLOCK_TOLERANCE = timedelta(minutes=2)
CLOSING_LIMIT = timedelta(minutes=15)
# One missed 10-minute poll breaks the chain that lets a first line count as the opening line.
WITNESS_GAP = timedelta(minutes=15)

KEPT_HEADERS = (
    "date",
    "age",
    "cache-control",
    "expires",
    "last-modified",
    "etag",
    "x-cache",
    "via",
)


class LineLoggerError(RuntimeError):
    """The store is damaged or a request is not allowed."""


# --- Fetching ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reply:
    status: int
    headers: Mapping[str, str]
    body: bytes


Fetcher = Callable[[str], Reply]
Clock = Callable[[], datetime]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any
    ) -> Request | None:
        return None  # urllib then raises HTTPError, which is recorded as a failed reply


def scoreboard_url(day: date) -> str:
    return f"{SCOREBOARD_URL}?dates={day:%Y%m%d}"


def fetch(url: str) -> Reply:
    """One HTTPS GET to the scoreboard. No retry and no redirect: the next poll is the retry."""
    if not url.startswith(SCOREBOARD_URL + "?"):
        raise LineLoggerError("only the ESPN scoreboard may be requested")
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=TIMEOUT_SECONDS) as response:
            return _reply(int(response.status), response)
    except HTTPError as error:
        with error:
            return _reply(int(error.code), error)


def _reply(status: int, response: Any) -> Reply:
    body = response.read(MAX_BODY_BYTES + 1)
    if len(body) > MAX_BODY_BYTES:
        raise LineLoggerError("reply is larger than the size limit")
    return Reply(status, {k.lower(): v for k, v in response.headers.items()}, body)


# --- Store -------------------------------------------------------------------------------------


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _when(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("time has no zone")
    return parsed.astimezone(UTC)


def _write_once(path: Path, data: bytes) -> None:
    """Publish a complete read-only file, refusing to replace an existing one."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o400)
        os.link(temporary, path)  # fails if the name is taken
    finally:
        temporary.unlink(missing_ok=True)


def _object_path(store: Path, digest: str) -> Path:
    return store / "objects" / digest[:2] / f"{digest}.json.gz"


def _save_body(store: Path, body: bytes) -> str:
    digest = sha256(body).hexdigest()
    path = _object_path(store, digest)
    if path.exists():
        load_body(store, digest)
    else:
        _write_once(path, gzip.compress(body, mtime=0))
    return digest


def load_body(store: Path, digest: str) -> bytes:
    try:
        body = gzip.decompress(_object_path(store, digest).read_bytes())
    except (OSError, EOFError, ValueError) as error:
        raise LineLoggerError(f"saved reply {digest} is missing or unreadable") from error
    if sha256(body).hexdigest() != digest:
        raise LineLoggerError(f"saved reply {digest} does not match its hash")
    return body


@contextmanager
def _only_one(store: Path) -> Iterator[bool]:
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (store / "poll.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _now() -> datetime:
    return datetime.now(UTC)


def poll(
    store: Path, *, start: date, end: date, fetcher: Fetcher = fetch, clock: Clock = _now
) -> dict[str, Any] | None:
    """Save one poll. ``start`` and ``end`` are Eastern game dates; outside them nothing is sent.

    Every attempt leaves a record, including one that fails. Returns None if nothing was due or
    another poll is still running.
    """
    today = clock().astimezone(EASTERN).date()
    days = [today + timedelta(days=n) for n in range(DAYS_AHEAD + 1)]
    days = [day for day in days if start <= day <= end]
    if not days:
        return None
    with _only_one(store) as mine:
        if not mine:
            return None
        began = clock()
        replies = [_attempt(store, day, fetcher, clock) for day in days]
        stamp = f"{began.astimezone(UTC):%Y%m%dT%H%M%S%fZ}"
        record = {"version": VERSION, "poll_id": stamp, "replies": replies}
        payload = (json.dumps(record, indent=1, sort_keys=True) + "\n").encode()
        _write_once(store / "polls" / stamp[:8] / f"{stamp}.json", payload)
    return record


def _attempt(store: Path, day: date, fetcher: Fetcher, clock: Clock) -> dict[str, Any]:
    url = scoreboard_url(day)
    row: dict[str, Any] = {"day": day.isoformat(), "url": url, "requested_at": _iso(clock())}
    try:
        reply = fetcher(url)
    except Exception as error:  # any failure is evidence and must not stop the other dates
        return row | {"ended_at": _iso(clock()), "error": type(error).__name__}
    row |= {
        "received_at": _iso(clock()),
        "status": reply.status,
        "headers": {name: reply.headers[name] for name in KEPT_HEADERS if name in reply.headers},
        "sha256": _save_body(store, reply.body),
        "bytes": len(reply.body),
    }
    return row


# --- Reading a saved reply ---------------------------------------------------------------------


@dataclass(frozen=True)
class Quote:
    """What one book showed for one game. ``home_spread`` is as printed: -3 means home by 3."""

    state: str  # "none", "line", "off" (listed but not offered) or "unreadable"
    home_spread: float | None = None
    home_price: str | None = None
    away_price: str | None = None


@dataclass(frozen=True)
class Listing:
    event_id: str
    teams: frozenset[str]
    listed_tip: datetime
    regular_season: bool
    called_off: bool
    quote: Quote


@dataclass(frozen=True)
class Snapshot:
    """One date's reply within one poll."""

    poll_id: str
    day: date
    requested_at: datetime
    received_at: datetime | None
    server_date: datetime | None
    age_seconds: float | None
    listings: Mapping[str, Listing] | None  # None when the reply failed or could not be read

    def on_time(self, after: datetime | None = None) -> bool:
        """Successful, dated within two minutes of our clock, and not an old cached copy."""
        if self.listings is None or self.received_at is None or self.server_date is None:
            return False
        if abs(self.server_date - self.received_at) > CLOCK_TOLERANCE:
            return False
        if self.age_seconds is not None and not (
            0 <= self.age_seconds < CLOCK_TOLERANCE.total_seconds()
        ):
            return False
        return after is None or (self.requested_at > after and self.server_date > after)

    def quote(self, event_id: str) -> Quote:
        listing = (self.listings or {}).get(event_id)
        return listing.quote if listing else Quote("none")


def _spread(value: Any) -> float | None:
    text = str(value).strip().upper()
    if text in {"PK", "PICK", "EVEN", "EV"}:
        return 0.0
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", text):
        return None
    return float(text)


def _price(side: Mapping[str, Any]) -> str | None:
    value = side.get("odds")
    return None if value in (None, "") else str(value).strip().upper()


def _current(point_spread: Mapping[str, Any], side: str) -> Mapping[str, Any]:
    # ESPN calls the current number "close" even while the market is open.
    return (point_spread.get(side) or {}).get("close") or {}


def read_quote(competition: Mapping[str, Any], book: str) -> Quote:
    """The named book's current spread. Odd or disagreeing fields make it unreadable, never a guess."""
    try:
        return _read_quote(competition, book)
    except (ValueError, KeyError, TypeError, AttributeError):
        return Quote("unreadable")  # one odd game must not spoil the rest of the reply


def _read_quote(competition: Mapping[str, Any], book: str) -> Quote:
    if competition["status"]["type"]["state"] != "pre":
        return Quote("none")
    odds = [
        item
        for item in competition.get("odds") or []
        if item and (item.get("provider") or {}).get("name") == book
    ]
    if not odds:
        return Quote("none")
    if len(odds) > 1:
        return Quote("unreadable")
    point_spread = odds[0].get("pointSpread") or {}
    home, away = _current(point_spread, "home"), _current(point_spread, "away")
    if not home and not away and odds[0].get("spread") is None:
        return Quote("none")
    prices = (_price(home), _price(away))
    if "OFF" in {*prices, str(home.get("line")).upper(), str(away.get("line")).upper()}:
        return Quote("off")
    spread, mirror = _spread(home.get("line")), _spread(away.get("line"))
    summary = odds[0].get("spread")
    if spread is None or mirror is None or spread != -mirror:
        return Quote("unreadable")
    if summary is not None and (not math.isfinite(float(summary)) or float(summary) != spread):
        return Quote("unreadable")
    return Quote("line", spread, *prices)


def read_listings(body: bytes, day: date, book: str) -> dict[str, Listing]:
    """Games on ``day``. Raises if any part of the reply does not have the expected shape."""
    listings: dict[str, Listing] = {}
    for event in json.loads(body)["events"]:
        tip = _when(event["date"])
        if tip.astimezone(EASTERN).date() != day:
            continue
        competition = event["competitions"][0]
        status = competition["status"]["type"]
        event_id = str(event["id"])
        if event_id in listings:
            raise ValueError("game listed twice")
        listings[event_id] = Listing(
            event_id=event_id,
            teams=frozenset(str(side["team"]["id"]) for side in competition["competitors"]),
            listed_tip=tip,
            regular_season=event["season"]["type"] == 2,
            called_off=status["name"] in {"STATUS_POSTPONED", "STATUS_CANCELED"},
            quote=read_quote(competition, book),
        )
    return listings


def _header_time(value: str | None) -> datetime | None:
    try:
        parsed = parsedate_to_datetime(value or "")
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _age(headers: Mapping[str, str]) -> float | None:
    if "age" not in headers:
        return None
    try:
        return float(headers["age"])
    except ValueError:
        return math.inf  # present but unreadable is not fresh


def load_snapshots(store: Path, book: str) -> dict[date, list[Snapshot]]:
    """Every saved reply by game date, in the order requested."""
    parsed: dict[tuple[str, date], dict[str, Listing] | None] = {}
    by_day: dict[date, list[Snapshot]] = {}
    for path in sorted((store / "polls").glob("*/*.json")):
        record = json.loads(path.read_bytes())
        if record["version"] != VERSION or record["poll_id"] != path.stem:
            raise LineLoggerError(f"unexpected poll record {path.name}")
        for row in record["replies"]:
            day = date.fromisoformat(row["day"])
            listings = None
            if row.get("status") == 200:
                key = (row["sha256"], day)
                if key not in parsed:
                    body = load_body(store, row["sha256"])
                    try:
                        parsed[key] = read_listings(body, day, book)
                    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                        parsed[key] = None
                listings = parsed[key]
            headers = row.get("headers", {})
            received = row.get("received_at")
            by_day.setdefault(day, []).append(
                Snapshot(
                    poll_id=record["poll_id"],
                    day=day,
                    requested_at=_when(row["requested_at"]),
                    received_at=_when(received) if received else None,
                    server_date=_header_time(headers.get("date")),
                    age_seconds=_age(headers),
                    listings=listings,
                )
            )
    return {day: sorted(by_day[day], key=lambda s: s.requested_at) for day in sorted(by_day)}


# --- Protocol rules ----------------------------------------------------------------------------


@dataclass(frozen=True)
class SeenLine:
    poll_id: str
    received_at: datetime
    quote: Quote


@dataclass(frozen=True)
class GameLines:
    first: SeenLine | None
    first_is_opening: bool
    paired: SeenLine | None
    closing: SeenLine | None

    @property
    def complete(self) -> bool:
        return self.paired is not None and self.closing is not None


def _eastern(day: date, at: time) -> datetime:
    return datetime.combine(day, at, EASTERN).astimezone(UTC)


def _line(snapshot: Snapshot, event_id: str, after: datetime | None = None) -> SeenLine | None:
    quote = snapshot.quote(event_id)
    if quote.state != "line" or not snapshot.on_time(after) or snapshot.received_at is None:
        return None
    return SeenLine(snapshot.poll_id, snapshot.received_at, quote)


def select_lines(
    snapshots: Sequence[Snapshot],
    event_id: str,
    day: date,
    *,
    stamped_at: datetime | None,
    actual_tip: datetime | None,
) -> GameLines:
    """Pick a game's first, paired and closing lines from its date's snapshots.

    ``stamped_at`` is the forecast's outside timestamp. Without it, or if it came after 21:00 ET
    the evening before, there is no paired line. Closing is the last valid line received within
    15 minutes before ``actual_tip``. A missing line stays missing.
    """
    first, opening = None, False
    for position, snapshot in enumerate(snapshots):
        first = _line(snapshot, event_id)
        if first is not None:
            before = snapshots[position - 1] if position else None
            opening = (
                before is not None
                and before.on_time()
                and before.quote(event_id).state == "none"
                and snapshot.requested_at - before.requested_at <= WITNESS_GAP
            )
            break
    if stamped_at is None or stamped_at > _eastern(day - timedelta(days=1), STAMP_DEADLINE):
        return GameLines(first, opening, None, None)

    valid = [seen for s in snapshots if (seen := _line(s, event_id, stamped_at)) is not None]
    deadline = _eastern(day, PAIRED_DEADLINE)
    if actual_tip is not None:
        valid = [seen for seen in valid if seen.received_at < actual_tip]
    paired = next((seen for seen in valid if seen.received_at <= deadline), None)
    closing = None
    if actual_tip is not None and valid:
        last = valid[-1]
        used = paired is not None and last.poll_id == paired.poll_id
        if not used and actual_tip - last.received_at <= CLOSING_LIMIT:
            closing = last
    return GameLines(first, opening, paired, closing)


def qualifying_games(by_day: Mapping[date, Sequence[Snapshot]], day: date) -> list[Listing] | None:
    """Regular-season games whose teams have none the day before, fixed at 20:30 ET that evening.

    None when either date has no usable schedule by then.
    """
    cutoff = _eastern(day - timedelta(days=1), QUALIFY_AT)

    def schedule(on: date) -> list[Listing] | None:
        for snapshot in reversed(by_day.get(on, ())):
            if snapshot.on_time() and snapshot.received_at and snapshot.received_at <= cutoff:
                games = (snapshot.listings or {}).values()
                return [game for game in games if not game.called_off]
        return None

    games, before = schedule(day), schedule(day - timedelta(days=1))
    if games is None or before is None:
        return None
    busy = frozenset[str]().union(*(game.teams for game in before))
    return [game for game in games if game.regular_season and not game.teams & busy]


# --- Delivery counts ---------------------------------------------------------------------------


def delivery_counts(
    by_day: Mapping[date, Sequence[Snapshot]],
    *,
    now: datetime,
    tips: Mapping[str, datetime] | None = None,
    rehearsal: bool = False,
) -> dict[str, Any]:
    """Counts only, never a line or whether one moved.

    Forecasts are assumed stamped at the 21:00 ET deadline. A game without a supplied tip uses
    its listed start, which is earlier than the real one, and is counted under
    ``closing_from_listed_start``. Games are counted once their tip is 15 minutes old.
    """
    tips = tips or {}
    counts: Counter[str] = Counter()
    lead_hours: Counter[int] = Counter()
    unknown_days: list[str] = []
    for day, snapshots in by_day.items():
        counts["replies"] += len(snapshots)
        counts["replies_on_time"] += sum(s.on_time() for s in snapshots)
        # The first date logged has no earlier date to check rest against.
        if day - timedelta(days=1) not in by_day or now < _eastern(day, time(0)):
            continue
        games = qualifying_games(by_day, day)
        if games is None:
            unknown_days.append(day.isoformat())
            continue
        for game in games:
            tip, known = _tip(game, snapshots, tips)
            if now < tip + CLOSING_LIMIT:
                continue
            if _left(game, snapshots):
                counts["games_moved_or_called_off"] += 1
                continue
            stamp = _eastern(day - timedelta(days=1), STAMP_DEADLINE)
            lines = select_lines(snapshots, game.event_id, day, stamped_at=stamp, actual_tip=tip)
            counts["games"] += 1
            counts["first_line"] += lines.first is not None
            counts["first_line_is_opening"] += lines.first_is_opening
            counts["paired_line"] += lines.paired is not None
            counts["closing_line"] += lines.closing is not None
            counts["closing_from_listed_start"] += not known
            counts["both_lines"] += lines.complete
            counts["games_with_an_unreadable_line"] += any(
                s.quote(game.event_id).state == "unreadable" for s in snapshots
            )
            pair = (lines.paired, lines.closing)
            counts["both_lines_priced"] += all(
                seen and seen.quote.home_price and seen.quote.away_price for seen in pair
            )
            if lines.first is not None:
                wait = _eastern(day, time(0)) - lines.first.received_at
                lead_hours[math.floor(wait.total_seconds() / 3600)] += 1
    names = (
        "replies",
        "replies_on_time",
        "games",
        "first_line",
        "first_line_is_opening",
        "paired_line",
        "closing_line",
        "closing_from_listed_start",
        "both_lines",
        "games_moved_or_called_off",
        "games_with_an_unreadable_line",
    )
    result: dict[str, Any] = {name: counts[name] for name in names}
    result["days_without_a_schedule_by_2030"] = unknown_days
    if rehearsal:
        result["both_lines_priced"] = counts["both_lines_priced"]
        result["first_line_hours_before_game_date"] = {
            str(hours): lead_hours[hours] for hours in sorted(lead_hours, reverse=True)
        }
    return result


def _left(game: Listing, snapshots: Sequence[Snapshot]) -> bool:
    """Whether the date's latest usable reply no longer lists the game, or lists it as called off."""
    for snapshot in reversed(snapshots):
        if snapshot.on_time() and snapshot.listings is not None:
            latest = snapshot.listings.get(game.event_id)
            return latest is None or latest.called_off
    return False


def _tip(
    game: Listing, snapshots: Sequence[Snapshot], tips: Mapping[str, datetime]
) -> tuple[datetime, bool]:
    if game.event_id in tips:
        return tips[game.event_id], True
    listed = game.listed_tip
    for snapshot in snapshots:  # a start moved within the date: use the latest listing
        if snapshot.listings and game.event_id in snapshot.listings:
            listed = snapshot.listings[game.event_id].listed_tip
    return listed, False


# --- Command line ------------------------------------------------------------------------------


def main(
    argv: Sequence[str] | None = None, *, fetcher: Fetcher = fetch, clock: Clock = _now
) -> int:
    parser = argparse.ArgumentParser(description="Timed betting-line logger (#783 early cohort)")
    commands = parser.add_subparsers(dest="command", required=True)
    polling = commands.add_parser("poll", help="save one poll")
    polling.add_argument("--start", type=date.fromisoformat, required=True, help="first game date")
    polling.add_argument("--end", type=date.fromisoformat, required=True, help="last game date")
    status = commands.add_parser("status", help="print delivery counts, never a line")
    status.add_argument("--book", required=True, help="exact provider name in ESPN's feed")
    status.add_argument("--tips", type=Path, help="JSON of ESPN game ID to actual tip time")
    status.add_argument(
        "--rehearsal", action="store_true", help="also show when lines appear and if priced"
    )
    for command in (polling, status):
        command.add_argument("--store", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "poll":
        if args.end < args.start:
            parser.error("--end is before --start")
        record = poll(args.store, start=args.start, end=args.end, fetcher=fetcher, clock=clock)
        if record is None:
            print("nothing due, or another poll is running")
            return 0
        failed = sum(row.get("status") != 200 for row in record["replies"])
        print(f"{record['poll_id']}: {len(record['replies'])} replies, {failed} failed")
        return 1 if failed else 0

    if not (args.store / "polls").is_dir():
        parser.error("no polls found in --store")
    tips = None
    if args.tips:
        tips = {str(k): _when(v) for k, v in json.loads(args.tips.read_text()).items()}
    counts = delivery_counts(
        load_snapshots(args.store, args.book), now=clock(), tips=tips, rehearsal=args.rehearsal
    )
    print(json.dumps(counts, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
