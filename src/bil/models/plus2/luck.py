"""Single-class luck gaps for ``panel-cache-v2`` rows, which store free throws and threes summed.

Replays the panel's own strict as-of shooter chain and keeps one class: twos or free throws, or
lists every counted three and free throw with its shooter. Each season is accepted only if the replayed free-throw and three-point response equals the
panel's stored one. Which classes to use, and how much, is each family's decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.m12_luck import (
    SHOT_VALUE,
    LuckConfig,
    _load_season,
    _season_targets,
    assign_hats,
    prior_pools,
    quarantine_excess_makes,
)
from bil.models.m12_v2_panel import _resolve_split_root, season_registration
from bil.models.plus2.data import (
    FIRST_PANEL_SEASON,
    LAST_SEASON,
    BoolArray,
    FloatArray,
    IntArray,
    Possessions,
)


def _attempts(season: Any, chain: dict[str, Any]) -> tuple[Any, ...]:
    """The panel's kept attempts: possession, shooter, class, made, value, expected rate."""
    rows = season.admitted
    hats = assign_hats(rows, **chain, config=LuckConfig())
    control = np.array([float(m["control_points"]) for m in season.audit["_poss_meta"]])
    where = np.array([r.possession_index for r in rows], dtype=np.int64)
    made = np.array([bool(r.made) for r in rows])
    value = np.array([SHOT_VALUE[r.shot_class] for r in rows])
    order = np.array([r.seq for r in rows], dtype=np.int64)
    kept = quarantine_excess_makes(control, where, order, made, value)
    shooter = np.array([int(r.shooter_id or 0) for r in rows], dtype=np.int64)
    kind = np.array([r.shot_class for r in rows])
    hat = np.array([h.p_hat for h in hats])
    return *(v[kept] for v in (where, shooter, kind, made, value, hat)), control.size


def build(data: Path, panel: Path, output: Path, shot_class: str = "fg2") -> dict[str, Any]:
    output.mkdir(parents=True)
    shooters: dict[Any, Any] = {}
    league: dict[str, float | None] = dict.fromkeys(("ft", "fg3", "fg2"))
    stable_shooters, stable_league = dict(shooters), dict(league)
    manifest: dict[str, Any] = {}
    for year in range(FIRST_PANEL_SEASON, LAST_SEASON + 1):
        reg = season_registration(year)
        root = _resolve_split_root(data, reg, None)
        season = _load_season(data, root, reg.source, store_possessions=True, ft_evidence=None)
        _, targets = _season_targets(
            season,
            prior_shooter_counts=shooters,
            prior_league_rates=league,
            stable_prior_shooter_counts=stable_shooters,
            stable_prior_league_rates=stable_league,
            config=LuckConfig(),
        )
        with np.load(panel / f"{reg.label}.npz", allow_pickle=False) as z:
            stored, actual = z["y_luck_pp100"], z["y_pp100"]
        if not np.allclose(targets["ft3p"] * 100.0, stored, atol=1e-9):
            raise ValueError(f"{reg.label}: replay differs from the panel")
        chain = {"prior_shooter_counts": shooters, "prior_league_rates": league}
        where, shooter, kind, made, value, hat, size = _attempts(season, chain)
        path = output / f"{year}.npy"
        if shot_class == "shots":
            out = kind != "fg2"
            gap = np.bincount(
                where[out], weights=100.0 * ((hat - made) * value)[out], minlength=size
            )
            if not np.allclose(gap, stored - actual, atol=1e-9):
                raise ValueError(f"{reg.label}: attempts do not add up to the replay")
            table = np.column_stack([where, shooter, kind == "fg3", made])[out].astype(np.int64)
            np.save(path, table)
            manifest[str(year)] = {
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "rows": size,
                "attempts": len(table),
            }
        else:
            at = kind == shot_class
            gap = 100.0 * np.bincount(where[at], weights=((hat - made) * value)[at], minlength=size)
            if shot_class == "fg2":
                twos = 200.0 * (targets["ft3p_2p50"] - targets["ft3p"])
                if not np.allclose(gap, twos, atol=1e-9):
                    raise ValueError(f"{reg.label}: two-point gap differs from the replay")
            np.save(path, gap)
            manifest[str(year)] = {
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "rows": gap.size,
                "mean_gap": float(gap.mean()),
            }
        shooters, league = prior_pools(season.admitted)
        stable_shooters, stable_league = prior_pools([r for r in season.admitted if r.on_stable])
        print(year, manifest[str(year)], flush=True)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def load(directory: Path, poss: Possessions) -> FloatArray:
    """Points per 100 that remove the class's luck in full, in ``Possessions`` row order."""
    manifest = json.loads((directory / "manifest.json").read_text())
    parts = []
    for year in range(FIRST_PANEL_SEASON, LAST_SEASON + 1):
        path = directory / f"{year}.npy"
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest[str(year)]["sha256"]:
            raise ValueError(f"{path.name} differs from its manifest")
        parts.append(np.load(path))
    # Possessions are the season files in order, stably sorted by day; seasons never overlap.
    gap = np.concatenate(parts)
    if gap.size != poss.y.size:
        raise ValueError("luck gaps do not cover the panel")
    return np.asarray(gap[poss.row], dtype=np.float64)


@dataclass(frozen=True)
class Shots:
    """Every free throw and three the panel counts, in ``Possessions`` row order."""

    row: IntArray
    shooter: IntArray  # NBA player ID, 0 if unknown
    three: BoolArray
    made: BoolArray


def load_shots(directory: Path, poss: Possessions) -> Shots:
    manifest = json.loads((directory / "manifest.json").read_text())
    parts, offset = [], 0
    for year in range(FIRST_PANEL_SEASON, LAST_SEASON + 1):
        path, entry = directory / f"{year}.npy", manifest[str(year)]
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"{path.name} differs from its manifest")
        part = np.load(path)
        part[:, 0] += offset
        parts.append(part)
        offset += entry["rows"]
    if offset != poss.y.size:
        raise ValueError("attempts do not cover the panel")
    table = np.concatenate(parts)
    rank = np.empty(offset, dtype=np.int64)
    rank[poss.row] = np.arange(offset)
    table[:, 0] = rank[table[:, 0]]
    table = table[np.argsort(table[:, 0], kind="stable")]
    return Shots(table[:, 0], table[:, 1], table[:, 2] == 1, table[:, 3] == 1)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "panel", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--shot-class", choices=("fg2", "ft", "shots"), default="fg2")
    args = parser.parse_args(argv)
    build(args.data, args.panel, args.output, args.shot_class)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
