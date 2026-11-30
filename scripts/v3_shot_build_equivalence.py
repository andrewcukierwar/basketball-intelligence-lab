"""Build-equivalence harness for V3-derived shots (#259). Experimental, never frozen.

Builds a set of exposed games twice through the unmodified ``pilot.build_pilot`` and
``rapm_rows.build_rows``, once with the pinned ``shotdetail`` rows and once with shots derived
from the pinned ``nbastatsv3`` archive (``bil.data.v3_shot_mapping``), then compares every output
file byte for byte. No frozen module is edited.

**The seam.** ``pilot._season_games`` makes exactly one read of shot data, the call
``shot_rows(snapshot_dir / "shotdetail{suffix}_{year}.tar.xz")``, whose result it passes to each
game. The harness replaces the module attribute ``bil.data.pilot.shot_rows`` for the duration of
one build (``unittest.mock.patch.object``). Three modes share one code path:

- ``frozen``: nothing is patched. This is the build as shipped.
- ``baseline``: the patch returns what the original ``shot_rows`` returns for the same path.
- ``v3``: the patch returns ``map_shots`` of the sibling ``nbastatsv3`` archive, in the same
  nested shape.

Pin verification (``load_snapshot``), box scores, events, parsing and every acceptance rule run
unchanged in all three. The wall clock is fixed in both pilot and row builds so that timestamp
columns are comparable. ``frozen`` against ``baseline`` shows the patch alone changes nothing,
and ``baseline`` against ``v3`` isolates the shot rows.

    python scripts/v3_shot_build_equivalence.py --raw-root DATA/raw --out DATA/interim/NEW \
        --counts DATA/interim/v3-shot-mapping-2026-11-30/counts-v2.json --code-commit SHA \
        --season 2023=2023-24/issue-52-v1:v2 --season 2025=2025-26/issue-133-r3-v1:v3r4:conditional
"""

from __future__ import annotations

import argparse
import contextlib
import json
import random
import subprocess
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest import mock

import duckdb

from bil.data import pilot, pilot_sources, rapm_rows
from bil.data.pilot_inputs import GAME_PREFIXES, archive_rows, shot_rows
from bil.data.v3_shot_mapping import ShotChart, map_shots

FIXED_CLOCK = "2026-01-01T00:00:00Z"
MODES = ("frozen", "baseline", "v3")
# Positive control only: proves the comparison can see a change. Never part of the verdict.
DROP_MODE = "drop_team"
Chart = Mapping[str, Mapping[int, Sequence[tuple[int, ...]]]]
ShotReader = Callable[[Path], Any]


def v3_path(shot_path: Path) -> Path:
    """The ``nbastatsv3`` archive beside a ``shotdetail`` archive, same season type and year."""
    if not shot_path.name.startswith("shotdetail"):
        raise ValueError(f"Not a shotdetail archive: {shot_path.name}")
    return shot_path.with_name(shot_path.name.replace("shotdetail", "nbastatsv3", 1))


def v3_shot_reader(path: Path) -> ShotChart:
    """The injected reader: V3 field goals of the sibling archive in the adapter's shape."""
    return map_shots(archive_rows(v3_path(path)))


def drop_one_team(path: Path) -> Any:
    """Positive control: the pinned chart with one team's shot list removed from every game."""
    chart = shot_rows(path)
    return {
        game: {t: rows for t, rows in sorted(teams.items())[1:]} for game, teams in chart.items()
    }


def reader_for(mode: str) -> ShotReader | None:
    """The patch for a mode, or None when nothing is patched."""
    if mode == "frozen":
        return None
    if mode == "baseline":
        return shot_rows  # the original function, called through the patched attribute
    if mode == "v3":
        return v3_shot_reader
    if mode == DROP_MODE:
        return drop_one_team
    raise ValueError(f"Unknown mode {mode!r}")


@contextlib.contextmanager
def seam(mode: str) -> Iterator[None]:
    """Patch the single shot read and fix the clock for the duration of one build."""
    reader = reader_for(mode)
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(pilot, "utc_now", lambda: FIXED_CLOCK))
        stack.enter_context(mock.patch.object(rapm_rows, "utc_now", lambda: FIXED_CLOCK))
        if reader is not None:
            stack.enter_context(mock.patch.object(pilot, "shot_rows", reader))
        yield


