"""Maintainer-run per-game player tracking and hustle box score capture (#672, ADR-0051).

Two official NBA Stats endpoints are captured, one request per game each:

* ``boxscoreplayertrackv3`` (Second Spectrum per-game player tracking: speed, distance,
  touches, passes, secondary and free-throw assists, rebound chances, contested and
  uncontested FG, and FG defended at the rim);
* ``boxscorehustlev2`` (contested shots, deflections, charges drawn, screen assists, loose
  balls recovered and box-outs).

The #672 audit found that no permitted mirror archives these tables at player-game grain.
SportsDataverse publishes only season totals (``nba_stats_hustle``,
``nba_stats_leaguedash``), and Shufinskiy publishes neither (see
``docs/research/boxscore-tracking-hustle-capture.md``). The capture therefore follows the
ADR-0051 rule: agents write and offline-test the collector, and the maintainer runs it.
``capture`` refuses to make a request unless ``BIL_MAINTAINER_CAPTURE=1`` is set **and**
``--confirm-maintainer-run`` is passed.

Store layout (a dedicated private directory, e.g. ``data/raw/boxscore-tracking-672/``):

* ``objects/<sha256[:2]>/<sha256>.json``: the exact response bytes, immutable (mode 0444);
* ``captures/<UTC stamp>/observations.jsonl``: one line per attempt, appended and flushed as
  the run goes, so an interrupted run keeps its receipts;
* ``captures/<UTC stamp>/manifest.json``: the run summary, written when the run stops.

Re-running is resumable. A ``(endpoint, game_id)`` pair with a valid observation in any
earlier run is skipped. Failures stay in their run's log and are retried only by a later run,
which records a new attempt. Nothing is back-dated or overwritten.

``build`` (offline) turns the first valid observation per pair into one row per
``(game_id, person_id)``. Each row carries ``game_date`` and the ``observed_utc`` of both
endpoints. :func:`rows_as_of` applies the project clock: a row is usable at an origin only
if ``game_date < origin_date`` and, when an origin instant is given, both observations were
made before that instant. Back-captured seasons are therefore a retrospective,
capture-bound tier (values as served in December 2026, after any NBA revision), not a
contemporaneous one.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import isfinite
from pathlib import Path
from typing import Any, TextIO

from bil.data.local_capture import (
    PoliteClient,
    _fetch_and_store,
    _iso_utc,
    _utc_stamp,
    fetcher_for_transport,
    object_path,
)

VERSION = "boxscore-tracking-capture-672-v1"
ATTRIBUTION = "NBA.com"
STATS_BASE = "https://stats.nba.com/stats"
GAME_ID_RE = re.compile(r"^\d{10}$")
DEFAULT_PREFIXES = ("002", "004")  # regular season and playoffs (the warehouse's eligible set)
DEFAULT_MIN_INTERVAL = 2.5
DEFAULT_MAX_REQUESTS = 2500
DEFAULT_MAX_CONSECUTIVE_FAILURES = 5
PILOT_GAMES = 3
REQUIRED_ENV = "BIL_MAINTAINER_CAPTURE"


@dataclass(frozen=True)
class Endpoint:
    key: str
    path: str
    root: str
    prefix: str
    fields: tuple[str, ...]


TRACK = Endpoint(
    key="track",
    path="boxscoreplayertrackv3",
    root="boxScorePlayerTrack",
    prefix="trk_",
    fields=(
        "speed",
        "distance",
        "reboundChancesOffensive",
        "reboundChancesDefensive",
        "reboundChancesTotal",
        "touches",
        "secondaryAssists",
        "freeThrowAssists",
        "passes",
        "assists",
        "contestedFieldGoalsMade",
        "contestedFieldGoalsAttempted",
        "uncontestedFieldGoalsMade",
        "uncontestedFieldGoalsAttempted",
        "defendedAtRimFieldGoalsMade",
        "defendedAtRimFieldGoalsAttempted",
    ),
)
HUSTLE = Endpoint(
    key="hustle",
    path="boxscorehustlev2",
    root="boxScoreHustle",
    prefix="hus_",
    fields=(
        "points",
        "contestedShots",
        "contestedShots2pt",
        "contestedShots3pt",
        "deflections",
        "chargesDrawn",
        "screenAssists",
        "screenAssistPoints",
        "looseBallsRecoveredOffensive",
        "looseBallsRecoveredDefensive",
        "looseBallsRecoveredTotal",
        "offensiveBoxOuts",
        "defensiveBoxOuts",
        "boxOutPlayerTeamRebounds",
        "boxOutPlayerRebounds",
        "boxOuts",
    ),
)
ENDPOINTS: dict[str, Endpoint] = {TRACK.key: TRACK, HUSTLE.key: HUSTLE}


class TrackingCaptureError(RuntimeError):
    """Raised when an input or store invariant is violated."""


@dataclass(frozen=True)
class Game:
    game_id: str
    game_date: str  # ISO date (local game date as published in the schedule)


# --- URLs, guard and game lists -----------------------------------------------------------


def endpoint_url(endpoint: Endpoint, game_id: str) -> str:
    if not GAME_ID_RE.match(game_id):
        raise TrackingCaptureError(f"invalid game_id: {game_id!r}")
    return f"{STATS_BASE}/{endpoint.path}?GameID={game_id}"


def guard(env: Mapping[str, str], confirmed: bool) -> None:
    """Refuse agent-side execution: the env flag and the CLI flag are both required."""
    if not confirmed or env.get(REQUIRED_ENV) != "1":
        raise SystemExit(
            "Refusing to run: the #672 tracking/hustle capture is maintainer-run under "
            f"ADR-0051. Set {REQUIRED_ENV}=1 and pass --confirm-maintainer-run on the "
            "maintainer's machine. Agents must not send requests to stats.nba.com."
        )


def _normalize_date(raw: Any) -> str:
    text = str(raw).strip()
    if not text:
        raise TrackingCaptureError("empty game_date")
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise TrackingCaptureError(f"unparseable game_date: {raw!r}") from exc


def select_games(
    rows: Iterable[Mapping[str, Any]],
    *,
    prefixes: Sequence[str] = DEFAULT_PREFIXES,
    before: date | None = None,
) -> list[Game]:
    """Deduplicate schedule rows into games, keeping the requested ID prefixes.

    ``before`` keeps only games dated strictly earlier (use today's date for a live run, so
    unfinished games are not requested). A game listed twice with different dates is an error.
    """
    seen: dict[str, str] = {}
    for row in rows:
        game_id = str(row["game_id"]).strip().zfill(10)
        if not GAME_ID_RE.match(game_id) or not game_id.startswith(tuple(prefixes)):
            continue
        game_date = _normalize_date(row["game_date"])
        if before is not None and date.fromisoformat(game_date) >= before:
            continue
        prior = seen.setdefault(game_id, game_date)
        if prior != game_date:
            raise TrackingCaptureError(f"{game_id} listed with dates {prior} and {game_date}")
    return [Game(gid, gdate) for gid, gdate in sorted(seen.items(), key=lambda kv: (kv[1], kv[0]))]


def read_schedule_rows(paths: Sequence[Path]) -> list[dict[str, Any]]:
    """Read ``game_id``/``game_date`` from schedule parquet or CSV files (offline)."""
    import duckdb

    rows: list[dict[str, Any]] = []
    con = duckdb.connect()
    for path in paths:
        reader = "read_parquet" if path.suffix == ".parquet" else "read_csv_auto"
        result = con.execute(
            f"select cast(game_id as varchar), cast(game_date as varchar) from {reader}(?)",
            [str(path)],
        ).fetchall()
        rows.extend({"game_id": gid, "game_date": gdate} for gid, gdate in result)
    return rows


# --- Payload validation and parsing -------------------------------------------------------


def minutes_to_seconds(raw: Any) -> int | None:
    """Parse ``"26:29"``, ``"237.000000:00"`` or ``"PT26M29.00S"``; blank becomes None."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    iso = re.fullmatch(r"PT(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", text)
    if iso:
        return int(iso.group(1) or 0) * 60 + int(float(iso.group(2) or 0))
    clock = re.fullmatch(r"(\d+(?:\.\d+)?):(\d{1,2})", text)
    if clock:
        return int(float(clock.group(1))) * 60 + int(clock.group(2))
    raise TrackingCaptureError(f"unparseable minutes: {raw!r}")


def _teams(
    endpoint: Endpoint, payload: Mapping[str, Any]
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    body = payload.get(endpoint.root)
    if not isinstance(body, Mapping):
        raise TrackingCaptureError(f"payload has no {endpoint.root} object")
    home, away = body.get("homeTeam"), body.get("awayTeam")
    if not isinstance(home, Mapping) or not isinstance(away, Mapping):
        raise TrackingCaptureError("payload lacks homeTeam/awayTeam objects")
    return home, away


def validate_payload(endpoint: Endpoint, game_id: str, raw: bytes) -> tuple[bool, str | None]:
    """A payload is valid exactly when :func:`parse_players` accepts it.

    So a payload counted as captured always builds. An empty player list (tracking not yet
    posted, or not recorded) is invalid, so a later run retries it rather than recording an
    empty game as captured.
    """
    try:
        parse_players(endpoint, game_id, raw)
    except (ValueError, TypeError, KeyError, AttributeError, TrackingCaptureError) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    return True, None


def _check_structure(endpoint: Endpoint, game_id: str, payload: Any) -> None:
    if not isinstance(payload, dict):
        raise TrackingCaptureError("payload is not a JSON object")
    body = payload.get(endpoint.root)
    if not isinstance(body, dict) or str(body.get("gameId")) != game_id:
        raise TrackingCaptureError(f"{endpoint.root}.gameId does not match {game_id}")
    for team in _teams(endpoint, payload):
        players = team.get("players")
        if not isinstance(players, list) or not players:
            raise TrackingCaptureError("a team has no players")


def _snake(name: str) -> str:
    text = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name).lower()
    return re.sub(r"(\d)pt$", r"_\1pt", text)


def column_name(endpoint: Endpoint, field: str) -> str:
    return endpoint.prefix + _snake(field)


def parse_players(endpoint: Endpoint, game_id: str, raw: bytes) -> list[dict[str, Any]]:
    """One row per listed player, with prefixed stat columns. DNP rows are kept."""
    payload = json.loads(raw)
    try:
        _check_structure(endpoint, game_id, payload)
    except TrackingCaptureError as exc:
        raise TrackingCaptureError(f"{endpoint.key} {game_id}: {exc}") from exc
    home, away = _teams(endpoint, payload)
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for team, opponent, is_home in ((home, away, True), (away, home, False)):
        for player in team["players"]:
            person_id = int(player["personId"])
            if person_id in seen:
                raise TrackingCaptureError(f"{endpoint.key} {game_id}: duplicate {person_id}")
            seen.add(person_id)
            stats = player.get("statistics")
            if not isinstance(stats, Mapping):
                raise TrackingCaptureError(f"{endpoint.key} {game_id} {person_id}: no statistics")
            missing = [f for f in endpoint.fields if f not in stats]
            if missing:
                raise TrackingCaptureError(
                    f"{endpoint.key} {game_id} player {person_id}: missing {missing}"
                )
            row: dict[str, Any] = {
                "game_id": game_id,
                "person_id": person_id,
                "team_id": int(team["teamId"]),
                "opponent_team_id": int(opponent["teamId"]),
                "is_home": is_home,
                f"{endpoint.prefix}comment": str(player.get("comment") or ""),
                f"{endpoint.prefix}seconds": minutes_to_seconds(stats.get("minutes")),
            }
            for f in endpoint.fields:
                value = None if stats[f] is None else float(stats[f])
                # Missing is never a number: NaN/inf become NULL rather than pass null checks.
                row[column_name(endpoint, f)] = value if value is None or isfinite(value) else None
            rows.append(row)
    return rows


# --- Capture --------------------------------------------------------------------------------


def iter_observations(store: Path) -> Iterator[dict[str, Any]]:
    """Every attempt line from every run, in run order."""
    captures = store / "captures"
    if not captures.exists():
        return
    for log in sorted(captures.glob("*/observations.jsonl")):
        with log.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)


