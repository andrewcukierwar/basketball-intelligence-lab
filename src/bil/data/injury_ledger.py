"""Build and audit the pinned historical injury-report ledger from a #669 backfill store.

Inputs are the content-addressed store written by :mod:`bil.data.injury_backfill`
(``receipts.jsonl`` + ``objects/``), the pinned SportsDataverse NBA schedule, ESPN schedule and
crosswalk files, SDV season rosters, box-score appearance logs and the dated roster-event ledger.

Clock contract (Original, #669):

* ``publication_et`` is the clock printed on the PDF. It is the earliest time the report could
  have been known. Historical files carry no observed capture clock, so the availability basis
  is ``printed_publication_clock``, unlike #55's ``capture_bound`` snapshots.
* Each game carries the tip time the report itself printed (``printed_tip_et``) and the ESPN
  scheduled tip (``espn_tip_utc``) as a cross-check. ``published_before_tip`` compares the
  publication clock with the printed tip. Consumers pick the latest report with
  ``publication_et`` at or before their own forecast origin; nothing here looks at outcomes.

Identity contract (Inferred): report names are resolved to NBA player IDs within the reported
team's season pool. Pools use season rosters and appearance logs collected after the fact.
They are an identity crosswalk, not availability evidence: being on a pool never implies a
player was available, and players absent from a report stay unknown.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb

from bil.data.availability_report import classify_injury_reason
from bil.data.injury_backfill import EASTERN, parse_report_url, read_receipts, season_of
from bil.data.injury_history import parse_report_pdf
from bil.data.pragmatic_roster import alias_map, resolve_report_name
from bil.models.availability_minutes import _report_player_key

LEDGER_VERSION = "injury-ledger-v1"
NBA_TEAM_MIN, NBA_TEAM_MAX = 1610612737, 1610612766
JOIN_TARGET = 0.95


def season_end_year(season: str) -> int:
    return int(season[:4]) + 1


# --- Report parsing ------------------------------------------------------------------------

CATEGORY_PREFIX = re.compile(r"^\s*injury\s*/\s*illness\s*-\s*", re.I)


def reason_severity(reason: str) -> str:
    """#489 tier of a printed reason, classified on its detail, not its category.

    Every medical reason starts with the category "Injury/Illness - ", whose word "Illness"
    would otherwise put every sprain in the ``illness`` tier.
    """
    return classify_injury_reason(CATEGORY_PREFIX.sub("", reason))


def stored_reports(store: Path) -> list[dict[str, Any]]:
    """Latest ``stored`` receipt per URL, verified against its object's SHA-256."""
    latest: dict[str, dict[str, Any]] = {}
    for receipt in read_receipts(store):
        if receipt.get("outcome") == "stored":
            latest[receipt["url"]] = receipt
    return [latest[url] for url in sorted(latest)]


def _parse_one(args: tuple[str, str, str]) -> dict[str, Any]:
    store, url, relpath = args
    payload = (Path(store) / relpath).read_bytes()
    digest = sha256(payload).hexdigest()
    slot = parse_report_url(url)
    result: dict[str, Any] = {"url": url, "sha256": digest}
    try:
        report = parse_report_pdf(payload, slot)
    except Exception as error:  # noqa: BLE001 - every failure is reported, none dropped
        result.update(parse_status="malformed", error=f"{type(error).__name__}: {error}"[:300])
        return result
    published = report.printed_clock.replace(tzinfo=EASTERN)
    result.update(
        parse_status="parsed",
        publication_et=published.isoformat(),
        pages=report.pages,
        rotated_pages=report.rotated_pages,
        dates_out_of_order=report.dates_out_of_order,
        page_continuations=report.page_continuations,
        offset_reasons=report.offset_reasons,
        three_line_reasons=report.three_line_reasons,
        games=[
            {
                "game_date": game.game_date.isoformat(),
                "matchup": game.matchup,
                "printed_tip_et": (
                    datetime.combine(game.game_date, game.printed_time, EASTERN).isoformat()
                    if game.printed_time is not None
                    else None
                ),
                "teams_listed": len(game.teams),
            }
            for game in report.games
        ],
        submissions=[
            {
                "game_date": item.game_date.isoformat(),
                "matchup": item.matchup,
                "team_name": item.team,
                "status": item.status,
                "issues": list(item.issues),
                "players": [
                    {
                        "name": player.name,
                        "status": player.status,
                        "reason": player.reason,
                        "severity": reason_severity(player.reason),
                        "page": player.page,
                    }
                    for player in item.players
                ],
            }
            for item in report.submissions
        ],
    )
    return result