@dataclass(frozen=True)
class SeasonSpec:
    year: int
    directory: str
    event_source: str
    conditional: bool


def parse_season(value: str) -> SeasonSpec:
    """``YEAR=DIRECTORY:EVENT_SOURCE[:conditional]``."""
    year, _, rest = value.partition("=")
    parts = rest.split(":")
    if not year.isdecimal() or len(parts) not in (2, 3) or not all(parts):
        raise ValueError(f"Expected YEAR=DIRECTORY:SOURCE[:conditional], got {value!r}")
    if len(parts) == 3 and parts[2] != "conditional":
        raise ValueError(f"Unknown season option {parts[2]!r}")
    return SeasonSpec(int(year), parts[0], parts[1], len(parts) == 3)


def disagreement_games(counts: Mapping[str, Any], year: int) -> dict[str, list[str]]:
    """Games holding a disagreeing or unmatched shot in the #254 counts, with the reasons."""
    games: dict[str, set[str]] = {}
    for key, season in counts["seasons"].items():
        if not key.startswith(f"{year}-"):
            continue
        for row in season["disagreements"]:
            reason = row["category"] + (
                " shot_type_flip" if row["pbpstats_shot_type_flips"] else ""
            )
            games.setdefault(row["game_id"], set()).add(reason)
        for name in ("unmatched_v3", "unmatched_shot"):
            for row in season[name]:
                games.setdefault(row["game_id"], set()).add(name)
    return {game: sorted(reasons) for game, reasons in sorted(games.items())}


def control_sample(
    candidates: Sequence[str], excluded: Sequence[str], size: int, seed: int
) -> list[str]:
    """A seeded random sample of games outside the disagreement set."""
    pool = sorted(set(candidates) - set(excluded))
    return sorted(random.Random(seed).sample(pool, min(size, len(pool))))


def chart_differences(base: Chart, other: Chart, games: set[str]) -> dict[str, Any]:
    """Shot rows that differ between two charts for the given games.

    Rows are compared as multisets per game and team, so a repeated row counts each time.
    """
    only_base: list[list[object]] = []
    only_other: list[list[object]] = []
    for game in sorted(games):
        for team in sorted(set(base.get(game, {})) | set(other.get(game, {}))):
            a = Counter(base.get(game, {}).get(team, []))
            b = Counter(other.get(game, {}).get(team, []))
            only_base += [[game, team, *row] for row in sorted((a - b).elements())]
            only_other += [[game, team, *row] for row in sorted((b - a).elements())]
    return {"only_in_shotdetail": only_base, "only_in_v3": only_other}


def games_with_differences(diff: Mapping[str, Any]) -> set[str]:
    """Game IDs named by a ``chart_differences`` result."""
    return {row[0] for key in ("only_in_shotdetail", "only_in_v3") for row in diff[key]}


def file_bytes_equal(left: Path, right: Path) -> dict[str, Any]:
    """Compare two output directories file by file, byte for byte, with logical diffs for tables."""
    names = sorted(
        {p.name for p in left.iterdir() if p.is_file()}
        | {p.name for p in right.iterdir() if p.is_file()}
    )
    result: dict[str, Any] = {}
    for name in names:
        a, b = left / name, right / name
        if not a.exists() or not b.exists():
            result[name] = {"identical": False, "reason": "missing on one side"}
            continue
        same = a.read_bytes() == b.read_bytes()
        entry: dict[str, Any] = {"identical": same}
        if not same and name.endswith(".parquet"):
            entry["logical"] = table_difference(a, b)
        result[name] = entry
    return result


