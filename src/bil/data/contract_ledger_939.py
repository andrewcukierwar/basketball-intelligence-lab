"""Contract spells and G League marks: who is on a two-way or 10-day contract, and when (#939).

    python -m bil.data.contract_ledger_939 MOVEMENT.json REPORTS.parquet OUT

``MOVEMENT.json`` is the league's transaction list (July 2015 on), ``REPORTS.parquet`` the players of
``injury-unified-v1``. ``OUT/spells.parquet`` has one row per contract spell, ``OUT/marks.parquet`` one per
player and game whose last report of the day puts him in the G League.

**Clock.** The list has days without hours, so a spell counts from the day after ``first``. It is one
snapshot, so corrections by the league cannot be told from what was known on the day. A two-way contract
is taken to end on June 30, although some run for two seasons.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps

VERSION = "contract-ledger-939-v2"
TEN_DAYS = timedelta(days=9)  # the first day counts
CLAIM = timedelta(days=7)  # a claim this soon after a waiver takes over the waived contract
#: On one day a player leaves before he arrives, and a new contract comes before its conversion.
#: A team that adds and waives him on one day waives him last: none of those 41 played for it after.
ORDER = {"Waive": 0, "Trade": 1, "AwardOnWaivers": 2, "Signing": 3, "ContractConverted": 4}
MARKS = {"two_way": "%two%way%", "assignment": "%assign%"}


@dataclass(frozen=True)
class Spell:
    player_id: int
    team_id: int
    kind: str  # two_way, ten_day or standard
    first: date
    last: date | None = None  # None: still open
    ended: str = "open"


def kind_of(text: str) -> str | None:
    """The contract that a signing or conversion names. None: an extension, which changes nothing."""
    said = text.lower()
    if "extension" in said:
        return None
    if "two-way contract" in said:
        return "two_way"
    return "ten_day" if "10-day contract" in said else "standard"


def season_end(day: date) -> date:
    return date(day.year + (day.month > 6), 6, 30)


def close(s: Spell, day: date, how: str) -> Spell:
    """End a spell on ``day``, or earlier if its contract had run out by then."""
    limit, why = {
        "ten_day": (s.first + TEN_DAYS, "ten days"),
        "two_way": (season_end(s.first), "season"),
    }.get(s.kind, (date.max, ""))
    return replace(s, last=limit, ended=why) if limit < day else replace(s, last=day, ended=how)


def spells(rows: Iterable[dict[str, Any]], today: date) -> tuple[list[Spell], Counter[str]]:
    """Every player's contract spells, in order, and how many rows did not fit."""
    odd: Counter[str] = Counter()
    found = []
    named = [r for r in rows if r["PLAYER_ID"]]  # picks and cash have none
    added = {
        (r["PLAYER_ID"], r["TRANSACTION_DATE"], r["TEAM_ID"])
        for r in named if r["Transaction_Type"] != "Waive"
    }  # fmt: skip
    for n, r in enumerate(named):
        day = date.fromisoformat(r["TRANSACTION_DATE"][:10])
        at = ORDER[r["Transaction_Type"]]
        if at == 0 and (r["PLAYER_ID"], r["TRANSACTION_DATE"], r["TEAM_ID"]) in added:
            at = len(ORDER)
        found.append((int(r["PLAYER_ID"]), day, at, -n, r))
    out: list[Spell] = []
    now: Spell | None = None
    for player, day, _, _, r in sorted(found, key=lambda f: f[:4]):
        what, team = r["Transaction_Type"], int(r["TEAM_ID"])
        if now and now.player_id != player:
            out.append(close(now, today, "open"))
            now = None
        if what == "Waive":
            if now and now.team_id == team:
                out.append(close(now, day, "waived"))
                now = None
            else:  # training-camp signings are not in the list, their waivers are
                odd["waived by a team without a spell"] += 1
                if now:  # so he had left the other team some time before
                    out.append(close(now, day, "unknown"))
                    now = None
            continue
        if what in ("Signing", "ContractConverted"):
            kind = kind_of(r["TRANSACTION_DESCRIPTION"])
            if kind is None:
                continue
        else:  # a claim or a trade takes the contract over as it is
            held = now
            if held is None and out and out[-1].player_id == player and out[-1].ended == "waived":
                gone = out[-1].last
                held = (
                    out[-1] if what == "AwardOnWaivers" and gone and day - gone <= CLAIM else None
                )
            kind = held.kind if held and close(held, day, "").ended == "" else "standard"
        if now:
            out.append(close(now, day, {"Trade": "traded", "ContractConverted": "converted"}.get(what, "new contract")))  # noqa: E501  # fmt: skip
        now = Spell(player, team, kind, day)
    if now:
        out.append(close(now, today, "open"))
    return [replace(s, last=None) if s.ended == "open" else s for s in out], odd


