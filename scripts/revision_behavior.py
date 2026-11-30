"""Measure post-publication revision behavior on exposed 2025–26 data (#255). No network.

Inputs are already-downloaded, already-public version histories (see the manifest):

- **Shufinskiy archive versions.** Successive git versions of ``nbastatsv3_2025``,
  ``cdnnba_2025`` and ``shotdetail_2025``. The loader (``loading/utils.R``) skips a per-game
  play-by-play file that already exists, so V3 and liveData versions are append-only and show
  each game at a single capture. Shot detail is one season-to-date file per team, re-requested
  for every update, so consecutive shot versions are real refetches of every earlier game.
- **Bill Mill raw bundles.** One ``playbyplayv3`` + ``boxscoretraditionalv3`` capture per game,
  whose ``meta.time`` is the upstream response time.
- **Bill Mill player logs.** The pinned 2025–26 ``player_game_logs`` snapshot.

Times are labelled as the report says: a tar member's mtime and a commit time are **upper bounds**
on when the archive fetched a game (Inferred), never a verified publication time.

    python scripts/revision_behavior.py --manifest MANIFEST.json --out REPORT.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import tarfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import direct_capture_crosswalk as crosswalk  # noqa: E402

Row = tuple[str, ...]
AGE_BINS_H = (24.0, 48.0, 168.0, 720.0)
SHOT_KEY = ("GAME_ID", "GAME_EVENT_ID")
SHOT_GROUPS = {
    "score": ("EVENT_TYPE", "SHOT_MADE_FLAG", "SHOT_TYPE"),
    "team": ("TEAM_ID",),
    "player": ("PLAYER_ID",),
    # Display names only (player renames, spelling); no attribution change.
    "names": ("PLAYER_NAME", "TEAM_NAME"),
    "period": ("PERIOD",),
    "clock": ("MINUTES_REMAINING", "SECONDS_REMAINING"),
    "location": (
        "LOC_X",
        "LOC_Y",
        "SHOT_DISTANCE",
        "SHOT_ZONE_BASIC",
        "SHOT_ZONE_AREA",
        "SHOT_ZONE_RANGE",
    ),
    "action_type": ("ACTION_TYPE",),
}
# Fields the v3r4 build reads from shot detail (``pilot_inputs.shot_rows``).
SHOT_BUILD_FIELDS = ("TEAM_ID", "LOC_X", "LOC_Y", "SHOT_DISTANCE")


def game_key(value: str) -> str:
    """Archive game IDs drop leading zeros; compare on that form."""
    return str(int(value)) if value.strip() else value


def read_archive(path: Path, game_column: str) -> tuple[datetime, list[str], dict[str, list[Row]]]:
    """The single CSV member of a Shufinskiy archive: its mtime, header and rows by game."""
    with tarfile.open(path, "r:xz") as archive:
        members = [m for m in archive.getmembers() if m.isfile()]
        if len(members) != 1:
            raise ValueError(f"{path} must hold exactly one file")
        handle = archive.extractfile(members[0])
        if handle is None:
            raise ValueError(f"{path} has an unreadable member")
        reader = csv.reader(io.TextIOWrapper(handle, encoding="utf-8", newline=""))
        header = next(reader)
        index = header.index(game_column)
        games: dict[str, list[Row]] = defaultdict(list)
        for row in reader:
            games[game_key(row[index])].append(tuple(row))
        return datetime.fromtimestamp(members[0].mtime, UTC), header, dict(games)


def digest(rows: Sequence[Row]) -> str:
    h = hashlib.sha256()
    for row in rows:
        h.update(("\x1f".join(row) + "\x1e").encode("utf-8"))
    return h.hexdigest()


def age_bin(hours: float | None) -> str:
    if hours is None:
        return "unknown"
    lower = 0.0
    for bound in AGE_BINS_H:
        if hours < bound:
            return f"{lower:g}-{bound:g}h"
        lower = bound
    return f">={lower:g}h"


def hours_between(later: datetime, earlier: datetime) -> float:
    return round((later - earlier).total_seconds() / 3600, 3)


# --- append-only check (V3, liveData) -------------------------------------------------------


def game_digests(games: Mapping[str, Sequence[Row]]) -> dict[str, str]:
    return {game: digest(rows) for game, rows in games.items()}


def version_transitions(
    versions: Sequence[tuple[str, Mapping[str, str]]],
) -> list[dict[str, Any]]:
    """Per consecutive pair: games kept, changed, added and dropped, by whole-game digest."""
    out = []
    for (left_label, left), (right_label, right) in zip(versions, versions[1:], strict=False):
        common = left.keys() & right.keys()
        changed = sorted(g for g in common if left[g] != right[g])
        out.append(
            {
                "from": left_label,
                "to": right_label,
                "games_common": len(common),
                "games_changed": len(changed),
                "games_added": len(right.keys() - left.keys()),
                "games_dropped": len(left.keys() - right.keys()),
                "changed_sample": changed[:10],
            }
        )
    return out


# --- game timing (from liveData) ------------------------------------------------------------


def _instant(value: str) -> datetime | None:
    return crosswalk._instant(value)


def live_times(header: Sequence[str], games: Mapping[str, Sequence[Row]]) -> dict[str, Any]:
    """Per game: last action time (``timeActual``) and last ``edited`` stamp."""
    at, edited = header.index("timeActual"), header.index("edited")
    out: dict[str, Any] = {}
    for game, rows in games.items():
        actual = [t for t in (_instant(r[at]) for r in rows) if t is not None]
        edits = [t for t in (_instant(r[edited]) for r in rows) if t is not None]
        if actual:
            out[game] = {"end": max(actual), "last_edited": max(edits) if edits else None}
    return out


def first_captures(
    versions: Sequence[tuple[str, datetime, Iterable[str]]],
) -> dict[str, tuple[str, datetime]]:
    """For each game, the first version that contains it and that version's mtime."""
    first: dict[str, tuple[str, datetime]] = {}
    for label, mtime, games in versions:
        for game in games:
            first.setdefault(game, (label, mtime))
    return first


