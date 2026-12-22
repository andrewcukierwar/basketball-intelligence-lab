"""Parse private #55 NBA report snapshots into per-team status submissions."""

from __future__ import annotations

import argparse
import json
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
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

# Injury-severity tiers (#489): deterministic keyword classification of the printed
# report reason. Rules are evaluated in declared precedence order (organisational
# assignment/suspension first, then illness, then surgical/major, then rest/load,
# then minor soft tissue); the first match wins. Anything else — including an
# empty reason — is "unknown" (fail-closed: never upgraded or downgraded by guess).
SEVERITY_TIERS = (
    "rest_load_mgmt",
    "illness",
    "minor_soft_tissue",
    "major_surgery_return",
    "g_league_two_way",
    "personal_suspension",
    "unknown",
)
_SEVERITY_RULES: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "g_league_two_way",
        (
            re.compile(r"\bg[-\s]?league\b"),
            re.compile(r"\bminor league\b"),
            re.compile(r"\btwo[-\s]?way\b"),
        ),
    ),
    (
        "personal_suspension",
        (re.compile(r"\bsuspension\b"), re.compile(r"\bsuspended\b"), re.compile(r"\bpersonal\b")),
    ),
    (
        "illness",
        (
            re.compile(r"\billness\b"),
            re.compile(r"\bflu\b"),
            re.compile(r"\bfever\b"),
            re.compile(r"\bcovid\b"),
            re.compile(r"\bcontagious\b"),
            re.compile(r"\bnot feeling well\b"),
        ),
    ),
    (
        # Surgery/post-op context required: bare "ACL"/"Achilles" reasons are
        # usually sprains/tendinitis and classify minor below, not major.
        "major_surgery_return",
        (
            re.compile(r"\bsurg\w*\b"),
            re.compile(r"\bpost[-\s]?op\w*\b"),
        ),
    ),
    (
        "rest_load_mgmt",
        (
            re.compile(r"\brest\b"),
            re.compile(r"\brested\b"),
            re.compile(r"\bload management\b"),
        ),
    ),
    (
        "minor_soft_tissue",
        (
            re.compile(r"\bsprain\w*\b"),
            re.compile(r"\bstrain\w*\b"),
            re.compile(r"\bsoreness\b"),
            re.compile(r"\bsore\b"),
            re.compile(r"\btendinitis\b"),
            re.compile(r"\btendinopathy\b"),
            re.compile(r"\bcontusion\b"),
            re.compile(r"\bbruise\w*\b"),
            re.compile(r"\bspasm\w*\b"),
            re.compile(r"\bminor\b"),
        ),
    ),
)

# Second pass (#721, ADR-0094): tried only when no rule above matches, so it can only move
# reasons out of "unknown". Declared from medical meaning, never from results:
#   major: broken bone, stress reaction, rupture, unqualified tear, herniated disc, or a repair;
#   rest/load: planned management or conditioning of a known problem;
#   personal: away from the team for a reason that is not medical;
#   minor: inflammation, overuse, tightness, swelling or bruising without structural damage.
# Left "unknown" on purpose: partial tears, concussions, subluxations, "injury recovery",
# protective gear, coach's decisions, and a body part with no diagnosis.
_FALLBACK_RULES: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "personal_suspension",
        (re.compile(r"\bnot with (?:the )?team\b"), re.compile(r"\btrade pending\b")),
    ),
    (
        "major_surgery_return",
        (
            re.compile(r"\barthroscop\w*\b"),
            re.compile(r"\brepair\w*\b"),
            re.compile(r"\breconstruct\w*\b"),
            re.compile(r"\bfractur\w*\b"),
            re.compile(r"\bstress reaction\b"),
            re.compile(r"\bherniat\w*\b"),
            # "partial" anywhere, or "wear and tear", leaves the reason unknown.
            re.compile(r"^(?!.*\bpartial)(?!.*\bwear\b).*\b(?:torn|tears?|ruptur\w*)\b", re.S),
        ),
    ),
    (
        "rest_load_mgmt",
        (re.compile(r"\bmanagement\b"), re.compile(r"\breconditioning\b")),
    ),
    (
        "minor_soft_tissue",
        (
            re.compile(r"\bplantar fasci\w*\b"),
            re.compile(r"\bbursitis\b"),
            re.compile(r"\bimpingement\b"),
            re.compile(r"\b(?:teno)?synovitis\b"),
            re.compile(r"\binflammation\b"),
            re.compile(r"\btightness\b"),
            re.compile(r"\bstiffness\b"),
            re.compile(r"\beffusion\b"),
            re.compile(r"\bswelling\b"),
            re.compile(r"\bpatellofemoral pain\b"),
            re.compile(r"\bhip pointer\b"),
            re.compile(r"\bbon(?:e)?y edema\b"),
        ),
    ),
)


# Official reports print every medical reason under the category "Injury/Illness - "
# (e.g. "Injury/Illness - Left Ankle; Sprain"). Its word "Illness" would otherwise put
# every medical reason in the ``illness`` tier, so classification uses the detail (#710).
# A bare "Injury/Illness" category with no detail is therefore "unknown".
CATEGORY_PREFIX = re.compile(r"^\s*injury\s*/\s*illness\s*(?:[-\u2013\u2014]\s*|$)", re.I)