def table_difference(left: Path, right: Path) -> dict[str, Any]:
    """Rows in one parquet file and not the other, counted and grouped by game when it has one."""
    with duckdb.connect() as con:
        for label, path in (("a", left), ("b", right)):
            location = str(path).replace("'", "''")
            con.execute(f"CREATE VIEW {label} AS SELECT * FROM read_parquet('{location}')")
        columns = [row[0] for row in con.execute("DESCRIBE a").fetchall()]
        other = [row[0] for row in con.execute("DESCRIBE b").fetchall()]
        if columns != other:
            return {"columns_differ": [columns, other]}
        out: dict[str, Any] = {
            "rows": [
                con.execute("SELECT count(*) FROM a").fetchone()[0],  # type: ignore[index]
                con.execute("SELECT count(*) FROM b").fetchone()[0],  # type: ignore[index]
            ]
        }
        for side, query in (
            ("only_in_first", "SELECT * FROM a EXCEPT SELECT * FROM b"),
            ("only_in_second", "SELECT * FROM b EXCEPT SELECT * FROM a"),
        ):
            con.execute(f"CREATE TEMP TABLE d AS {query}")
            count = con.execute("SELECT count(*) FROM d").fetchone()[0]  # type: ignore[index]
            out[side] = count
            if count and "game_id" in columns:
                out[f"{side}_games"] = [
                    row[0]
                    for row in con.execute(
                        "SELECT DISTINCT game_id FROM d ORDER BY game_id"
                    ).fetchall()
                ]
            con.execute("DROP TABLE d")
        return out


def build_mode(
    mode: str,
    spec: SeasonSpec,
    snapshot_dir: Path,
    destination: Path,
    code_commit: str,
    games: set[str],
    label: str | None = None,
) -> dict[str, Path]:
    """One pilot build and one RAPM row build, under the seam. Returns the two directories."""
    pilot_dir = destination / (label or mode) / "pilot"
    rows_dir = destination / (label or mode) / "rapm_rows"
    with seam(mode):
        manifest = pilot.build_pilot(
            snapshot_dir,
            pilot_dir,
            code_commit,
            games,
            event_source=spec.event_source,
            conditional=spec.conditional,
        )
        pin = pilot_sources.sha256_file(pilot_dir / "manifest.json")
        rapm_rows.build_rows(pilot_dir, rows_dir, code_commit, pin, conditional=spec.conditional)
    del manifest
    return {"pilot": pilot_dir, "rapm_rows": rows_dir}


