"""What the live jobs had saved by T-30 and by tip, for each team-game (#1002).

Reads the saved injury reports and signed tip-off receipts of this Mac. Prints counts only.
Run: ``python scripts/m15_news_coverage.py 2026-12-26 2026-12-27``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from bil.data.injury_history import parse_report_pdf
from bil.data.injury_unified import folded
from bil.data.player_news import Bulletin, Entry, Known, changes, known
from bil.evaluation.apex_admission import pinned_schedule

HOME = Path.home() / "Library/Application Support/Basketball Intelligence Lab"
PIN = Path("data/processed/2026-27/schedule-denominator-v1/2026-12-14")
RECEIPTS = Path("/Volumes/Mini SSD/bil-live-865/tipoff")
ROSTERS = Path("data/raw/player-identity-2026-11-29/sportsdataverse-rosters")
TEAMS = Path("data/processed/injury-unified-v1/submissions.parquet")


def saved_reports(day: date) -> list[tuple[Path, datetime, datetime]]:
    """Each saved report with its printed slot and the moment it was saved."""
    out = []
    for folder in sorted((HOME / "injury-quarters/reports" / str(day)).glob("[0-9]*")):
        said = json.loads((folder / "receipt.json").read_text())
        out.append((folder / "report.pdf", said["published_at"], said["retrieved_at"]))
    for folder in sorted((HOME / "availability-55/snapshots" / str(day)).glob("[0-9]*")):
        said = json.loads((folder / "manifest.json").read_text())
        out.append((folder / "report.pdf", said["publication_clock"], said["available_at"]))
    return [(p, datetime.fromisoformat(a), datetime.fromisoformat(b)) for p, a, b in out]


def parse(job: tuple[Path, datetime, datetime]) -> tuple[Any, datetime, datetime, str]:
    file, published, captured = job
    raw = file.read_bytes()
    return parse_report_pdf(raw, published), published, captured, hashlib.sha256(raw).hexdigest()


def names() -> tuple[dict[str, int], dict[str, set[int]]]:
    with duckdb.connect() as db:
        teams = dict(
            db.execute(
                "SELECT DISTINCT team_name, team_id FROM read_parquet(?) WHERE season_end = 2026 "
                "AND team_id IS NOT NULL",
                [str(TEAMS)],
            ).fetchall()
        )
        rows = db.execute(
            "SELECT DISTINCT player, player_id::BIGINT FROM read_parquet(?, union_by_name = true)",
            [[str(ROSTERS / f"rosters_{y}.parquet") for y in (2026, 2027)]],
        ).fetchall()
    players: defaultdict[str, set[int]] = defaultdict(set)
    for name, player in rows:
        players[folded(name)].add(int(player))
    return {str(k): int(v) for k, v in teams.items()}, players


def main() -> None:
    days = [date.fromisoformat(d) for d in sys.argv[1:]]
    games = pinned_schedule(PIN, set(days))
    teams, players = names()
    by_side = {(g.day, int(t)): g for g in games.values() for t in (g.home, g.away)}
    news: list[Bulletin] = []
    with ProcessPoolExecutor(6) as pool:
        jobs = [j for d in days for j in saved_reports(d)]
        for report, published, captured, digest in pool.map(parse, jobs):
            for sub in report.submissions:
                game = by_side.get((sub.game_date, teams.get(sub.team, 0)))
                if game is None or sub.status not in ("reported", "not_submitted"):
                    continue
                entries = []
                for p in sub.players:
                    ids = players.get(folded(p.name), set())
                    one = next(iter(ids)) if len(ids) == 1 else None
                    entries.append(Entry(p.name, one, p.status.lower(), p.reason))
                state = (
                    "pending" if sub.status == "not_submitted" else "listed" if entries else "empty"
                )
                news.append(
                    Bulletin(game.game_id, teams[sub.team], "status", state, "NBA injury report",
                             "official", published, captured, tuple(entries), digest)
                )  # fmt: skip
    for file in (f for d in days for f in (RECEIPTS / str(d)).glob("*.json")):
        said = json.loads(file.read_text())
        at = datetime.fromisoformat(said["lineups"]["observed_utc"])
        for team, five in said["fives"].items():
            lists = {"fives": five}
            # Receipts before #987 did not carry the list. An empty one is left out too: the live job
            # writes it both for nobody and for a list that it did not get.
            if said.get("inactive", {}).get(team):
                lists["inactive"] = said["inactive"][team]
            for kind, ids in lists.items():
                news.append(
                    Bulletin(said["game_id"], int(team), kind, "listed" if ids else "empty",  # type: ignore[arg-type]
                             said["lineups"]["source"], "official", None, at,
                             tuple(Entry(str(p), p) for p in ids), said["lineups"]["sha256"])
                )  # fmt: skip
    seen: dict[str, Counter[str]] = defaultdict(Counter)
    moved: Counter[str] = Counter()
    unresolved: set[str] = set()
    index: defaultdict[tuple[str, int], list[Bulletin]] = defaultdict(list)
    for b in news:
        index[b.game_id, b.team_id].append(b)
    for (_, team), g in by_side.items():
        mine = index[g.game_id, team]
        at: dict[str, Known] = {}  # type: ignore[no-redef]
        for label, cutoff in (("t30", g.tip - timedelta(minutes=30)), ("tip", g.tip)):
            for kind in ("status", "fives", "inactive"):
                found = known(mine, g.game_id, team, kind, cutoff)  # type: ignore[arg-type]
                seen[f"{kind} by {label}"][found.state] += 1
                unresolved |= set(found.unresolved)
                at[f"{kind} {label}"] = found  # type: ignore[index]
        reports = at["status t30"], at["status tip"]  # type: ignore[index]
        if all(r.state in ("listed", "empty") for r in reports):
            for old, new in changes(*reports).values():
                moved[f"{old} -> {new}"] += 1
        out = {e.player_id for e in at["inactive tip"].entries}  # type: ignore[index]
        final = {e.player_id: e.value for e in at["status t30"].entries}  # type: ignore[index]
        for p in out:
            moved[f"officially inactive, report at T-30 said {final.get(p, 'nothing')}"] += 1
    print(json.dumps({"days": sys.argv[1:], "games": len(games), "reports": len(jobs),
                      "states": seen, "changes": moved, "unresolved_names": sorted(unresolved)},
                     indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