def parse_store(store: Path, workers: int = 8) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    receipts = stored_reports(store)
    jobs = [(str(store), item["url"], item["object_relpath"]) for item in receipts]
    with ProcessPoolExecutor(max(workers, 1)) as pool:
        for receipt, parsed in zip(receipts, pool.map(_parse_one, jobs, chunksize=32), strict=True):
            if parsed["sha256"] != receipt["sha256"]:
                raise ValueError(f"stored object differs from its receipt: {receipt['url']}")
            yield receipt, parsed


# --- Reference data ------------------------------------------------------------------------


@dataclass(frozen=True)
class ScheduledGame:
    game_id: str
    season_type: str
    home_team_id: int
    away_team_id: int
    home_name: str
    away_name: str
    espn_tip_utc: datetime | None


def load_schedule(
    sdv_root: Path, end_years: Iterable[int]
) -> dict[tuple[str, str, str], ScheduledGame]:
    """Key games by (ET game date, away tricode, home tricode) from the pinned SDV files."""
    games: dict[tuple[str, str, str], ScheduledGame] = {}
    ambiguous: set[tuple[str, str, str]] = set()
    with duckdb.connect() as db:
        for year in sorted(set(end_years)):
            nba = sdv_root / f"nba_schedule_{year}.parquet"
            espn = sdv_root / "espn" / f"nba_schedule_{year}.parquet"
            xwalk = sdv_root / "crosswalk" / f"nba_schedule_crosswalk_{year}.parquet"
            if not nba.exists():
                continue
            tip_join = ""
            tip_col = "NULL::TIMESTAMPTZ"
            if espn.exists() and xwalk.exists():
                tip_join = f"""
                    LEFT JOIN (
                        SELECT nba_game_id, min(espn_game_id) AS espn_game_id
                        FROM read_parquet('{xwalk}')
                        WHERE nba_game_id IS NOT NULL AND match_confidence = 1
                        GROUP BY 1 HAVING count(DISTINCT espn_game_id) = 1
                    ) x ON g.game_id = x.nba_game_id
                    LEFT JOIN (
                        SELECT game_id::VARCHAR AS espn_id, min(game_date_time) AS tip
                        FROM read_parquet('{espn}')
                        WHERE status_type_name = 'STATUS_FINAL' GROUP BY 1
                    ) e ON e.espn_id = x.espn_game_id"""
                tip_col = "e.tip"
            rows = db.sql(
                f"""
                SELECT g.game_id, g.season_type, g.game_date, g.away_team_abbreviation,
                       g.home_team_abbreviation, g.home_team_id, g.away_team_id,
                       g.home_team_name, g.away_team_name, {tip_col} AS tip
                FROM read_parquet('{nba}') g {tip_join}
                WHERE g.season_type IN ('regular-season', 'play-in', 'playoffs', 'nba-cup')
                  AND g.home_team_id BETWEEN {NBA_TEAM_MIN} AND {NBA_TEAM_MAX}
                  AND g.away_team_id BETWEEN {NBA_TEAM_MIN} AND {NBA_TEAM_MAX}
                """
            ).fetchall()
            for game_id, kind, day, away, home, home_id, away_id, home_nm, away_nm, tip in rows:
                key = (str(day)[:10], str(away), str(home))
                if key in games and games[key].game_id != game_id:
                    ambiguous.add(key)
                games[key] = ScheduledGame(
                    str(game_id),
                    str(kind),
                    int(home_id),
                    int(away_id),
                    str(home_nm),
                    str(away_nm),
                    tip.astimezone(UTC) if tip is not None else None,
                )
    for key in ambiguous:
        games.pop(key, None)
    return games


SUFFIX_TOKENS = frozenset({"jr", "sr", "ii", "iii", "iv", "v"})


