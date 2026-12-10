"""Era-1 historical box-score tail ingest: SportsDataverse ESPN player/team boxes, 1993-94..1995-96 (#492).

This is the verified pre-1996 segment of the Era-1 archive (see
``docs/research/pre-1996-box-source-audit.md``): the only free, GitHub-mirror
game-level box source reaching before 1996-97. Seasons 1946-47..1992-93 have
no such mirror; they require the maintainer-run official-NBA capture route
documented in the audit (``scripts/capture_era1_nba_stats.py``) or a licensed
dataset. Nothing here fabricates the missing segment.

Rights posture, unchanged from the project ledger: private noncommercial
research storage under ``data/raw/``, SHA-256 pinned, zero redistribution.
Removing segments: capture writes only into a fresh destination directory.

Canonicalization preserves source keys (ESPN ``athlete_id``/``game_id``)
alongside any resolved NBA ``person_id``; unresolved athletes keep a NULL
``person_id`` and are excluded from cross-era joins by construction. ESPN
plus/minus in these files is the placeholder string ``'0'`` on every played
row, so canonical ``plus_minus`` is NULL for those seasons (raw retained).

Player crosswalk: exact normalized-name match against the pinned NBA player
index (swar/nba_api static list, MIT client package), ambiguous duplicates
disambiguated only by membership in the Bill Mill 1996-2001 ``player_id``
set (same id space, verified), and a middle-initial-dropped name variant.
Weaker matches stay unresolved - names alone never guess a person.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import duckdb

SDV_REPO = "sportsdataverse/sportsdataverse-data"
RELEASE_BASE = f"https://github.com/{SDV_REPO}/releases/download"
INDEX_URL = "https://raw.githubusercontent.com/swar/nba_api/master/src/nba_api/stats/library/data.py"
INDEX_NAME = "nba_api_players_data.py"
# (sha256, size_bytes, release_asset_id) per ending year.
PLAYER_INDEX_PIN = (
    "656d716226ad3a9a466698298a2c8f44d762a09e0d7b8faf62af0109fd959502",
    374_253,
)
ESPN_BOX_PINS: dict[int, dict[str, tuple[str, int, int]]] = {
    1994: {
        "player": ("72a8d9750c704b170189ecdc32e88e01555693f36fa681dd76410fadc8105a20", 391_598, 634646421),
        "team": ("587b04f00ca7743aa79d0cf9cdd519160c410a4e79f4289092d29024317c3723", 109_162, 634645534),
    },
    1995: {
        "player": ("350b2bedcf1f72d6ad055b6db53408df05fa6dba037f624d959ef6b619b0047f", 394_643, 634697636),
        "team": ("9e4d92b5713bcbbff2b5053be3335d85b7a25046b57d3da92989ade4521ad763", 112_020, 634696878),
    },
    1996: {
        "player": ("dd0c6b6a8bb78e0afb4c768ce94a068bce191bad5fc42268f4d36750ac8c9836", 421_716, 634760523),
        "team": ("dcd86b0593c7915ade09ef1a9d143e8fa3c8e600633a38a38e39758f4f579547", 111_617, 634759738),
    },
}
ESPN_SEASON_TYPES = {2: "regular", 3: "playoffs"}
STAT_COLUMNS = (
    "field_goals_made", "field_goals_attempted", "three_point_field_goals_made",
    "three_point_field_goals_attempted", "free_throws_made", "free_throws_attempted",
    "offensive_rebounds", "defensive_rebounds", "rebounds", "assists", "steals",
    "blocks", "turnovers", "fouls", "points",
)
CANONICAL_STATS = {
    "field_goals_made": "fgm", "field_goals_attempted": "fga",
    "three_point_field_goals_made": "fg3m", "three_point_field_goals_attempted": "fg3a",
    "free_throws_made": "ftm", "free_throws_attempted": "fta",
    "offensive_rebounds": "oreb", "defensive_rebounds": "dreb", "rebounds": "reb",
    "assists": "ast", "steals": "stl", "blocks": "blk", "turnovers": "tov",
    "fouls": "pf", "points": "pts",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fetch(url: str, *, timeout: int = 120) -> bytes:
    request = Request(url, headers={"User-Agent": "basketball-intelligence-lab-historical-box/492"})
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed GitHub hosts above
        return response.read()


def box_url(kind: str, ending_year: int) -> tuple[str, str]:
    tag = "espn_nba_player_boxscores" if kind == "player" else "espn_nba_team_boxscores"
    stem = "player_box" if kind == "player" else "team_box"
    name = f"{stem}_{ending_year}.parquet"
    return name, f"{RELEASE_BASE}/{tag}/{name}"


def capture_historical_box(
    destination: Path,
    *,
    pins: dict[int, dict[str, tuple[str, int, int]]] = ESPN_BOX_PINS,
    index_pin: tuple[str, int] = PLAYER_INDEX_PIN,
    index_url: str = INDEX_URL,
    fetch: Callable[[str], bytes] = _fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Download and verify the pinned ESPN box files + player index into ``destination``.

    Writes ``manifest.json``; refuses a non-empty destination.
    """
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f"destination is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    artifacts: list[dict[str, Any]] = []

    def keep(name: str, url: str, sha256: str, size: int, asset_id: int | None) -> None:
        data = fetch(url)
        if len(data) != size or _sha256(data) != sha256:
            raise ValueError(f"pinned bytes mismatch for {name}: {len(data)} bytes, sha256 {_sha256(data)}")
        (destination / name).write_bytes(data)
        artifacts.append({
            "name": name, "url": url, "sha256": sha256, "size_bytes": size,
            "release_asset_id": asset_id, "retrieved_at": now().isoformat(),
        })

    for ending_year, kinds in sorted(pins.items()):
        for kind, (sha256, size, asset_id) in sorted(kinds.items()):
            name, url = box_url(kind, ending_year)
            keep(name, url, sha256, size, asset_id)
    keep(INDEX_NAME, index_url, index_pin[0], index_pin[1], None)
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "issue": 492,
        "source": f"github.com/{SDV_REPO} (espn_nba_player_boxscores, espn_nba_team_boxscores) + swar/nba_api player index",
        "attribution": "ESPN via SportsDataverse; NBA player index via swar/nba_api",
        "use": "private noncommercial research; zero redistribution (ADR-0051)",
        "captured_at": now().isoformat(),
        "artifacts": artifacts,
    }
    (destination / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def parse_player_index(text: str) -> list[tuple[int, str, str, str]]:
    """Parse the index ``players = [[id, last, first, full, active], ...]`` without executing it."""
    match = re.search(r"^players = \[(.*?)^\]", text, re.S | re.M)
    if not match:
        raise ValueError("player index list not found")
    rows = ast.literal_eval("[" + match.group(1) + "]")
    return [(int(pid), str(last), str(first), str(full)) for pid, last, first, full, *_ in rows]


_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def normalize_name(name: str, *, drop_initials: bool = False) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    tokens = [t for t in re.sub(r"[^a-z ]", " ", ascii_name).split() if t not in _SUFFIXES]
    if drop_initials:
        tokens = [t for t in tokens if len(t) > 1]
    return " ".join(tokens)


def build_crosswalk(
    athletes: Iterable[tuple[int, str]],
    index: Sequence[tuple[int, str, str, str]],
    overlap_ids: set[int],
) -> dict[int, tuple[int | None, str]]:
    """Athlete-id -> (person_id | None, match_status). Deterministic tiers only; see module doc."""
    by_name: dict[str, set[int]] = defaultdict(set)
    by_name_no_initials: dict[str, set[int]] = defaultdict(set)
    for pid, last, first, full in index:
        by_name[normalize_name(full)].add(pid)
        by_name[normalize_name(f"{first} {last}")].add(pid)
        by_name_no_initials[normalize_name(full, drop_initials=True)].add(pid)
        by_name_no_initials[normalize_name(f"{first} {last}", drop_initials=True)].add(pid)

    def resolve(ids: set[int]) -> tuple[int | None, bool]:
        if len(ids) == 1:
            return next(iter(ids)), True
        overlapped = ids & overlap_ids
        if len(overlapped) == 1:
            return next(iter(overlapped)), True
        return None, False

    out: dict[int, tuple[int | None, str]] = {}
    for athlete_id, display_name in athletes:
        pid, ok = resolve(by_name.get(normalize_name(display_name), set()))
        if ok:
            out[athlete_id] = (pid, "exact_single")
            continue
        if by_name.get(normalize_name(display_name)):
            out[athlete_id] = (None, "ambiguous_unresolved")
            continue
        pid, ok = resolve(by_name_no_initials.get(normalize_name(display_name, drop_initials=True), set()))
        out[athlete_id] = (pid, "name_variant_initial_dropped") if ok else (None, "unresolved")
    return out


def billmill_overlap_ids(player_log_paths: Sequence[Path]) -> set[int]:
    """Distinct NBA player ids in Bill Mill player_game_logs (the overlap anchor set)."""
    ids: set[int] = set()
    with duckdb.connect() as con:
        for path in player_log_paths:
            ids |= {
                int(r[0])
                for r in con.execute(
                    f"SELECT DISTINCT CAST(player_id AS BIGINT) FROM read_parquet('{path}')"
                ).fetchall()
            }
    return ids


def _reconcile(con: duckdb.DuckDBPyConnection, player_path: Path, team_path: Path) -> dict[str, Any]:
    """Player-summed vs team-box totals per game; mismatch counts per stat."""
    # team_box.total_rebounds disagrees with its own oreb+dreb in these files, while
    # player sums match team oreb/dreb exactly; compare rebounds against oreb+dreb.
    team_cols = {
        "field_goals_made": "t.field_goals_made", "field_goals_attempted": "t.field_goals_attempted",
        "three_point_field_goals_made": "t.three_point_field_goals_made",
        "three_point_field_goals_attempted": "t.three_point_field_goals_attempted",
        "free_throws_made": "t.free_throws_made", "free_throws_attempted": "t.free_throws_attempted",
        "offensive_rebounds": "t.offensive_rebounds", "defensive_rebounds": "t.defensive_rebounds",
        "rebounds": "(t.offensive_rebounds + t.defensive_rebounds)", "assists": "t.assists",
        "steals": "t.steals", "blocks": "t.blocks", "turnovers": "t.turnovers",
        "fouls": "t.fouls", "points": "t.team_score",
    }
    mismatches: dict[str, int] = {}
    for stat, team_col in team_cols.items():
        row = con.execute(
            f"""
            SELECT count(*) FROM read_parquet('{team_path}') t
            WHERE EXISTS (
              SELECT 1 FROM read_parquet('{player_path}') p
              WHERE p.game_id = t.game_id AND p.team_id = t.team_id AND NOT coalesce(p.did_not_play, false)
            ) AND coalesce({team_col}, -1) != (
              SELECT coalesce(sum(p.{stat}), 0) FROM read_parquet('{player_path}') p
              WHERE p.game_id = t.game_id AND p.team_id = t.team_id AND NOT coalesce(p.did_not_play, false)
            )
            """
        ).fetchone()
        mismatches[CANONICAL_STATS[stat]] = int(row[0]) if row else 0
    return mismatches


def canonicalize(
    raw_dir: Path,
    out_dir: Path,
    *,
    overlap_ids: set[int],
) -> dict[str, Any]:
    """Canonicalize every ``player_box_YYYY.parquet`` in ``raw_dir`` into ``out_dir``.

    Writes ``historical_box_player.parquet``, ``player_crosswalk.parquet`` and
    ``report.json``. Refuses a non-empty ``out_dir``.
    """
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError(f"output directory is not empty: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    index = parse_player_index((raw_dir / INDEX_NAME).read_text(encoding="utf-8"))
    frames: list[str] = []
    seasons_report: dict[str, Any] = {}
    crosswalk_rows: list[tuple[int, str, int | None, str]] = []
    with duckdb.connect() as con:
        con.execute("SET TimeZone='UTC'")
        for player_path in sorted(raw_dir.glob("player_box_*.parquet")):
            ending = int(player_path.stem.rsplit("_", 1)[1])
            start = ending - 1
            athletes = con.execute(
                f"SELECT DISTINCT athlete_id, athlete_display_name FROM read_parquet('{player_path}')"
            ).fetchall()
            xwalk = build_crosswalk(((int(a), str(n)) for a, n in athletes), index, overlap_ids)
            crosswalk_rows += [
                (aid, name, pid, status)
                for (aid, name), (pid, status) in zip(
                    ((int(a), str(n)) for a, n in athletes),
                    (xwalk[int(a)] for a, _n in athletes),
                )
            ]
            pm_placeholder = con.execute(
                f"SELECT count(*) FROM read_parquet('{player_path}') "
                "WHERE NOT coalesce(did_not_play, false) AND CAST(plus_minus AS VARCHAR) <> '0'"
            ).fetchone()[0] == 0
            con.execute("CREATE TEMP TABLE xw (athlete_id BIGINT, person_id BIGINT, match_status VARCHAR)")
            con.executemany(
                "INSERT INTO xw VALUES (?, ?, ?)",
                [(aid, pid, status) for aid, (pid, status) in xwalk.items()],
            )
            stat_select = ", ".join(
                f"p.{src} AS {CANONICAL_STATS[src]}" for src in STAT_COLUMNS
            )
            view = f"canon_{ending}"
            con.execute(
                f"""
                CREATE TEMP TABLE {view} AS
                SELECT {start} AS season_start_year,
                       CASE p.season_type WHEN 2 THEN 'regular' WHEN 3 THEN 'playoffs' END AS season_type,
                       CAST(p.game_date AS DATE) AS game_date,
                       CAST(p.game_id AS BIGINT) AS espn_game_id,
                       CAST(p.athlete_id AS BIGINT) AS athlete_id,
                       p.athlete_display_name AS athlete_name,
                       xw.person_id AS person_id,
                       xw.match_status AS person_match_status,
                       CAST(p.team_id AS INTEGER) AS team_id_espn,
                       p.team_abbreviation AS team_abbr,
                       CAST(p.opponent_team_id AS INTEGER) AS opp_team_id_espn,
                       p.opponent_team_abbreviation AS opp_team_abbr,
                       p.home_away AS home_away,
                       CAST(p.starter AS BOOLEAN) AS starter,
                       CAST(coalesce(p.did_not_play, false) AS BOOLEAN) AS did_not_play,
                       CAST(p.minutes AS DOUBLE) AS minutes,
                       {stat_select},
                       CAST(p.plus_minus AS VARCHAR) AS plus_minus_raw,
                       {'NULL' if pm_placeholder else 'TRY_CAST(p.plus_minus AS DOUBLE)'} AS plus_minus
                FROM read_parquet('{player_path}') p
                LEFT JOIN xw ON xw.athlete_id = CAST(p.athlete_id AS BIGINT)
                """
            )
            frames.append(f"SELECT * FROM {view}")
            games = con.execute(
                f"SELECT season_type, count(DISTINCT game_id), count(*) FROM read_parquet('{player_path}') GROUP BY 1"
            ).fetchall()
            team_path = raw_dir / f"team_box_{ending}.parquet"
            # Player file, not team file: team_box_1996 omits Vancouver entirely.
            n_teams = con.execute(
                f"SELECT count(DISTINCT team_id) FROM read_parquet('{player_path}')"
            ).fetchone()[0]
            played = con.execute(
                f"SELECT count(*) FROM read_parquet('{player_path}') WHERE NOT coalesce(did_not_play, false)"
            ).fetchone()[0]
            seasons_report[str(start)] = {
                "ending_year": ending,
                "games_by_type": {
                    ESPN_SEASON_TYPES.get(int(t), str(t)): int(g) for t, g, _ in games
                },
                "rows": int(sum(r for _, _, r in games)),
                "played_rows": int(played),
                "teams": int(n_teams),
                "expected_regular_games_82_game_schedule": int(n_teams * 82 // 2),
                "plus_minus_placeholder_all_zero": bool(pm_placeholder),
                "team_total_mismatches": _reconcile(con, player_path, team_path),
            }
            con.execute("DROP TABLE xw")
        union = " UNION ALL ".join(frames)
        con.execute(f"COPY ({union}) TO '{out_dir / 'historical_box_player.parquet'}' (FORMAT PARQUET)")
        con.execute(
            "CREATE TEMP TABLE crosswalk (athlete_id BIGINT, athlete_name VARCHAR, person_id BIGINT, match_status VARCHAR)"
        )
        con.executemany("INSERT INTO crosswalk VALUES (?, ?, ?, ?)", crosswalk_rows)
        con.execute(
            f"COPY (SELECT * FROM crosswalk) TO '{out_dir / 'player_crosswalk.parquet'}' (FORMAT PARQUET)"
        )
    by_status: dict[str, int] = defaultdict(int)
    for _aid, _name, _pid, status in crosswalk_rows:
        by_status[status] += 1
    report = {
        "schema_version": 1,
        "issue": 492,
        "seasons": seasons_report,
        "crosswalk_athletes_by_status": dict(sorted(by_status.items())),
        "crosswalk_athletes_total": len(crosswalk_rows),
        "notes": [
            "Era-1 segment covered: 1993-94..1995-96 only; 1946-47..1992-93 requires the maintainer NBA capture route (see audit).",
            "plus_minus is NULL where the source stores the placeholder '0' on every played row (raw kept in plus_minus_raw).",
            "Unresolved athletes keep person_id NULL and are excluded from cross-era joins by construction.",
        ],
    }
    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    cap = sub.add_parser("capture", help="download + verify pinned ESPN box files and player index")
    cap.add_argument("destination", type=Path)
    can = sub.add_parser("canonicalize", help="canonicalize captured files (+ Bill Mill overlap logs)")
    can.add_argument("raw_dir", type=Path)
    can.add_argument("out_dir", type=Path)
    can.add_argument("--overlap-logs", type=Path, nargs="+", required=True,
                     help="Bill Mill player_game_logs.parquet files supplying the person_id overlap set")
    args = parser.parse_args(argv)
    if args.action == "capture":
        manifest = capture_historical_box(args.destination)
        print(json.dumps({"captured_at": manifest["captured_at"], "artifacts": len(manifest["artifacts"])}))
    else:
        report = canonicalize(
            args.raw_dir, args.out_dir, overlap_ids=billmill_overlap_ids(list(args.overlap_logs))
        )
        print(json.dumps(report["crosswalk_athletes_by_status"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