def livedata_censoring(
    times: Mapping[str, Mapping[str, Any]], first: Mapping[str, tuple[str, datetime]]
) -> dict[str, Any]:
    """liveData edit lags, grouped by how long after the game the archive captured it."""
    groups: dict[str, list[float]] = defaultdict(list)
    for game, t in times.items():
        if game not in first or t["last_edited"] is None:
            continue
        bound = hours_between(first[game][1], t["end"])
        groups[age_bin(bound)].append(hours_between(t["last_edited"], t["end"]))
    return {
        name: {
            "games": len(lags),
            "max_edit_lag_h": max(lags),
            "games_edit_lag_over_1h": sum(x > 1 for x in lags),
            "games_edit_lag_over_3h": sum(x > 3 for x in lags),
        }
        for name, lags in sorted(groups.items())
    }


# --- shot detail refetches ------------------------------------------------------------------


def _keyed_shots(header: Sequence[str], rows: Iterable[Row]) -> tuple[dict[Row, Row], int]:
    idx = [header.index(c) for c in SHOT_KEY]
    keyed: dict[Row, Row] = {}
    repeats = 0
    for row in rows:
        key = (game_key(row[idx[0]]), row[idx[1]])
        if key in keyed:
            repeats += 1
            continue
        keyed[key] = row
    return keyed, repeats


def classify_shot_change(header: Sequence[str], old: Row | None, new: Row | None) -> list[str]:
    """Groups touched by one shot's change. ``None`` means the shot is absent on that side."""
    made = header.index("SHOT_MADE_FLAG")
    if old is None or new is None:
        present = new if old is None else old
        assert present is not None
        kind = "added" if old is None else "removed"
        return [kind, "score"] if present[made] == "1" else [kind]
    groups = []
    for name, columns in SHOT_GROUPS.items():
        if any(old[header.index(c)] != new[header.index(c)] for c in columns):
            groups.append(name)
    other = [
        c
        for i, c in enumerate(header)
        if old[i] != new[i] and not any(c in cols for cols in SHOT_GROUPS.values())
    ]
    if other:
        groups.append("other")
    return groups


