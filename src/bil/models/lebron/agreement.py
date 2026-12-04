"""Post-freeze agreement diagnostic against published LEBRON (#318, spec §6).

Compares #317's descriptive end-of-season ratings with BBall Index's
published per-season LEBRON files (route (d) of #322). Only aggregate
statistics are written. Agreement is not evidence of accuracy (project plan
rule 5), and nothing here feeds back into any fit, selection or calibration.

Refuses to run unless the #318 freeze record is committed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.lebron.validation import FREEZE, RAPM_BUILD, RAPM_MANIFEST_SHA256, _committed

VERSION = "lebron-agreement-issue-318-v1"
CONFIGS = ("classic_A", "2026_A", "classic_prior", "2026_prior")
COMPONENTS = {"off": "o_lebron", "def": "d_lebron", "total": "lebron"}
MIN_MINUTES = 500.0
SEASON_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"


def published_rows(static_dir: Path) -> list[tuple[int, int, float, float, float, float]]:
    """(start year, NBA id, minutes, O, D, total) rows from the season files."""
    rows = []
    for path in sorted(static_dir.glob(SEASON_GLOB)):
        payload = json.loads(path.read_text())
        year = int(str(payload["season"])[:4])
        for player in payload["players"]:
            values = [player.get(k) for k in ("nba_id", "minutes", *COMPONENTS.values())]
            if any(v is None or v == "" for v in values):
                continue
            nba_id, minutes, *rating = (float(v) for v in values)
            if minutes > 0:
                rows.append((year, int(nba_id), minutes, *rating))
    if not rows:
        raise FileNotFoundError(f"no season files under {static_dir}")
    return rows  # type: ignore[return-value]


def _weighted_corr(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> float:
    w = w / w.sum()
    mx, my = float(w @ x), float(w @ y)
    vx, vy = float(w @ (x - mx) ** 2), float(w @ (y - my) ** 2)
    if vx <= 0 or vy <= 0:
        return float("nan")
    return float(w @ ((x - mx) * (y - my))) / float(np.sqrt(vx * vy))


def _rank(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="stable")
    ranks = np.empty(len(x))
    ranks[order] = np.arange(len(x))
    return ranks


def stats(ours: np.ndarray, theirs: np.ndarray, w: np.ndarray) -> dict[str, Any]:
    diff = ours - theirs
    return {
        "n": len(ours),
        "pearson": round(float(np.corrcoef(ours, theirs)[0, 1]), 4),
        "pearson_minutes_weighted": round(_weighted_corr(ours, theirs, w), 4),
        "spearman": round(float(np.corrcoef(_rank(ours), _rank(theirs))[0, 1]), 4),
        "slope_published_on_ours": round(float(np.polyfit(ours, theirs, 1)[0]), 4),
        "mean_difference": round(float(diff.mean()), 4),
        "rms_difference": round(float(np.sqrt((diff**2).mean())), 4),
        "sd_ours": round(float(ours.std()), 4),
        "sd_published": round(float(theirs.std()), 4),
    }


def run(rapm: Path, static_dir: Path, summary: Path) -> dict[str, Any]:
    if not _committed(FREEZE):
        raise RuntimeError(f"{FREEZE} is not committed; published values stay unread")
    digest = hashlib.sha256((rapm / "manifest.json").read_bytes()).hexdigest()
    if digest != RAPM_MANIFEST_SHA256:
        raise RuntimeError(f"{rapm} manifest {digest} is not the frozen #317 build")
    con = duckdb.connect()
    con.execute(
        "create table pub (s bigint, pid bigint, mins double, o double, d double, t double)"
    )
    con.executemany("insert into pub values (?, ?, ?, ?, ?, ?)", published_rows(static_dir))
    # A traded player can appear once per team: combine minutes-weighted.
    con.execute(
        "create table pubp as select s, pid, sum(mins) as mins, "
        "sum(o * mins) / sum(mins) as o, sum(d * mins) / sum(mins) as d, "
        "sum(t * mins) / sum(mins) as t from pub group by s, pid"
    )
    ours = ", ".join(f'r."{c}_{k}"' for c in CONFIGS for k in COMPONENTS)
    con.execute(
        f"create table m as select p.*, {ours} from pubp p join "
        f"'{rapm / 'descriptive.parquet'}' r "
        "on r.season_start_year = p.s and r.player_id = p.pid"
    )
    published = con.execute("select count(*) from pubp").fetchone()
    matched = con.execute("select count(*) from m").fetchone()
    seasons = [int(r[0]) for r in con.execute("select distinct s from m order by s").fetchall()]
    theirs = {"off": "o", "def": "d", "total": "t"}
    by_config: dict[str, Any] = {}
    for config in CONFIGS:
        block: dict[str, Any] = {}
        for comp, col in theirs.items():
            data = np.array(
                con.execute(
                    f'select s, mins, "{config}_{comp}", {col} from m '
                    f'where mins >= ? and "{config}_{comp}" is not null',
                    [MIN_MINUTES],
                ).fetchall(),
                dtype=float,
            )
            entry: dict[str, Any] = {
                "pooled": stats(data[:, 2], data[:, 3], data[:, 1]),
                "by_season": {},
            }
            for season in seasons:
                part = data[data[:, 0] == season]
                if len(part) > 2:
                    entry["by_season"][str(season)] = stats(part[:, 2], part[:, 3], part[:, 1])
            block[comp] = entry
        by_config[config] = block
    out = {
        "version": VERSION,
        "source": "BBall Index per-season LEBRON files (route (d), #322); aggregates only",
        "snapshot": str(static_dir),
        "provenance": "Diagnostic only, run after the freeze record was committed. "
        "Agreement is not evidence of accuracy.",
        "seasons": seasons,
        "published_player_seasons": int(published[0]) if published else 0,
        "matched_player_seasons": int(matched[0]) if matched else 0,
        "min_minutes": MIN_MINUTES,
        "by_config": by_config,
    }
    summary.write_text(json.dumps(out, indent=1, allow_nan=False) + "\n")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rapm", type=Path, default=RAPM_BUILD)
    parser.add_argument(
        "--static", type=Path, default=Path("data/raw/external/bball-index/live/2026-12-04/static")
    )
    parser.add_argument(
        "--summary", type=Path, default=Path("docs/research/lebron-agreement-v1.json")
    )
    args = parser.parse_args()
    out = run(args.rapm, args.static, args.summary)
    for config, block in out["by_config"].items():
        print(config, {k: v["pooled"]["pearson"] for k, v in block.items()})


if __name__ == "__main__":
    main()
