"""Historical #726 availability at a fixed pregame origin, separate from the live trial.

Only the printed publication clock is known. Player IDs are a retrospective
crosswalk. Intersect these observations with an independently constructed
as-of player pool, never use them to populate one.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, NamedTuple

from bil.data.availability_report import PLAYER_STATUSES

if TYPE_CHECKING:
    import duckdb

# Private #669 full-v6. A replacement manifest cannot bless a different input.
PINS = {
    "manifest.json": "7bc1f740ed95f398c32599afbf739dccb8cd4a121ddca8106e68cdf21ac0ae83",
    "games.parquet": "c1f7daad867a7a8d38b1fa076f5e48cea82760b0f1c57a506407d432452910e3",
    "players.parquet": "c06982e88d4c2b2caf567c20b156fc083da378cad8b08830990660b330919137",
    "reports.parquet": "db5857c54ad4c229e1d12421ea653f4d561035cc33b8d6c1ee96231848963b5e",
    "submissions.parquet": "fdd59b6d3027c4aeb86f518d89eb39224e5c06b7bd0f456b3baa9ab84d3bff43",
}


@dataclass(frozen=True)
class _Block:
    reason: str
    statuses: tuple[tuple[int, str], ...] | None = None
    unmatched: int = 0


@dataclass(frozen=True)
class Report:
    """One game at its original cutoff. Teams are NBA ID strings, away first."""

    day: date
    origin: datetime
    published: datetime | None
    teams: tuple[str, str]
    _blocks: tuple[_Block, _Block]

    def _block(self, team: str) -> _Block:
        if team not in self.teams:
            return _Block("team_mismatch")
        return self._blocks[self.teams.index(team)]

    def team_statuses(self, team: str) -> dict[int, str] | None:
        """None means fallback. A missing player has no known adjustment."""
        statuses = self._block(team).statuses
        return None if statuses is None else dict(statuses)

    def reason(self, team: str) -> str:
        return self._block(team).reason

    def unmatched(self, team: str) -> int:
        return self._block(team).unmatched


# The ledger writes publication_utc as a fixed-width ISO timestamp at +00:00.
# Fix the origin BEFORE checking revisions. No later PDF may move or veto it.
_SELECT = """
CREATE TEMP TABLE selected AS
WITH history AS (
    SELECT g.game_id, g.game_date, g.matchup, g.printed_tip_et, g.url, g.publication_utc,
           r.parse_status = 'parsed' AND r.availability_basis = 'printed_publication_clock' AS ok
    FROM games g LEFT JOIN reports r USING (url, publication_utc)
    WHERE g.season_type = 'regular-season'
      AND regexp_full_match(g.game_id, '0022[1-5][0-9]{5}')
      AND g.game_date BETWEEN '2021-07-01' AND '2026-06-30'
), anchors AS (
    SELECT game_id, game_date, matchup, printed_tip_et AS first_tip,
           CASE WHEN left(printed_tip_et, 10) = game_date
                 AND right(printed_tip_et, 6) IN ('-04:00', '-05:00')
                THEN try_cast(printed_tip_et AS TIMESTAMPTZ) - to_minutes(?) END AS origin
    FROM history
    QUALIFY row_number() OVER (PARTITION BY game_id ORDER BY publication_utc, url) = 1
)
SELECT a.game_id, a.game_date, a.matchup, a.origin,
       first(h.url ORDER BY h.publication_utc DESC) AS url,
       max(h.publication_utc) AS publication_utc,
       CASE
         WHEN count(h.url) = 0 THEN 'no_eligible_report'
         WHEN count(*) <> count(DISTINCT h.publication_utc) THEN 'ambiguous_publication'
         WHEN bool_or(h.game_date IS DISTINCT FROM a.game_date OR
                      h.matchup IS DISTINCT FROM a.matchup) THEN 'ambiguous_game'
         WHEN bool_or(h.printed_tip_et IS DISTINCT FROM a.first_tip) THEN 'tip_changed'
         WHEN NOT bool_and(coalesce(h.ok, false)) THEN 'invalid_report'
       END AS fallback
FROM anchors a LEFT JOIN history h
  ON a.game_id = h.game_id AND h.publication_utc::TIMESTAMPTZ <= a.origin
