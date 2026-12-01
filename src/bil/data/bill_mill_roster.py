"""Offline audit of one pinned Bill Mill daily CommonTeamRoster object (#282)."""

from __future__ import annotations

import argparse
import gzip
import json
import zlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path

from bil.data.player_identity import report_name
from bil.data.roster_census import MIN_TEAM_MEMBERS
from bil.models.availability_minutes import Member

# Published roster job accepts a maximum of 21 native rows per team.
MAX_TEAM_MEMBERS = 21
TEAM_IDS = frozenset(range(1610612737, 1610612767))
REQUIRED_FIELDS = ("TeamID", "SEASON", "LeagueID", "PLAYER_ID", "PLAYER")


@dataclass(frozen=True)
class RosterObservation:
    sha256: str
    fetch_started_at: datetime
    file_written_at: datetime
    published_at: datetime
    observed_at: datetime | None
    members: tuple[Member, ...]
    structurally_complete_teams: frozenset[str]
    unknown_players: frozenset[int]

    def visible_at(self, origin: datetime) -> bool:
        """Require an actual local observation for a clock check. Completeness is separate."""
        cutoff = _utc(origin)
        return self.observed_at is not None and self.observed_at <= cutoff


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("Roster clocks must have a timezone")
    return value.astimezone(UTC)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Roster object contains duplicate JSON keys")
    return value


def audit_roster_object(
    payload: bytes,
    *,
    expected_sha256: str,
    season_end_year: int,
    published_at: datetime,
    observed_at: datetime | None = None,
) -> RosterObservation:
    """Verify exact bytes, native team identities and distinct clocks.

    The publisher fetches teams sequentially. Neither the fetch start nor file
    publication certifies one shared roster timestamp, and this observational
    audit does not admit the object as a forecast input.
    """
    if sha256(payload).hexdigest() != expected_sha256:
        raise ValueError("Roster object digest differs from its pin")
    published = _utc(published_at)
    observed = None if observed_at is None else _utc(observed_at)
    season_start = season_end_year - 1
    season = f"{season_start}-{season_end_year % 100:02d}"
    roster_rows: list[tuple[int, int, str]] = []
    try:
        data = json.loads(gzip.decompress(payload), object_pairs_hook=_unique_keys)
        fetch_started = _utc(datetime.fromisoformat(data["fetched"]))
        file_written = datetime.fromtimestamp(int.from_bytes(payload[4:8], "little"), UTC)
        if not fetch_started <= file_written <= published or (
            observed is not None and observed < published
        ):
            raise ValueError("Roster fetch, write, publication and observation clocks disagree")
        teams = data["rosters"]
        if set(teams) != {str(team) for team in TEAM_IDS}:
            raise ValueError("Roster object must contain all 30 NBA team responses")
        for team_id, response in teams.items():
            team = int(team_id)
            params = response["parameters"]
            if (
                response["resource"] != "commonteamroster"
                or type(params["TeamID"]) is not int
                or params["TeamID"] != team
                or params["LeagueID"] != "00"
                or params["Season"] != season
            ):
                raise ValueError(f"Native roster response has a different identity for {team}")
            (roster,) = (r for r in response["resultSets"] if r["name"] == "CommonTeamRoster")
            headers = roster["headers"]
            if len(set(headers)) != len(headers) or any(k not in headers for k in REQUIRED_FIELDS):
                raise ValueError(f"Native roster headers differ for {team}")
            indexes = [headers.index(k) for k in REQUIRED_FIELDS]
            rows = roster["rowSet"]
            if len(rows) > MAX_TEAM_MEMBERS:
                raise ValueError(f"Native roster has more than {MAX_TEAM_MEMBERS} rows for {team}")
            for row in rows:
                if len(row) != len(headers):
                    raise ValueError(f"Native roster row width differs for {team}")
                row_team, year, league, player, name = [row[i] for i in indexes]
                if (
                    type(row_team) is not int
                    or row_team != team
                    or year != str(season_start)
                    or league != "00"
                    or type(player) is not int
                    or player <= 0
                    or not isinstance(name, str)
                ):
                    raise ValueError(f"Native roster row has invalid identity for {team}")
                roster_rows.append((team, player, name))
    except (AttributeError, IndexError, KeyError, TypeError, OSError, EOFError, zlib.error) as exc:
        raise ValueError("Roster object cannot be decoded as a native census") from exc

    player_rows = Counter(player for _, player, _ in roster_rows)
    members = []
    unknown = set()
    incomplete = set()
    for team, player, display in roster_rows:
        name = report_name(display)
        if player_rows[player] != 1 or name is None:
            unknown.add(player)
            incomplete.add(str(team))
        else:
            members.append(Member(player, str(team), name))
    supported = Counter(member.team_id for member in members)
    complete = frozenset(
        team
        for team, count in supported.items()
        if count >= MIN_TEAM_MEMBERS and team not in incomplete
    )
    return RosterObservation(
        expected_sha256,
        fetch_started,
        file_written,
        published,
        observed,
        tuple(sorted(members, key=lambda member: member.player_id)),
        complete,
        frozenset(unknown),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payload", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--season-end-year", type=int, required=True)
    parser.add_argument("--last-modified", required=True, help="Captured HTTP Last-Modified")
    args = parser.parse_args(argv)
    observation = audit_roster_object(
        args.payload.read_bytes(),
        expected_sha256=args.sha256,
        season_end_year=args.season_end_year,
        published_at=parsedate_to_datetime(args.last_modified),
    )
    print(
        json.dumps(
            {
                "sha256": observation.sha256,
                "fetch_started_at": observation.fetch_started_at.isoformat(),
                "file_written_at": observation.file_written_at.isoformat(),
                "published_at": observation.published_at.isoformat(),
                "structurally_complete_teams": len(observation.structurally_complete_teams),
                "usable_members": len(observation.members),
                "unresolved_players": len(observation.unknown_players),
                "observed_available_at": None,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
