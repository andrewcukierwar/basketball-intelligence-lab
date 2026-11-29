"""Parse private #55 NBA report snapshots into per-team status submissions."""

from __future__ import annotations

import argparse
import json
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from hashlib import sha256
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import Any

MATCHUP = re.compile(r"[A-Z]{3}\s*@\s*[A-Z]{3}")
PUBLICATION = re.compile(r"\bInjury\s+Report:\s*(\d{2}/\d{2}/\d{2}\s+\d{1,2}:\d{2}\s+[AP]M)", re.I)
HEADER = "game date game time matchup team player name current status reason"
ANCHORS = {"game", "matchup", "team", "player", "current", "reason"}
PLAYER_STATUSES = {"available", "probable", "questionable", "doubtful", "out"}
TEAM_MARKERS = {
    "not yet submitted": "not_submitted",
    "not submitted": "not_submitted",
    "no injuries to report": "no_injuries",
    "nothing to report": "no_injuries",
}
Fragment = tuple[float, str]
Page = list[tuple[float, list[Fragment]]]


@dataclass(frozen=True)
class PlayerStatus:
    name: str
    status: str
    page: int
    ordinate: float


@dataclass(frozen=True)
class TeamSubmission:
    game_date: date
    matchup: str
    team: str
    status: str
    players: tuple[PlayerStatus, ...]
    issues: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    pdf_sha256: str
    available_at: datetime
    published_at: datetime
    submissions: tuple[TeamSubmission, ...]


@dataclass
class _Team:
    players: dict[str, PlayerStatus] = field(default_factory=dict)
    errors: set[str] = field(default_factory=set)
    marker: str | None = None

    def add(self, cells: list[str], page: int, ordinate: float) -> None:
        name, status, reason = cells[4:]
        marker = TEAM_MARKERS.get(reason.casefold())
        if marker is not None:
            if self.marker is not None or self.players or name or status:
                self.errors.add("conflicting_submission_marker")
            self.marker = marker
        elif name or status:
            if self.marker is not None:
                self.errors.add("conflicting_submission_marker")
            normalized = name.casefold()
            if not normalized or status.casefold() not in PLAYER_STATUSES:
                self.errors.add("invalid_player_status")
            elif normalized in self.players:
                self.errors.add("duplicate_player")
            else:
                self.players[normalized] = PlayerStatus(name, status.casefold(), page, ordinate)
        elif reason:
            self.errors.add("unattributed_reason_row")


def _pages(payload: bytes) -> list[Page]:
    try:
        reader = import_module("pypdf").PdfReader(BytesIO(payload))
    except ModuleNotFoundError as exc:
        raise RuntimeError("use the existing #55 PDF dependency to parse archived reports") from exc
    if not 1 <= len(reader.pages) <= 50:
        raise ValueError("report page count falls outside the #55 contract")
    pages = []
    for page in reader.pages:
        lines: dict[float, list[Fragment]] = defaultdict(list)

        def visit(text: str, cm: list[float], tm: list[float], *_: Any) -> None:
            text = " ".join(text.split())
            if text:
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                lines[round(y, 1)].append((x, text))

        page.extract_text(visitor_text=visit)
        pages.append([(y, sorted(line)) for y, line in sorted(lines.items(), reverse=True)])
    return pages


def _page_rows(
    lines: Page, published: datetime, columns: list[float]
) -> tuple[list[tuple[float, list[str]]], list[float]]:
    rows = []
    seen_title = False
    for ordinate, line in lines:
        joined = " ".join(text for _, text in line)
        clock = PUBLICATION.fullmatch(joined)
        if clock:
            printed = datetime.strptime(clock[1].upper(), "%m/%d/%y %I:%M %p")
            if printed != published.replace(tzinfo=None) or seen_title:
                raise ValueError("printed publication clock disagrees with the capture")
            seen_title = True
            continue
        if joined.casefold().startswith("page "):
            continue
        if joined.casefold() == HEADER:
            columns = [x for x, text in line if text.split()[0].casefold() in ANCHORS]
            if len(columns) != 7:
                raise ValueError("could not locate all seven report columns")
            continue
        if not seen_title or not columns:
            raise ValueError("table rows have no verified publication and column headers")
        fields: list[list[str]] = [[] for _ in columns]
        for x, text in line:
            column = bisect_right(columns, x) - 1
            if column < 0:
                raise ValueError("unexpected text left of the report table")
            fields[column].append(text)
        rows.append((ordinate, [" ".join(tokens) for tokens in fields]))
    if not seen_title:
        raise ValueError("missing printed report publication clock")
    return rows, columns


def _reason_only(cells: list[str]) -> bool:
    return bool(cells[6] and not any(cells[:6]) and cells[6].casefold() not in TEAM_MARKERS)