def impact(groups: Sequence[str]) -> dict[str, bool]:
    """Inferred effect of a shot-detail change on the build's outcomes.

    Score: a made flag, event type or shot value changes, or a made shot appears or disappears.
    Possession: a score change, a team change, or a shot that appears or disappears. Lineup: shot
    detail carries no lineup, so never directly.
    """
    score = "score" in groups
    return {
        "score": score,
        "possession": score or "team" in groups or "added" in groups or "removed" in groups,
        "lineup": False,
    }


ShotVersion = tuple[str, datetime, list[str], Mapping[str, Sequence[Row]]]


def shot_revisions(versions: Iterable[ShotVersion], ends: Mapping[str, datetime]) -> dict[str, Any]:
    """Field changes between consecutive season-wide refetches of shot detail.

    ``versions`` may be a generator: only two versions are held at a time.
    """
    transitions = []
    events = []
    previous: ShotVersion | None = None
    for current in versions:
        if previous is None:
            previous = current
            continue
        (lab_a, time_a, head_a, games_a), (lab_b, time_b, head_b, games_b) = previous, current
        previous = current
        if head_a != head_b:
            raise ValueError(f"shot header changed between {lab_a} and {lab_b}")
        header = head_a
        common = sorted(games_a.keys() & games_b.keys())
        group_counts: Counter[str] = Counter()
        games_changed = set()
        games_reordered = 0
        shots_changed = 0
        repeats = 0
        by_age: dict[str, Counter[str]] = defaultdict(Counter)
        for game in common:
            left, r1 = _keyed_shots(header, games_a[game])
            right, r2 = _keyed_shots(header, games_b[game])
            repeats += r1 + r2
            end = ends.get(game)
            age = hours_between(time_a, end) if end is not None else None
            bucket = age_bin(age)
            by_age[bucket]["games"] += 1
            by_age[bucket]["shots"] += len(left)
            game_changed = False
            for key in sorted(left.keys() | right.keys()):
                old, new = left.get(key), right.get(key)
                if old == new:
                    continue
                groups = classify_shot_change(header, old, new)
                effect = impact(groups)
                shots_changed += 1
                game_changed = True
                group_counts.update(groups)
                by_age[bucket]["shots_changed"] += 1
                by_age[bucket]["score_changes"] += effect["score"]
                by_age[bucket]["possession_changes"] += effect["possession"]
                build = (
                    old is None
                    or new is None
                    or any(old[header.index(c)] != new[header.index(c)] for c in SHOT_BUILD_FIELDS)
                )
                by_age[bucket]["build_field_changes"] += build
                events.append(
                    {
                        "game": game,
                        "event": key[1],
                        "from": lab_a,
                        "to": lab_b,
                        "age_at_earlier_capture_h": age,
                        "groups": groups,
                        "impact": effect,
                        "build_fields_changed": build,
                        "old": _shot_view(header, old),
                        "new": _shot_view(header, new),
                    }
                )
            if game_changed:
                games_changed.add(game)
                by_age[bucket]["games_changed"] += 1
            elif [tuple(r) for r in games_a[game]] != [tuple(r) for r in games_b[game]]:
                games_reordered += 1
        transitions.append(
            {
                "from": lab_a,
                "to": lab_b,
                "from_mtime": time_a.isoformat(),
                "to_mtime": time_b.isoformat(),
                "games_common": len(common),
                "games_with_shot_changes": len(games_changed),
                "games_only_reordered": games_reordered,
                "shots_changed": shots_changed,
                "repeated_keys": repeats,
                "changes_by_group": dict(sorted(group_counts.items())),
                "by_age_at_earlier_capture": {
                    k: dict(sorted(v.items())) for k, v in sorted(by_age.items())
                },
            }
        )
    return {"transitions": transitions, "changes": events}


def _shot_view(header: Sequence[str], row: Row | None) -> dict[str, str] | None:
    if row is None:
        return None
    keep = (
        "TEAM_ID",
        "PLAYER_ID",
        "PERIOD",
        "MINUTES_REMAINING",
        "SECONDS_REMAINING",
        "EVENT_TYPE",
        "ACTION_TYPE",
        "SHOT_TYPE",
        "SHOT_MADE_FLAG",
        "LOC_X",
        "LOC_Y",
        "SHOT_DISTANCE",
    )
    return {c: row[header.index(c)] for c in keep}


# --- Bill Mill bundles against the archive's single capture ---------------------------------


EASTERN = ZoneInfo("America/New_York")