def classify_injury_reason(reason: str) -> str:
    """Map a printed injury-report reason to a #489 severity tier (deterministic).

    A leading ``Injury/Illness -`` category is removed first, so the tier comes from the
    printed detail (#710).
    """
    text = CATEGORY_PREFIX.sub("", reason).casefold()
    if not text.strip():
        return "unknown"
    for tier, patterns in (*_SEVERITY_RULES, *_FALLBACK_RULES):
        if any(pattern.search(text) for pattern in patterns):
            return tier
    return "unknown"


@dataclass(frozen=True)
class PlayerStatus:
    name: str
    status: str
    page: int
    ordinate: float
    # Printed reason text (single-line, or the joined wrapped continuation for
    # two-line reasons; empty when the report printed none). #489.
    reason: str = ""

    @property
    def severity(self) -> str:
        return classify_injury_reason(self.reason)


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
                self.players[normalized] = PlayerStatus(
                    name, status.casefold(), page, ordinate, reason
                )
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


def _wrapped_reason_links(rows: list[tuple[float, list[str]]]) -> dict[float, float]:
    """Map each paired wrapped-reason fragment ordinate to its player row ordinate.

    The PDF centres a two-line reason 7 points above and below its player row.
    A fragment is linked only when exactly one player row claims it (19pt above
    and below neighbours cannot steal a fragment) — the link is recorded here,
    per page, and the join in ``parse_pages`` keys on it rather than re-deriving
    by distance (which misattributed fragments across team boundaries).
    """
    reasons = {ordinate for ordinate, cells in rows if _reason_only(cells)}
    claims: dict[float, list[float]] = defaultdict(list)
    for ordinate, cells in rows:
        if cells[4] and cells[5].casefold() in PLAYER_STATUSES and not cells[6]:
            # The text extractor rounds ordinates to one decimal place.
            above = [value for value in reasons if abs(value - ordinate - 7) <= 0.15]
            below = [value for value in reasons if abs(value - ordinate + 7) <= 0.15]
            if len(above) == len(below) == 1:
                claims[above[0]].append(ordinate)
                claims[below[0]].append(ordinate)
    return {fragment: players[0] for fragment, players in claims.items() if len(players) == 1}


def _wrapped_reason_rows(rows: list[tuple[float, list[str]]]) -> set[float]:
    return set(_wrapped_reason_links(rows))


def parse_pages(pages: list[Page], published: datetime) -> tuple[TeamSubmission, ...]:
    """Resolve the printed rows with header-derived columns and carry context across pages."""
    columns: list[float] = []
    teams: dict[tuple[date, str, str], _Team] = {}
    # Wrapped-reason fragments linked to their player row ordinate (#489):
    # recorded per page from _wrapped_reason_links and joined onto that exact
    # player's empty reason after the parse. Keying by (page, player ordinate)
    # — resolved through the PlayerStatus itself — avoids the team-context race
    # on the above-fragment (seen before its player's team cell is printed).
    wrapped: dict[tuple[int, float], list[tuple[float, str]]] = defaultdict(list)
    day: date | None = None
    matchup: str | None = None
    team: _Team | None = None
    for page, lines in enumerate(pages, start=1):
        rows, columns = _page_rows(lines, published, columns)
        links = _wrapped_reason_links(rows)
        for ordinate, cells in rows:
            if _reason_only(cells):
                if ordinate in links:
                    wrapped[(page, links[ordinate])].append((ordinate, cells[6]))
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

    # Official reports sometimes print a matchup with only one team and no block at all
    # for the other (not even NOT YET SUBMITTED). That report stays valid for its other
    # games (#709): the unlisted team simply has no TeamSubmission, which consumers treat
    # as unknown (unusable), never as "no injuries". More than two teams still fails.
    matchup_counts = Counter((day, game) for day, game, _ in teams)
    if not matchup_counts or max(matchup_counts.values()) > 2:
        raise ValueError("report matchups list no teams or more than two teams")
    results = []
    for (day, matchup, name), builder in teams.items():
        if not builder.players and builder.marker is None:
            builder.errors.add("missing_submission_content")
        status = "invalid" if builder.errors else builder.marker or "reported"
        players = tuple(builder.players.values())
        if wrapped:
            joined: list[PlayerStatus] = []
            for player in players:
                if not player.reason:
                    parts = [
                        text
                        for _ordinate, text in sorted(
                            wrapped.get((player.page, player.ordinate), []), reverse=True
                        )
                    ]
                    if parts:
                        player = replace(player, reason=" ".join(parts))
                joined.append(player)
            players = tuple(joined)
        results.append(
            TeamSubmission(
                day,
                matchup,
                name,
                status,
                players,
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
                "severity": dict(
                    sorted(
                        Counter(
                            player.severity
                            for item in report.submissions
                            for player in item.players
                        ).items()
                    )
                ),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