def fold_name_key(key: str) -> str:
    """Drop generational suffixes and periods/apostrophes from a report-name key."""
    last, _, first = key.partition(",")

    def clean(part: str) -> list[str]:
        return [t for t in re.sub(r"[.'’]", "", part).casefold().split() if t not in SUFFIX_TOKENS]

    return " ".join(clean(last)) + "," + " ".join(clean(first))


@dataclass
class PlayerPools:
    """Per (season end year, team) name-key → player IDs, plus a league-wide fallback."""

    team: dict[tuple[int, int], dict[str, set[int]]]
    league: dict[int, dict[str, set[int]]]

    def resolve(self, end_year: int, team_id: int, printed: str) -> tuple[int | None, str]:
        key = _report_player_key(printed)
        pool = self.team.get((end_year, team_id), {})
        hits = pool.get(key, set())
        if len(hits) == 1:
            return next(iter(hits)), "team"
        if len(hits) > 1:
            return None, "ambiguous_team"
        # Suffix and punctuation variants ("Butler III, Jimmy" vs "Butler, Jimmy",
        # "OG" vs "O.G."): accept only a unique within-team hit on the folded key.
        folded = fold_name_key(key)
        hits = {
            pid
            for candidate, ids in pool.items()
            if fold_name_key(candidate) == folded
            for pid in ids
        }
        if len(hits) == 1:
            return next(iter(hits)), "team_folded"
        if len(hits) > 1:
            return None, "ambiguous_team"
        hits = self.league.get(end_year, {}).get(key, set())
        if len(hits) == 1:
            return next(iter(hits)), "league"
        return None, "ambiguous_league" if hits else "unmatched"


def load_pools(
    roster_root: Path,
    box_logs: Mapping[int, Path],
    roster_events: Path | None,
    end_years: Iterable[int],
) -> PlayerPools:
    """Build identity pools. Display names come from every SDV season roster file."""
    years = sorted(set(end_years))
    aliases = alias_map()
    names: dict[int, set[str]] = defaultdict(set)
    seasons: dict[tuple[int, int], set[int]] = defaultdict(set)
    with duckdb.connect() as db:
        for path in sorted(roster_root.glob("rosters_*.parquet")):
            year = int(path.stem.split("_")[1])
            for team_id, player_id, display in db.sql(
                f"SELECT team_id, player_id, player FROM read_parquet('{path}') "
                "WHERE player_id IS NOT NULL AND team_id IS NOT NULL"
            ).fetchall():
                names[int(player_id)].add(str(display))
                seasons[year, int(team_id)].add(int(player_id))
        for year, path in box_logs.items():
            if not path.exists():
                continue
            for player_id, team_id in db.sql(
                f"SELECT DISTINCT player_id::BIGINT, team_id::BIGINT FROM read_parquet('{path}') "
                f"WHERE team_id::BIGINT BETWEEN {NBA_TEAM_MIN} AND {NBA_TEAM_MAX}"
            ).fetchall():
                seasons[year, int(team_id)].add(int(player_id))
        event_names: dict[int, set[str]] = defaultdict(set)
        if roster_events is not None and roster_events.exists():
            for player_id, team, effective, printed in db.sql(
                f"SELECT player_id, destination_team_id, effective_at, report_name "
                f"FROM read_parquet('{roster_events}') WHERE destination_team_id IS NOT NULL"
            ).fetchall():
                if printed:
                    event_names[int(player_id)].add(str(printed))
                when = effective.astimezone(EASTERN).date()
                year = when.year + 1 if when.month >= 8 else when.year
                try:
                    team_id = int(team)
                except (TypeError, ValueError):
                    continue
                if NBA_TEAM_MIN <= team_id <= NBA_TEAM_MAX:
                    seasons[year, team_id].add(int(player_id))

    def keys(player_id: int, team_id: int) -> set[str]:
        found = set()
        for display in names.get(player_id, ()):
            name = resolve_report_name(player_id, str(team_id), display, aliases)
            if name:
                found.add(_report_player_key(name))
        found.update(_report_player_key(name) for name in event_names.get(player_id, ()))
        return found

    team_pools: dict[tuple[int, int], dict[str, set[int]]] = {}
    league: dict[int, dict[str, set[int]]] = {}
    for year in years:
        league_pool: dict[str, set[int]] = defaultdict(set)
        for team_id in range(NBA_TEAM_MIN, NBA_TEAM_MAX + 1):
            pool: dict[str, set[int]] = defaultdict(set)
            members = seasons.get((year, team_id), set())
            # Adjacent seasons cover long-term injured players absent from the end-of-season
            # roster and players waived before it was published.
            members = (
                members
                | seasons.get((year - 1, team_id), set())
                | seasons.get((year + 1, team_id), set())
            )
            for player_id in members:
                for key in keys(player_id, team_id):
                    pool[key].add(player_id)
                    league_pool[key].add(player_id)
            team_pools[year, team_id] = dict(pool)
        league[year] = dict(league_pool)
    return PlayerPools(team_pools, league)


