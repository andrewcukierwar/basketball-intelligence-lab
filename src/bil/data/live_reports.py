"""Bring the season's injury reports up to the newest #55 capture (#865).

The SportsDataverse file updates about once a day. The #55 job stores the official report every
hour. This module turns those stored reports into rows of the same file, using only captures
retrieved by ``now``, and for each game only those retrieved 30 minutes before its tip-off. The
source file has no retrieval times, so its rows count from the time printed on them, as in the
tests of past seasons. Player numbers come from the names already matched this season, then from
the season's rosters. A name without one match stays in the table without a number, as the source
file does, and is listed in the result.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from bil.data import availability_report as reports
from bil.data import pilot_sources as ps
from bil.data import season_extension as extension

ET = ZoneInfo("America/New_York")
NOT_SUBMITTED = "NOT YET SUBMITTED"
LEAD = timedelta(minutes=30)
LOOSE_REASON = "unattributed_reason_row"
COLUMNS = (
    "season", "report_datetime", "game_date", "game_time", "report_matchup", "away_team_abbr",
    "home_team_abbr", "team", "report_player_name", "current_status", "reason", "category",
    "previous_status", "game_id", "team_id", "person_id", "match_method",
)  # fmt: skip


class ReportError(extension.ExtensionError):
    pass


def key(name: str) -> str:
    """One key for 'Dončić, Luka' and 'Luka Doncic', whatever the word order or accents."""
    last, _, first = name.partition(",")
    text = unicodedata.normalize("NFKD", f"{first} {last}".casefold())
    return " ".join(sorted(re.sub(r"[^a-z ]", "", text.replace("-", " ")).split()))


def captures(store: Path, day: date, now: datetime) -> list[Path]:
    """Verified captures from ``day``'s folder and the evening before, retrieved by ``now``."""
    found = []
    for folder in (store / (day - timedelta(1)).isoformat(), store / day.isoformat()):
        for path in sorted(folder.glob("*/manifest.json")) if folder.is_dir() else []:
            made = json.loads(path.read_text())
            if (
                made["quality"] == "verified"
                and made["availability_basis"] == "capture_bound"
                and datetime.fromisoformat(made["available_at"]) <= now
            ):
                found.append(path.parent)
    return found


def rows(
    report: reports.Report, games: Mapping[tuple[date, str], tuple[str, str, str]],
    teams: Mapping[str, str], known: Mapping[tuple[str, str], int], year_end: int,
) -> tuple[list[tuple[Any, ...]], list[str]]:  # fmt: skip
    """Source-file rows for one stored report, and the names that have no player number.

    ``games`` maps (date, matchup) to (game id, away team, home team); teams are printed names.
    A team with a status problem raises: half a report would read as good health. A loose line of
    reason text changes no status, so it is allowed; that player's reason may be cut short.
    """
    out: list[tuple[Any, ...]] = []
    missing = []
    clock = report.published_at.astimezone(ET).replace(tzinfo=None)
    for s in report.submissions:
        matchup = s.matchup.replace(" ", "")
        if (s.game_date, matchup) not in games:
            continue
        if set(s.issues) - {LOOSE_REASON}:
            raise ReportError(f"{s.team} on {s.game_date}: {', '.join(s.issues)}")
        game, away, home = games[s.game_date, matchup]
        codes = matchup.split("@")
        team = teams.get(s.team)
        if team not in (away, home):
            raise ReportError(f"{s.team} does not play in {matchup} on {s.game_date}")
        head = (year_end, clock, s.game_date, None, matchup, *codes, s.team)
        tail = (game, int(team))
        if s.status == "not_submitted":
            out.append((*head, None, None, NOT_SUBMITTED, None, None, *tail, None, None))
        elif not s.players:
            out.append((*head, None, None, "NO INJURIES TO REPORT", None, None, *tail, None, None))
        for p in s.players:
            person = known.get((team, key(p.name)))
            if person is None:
                missing.append(p.name)
            reason = re.sub(r"(?<=\w)- (?=\w)", "-", p.reason)  # "Two- Way" across a line break
            out.append((
                *head, p.name, p.status.capitalize(), reason, None, None, *tail, person,
                None if person is None else "exact",
            ))  # fmt: skip
    return out, missing


def _unique(pairs: Iterable[tuple[str, str, int]]) -> dict[tuple[str, str], int]:
    found: dict[tuple[str, str], set[int]] = defaultdict(set)
    for team, name, person in pairs:
        found[team, key(name)].add(int(person))
    return {k: next(iter(v)) for k, v in found.items() if len(v) == 1}


