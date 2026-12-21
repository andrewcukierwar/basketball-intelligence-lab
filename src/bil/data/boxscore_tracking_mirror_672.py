"""Per-game player tracking from the SportsDataverse raw mirror (#672, ADR-0090).

``sportsdataverse/hoopR-nba-stats-raw`` (CC-BY-4.0) holds the publisher's own captures of
the NBA Stats ``boxscoreplayertrackv3`` responses, one JSON file per game under
``nba_stats/json/boxscoreplayertrackv3/<season_end>/<game_id>.json``. The files are the
same V3 payloads the #672 maintainer collector requests, so :mod:`bil.data.boxscore_tracking`
parses and builds them unchanged. Only GitHub is contacted; no NBA host is.

Pinning: one repository commit plus the git tree SHA of the tracking folder. Git object
names are content hashes, so a matching tree SHA fixes every file's bytes; ``import``
also re-hashes each working-tree file as a git blob and compares it with the pinned
listing, so a file edited after checkout is refused.

Steps (all offline except ``fetch``):

1. ``fetch <clone>``: a shallow, blob-filtered, sparse clone of the pinned commit,
   checking out only regular-season (``002``) and playoff (``004``) games for the pinned
   seasons. It writes ``fetch.json`` with the fetch time.
2. ``import <clone> <store> --schedule ...``: writes each file into the #672 store layout
   (``objects/`` plus ``captures/<stamp>/observations.jsonl``) as endpoint ``track``.
   ``observed_utc`` is the publisher's fetch time (the payload's ``meta.time``) and
   ``received_utc`` is our fetch time. ``game_date`` comes from local schedule files.
   Pairs already captured validly are skipped, so a later maintainer hustle run reuses
   the store and does not re-request tracking.
3. ``build <store> <output> --appearances ...``: cross-checks every row against the
   #670 canonical appearances, then writes the #672 parquet.

The values are as served in July 2026 (the publisher's fetch), after any NBA revision.
They are a retrospective tier; strict as-of use needs ``received_utc`` before the origin.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bil.data import boxscore_tracking as bt
from bil.data.local_capture import _iso_utc, _utc_stamp, write_immutable_object

VERSION = "boxscore-tracking-mirror-672-v1"
ATTRIBUTION = (
    "NBA.com via SportsDataverse hoopR-nba-stats-raw (CC-BY-4.0, "
    "https://github.com/sportsdataverse/hoopR-nba-stats-raw)"
)
REPO_URL = "https://github.com/sportsdataverse/hoopR-nba-stats-raw.git"
COMMIT = "7f342b77cca796d5fa4c015cce4ceb1dd0e5c4de"
TREE_SHA = "843e0f778378e6f0a12bf2aa04d29b95bbe3563f"
FOLDER = "nba_stats/json/boxscoreplayertrackv3"
FIRST_SEASON = 2014  # 2013-14, the first season of league-wide player tracking (SportVU)
LAST_SEASON = 2026  # 2025-26
SOURCE = "sdv-hoopR-nba-stats-raw"
SECONDS_TOLERANCE = 60

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class MirrorError(RuntimeError):
    """A pin, file or cross-check does not hold."""


def seasons_between(first: int, last: int) -> list[int]:
    if not FIRST_SEASON <= first <= last <= LAST_SEASON:
        raise MirrorError(f"seasons must lie within {FIRST_SEASON}..{LAST_SEASON}")
    return list(range(first, last + 1))


def season_of(game_id: str) -> int:
    """Season end year from an NBA game ID (``0021300987`` -> 2014, ``0029600001`` -> 1997)."""
    yy = int(game_id[3:5])
    return (1901 if yy >= 46 else 2001) + yy


def sparse_patterns(seasons: Iterable[int], prefixes: Sequence[str]) -> list[str]:
    return [f"/{FOLDER}/{s}/{p}*" for s in seasons for p in prefixes]


def git_blob_sha1(data: bytes) -> str:
    """The git object name of ``data`` stored as a blob."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _git(clone: Path, *args: str, run: Runner = subprocess.run) -> str:
    result = run(["git", "-C", str(clone), *args], check=True, capture_output=True, text=True)
    return str(result.stdout).strip()


