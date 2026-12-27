"""Official NBA Stats preseason player box-score capture and builder (#938, ADR-0141).

Captures ``stats.nba.com/stats/leaguegamelog?SeasonType=Pre+Season&LeagueID=00&PlayerOrTeam=P``
for specified seasons (ending years, e.g. ``2003,2004,2005,2020,2027``) via ``maintainer_capture``
and builds ``box.parquet`` + ``game.parquet`` matching ``stats-mirror``'s exact schema so
``bil.evaluation.preseason_938`` can consume official NBA.com preseason logs directly.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import pilot_sources as ps
from bil.data.espn_box_crosswalk import NBA_TEAM_IDS
from bil.data.local_capture import PoliteClient, fetcher_for_transport, object_path
from bil.data.maintainer_capture import (
    CaptureRequest,
    check_interval,
    first_valid_observations,
    guard,
    run_capture,
)

VERSION = "preseason-nba-stats-938-v1"
ENDPOINT = "https://stats.nba.com/stats/leaguegamelog"
DEFAULT_SEASONS = (2003, 2004, 2005, 2020, 2027)
NBA_IDS = frozenset(int(t) for t in NBA_TEAM_IDS.values())


def season_string(season_end: int) -> str:
    return f"{season_end - 1}-{season_end % 100:02d}"


def preseason_url(season_end: int) -> str:
    params = {
        "Counter": 0,
        "DateFrom": "",
        "DateTo": "",
        "Direction": "ASC",
        "LeagueID": "00",
        "PlayerOrTeam": "P",
        "Season": season_string(season_end),
        "SeasonType": "Pre Season",
        "Sorter": "DATE",
    }
    return f"{ENDPOINT}?{urlencode(params)}"


REQUIRED_HEADERS = frozenset(
    {
        "PLAYER_ID",
        "PLAYER_NAME",
        "TEAM_ID",
        "GAME_ID",
        "GAME_DATE",
        "MATCHUP",
        "MIN",
        "FGM",
        "FGA",
        "FG3M",
        "FG3A",
        "FTM",
        "FTA",
        "OREB",
        "DREB",
        "AST",
        "STL",
        "BLK",
        "TOV",
        "PF",
        "PTS",
        "PLUS_MINUS",
    }
)


def validate_preseason_payload(payload: bytes) -> tuple[bool, str | None]:
    try:
        parsed = json.loads(payload)
    except ValueError as exc:
        return False, f"invalid JSON: {exc}"
    if not isinstance(parsed, dict):
        return False, "payload is not a JSON object"
    sets = parsed.get("resultSets")
    if not isinstance(sets, list):
        return False, "missing resultSets"
    found = next(
        (s for s in sets if isinstance(s, dict) and s.get("name") == "LeagueGameLog"), None
    )
    if found is None:
        return False, "missing LeagueGameLog result set"
    headers = found.get("headers")
    rows = found.get("rowSet")
    if not isinstance(headers, list) or not isinstance(rows, list):
        return False, "malformed LeagueGameLog headers/rowSet"
    missing = sorted(REQUIRED_HEADERS - set(headers))
    if missing:
        return False, f"missing required headers: {', '.join(missing)}"
    return True, None


def preseason_requests(seasons: Sequence[int]) -> list[CaptureRequest]:
    return [
        CaptureRequest(
            key=f"preseason_P_{season_string(y)}",
            url=preseason_url(y),
            validator=validate_preseason_payload,
            meta={"season_end": int(y)},
        )
        for y in seasons
    ]


def _int_or_none(val: Any) -> int | None:
    if val is None or val == "":
        return None
    return int(round(float(val)))


def _float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    return float(val)


def _side(matchup: Any) -> str | None:
    text = str(matchup or "")
    if " vs. " in text:
        return "home"
    if " @ " in text:
        return "away"
    return None


def parse_season_rows(
    payload: Mapping[str, Any], season_end: int
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    sets = payload.get("resultSets") or []
    table = next(s for s in sets if s.get("name") == "LeagueGameLog")
    headers = list(table["headers"])
    prefix = f"001{(season_end - 1) % 100:02d}"
    out: list[dict[str, Any]] = []
    dates: dict[str, str] = {}
    seen: set[tuple[str, int]] = set()
    for raw in table["rowSet"]:
        row = dict(zip(headers, raw, strict=True))
        team_id = _int_or_none(row.get("TEAM_ID"))
        if team_id not in NBA_IDS:
            continue
        game_id = str(row.get("GAME_ID") or "").strip().zfill(10)
        if not game_id.startswith(prefix):
            continue
        player_id = _int_or_none(row.get("PLAYER_ID"))
        if player_id is None:
            continue
        key = (game_id, player_id)
        if key in seen:
            raise ValueError(f"{season_end}: duplicate player-game row {key}")
        seen.add(key)
        minutes = _float_or_none(row.get("MIN"))
        played_ms = round((minutes or 0.0) * 60_000)
        out.append(
            {
                "game_id": game_id,
                "season_end": int(season_end),
                "side": _side(row.get("MATCHUP")),
                "team_id": team_id,
                "player_id": player_id,
                "player": str(row.get("PLAYER_NAME") or ""),
                "position": None,
                "comment": None,
                "played_ms": played_ms,
                "field_goals_made": _int_or_none(row.get("FGM")),
                "field_goals_attempted": _int_or_none(row.get("FGA")),
                "threes_made": _int_or_none(row.get("FG3M")),
                "threes_attempted": _int_or_none(row.get("FG3A")),
                "free_throws_made": _int_or_none(row.get("FTM")),
                "free_throws_attempted": _int_or_none(row.get("FTA")),
                "offensive_rebounds": _int_or_none(row.get("OREB")),
                "defensive_rebounds": _int_or_none(row.get("DREB")),
                "assists": _int_or_none(row.get("AST")),
                "steals": _int_or_none(row.get("STL")),
                "blocks": _int_or_none(row.get("BLK")),
                "turnovers": _int_or_none(row.get("TOV")),
                "fouls": _int_or_none(row.get("PF")),
                "points": _int_or_none(row.get("PTS")),
                "plus_minus": _float_or_none(row.get("PLUS_MINUS")),
            }
        )
        gdate = str(row.get("GAME_DATE") or "")[:10]
        if gdate:
            dates[game_id] = gdate
    return out, dates


def build(store: Path, box_schema_ref: Path, out: Path) -> dict[str, Any]:
    obs = first_valid_observations(store)
    if not obs:
        raise ValueError(f"no valid preseason observations in {store}")
    rows: list[dict[str, Any]] = []
    dates: dict[str, str] = {}
    inputs: dict[str, str] = {}
    for key, rec in sorted(obs.items()):
        season_end = int(rec["season_end"])
        obj = object_path(store, str(rec["sha256"]))
        payload = json.loads(obj.read_bytes())
        season_rows, season_dates = parse_season_rows(payload, season_end)
        rows.extend(season_rows)
        dates.update(season_dates)
        inputs[key] = str(rec["sha256"])
    out.mkdir(parents=True)
    schema = pq.read_schema(box_schema_ref)
    empty = dict.fromkeys(schema.names)
    pq.write_table(
        pa.Table.from_pylist([empty | r for r in rows], schema=schema),
        out / "box.parquet",
        compression="zstd",
    )
    games = sorted(dates)
    pq.write_table(
        pa.table({"game_id": games, "game_date": [dates[g] for g in games]}),
        out / "game.parquet",
    )
    games_by_season: dict[int, set[str]] = {}
    for r in rows:
        games_by_season.setdefault(int(r["season_end"]), set()).add(str(r["game_id"]))
    manifest = {
        "version": VERSION,
        "attribution": "NBA.com (stats.nba.com LeagueGameLog Pre Season)",
        "inputs": inputs,
        "outputs": {n: ps.sha256_file(out / n) for n in ("box.parquet", "game.parquet")},
        "rows": len(rows),
        "rows_by_season": dict(sorted(Counter(int(r["season_end"]) for r in rows).items())),
        "unique_games_by_season": {
            season_end: len(gids) for season_end, gids in sorted(games_by_season.items())
        },
        "built_at": ps.utc_now(),
    }
    ps.write_json(out / "manifest.json", manifest)
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Official NBA Stats preseason box scores (#938).")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="maintainer-run preseason capture (stats.nba.com)")
    cap.add_argument("store", type=Path)
    cap.add_argument(
        "--seasons",
        default=",".join(str(s) for s in DEFAULT_SEASONS),
        help="comma-separated ending years (e.g. 2003,2004,2005,2020,2027)",
    )
    cap.add_argument("--min-interval", type=float, default=2.0)
    cap.add_argument("--transport", choices=("urllib", "urlsession"), default="urllib")
    cap.add_argument("--confirm-maintainer-run", action="store_true")

    bld = sub.add_parser("build", help="offline: build box.parquet and game.parquet")
    bld.add_argument("store", type=Path)
    bld.add_argument("box", type=Path, help="reference stats-mirror box.parquet for schema")
    bld.add_argument("out", type=Path)

    args = parser.parse_args(argv)
    if args.command == "capture":
        guard(os.environ, args.confirm_maintainer_run, what="#938 Preseason")
        check_interval(args.min_interval)
        seasons = [int(s.strip()) for s in args.seasons.split(",") if s.strip()]
        manifest = run_capture(
            args.store,
            preseason_requests(seasons),
            client=PoliteClient(
                fetcher=fetcher_for_transport(args.transport), min_interval=args.min_interval
            ),
            version=VERSION,
            attribution="NBA.com",
            max_requests=len(seasons) + 5,
            confirmed=args.confirm_maintainer_run,
            log=sys.stderr,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0 if manifest["stop_reason"] != "consecutive_failures" else 2
    manifest = build(args.store, args.box, args.out)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
