"""Historical appearance sidecar, 2013-14..2025-26: played, DNP-CD, inactive and off-roster (#670).

The canonical BIL box logs keep only players who entered a game, so zero-minute rows are
missing. This module restores them from two SportsDataverse GitHub mirrors of stats.nba.com
data, keyed by NBA ``game_id`` and ``person_id``. No NBA host is contacted.

* ``nba_stats_player_boxscores`` (boxscoretraditionalv3): every player on the active list,
  with the official ``comment`` (``DNP``/``DND``/``NWT`` plus a reason) and ``position``.
  From 2017-18 on, ``position`` is the starter flag (exactly five per team-game). Before
  that it is the roster position, so it is not used.
* ``nba_stats_game_rosters``: the official inactive list of each game
  (boxscoresummary ``InactivePlayers``). It is disjoint from the box and carries no reason.
* ``nba_stats_game_lineups`` (2013-14..2016-17 only): play-by-play lineup stints. The
  first stint of period 1 gives the starters where the box has no starter flag.

The grain is (game, team, player) in regular, play-in and playoff games. A team's rows
are every player it listed for that game plus every other player in its season pool. A
player is listed by at most one team per game. Rows are classified by listing:

* **box, no comment**: ``played`` when the canonical log has the row (the box lists him
  without a DNP code, so he entered, even for ``0:00``). Positive box minutes without a
  canonical row fail the build, as do box and canonical minutes more than
  ``MINUTES_TOLERANCE`` apart. A ``0:00`` row the canonical log does not have stays
  ``unknown`` (``box_zero_minutes``).
* **box with a DNP/DND/NWT comment**: the reason decides, by the first matching rule in
  ``_NON_MEDICAL`` order. ``Coach's Decision`` gives ``dnp_cd``. Any other non-empty reason
  not matched by a non-medical rule is ``medical`` and gives ``inactive_injured``. Rest,
  personal, suspension, not-with-team, transaction and G League reasons give ``unknown``,
  with the category kept.
* **inactive list**: ``unknown`` with listing ``inactive_list``. The source gives no
  reason, so injured and healthy inactives cannot be told apart here.
* **absent from the team's lists**: a player in the team's season pool (listed for that
  team in any game of the season) who is on neither of that team's official lists gets
  ``not_on_roster`` for a game where the team has an inactive list. Absence is relative
  to the team: a player traded to the opponent can be ``played`` for his new team and
  ``not_on_roster`` for his old one in the same game. Without an inactive list, absence
  is ``unknown`` (``absent_unverified``).

``contract_status`` maps ``status`` onto the legacy ``played``/``dnp``/``inactive``/``unknown``
enum (``bil.data.appearance.contract_status``). Only rows whose status is ``unknown`` fall
back to their listing: a DNP row is ``dnp``; DND, NWT, Inactive and inactive-list rows are
``inactive``.

The build fails closed on a pinned-byte or manifest mismatch, a duplicate or two-team
listing, a box/inactive overlap, a game without exactly two teams, a row whose season type
disagrees with its game ID, a box game missing from the canonical logs (or the reverse), an
invalid or duplicate canonical row, a canonical row that is not ``played``, a played row
without a canonical row, a starter on the wrong side, or a team-game without exactly five
starters. A game without inactive-list rows is allowed: its absences are
``absent_unverified``.

The sidecar is postgame evidence. ``available_at`` is the capture time, and nothing here
may be used as a pregame feature for the game it describes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import duckdb

from bil.data.appearance import contract_status
from bil.data.availability_report import classify_injury_reason

VERSION = "historical-appearance-670-v1"
SDV_REPO = "sportsdataverse/sportsdataverse-data"
RELEASE_BASE = f"https://github.com/{SDV_REPO}/releases/download"
SOURCES = {
    "box": ("nba_stats_player_boxscores", "player_boxscores_{year}.parquet"),
    "inactive": ("nba_stats_game_rosters", "game_rosters_{year}.parquet"),
    "lineups": ("nba_stats_game_lineups", "nba_lineups_{year}.parquet"),
}
SEASON_TYPES = {"2": "regular", "4": "playoffs", "5": "play_in"}
CANONICAL_PREFIXES = {"002": "regular", "004": "playoffs", "005": "play_in"}
# Ending year -> kind -> (sha256, size_bytes, release_asset_id). Retrieved 2026-12-16 UTC.
PINS: dict[int, dict[str, tuple[str, int, int]]] = {
    2014: {
        "box": (
            "3b269a8cbce06f7e536772fda5dc067d6abe6d92df6ba265d3989b68b22222d9",
            606394,
            601991023,
        ),
        "inactive": (
            "8655f3a495807735d8745a695583a0f83018f79be2ef796d0bcaf254cd96ec53",
            44986,
            601990497,
        ),
        "lineups": (
            "1dfb214f105cebc9a3a527c8c433f7f8f441c2bae60a828135d1d18f1b6dc83c",
            932623,
            867111375,
        ),
    },
    2015: {
        "box": (
            "09bd13cdaf02c91a0111c5c1935ece159a9ae9b82c9bcf43f34b6f6758e4d169",
            608175,
            601992957,
        ),
        "inactive": (
            "fb3fd6164484807c7c9a9421280bb61b12a09d87fb8bc95bbdc78e6ab60d3bea",
            47018,
            601992595,
        ),
        "lineups": (
            "645930dffc9f3e6fe199e4946ea92a6c8cdd46ba11f2c7b71959afd889a90954",
            946625,
            867118165,
        ),
    },
    2016: {
        "box": (
            "99e13b7635b9c7ab90ab595072a40e2cdaf7e31e2de821106d4ec32733f510a5",
            612119,
            601995234,
        ),
        "inactive": (
            "735ae5128b8dfdcef9debae03e82bf94fc4c82fbb41454e0b3fcdaf2c6f6302f",
            48197,
            601994706,
        ),
        "lineups": (
            "9cd508d9717ddc028b36ea99fe6a1533680b20b4c58b5e8eb8989e6375f8300b",
            951152,
            867125688,
        ),
    },
    2017: {
        "box": (
            "ba55fc78b74f4feeb611c1403d66f0a670890f2898686943fc48944a7adc3f25",
            611928,
            601997409,
        ),
        "inactive": (
            "0ede515fc3eb4167c6480ccde119906a468527dd3ced1ddfd332ff1a375277be",
            49920,
            601996949,
        ),
        "lineups": (
            "eb1645216443734921ebcb0e8c2d4cc03b0566e06cc85df3479c3bd151e3625a",
            945753,
            867135396,
        ),
    },
    2018: {
        "box": (
            "bd773a04d95dc6f633617776e2cbe8ec33786a92704b70435eb9637cc4fb352b",
            601048,
            601999831,
        ),
        "inactive": (
            "5c7ae2734a90cfe4949df4913fa11d83db006bfc9eece2b411dbb47d87cda9c7",
            76101,
            601999375,
        ),
    },
    2019: {
        "box": (
            "7640f574fdef67d7887163f1d9cae04bfcac2019cf1989116d67f144e5aee040",
            603277,
            602001777,
        ),
        "inactive": (
            "7c4e9b8175cc2a080fa9ba2b17a3eb215cbddda7b03b61a34f84d7b99168e84f",
            75515,
            602001372,
        ),
    },
    2020: {
        "box": (
            "a6055ffa2a832a4ad885672279cb13cba136c62d9e0fa4c8bc7af9822278eb2a",
            535538,
            602003405,
        ),
        "inactive": (
            "4da6c1a8a7f9b7d563f276b763010c4dec63d6995b3799a78c1e5703989906ec",
            70450,
            602003116,
        ),
    },
    2021: {
        "box": (
            "af73432fa9006628b44f1cd8bf542fdf7e444d68e7f9ea16affd615c0b1db97b",
            575871,
            602005267,
        ),
        "inactive": (
            "c1babcb4fefe843b174c1e3719881f3510712176b562d93213dd96be6f45c9b5",
            60626,
            602004920,
        ),
    },
    2022: {
        "box": (
            "bda38f2f66cb88b326cb4651e8a62e1926cbc297cd56c25eeab51617653da793",
            628183,
            602007591,
        ),
        "inactive": (
            "9d1ae5fce7d8f6c80f0329c84bd55e18b8090ca94f51fbb0f458e94ce814fb24",
            82848,
            602006921,
        ),
    },
    2023: {
        "box": (
            "59f698fb5130b276037e805183501b3a54732dd14583bedfb2eec42d0705bb0f",
            623767,
            602009322,
        ),
        "inactive": (
            "30f2ed2c74d5d537a84cf924fb6bddeee7c2f6a78b7fec61caa1c71c4ecdfc9d",
            76260,
            602008995,
        ),
    },
    2024: {
        "box": (
            "fd77145e9a05b0564a7cc008f9fe9d3850be93cbc55ababf33c4bbd05a1a2338",
            632350,
            602011649,
        ),
        "inactive": (
            "70196a4283fc3b07a7c0bf2ba65ca1e6be0c2a8ac2c3dae43eb89872aefaf07f",
            84204,
            602011291,
        ),
    },
    2025: {
        "box": (
            "414480718d58be6eb88db2c642d3d6469ee3be6320eb3bec3631667c7ded966d",
            640989,
            602080697,
        ),
        "inactive": (
            "dda4a8fd6c781103ae1e43ff460aad64186737f0cf3f4019faa9805a312b5fef",
            82395,
            602080362,
        ),
    },
    2026: {
        "box": (
            "a0b280ebb0c955e501c0e6feab3f6d726bd9f1b7c2d13f5b5c0746049459132e",
            644419,
            602082434,
        ),
        "inactive": (
            "63170598aa151a035a1e260e77506e1e253b58aa4caed9aabeb5d9fca572fe2f",
            83293,
            602082170,
        ),
    },
}
# Seasons whose box carries the official starter position for every team-game. Earlier
# seasons take starters from the first period-1 lineup stint (pinned ``lineups`` assets).
POSITION_STARTER_SEASONS = frozenset(range(2018, 2027))
# Box minutes are printed to the second, and canonical minutes agree within 0.04 in every
# season except seven 2024-25 games (up to 0.4: two revisions of the official box). Gaps
# above MINUTES_AUDIT are counted in the audit; gaps above MINUTES_TOLERANCE fail the build.
MINUTES_AUDIT = 0.05
MINUTES_TOLERANCE = 1.0
MINUTES = re.compile(r"^(\d+):(\d{1,2})$|^(\d+(?:\.\d+)?)$")
LISTING_CONTRACT = {
    "box_played": "played",
    "box_dnp": "dnp",
    "box_dnd": "inactive",
    "box_nwt": "inactive",
    "box_inactive": "inactive",
    "inactive_list": "inactive",
}

_LISTED = frozenset(
    {
        "box_played",
        "box_zero_minutes",
        "box_dnp",
        "box_dnd",
        "box_nwt",
        "box_inactive",
        "inactive_list",
    }
)
COMMENT = re.compile(
    r"^\s*(DNP|DND|NWT|INACTIVE)\s*(?:-|_)\s*(?:(?:DNP|DND|NWT)\s*-\s*)?(.*?)\s*$", re.IGNORECASE
)
_NON_MEDICAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("coach_decision", re.compile(r"\bcoach(?:'s|es|s)?\s+decision\b|^coach$")),
    (
        "g_league",
        re.compile(
            r"\bg[-\s]?league\b|\btwo[-\s]?way\b|\bon assignment\b|\bd[-\s]?league\b|\bnbdl\b"
            r"|\bdevelopmental league\b"
        ),
    ),
    ("suspension", re.compile(r"\bsuspen(?:sion|ded)\b")),
    (
        "transaction",
        re.compile(r"\btrade\b|\bacquired\b|\bplayer (?:transaction|signing)\b|\bjust signed\b"),
    ),
    ("personal", re.compile(r"\bpersonal\b|\bfamily\b|\bbereavement\b|\bbirth of\b")),
    ("rest", re.compile(r"^rest\.?$|\bload management\b|\bplanned recovery day\b|^maintenance$")),
    ("health_safety_protocols", re.compile(r"\bhealth (?:and|&) safety\b")),
    ("ineligible", re.compile(r"\bineligible\b")),
    ("not_with_team", re.compile(r"^not with team$")),
    ("other", re.compile(r"^(?:travel|training)$")),
)
STATUS_BY_CATEGORY = {
    "coach_decision": "dnp_cd",
    "medical": "inactive_injured",
}


class AppearanceBuildError(ValueError):
    """A fail-closed check of the historical appearance build."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_minutes(text: str | None) -> float | None:
    """Box minutes as decimal minutes: ``M:SS`` (``:60`` occurs) or a plain number; blank is ``None``."""
    value = (text or "").strip()
    if not value:
        return None
    match = MINUTES.match(value)
    if match is None or (match.group(2) is not None and int(match.group(2)) > 60):
        raise AppearanceBuildError(f"invalid box minutes {text!r}")
    if match.group(3) is not None:
        return float(match.group(3))
    return int(match.group(1)) + int(match.group(2)) / 60.0


