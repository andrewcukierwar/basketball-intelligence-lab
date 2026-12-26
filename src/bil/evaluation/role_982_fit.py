"""Private M15 inputs and snapshots for #982. Use only trusted local runner files."""

from __future__ import annotations

import argparse
import json
import pickle
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.evaluation.pressure_974 import cohort
from bil.evaluation.sub13_development import digest
from bil.evaluation.sub13_shotquality import _verify_sha256
from bil.models import bil_joint, role_982
from bil.models import bil_xrapm_pure as pure
from bil.models.rapm.multiseason import REPO_ROOT, _git_head, _run_git

# One recovery run and #974's separately checked schedule. Pin before unpickling.
PINS = {
    "manifest.json": "254285f9ce5aa0b1dc519958295a5dc8acab8ac40580ceeda2e2319acaa83f77",
    "logs.pkl": "df92231149cb83943d085d34f6a6b37cd99d5fee49117bbad5a2bcaa4f4ed91d",
    "shared.pkl": "975cac0d7540d2e7fb1d1c7baafbc54a865b4f2a4bacf2a6b4a979ce36a8d989",
    "schedule.parquet": "5b1dfcb1b289667e1c56a92b880377bf88c882ac871cdfd61e81537a1c737e8d",
    "ratings.parquet": "1dc86bca89a2f2c68409b49a675ef9539a4f2bc04ffac4653d67108bc39cf618",
    "joint.json": "78246a9ce22b177bd5400e5c8ed5bf835df987f5f4c67d0d91565e24785b869d",
}


def source_tree(head: str) -> str:
    """Compare the whole source tree, allowing documentation-only commits."""
    result = _run_git(REPO_ROOT, "rev-parse", f"{head}:src")
    result.check_returncode()
    return result.stdout.strip()


def checked(path: Path) -> Path:
    _verify_sha256(path, PINS[path.name], path.name)
    return path


def trusted(path: Path) -> Any:
    with checked(path).open("rb") as source:
        return pickle.load(source)


def panel(folder: Path, year: int) -> dict[str, Any]:
    entry = json.loads(checked(folder / "manifest.json").read_text())["seasons"][str(year)]
    path = folder / entry["file"]
    _verify_sha256(path, entry["sha256"], path.name)
    with np.load(path, allow_pickle=False) as data:
        if int(data["year"]) != year or not data["with_luck"]:
            raise ValueError("wrong season or target")
        return {k: data[k] for k in pure._PANEL}


def blocks(year: int, z: Mapping[str, Any], players: role_982.Ints) -> list[pure.Block]:
    for key in ("seg_offense", "seg_defense"):
        ids = z[key]
        if ids.shape != (len(z["seg_share"]), 5):
            raise ValueError("expected five players per side")
        if (ids <= 0).any() or not np.isin(np.unique(ids), players).all():
            raise ValueError("lineup player missing from index")
    ten = np.column_stack([z["seg_offense"], z["seg_defense"]])
    if ten.shape[1] != 10 or (np.diff(np.sort(ten, axis=1), axis=1) == 0).any():
        raise ValueError("expected ten distinct players")
    if (z["seg_share"] < 0).any() or not np.allclose(
        np.bincount(z["seg_possession"], z["seg_share"], minlength=len(z["known_ord"])),
        1,
        rtol=0,
        atol=1e-9,
    ):
        raise ValueError("incomplete lineup shares")
    return pure.season_blocks(year, z, players, pure.daily, weight=bil_joint.leverage(z["context"]))


def save(path: Path, snapshots: Mapping[int, role_982.Snapshot]) -> None:
    rows = []
    for d, s in snapshots.items():
        if s.day != d or max(s.box_through, s.panel_through) >= d:
            raise ValueError("snapshot cutoff mismatch")
        rows.append(
            pa.table(
                {
                    "day": np.full(len(s.players), d),
                    "box_through": np.full(len(s.players), s.box_through),
                    "panel_through": np.full(len(s.players), s.panel_through),
                    "player_id": s.players,
                    "career_possessions": s.career,
                    "variance_multiplier": s.speed,
                    "offense": s.adaptive[:, 0],
                    "defense": s.adaptive[:, 1],
                    "net": s.adaptive.sum(1),
                    "offense_sd": s.sd[:, 0],
                    "defense_sd": s.sd[:, 1],
                    "net_sd": s.sd[:, 2],
                    **{
                        f"{name}_{side}": getattr(s, name)[:, i]
                        for name in ("prior", "residual", "fixed", "basic")
                        for i, side in enumerate(("offense", "defense"))
                    },
                }
            )
        )
    pq.write_table(pa.concat_tables(rows), path)


def fit(replay: Path, panels: Path, logs: Path, output: Path, end: int) -> None:
    head, clean = _git_head()
    if not clean:
        raise ValueError("commit the estimator before fitting")
    # The replay supplies only a calendar. One 2024 date has no panel at all.
    games = cohort(trusted(replay / "shared.pkl").pool, checked(replay / "schedule.parquet"), end)
    players, box = trusted(logs)
    model = role_982.Estimator(players, box)
    output.mkdir(mode=0o700)
    coverage = {}
    for year in range(pure.FIRST_PRIOR_SEASON, end + 1):
        z = panel(panels, year)
        wanted = {g.day.toordinal() for g in games if g.season == year}
        snapshots = model.season(year, blocks(year, z, players), wanted)
        if snapshots:
            save(output / f"{year}.parquet", snapshots)
        coverage[year] = {
            "possessions": len(z["known_ord"]),
            "game_days": len(snapshots),
            "player_days": sum(s.players.size for s in snapshots.values()),
        }
        print(year, coverage[year], flush=True)
    np.savez(
        output / "coefficients.npz",
        seasons=np.array(list(model.coefficients)),
        full=np.stack([b[0] for b in model.coefficients.values()]),
        basic=np.stack([b[1] for b in model.coefficients.values()]),
    )
    receipt = {
        "commit": head,
        "src": source_tree(head),
        "end": end,
        "coverage": coverage,
        "inputs": {
            k: PINS[k] for k in ("manifest.json", "logs.pkl", "shared.pkl", "schedule.parquet")
        },
        "files": {f.name: digest(f) for f in sorted(output.iterdir())},
    }
    (output / "fit.json").write_text(json.dumps(receipt, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("replay", "panels", "logs", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--later", action="store_true")
    a = parser.parse_args()
    fit(a.replay, a.panels, a.logs, a.output, 2026 if a.later else 2024)


if __name__ == "__main__":
    main()
