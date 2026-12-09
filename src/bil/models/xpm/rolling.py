"""xPM daily as-of rolling layers (#353, spec §3.5): P and B90 (box) and M60 (on-court).

Every value at cutoff *d* uses games strictly before *d*, windows that stay inside the current
season, and the dated parents of ``features.dated_parents``. Tuning seasons (before 2023-07-01)
use the weekly cutoffs of the RAPM build; evaluation seasons (2023 on) use every day from the
opener to the last regular-season date. Seasons without canonical possession rows (start years
2011, 2013, 2017) get only the opener (season-ahead).

Usage:
    python -m bil.models.xpm.rolling <data_root> <out> --prior <xpm-prior-v1> --rapm <xpm-rapm-v1>
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

import bil.models.xpm.features as features
import bil.models.xpm.rapm as rapm
from bil.models.lebron.luck import _sha256

EVAL_START_SEASON = 2023
CONTRACT = "xpm-rolling-issue-353-v1"


def cutoff_schedule(rapm_manifest: dict[str, Any], ctx: features.Context) -> dict[int, list[date]]:
    """Weekly cutoffs of the RAPM build before 2023, daily opener-to-last-regular-day after.

    The last daily cutoff is the season's last regular-season date in the box logs, not the
    RAPM build's last weekly cutoff (opener + 168), which stopped 5 days early (#425)."""
    out: dict[int, list[date]] = {}
    for key, days in rapm_manifest["schedule"].items():
        season = int(key)
        dates = [date.fromisoformat(d) for d in days]
        if season >= EVAL_START_SEASON:
            regular = (ctx.box.season == season) & ctx.box.regular
            first = dates[0]
            last = dates[-1]
            if regular.any():
                last = max(last, date.fromordinal(int(ctx.box.day[regular].max())))
            dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
        out[season] = dates
    return out


def run(
    data_root: Path,
    out: Path,
    prior_dir: Path,
    rapm_dir: Path,
    arms: list[str],
    possessions_dir: Path | None = None,
    log: Any = print,
) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    started = time.perf_counter()
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    digests: dict[str, str] = {}
    ctx, targets, closes = features.prepare(data_root, digests)
    prior = json.loads((prior_dir / "parents.json").read_bytes())
    alpha = prior["alpha"]
    parents, _ = features.dated_parents(ctx, targets, closes, alpha, features.OUTPUT_SEASONS)
    manifest_r = json.loads((rapm_dir / "manifest.json").read_bytes())
    schedule = cutoff_schedule(manifest_r, ctx)
    sel = manifest_r["config"]["selected"]
    columns: dict[str, list[Any]] = defaultdict(list)
    for season, dates in schedule.items():
        parent = parents.get(season)
        if parent is None or season not in ctx.opener:
            continue
        for d in dates:
            for k, v in features.rolling_box(ctx, parent, season, d).items():
                columns[k].append(v)
    rapm.write_parquet(
        staging / "box_rolling.parquet", {k: np.concatenate(v) for k, v in columns.items()}
    )
    log("box layers done")
    possessions_dir = possessions_dir or data_root / "processed/xpm-possessions-v2"
    if _sha256(possessions_dir / "manifest.json") != manifest_r["possessions_manifest_sha256"]:
        raise ValueError(f"{possessions_dir} is not the possession build {rapm_dir} was fit on")
    rows = rapm.load_rows(data_root, possessions_dir, digests=digests)
    design = rapm.make_design(rows)
    ids = np.asarray(design.player_ids, dtype=np.int64)
    receipts: dict[str, Any] = {}
    for name in arms:
        arm = rapm.ARMS[name]
        cols: dict[str, list[Any]] = {
            k: []
            for k in ("arm", "cutoff", "season", "player_id", "offense", "defense", "exposure")
        }
        empty = 0
        for season, dates in schedule.items():
            if season not in ctx.opener or season not in {int(s) for s in np.unique(rows.season)}:
                continue
            opener = date.fromordinal(ctx.opener[season])
            for d in dates:
                fit = rapm.fit_m60(
                    rows, design, d, opener, arm, sel["offense_ridge"], sel["defense_ridge"]
                )
                if fit is None:
                    empty += 1
                    continue
                used = fit.exposure > 0
                n = int(used.sum())
                cols["arm"] += [name] * n
                cols["cutoff"] += [d.toordinal()] * n
                cols["season"] += [season] * n
                cols["player_id"] += ids[used].tolist()
                cols["offense"] += fit.offense[used].tolist()
                cols["defense"] += fit.defense[used].tolist()
                cols["exposure"] += fit.exposure[used].tolist()
        rapm.write_parquet(staging / f"m60_{name}.parquet", cols)
        receipts[name] = {
            "rows": len(cols["player_id"]),
            "empty_windows": empty,
            "output_sha256": _sha256(staging / f"m60_{name}.parquet"),
        }
        log(f"m60 {name}: {receipts[name]}")
    manifest = {
        "contract": CONTRACT,
        "git_commit": rapm._git_commit(),
        "code_sha256": {
            m.__name__: _sha256(Path(m.__file__ or ""))
            for m in (sys.modules[__name__], features, rapm)
        },
        "config": {
            "box_window_days": 90,
            "m60_window_days": rapm.M60_DAYS,
            "selected_ridge": sel,
            "eval_start_season": EVAL_START_SEASON,
            "prior_manifest_sha256": _sha256(prior_dir / "manifest.json"),
            "rapm_manifest_sha256": _sha256(rapm_dir / "manifest.json"),
            "possessions_manifest_sha256": _sha256(possessions_dir / "manifest.json"),
        },
        "input_sha256": dict(sorted(digests.items())),
        "box_rolling_sha256": _sha256(staging / "box_rolling.parquet"),
        "m60": receipts,
        "python": platform.python_version(),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "peak_rss_bytes": rapm.peak_rss_bytes(),
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--prior", type=Path, required=True)
    parser.add_argument("--rapm", type=Path, required=True)
    parser.add_argument("--arms", default="xpm,w2-0,w2-50,raw,ctx-base")
    parser.add_argument("--possessions", type=Path, default=None, help="must match --rapm's")
    args = parser.parse_args()
    run(args.data_root, args.out, args.prior, args.rapm, args.arms.split(","), args.possessions)


if __name__ == "__main__":
    main()