def summarize(comparison: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    files = [(g, n, e) for g, d in comparison.items() for n, e in d.items()]
    return {
        "files_compared": len(files),
        "files_identical": sum(1 for _, _, e in files if e["identical"]),
        "files_different": sorted(f"{g}/{n}" for g, n, e in files if not e["identical"]),
    }


def game_status(pilot_dir: Path) -> dict[str, dict[str, Any]]:
    """Accepted flag and reason per game, from the game review table."""
    with duckdb.connect() as con:
        rows = con.execute(
            "SELECT game_id, accepted, reason FROM read_parquet(?) ORDER BY game_id",
            [str(pilot_dir / "game_review.parquet")],
        ).fetchall()
    return {g: {"accepted": bool(a), "reason": r} for g, a, r in rows}


def run_season(
    spec: SeasonSpec,
    raw_root: Path,
    out: Path,
    code_commit: str,
    counts: Mapping[str, Any],
    control: int,
    seed: int,
    full: bool,
    explicit: Sequence[str] = (),
    positive_control: bool = False,
) -> dict[str, Any]:
    snapshot_dir = raw_root / spec.directory
    pilot_sources.pinned_season(spec.year, conditional=spec.conditional)
    changed = disagreement_games(counts, spec.year)
    baseline_charts: dict[str, Chart] = {}
    v3_charts: dict[str, Chart] = {}
    for suffix in ("", "_po"):
        path = snapshot_dir / f"shotdetail{suffix}_{spec.year}.tar.xz"
        baseline_charts[suffix] = shot_rows(path)
        v3_charts[suffix] = v3_shot_reader(path)
    universe = sorted(
        game for chart in baseline_charts.values() for game in chart if game[:3] in GAME_PREFIXES
    )
    games = (
        set(explicit)
        if explicit
        else set()
        if full
        else set(changed) | set(control_sample(universe, list(changed), control, seed))
    )
    scope = sorted(games) if games else universe
    destination = out / "builds" / str(spec.year)
    built: dict[str, dict[str, Path]] = {}
    for mode in MODES:
        built[mode] = build_mode(mode, spec, snapshot_dir, destination, code_commit, games)
    control_result = None
    if positive_control and scope:
        first = {sorted(scope)[0]}
        dropped = build_mode(DROP_MODE, spec, snapshot_dir, destination, code_commit, first)
        reference = build_mode(
            "baseline", spec, snapshot_dir, destination, code_commit, first, "baseline_single"
        )
        control_result = summarize(
            {
                group: file_bytes_equal(reference[group], dropped[group])
                for group in ("pilot", "rapm_rows")
            }
        )
        control_result["game"] = sorted(first)[0]
    comparisons = {
        "frozen_vs_baseline": {
            group: file_bytes_equal(built["frozen"][group], built["baseline"][group])
            for group in ("pilot", "rapm_rows")
        },
        "baseline_vs_v3": {
            group: file_bytes_equal(built["baseline"][group], built["v3"][group])
            for group in ("pilot", "rapm_rows")
        },
    }
    base_all = {g: t for c in baseline_charts.values() for g, t in c.items()}
    v3_all = {g: t for c in v3_charts.values() for g, t in c.items()}
    inputs = chart_differences(base_all, v3_all, set(scope))
    everything = {g for g in base_all.keys() | v3_all.keys() if g[:3] in GAME_PREFIXES}
    outside = chart_differences(base_all, v3_all, everything - set(scope))
    status = game_status(built["baseline"]["pilot"])
    return {
        "event_source": spec.event_source,
        "conditional": spec.conditional,
        "games_built": len(scope),
        "disagreement_games": changed,
        "control_games": sorted(set(scope) - set(changed)) if not full else [],
        "full_season": full,
        "accepted_games": sum(1 for s in status.values() if s["accepted"]),
        "quarantined_games": sorted(g for g, s in status.items() if not s["accepted"]),
        "input_shot_rows_differing_in_scope": inputs,
        "games_in_either_shot_source": len(everything),
        "games_outside_scope_with_shot_differences": sorted(games_with_differences(outside)),
        "frozen_vs_baseline": {k: v for k, v in comparisons["frozen_vs_baseline"].items()},
        "baseline_vs_v3": {k: v for k, v in comparisons["baseline_vs_v3"].items()},
        "positive_control_drop_one_team": control_result,
        "summary": {
            "frozen_vs_baseline": summarize(comparisons["frozen_vs_baseline"]),
            "baseline_vs_v3": summarize(comparisons["baseline_vs_v3"]),
        },
    }


def code_commit_state() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return {"commit": head, "tracked_files_modified": bool(dirty)}


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw-root", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True, help="a new directory")
    cli.add_argument("--counts", type=Path, required=True, help="#254 counts-v2.json")
    cli.add_argument("--season", action="append", required=True, metavar="SPEC")
    cli.add_argument("--control", type=int, default=40, help="control games per season")
    cli.add_argument("--seed", type=int, default=259)
    cli.add_argument("--full", action="store_true", help="build every game of each season")
    cli.add_argument("--game", action="append", default=[], help="build only these games")
    cli.add_argument("--positive-control", action="store_true")
    cli.add_argument("--report", default="counts.json", help="report name under --out")
    args = cli.parse_args()
    commit = code_commit_state()
    counts = json.loads(args.counts.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "code": commit,
        "fixed_clock": FIXED_CLOCK,
        "seed": args.seed,
        "seasons": {},
    }
    for value in args.season:
        spec = parse_season(value)
        report["seasons"][str(spec.year)] = run_season(
            spec,
            args.raw_root,
            args.out,
            commit["commit"],
            counts,
            args.control,
            args.seed,
            args.full,
            args.game,
            args.positive_control,
        )
    report["all_identical"] = all(
        not s["summary"]["baseline_vs_v3"]["files_different"]
        and not s["summary"]["frozen_vs_baseline"]["files_different"]
        for s in report["seasons"].values()
    )
    (args.out / args.report).write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