def fetch(
    clone: Path,
    *,
    seasons: Sequence[int],
    prefixes: Sequence[str] = bt.DEFAULT_PREFIXES,
    url: str = REPO_URL,
    commit: str = COMMIT,
    tree_sha: str = TREE_SHA,
    run: Runner = subprocess.run,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Shallow sparse clone of the pinned commit into a new directory (GitHub only)."""
    if clone.exists() and any(clone.iterdir()):
        raise MirrorError(f"clone directory is not empty: {clone}")
    clone.mkdir(parents=True, exist_ok=True)
    _git(clone, "init", "-q", run=run)
    _git(clone, "remote", "add", "origin", url, run=run)
    _git(clone, "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit, run=run)
    got = _git(clone, "rev-parse", f"{commit}:{FOLDER}", run=run)
    if got != tree_sha:
        raise MirrorError(f"pinned tree mismatch: {got} != {tree_sha}")
    _git(clone, "sparse-checkout", "set", "--no-cone", *sparse_patterns(seasons, prefixes), run=run)
    _git(clone, "-c", "advice.detachedHead=false", "checkout", "-q", commit, run=run)
    record = {
        "url": url,
        "commit": commit,
        "tree_sha": tree_sha,
        "folder": FOLDER,
        "seasons": list(seasons),
        "prefixes": list(prefixes),
        "fetched_utc": _iso_utc(now_fn()),
    }
    (clone / "fetch.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def pinned_listing(
    clone: Path, *, commit: str = COMMIT, tree_sha: str = TREE_SHA, run: Runner = subprocess.run
) -> dict[str, str]:
    """``<season>/<file>`` -> git blob SHA-1 for the pinned folder, from the clone's objects."""
    got = _git(clone, "rev-parse", f"{commit}:{FOLDER}", run=run)
    if got != tree_sha:
        raise MirrorError(f"pinned tree mismatch: {got} != {tree_sha}")
    out: dict[str, str] = {}
    for line in _git(clone, "ls-tree", "-r", tree_sha, run=run).splitlines():
        meta, path = line.split("\t", 1)
        _mode, kind, sha = meta.split()
        if kind == "blob":
            out[path] = sha
    return out


def select_files(
    listing: Mapping[str, str], seasons: Sequence[int], prefixes: Sequence[str]
) -> list[tuple[int, str, str, str]]:
    """``(season, game_id, path, blob)`` for the requested seasons and game-ID prefixes."""
    chosen = []
    for path, blob in sorted(listing.items()):
        parts = path.split("/")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].endswith(".json"):
            continue
        season, game_id = int(parts[0]), parts[1][: -len(".json")]
        if (
            season in seasons
            and bt.GAME_ID_RE.match(game_id)
            and game_id.startswith(tuple(prefixes))
        ):
            if season_of(game_id) != season:
                raise MirrorError(f"{path}: folder season {season} != game-ID season")
            chosen.append((season, game_id, path, blob))
    return chosen


def publisher_time(raw: bytes) -> str:
    """The payload's ``meta.time`` (when the publisher fetched it), normalized to UTC."""
    meta = json.loads(raw).get("meta")
    text = meta.get("time") if isinstance(meta, dict) else None
    if not isinstance(text, str) or not text:
        raise MirrorError("payload has no meta.time")
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise MirrorError(f"meta.time is not timezone-aware: {text!r}")
    return _iso_utc(stamp)


