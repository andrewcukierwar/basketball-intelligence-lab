"""The four factors behind the newest night's ratings, for the website only (#916, ADR-0119).

``python -m bil.live.factors --config FILE`` reads the newest finished night, which it does not
change, and writes ``<output>/factors/<day>/<night>.parquet`` with a receipt. It is not a step of the
nightly runner: no forecast reads it, and a night without it only lacks this section on the pages.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import season_extension as extension
from bil.data.pilot_sources import sha256_file
from bil.evaluation import bil_xrapm_daily as daily
from bil.evaluation import m12_live_season as live
from bil.evaluation.sub13_development import write
from bil.live import run, steps
from bil.models import bil_xrapm_pure as model
from bil.models import four_factors as four
from bil.models import sub13_xrapm as xr

FIRST_PRIOR, FIRST_FILTER = 2005, 2009  # as in the seasons the settings were chosen on
LINE_SEASON = 2018  # its line fills the seasons that have no counts
COUNTS = "processed/xpm-possessions-v3"  # finished seasons, relative to the data store
MORE_COUNTS = "processed/possession-counts-v1"  # those that it lacks (#942)


def counts(main: Path, isolated: Path, panel: Path, season: int) -> dict[str, Any]:
    """Shots and free throws per possession, numbered as in ``panel``."""
    if season == extension.YEAR:
        tables = isolated / extension.PILOT
        return four.table_counts(tables, tables.with_name(f"{tables.name}-rows"))
    name = f"{season}-{(season + 1) % 100:02d}.parquet"
    if (main / COUNTS / name).exists():
        return four.build_counts(main / COUNTS / name)
    return more_counts(main / MORE_COUNTS, panel, season)


def more_counts(store: Path, panel: Path, season: int) -> dict[str, Any]:
    """A season of ``bil.features.recovered counts``, if it was made from the panel's own build.

    Two builds of a season share most game and possession numbers but not their events, so counts from
    another build would match and be wrong.
    """
    label = f"{season}-{(season + 1) % 100:02d}"
    inputs = json.loads((panel / "manifest.json").read_text())["seasons"][str(season)]["inputs"]
    receipt = json.loads((store / "manifest.json").read_text())
    made = receipt["seasons"].get(label) if receipt["version"] == "possession-counts-v1" else None
    keys = ("pilot_build", "pilot_manifest_sha256")
    if made is None or any(made[k] != inputs[k] for k in keys):
        raise ValueError(f"{store} has no counts of {label} from the panel's build")
    path = store / f"{label}.parquet"
    if sha256_file(path) != made["sha256"]:
        raise ValueError(f"{path} differs from its receipt")
    return four.stored_counts(path)


def rate(
    main: Path, isolated: Path, panel: Path, shots: Mapping[int, Mapping[tuple[int, int], float]],
    season: int, day: int,
) -> tuple[model.Snapshot, ...]:  # fmt: skip
    """Each factor's ratings before the games of ``day``."""
    listed, seasons = model.panel_seasons(panel, season)
    logs = model.load_box_logs(isolated, season)
    players = np.union1d(listed, logs.player)
    seasons = {y: z for y, z in seasons.items() if y >= FIRST_PRIOR}
    line = None
    blocks = []
    for y in sorted(seasons, key=lambda y: (y != LINE_SEASON, y)):
        made, own = four.season_blocks(
            y, seasons.pop(y), players, shots.get(y, {}), counts(main, isolated, panel, y), line
        )
        line = own if y == LINE_SEASON else line
        blocks += made
    if max(b.last_day for b in blocks) >= day:
        raise ValueError("a possession is not from before the day")
    days = sorted({(b.season, b.week) for b in blocks} | {(season, day)}, key=lambda d: d[1])
    birth, draft, *_ = xr._load_auxiliary_priors(isolated, season)
    prior = model.stream_box_prior(
        blocks, model.stream_box_features(logs, players, days, birth, draft)
    )
    recent = [b for b in blocks if b.season >= FIRST_FILTER]
    with ThreadPoolExecutor(len(four.FACTORS)) as pool:
        made_all = pool.map(
            lambda f: four.factor_ratings(recent, prior, players, [(season, day)], f)[day],
            range(len(four.FACTORS)),
        )
        return tuple(made_all)


def table(snapshots: Sequence[model.Snapshot]) -> dict[str, list[Any]]:
    """One row per player, side and factor, before sizing."""
    out: dict[str, list[Any]] = {"player_id": [], "side": [], "factor": [], "points": []}
    for name, s in zip(four.FACTORS, snapshots, strict=True):
        for side, values in (("offense", s.offense), ("defense", s.defense)):
            out["player_id"] += s.players.tolist()
            out["side"] += [side] * s.players.size
            out["factor"] += [name] * s.players.size
            out["points"] += values.tolist()
    return out


def newest(root: Path) -> Path:
    """The newest finished nightly build with ratings. A day without games has none."""
    for done in sorted((root / "runs").glob("*/nightly-*/done.json"), reverse=True):
        if run.ended(done.parent) and json.loads(done.read_text())["export"]:
            return done.parent
    raise ValueError("no finished night with an export")


def build(c: steps.Config, folder: Path) -> Path:
    """The factor table of one night. A night that has one keeps it."""
    out = c.output / "factors" / folder.parent.name / f"{folder.name}.parquet"
    if out.with_suffix(".json").exists():
        return out
    season = steps.enter(argparse.Namespace(folder=folder))
    shared = live.load(folder / "shared.pkl")
    got: dict[str, Any] = {}
    isolated, panel = folder / "isolated", season / extension.PANEL_CACHE
    daily.capture(shared, isolated, season / "684/ratings.csv", panel, got)
    day = date.fromisoformat(folder.parent.name).toordinal()
    made = rate(c.main, isolated, panel, got["xpts_by_yr"], extension.YEAR, day)
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(table(made)), out)
    write(out.with_suffix(".json"), {
        "day": folder.parent.name, "night": folder.name, "sha256": sha256_file(out),
        "done_sha256": sha256_file(folder / "done.json"),
        "last_possession": date.fromordinal(max(s.evidence_day for s in made)).isoformat(),
        "made_at": datetime.now(UTC).isoformat(),
    })  # fmt: skip
    return out


def read(root: Path, night: Path) -> dict[int, dict[str, list[float]]] | None:
    """A night's table by player and side, in the order of ``FACTORS``. ``None`` if it has none."""
    path = root / "factors" / night.parent.name / f"{night.name}.parquet"
    receipt = path.with_suffix(".json")
    if not receipt.exists():
        return None
    held = json.loads(receipt.read_text())
    if held["sha256"] != sha256_file(path) or held["done_sha256"] != sha256_file(
        night / "done.json"
    ):
        raise ValueError("the factor table is not the one made from this night")
    out: dict[int, dict[str, list[float]]] = {}
    for r in pq.read_table(path).to_pylist():
        mine = out.setdefault(r["player_id"], {s: [np.nan] * 4 for s in ("offense", "defense")})
        mine[r["side"]][four.FACTORS.index(r["factor"])] = r["points"]
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--night", type=Path, help="a finished night; the newest if left out")
    a = parser.parse_args(argv)
    c = steps.Config.load(a.config)
    print(build(c, a.night or newest(c.output)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
