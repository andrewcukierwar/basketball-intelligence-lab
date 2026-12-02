"""ADR-0051 pragmatic contemporaneous roster, alias ledger, and movement intake (#282 -> #170).

Implements the ADR-0051 availability/roster contract:
1. Applies the maintainer-approved 5-player spelling/alias ledger (PR #286 / ADR-0051) keyed
   strictly by ``(player_id, team_id)`` so DAL, LAC, ORL, POR, and SAS achieve full 30-team
   structural completeness without generic fuzzy matching.
2. Builds dated ``RosterSnapshot`` objects from pinned Bill Mill daily ``CommonTeamRoster``
   objects or SportsDataverse ``nba_stats_rosters`` captures.
3. Ingests timestamped ``NBA_Player_Movement.json`` snapshots from the Mac mini local capture
   store (``bil.data.local_capture``), applying confirmed pre-tip movements strictly with
   ``available_at <= origin`` and ``effective_at <= origin``.
4. Never marks an entire team ``unknown`` because of a rare unmatched or ambiguous same-day
   movement; instead records ``unmatched_movements`` explicitly so downstream consumers (#170,
   #240) can audit exact coverage and unmatched rates without temporal leakage.
"""

from __future__ import annotations

import gzip
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from bil.data.bill_mill_roster import MAX_TEAM_MEMBERS, REQUIRED_FIELDS, TEAM_IDS
from bil.data.local_capture import NBA_PLAYER_MOVEMENT_URL, object_path
from bil.data.player_identity import report_name
from bil.data.roster_census import MIN_TEAM_MEMBERS
from bil.models.availability_minutes import Member, RosterAt, RosterEvent, RosterSnapshot

VERSION = "pragmatic-roster-adr-0051-v1"
EASTERN = ZoneInfo("America/New_York")
ADR_0051_APPROVED_AT = datetime(2026, 12, 1, 21, 0, tzinfo=UTC)
MOVEMENT_DEPARTURES = frozenset({"waive", "waiver", "waived", "release", "released"})
MOVEMENT_ARRIVALS = frozenset({"signing", "trade", "awardonwaivers"})
MOVEMENT_NOOP = frozenset({"contractconverted"})


@dataclass(frozen=True)
class ApprovedAlias:
    player_id: int
    team_id: str
    native_display: str
    report_name: str
    approved_at: datetime
    adr: str = "ADR-0051"


# Approved under ADR-0051 (from PR #286 review-only alias evidence ledger, SHA-256 b5a3970d...).
APPROVED_ALIASES_ADR51: tuple[ApprovedAlias, ...] = (
    ApprovedAlias(
        player_id=1643547,
        team_id="1610612742",
        native_display="Sergio de Larrea",
        report_name="de Larrea, Sergio",
        approved_at=ADR_0051_APPROVED_AT,
    ),
    ApprovedAlias(
        player_id=1642949,
        team_id="1610612746",
        native_display="Yanic Konan Niederhäuser",
        report_name="Niederhauser, Yanic Konan",
        approved_at=ADR_0051_APPROVED_AT,
    ),
    ApprovedAlias(
        player_id=1642357,
        team_id="1610612759",
        native_display="David Jones Garcia",
        report_name="Jones Garcia, David",
        approved_at=ADR_0051_APPROVED_AT,
    ),
    ApprovedAlias(
        player_id=1642905,
        team_id="1610612757",
        native_display="Yang Hansen",
        report_name="Yang, Hansen",
        approved_at=ADR_0051_APPROVED_AT,
    ),
    ApprovedAlias(
        player_id=1641783,
        team_id="1610612753",
        native_display="Tristan da Silva",
        report_name="da Silva, Tristan",
        approved_at=ADR_0051_APPROVED_AT,
    ),
)


def alias_map(
    aliases: Sequence[ApprovedAlias] = APPROVED_ALIASES_ADR51,
) -> dict[tuple[int, str], ApprovedAlias]:
    return {(a.player_id, a.team_id): a for a in aliases}