def import_mirror(
    clone: Path,
    store: Path,
    schedule_rows: Iterable[Mapping[str, Any]],
    *,
    run: Runner = subprocess.run,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    commit: str = COMMIT,
    tree_sha: str = TREE_SHA,
) -> dict[str, Any]:
    """Write the fetched files into the #672 store as ``track`` observations."""
    fetched = json.loads((clone / "fetch.json").read_text(encoding="utf-8"))
    if fetched.get("commit") != commit or fetched.get("tree_sha") != tree_sha:
        raise MirrorError("fetch.json does not match the pinned commit and tree")
    seasons = [int(s) for s in fetched["seasons"]]
    prefixes = [str(p) for p in fetched["prefixes"]]
    files = select_files(
        pinned_listing(clone, commit=commit, tree_sha=tree_sha, run=run), seasons, prefixes
    )
    if not files:
        raise MirrorError("no files selected from the pinned listing")
    dates = {g.game_id: g.game_date for g in bt.select_games(schedule_rows, prefixes=prefixes)}
    unscheduled = sorted(gid for _s, gid, _p, _b in files if gid not in dates)
    if unscheduled:
        raise MirrorError(
            f"{len(unscheduled)} mirror games lack a schedule date: {unscheduled[:5]}"
        )
    done = bt.first_valid_observations(store)
    started = now_fn()
    run_dir = store / "captures" / _utc_stamp(started)
    if run_dir.exists():
        raise MirrorError(f"run directory already exists: {run_dir}")
    run_dir.mkdir(parents=True)
    counts: Counter[str] = Counter()
    by_season: Counter[int] = Counter()
    root = clone / FOLDER
    with (run_dir / "observations.jsonl").open("a", encoding="utf-8") as log:
        for season, game_id, path, blob in files:
            if (bt.TRACK.key, game_id) in done:
                counts["already_captured"] += 1
                continue
            raw = (root / path).read_bytes()
            if git_blob_sha1(raw) != blob:
                raise MirrorError(f"{path}: working-tree bytes differ from the pinned blob")
            ok, error = bt.validate_payload(bt.TRACK, game_id, raw)
            observed = None
            if ok:
                try:
                    observed = publisher_time(raw)
                except (MirrorError, ValueError) as exc:
                    ok, error = False, f"{type(exc).__name__}: {exc}"
            digest, _dest, _new = write_immutable_object(store, raw)
            entry = {
                "endpoint": bt.TRACK.key,
                "game_id": game_id,
                "game_date": dates[game_id],
                "key": f"{bt.TRACK.key}:{game_id}",
                "ok": ok,
                "error": error,
                "sha256": digest,
                "observed_utc": observed,
                "received_utc": fetched["fetched_utc"],
                "source": SOURCE,
                "source_commit": commit,
                "source_path": f"{FOLDER}/{path}",
                "git_blob": blob,
            }
            log.write(json.dumps(entry, sort_keys=True) + "\n")
            counts["ok" if ok else "failed"] += 1
            if ok:
                by_season[season] += 1
    scheduled = {gid for gid in dates if season_of(gid) in seasons}
    missing = sorted(scheduled - {gid for _s, gid, _p, _b in files})
    manifest = {
        "version": VERSION,
        "attribution": ATTRIBUTION,
        "source": SOURCE,
        "commit": commit,
        "tree_sha": tree_sha,
        "fetched_utc": fetched["fetched_utc"],
        "started_utc": _iso_utc(started),
        "finished_utc": _iso_utc(now_fn()),
        "files_selected": len(files),
        "counts": dict(counts),
        "ok_by_season": {str(k): v for k, v in sorted(by_season.items())},
        "scheduled_games_without_file": missing,
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def crosscheck(
    rows: Iterable[Mapping[str, Any]], appearances: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Compare tracking rows with #670 canonical appearances, keyed by game, player and team.

    ``appearances`` rows carry ``game_id``, ``player_id``, ``team_id``,
    ``canonical_played`` and ``minutes``. Only games present in both are compared.
    """
    app: dict[tuple[str, int, int], tuple[bool, Any]] = {}
    for a in appearances:
        akey = (str(a["game_id"]), int(a["player_id"]), int(a["team_id"]))
        if akey in app:
            raise MirrorError(f"duplicate appearance key {akey}")
        app[akey] = (bool(a["canonical_played"]), a["minutes"])
    # Only rows with a tracking observation: a hustle-only row says nothing about tracking.
    trk = {
        (str(r["game_id"]), int(r["person_id"]), int(r["team_id"])): r["trk_seconds"]
        for r in rows
        if r.get("trk_received_utc") is not None
    }
    trk_games = {k[0] for k in trk}
    app_games = {k[0] for k in app}
    report: dict[str, Any] = {
        "games_tracking": len(trk_games),
        "games_appearances": len(app_games),
        "games_tracking_only": sorted(trk_games - app_games)[:20],
        "games_tracking_only_count": len(trk_games - app_games),
        "games_compared": len(trk_games & app_games),
    }
    counts: Counter[str] = Counter()
    examples: dict[str, list[Any]] = {}
    for key, seconds in trk.items():
        if key[0] not in app_games or not (seconds or 0) > 0:
            continue
        played, minutes = app.get(key, (False, None))
        if not played:
            counts["tracked_without_canonical_play"] += 1
            examples.setdefault("tracked_without_canonical_play", []).append(list(key))
        elif minutes is None or abs(seconds - float(minutes) * 60) > SECONDS_TOLERANCE:
            counts["seconds_disagree"] += 1
            examples.setdefault("seconds_disagree", []).append([*key, seconds, minutes])
        else:
            counts["agree"] += 1
    for key, (played, minutes) in app.items():
        if played and key[0] in trk_games and not (trk.get(key) or 0) > 0:
            bucket = "canonical_play_untracked_under_1min"
            if (minutes or 0.0) >= 1.0:
                bucket = "canonical_play_untracked"
                examples.setdefault(bucket, []).append([*key, minutes])
            counts[bucket] += 1
    report["counts"] = dict(sorted(counts.items()))
    report["examples"] = {k: v[:10] for k, v in examples.items()}
    report["blocking"] = bool(
        report["games_tracking_only_count"]
        or counts["tracked_without_canonical_play"]
        or counts["seconds_disagree"]
        or counts["canonical_play_untracked"]
    )
    return report


def read_appearances(path: Path) -> list[dict[str, Any]]:
    import duckdb

    cols = ["game_id", "player_id", "team_id", "canonical_played", "minutes"]
    result = (
        duckdb.connect()
        .execute(f"select {', '.join(cols)} from read_parquet(?)", [str(path)])
        .fetchall()
    )
    return [dict(zip(cols, row, strict=True)) for row in result]


def build(store: Path, output: Path, appearances: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Cross-check against #670, then write the #672 parquet. Refuses on any disagreement."""
    rows, coverage = bt.build_rows(store)
    report = crosscheck(rows, appearances)
    if report["blocking"]:
        raise MirrorError(f"cross-check against #670 appearances failed: {report}")
    sources = sorted({str(o.get("source", "nba-stats")) for o in bt.iter_observations(store)})
    extra = {"mirror_version": VERSION, "sources": sources, "appearance_check": report}
    return bt.write_build(
        store, output, attribution=ATTRIBUTION, extra=extra, built=(rows, coverage)
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="#672 tracking from the SportsDataverse mirror.")
    sub = parser.add_subparsers(dest="command", required=True)
    fet = sub.add_parser("fetch", help="sparse clone of the pinned commit (GitHub only)")
    fet.add_argument("clone", type=Path)
    fet.add_argument("--first-season", type=int, default=FIRST_SEASON)
    fet.add_argument("--last-season", type=int, default=LAST_SEASON)
    imp = sub.add_parser("import", help="write fetched files into a #672 store (offline)")
    imp.add_argument("clone", type=Path)
    imp.add_argument("store", type=Path)
    imp.add_argument("--schedule", type=Path, nargs="+", required=True)
    bld = sub.add_parser("build", help="cross-check and write the parquet (offline)")
    bld.add_argument("store", type=Path)
    bld.add_argument("output", type=Path)
    bld.add_argument("--appearances", type=Path, required=True)
    args = parser.parse_args(argv)
    record: dict[str, Any]
    if args.command == "fetch":
        record = fetch(args.clone, seasons=seasons_between(args.first_season, args.last_season))
    elif args.command == "import":
        record = import_mirror(args.clone, args.store, bt.read_schedule_rows(args.schedule))
    else:
        record = build(args.store, args.output, read_appearances(args.appearances))
    json.dump(record, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
