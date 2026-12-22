"""Two-point luck gaps for ``panel-cache-v2`` rows, which store free throws and threes only.

Replays the panel's own strict as-of shooter chain and keeps the class it discarded. Each
season is accepted only if the replayed free-throw and three-point response equals the
panel's stored one. Which classes to use, and how much, is each family's decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.m12_luck import LuckConfig, _load_season, _season_targets, prior_pools
from bil.models.m12_v2_panel import _resolve_split_root, season_registration
from bil.models.plus2.data import FIRST_PANEL_SEASON, LAST_SEASON, FloatArray, Possessions


def build(data: Path, panel: Path, output: Path) -> dict[str, Any]:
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
            stored = z["y_luck_pp100"]
        if not np.allclose(targets["ft3p"] * 100.0, stored, atol=1e-9):
            raise ValueError(f"{reg.label}: replay differs from the panel")
        gap = 100.0 * 2.0 * (targets["ft3p_2p50"] - targets["ft3p"])
        path = output / f"{year}.npy"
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
    """Points per 100 to add for full two-point luck removal, in ``Possessions`` row order."""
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("data", "panel", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    build(args.data, args.panel, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