def resolve_report_name(
    player_id: int,
    team_id: str,
    native_display: str,
    aliases: Mapping[tuple[int, str], ApprovedAlias] | None = None,
) -> str | None:
    """Resolve an NBA player's injury-report name using approved aliases first, then strict rules."""
    lookup = aliases if aliases is not None else alias_map()
    hit = lookup.get((player_id, team_id))
    if hit is not None:
        return hit.report_name
    return report_name(native_display)


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("clocks must include a timezone")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class PragmaticRosterBuild:
    snapshot: RosterSnapshot
    unresolved_players: frozenset[int]
    aliases_applied: tuple[int, ...]
    source_rows: int


def build_snapshot_from_bill_mill(
    payload: bytes,
    *,
    expected_sha256: str,
    season_end_year: int,
    published_at: datetime,
    observed_at: datetime,
    aliases: Sequence[ApprovedAlias] = APPROVED_ALIASES_ADR51,
) -> PragmaticRosterBuild:
    """Build a dated ``RosterSnapshot`` from a pinned Bill Mill daily roster object."""
    digest = sha256(payload).hexdigest()
    if digest != expected_sha256:
        raise ValueError("roster object SHA-256 mismatch")
    published = _utc(published_at)
    observed = _utc(observed_at)
    if observed < published:
        raise ValueError("observed_at cannot precede published_at")

    data = json.loads(gzip.decompress(payload))
    teams = data.get("rosters", {})
    if set(teams) != {str(t) for t in TEAM_IDS}:
        raise ValueError("roster object must contain all 30 NBA teams")

    season_start = season_end_year - 1
    season_str = f"{season_start}-{season_end_year % 100:02d}"
    lookup = alias_map(aliases)

    raw_rows: list[tuple[int, str, str]] = []
    for team_id_str, resp in teams.items():
        team_int = int(team_id_str)
        params = resp["parameters"]
        if params["TeamID"] != team_int or params["Season"] != season_str:
            raise ValueError(f"team/season mismatch for {team_id_str}")
        (rs,) = (r for r in resp["resultSets"] if r["name"] == "CommonTeamRoster")
        headers = rs["headers"]
        indexes = [headers.index(k) for k in REQUIRED_FIELDS]
        rows = rs["rowSet"]
        if len(rows) > MAX_TEAM_MEMBERS:
            raise ValueError(f"team {team_id_str} exceeds MAX_TEAM_MEMBERS")
        for row in rows:
            _, _, _, pid, display = [row[i] for i in indexes]
            raw_rows.append((int(pid), team_id_str, str(display)))

    counts = Counter(pid for pid, _, _ in raw_rows)
    members: list[Member] = []
    unresolved: set[int] = set()
    applied_aliases: list[int] = []
    team_member_counts: Counter[str] = Counter()

    for pid, tid, display in sorted(raw_rows):
        if counts[pid] != 1:
            unresolved.add(pid)
            continue
        rname = resolve_report_name(pid, tid, display, lookup)
        if not rname:
            unresolved.add(pid)
            continue
        if (pid, tid) in lookup:
            applied_aliases.append(pid)
        members.append(Member(pid, tid, rname))
        team_member_counts[tid] += 1

    complete_teams = frozenset(
        tid for tid, cnt in team_member_counts.items() if cnt >= MIN_TEAM_MEMBERS
    )
    snap = RosterSnapshot(
        effective_at=published,
        available_at=observed,
        sha256=digest,
        complete_teams=complete_teams,
        members=tuple(members),
    )
    return PragmaticRosterBuild(
        snapshot=snap,
        unresolved_players=frozenset(unresolved),
        aliases_applied=tuple(sorted(set(applied_aliases))),
        source_rows=len(raw_rows),
    )