def _wrapped_reason_rows(rows: list[tuple[float, list[str]]]) -> set[float]:
    # The PDF centres a two-line reason 7 points above and below its player row.
    reasons = {ordinate for ordinate, cells in rows if _reason_only(cells)}
    linked = Counter[float]()
    for ordinate, cells in rows:
        if cells[4] and cells[5].casefold() in PLAYER_STATUSES and not cells[6]:
            # The text extractor rounds ordinates to one decimal place.
            above = [value for value in reasons if abs(value - ordinate - 7) <= 0.15]
            below = [value for value in reasons if abs(value - ordinate + 7) <= 0.15]
            if len(above) == len(below) == 1:
                linked.update((*above, *below))
    return {ordinate for ordinate, candidates in linked.items() if candidates == 1}


def parse_pages(pages: list[Page], published: datetime) -> tuple[TeamSubmission, ...]:
    """Resolve the printed rows with header-derived columns and carry context across pages."""
    columns: list[float] = []
    teams: dict[tuple[date, str, str], _Team] = {}
    day: date | None = None
    matchup: str | None = None
    team: _Team | None = None
    for page, lines in enumerate(pages, start=1):
        rows, columns = _page_rows(lines, published, columns)
        continuations = _wrapped_reason_rows(rows)
        for ordinate, cells in rows:
            if _reason_only(cells):
                if ordinate in continuations:
                    continue
                if team is None:
                    raise ValueError("unattributed reason row has no printed team context")
                team.errors.add("unattributed_reason_row")
                continue
            if cells[0]:
                next_day = datetime.strptime(cells[0], "%m/%d/%Y").date()
                if (day is not None and next_day < day) or (
                    abs(next_day - published.date()) > timedelta(days=3)
                ):
                    raise ValueError("game dates disagree with the bounded report calendar")
                day, matchup, team = next_day, None, None
            if cells[2]:
                if not MATCHUP.fullmatch(cells[2]):
                    raise ValueError("unrecognized printed matchup")
                matchup, team = "".join(cells[2].split()), None
            if cells[3]:
                if day is None or matchup is None:
                    raise ValueError("submitted team has no game-date and matchup context")
                key = (day, matchup, cells[3])
                team = teams.setdefault(key, _Team())
            if team is not None:
                team.add(cells, page, ordinate)
            elif any(cells[4:]):
                raise ValueError("status row has no printed team context")

    matchup_counts = Counter((day, game) for day, game, _ in teams)
    if not matchup_counts or set(matchup_counts.values()) != {2}:
        raise ValueError("report matchups do not each have two distinct teams")
    results = []
    for (day, matchup, name), builder in teams.items():
        if not builder.players and builder.marker is None:
            builder.errors.add("missing_submission_content")
        status = "invalid" if builder.errors else builder.marker or "reported"
        results.append(
            TeamSubmission(
                day,
                matchup,
                name,
                status,
                tuple(builder.players.values()),
                tuple(sorted(builder.errors)),
            )
        )
    return tuple(results)


def load_snapshot(directory: Path) -> Report:
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if manifest["quality"] != "verified" or manifest["availability_basis"] != "capture_bound":
        raise ValueError("report or schedule crosswalk was not verified by #55")
    payloads = {name: (directory / name).read_bytes() for name in ("report.pdf", "matchups.json")}
    digests = {name: sha256(data).hexdigest() for name, data in payloads.items()}
    if any(value != manifest["outputs"][name] for name, value in digests.items()):
        raise ValueError("archived report or schedule crosswalk digest differs from the capture")
    published = datetime.fromisoformat(manifest["publication_clock"])
    available = datetime.fromisoformat(manifest["available_at"])
    retrieved = datetime.fromisoformat(manifest["retrieved_at"])
    if any(clock.utcoffset() is None for clock in (published, available, retrieved)) or not (
        published <= retrieved == available
    ):
        raise ValueError("report publication and capture clocks are invalid")
    submissions = parse_pages(_pages(payloads["report.pdf"]), published)
    games = {(item.game_date.isoformat(), item.matchup) for item in submissions}
    crosswalk = {
        (row["game_date"], row["matchup"])
        for row in json.loads(payloads["matchups.json"])
        if row["status"] != "missing_from_report"
    }
    if games != crosswalk or len(games) != manifest["reported_matchups"]:
        raise ValueError("parsed report matchups differ from the pinned #55 crosswalk")
    return Report(digests["report.pdf"], available, published, submissions)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    report = load_snapshot(args.snapshot)
    print(
        json.dumps(
            {
                "pdf_sha256": report.pdf_sha256,
                "available_at": report.available_at.isoformat(),
                "teams": dict(sorted(Counter(item.status for item in report.submissions).items())),
                "player_status_rows": sum(len(item.players) for item in report.submissions),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