def bundle_time(payload: Mapping[str, Any]) -> datetime | None:
    """``meta.time`` read as US Eastern wall-clock time, despite its ``Z`` suffix.

    Read as UTC, 22 of 26 sampled stamps fall 2.8–4.7 h *before* the game's last action, and the
    offsets track daylight saving (about 5 h before 8 March 2026, about 4 h after). Read as
    Eastern, those 22 fall 0.28–2.2 h after it, and the other 4 at 11.3 h, 66.5 h, 105 days and
    153 days (Inferred; the NBA does not document the field).
    """
    meta = payload.get("meta") or {}
    value = meta.get("time")
    if not value:
        return None
    naive = datetime.fromisoformat(str(value).rstrip("Z"))
    return naive.replace(tzinfo=EASTERN).astimezone(UTC)


def final_score(rows: Sequence[Mapping[str, str]]) -> tuple[str, str] | None:
    """The last non-empty ``scoreHome``/``scoreAway`` of a V3 row list."""
    for row in reversed(rows):
        if row.get("scoreHome") and row.get("scoreAway"):
            return row["scoreHome"], row["scoreAway"]
    return None


def box_score(box: Mapping[str, Any]) -> tuple[str, str]:
    data = box["boxScoreTraditional"]
    return (
        str(data["homeTeam"]["statistics"]["points"]),
        str(data["awayTeam"]["statistics"]["points"]),
    )


def bundle_pairs(
    bundles: Sequence[Path],
    v3_header: Sequence[str],
    v3_games: Mapping[str, Sequence[Row]],
    first: Mapping[str, tuple[str, datetime]],
    ends: Mapping[str, datetime],
) -> dict[str, Any]:
    """Two captures per game: Bill Mill's bundle and the archive's single V3 capture."""
    columns = list(crosswalk.V3_ARCHIVE_COLUMNS)
    per_game = []
    for path in sorted(bundles):
        pbp, box = crosswalk.load_bundle(path)
        if pbp is None:
            continue
        direct = crosswalk.v3_rows(pbp)
        game = direct[0]["gameId"] if direct else game_key(str(pbp["game"]["gameId"]))
        archived = [dict(zip(v3_header, row, strict=True)) for row in v3_games.get(game, [])]
        archived = [{c: row.get(c, "") for c in columns} for row in archived]
        result = crosswalk.compare_rows(direct, archived, columns)
        end = ends.get(game)
        captured = bundle_time(pbp)
        archive_bound = first.get(game, (None, None))[1]
        bundle_score = final_score(direct)
        per_game.append(
            {
                "game": game,
                "game_end": end.isoformat() if end else None,
                "billmill_meta_time": (pbp.get("meta") or {}).get("time"),
                "billmill_capture": captured.isoformat() if captured else None,
                "billmill_capture_age_h": hours_between(captured, end)
                if captured and end
                else None,
                "archive_version": first.get(game, (None, None))[0],
                "archive_capture_bound": archive_bound.isoformat() if archive_bound else None,
                "archive_capture_bound_age_h": (
                    hours_between(archive_bound, end) if archive_bound and end else None
                ),
                "rows_billmill": result["direct_rows"],
                "rows_archive": result["archive_rows"],
                "rows_identical_text": result["rows_identical_text"],
                "ordered_identical": result["ordered_lists_identical_text"],
                "column_differences": result["column_text_differences"],
                "final_score_v3_billmill": bundle_score,
                "final_score_v3_archive": final_score(archived),
                "final_score_box_billmill": box_score(box) if box else None,
            }
        )
    identical = [g for g in per_game if g["ordered_identical"]]
    return {
        "games": len(per_game),
        "games_identical": len(identical),
        "games_different": [g["game"] for g in per_game if not g["ordered_identical"]],
        "per_game": per_game,
    }


def player_box_check(bundles: Sequence[Path], player_logs: Path) -> dict[str, Any]:
    """Bundle box (at its capture) against the later pinned Bill Mill player logs."""
    boxes = {}
    for path in sorted(bundles):
        _, box = crosswalk.load_bundle(path)
        if box is not None:
            game = crosswalk.nba_game_id(str(box["boxScoreTraditional"]["gameId"]))
            boxes[game] = crosswalk.player_box(box)
    return crosswalk.compare_player_box(boxes, player_logs)