def marks(reports: Path) -> pa.Table:
    """The G League mark in the newest report on each player and game. No other reason is kept."""
    with duckdb.connect() as db:
        found = db.execute(
            "SELECT * FROM (SELECT season_end, game_id, game_date, team_id, player_id, "
            "arg_max(CASE WHEN reason ILIKE ? THEN 'two_way' WHEN reason ILIKE ? THEN 'assignment' "
            "WHEN reason ILIKE 'G League Team%' THEN 'g_league' ELSE '' END, published_at) AS mark, "
            "arg_max(status, published_at) AS status, max(published_at) AS published_at "
            "FROM read_parquet(?) WHERE player_id IS NOT NULL AND game_id IS NOT NULL "
            "AND CAST(timezone('America/New_York', published_at) AS DATE) <= game_date "
            "GROUP BY 1, 2, 3, 4, 5) WHERE mark <> '' ORDER BY 2, 4, 5",
            [*MARKS.values(), str(reports)],
        )
        names = [c[0] for c in found.description or []]
        return pa.Table.from_pylist([dict(zip(names, r, strict=True)) for r in found.fetchall()])


def agreement(ledger: Sequence[Spell], seen: Sequence[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """How often the ledger agrees with the player-games that the reports call two-way."""
    by: dict[int, list[Spell]] = {}
    for s in ledger:
        by.setdefault(s.player_id, []).append(s)
    out: dict[str, dict[str, int]] = {}
    for r in seen:
        if r["mark"] != "two_way":
            continue
        open_now = [s for s in by.get(r["player_id"], []) if s.first < r["game_date"] and (s.last is None or r["game_date"] <= s.last)]  # noqa: E501  # fmt: skip
        teams = [s for s in open_now if s.team_id == r["team_id"]]
        said = (
            "two_way" if any(s.kind == "two_way" for s in teams)
            else f"other contract: {teams[-1].kind}" if teams
            else "another team" if open_now else "no contract"
        )  # fmt: skip
        count = out.setdefault(str(r["season_end"]), {})
        count[said] = count.get(said, 0) + 1
    return out


def build(movement: Path, reports: Path, out: Path) -> dict[str, Any]:
    rows = json.loads(movement.read_text())["NBA_Player_Movement"]["rows"]
    today = max(date.fromisoformat(r["TRANSACTION_DATE"][:10]) for r in rows)
    ledger, odd = spells(rows, today)
    table = marks(reports)
    out.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([vars(s) for s in ledger]), out / "spells.parquet")
    pq.write_table(table, out / "marks.parquet")
    manifest = {
        "version": VERSION, "through": today.isoformat(), "built_at": ps.utc_now(),
        "inputs": {p.name: ps.sha256_file(p) for p in (movement, reports)},
        "outputs": {n: ps.sha256_file(out / n) for n in ("spells.parquet", "marks.parquet")},
        "spells": dict(Counter(s.kind for s in ledger)), "ended": dict(Counter(s.ended for s in ledger)),
        "did_not_fit": dict(odd), "marks": table.num_rows,
        "two_way_reports_against_ledger": agreement(ledger, table.to_pylist()),
    }  # fmt: skip
    ps.write_json(out / "manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("movement", "reports", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(json.dumps(build(a.movement, a.reports, a.out), indent=1))


if __name__ == "__main__":
    main()