def parse_comment(comment: str | None) -> tuple[str | None, str]:
    """Split a box comment into its code (``DNP``/``DND``/``NWT``/``INACTIVE``) and reason."""
    text = (comment or "").strip()
    if not text:
        return None, ""
    match = COMMENT.match(text)
    if match is None:
        raise AppearanceBuildError(f"unrecognised box comment {comment!r}")
    reason = match.group(2).replace("_", " ").strip()
    return match.group(1).upper(), reason


def reason_category(reason: str) -> str:
    """Non-medical categories by explicit rule; any other non-empty reason is ``medical``."""
    text = " ".join(unicodedata.normalize("NFKC", reason).replace("’", "'").casefold().split())
    if not text:
        return "unspecified"
    for category, pattern in _NON_MEDICAL:
        if pattern.search(text):
            return category
    return "medical"


def classify_comment(comment: str | None) -> dict[str, str | None]:
    code, reason = parse_comment(comment)
    if code is None:
        return {"code": None, "reason": None, "category": None, "status": None, "severity": None}
    category = reason_category(reason)
    return {
        "code": code,
        "reason": reason,
        "category": category,
        "status": STATUS_BY_CATEGORY.get(category, "unknown"),
        "severity": classify_injury_reason(reason) if category == "medical" else None,
    }