def update(
    season: Path, capture: Path, store: Path, day: date, now: datetime, *, compare: bool = False
) -> dict[str, Any]:
    """Rewrite ``season``'s injury report as known at ``now`` and refresh its record.

    Rows published after ``now`` are dropped. Stored reports are added for ``day``'s games at
    report times the source file lacks. ``compare`` also counts, at times both have, the rows
    that differ in player, status or reason.
    """
    path = season / "extension.json"
    record: dict[str, Any] = json.loads(path.read_text())
    target = season / "data" / extension.COPIES["injury_report"]
    source = capture / "injury_report.parquet"
    clock = now.astimezone(ET).replace(tzinfo=None)
    with duckdb.connect() as db:
        db.execute(f"CREATE TABLE r AS SELECT * FROM read_parquet({extension._q(source)})")
        if tuple(c[0] for c in db.sql("DESCRIBE r").fetchall()) != COLUMNS:
            raise ReportError("the injury report's columns changed")
        db.execute("DELETE FROM r WHERE report_datetime > ?", [clock])
        teams = {str(n): str(t) for n, t in db.sql(
            "SELECT team, any_value(team_id) FROM r GROUP BY 1 HAVING count(DISTINCT team_id) = 1"
        ).fetchall()}  # fmt: skip
        matched = db.sql(
            "SELECT DISTINCT team_id::VARCHAR, report_player_name, person_id FROM r "
            "WHERE person_id IS NOT NULL"
        ).fetchall()
        rosters = db.sql(
            "SELECT team_id::VARCHAR, player, player_id FROM "
            f"read_parquet({extension._q(capture / 'rosters.parquet')})"
        ).fetchall()
        known = _unique(rosters) | _unique(matched)
        codes = {str(t): str(c) for t, c in db.sql(
            "SELECT DISTINCT team_id, CASE WHEN team_id = home THEN home_team_abbr ELSE "
            "away_team_abbr END FROM (SELECT r.*, g.home_team_id::BIGINT AS home FROM r JOIN "
            f"read_parquet({extension._q(capture / 'schedule.parquet')}) g USING (game_id))"
        ).fetchall()}  # fmt: skip
        games = {}
        for game, away, home in db.execute(
            "SELECT game_id, away_team_id::VARCHAR, home_team_id::VARCHAR FROM "
            f"read_parquet({extension._q(capture / 'schedule.parquet')}) "
            "WHERE game_date::DATE = ? AND game_id LIKE '002%'", [day],
        ).fetchall():  # fmt: skip
            games[day, f"{codes[away]}@{codes[home]}"] = game, away, home
        have = {t for (t,) in db.execute(
            "SELECT DISTINCT report_datetime FROM r WHERE game_date = ?", [day]).fetchall()}  # fmt: skip
        # When each game stops taking reports. A report can be printed before and retrieved after.
        closes = {
            str(g["game_id"]): datetime.fromisoformat(g["tip"]) - LEAD
            for g in record.get("slate", {}).get("games", [])
        }
        late: dict[str, list[str]] = {}
        missing: set[str] = set()
        skipped: dict[str, str] = {}
        examples: list[Any] = []
        used, added, compared, differ = [], 0, 0, 0
        for folder in captures(store, day, now):
            name = f"{folder.parent.name}/{folder.name}"
            report = reports.load_snapshot(folder)
            at = report.published_at.astimezone(ET).replace(tzinfo=None)
            if at in have and not compare:
                continue
            try:
                fresh, unnamed = rows(report, games, teams, known, extension.END)
            except ReportError as problem:
                skipped[name] = str(problem)  # an older report stays; the caller checks its age
                continue
            if at in have:
                theirs = db.execute(
                    "SELECT game_id, team_id, report_player_name, person_id, current_status, "
                    "reason FROM r WHERE report_datetime = ? AND game_date = ?", [at, day],
                ).fetchall()  # fmt: skip
                ours = {(x[13], x[14], x[8], x[15], x[9], x[10]) for x in fresh}
                compared += len(theirs)
                differ += len(ours ^ set(theirs))
                examples += [(name, *map(str, x)) for x in sorted(ours ^ set(theirs), key=str)]
                continue
            closed = sorted(
                {
                    str(x[13])
                    for x in fresh
                    if x[13] in closes and report.available_at > closes[x[13]]
                }
            )
            if closed:
                late[name] = closed
                fresh = [x for x in fresh if x[13] not in closed]
            if fresh:
                db.executemany(f"INSERT INTO r VALUES ({','.join('?' * len(COLUMNS))})", fresh)
                have.add(at)
                added += len(fresh)
                missing |= set(unnamed)
                used.append({"folder": name, "pdf_sha256": report.pdf_sha256})  # fmt: skip
        latest = db.execute(
            "SELECT max(report_datetime) FROM r WHERE game_date = ?", [day]).fetchone()  # fmt: skip
        waiting = db.execute(
            "SELECT DISTINCT team FROM r WHERE game_date = ? AND game_id IS NOT NULL EXCEPT "
            "SELECT DISTINCT team FROM r WHERE game_date = ? AND coalesce(reason, '') <> ?",
            [day, day, NOT_SUBMITTED],
        ).fetchall()
        temporary = target.with_suffix(".new")
        db.execute(f"COPY r TO {extension._q(temporary)} (FORMAT parquet)")
        temporary.replace(target)
    stamp = latest[0].replace(tzinfo=ET) if latest and latest[0] else None
    result = {
        "now": now.isoformat(), "latest_report": stamp.isoformat() if stamp else None,
        "captures": used, "captures_skipped": skipped, "too_late_for": late, "rows_added": added, "names_without_a_number": sorted(missing),
        "clock": "stored reports by retrieval time, the daily source file by printed time",
        "teams_not_submitted": sorted(t for (t,) in waiting),
    }  # fmt: skip
    if compare:
        result |= {"rows_compared": compared, "rows_different": differ, "examples": examples}
    record["files"][extension.COPIES["injury_report"]] = ps.sha256_file(target)
    record["reports"] = result
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return result