def iso_clock(value: str) -> str:
    """Bentes ``MM:SS.ss`` as liveData ``PTmmMss.ssS``."""
    minutes, _, seconds = value.partition(":")
    return f"PT{int(minutes):02d}M{seconds}S"


def bentes_row(row: Mapping[str, Any]) -> dict[str, str]:
    """One Bentes ``pbp`` row in liveData text form, for the fields both carry."""

    def num(value: Any) -> str:
        return "" if value is None else str(int(value))

    return {
        "period": num(row["period"]),
        "clock": iso_clock(row["clock"]) if row["clock"] else "",
        "scoreHome": num(row["hs"]),
        "scoreAway": num(row["vs"]),
        "actionType": row["action_type"] or "",
        "subType": row["sub_type"] or "",
        "shotResult": row["shot_result"] or "",
        "description": row["description"] or "",
    }


LIVE_SECOND_FIELDS = (
    "period",
    "clock",
    "scoreHome",
    "scoreAway",
    "actionType",
    "subType",
    "shotResult",
    "description",
)
# Bentes rewrites substitution pairs ("SUB out"/"SUB in") into one "X replaced by Y" row, and adds
# synthetic period-end rows numbered 9999 (Documented by inspection of its output, Inferred cause).
BENTES_SYNTHETIC_EVENT = 9999