def first_valid_observations(store: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """``(endpoint, game_id)`` -> first valid observation across all runs."""
    first: dict[tuple[str, str], dict[str, Any]] = {}
    for obs in iter_observations(store):
        if obs.get("ok"):
            first.setdefault((str(obs["endpoint"]), str(obs["game_id"])), obs)
    return first


def run_capture(
    store: Path,
    games: Sequence[Game],
    *,
    client: PoliteClient,
    endpoints: Sequence[Endpoint] = (TRACK, HUSTLE),
    max_requests: int = DEFAULT_MAX_REQUESTS,
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    log: TextIO | None = None,
) -> dict[str, Any]:
    """Fetch every pending ``(endpoint, game)`` pair politely and record each attempt.

    Stops after ``max_requests`` attempts or ``max_consecutive_failures`` failures in a row
    (a block or outage should end the run, not be hammered).
    """
    done = first_valid_observations(store)
    tried = {(str(o["endpoint"]), str(o["game_id"])) for o in iter_observations(store)}
    pending = [
        (endpoint, game)
        for game in games
        for endpoint in endpoints
        if (endpoint.key, game.game_id) not in done
    ]
    # Never-attempted pairs first, earlier failures last: a run of games that are
    # permanently empty cannot stall the queue at the consecutive-failure stop.
    pending.sort(key=lambda pair: (pair[0].key, pair[1].game_id) in tried)
    started = now_fn()
    run_dir = store / "captures" / _utc_stamp(started)
    if run_dir.exists():
        raise TrackingCaptureError(f"run directory already exists: {run_dir}")
    run_dir.mkdir(parents=True)
    counts = {"attempted": 0, "ok": 0, "failed": 0}
    stop_reason = "complete"
    consecutive = 0
    try:
        with (run_dir / "observations.jsonl").open("a", encoding="utf-8") as obs_log:
            for endpoint, game in pending:
                if counts["attempted"] >= max_requests:
                    stop_reason = "max_requests"
                    break
                url = endpoint_url(endpoint, game.game_id)

                def _validator(
                    raw: bytes, _e: Endpoint = endpoint, _g: str = game.game_id
                ) -> tuple[bool, str | None]:
                    return validate_payload(_e, _g, raw)

                entry, _ = _fetch_and_store(
                    store,
                    client,
                    {},
                    key=f"{endpoint.key}:{game.game_id}",
                    url=url,
                    now_fn=now_fn,
                    use_cache=False,
                    validator=_validator,
                )
                # observed_utc is stamped before the request, received_utc once the bytes are
                # in hand. The strict as-of clock uses received_utc.
                entry.update(
                    endpoint=endpoint.key,
                    game_id=game.game_id,
                    game_date=game.game_date,
                    received_utc=_iso_utc(now_fn()),
                )
                obs_log.write(json.dumps(entry, sort_keys=True) + "\n")
                obs_log.flush()
                counts["attempted"] += 1
                if entry["ok"]:
                    counts["ok"] += 1
                    consecutive = 0
                else:
                    counts["failed"] += 1
                    consecutive += 1
                    if log is not None:
                        print(f"FAIL {entry['key']}: {entry.get('error')}", file=log)
                    if consecutive >= max_consecutive_failures:
                        stop_reason = "consecutive_failures"
                        break
                if log is not None and counts["attempted"] % 100 == 0:
                    print(f"{counts} of {len(pending)} pending", file=log)
    except BaseException as exc:
        stop_reason = f"error: {type(exc).__name__}: {exc}"
        raise
    finally:
        manifest = {
            "version": VERSION,
            "attribution": ATTRIBUTION,
            "started_utc": _iso_utc(started),
            "finished_utc": _iso_utc(now_fn()),
            "endpoints": [e.path for e in endpoints],
            "games_requested": len(games),
            "pairs_already_captured": len(games) * len(endpoints) - len(pending),
            "pairs_pending_at_start": len(pending),
            "counts": counts,
            "stop_reason": stop_reason,
            "min_interval_seconds": client.min_interval,
            "max_requests": max_requests,
        }
        (run_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return manifest


# --- Build and as-of ------------------------------------------------------------------------

KEY_COLUMNS: dict[str, str] = {
    "game_id": "VARCHAR",
    "person_id": "BIGINT",
    "game_date": "DATE",
    "team_id": "BIGINT",
    "opponent_team_id": "BIGINT",
    "is_home": "BOOLEAN",
}


def output_schema() -> dict[str, str]:
    """The fixed parquet schema. Declared, never inferred, so all-null columns keep a type."""
    schema = dict(KEY_COLUMNS)
    for endpoint in ENDPOINTS.values():
        schema[f"{endpoint.prefix}comment"] = "VARCHAR"
        schema[f"{endpoint.prefix}seconds"] = "BIGINT"
        for f in endpoint.fields:
            schema[column_name(endpoint, f)] = "DOUBLE"
        for suffix in ("observed_utc", "received_utc", "sha256"):
            schema[f"{endpoint.prefix}{suffix}"] = "VARCHAR"
    return schema


def build_rows(store: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Wide ``(game_id, person_id)`` rows from first valid observations, plus coverage."""
    first = first_valid_observations(store)
    merged: dict[tuple[str, int], dict[str, Any]] = {}
    games: dict[str, dict[str, Any]] = {}
    for (key, game_id), obs in sorted(first.items()):
        endpoint = ENDPOINTS[key]
        raw = object_path(store, str(obs["sha256"])).read_bytes()
        info = games.setdefault(game_id, {"game_date": obs["game_date"]})
        if info["game_date"] != obs["game_date"]:
            raise TrackingCaptureError(f"{game_id}: game_date differs between observations")
        info[key] = obs
        for row in parse_players(endpoint, game_id, raw):
            target = merged.setdefault(
                (game_id, row["person_id"]),
                {"game_id": game_id, "person_id": row["person_id"]},
            )
            for shared in ("team_id", "opponent_team_id", "is_home"):
                if shared in target and target[shared] != row[shared]:
                    raise TrackingCaptureError(f"{game_id} {row['person_id']}: {shared} differs")
            target.update(row)
            target[f"{endpoint.prefix}observed_utc"] = obs["observed_utc"]
            target[f"{endpoint.prefix}received_utc"] = obs["received_utc"]
            target[f"{endpoint.prefix}sha256"] = obs["sha256"]
    schema = output_schema()
    rows: list[dict[str, Any]] = []
    for (game_id, _person), row in sorted(merged.items()):
        row["game_date"] = games[game_id]["game_date"]
        extra = set(row) - set(schema)
        if extra:
            raise TrackingCaptureError(f"columns outside the declared schema: {sorted(extra)}")
        rows.append({c: row.get(c) for c in schema})
    coverage = {
        "games": len(games),
        "games_both_endpoints": sum(1 for g in games.values() if all(k in g for k in ENDPOINTS)),
        "games_by_endpoint": {k: sum(1 for g in games.values() if k in g) for k in ENDPOINTS},
        "player_rows": len(rows),
        "rows_missing_endpoint": {
            k: sum(1 for r in rows if r[f"{e.prefix}received_utc"] is None)
            for k, e in ENDPOINTS.items()
        },
    }
    return rows, coverage


def rows_as_of(
    rows: Iterable[Mapping[str, Any]],
    origin_date: date,
    origin_utc: datetime | None = None,
    endpoints: Sequence[str] | None = None,
) -> list[Mapping[str, Any]]:
    """Rows usable at an origin: played strictly earlier and, if given, received earlier.

    An endpoint whose observation is missing or was not received before ``origin_utc``
    disqualifies the row for strict as-of use. ``endpoints`` names the endpoints a study
    uses (default: all); only those are checked, so a track-only study can use rows with no
    hustle observation. Use the retrospective tier (no ``origin_utc``) only where the study
    protocol names it.
    """
    if origin_utc is not None and origin_utc.utcoffset() is None:
        raise TrackingCaptureError("origin_utc must be timezone-aware")
    keys = list(ENDPOINTS) if endpoints is None else list(endpoints)
    unknown = sorted(set(keys) - set(ENDPOINTS))
    if unknown or not keys:
        raise TrackingCaptureError(f"endpoints must be a non-empty subset of {list(ENDPOINTS)}")
    out: list[Mapping[str, Any]] = []
    for row in rows:
        if date.fromisoformat(str(row["game_date"])) >= origin_date:
            continue
        if origin_utc is not None:
            stamps = [row.get(f"{ENDPOINTS[k].prefix}received_utc") for k in keys]
            if any(s is None for s in stamps):
                continue
            if any(_parse_utc(str(s)) >= origin_utc for s in stamps):
                continue
        out.append(row)
    return out


def _parse_utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def write_build(
    store: Path,
    output: Path,
    *,
    attribution: str = ATTRIBUTION,
    extra: Mapping[str, Any] | None = None,
    built: tuple[list[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write ``player_game.parquet`` and ``coverage.json`` into a new directory.

    ``extra`` adds keys to the coverage record (a mirror import's source pins and checks).
    ``built`` passes rows already returned by :func:`build_rows`, so what a caller checked
    is exactly what is written. A store holding mirror imports must be built with
    ``bil.data.boxscore_tracking_mirror_672 build``, which keeps the mirror attribution and
    the #670 cross-check.
    """
    import tempfile

    import duckdb

    if output.exists() and any(output.iterdir()):
        raise TrackingCaptureError(f"output directory is not empty: {output}")
    rows, coverage = build_rows(store) if built is None else built
    if not rows:
        raise TrackingCaptureError("no valid observations in store")
    schema = output_schema()
    columns_sql = "{" + ", ".join(f"'{c}': '{t}'" for c, t in schema.items()) + "}"
    output.mkdir(parents=True, exist_ok=True)
    target = str(output / "player_game.parquet").replace("'", "''")
    with tempfile.TemporaryDirectory(prefix="bil672-build-") as scratch:
        staging = Path(scratch) / "rows.jsonl"
        with staging.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
        duckdb.connect().execute(
            f"copy (select * from read_json(?, format='newline_delimited', "
            f"columns={columns_sql}) order by game_date, game_id, person_id) "
            f"to '{target}' (format parquet)",
            [str(staging)],
        )
    record: dict[str, Any] = {
        **dict(extra or {}),
        "version": VERSION,
        "attribution": attribution,
        "coverage": coverage,
    }
    (output / "coverage.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return record


# --- CLI ------------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Per-game tracking and hustle capture (#672).")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="maintainer-run capture (network)")
    cap.add_argument("store", type=Path)
    cap.add_argument("--schedule", type=Path, nargs="+", required=True)
    cap.add_argument("--prefixes", default=",".join(DEFAULT_PREFIXES))
    cap.add_argument("--before", type=date.fromisoformat, default=None)
    cap.add_argument("--endpoints", default="track,hustle")
    cap.add_argument("--pilot", action="store_true", help=f"only the first {PILOT_GAMES} games")
    cap.add_argument("--min-interval", type=float, default=DEFAULT_MIN_INTERVAL)
    cap.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    cap.add_argument(
        "--max-consecutive-failures", type=int, default=DEFAULT_MAX_CONSECUTIVE_FAILURES
    )
    cap.add_argument("--transport", choices=("urllib", "urlsession"), default="urllib")
    cap.add_argument("--confirm-maintainer-run", action="store_true")

    build = sub.add_parser("build", help="offline: player-game parquet and coverage")
    build.add_argument("store", type=Path)
    build.add_argument("output", type=Path)

    args = parser.parse_args(argv)
    if args.command == "capture":
        guard(os.environ, args.confirm_maintainer_run)
        if args.min_interval < 1.0:
            raise SystemExit("--min-interval below 1 second is not polite")
        games = select_games(
            read_schedule_rows(args.schedule),
            prefixes=tuple(p for p in args.prefixes.split(",") if p),
            before=args.before,
        )
        if args.pilot:
            games = games[:PILOT_GAMES]
        endpoints = [ENDPOINTS[k] for k in args.endpoints.split(",") if k]
        client = PoliteClient(
            fetcher=fetcher_for_transport(args.transport), min_interval=args.min_interval
        )
        manifest = run_capture(
            args.store,
            games,
            client=client,
            endpoints=endpoints,
            max_requests=args.max_requests,
            max_consecutive_failures=args.max_consecutive_failures,
            log=sys.stderr,
        )
        print(json.dumps(manifest, indent=2, sort_keys=True))
        return 0 if manifest["stop_reason"] != "consecutive_failures" else 2
    record = write_build(args.store, args.output)
    print(json.dumps(record, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