# --- Ledger --------------------------------------------------------------------------------


REPORT_COLUMNS = (
    "url",
    "season",
    "source",
    "sha256",
    "bytes",
    "url_slot_et",
    "publication_et",
    "publication_utc",
    "availability_basis",
    "manifest_match",
    "parse_status",
    "error",
    "pages",
    "rotated_pages",
    "dates_out_of_order",
    "page_continuations",
    "offset_reasons",
    "three_line_reasons",
)
GAME_COLUMNS = (
    "url",
    "publication_utc",
    "game_date",
    "matchup",
    "game_id",
    "season_type",
    "printed_tip_et",
    "espn_tip_utc",
    "minutes_before_printed_tip",
    "published_before_tip",
    "teams_listed",
    "join_status",
)
SUBMISSION_COLUMNS = (
    "url",
    "publication_utc",
    "game_date",
    "matchup",
    "game_id",
    "team_name",
    "team_id",
    "status",
    "issues",
    "team_status",
)
PLAYER_COLUMNS = (
    "url",
    "publication_utc",
    "game_date",
    "game_id",
    "team_id",
    "printed_name",
    "player_id",
    "match_scope",
    "status",
    "reason",
    "severity",
    "page",
    "submission_status",
)


def _flag(value: bool | None) -> str | None:
    return None if value is None else ("true" if value else "false")


def _team_id(game: ScheduledGame, printed: str) -> tuple[int | None, str]:
    folded = printed.casefold()
    if folded == game.away_name.casefold():
        return game.away_team_id, "name"
    if folded == game.home_name.casefold():
        return game.home_team_id, "name"
    return None, "team_name_mismatch"