def build_snapshot_from_sdv_parquet(
    parquet_path: Path,
    *,
    observed_at: datetime,
    effective_at: datetime | None = None,
    aliases: Sequence[ApprovedAlias] = APPROVED_ALIASES_ADR51,
) -> PragmaticRosterBuild:
    """Build a dated ``RosterSnapshot`` from a SportsDataverse ``rosters_YYYY.parquet`` file."""
    digest = sha256(parquet_path.read_bytes()).hexdigest()
    observed = _utc(observed_at)
    effective = _utc(effective_at) if effective_at is not None else observed
    if observed < effective:
        raise ValueError("observed_at cannot precede effective_at")
    lookup = alias_map(aliases)

    with duckdb.connect() as conn:
        rows = conn.execute(
            "SELECT CAST(player_id AS BIGINT), CAST(team_id AS VARCHAR), CAST(player AS VARCHAR) "
            "FROM read_parquet(?) "
            "WHERE player_id IS NOT NULL AND team_id IS NOT NULL AND player IS NOT NULL",
            [str(parquet_path)],
        ).fetchall()

    counts = Counter(int(pid) for pid, _, _ in rows)
    members: list[Member] = []
    unresolved: set[int] = set()
    applied_aliases: list[int] = []
    team_member_counts: Counter[str] = Counter()

    for pid_raw, tid_raw, display_raw in sorted(rows):
        pid, tid, display = int(pid_raw), str(tid_raw), str(display_raw)
        if counts[pid] != 1:
            unresolved.add(pid)
            continue
        rname = resolve_report_name(pid, tid, display, lookup)
        if not rname:
            unresolved.add(pid)
            continue
        if (pid, tid) in lookup:
            applied_aliases.append(pid)
        members.append(Member(pid, tid, rname))
        team_member_counts[tid] += 1

    complete_teams = frozenset(
        tid for tid, cnt in team_member_counts.items() if cnt >= MIN_TEAM_MEMBERS
    )
    snap = RosterSnapshot(
        effective_at=effective,
        available_at=observed,
        sha256=digest,
        complete_teams=complete_teams,
        members=tuple(members),
    )
    return PragmaticRosterBuild(
        snapshot=snap,
        unresolved_players=frozenset(unresolved),
        aliases_applied=tuple(sorted(set(applied_aliases))),
        source_rows=len(rows),
    )


def _parse_movement_date(raw: Any) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).date()
        except ValueError:
            continue
    return None


def parse_movement_payload(
    payload: bytes,
    *,
    observed_at: datetime,
    sha256_hex: str,
    since_date: date | None = None,
    aliases: Sequence[ApprovedAlias] = APPROVED_ALIASES_ADR51,
) -> tuple[list[RosterEvent], list[dict[str, Any]]]:
    """Parse ``NBA_Player_Movement.json`` bytes into timestamped ``RosterEvent``s.

    Returns ``(events, skipped_rows)``. Uses ``observed_at`` as ``available_at`` so no
    movement can ever be visible before the local Mac mini capture observed it.
    """
    observed = _utc(observed_at)
    data = json.loads(payload.decode("utf-8"))
    rows = data.get("NBA_Player_Movement", {}).get("rows", [])
    lookup = alias_map(aliases)
    events: list[RosterEvent] = []
    skipped: list[dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, Mapping):
            continue
        tx_date = _parse_movement_date(row.get("TRANSACTION_DATE"))
        if tx_date is None or (since_date is not None and tx_date < since_date):
            continue
        pid_raw = row.get("PLAYER_ID")
        tid_raw = row.get("TEAM_ID")
        tx_type = str(row.get("Transaction_Type", "") or "").strip().casefold()
        if not pid_raw or int(pid_raw) <= 0:
            skipped.append({"reason": "missing_player_id", "date": tx_date.isoformat()})
            continue
        pid = int(pid_raw)
        tid = str(int(tid_raw)) if tid_raw else ""
        if tx_type in MOVEMENT_NOOP:
            continue
        # Same-day observations use the observed UTC clock so intraday moves apply after a
        # morning roster snapshot; prior-date rows use 00:00 ET of tx_date so they never replay.
        obs_et_date = observed.astimezone(EASTERN).date()
        if tx_date == obs_et_date:
            eff = observed
        else:
            eff = datetime(
                tx_date.year, tx_date.month, tx_date.day, 0, 0, tzinfo=EASTERN
            ).astimezone(UTC)

        if tx_type in MOVEMENT_DEPARTURES:
            events.append(RosterEvent(pid, None, None, eff, observed, sha256_hex))
        elif tx_type in MOVEMENT_ARRIVALS and tid:
            slug = str(row.get("PLAYER_SLUG") or "").replace("-", " ").title()
            rname = resolve_report_name(pid, tid, slug, lookup) if slug else None
            if rname:
                events.append(RosterEvent(pid, tid, rname, eff, observed, sha256_hex))
            else:
                skipped.append(
                    {
                        "reason": "unresolved_arrival_name",
                        "player_id": pid,
                        "team_id": tid,
                        "date": tx_date.isoformat(),
                    }
                )
        else:
            skipped.append(
                {
                    "reason": "unsupported_or_incomplete_movement",
                    "transaction_type": tx_type,
                    "player_id": pid,
                    "date": tx_date.isoformat(),
                }
            )
    return events, skipped