# --- capture ---------------------------------------------------------------------------


def asset(kind: str, year: int) -> tuple[str, str]:
    tag, pattern = SOURCES[kind]
    name = pattern.format(year=year)
    return name, f"{RELEASE_BASE}/{tag}/{name}"


def _fetch(url: str, *, timeout: int = 120) -> bytes:
    request = Request(url, headers={"User-Agent": "basketball-intelligence-lab-appearance/670"})
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed GitHub release URLs
        data: bytes = response.read()
        return data


def capture(
    destination: Path,
    *,
    pins: Mapping[int, Mapping[str, tuple[str, int, int]]] = PINS,
    fetch: Callable[[str], bytes] = _fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download the pinned assets into a new directory (read-only files plus ``manifest.json``)."""
    if destination.exists():
        raise AppearanceBuildError(f"destination already exists: {destination}")
    staging = destination.with_name(f".{destination.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    artifacts = []
    try:
        for year in sorted(pins):
            for kind in sorted(pins[year]):
                sha256, size, asset_id = pins[year][kind]
                name, url = asset(kind, year)
                data = fetch(url)
                if len(data) != size or _sha256(data) != sha256:
                    raise AppearanceBuildError(f"pinned bytes mismatch for {name}")
                path = staging / name
                path.write_bytes(data)
                path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
                artifacts.append(
                    {
                        "season_end": year,
                        "kind": kind,
                        "name": name,
                        "url": url,
                        "sha256": sha256,
                        "size_bytes": size,
                        "release_asset_id": asset_id,
                        "retrieved_at": now().isoformat(),
                    }
                )
        manifest = {
            "schema_version": 1,
            "issue": 670,
            "version": VERSION,
            "source": f"github.com/{SDV_REPO} ({', '.join(tag for tag, _ in SOURCES.values())})",
            "attribution": "NBA.com via SportsDataverse",
            "use": "private noncommercial research; zero redistribution (ADR-0051)",
            "captured_at": now().isoformat(),
            "artifacts": artifacts,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(destination)
    return manifest


def _utc(value: str) -> datetime:
    """Parse an ISO timestamp that must carry a UTC offset."""
    try:
        clock = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise AppearanceBuildError(f"invalid capture clock {value!r}") from error
    if clock.utcoffset() is None:
        raise AppearanceBuildError(f"capture clock without a timezone: {value!r}")
    return clock.astimezone(UTC)


def verify_capture(
    capture_dir: Path, pins: Mapping[int, Mapping[str, tuple[str, int, int]]] = PINS
) -> dict[str, Any]:
    """Re-hash every captured file against its manifest entry and the module pin."""
    manifest: dict[str, Any] = json.loads((capture_dir / "manifest.json").read_text("utf-8"))
    try:
        return _verify_manifest(capture_dir, manifest, pins)
    except (KeyError, TypeError) as error:
        raise AppearanceBuildError(f"capture manifest is malformed: {error!r}") from error


def _verify_manifest(
    capture_dir: Path,
    manifest: dict[str, Any],
    pins: Mapping[int, Mapping[str, tuple[str, int, int]]],
) -> dict[str, Any]:
    expected = {asset(kind, year)[0]: pins[year][kind] for year in pins for kind in pins[year]}
    entries = {entry["name"]: entry for entry in manifest["artifacts"]}
    if (manifest.get("issue"), manifest.get("version"), manifest.get("schema_version")) != (
        670,
        VERSION,
        1,
    ):
        raise AppearanceBuildError("capture manifest is not a #670 capture of this version")
    _utc(manifest["captured_at"])
    if len(entries) != len(manifest["artifacts"]) or set(entries) != set(expected):
        raise AppearanceBuildError("capture manifest does not cover exactly the pinned assets")
    for name, (sha256, size, asset_id) in expected.items():
        entry = entries[name]
        path = capture_dir / name
        year, kind = next((y, k) for y in pins for k in pins[y] if asset(k, y)[0] == name)
        if (
            entry["sha256"],
            entry["size_bytes"],
            entry["release_asset_id"],
            entry["url"],
            entry["season_end"],
            entry["kind"],
        ) != (sha256, size, asset_id, asset(kind, year)[1], year, kind):
            raise AppearanceBuildError(f"manifest entry differs from module pin: {name}")
        _utc(entry["retrieved_at"])
        if (
            not path.is_file()
            or path.stat().st_size != size
            or _sha256(path.read_bytes()) != sha256
        ):
            raise AppearanceBuildError(f"captured file differs from its pin: {name}")
    return manifest


# --- build -----------------------------------------------------------------------------

# Raw tables keep every row so the checks can prove that scoping drops whole out-of-scope
# games only (a row's season type must agree with its game ID).
_LOAD_SQL = (
    """
create or replace temp table box_all as
select game_id, team_id::bigint as team_id, person_id::bigint as player_id,
       season_type_id, minutes, coalesce(comment, '') as comment,
       coalesce(position, '') as position, side
from read_parquet(?)
""",
    """
create or replace temp table inactive_all as
select game_id, team_id::bigint as team_id, player_id::bigint as player_id, season_type_id
from read_parquet(?)
""",
    """
create or replace temp table canon_all as
select game_id, player_id::bigint as player_id, team_id::bigint as team_id, min, game_date
from read_parquet(?)
""",
)
_SCOPE_SQL = (
    "create or replace temp table box as select * from box_all "
    "where substr(game_id, 1, 3) in ('002', '004', '005')",
    "create or replace temp table inactive as select * from inactive_all "
    "where substr(game_id, 1, 3) in ('002', '004', '005')",
    "create or replace temp table canon as select * from canon_all "
    "where substr(game_id, 1, 3) in ('002', '004', '005')",
)
_POSITION_STARTERS = """
create or replace temp table starters as
select game_id, player_id, side from box where position <> ''
"""
# The first stint of period 1 (lowest order_index, then action_number) holds both teams'
# starters. The slot's side must match the side the box lists him on.
_LINEUP_STARTERS = """
create or replace temp table starters as
with first_stint as (
    select * from read_parquet(?)
    where period = 1 and substr(game_id, 1, 3) in ('002', '004', '005')
    qualify row_number() over (partition by game_id order by order_index, action_number) = 1
)
select game_id, player_id, split_part(slot, '_', 1) as side from first_stint
unpivot (player_id for slot in (
    home_player_1, home_player_2, home_player_3, home_player_4, home_player_5,
    away_player_1, away_player_2, away_player_3, away_player_4, away_player_5
))
"""


def _rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return con.execute(sql).fetchall()


_CHECKS = {
    "null game id": "select 'box' from box_all where game_id is null union all select 'inactive' from inactive_all where game_id is null union all select 'canon' from canon_all where game_id is null",
    "season type disagrees with game id": "select game_id from box_all where season_type_id is distinct from substr(game_id, 3, 1) union select game_id from inactive_all where season_type_id is distinct from substr(game_id, 3, 1)",
    "no in-scope games": "select 1 where not exists (select 1 from box)",
    "box duplicate (game, player)": "select game_id, player_id from box group by all having count(*) > 1",
    "inactive duplicate (game, player)": "select game_id, player_id from inactive group by all having count(*) > 1",
    "box and inactive overlap": "select game_id, player_id from box intersect select game_id, player_id from inactive",
    "null box ids": "select game_id from box where player_id is null or team_id is null",
    "null inactive ids": "select game_id from inactive where player_id is null or team_id is null",
    "game without exactly two box teams": "select game_id from box group by game_id having count(distinct team_id) <> 2",
    "inactive team not in the game": "select game_id, team_id from inactive except select game_id, team_id from box",
    "box side is not home or away": "select game_id, team_id from box group by all having count(distinct side) <> 1 or min(side) not in ('home', 'away')",
    "canonical duplicate (game, player)": "select game_id, player_id from canon group by all having count(*) > 1",
    "invalid canonical row": "select game_id, player_id from canon where player_id is null or team_id is null or game_date is null or min is null or not isfinite(min) or min < 0",
    "box game missing from canonical logs": "select game_id from box except select game_id from canon",
    "canonical game missing from box": "select game_id from canon except select game_id from box",
    "canonical row missing from box or on another team": "select c.game_id, c.player_id from canon c left join box b on b.game_id = c.game_id and b.player_id = c.player_id and b.team_id = c.team_id where b.player_id is null",
    "canonical row has a DNP comment": "select c.game_id, c.player_id from canon c join box b using (game_id, player_id) where b.comment <> ''",
    "canonical game has two dates": "select game_id from canon group by game_id having count(distinct game_date) <> 1",
    "duplicate starter": "select game_id, player_id from starters group by all having count(*) > 1",
    "starter not in the box on his side": "select game_id, player_id, side from starters except select game_id, player_id, side from box",
    "team-game without exactly five starters": "select b.game_id, b.team_id from box b left join starters s using (game_id, player_id) group by all having count(s.player_id) <> 5",
}


def _check_season(con: duckdb.DuckDBPyConnection, year: int) -> None:
    """Fail-closed structural checks for one season (scoped tables must already exist)."""
    for label, sql in _CHECKS.items():
        bad = _rows(con, f"select * from ({sql}) limit 5")
        if bad:
            raise AppearanceBuildError(f"{year}: {label}: {bad}")


_ROWS_SQL = """
with games as (
    select game_id, min(game_date) as game_date from canon group by game_id
), listed as (
    select b.game_id, b.team_id, b.player_id, b.season_type_id, b.minutes, b.comment,
           s.player_id is not null as starter, 'box' as source,
           c.player_id is not null as canonical_played, c.min as canonical_minutes
    from box b
    left join canon c using (game_id, player_id, team_id)
    left join starters s using (game_id, player_id)
    union all
    select game_id, team_id, player_id, season_type_id, null, null, false, 'inactive', false, null
    from inactive
), pool as (
    select distinct team_id, player_id from listed
), team_games as (
    select distinct game_id, team_id, season_type_id from box
), inactive_games as (
    select distinct game_id, team_id from inactive
), absent as (
    select tg.game_id, tg.team_id, p.player_id, tg.season_type_id,
           ig.game_id is not null as roster_complete
    from team_games tg join pool p using (team_id)
    left join inactive_games ig on ig.game_id = tg.game_id and ig.team_id = tg.team_id
    anti join listed l
        on l.game_id = tg.game_id and l.team_id = tg.team_id and l.player_id = p.player_id
)
select l.game_id, g.game_date, l.team_id, l.player_id, l.season_type_id, l.source,
       l.minutes, l.comment, l.starter, l.canonical_played, l.canonical_minutes,
       null::boolean as roster_complete
from listed l join games g using (game_id)
union all
select a.game_id, g.game_date, a.team_id, a.player_id, a.season_type_id, 'absent',
       null, null, false, false, null, a.roster_complete
from absent a join games g using (game_id)
order by 1, 3, 4
"""

_EMPTY_INFO: dict[str, str | None] = dict.fromkeys(
    ("code", "reason", "category", "status", "severity")
)


def classify_row(
    row: Sequence[Any], comment_info: Mapping[str, dict[str, str | None]]
) -> dict[str, Any]:
    """Classify one listing row from ``_ROWS_SQL`` (see the module docstring)."""
    (
        game_id,
        game_date,
        team_id,
        player_id,
        season_type_id,
        source,
        minutes_text,
        comment,
        starter,
        canonical_played,
        canonical_minutes,
        roster_complete,
    ) = row
    info = _EMPTY_INFO
    minutes = None
    if source == "box":
        minutes = parse_minutes(minutes_text)
        info = comment_info[comment]
        if info["code"] is None:
            if canonical_played:
                if canonical_minutes is None:
                    raise AppearanceBuildError(
                        f"{game_id}/{player_id}: canonical row without minutes"
                    )
                if minutes is not None and abs(minutes - canonical_minutes) > MINUTES_TOLERANCE:
                    raise AppearanceBuildError(
                        f"{game_id}/{player_id}: box and canonical minutes disagree"
                    )
                status, listing = "played", "box_played"
            elif (minutes or 0.0) > 0:
                raise AppearanceBuildError(f"{game_id}/{player_id}: played without a canonical row")
            else:
                status, listing = "unknown", "box_zero_minutes"
        else:
            if (minutes or 0.0) > 0 or canonical_played:
                raise AppearanceBuildError(f"{game_id}/{player_id}: DNP comment with minutes")
            status, listing = str(info["status"]), f"box_{str(info['code']).lower()}"
    elif source == "inactive":
        status, listing = "unknown", "inactive_list"
    elif roster_complete:
        status, listing = "not_on_roster", "absent"
    else:
        status, listing = "unknown", "absent_unverified"
    if starter and status != "played":
        raise AppearanceBuildError(f"{game_id}/{player_id}: starter without playing evidence")
    legacy = contract_status(status)
    return {
        "game_id": game_id,
        "game_date": game_date,
        "season_type": SEASON_TYPES[season_type_id],
        "team_id": int(team_id),
        "player_id": int(player_id),
        "status": status,
        "contract_status": LISTING_CONTRACT.get(listing, legacy) if legacy == "unknown" else legacy,
        "listing": listing,
        "comment_code": info["code"],
        "reason": info["reason"],
        "reason_category": info["category"],
        "severity": info["severity"],
        "minutes": canonical_minutes if canonical_played else minutes,
        "minutes_gap": abs(minutes - canonical_minutes)
        if canonical_played and minutes is not None
        else 0.0,
        "canonical_played": bool(canonical_played),
        "started": bool(starter),
    }


COLUMNS = (
    ("season_end", "SMALLINT"),
    ("game_id", "VARCHAR"),
    ("game_date", "DATE"),
    ("season_type", "VARCHAR"),
    ("team_id", "BIGINT"),
    ("player_id", "BIGINT"),
    ("status", "VARCHAR"),
    ("contract_status", "VARCHAR"),
    ("listing", "VARCHAR"),
    ("comment_code", "VARCHAR"),
    ("reason", "VARCHAR"),
    ("reason_category", "VARCHAR"),
    ("severity", "VARCHAR"),
    ("minutes", "DOUBLE"),
    ("canonical_played", "BOOLEAN"),
    ("started", "BOOLEAN"),
    ("starter_source", "VARCHAR"),
    ("available_at", "VARCHAR"),
)


def build_season(
    con: duckdb.DuckDBPyConnection,
    year: int,
    paths: Mapping[str, Path],
    canonical_path: Path,
    available_at: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    for statement, path in zip(
        _LOAD_SQL, (paths["box"], paths["inactive"], canonical_path), strict=True
    ):
        con.execute(statement, [str(path)])
    for statement in _SCOPE_SQL:
        con.execute(statement)
    if year in POSITION_STARTER_SEASONS:
        con.execute(_POSITION_STARTERS)
        starter_source = "box_position"
    else:
        con.execute(_LINEUP_STARTERS, [str(paths["lineups"])])
        starter_source = "pbp_first_stint"
    _check_season(con, year)
    comment_info = {
        comment: classify_comment(comment)
        for (comment,) in _rows(con, "select distinct comment from box")
    }
    rows = []
    gaps = []
    for raw in _rows(con, _ROWS_SQL):
        row = classify_row(raw, comment_info)
        gap = row.pop("minutes_gap")
        if gap > MINUTES_AUDIT:
            gaps.append(gap)
        row.update(season_end=year, starter_source=starter_source, available_at=available_at)
        rows.append(row)
    canonical_rows = _rows(con, "select count(*) from canon")[0][0]
    canonical_played = sum(row["canonical_played"] for row in rows)
    played = sum(row["status"] == "played" for row in rows)
    if not canonical_played == played == canonical_rows:
        raise AppearanceBuildError(f"{year}: played rows do not reconcile with the canonical logs")
    keys = {(row["game_id"], row["team_id"], row["player_id"]) for row in rows}
    if len(keys) != len(rows):
        raise AppearanceBuildError(f"{year}: duplicate (game, team, player) rows in the output")
    listed = [(row["game_id"], row["player_id"]) for row in rows if row["listing"] in _LISTED]
    if len(set(listed)) != len(listed):
        raise AppearanceBuildError(f"{year}: a player is listed twice in one game")
    team_games = _rows(con, "select count(*) from (select distinct game_id, team_id from box)")[0][
        0
    ]
    audit = {
        "games_by_type": {
            SEASON_TYPES[kind]: count
            for kind, count in _rows(
                con,
                "select season_type_id, count(distinct game_id) from box group by 1 order by 1",
            )
        },
        "team_games": team_games,
        "excluded_out_of_scope_rows": dict(
            zip(
                ("box", "inactive", "canonical"),
                _rows(
                    con,
                    "select (select count(*) from box_all) - (select count(*) from box), "
                    "(select count(*) from inactive_all) - (select count(*) from inactive), "
                    "(select count(*) from canon_all) - (select count(*) from canon)",
                )[0],
                strict=True,
            )
        ),
        "team_games_with_inactive_list": _rows(
            con, "select count(*) from (select distinct game_id, team_id from inactive)"
        )[0][0],
        "starter_source": starter_source,
        "canonical_rows": canonical_rows,
        "canonical_positive_minute_rows": _rows(con, "select count(*) from canon where min > 0")[0][
            0
        ],
        "played_rows": played,
        "played_rows_reconciled": canonical_played,
        "box_canonical_minutes_gaps": {
            "rows_over_audit_threshold": len(gaps),
            "max_minutes": round(max(gaps, default=0.0), 4),
        },
        "silent_drops": canonical_rows - canonical_played,
        "status_counts": dict(sorted(Counter(row["status"] for row in rows).items())),
        "contract_status_counts": dict(
            sorted(Counter(row["contract_status"] for row in rows).items())
        ),
        "listing_counts": dict(sorted(Counter(row["listing"] for row in rows).items())),
        "reason_categories": dict(
            sorted(
                Counter(str(row["reason_category"]) for row in rows if row["comment_code"]).items()
            )
        ),
    }
    return rows, audit


def _write_parquet(rows: Sequence[dict[str, Any]], path: Path) -> None:
    """Write typed parquet through NDJSON, so NULL and the empty string stay distinct."""
    staging = path.with_suffix(".ndjson")
    with staging.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps({name: row[name] for name, _ in COLUMNS}, default=str) + "\n")
    columns = "{" + ", ".join(f"'{name}': '{kind}'" for name, kind in COLUMNS) + "}"
    with duckdb.connect() as con:
        con.execute(
            f"copy (select * from read_json(?, format = 'newline_delimited', columns = {columns}) "
            "order by season_end, game_id, team_id, player_id) "
            f"to '{path}' (format parquet, compression zstd)",
            [str(staging)],
        )
    staging.unlink()


def build(
    capture_dir: Path,
    canonical_logs: Mapping[int, Path],
    output: Path,
    *,
    pins: Mapping[int, Mapping[str, tuple[str, int, int]]] = PINS,
) -> dict[str, Any]:
    """Build the sidecar into a new ``output`` directory and return its manifest."""
    if output.exists():
        raise AppearanceBuildError(f"output already exists: {output}")
    capture_manifest = verify_capture(capture_dir, pins)
    years = sorted(pins)
    if sorted(canonical_logs) != years:
        raise AppearanceBuildError(f"canonical logs must cover exactly {years}")
    available = max(_utc(entry["retrieved_at"]) for entry in capture_manifest["artifacts"])
    available_at = available.isoformat()
    staging = output.with_name(f".{output.name}.staging-{os.getpid()}")
    staging.mkdir(parents=True)
    try:
        rows: list[dict[str, Any]] = []
        seasons: dict[str, Any] = {}
        with duckdb.connect() as con:
            for year in years:
                paths = {kind: capture_dir / asset(kind, year)[0] for kind in pins[year]}
                season_rows, audit = build_season(
                    con, year, paths, canonical_logs[year], available_at
                )
                rows.extend(season_rows)
                seasons[str(year)] = audit
        last_game = max(row["game_date"] for row in rows)
        if available.date() <= date.fromisoformat(str(last_game)):
            raise AppearanceBuildError("capture clock is not after the last game: not postgame")
        path = staging / "appearances.parquet"
        _write_parquet(rows, path)
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        manifest = {
            "schema_version": 1,
            "issue": 670,
            "version": VERSION,
            "built_utc": datetime.now(UTC).isoformat(),
            "available_at": available_at,
            "evidence": "postgame_official_box_and_inactive_list",
            "capture_manifest_sha256": _sha256((capture_dir / "manifest.json").read_bytes()),
            "inputs": {
                **{
                    entry["name"]: {
                        "sha256": entry["sha256"],
                        "release_asset_id": entry["release_asset_id"],
                    }
                    for entry in capture_manifest["artifacts"]
                },
                **{
                    f"canonical_logs_{year}": {
                        "path": str(log_path),
                        "sha256": _sha256(log_path.read_bytes()),
                    }
                    for year, log_path in sorted(canonical_logs.items())
                },
            },
            "outputs": {
                "appearances.parquet": {"sha256": _sha256(path.read_bytes()), "rows": len(rows)}
            },
            "seasons": seasons,
        }
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", "utf-8")
        manifest_path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    staging.rename(output)
    return manifest


def _log_arg(value: str) -> tuple[int, Path]:
    year, _, path = value.partition("=")
    return int(year), Path(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    capture_cmd = commands.add_parser("capture", help="download the pinned SportsDataverse assets")
    capture_cmd.add_argument("destination", type=Path)
    build_cmd = commands.add_parser("build", help="build the sidecar into a new directory")
    build_cmd.add_argument("capture_dir", type=Path)
    build_cmd.add_argument("output", type=Path)
    build_cmd.add_argument(
        "--log",
        action="append",
        type=_log_arg,
        required=True,
        metavar="YEAR=PATH",
        help="canonical player_game_logs.parquet for a season (ending year)",
    )
    args = parser.parse_args(argv)
    if args.command == "capture":
        result = capture(args.destination)
    else:
        result = build(args.capture_dir, dict(args.log), args.output)
    print(
        json.dumps(
            result if args.command == "build" else {"artifacts": len(result["artifacts"])},
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