def build_ledger(
    store: Path,
    output: Path,
    schedule: Mapping[tuple[str, str, str], ScheduledGame],
    pools: PlayerPools,
    *,
    workers: int = 8,
) -> dict[str, Any]:
    if output.exists() and any(output.iterdir()):
        raise ValueError("ledger output directory must be new and empty")
    if not stored_reports(store):
        raise ValueError(f"no stored reports in {store}; nothing to build")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        tmp = Path(scratch)
        handles = {
            name: (tmp / f"{name}.csv").open("w", newline="", encoding="utf-8")
            for name in ("reports", "games", "submissions", "players")
        }
        writers = {
            "reports": csv.DictWriter(handles["reports"], REPORT_COLUMNS),
            "games": csv.DictWriter(handles["games"], GAME_COLUMNS),
            "submissions": csv.DictWriter(handles["submissions"], SUBMISSION_COLUMNS),
            "players": csv.DictWriter(handles["players"], PLAYER_COLUMNS),
        }
        for writer in writers.values():
            writer.writeheader()
        for receipt, parsed in parse_store(store, workers):
            url = receipt["url"]
            season = receipt.get("season") or season_of(parse_report_url(url).date())
            published_utc = (
                datetime.fromisoformat(parsed["publication_et"]).astimezone(UTC).isoformat()
                if parsed["parse_status"] == "parsed"
                else None
            )
            writers["reports"].writerow(
                {
                    "url": url,
                    "season": season,
                    "source": receipt.get("source", "official"),
                    "sha256": receipt["sha256"],
                    "bytes": receipt.get("bytes"),
                    "url_slot_et": parse_report_url(url).isoformat(),
                    "publication_et": parsed.get("publication_et"),
                    "publication_utc": published_utc,
                    "availability_basis": "printed_publication_clock",
                    "manifest_match": _flag(receipt.get("manifest_match")),
                    "parse_status": parsed["parse_status"],
                    "error": parsed.get("error"),
                    "pages": parsed.get("pages"),
                    "rotated_pages": parsed.get("rotated_pages"),
                    "dates_out_of_order": _flag(parsed.get("dates_out_of_order")),
                    "page_continuations": parsed.get("page_continuations"),
                    "offset_reasons": parsed.get("offset_reasons"),
                    "three_line_reasons": parsed.get("three_line_reasons"),
                }
            )
            if parsed["parse_status"] != "parsed":
                continue
            published = datetime.fromisoformat(parsed["publication_et"])
            game_ids: dict[tuple[str, str], ScheduledGame | None] = {}
            for game in parsed["games"]:
                away, home = game["matchup"].split("@")
                scheduled = schedule.get((game["game_date"], away, home))
                game_ids[game["game_date"], game["matchup"]] = scheduled
                tip = (
                    datetime.fromisoformat(game["printed_tip_et"])
                    if game["printed_tip_et"]
                    else None
                )
                writers["games"].writerow(
                    {
                        "url": url,
                        "publication_utc": published_utc,
                        "game_date": game["game_date"],
                        "matchup": game["matchup"],
                        "game_id": scheduled.game_id if scheduled else None,
                        "season_type": scheduled.season_type if scheduled else None,
                        "printed_tip_et": game["printed_tip_et"],
                        "espn_tip_utc": (
                            scheduled.espn_tip_utc.isoformat()
                            if scheduled and scheduled.espn_tip_utc
                            else None
                        ),
                        "minutes_before_printed_tip": (
                            round((tip - published).total_seconds() / 60, 1) if tip else None
                        ),
                        "published_before_tip": _flag(published < tip) if tip else None,
                        "teams_listed": game["teams_listed"],
                        "join_status": "matched" if scheduled else "unscheduled",
                    }
                )
            end_year = season_end_year(season)
            for item in parsed["submissions"]:
                scheduled = game_ids.get((item["game_date"], item["matchup"]))
                team_id, team_status = (
                    _team_id(scheduled, item["team_name"]) if scheduled else (None, "unscheduled")
                )
                writers["submissions"].writerow(
                    {
                        "url": url,
                        "publication_utc": published_utc,
                        "game_date": item["game_date"],
                        "matchup": item["matchup"],
                        "game_id": scheduled.game_id if scheduled else None,
                        "team_name": item["team_name"],
                        "team_id": team_id,
                        "status": item["status"],
                        "issues": ";".join(item["issues"]),
                        "team_status": team_status,
                    }
                )
                for player in item["players"]:
                    player_id, scope = (
                        pools.resolve(end_year, team_id, player["name"])
                        if team_id is not None
                        else (None, "no_team")
                    )
                    writers["players"].writerow(
                        {
                            "url": url,
                            "publication_utc": published_utc,
                            "game_date": item["game_date"],
                            "game_id": scheduled.game_id if scheduled else None,
                            "team_id": team_id,
                            "printed_name": player["name"],
                            "player_id": player_id,
                            "match_scope": scope,
                            "status": player["status"],
                            "reason": player["reason"],
                            "severity": player["severity"],
                            "page": player["page"],
                            "submission_status": item["status"],
                        }
                    )
        for handle in handles.values():
            handle.close()
        digests = {}
        with duckdb.connect() as db:
            for name in writers:
                target = output / f"{name}.parquet"
                db.sql(
                    f"COPY (SELECT * FROM read_csv('{tmp / f'{name}.csv'}', header=true, "
                    f"all_varchar=true) ORDER BY ALL) TO '{target}' (FORMAT parquet)"
                )
                digests[f"{name}.parquet"] = sha256(target.read_bytes()).hexdigest()
    manifest = {
        "version": LEDGER_VERSION,
        "built_utc": datetime.now(UTC).isoformat(),
        "store": str(store),
        "receipts_sha256": sha256((store / "receipts.jsonl").read_bytes()).hexdigest(),
        "outputs": digests,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


# --- Audit ---------------------------------------------------------------------------------


def audit_ledger(
    ledger: Path, schedule_dates: Mapping[str, set[str]] | None = None
) -> dict[str, Any]:
    """Coverage, join and malformed-report audit. ``schedule_dates`` maps season → game dates."""
    q = {
        name: str(ledger / f"{name}.parquet")
        for name in ("reports", "games", "submissions", "players")
    }
    with duckdb.connect() as db:
        reports = db.sql(
            f"SELECT season, parse_status, count(*) FROM '{q['reports']}' GROUP BY ALL ORDER BY ALL"
        ).fetchall()
        malformed = db.sql(
            f"SELECT url, error FROM '{q['reports']}' WHERE parse_status <> 'parsed' ORDER BY url"
        ).fetchall()
        mismatch = db.sql(
            f"SELECT count(*) FROM '{q['reports']}' WHERE manifest_match = 'false'"
        ).fetchall()[0]
        dates = db.sql(
            f"""SELECT r.season, count(DISTINCT g.game_date) FROM '{q["games"]}' g
                JOIN '{q["reports"]}' r USING (url)
                WHERE g.published_before_tip = 'true' AND g.join_status = 'matched'
                GROUP BY 1 ORDER BY 1"""
        ).fetchall()
        game_cov = db.sql(
            f"""SELECT r.season, count(DISTINCT g.game_id),
                       count(DISTINCT g.game_id) FILTER (WHERE g.published_before_tip = 'true')
                FROM '{q["games"]}' g JOIN '{q["reports"]}' r USING (url)
                WHERE g.join_status = 'matched' GROUP BY 1 ORDER BY 1"""
        ).fetchall()
        unscheduled = db.sql(
            f"""SELECT count(DISTINCT (game_date, matchup)) FROM '{q["games"]}'
                WHERE join_status <> 'matched'"""
        ).fetchall()[0]
        tip_check = db.sql(
            f"""SELECT count(*), count(*) FILTER (WHERE abs(epoch(printed_tip_et::TIMESTAMPTZ)
                    - epoch(espn_tip_utc::TIMESTAMPTZ)) > 1800)
                FROM (SELECT DISTINCT game_id, printed_tip_et, espn_tip_utc FROM '{q["games"]}'
                      WHERE espn_tip_utc IS NOT NULL AND printed_tip_et IS NOT NULL)"""
        ).fetchall()[0]
        joins = db.sql(
            f"""SELECT r.season, count(*), count(p.player_id),
                       count(*) FILTER (WHERE p.match_scope = 'league'),
                       count(DISTINCT p.printed_name || '|' || coalesce(p.team_id, ''))
                         FILTER (WHERE p.player_id IS NULL)
                FROM '{q["players"]}' p JOIN '{q["reports"]}' r USING (url)
                GROUP BY 1 ORDER BY 1"""
        ).fetchall()
        unmatched = db.sql(
            f"""SELECT printed_name, team_id, match_scope, count(*) AS n FROM '{q["players"]}'
                WHERE player_id IS NULL GROUP BY ALL ORDER BY n DESC LIMIT 40"""
        ).fetchall()
        submissions = db.sql(
            f"""SELECT status, team_status, count(*) FROM '{q["submissions"]}'
                GROUP BY ALL ORDER BY ALL"""
        ).fetchall()
        single = db.sql(
            f"SELECT count(*) FROM '{q['games']}' WHERE teams_listed::INT = 1"
        ).fetchall()[0]
    by_season: dict[str, dict[str, Any]] = defaultdict(dict)
    for season, status, n in reports:
        by_season[season][f"reports_{status}"] = n
    for season, n in dates:
        by_season[season]["game_dates_with_pretip_report"] = n
        if schedule_dates and season in schedule_dates:
            by_season[season]["scheduled_game_dates"] = len(schedule_dates[season])
            by_season[season]["game_date_coverage"] = round(n / len(schedule_dates[season]), 4)
    for season, games, pretip in game_cov:
        by_season[season]["games_listed"] = games
        by_season[season]["games_with_pretip_report"] = pretip
    for season, rows, matched, league, distinct_unmatched in joins:
        by_season[season].update(
            player_rows=rows,
            player_rows_joined=matched,
            player_join_rate=round(matched / rows, 5) if rows else None,
            player_rows_league_scope=league,
            distinct_unmatched_names=distinct_unmatched,
            meets_join_target=bool(rows) and matched / rows >= JOIN_TARGET,
        )
    return {
        "by_season": dict(sorted(by_season.items())),
        "malformed_reports": [{"url": url, "error": error} for url, error in malformed],
        "manifest_sha_mismatches": mismatch[0] if mismatch else 0,
        "unscheduled_report_games": unscheduled[0] if unscheduled else 0,
        "single_team_game_rows": single[0] if single else 0,
        "printed_vs_espn_tip": {
            "games_compared": tip_check[0] if tip_check else 0,
            "over_30_min_apart": tip_check[1] if tip_check else 0,
        },
        "submission_status": [list(row) for row in submissions],
        "top_unmatched_names": [list(row) for row in unmatched],
    }


def schedule_game_dates(
    sdv_root: Path, end_years: Iterable[int], kinds: Sequence[str]
) -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    with duckdb.connect() as db:
        for year in sorted(set(end_years)):
            path = sdv_root / f"nba_schedule_{year}.parquet"
            if not path.exists():
                continue
            kinds_sql = ", ".join(f"'{kind}'" for kind in kinds)
            for (day,) in db.sql(
                f"SELECT DISTINCT game_date FROM read_parquet('{path}') "
                f"WHERE season_type IN ({kinds_sql})"
            ).fetchall():
                out[f"{year - 1}-{year % 100:02d}"].add(str(day)[:10])
    return dict(out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("store", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--sdv", type=Path, default=Path("data/raw/m12-sdv"))
    build.add_argument(
        "--rosters",
        type=Path,
        default=Path("data/raw/player-identity-2026-11-29/sportsdataverse-rosters"),
    )
    build.add_argument(
        "--box-log",
        action="append",
        default=[],
        metavar="END_YEAR=PATH",
        help="player_game_logs.parquet per season end year (repeatable)",
    )
    build.add_argument(
        "--roster-events",
        type=Path,
        default=Path("data/processed/roster-events-v2-2026-11-29/roster_events.parquet"),
    )
    build.add_argument("--workers", type=int, default=8)
    audit = commands.add_parser("audit")
    audit.add_argument("ledger", type=Path)
    audit.add_argument("--sdv", type=Path, default=Path("data/raw/m12-sdv"))
    dates = commands.add_parser("schedule-dates", help="write game dates for slot planning")
    dates.add_argument("output", type=Path)
    dates.add_argument("--sdv", type=Path, default=Path("data/raw/m12-sdv"))
    dates.add_argument("--end-year", type=int, action="append", required=True)
    dates.add_argument("--kind", action="append", required=True)
    dates.add_argument("--from", dest="start", type=date.fromisoformat)
    dates.add_argument("--through", dest="end", type=date.fromisoformat)
    args = parser.parse_args(argv)
    if args.command == "build":
        seasons = {item["season"] for item in stored_reports(args.store) if item.get("season")}
        end_years = {season_end_year(season) for season in seasons}
        box_logs = {}
        for item in args.box_log:
            year, _, path = item.partition("=")
            box_logs[int(year)] = Path(path)
        schedule = load_schedule(args.sdv, end_years)
        pools = load_pools(args.rosters, box_logs, args.roster_events, end_years)
        manifest = build_ledger(args.store, args.output, schedule, pools, workers=args.workers)
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0
    if args.command == "audit":
        with duckdb.connect() as db:
            ledger_seasons = [
                str(row[0])
                for row in db.sql(
                    f"SELECT DISTINCT season FROM '{args.ledger / 'reports.parquet'}'"
                ).fetchall()
            ]
        dates_by_season = schedule_game_dates(
            args.sdv,
            [season_end_year(s) for s in ledger_seasons],
            ("regular-season", "play-in", "playoffs", "nba-cup"),
        )
        result = audit_ledger(args.ledger, dates_by_season)
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        return 0
    days = schedule_game_dates(args.sdv, args.end_year, args.kind)
    selected = sorted(
        day
        for values in days.values()
        for day in values
        if (args.start is None or day >= args.start.isoformat())
        and (args.end is None or day <= args.end.isoformat())
    )
    args.output.write_text("".join(f"{day}\n" for day in selected), encoding="utf-8")
    print(json.dumps({"dates": len(selected)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