def load_local_capture_movements(
    store: Path,
    *,
    since_date: date | None = None,
    aliases: Sequence[ApprovedAlias] = APPROVED_ALIASES_ADR51,
) -> tuple[list[RosterEvent], list[dict[str, Any]]]:
    """Load all verified ``NBA_Player_Movement.json`` captures from a ``local_capture`` store."""
    pregame_dir = store / "captures" / "pregame"
    if not pregame_dir.exists():
        return [], []
    all_events: list[RosterEvent] = []
    all_skipped: list[dict[str, Any]] = []
    for manifest_path in sorted(pregame_dir.glob("*/manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("entries", []):
            if (
                entry.get("key") != "nba_player_movement"
                or not entry.get("ok")
                or entry.get("url") != NBA_PLAYER_MOVEMENT_URL
            ):
                continue
            digest = str(entry["sha256"])
            obj = object_path(store, digest)
            if not obj.exists():
                continue
            payload = obj.read_bytes()
            if sha256(payload).hexdigest() != digest:
                raise ValueError(f"corrupt local capture movement object: {obj}")
            observed = datetime.fromisoformat(str(entry["observed_utc"]).replace("Z", "+00:00"))
            ev, sk = parse_movement_payload(
                payload,
                observed_at=observed,
                sha256_hex=digest,
                since_date=since_date,
                aliases=aliases,
            )
            all_events.extend(ev)
            all_skipped.extend(sk)
    return all_events, all_skipped


@dataclass(frozen=True)
class PragmaticRosterAt:
    roster: RosterAt
    applied_movements: int
    unmatched_movements: tuple[dict[str, Any], ...]


def pragmatic_roster_at(
    snapshot: RosterSnapshot,
    events: Sequence[RosterEvent],
    origin: datetime,
) -> PragmaticRosterAt:
    """Resolve as-of roster at ``origin`` without failing closed on ambiguous same-day moves.

    Strictly preserves temporal safety (``snapshot.effective_at <= origin``,
    ``snapshot.available_at <= origin``, ``event.available_at <= origin``,
    ``snapshot.effective_at < event.effective_at <= origin``). Ambiguous same-timestamp
    events for a single player are logged in ``unmatched_movements`` instead of crashing or
    dropping the player's entire team.
    """
    origin_utc = _utc(origin)
    eff = _utc(snapshot.effective_at)
    avail = _utc(snapshot.available_at)
    if eff > origin_utc or avail > origin_utc:
        raise ValueError("no eligible roster snapshot before origin")

    roster: dict[int, Member] = {m.player_id: m for m in snapshot.members}
    changes: dict[tuple[int, datetime], list[RosterEvent]] = defaultdict(list)
    for ev in events:
        ev_avail = _utc(ev.available_at)
        ev_eff = _utc(ev.effective_at)
        if ev_avail <= origin_utc and eff < ev_eff <= origin_utc:
            changes[ev.player_id, ev_eff].append(ev)

    sources = {snapshot.sha256}
    applied = 0
    unmatched: list[dict[str, Any]] = []

    for (pid, ev_eff), items in sorted(changes.items(), key=lambda x: (x[0][1], x[0][0])):
        outcomes = {(i.destination, (i.report_name or "").casefold()) for i in items}
        if pid <= 0 or len(outcomes) != 1:
            unmatched.append(
                {
                    "player_id": pid,
                    "effective_at": ev_eff.isoformat(),
                    "reason": "ambiguous_same_clock_movement",
                    "candidate_count": len(outcomes),
                }
            )
            continue
        item = items[0]
        sources.update(i.sha256 for i in items)
        if item.destination is None:
            roster.pop(pid, None)
            applied += 1
        elif item.destination and item.report_name:
            roster[pid] = Member(pid, item.destination, item.report_name)
            applied += 1
        else:
            unmatched.append(
                {
                    "player_id": pid,
                    "effective_at": ev_eff.isoformat(),
                    "reason": "missing_report_name",
                }
            )

    return PragmaticRosterAt(
        roster=RosterAt(origin_utc, snapshot.complete_teams, roster, tuple(sorted(sources))),
        applied_movements=applied,
        unmatched_movements=tuple(unmatched),
    )