def live_second_capture(
    live_header: Sequence[str],
    live_games: Mapping[str, Sequence[Row]],
    bentes: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """The archive's liveData capture against Bentes's separately captured CDN-derived rows."""
    index = {name: i for i, name in enumerate(live_header)}
    live: dict[tuple[str, str], Row] = {}
    for game, rows in live_games.items():
        for row in rows:
            live[(game, row[index["actionNumber"]])] = row
    matched = synthetic = unmatched = 0
    differences: Counter[str] = Counter()
    semantic = []
    for raw in bentes:
        if raw["event_num"] is not None and int(raw["event_num"]) == BENTES_SYNTHETIC_EVENT:
            synthetic += 1
            continue
        key = (game_key(str(raw["game_id"])), str(int(raw["event_num"])))
        row = live.get(key)
        if row is None:
            unmatched += 1
            continue
        matched += 1
        other = bentes_row(raw)
        substitution = row[index["actionType"]] == "substitution"
        for field in LIVE_SECOND_FIELDS:
            if substitution and field in ("subType", "description"):
                continue
            if row[index[field]] != other[field]:
                differences[field] += 1
                if field in ("actionType", "shotResult", "scoreHome", "scoreAway", "period"):
                    semantic.append(
                        {
                            "game": key[0],
                            "action": key[1],
                            "field": field,
                            "archive": row[index[field]],
                            "bentes": other[field],
                            "archive_description": row[index["description"]],
                            "bentes_description": other["description"],
                        }
                    )
    return {
        "matched_actions": matched,
        "bentes_synthetic_rows": synthetic,
        "bentes_unmatched": unmatched,
        "field_differences": dict(sorted(differences.items())),
        "semantic_differences": semantic,
        "excluded": "substitution subType and description (Bentes merges in/out pairs)",
    }


# --- driver ---------------------------------------------------------------------------------


def run(manifest: Mapping[str, Any]) -> dict[str, Any]:
    base = Path(manifest["base"])
    versions = manifest["versions"]  # ordered: [{"label", "commit", "committed_at", "dir"}]
    report: dict[str, Any] = {"versions": versions, "feeds": {}}

    def path(version: Mapping[str, str], feed: str) -> Path:
        return base / version["dir"] / f"{version.get('prefix', '')}{feed}.tar.xz"

    last: dict[str, tuple[list[str], dict[str, list[Row]]]] = {}
    seen: dict[str, list[tuple[str, datetime, Iterable[str]]]] = {}
    for feed, column in (("nbastatsv3_2025", "gameId"), ("cdnnba_2025", "gameId")):
        digests, seen[feed], mtimes = [], [], {}
        for version in versions:
            mtime, header, games = read_archive(path(version, feed), column)
            digests.append((version["label"], game_digests(games)))
            seen[feed].append((version["label"], mtime, set(games)))
            mtimes[version["label"]] = mtime.isoformat()
            last[feed] = (header, games)
        report["feeds"][feed] = {
            "member_mtimes": mtimes,
            "games_per_version": {lab: len(d) for lab, d in digests},
            "transitions": version_transitions(digests),
        }
    live_header, live_games = last["cdnnba_2025"]
    times = live_times(live_header, live_games)
    ends = {g: t["end"] for g, t in times.items()}
    first_live = first_captures(seen["cdnnba_2025"])
    first_v3 = first_captures(seen["nbastatsv3_2025"])
    bounds = sorted(hours_between(first_live[g][1], ends[g]) for g in ends if g in first_live)
    report["archive_capture_bounds_h"] = {
        "games": len(bounds),
        "min": bounds[0],
        "median": bounds[len(bounds) // 2],
        "games_under_24h": sum(b < 24 for b in bounds),
        "games_under_48h": sum(b < 48 for b in bounds),
        "basis": "first containing version's member mtime minus last timeActual (upper bound)",
    }
    report["livedata_edit_lags_by_capture_age"] = livedata_censoring(times, first_live)
    shot_counts: dict[str, int] = {}

    def shot_versions() -> Iterable[ShotVersion]:
        for version in versions:
            mtime, header, games = read_archive(path(version, "shotdetail_2025"), "GAME_ID")
            shot_counts[version["label"]] = len(games)
            yield version["label"], mtime, header, games

    report["shotdetail"] = shot_revisions(shot_versions(), ends)
    report["shotdetail"]["games_per_version"] = shot_counts
    v3_header, v3_games = last["nbastatsv3_2025"]
    bundles = sorted(Path(base / manifest["bundles_dir"]).glob("*.json.gz"))
    report["v3_two_captures"] = bundle_pairs(bundles, v3_header, v3_games, first_v3, ends)
    if manifest.get("player_logs"):
        report["player_box_two_captures"] = player_box_check(
            bundles, base / manifest["player_logs"]
        )
    if manifest.get("bentes_pbp"):
        import duckdb

        with duckdb.connect() as connection:
            cursor = connection.execute(
                "select game_id, event_num, period, clock, hs, vs, action_type, sub_type, "
                "shot_result, description from read_parquet(?)",
                [str(base / manifest["bentes_pbp"])],
            )
            names = [d[0] for d in cursor.description]
            bentes = [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]
        report["livedata_second_capture_bentes"] = live_second_capture(
            live_header, live_games, bentes
        )
    if manifest.get("playoffs"):
        report["playoffs"] = playoffs(base, manifest["playoffs"])
    return report


def playoffs(base: Path, spec: Mapping[str, Any]) -> dict[str, Any]:
    """The same append-only and shot-refetch checks on the playoff archives.

    ``spec`` names ordered ``versions`` (as in the manifest) and ``live_final``, the final
    ``cdnnba_po`` archive used only for each game's last action time.
    """
    versions = spec["versions"]

    def path(version: Mapping[str, str], feed: str) -> Path:
        return base / version["dir"] / f"{version.get('prefix', '')}{feed}.tar.xz"

    _, live_header, live_games = read_archive(base / spec["live_final"], "gameId")
    ends = {g: t["end"] for g, t in live_times(live_header, live_games).items()}
    digests = []
    for version in versions:
        mtime, _, games = read_archive(path(version, "nbastatsv3_po_2025"), "gameId")
        digests.append((version["label"], game_digests(games)))
    counts: dict[str, int] = {}

    def shot_versions() -> Iterable[ShotVersion]:
        for version in versions:
            mtime, header, games = read_archive(path(version, "shotdetail_po_2025"), "GAME_ID")
            counts[version["label"]] = len(games)
            yield version["label"], mtime, header, games

    shots = shot_revisions(shot_versions(), ends)
    shots["games_per_version"] = counts
    return {"v3_transitions": version_transitions(digests), "shotdetail": shots}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    report = run(manifest)
    data = json.dumps(report, indent=1, sort_keys=True, default=str) + "\n"
    args.out.write_text(data, encoding="utf-8")
    print(hashlib.sha256(data.encode()).hexdigest(), args.out)


if __name__ == "__main__":
    main()