WHERE a.origin IS NOT NULL
GROUP BY a.game_id, a.game_date, a.matchup, a.origin, a.first_tip
"""


class _Submission(NamedTuple):
    status: str
    team_status: str
    issues: str | None


class _Player(NamedTuple):
    player_id: str | None
    scope: str
    status: str
    submission_status: str


def _validate(blocks: list[_Submission], players: list[_Player]) -> _Block:
    if not blocks:
        return _Block("missing_team")
    if len(blocks) > 1:
        return _Block("ambiguous_team")
    block = blocks[0]
    if block.team_status != "name":
        return _Block("team_mismatch")
    if block.issues or block.status not in ("reported", "no_injuries", "not_submitted"):
        return _Block("invalid_submission")
    if block.status == "not_submitted":
        return _Block("not_submitted")
    if (block.status == "reported") != bool(players):
        return _Block("invalid_submission")
    statuses: dict[int, str] = {}
    unmatched = 0
    for row in players:
        if row.submission_status != block.status or row.status not in PLAYER_STATUSES:
            return _Block("invalid_player")
        if row.scope not in ("team", "team_folded") or not (
            row.player_id and row.player_id.isdecimal()
        ):
            unmatched += 1
            continue
        player_id = int(row.player_id)
        if player_id <= 0 or player_id in statuses:
            return _Block("ambiguous_player")
        statuses[player_id] = row.status
    return _Block(block.status, tuple(sorted(statuses.items())), unmatched)


def _read(db: duckdb.DuckDBPyConnection, lead_minutes: int) -> dict[int, Report]:
    # Static NBA abbreviation mapping only. No schedule or box data is read.
    from bil.data.espn_box_crosswalk import NBA_TEAM_IDS

    db.execute("SET TimeZone = 'UTC'")
    db.execute(_SELECT, [lead_minutes])
    submissions: dict[str, dict[str, list[_Submission]]] = defaultdict(lambda: defaultdict(list))
    players: dict[tuple[str, str], list[_Player]] = defaultdict(list)
    for game, team, *row in db.sql("""
        SELECT game_id, team_id, status, team_status, issues
        FROM selected JOIN submissions USING (game_id, game_date, matchup, url, publication_utc)
        WHERE fallback IS NULL
    """).fetchall():
        submissions[game][team].append(_Submission(*row))
    for game, team, *row in db.sql("""
        SELECT game_id, team_id, player_id, match_scope, status, submission_status
        FROM selected JOIN players USING (game_id, game_date, url, publication_utc)
        WHERE fallback IS NULL
    """).fetchall():
        players[game, team].append(_Player(*row))

    reports: dict[int, Report] = {}
    for game, day, matchup, origin, published, fallback in db.sql("""
        SELECT game_id, game_date::DATE, matchup, origin, publication_utc::TIMESTAMPTZ, fallback
        FROM selected ORDER BY game_id
    """).fetchall():
        away, _, home = matchup.partition("@")
        teams = NBA_TEAM_IDS.get(away, ""), NBA_TEAM_IDS.get(home, "")
        submitted = submissions[game]
        if not all(teams) or teams[0] == teams[1] or len(submitted) > 2:
            fallback = "ambiguous_game"
        if fallback:
            blocks = _Block(fallback), _Block(fallback)
            published = None
        else:
            left, right = (
                _Block("team_mismatch")
                if team not in submitted and submitted.keys() - set(teams)
                else _validate(submitted[team], players[game, team])
                for team in teams
            )
            if dict(left.statuses or ()).keys() & dict(right.statuses or ()).keys():
                left = right = _Block("ambiguous_player")
            blocks = left, right
        reports[int(game)] = Report(day, origin, published, teams, blocks)
    return reports


def load_reports(ledger: Path, *, lead_minutes: int = 30) -> dict[int, Report]:
    """Select the last whole report by game at T−lead for 2021–22 through 2025–26.

    Left-join to the forecast schedule. An absent game has no printed origin
    and requires the same unadjusted fallback as an unusable submission.
    """
    import duckdb

    if type(lead_minutes) is not int or lead_minutes <= 0:
        raise ValueError("lead_minutes must be a positive integer")
    # Query the exact bytes hashed, even if the input directory changes mid-read.
    with TemporaryDirectory() as scratch, duckdb.connect() as db:
        for name, digest in PINS.items():
            data = (ledger / name).read_bytes()
            if sha256(data).hexdigest() != digest:
                raise ValueError(f"#669 full-v6 SHA-256 mismatch for {name}")
            if name.endswith(".parquet"):
                copy = Path(scratch) / name
                copy.write_bytes(data)
                db.read_parquet(str(copy)).create_view(copy.stem)
        return _read(db, lead_minutes)
